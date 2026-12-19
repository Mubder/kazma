"""Live-Postgres regressions: job enqueue idempotency + storage accounting SQL.

Requires a Postgres DSN in the ENVIRONMENT (KAZMA_DATABASE_URL, plus
KAZMA_TEST_ALLOW_REAL_DB=1 for the conftest guard) -- the CI Postgres job, or
a deliberate local run against a throwaway container. Skips when no pool is
available, so these are inert on SQLite-only machines.

It used to parse the working directory's `.env` into os.environ, permanently.
On the dev box that flipped KAZMA_DB_BACKEND to sqlite for every later test in
the process (found 2026-09-25 when the Postgres job's order changed); on a box
whose `.env` names a live database it would have pointed the suite at it.
tests/test_postgres_suite.py now refuses any test that reads the real `.env`.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

import pytest

from tests._as_request import tests_own

# Verified against a real Postgres; the CI Postgres job runs every test
# carrying this marker (scripts/postgres_suite.py).
pytestmark = pytest.mark.postgres


@pytest.fixture(autouse=True)
def _the_tests_own_rows() -> Iterator[None]:
    """A store test: what it seeds, reads and deletes is its own, of no space
    -- the install's (S4-01 step 5). The doors of the store's callers are the
    flow tests' and the door gates' (tests/test_row_work_gates.py)."""
    with tests_own():
        yield


@pytest.fixture(scope="module")
def pg_pool():
    try:
        from kazma_core.db.postgres_pool import get_postgres_pool, reset_postgres_pool

        reset_postgres_pool()
        pool = get_postgres_pool()
    except Exception:
        pool = None
    if pool is None:
        pytest.skip("Postgres pool not configured")
    return pool


def test_enqueue_idempotent_replay(pg_pool) -> None:
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.models import new_document_id, new_version_id

    repo = PostgresDocumentJobRepository(pg_pool)
    tenant = f"t-{os.urandom(4).hex()}"
    doc = new_document_id()
    ver = new_version_id()

    first = repo.enqueue(
        tenant_id=tenant,
        workspace_id="ws-1",
        document_id=doc,
        version_id=ver,
        idempotency_key="same-key",
        max_attempts=3,
    )
    second = repo.enqueue(
        tenant_id=tenant,
        workspace_id="ws-1",
        document_id=doc,
        version_id=ver,
        idempotency_key="same-key",
        max_attempts=3,
    )
    # Replay must return the SAME job — not raise UniqueViolation (the pre-fix
    # behavior under a concurrent duplicate enqueue).
    assert str(second.id) == str(first.id)


def test_enqueue_conflicting_request_raises(pg_pool) -> None:
    from kazma_core.documents.jobs import JobConflictError
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.models import new_document_id, new_version_id

    repo = PostgresDocumentJobRepository(pg_pool)
    tenant = f"t-{os.urandom(4).hex()}"
    repo.enqueue(
        tenant_id=tenant,
        workspace_id="ws-1",
        document_id=new_document_id(),
        version_id=new_version_id(),
        idempotency_key="same-key",
        max_attempts=3,
    )
    with pytest.raises(JobConflictError):
        repo.enqueue(
            tenant_id=tenant,
            workspace_id="ws-1",
            document_id=new_document_id(),
            version_id=new_version_id(),
            idempotency_key="same-key",
            max_attempts=3,
        )


def test_storage_bytes_sql_on_postgres(pg_pool) -> None:
    """The _storage_bytes SQL must run on PG and return dict rows.

    Previously the metrics path reached into repository._conn (None on the
    Postgres backend) and silently reported 0 bytes. This pins that the query
    and its (dict) row shape work against the live schema.
    """
    from kazma_core.documents.repository_pg import PostgresDocumentRepository

    PostgresDocumentRepository(pg_pool, tenant_quota_bytes=10 * 1024 * 1024)
    _sql = """
        SELECT
          COALESCE(SUM(byte_size), 0) AS logical,
          COALESCE(SUM(CASE WHEN rn = 1 THEN byte_size ELSE 0 END), 0) AS physical
        FROM (
          SELECT byte_size,
                 ROW_NUMBER() OVER (PARTITION BY sha256, storage_kind ORDER BY id) AS rn
          FROM document_blobs
        )
    """
    with pg_pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(_sql)
            row = cur.fetchone()
        conn.commit()
    # Dict-row access (the shape the fixed _storage_bytes branch expects).
    # The shared DB may already hold blobs from real app use, so assert the
    # values parse as non-negative ints — the point is the query runs and
    # returns dict rows, not that the DB is empty.
    assert int(row["logical"]) >= 0
    assert int(row["physical"]) >= 0


@pytest.mark.parametrize("limits, code", [
    ({"capacity_max_queued_jobs": 1}, "queue_full"),
    ({"capacity_max_tenant_queued_jobs": 1}, "tenant_queue_full"),
    ({"capacity_max_tenant_active_jobs": 1}, "tenant_active_full"),
    ({"capacity_intake_bytes_per_minute": 16}, "rate_limited"),
    ({"capacity_intake_rate_per_minute": 1}, "rate_limited"),
])
def test_concurrent_postgres_intake_reservations(pg_pool, tmp_path, limits, code):
    """Real independent pool connections, isolated from other test tenants."""
    from kazma_core.documents.admission import IntakeAdmissionStore
    from kazma_core.documents.capacity import CapacityError
    from kazma_core.documents.config import DocumentConfig
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.models import new_job_id

    # The main Tests job does not install psycopg: skip there, run in the
    # Postgres job (tests/test_postgres_suite.py keeps bare imports out).
    sql = pytest.importorskip("psycopg").sql

    schema = sql.Identifier("documents_admission_" + uuid.uuid4().hex)
    with pg_pool.connection() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        conn.commit()
    class ScopedPool:
        @contextmanager
        def connection(self):
            with pg_pool.connection() as conn:
                conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
                yield conn
    try:
        repo = PostgresDocumentJobRepository(ScopedPool())
        stores = [IntakeAdmissionStore(repo) for _ in range(2)]
        barrier = Barrier(2)
        config = DocumentConfig(storage_root=tmp_path, **limits)
        def reserve(store):
            barrier.wait(timeout=10)
            try:
                with tests_own():  # a thread of its own starts with nothing said
                    return store.reserve(tenant_id="t", request_key=str(new_job_id()),
                        request_digest="digest", job_id=str(new_job_id()), byte_size=16,
                        config=config)
            except CapacityError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, stores))
        assert results.count(code) == 1
        assert stores[0].snapshot(tenant_id="t") == {
            "pending": 1, "reserved_bytes": 16, "window_files": 1, "window_bytes": 16,
            "stranded": 0,
        }
    finally:
        with pg_pool.connection() as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
            conn.commit()


def test_unsettled_ready_jobs_come_a_page_at_a_time_each_once(pg_pool) -> None:
    """Recheck 4 and 5, Z5: the upgrade reads the unsettled ready jobs a page
    at a time after the raw key of the last row it saw, so one it cannot
    record never holds back the rest; a recorded one leaves the list, and so
    does one a newer ready job of its version supersedes."""
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.models import PublishedParse, new_document_id, new_version_id

    repo = PostgresDocumentJobRepository(pg_pool)
    tenant = f"t-{os.urandom(4).hex()}"
    mine = []
    for n in range(3):
        job = repo.enqueue(tenant_id=tenant, workspace_id="ws-1", document_id=new_document_id(),
                           version_id=new_version_id(), idempotency_key=f"legacy-{n}", max_attempts=3)
        mine.append(str(job.id))
    # Ready as an older build made them: no record of the published parse.
    pg_pool.execute("UPDATE document_jobs SET state = 'ready', stage = 'ready' WHERE tenant_id = %s", (tenant,))
    try:
        seen: list[str] = []
        after = None
        while True:
            page = repo.unsettled_ready_jobs(limit=1, after=after)
            seen += [str(job.id) for job in page.jobs if job.tenant_id == tenant]
            if not page.full:
                break
            after = page.last
        assert seen == sorted(mine)
        assert repo.record_publication(tenant_id=tenant, job_id=mine[0], publication=PublishedParse(None, "a" * 64))
        left = [str(job.id) for job in repo.unsettled_ready_jobs(limit=5000).jobs if job.tenant_id == tenant]
        assert left == sorted(mine[1:])
    finally:
        pg_pool.execute("DELETE FROM document_jobs WHERE tenant_id = %s", (tenant,))


def test_the_authoritative_job_is_the_newest_ready_one_and_a_bad_record_never_raises(pg_pool) -> None:
    """Recheck 5, A3, A5 and Z3 on Postgres: a version's authoritative job is
    its newest ready one (an older ready job is never the one listed or
    published); a record that is partial or not 64 lowercase hex characters
    reads as such, never raising, and is never completed."""
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository
    from kazma_core.documents.models import PublishedParse, new_document_id, new_version_id

    repo = PostgresDocumentJobRepository(pg_pool)
    tenant = f"t-{os.urandom(4).hex()}"
    doc, ver = new_document_id(), new_version_id()
    older = repo.enqueue(tenant_id=tenant, workspace_id="ws-1", document_id=doc, version_id=ver,
                         idempotency_key="older", max_attempts=3)
    newer = repo.enqueue(tenant_id=tenant, workspace_id="ws-1", document_id=doc, version_id=ver,
                         idempotency_key="newer", max_attempts=3)
    # Ready as an older build made them, the newer one an hour later.
    pg_pool.execute("UPDATE document_jobs SET state = 'ready', stage = 'ready', attempt = 2, "
                    "updated_at = now() - interval '1 hour' WHERE tenant_id = %s", (tenant,))
    pg_pool.execute("UPDATE document_jobs SET updated_at = now() WHERE id = %s", (str(newer.id),))
    try:
        ready = repo.ready_parse(tenant_id=tenant, document_id=doc, version_id=ver)
        assert (str(ready.job_id), ready.ready_jobs, ready.state, ready.attempt) == (
            str(newer.id), 2, "unrecorded", 2)
        listed = [str(job.id) for job in repo.unsettled_ready_jobs(limit=5000).jobs if job.tenant_id == tenant]
        assert listed == [str(newer.id)]
        # Negative control: a whole record on the older job does not make it the published one.
        assert repo.record_publication(tenant_id=tenant, job_id=older.id, publication=PublishedParse(None, "a" * 64))
        assert str(repo.ready_parse(tenant_id=tenant, document_id=doc, version_id=ver).job_id) == str(newer.id)
        for sql, state in [("UPDATE document_jobs SET manifest_sha256 = 'bad' WHERE id = %s", "malformed"),
                           ("UPDATE document_jobs SET manifest_sha256 = '', published_attempt = 9 WHERE id = %s",
                            "partial")]:
            pg_pool.execute(sql, (str(newer.id),))
            assert repo.ready_parse(tenant_id=tenant, document_id=doc, version_id=ver).state == state
            assert repo.get(tenant_id=tenant, job_id=newer.id).publication_state == state
            assert [str(j.id) for j in repo.unsettled_ready_jobs(limit=5000).jobs if j.tenant_id == tenant] == [
                str(newer.id)]
        assert not repo.record_publication(tenant_id=tenant, job_id=newer.id,
                                           publication=PublishedParse(None, "b" * 64))
    finally:
        pg_pool.execute("DELETE FROM document_jobs WHERE tenant_id = %s", (tenant,))
