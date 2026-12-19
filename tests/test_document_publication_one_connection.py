"""A publication on the Postgres queue holds one connection, at any pool size.

Recheck 7 proved (R7-1, High): ``jobs_pg.publication_guard`` checked a
connection out for its advisory lock, and the statements inside it -- the
record re-read (``ready_parse``), the upgrade's record or reason -- each
checked out another of the same pool. With ``KAZMA_PG_POOL_MAX=1`` the guard
held the only connection and the re-read waited for a second until the
checkout timed out: no legacy version was ever published or settled, at the
first read or at the worker's start. Two publishers at once with two
connections did the same (each guard held one, each re-read waited for a
third).

The rule now: the lock, the re-read and the settlement written inside the
guard are ONE transaction on the guard's own connection
(``PostgresDocumentJobRepository._statements``), committed when the guarded
work succeeds; what is said of a version that needs reprocessing (it looks
the source up in the catalog) is said after the guard lets go.

The pool here is psycopg_pool's own, of fake connections sharing one table of
ready jobs (no server): the rule is how many connections a publication asks
for, which is the pool's matter, not the server's. The same at pool sizes 1
and 2 against a real Postgres is in
``tests/test_document_pg_publication_across_processes.py``.

Negative control: on the round-six guard the same calls time out waiting for
a second connection (pool size 1) or a third (two publishers, size 2).
"""

from __future__ import annotations

import itertools
import threading
from types import SimpleNamespace

import pytest

from tests.test_document_legacy_publication_upgrade import _legacy_in_place, _space
from tests.test_document_parse_published_when_ready import TENANT, svc  # noqa: F401

_IDS = itertools.count(1)


class _Table:
    """The ready jobs every fake connection shares: what is committed, and
    the order statements ran in, by connection."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.log: list[tuple[int, str]] = []
        self.lock = threading.Lock()
        self.barrier: threading.Barrier | None = None

    def add(self, record, job) -> None:
        self.rows[str(job.id)] = {"id": str(job.id), "doc": str(record.id), "ver": str(job.version_id),
                                  "attempt": job.attempt, "published_attempt": None, "manifest_sha256": "",
                                  "unresolved_reason": ""}


class _Cursor:
    def __init__(self, conn: _Connection) -> None:
        self._conn = conn
        self._row = None
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, params=()):
        text = " ".join(str(sql).split())
        conn, table = self._conn, self._conn.table
        view = {**table.rows, **conn.pending}
        if "pg_advisory_xact_lock" in text:
            kind = "lock"
        elif text.startswith("SET LOCAL"):
            kind = "set"
        elif text.startswith("SELECT id, attempt, published_attempt"):
            kind = "read"
            _tenant, doc, ver = params
            row = next((r for r in view.values() if r["doc"] == doc and r["ver"] == ver), None)
            self._row = None if row is None else {**row, "ready_jobs": 1}
        elif text.startswith("UPDATE document_jobs SET published_attempt"):
            kind = "record"
            attempt, sha, _tenant, job = params
            self.rowcount = self._settle(view, job, published_attempt=attempt, manifest_sha256=sha)
        elif text.startswith("UPDATE document_jobs SET unresolved_reason"):
            kind = "reason"
            reason, _tenant, job = params
            self.rowcount = self._settle(view, job, unresolved_reason=reason)
        else:
            raise AssertionError(f"a statement this fake does not answer: {text[:80]}")
        with table.lock:
            table.log.append((conn.ident, kind))
        if kind == "lock" and table.barrier is not None:
            table.barrier.wait(timeout=5)  # both publishers hold their guards at once

    def _settle(self, view: dict, job: str, **fields) -> int:
        row = view.get(job)
        if row is None or row["manifest_sha256"] or row["published_attempt"] is not None or row["unresolved_reason"]:
            return 0
        self._conn.pending[job] = {**row, **fields}
        return 1

    def fetchone(self):
        return self._row


class _Connection:
    """Just enough of a psycopg connection for psycopg_pool and the queue."""

    table: _Table
    closed = False

    @classmethod
    def connect(cls, *_args, **_kwargs):
        return cls()

    def __init__(self) -> None:
        self.ident = next(_IDS)
        self.pending: dict[str, dict] = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_exc):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False

    def cursor(self):
        return _Cursor(self)

    def commit(self) -> None:
        with self.table.lock:
            self.table.rows.update(self.pending)
            if self.pending:
                self.table.log.append((self.ident, "commit"))
        self.pending.clear()

    def rollback(self) -> None:
        self.pending.clear()

    def close(self) -> None:
        self.closed = True


def _pool(table: _Table, size: int):
    psycopg = pytest.importorskip("psycopg")
    psycopg_pool = pytest.importorskip("psycopg_pool")
    pgconn = SimpleNamespace(transaction_status=psycopg.pq.TransactionStatus.IDLE)
    connection = type("Connection", (_Connection,), {"table": table, "pgconn": pgconn})
    return psycopg_pool.ConnectionPool(connection_class=connection, min_size=1, max_size=size, timeout=0.5,
                                       open=False)


def _on_the_pool(svc, monkeypatch, pool) -> None:  # noqa: F811
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository

    monkeypatch.setattr(svc, "jobs", PostgresDocumentJobRepository(pool, ensure_schema=False))


@pytest.mark.parametrize("size", [1, 2])
def test_an_older_builds_version_is_recorded_on_a_pool_of_any_size(svc, monkeypatch, size):  # noqa: F811
    record, job = _legacy_in_place(svc)
    table = _Table()
    table.add(record, job)
    with _pool(table, size) as pool:
        pool.wait(timeout=5)
        _on_the_pool(svc, monkeypatch, pool)
        settled = svc._settle_publication(TENANT, record.id, job.version_id)
    assert settled is not None and settled.attempt is None
    assert table.rows[str(job.id)]["manifest_sha256"] == settled.sha256  # committed
    assert _space(svc).recorded_manifest(document_id=record.id, version_id=job.version_id,
                                         publication=settled) is not None
    # One connection, one transaction: the lock, the re-reads and the record, then its commit.
    assert len({ident for ident, _kind in table.log}) == 1, table.log
    kinds = [kind for _ident, kind in table.log]
    assert kinds[:3] == ["set", "lock", "read"] and kinds[-1] == "commit" and "record" in kinds, kinds


def test_a_version_with_no_parse_is_settled_on_one_connection_and_said_after(svc, monkeypatch, caplog):  # noqa: F811
    record, job = _legacy_in_place(svc)
    _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id).unlink()
    table = _Table()
    table.add(record, job)
    looked_up: list[bool] = []
    real = svc.repository.get_version

    def get_version(**kwargs):
        from kazma_core.documents import jobs_pg

        looked_up.append(getattr(jobs_pg._HELD, "guard", None) is not None)
        return real(**kwargs)

    monkeypatch.setattr(svc.repository, "get_version", get_version)
    with _pool(table, 1) as pool:
        pool.wait(timeout=5)
        _on_the_pool(svc, monkeypatch, pool)
        with caplog.at_level("WARNING", logger="kazma_core.documents.ingestion"):
            assert svc._settle_publication(TENANT, record.id, job.version_id) is None
    assert table.rows[str(job.id)]["unresolved_reason"] == "no_parse"
    assert len({ident for ident, _kind in table.log}) == 1, table.log
    # The source is looked up for what is said -- after the guard let go.
    assert looked_up == [False]
    assert "Retry on the Documents page rebuilds it" in caplog.text


def test_two_publishers_at_once_each_hold_one_connection_of_two(svc, monkeypatch):  # noqa: F811
    from kazma_core.documents.knowledge import DocumentKnowledgeAdapter

    lock = DocumentKnowledgeAdapter.publication_lock
    first, first_job = _legacy_in_place(svc)
    for n in range(10):  # two documents of different in-process (striped) locks
        second, second_job = _legacy_in_place(svc, text=f"Second note {n} March")
        if lock(TENANT, first.id) is not lock(TENANT, second.id):
            break
    table = _Table()
    table.add(first, first_job)
    table.add(second, second_job)
    table.barrier = threading.Barrier(2)
    results: dict[str, object] = {}

    def publish(record, job) -> None:
        try:
            results[str(job.id)] = svc._settle_publication(TENANT, record.id, job.version_id)
        except Exception as exc:  # noqa: BLE001 - the test reads it
            results[str(job.id)] = exc

    with _pool(table, 2) as pool:
        pool.wait(timeout=5)
        _on_the_pool(svc, monkeypatch, pool)
        threads = [threading.Thread(target=publish, args=pair) for pair in ((first, first_job), (second, second_job))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
    for job in (first_job, second_job):
        settled = results[str(job.id)]
        assert not isinstance(settled, BaseException), settled
        assert settled is not None and table.rows[str(job.id)]["manifest_sha256"] == settled.sha256
    assert len({ident for ident, _kind in table.log}) == 2, table.log
