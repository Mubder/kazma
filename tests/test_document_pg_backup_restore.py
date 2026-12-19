"""Coordinated Postgres + content backup restores a working document store.

2026-10-13 (F06). The drill, on a real Postgres server, in private databases
(the shared test database holds other tests' rows whose content lives in
other folders):

* the source holds a ready document shared with bob, a deleted document, a
  queued document, a document whose worker holds a lease, and an intake that
  died half-way (a real killed process);
* the backup runs while another writer changes the source (a new grant after
  the snapshot): the restored database must not contain it, and its row
  counts must equal the snapshot's;
* the restore goes into an empty database and storage root; a new service
  rolls the dead intake back, takes over the expired lease, drives every job
  to ready and serves the content under the original ACL with the original
  job history.

RTO (restore + start + every job ready) is measured and recorded, not
asserted against a target: it is this machine's number for this fixture.
Negative control: the same backup with the snapshot dropped from the dump is
caught by the restore's row-count check.

Needs ``KAZMA_DATABASE_URL`` + ``KAZMA_TEST_ALLOW_REAL_DB=1`` and pg_dump /
pg_restore (PATH, or ``KAZMA_DB_CONTAINER`` for ``docker exec``); skips
otherwise -- a skip is not evidence.
"""

from __future__ import annotations

import asyncio
import io
import json
import multiprocessing
import os
import time
import traceback
import uuid
from pathlib import Path

import pytest

from tests._pg_child import use_database

# real_docker: pg_dump/pg_restore through ``docker exec`` when KAZMA_DB_CONTAINER names one.
pytestmark = [pytest.mark.postgres, pytest.mark.real_docker]

_KILLED = 137
_BODY = b"Coordinated restore source text.\n"


# ── helpers run inside child processes (each with its own database URL) ───

def _bootstrap(dsn: str) -> None:
    """This child on *dsn*: the pool and settings it opened before let go (tests/_pg_child.py)."""
    use_database(dsn)


def _service(root: str):
    from kazma_core.documents.config import DocumentConfig
    from kazma_core.documents.ingestion import DocumentIngestionService

    svc = DocumentIngestionService(config=DocumentConfig(
        storage_root=Path(root), security_malware_scan="off", security_local_salvage=False, ocr_enabled=False,
    ))
    assert getattr(svc.repository, "backend_name", None) == "postgres"
    assert "Postgres" in type(svc.jobs).__name__
    return svc


def _upload(svc, tenant: str, body: bytes):
    return svc.ingest_stream(io.BytesIO(body), filename="note.txt", tenant_id=tenant,
                             actor_id="alice", workspace_id="w")


async def _drain(svc, tenant: str) -> None:
    from kazma_core.documents.worker import DocumentWorker

    worker = DocumentWorker(svc.jobs, svc.stage_handlers())
    for _ in range(50):
        claimed = svc.jobs.claim_next(owner="drill", lease_seconds=120, tenant_id=tenant)
        if claimed is None:
            return
        await worker._process_claimed(claimed, "drill")


def _build_source(dsn: str, root: str, tenant: str) -> dict:
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import SYSTEM_ACTOR

    svc = _service(root)
    try:
        ready = _upload(svc, tenant, _BODY)
        deleted = _upload(svc, tenant, b"Deleted before the backup.\n")
        asyncio.run(_drain(svc, tenant))
        svc.repository.grant_access(tenant_id=tenant, document_id=ready.document_id,
                                    actor_id="alice", principal_id="bob", permission="read")
        svc.repository.tombstone_document(tenant_id=tenant, document_id=deleted.document_id,
                                          actor_id="alice", reason="drill")
        queued = _upload(svc, tenant, b"Queued at backup time.\n")
        leased = _upload(svc, tenant, b"Leased by a worker at backup time.\n")
        claimed = svc.jobs.claim_next(owner="source-worker", lease_seconds=3600, tenant_id=tenant)
        assert claimed is not None and str(claimed.id) in {str(queued.job_id), str(leased.job_id)}
        events = svc.job_events(tenant_id=tenant, job_id=ready.job_id, actor_id=SYSTEM_ACTOR)
        return {
            "ready": [str(ready.document_id), str(ready.job_id)],
            "deleted": str(deleted.document_id),
            "queued": [str(queued.document_id), str(queued.job_id)],
            "leased": [str(leased.document_id), str(leased.job_id)],
            "claimed": str(claimed.id),
            "events": events,
        }
    finally:
        svc.close()


def _crash_intake(dsn: str, root: str, tenant: str) -> None:
    _bootstrap(dsn)
    svc = _service(root)
    real = svc.repository.create_document

    def create_then_die(*args, **kwargs):
        real(*args, **kwargs)
        os._exit(_KILLED)

    svc.repository.create_document = create_then_die
    _upload(svc, tenant, b"An intake that never finished.\n")
    os._exit(3)


def _backup(dsn: str, root: str, dest: str, tenant: str, ready_doc: str, keep_snapshot: bool) -> dict:
    _bootstrap(dsn)
    from kazma_core.db.postgres_pool import get_postgres_pool
    from kazma_core.documents.backup_pg import perform_pg_document_backup
    from kazma_core.documents.repository_pg import PostgresDocumentRepository
    from kazma_core.migration.pg_bridge import dump_database

    writer = PostgresDocumentRepository(get_postgres_pool(), tenant_quota_bytes=10**9)

    def dump_during_a_write(dsn_, out, *, tables, snapshot):
        # Another writer changes the source after the snapshot was taken.
        writer.grant_access(tenant_id=tenant, document_id=ready_doc, actor_id="alice",
                            principal_id="dave", permission="read")
        return dump_database(dsn_, out, tables=tables, snapshot=snapshot if keep_snapshot else None)

    return perform_pg_document_backup(dsn=dsn, storage_root=root, dest_dir=dest, dump=dump_during_a_write)


def _resume(dsn: str, root: str, tenant: str, ids: dict) -> dict:
    _bootstrap(dsn)
    from kazma_core.documents.ingestion import SYSTEM_ACTOR
    from kazma_core.documents.jobs import DocumentJobState
    from kazma_core.documents.repository import DocumentAccessError

    started = time.monotonic()
    svc = _service(root)  # startup recovery runs here
    try:
        admission = svc.admissions.snapshot(tenant_id=tenant)
        titles = sorted(d["document_id"] for d in svc.list_documents(tenant_id=tenant, actor_id="alice"))
        ready_doc, ready_job = ids["ready"]
        readable = {}
        for actor in ("alice", "bob", "carol", "dave"):
            try:
                text = svc.get_content(tenant_id=tenant, document_id=ready_doc, actor_id=actor, fence=False)["text"]
                readable[actor] = _BODY.decode().strip() in text
            except DocumentAccessError:
                readable[actor] = False
        first_readable = time.monotonic() - started
        svc.jobs.recover_expired_leases(tenant_id=tenant)
        asyncio.run(_drain(svc, tenant))
        states = {
            name: svc.job_status(tenant_id=tenant, job_id=ids[name][1], actor_id=SYSTEM_ACTOR)["state"]
            for name in ("ready", "queued", "leased")
        }
        return {
            "admission": admission,
            "documents": titles,
            "readable": readable,
            "states": states,
            "events_equal": svc.job_events(tenant_id=tenant, job_id=ready_job, actor_id=SYSTEM_ACTOR) == ids["events"],
            "deleted_hidden": ids["deleted"] not in titles,
            "first_readable_seconds": round(first_readable, 3),
            "all_ready_seconds": round(time.monotonic() - started, 3),
            "ready_state": DocumentJobState.READY.value,
        }
    finally:
        svc.close()


def _child(name: str, args: tuple, queue) -> None:
    try:
        queue.put(("ok", globals()[name](*args)))
    except BaseException:  # noqa: BLE001 - reported to the parent
        queue.put(("error", traceback.format_exc()))


def _run(name: str, *args, expect_exit: int | None = None):
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    child = ctx.Process(target=_child, args=(name, args, queue))
    child.start()
    child.join(timeout=300)
    if child.is_alive():
        child.kill()
        child.join(10)
        pytest.fail(f"{name} did not finish")
    code = child.exitcode
    child.close()
    if expect_exit is not None:
        assert code == expect_exit, f"{name} exited {code}"
        return None
    status, value = queue.get(timeout=10)
    assert status == "ok", value
    return value


# ── the drill ──────────────────────────────────────────────────────────────

@pytest.fixture
def databases():
    psycopg = pytest.importorskip("psycopg")
    base = os.environ.get("KAZMA_DATABASE_URL", "")
    if not base or os.environ.get("KAZMA_TEST_ALLOW_REAL_DB") != "1":
        pytest.skip("Postgres not configured")
    from kazma_core.migration.pg_bridge import PgToolNotFound, resolve_pg_dump, resolve_pg_restore

    try:
        resolve_pg_dump()
        resolve_pg_restore()
    except PgToolNotFound:
        pytest.skip("pg_dump/pg_restore not available")
    prefix, _, _ = base.rpartition("/")
    names = {role: f"kazma_drill_{role}_{uuid.uuid4().hex[:10]}" for role in ("source", "target")}
    with psycopg.connect(base, autocommit=True) as admin:
        for name in names.values():
            admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield {role: f"{prefix}/{name}" for role, name in names.items()}
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            for name in names.values():
                admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _prepare(tmp_path, databases):
    tenant = f"drill-{uuid.uuid4().hex[:8]}"
    source_root = tmp_path / "source"
    ids = _run("_build_source", databases["source"], str(source_root), tenant)
    _run("_crash_intake", databases["source"], str(source_root), tenant, expect_exit=_KILLED)
    return tenant, source_root, ids


def test_coordinated_backup_restores_a_working_store(tmp_path, databases, record_property):
    from kazma_core.documents.backup_pg import restore_pg_document_backup, verify_pg_document_backup

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    assert report["ok"], report
    assert verify_pg_document_backup(report["path"])["ok"]
    assert report["table_counts"]["document_intake_reservations"] >= 1
    target_root = tmp_path / "target"
    started = time.monotonic()
    restored = restore_pg_document_backup(report["path"], target_dsn=databases["target"], storage_root=target_root)
    assert restored["expired_leases"] == 1
    assert restored["restored_reservations"] >= 1
    outcome = _run("_resume", databases["target"], str(target_root), tenant, ids)
    rto = time.monotonic() - started

    assert outcome["admission"]["pending"] == 0 and outcome["admission"]["stranded"] == 0
    assert sorted(outcome["documents"]) == sorted([ids["ready"][0], ids["queued"][0], ids["leased"][0]])
    assert outcome["deleted_hidden"]
    assert outcome["readable"] == {"alice": True, "bob": True, "carol": False, "dave": False}
    assert outcome["states"] == {"ready": "ready", "queued": "ready", "leased": "ready"}
    assert outcome["events_equal"]

    evidence = {
        "snapshot_at": report["snapshot_at"],
        "backup_seconds": report["duration_seconds"],
        "restore": restored["timings"],
        "first_readable_seconds": outcome["first_readable_seconds"],
        "all_jobs_ready_seconds": outcome["all_ready_seconds"],
        "rto_seconds": round(rto, 3),
        "table_counts": restored["table_counts"],
    }
    record_property("pg_restore_drill", json.dumps(evidence, sort_keys=True))


def test_without_the_snapshot_the_restore_catches_a_torn_dump(tmp_path, databases):
    # Negative control: the dump taken outside the snapshot carries the grant
    # written after it; the restore's row-count check refuses the result.
    from kazma_core.documents.backup_pg import restore_pg_document_backup

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], False)
    assert report["ok"], report  # the files and checksums alone look fine
    with pytest.raises(RuntimeError, match="row counts differ"):
        restore_pg_document_backup(report["path"], target_dsn=databases["target"], storage_root=tmp_path / "target")


def test_a_restore_never_merges_into_a_store_that_has_data(tmp_path, databases):
    from kazma_core.documents.backup_pg import restore_pg_document_backup

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    with pytest.raises(RuntimeError, match="already has document tables"):
        restore_pg_document_backup(report["path"], target_dsn=databases["source"], storage_root=tmp_path / "empty")
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "something").write_text("x", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not empty"):
        restore_pg_document_backup(report["path"], target_dsn=databases["target"], storage_root=occupied)


def test_a_ready_manifest_removed_with_its_entries_fails_verification(tmp_path, databases):
    """Recheck 4, D5: a backup made with real ``pg_dump`` records the ready
    inventory bound to its dump, and verification requires each ready
    version's manifest -- the backup's own list of required objects is not
    trusted alone. Removing a ready manifest with its required and checksum
    entries made such a backup verify."""
    import hashlib

    from kazma_core.documents.backup import _queue_inventory_digest
    from kazma_core.documents.backup_pg import verify_pg_document_backup

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    assert report["ok"], report
    folder = Path(report["path"])
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["jobs_backend"] == "postgres"
    assert manifest["ready_count"] == len(manifest["ready_versions"]) >= 1
    assert manifest["queue_inventory_sha256"] == _queue_inventory_digest(manifest, snapshot_entry="documents.pgdump")
    rel = next(r for r in manifest["required"] if "manifests/" in r and ids["ready"][0] in r)
    ready_row = next(row for row in manifest["ready_versions"] if row[1] == ids["ready"][0])
    assert ready_row[3] == manifest["checksums"][rel] == hashlib.sha256((folder / rel).read_bytes()).hexdigest()
    (folder / rel).unlink()
    manifest["required"].remove(rel)
    del manifest["checksums"][rel]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    checked = verify_pg_document_backup(folder)
    # Said missing at the place the version's manifest is looked for first.
    assert checked["ok"] is False and any(rel.endswith(m.split("manifests/", 1)[1]) for m in checked["missing"]
                                          if "manifests/" in m), checked


def test_a_current_backup_missing_part_of_its_inventory_is_never_restored(tmp_path, databases):
    """Recheck 5, A6: a real backup lost its ready manifest with its two
    entries, then ``ready_versions`` and ``queue_inventory_sha256``, keeping
    ``jobs_backend`` and ``ready_count``. ``--accept-unproven-inventory``
    restored it and reported success with a ready job whose file was not
    there. It is a current backup, not an older build's: always refused."""
    psycopg = pytest.importorskip("psycopg")

    from kazma_core.documents.backup_pg import restore_pg_document_backup, verify_pg_document_backup

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    assert report["ok"], report
    folder = Path(report["path"])
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    rel = next(r for r in manifest["required"] if "manifests/" in r and ids["ready"][0] in r)
    (folder / rel).unlink()
    manifest["required"].remove(rel)
    del manifest["checksums"][rel]
    del manifest["ready_versions"], manifest["queue_inventory_sha256"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    checked = verify_pg_document_backup(folder)
    assert checked["ok"] is False and checked["older_format"] is False, checked
    target = tmp_path / "target"
    with pytest.raises(RuntimeError, match="failed verification"):
        restore_pg_document_backup(folder, target_dsn=databases["target"], storage_root=target,
                                   accept_unproven_inventory=True)
    assert not target.exists()
    with psycopg.connect(databases["target"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public' "
                            "AND table_name = 'document_jobs'").fetchone()[0] == 0


def test_a_restore_whose_ready_version_lost_its_file_reports_failure(tmp_path, databases, monkeypatch):
    """Recheck 5, A6: after any restore the restored ready versions are
    checked against the files put back. A file the backup recorded and held
    but that the restore could not keep (here: removed right after it is
    copied) fails the restore instead of reporting success."""
    from kazma_core.documents import backup_pg

    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    assert report["ok"], report
    real = backup_pg.copy_object

    def copied_then_lost(src, dst, rel, **kwargs):
        result = real(src, dst, rel, **kwargs)
        if "manifests/" in rel and ids["ready"][0] in rel:
            dst.unlink()
        return result

    monkeypatch.setattr(backup_pg, "copy_object", copied_then_lost)
    with pytest.raises(RuntimeError, match="do not match the files"):
        backup_pg.restore_pg_document_backup(report["path"], target_dsn=databases["target"],
                                             storage_root=tmp_path / "target")


# ── recheck 9, R9-1: a restore owns its target, and undoes only what it made ──


def _backup_for_restore(tmp_path, databases) -> dict:
    tenant, source_root, ids = _prepare(tmp_path, databases)
    report = _run("_backup", databases["source"], str(source_root), str(tmp_path / "backups"),
                  tenant, ids["ready"][0], True)
    assert report["ok"], report
    return report


def _tables_and_rows(dsn: str) -> dict[str, int]:
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents.backup_pg import DOCUMENT_PG_TABLES

    found: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        for table in DOCUMENT_PG_TABLES:
            if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is not None:
                found[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
    return found


def test_a_failed_restore_keeps_a_document_table_another_writer_made(tmp_path, databases):
    """Another writer makes a document table, with a row, in the target
    while the restore runs (after its emptiness check). The restore drops
    nothing (``clean=False``: its own transaction fails on the table, and
    changes nothing), and its undo keeps what it cannot prove it made. On
    e5aa39188 ``--clean`` dropped and remade the table, and the undo dropped
    every document table: the row was gone."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents.backup_pg import restore_pg_document_backup
    from kazma_core.migration.pg_bridge import restore_database

    report = _backup_for_restore(tmp_path, databases)
    target = databases["target"]

    def another_writer_first(*args, **kwargs):
        with psycopg.connect(target, autocommit=True) as other:
            other.execute("CREATE TABLE document_acl (marker text)")
            other.execute("INSERT INTO document_acl VALUES ('another writer''s row')")
        return restore_database(*args, **kwargs)

    with pytest.raises(Exception) as raised:
        restore_pg_document_backup(report["path"], target_dsn=target, storage_root=tmp_path / "target",
                                   restore=another_writer_first)
    assert _tables_and_rows(target) == {"document_acl": 1}, "the restore took out a table it did not make"
    with psycopg.connect(target) as conn:
        assert conn.execute("SELECT marker FROM document_acl").fetchone()[0] == "another writer's row"
    notes = " ".join(getattr(raised.value, "__notes__", []))
    assert "kept document_acl" in notes, notes
    assert list(tmp_path.glob(".target.restore-journal*")), "an undo that kept something says so for recovery"


def test_a_restore_into_a_database_another_restore_holds_is_refused(tmp_path, databases):
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents.backup_pg import restore_pg_document_backup

    report = _backup_for_restore(tmp_path, databases)
    target = databases["target"]
    with psycopg.connect(target, autocommit=True) as holder:
        assert holder.execute("SELECT pg_try_advisory_lock(hashtextextended('kazma.documents.restore', 0))"
                              ).fetchone()[0]
        with pytest.raises(RuntimeError, match="another restore holds the target database"):
            restore_pg_document_backup(report["path"], target_dsn=target, storage_root=tmp_path / "target")
        assert _tables_and_rows(target) == {} and not (tmp_path / "target").exists()
    # The holder's session is gone: the lock with it.
    restored = restore_pg_document_backup(report["path"], target_dsn=target, storage_root=tmp_path / "target")
    assert restored["ok"]


def test_a_failed_restore_drops_exactly_its_own_tables_and_runs_again(tmp_path, databases, monkeypatch):
    """Control: a restore that fails after its database restore committed
    takes its own tables out (by identity) and its files, and the target is
    restorable again at once."""
    from kazma_core.documents import backup_pg

    report = _backup_for_restore(tmp_path, databases)
    target = databases["target"]
    real = backup_pg._restored_ready_mismatch
    monkeypatch.setattr(backup_pg, "_restored_ready_mismatch", lambda *a, **k: ["planted/mismatch"])
    with pytest.raises(RuntimeError, match="do not match"):
        backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=tmp_path / "target")
    assert _tables_and_rows(target) == {}
    assert not (tmp_path / "target").exists() and not list(tmp_path.glob(".target.restore-journal*"))
    monkeypatch.setattr(backup_pg, "_restored_ready_mismatch", real)
    assert backup_pg.restore_pg_document_backup(report["path"], target_dsn=target,
                                                storage_root=tmp_path / "target")["ok"]


def test_recovery_keeps_a_later_table_when_the_dead_runs_identities_were_never_read(tmp_path, databases,
                                                                                    monkeypatch):
    """Recheck 10, R10-2, on a real server: the restore committed and its
    tables' identities could not be read, then or in its undo; another
    writer replaced one of them before the next restore. Recovery drops
    nothing it cannot prove the dead run made -- on e5aa39188's successor it
    took the dump's names and their current identities, and dropped the
    replacement."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents import backup_pg

    report = _backup_for_restore(tmp_path, databases)
    target, root = databases["target"], tmp_path / "target"
    real = backup_pg._document_tables

    def unreadable(_dsn):
        raise psycopg.OperationalError("injected: the catalog cannot be read")

    monkeypatch.setattr(backup_pg, "_document_tables", unreadable)
    with pytest.raises(psycopg.OperationalError):
        backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
    monkeypatch.setattr(backup_pg, "_document_tables", real)
    journal = json.loads(backup_pg._root_journal(root).read_text(encoding="utf-8"))
    assert journal["phase"] == "restored" and journal["tables"] == {}, journal
    with psycopg.connect(target, autocommit=True) as other:
        other.execute("DROP TABLE document_jobs CASCADE")
        other.execute("CREATE TABLE document_jobs (marker text)")
        other.execute("INSERT INTO document_jobs VALUES ('a later writer''s table')")
    with pytest.raises(RuntimeError, match="identities were never recorded"):
        backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
    with psycopg.connect(target) as conn:
        assert conn.execute("SELECT marker FROM document_jobs").fetchone()[0] == "a later writer's table"


def test_disconnect_before_recording_oids_keeps_the_replacement_restore(tmp_path, databases, monkeypatch):
    """A lost session lets another root replace every table before the first OID read."""
    from kazma_core.documents import backup_pg

    report = _backup_for_restore(tmp_path, databases)
    target, root = databases["target"], tmp_path / "first"
    lock, read = backup_pg._lock_database, backup_pg._own_tables
    sessions = []
    winner = {}

    def take(dsn):
        sessions.append(lock(dsn))
        return sessions[-1]

    def replace_then_read(session, manifest):
        if len(sessions) == 1:
            first = backup_pg._document_tables(target)
            sessions[0].close()
            result = backup_pg.restore_pg_document_backup(
                report["path"], target_dsn=target, storage_root=tmp_path / "winner", replace_document_tables=True,
            )
            assert result["ok"]
            winner.update(backup_pg._document_tables(target))
            assert first.keys() == winner.keys() and all(first[name] != winner[name] for name in first)
        return read(session, manifest)

    monkeypatch.setattr(backup_pg, "_lock_database", take)
    monkeypatch.setattr(backup_pg, "_own_tables", replace_then_read)
    for message in ("lost its hold", "recover by hand"):
        with pytest.raises(RuntimeError, match=message) as refused:
            backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
        assert winner and backup_pg._document_tables(target) == winner
        assert _tables_and_rows(target) == report["table_counts"]
        assert json.loads(backup_pg._root_journal(root).read_text(encoding="utf-8"))["tables"] == {}
        detail = " ".join([str(refused.value), *getattr(refused.value, "__notes__", [])])
        assert "by hand" in detail and all(name in detail for name in winner)

    # An older journal could already have adopted the winner's exact OIDs.
    journal = backup_pg._root_journal(root)
    record = json.loads(journal.read_text(encoding="utf-8"))
    record["tables"] = winner
    for pending in (record, {**record, "phase": "restoring", "tables": {}}):
        journal.write_text(json.dumps(pending), encoding="utf-8")
        with pytest.raises(RuntimeError, match="identities were never recorded.*by hand"):
            backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
        assert backup_pg._document_tables(target) == winner


@pytest.mark.parametrize("takeover", [False, True, "before_counts"])
def test_worker_lease_after_restore_counts(tmp_path, databases, monkeypatch, takeover):
    """Lose the claim before or after counting, or keep it through commit."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.documents import backup_pg
    from kazma_core.documents.jobs_pg import PostgresDocumentJobRepository

    report = _backup_for_restore(tmp_path, databases)
    target = databases["target"]
    take, counts = backup_pg._lock_database, backup_pg._table_counts
    sessions, leases = [], []

    class Pool:
        def connection(self):
            return psycopg.connect(target, row_factory=psycopg.rows.dict_row)

    def lock(dsn):
        sessions.append(take(dsn))
        return sessions[-1]

    def lease(job_id):
        with psycopg.connect(target) as conn:
            return conn.execute("SELECT lease_owner, lease_expires_at, state FROM document_jobs WHERE id = %s",
                                (job_id,)).fetchone()

    def worker():
        queue = PostgresDocumentJobRepository(Pool(), ensure_schema=False)
        job = queue.claim_next(owner="winner-worker", lease_seconds=3600)
        assert job is not None
        before = lease(str(job.id))
        assert before[0] == "winner-worker" and before[1] is not None and before[2] == job.state.value
        leases.append((str(job.id), before))

    def replace_and_claim():
        sessions[0].close()
        assert backup_pg.restore_pg_document_backup(
            report["path"], target_dsn=target, storage_root=tmp_path / "winner", replace_document_tables=True,
        )["ok"]
        worker()

    write = backup_pg._Journal.write

    def before_counts(journal, record):
        if (takeover == "before_counts" and len(sessions) == 1
                and record["phase"] == "restored" and record["tables"]):
            replace_and_claim()
        write(journal, record)

    def after_counts(cur):
        result = counts(cur)
        if takeover is True and len(sessions) == 1:
            replace_and_claim()
        return result

    monkeypatch.setattr(backup_pg._Journal, "write", before_counts)
    monkeypatch.setattr(backup_pg, "_lock_database", lock)
    monkeypatch.setattr(backup_pg, "_table_counts", after_counts)
    root = tmp_path / "first"
    if takeover:
        with pytest.raises(RuntimeError, match="lost its hold"):
            backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
        with pytest.raises(RuntimeError, match="recover by hand"):
            backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
    else:
        result = backup_pg.restore_pg_document_backup(report["path"], target_dsn=target, storage_root=root)
        assert result["ok"] and result["expired_leases"] > 0
        worker()
    assert len(leases) == 1
    job_id, before = leases[0]
    assert lease(job_id) == before
