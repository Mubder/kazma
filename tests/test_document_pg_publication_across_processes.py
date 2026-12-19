"""On Postgres: two processes never publish different parses of one version,
and a version that needs reprocessing is restored still needing it.

Recheck 6 proved, on one Postgres database and one shared file store:

* A3 (PARTLY): the publication lock of round six held within one process
  only. A first reader re-read the version's record and paused before its
  move; another process completed a newer job of the version and published
  it; the first then moved its older parse over the newer one. The next read
  answered "not ready" (the newer job's staged parse was gone).
* B2 (High): a version that needed reprocessing (its verified staged parse
  and the parse in place disagreed) was backed up with real ``pg_dump``;
  the backup copied only the parse in place. ``--accept-unproven-inventory``
  restored it, the restored store recorded the disputed parse and served it.

The rules now: every re-read of a version's record and move of its manifest
holds the document's lock in its process AND a transaction-scoped advisory
lock in the database (``jobs_pg.publication_guard``); a version found
ambiguous is settled once, why stored in its job's row (the dump carries
it); the opt-in takes only an older build's backup; and a restore checks
each restored version stands as the backup's inventory says.

Each process is a real one (``spawn``), on a private database of the server
``KAZMA_DATABASE_URL`` names (``KAZMA_TEST_ALLOW_REAL_DB=1``); the backup
cases need ``pg_dump`` / ``pg_restore`` (PATH, or ``KAZMA_DB_CONTAINER``).

Negative control: with the database lock taken out of both processes, the
same schedule reproduces the recheck's failure.

Recheck 7 (R7-1, High): the guard held a connection for its lock while the
record re-read inside it checked out another, so a shared pool of ONE
connection (``KAZMA_PG_POOL_MAX=1``) never published or settled an older
build's version, and two publishers at once with two connections each waited
for a third. Now the lock and the statements inside it share the guard's one
connection and transaction: an older build's versions are recorded, or
settled as needing reprocessing, at pool sizes 1 and 2, two at once at 2.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import threading
import time
import traceback
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_document_backup_digests import _manifest
from tests.test_document_pg_backup_restore import _BODY, _bootstrap, _drain, _service, _upload, databases  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.real_docker]

NEWER = "Newer rendering 5 March"


# ── helpers run inside child processes (each with its own database URL) ───


def _parses_as(svc, text: str) -> None:
    from kazma_core.documents.models import BlockType, DocumentBlock, DocumentPage, Provenance

    svc.service.parse_ingested_blob = lambda _path, **_kw: SimpleNamespace(
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, text),)),),
        provenance=Provenance(source="note.txt", parser="stand-in", parser_version="1"),
        schema_version="1.0", metadata={"language": "en"},
    )


def _unguarded(svc) -> None:
    """The round-six build: the publication lock of this process only."""
    svc.jobs.publication_guard = lambda **_kwargs: nullcontext()


def _first_cut_short(dsn: str, root: str, tenant: str) -> dict:
    """An upload whose job is ready and recorded, its publication cut short:
    its parse is staged only, published at the first read."""
    _bootstrap(dsn)
    from kazma_core.documents.models import DocumentJobState

    svc = _service(root)
    try:
        record = _upload(svc, tenant, _BODY)
        svc._publish_manifest = lambda *_a, **_k: (_ for _ in ()).throw(OSError("crash"))
        asyncio.run(_drain(svc, tenant))
        job = svc.jobs.get(tenant_id=tenant, job_id=record.job_id)
        assert job.state is DocumentJobState.READY and job.publication is not None
        return {"doc": str(record.document_id), "ver": str(job.version_id), "job": str(job.id)}
    finally:
        svc.close()


def _hold_then_move(dsn: str, root: str, tenant: str, doc: str, guarded: bool, paused, go) -> str:
    """A first read whose publication re-read the record, then paused right
    before its move until the parent says go."""
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import DocumentIngestionError
    from kazma_core.documents.storage import SpaceStorage

    svc = _service(root)
    try:
        if not guarded:
            _unguarded(svc)
        move = SpaceStorage.publish_staged_manifest
        moves: list[int] = []

        def held(self, **kwargs):
            if not moves:  # the first move only
                moves.append(1)
                paused.set()
                if not go.wait(300):
                    raise RuntimeError("never told to go on")
            return move(self, **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(SpaceStorage, "publish_staged_manifest", held)
            try:
                return svc.get_content(tenant_id=tenant, actor_id="alice", document_id=doc)["text"]
            except DocumentIngestionError as exc:
                return exc.code
    finally:
        svc.close()


def _publish_newer(dsn: str, root: str, tenant: str, doc: str, ver: str, guarded: bool) -> str:
    """Another process: a newer job of the same version, run to ready and
    published, then read."""
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import DocumentIngestionError
    from kazma_core.documents.models import DocumentJobState

    svc = _service(root)
    try:
        if not guarded:
            _unguarded(svc)
        _parses_as(svc, NEWER)
        second = svc.jobs.enqueue(tenant_id=tenant, workspace_id="w", document_id=doc, version_id=ver,
                                  idempotency_key="again", actor_id="alice")
        for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
            second = svc.jobs.transition(tenant_id=tenant, job_id=second.id, expected_state=second.state,
                                         expected_version=second.version, new_state=state)
        asyncio.run(_drain(svc, tenant))
        try:
            return svc.get_content(tenant_id=tenant, actor_id="alice", document_id=doc)["text"]
        except DocumentIngestionError as exc:
            return exc.code
    finally:
        svc.close()


def _read(dsn: str, root: str, tenant: str, doc: str, ver: str) -> dict:
    """What a third process reads once both are done."""
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import DocumentIngestionError

    svc = _service(root)
    try:
        ready = svc.jobs.ready_parse(tenant_id=tenant, document_id=doc, version_id=ver)
        place = svc.storage.for_space(tenant).locate_manifest(document_id=doc, version_id=ver)
        held = place.is_file() and ready.publication is not None and ready.publication.holds(place.read_bytes())
        try:
            text = svc.get_content(tenant_id=tenant, actor_id="alice", document_id=doc)["text"]
        except DocumentIngestionError as exc:
            text = exc.code
        return {"job": str(ready.job_id), "held": held, "text": text}
    finally:
        svc.close()


def _conflicted(dsn: str, root: str, tenant: str, settle: bool) -> dict:
    """A ready version as an older build left it, as recheck 6 made it: no
    record, its verified parse staged, a different whole parse in place.
    With *settle*, read once (the evidence rule decides, and stores why)."""
    _bootstrap(dsn)
    psycopg = pytest.importorskip("psycopg")

    svc = _service(root)
    try:
        record = _upload(svc, tenant, _BODY)
        asyncio.run(_drain(svc, tenant))
        doc, job = str(record.document_id), str(record.job_id)
        with psycopg.connect(dsn) as conn:
            ver, attempt = conn.execute(
                "UPDATE document_jobs SET published_attempt = NULL, manifest_sha256 = '' WHERE id = %s "
                "RETURNING version_id, attempt", (job,)).fetchone()
        place = svc.storage.for_space(tenant).locate_manifest(document_id=doc, version_id=ver)
        place.with_name(f"{ver}.{job}.{attempt}.staged.json").write_bytes(place.read_bytes())
        place.write_text(json.dumps(_manifest(doc, str(ver), "Conflicting older version 8 March")), encoding="utf-8")
        reason = svc.reprocessing_needed(tenant, doc, ver)["reason"] if settle else None
        return {"doc": doc, "ver": str(ver), "job": job, "reason": reason}
    finally:
        svc.close()


def _after_restore(dsn: str, root: str, tenant: str, doc: str, ver: str, job: str) -> dict:
    """The restored store: what it says of the version, what it reads, and
    what it reads after a real reprocess (Retry, then the worker)."""
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import DocumentIngestionError

    def read() -> str:
        try:
            return svc.get_content(tenant_id=tenant, actor_id="alice", document_id=doc)["text"]
        except DocumentIngestionError as exc:
            return exc.code

    svc = _service(root)
    try:
        need = svc.reprocessing_needed(tenant, doc, ver)
        before = read()
        svc.retry_job(tenant_id=tenant, actor_id="alice", job_id=job)
        asyncio.run(_drain(svc, tenant))
        return {"need": need, "before": before, "after": read()}
    finally:
        svc.close()


_SECOND = b"Second note, signed 9 March.\n"
_THIRD = b"Third note, its parse lost.\n"


def _older_builds_versions(dsn: str, root: str, tenant: str) -> list[dict]:
    """Three versions an older build made ready (their jobs ready, no
    record): two with their parse in place, the third with none left."""
    _bootstrap(dsn)
    psycopg = pytest.importorskip("psycopg")

    from kazma_core.documents.knowledge import DocumentKnowledgeAdapter

    svc = _service(root)
    try:
        first = _upload(svc, tenant, _BODY)
        # The two read at once take different in-process document locks
        # (striped), so only the database's lock and pool are between them.
        lock = DocumentKnowledgeAdapter.publication_lock
        for n in range(10):
            second = _upload(svc, tenant, _SECOND + str(n).encode())
            if lock(tenant, first.document_id) is not lock(tenant, second.document_id):
                break
        records = [first, second, _upload(svc, tenant, _THIRD)]
        asyncio.run(_drain(svc, tenant))
        made = []
        with psycopg.connect(dsn) as conn:
            for record in records:
                ver = conn.execute(
                    "UPDATE document_jobs SET published_attempt = NULL, manifest_sha256 = '' WHERE id = %s "
                    "RETURNING version_id", (str(record.job_id),)).fetchone()[0]
                made.append({"doc": str(record.document_id), "ver": str(ver), "job": str(record.job_id)})
        svc.storage.for_space(tenant).locate_manifest(document_id=made[2]["doc"], version_id=made[2]["ver"]).unlink()
        return made
    finally:
        svc.close()


def _read_on_a_pool_of(dsn: str, root: str, tenant: str, made: list[dict], size: int) -> dict:
    """The versions read by a store whose shared pool holds *size*
    connections (checkouts give up after a second): the first two at once
    when there are two, both holding their guard together."""
    os.environ.update(KAZMA_PG_POOL_MAX=str(size), KAZMA_PG_POOL_MIN="1", KAZMA_PG_POOL_TIMEOUT="1")
    _bootstrap(dsn)
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents.ingestion import DocumentIngestionError
    from kazma_core.documents.storage import SpaceStorage

    def read(doc: str) -> str:
        try:
            return svc.get_content(tenant_id=tenant, actor_id="alice", document_id=doc)["text"]
        except DocumentIngestionError as exc:
            return exc.code

    svc = _service(root)
    try:
        assert svc.jobs._pool._max_size == size
        texts: dict[str, str] = {}
        if size >= 2:
            together = threading.Barrier(2)
            listed = SpaceStorage.in_place_manifests

            def held_together(self, **kwargs):
                together.wait(timeout=20)  # both publications hold their guard here
                return listed(self, **kwargs)

            def run(doc: str) -> None:
                try:
                    texts[doc] = read(doc)
                except Exception as exc:  # noqa: BLE001 - reported to the parent
                    texts[doc] = repr(exc)

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(SpaceStorage, "in_place_manifests", held_together)
                threads = [threading.Thread(target=run, args=(item["doc"],)) for item in made[:2]]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(120)
        else:
            for item in made[:2]:
                texts[item["doc"]] = read(item["doc"])
        need = svc.reprocessing_needed(tenant, made[2]["doc"], made[2]["ver"])
        third = read(made[2]["doc"])
    finally:
        svc.close()
    with psycopg.connect(dsn) as conn:
        rows = {str(row[0]): (row[1], row[2]) for row in conn.execute(
            "SELECT id, manifest_sha256, unresolved_reason FROM document_jobs WHERE id = ANY(%s)",
            ([item["job"] for item in made],)).fetchall()}
    return {"texts": [texts.get(item["doc"]) for item in made[:2]], "need": need, "third": third, "rows": rows}


def _child(name: str, args: tuple, queue) -> None:
    try:
        queue.put(("ok", globals()[name](*args)))
    except BaseException:  # noqa: BLE001 - reported to the parent
        queue.put(("error", traceback.format_exc()))


def _start(ctx, name: str, *args):
    queue = ctx.Queue()
    process = ctx.Process(target=_child, args=(name, args, queue))
    process.start()
    return process, queue


def _finish(started, timeout: float = 300):
    process, queue = started
    process.join(timeout)
    if process.is_alive():
        process.kill()
        process.join(10)
        pytest.fail("a child process did not finish")
    status, value = queue.get(timeout=10)
    process.close()
    assert status == "ok", value
    return value


def _run_child(name: str, *args):
    return _finish(_start(multiprocessing.get_context("spawn"), name, *args))


# ── a private database (no pg_dump needed) ─────────────────────────────────


@pytest.fixture
def database():
    psycopg = pytest.importorskip("psycopg")
    base = os.environ.get("KAZMA_DATABASE_URL", "")
    if not base or os.environ.get("KAZMA_TEST_ALLOW_REAL_DB") != "1":
        pytest.skip("Postgres not configured")
    prefix, _, _ = base.rpartition("/")
    name = f"kazma_replica_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield f"{prefix}/{name}"
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _wait_for_the_newer_job(dsn: str, tenant: str, first: dict, *, within: float = 240) -> None:
    psycopg = pytest.importorskip("psycopg")

    deadline = time.monotonic() + within
    with psycopg.connect(dsn, autocommit=True) as conn:
        while time.monotonic() < deadline:
            row = conn.execute(
                "SELECT id FROM document_jobs WHERE tenant_id = %s AND version_id = %s AND state = 'ready' "
                "ORDER BY updated_at DESC, id DESC LIMIT 1", (tenant, first["ver"])).fetchone()
            if row is not None and str(row[0]) != first["job"]:
                return
            time.sleep(0.2)
    pytest.fail("the other process never made its job ready")


def _appears(path: Path, *, within: float) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if path.is_file():
            return True
        time.sleep(0.2)
    return path.is_file()


# ── A3: one version, two processes ─────────────────────────────────────────


@pytest.mark.parametrize("guarded", [True, False], ids=["database_lock", "control_process_lock_only"])
def test_a_paused_reader_never_moves_an_older_parse_over_a_newer_one(tmp_path, database, guarded):
    from kazma_core.documents.storage import ContentAddressedStorage

    root = str(tmp_path / "shared")
    tenant = f"replica-{uuid.uuid4().hex[:8]}"
    first = _run_child("_first_cut_short", database, root, tenant)
    place = ContentAddressedStorage(Path(root)).for_space(tenant).manifest_path(
        document_id=first["doc"], version_id=first["ver"])
    assert not place.exists()  # staged only: the first read publishes it
    ctx = multiprocessing.get_context("spawn")
    paused, go = ctx.Event(), ctx.Event()
    holder = _start(ctx, "_hold_then_move", database, root, tenant, first["doc"], guarded, paused, go)
    newer = None
    try:
        assert paused.wait(240), "the first reader never reached its move"
        newer = _start(ctx, "_publish_newer", database, root, tenant, first["doc"], first["ver"], guarded)
        _wait_for_the_newer_job(database, tenant, first)
        # The newer job is ready and publishing now; the first reader still
        # holds its re-read record, paused before its move.
        appeared = _appears(place, within=5 if guarded else 120)
    finally:
        go.set()
    _finish(holder)
    newer_read = _finish(newer) if newer is not None else None
    after = _run_child("_read", database, root, tenant, first["doc"], first["ver"])
    assert after["job"] != first["job"]  # the newer job is the version's one published job
    if guarded:
        assert not appeared, "a publication moved a manifest while another process held the version"
        assert NEWER in newer_read
        assert after["held"] and NEWER in after["text"]
    else:
        # The recheck's failure: the newer parse was published, then replaced
        # by the older one, and the version reads as not ready.
        assert appeared
        assert not after["held"] and after["text"] == "not_ready"


# ── B2: needs reprocessing, through a real backup and restore ──────────────


def test_a_version_that_needs_reprocessing_is_restored_still_needing_it(tmp_path, databases):  # noqa: F811
    from kazma_core.documents import backup_pg

    tenant = f"need-{uuid.uuid4().hex[:8]}"
    source = tmp_path / "source"
    made = _run_child("_conflicted", databases["source"], str(source), tenant, True)
    assert made["reason"] == "in_place_differs"
    report = backup_pg.perform_pg_document_backup(dsn=databases["source"], storage_root=source,
                                                  dest_dir=tmp_path / "backups")
    assert report["ok"], report.get("verification") or report.get("error")
    assert report["verification"]["unresolved"] == [f"{made['doc']}/{made['ver']}"]
    folder = Path(report["path"])
    assert not list(folder.rglob("*.staged.json"))  # the parse that disagreed is not in a backup
    target = tmp_path / "target"
    assert backup_pg.restore_pg_document_backup(folder, target_dsn=databases["target"], storage_root=target)["ok"]
    after = _run_child("_after_restore", databases["target"], str(target), tenant, made["doc"], made["ver"],
                       made["job"])
    assert after["need"]["reason"] == "in_place_differs" and after["need"]["source_stored"]
    assert after["before"] == "not_ready"
    # A real reprocess, from the original the backup holds, resolves it.
    assert _BODY.decode().strip() in after["after"]


def test_a_current_backup_of_a_version_never_settled_is_refused_even_when_asked(tmp_path, databases):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents import backup_pg

    tenant = f"need-{uuid.uuid4().hex[:8]}"
    source = tmp_path / "source"
    _run_child("_conflicted", databases["source"], str(source), tenant, False)  # never read: not settled
    report = backup_pg.perform_pg_document_backup(dsn=databases["source"], storage_root=source,
                                                  dest_dir=tmp_path / "backups")
    folder = Path(report["path"])
    checked = backup_pg.verify_pg_document_backup(folder)
    assert checked["usable"] and checked["problems"] == ["unrecorded_publication"], checked
    for asked in (False, True):
        target = tmp_path / f"target-{asked}"
        with pytest.raises(RuntimeError, match="failed verification"):
            backup_pg.restore_pg_document_backup(folder, target_dsn=databases["target"], storage_root=target,
                                                 accept_unproven_inventory=asked)
        assert not target.exists()
    with psycopg.connect(databases["target"]) as conn:
        assert conn.execute("SELECT to_regclass('document_jobs')").fetchone()[0] is None


# ── R7-1: a shared pool of one connection, and two at once with two ────────


@pytest.mark.parametrize("size", [1, 2])
def test_an_older_builds_versions_settle_on_a_pool_of_one_or_two_connections(tmp_path, database, size):
    root = str(tmp_path / "store")
    tenant = f"pool-{uuid.uuid4().hex[:8]}"
    made = _run_child("_older_builds_versions", database, root, tenant)
    after = _run_child("_read_on_a_pool_of", database, root, tenant, made, size)
    assert _BODY.decode().strip() in after["texts"][0], after
    assert _SECOND.decode().strip() in after["texts"][1], after
    assert after["need"]["reason"] == "no_parse" and after["need"]["source_stored"], after
    assert after["third"] == "not_ready"
    # Each settlement was committed: two records, one reason.
    first, second, third = (after["rows"][item["job"]] for item in made)
    assert len(first[0]) == 64 and first[1] == "" and len(second[0]) == 64 and second[1] == ""
    assert third == ("", "no_parse")
