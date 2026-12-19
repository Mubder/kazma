"""A ready job's settlement is taken only whole: a reason beside a record, or
one that is not as this build writes it, proves nothing; and garbage
collection keeps a stage whenever its version cannot be read.

Recheck 7 proved, on the round-six rules:

* R7-2 (High): any non-empty ``unresolved_reason`` read as "settled as
  unresolved", whatever else the row held. A newer ready row carrying the
  version's digest AND a reason (``no_parse``, or just ``!``) made the
  backup's inventory say ``unresolved:...``, which requires no file: the
  backup verified with the version's manifest gone, and retention one
  deleted the last verified backup that held it. The SQLite triggers guarded
  UPDATE only, so the row went in by INSERT; the Postgres backup did the
  same. A restore compared reasons after normalizing them, so ``NO_PARSE!``
  passed for ``no_parse``.
* Z2 (Medium, remaining): garbage collection caught ``ValueError`` from its
  whole version lookup as "not a version's name"; a ready job keyed by a
  binary id raised it while its row was decoded, and the aged stage of an
  absent job of a version that is not settled was deleted.

The rules now: ``jobs.publication_of`` reads a reason as the settlement only
when it is whole (``jobs.is_whole_reason``, as stored) and alone -- no digest,
no attempt; anything else is ``contradictory``: never published, carried in a
backup as ``contradictory:settlement``, which makes the backup unknown to
retention (kept, said, never verified, never a failed run). A SQLite row is
held to that on INSERT too (``document_jobs_settled_on_insert``). A restore
compares reasons exactly. Garbage collection judges a stage's names on their
own and keeps the file when any lookup fails.

Negative controls: a whole record with no reason still requires its file
(the backup fails while it is gone); a whole reason alone still verifies with
no file; a transient queue error keeps the stage as before.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.jobs import _ensure_triggers, publication_of

from tests.test_document_backup_counts_only_proven import _recorded
from tests.test_document_backup_digests import pg_store  # noqa: F401
from tests.test_document_backup_retention_judged import alerts  # noqa: F401
from tests.test_document_legacy_publication_upgrade import _age, _answer, _space
from tests.test_document_parse_published_when_ready import TENANT, _queued, _run, svc  # noqa: F401
from tests.test_document_restore_only_what_it_proves import _restore, _stand_in_backup
from tests.test_document_unresolved_survives import _conflict

_DIGEST = "a" * 64
# ``jobs.UNRESOLVED`` and ``jobs.CONTRADICTORY``, by value: the module reads
# on the round-six build too, so each case is its own control.
UNRESOLVED, CONTRADICTORY = "unresolved", "contradictory"


@pytest.mark.parametrize(("attempt", "sha", "reason", "state"), [
    (None, "", "no_parse", UNRESOLVED),
    (None, _DIGEST, "no_parse", CONTRADICTORY),
    (2, "", "no_parse", CONTRADICTORY),
    (None, "", "!", CONTRADICTORY),
    (None, "", "NO_PARSE!", CONTRADICTORY),
    (None, "", "no_parse\x00", CONTRADICTORY),
    (None, "", b"no_parse", CONTRADICTORY),
    (None, "", "x" * 65, CONTRADICTORY),
])
def test_a_reason_is_the_settlement_only_whole_and_alone(attempt, sha, reason, state):
    assert publication_of(attempt, sha, reason) == (None, state)


def _insert_ready(svc, record, job, *, digest: str = "", reason: str = "", ident=None) -> None:
    """A newer ready row of the version, as a hand or an import writes one."""
    with svc.jobs._lock, svc.jobs._conn as conn:
        conn.execute(
            """INSERT INTO document_jobs(id, tenant_id, workspace_id, document_id, version_id, state, stage,
                   idempotency_key, max_attempts, created_at, updated_at, manifest_sha256, unresolved_reason)
               VALUES (?, ?, 'w', ?, ?, 'ready', 'ready', ?, 3, '2090-01-01', '2090-01-01', ?, ?)""",
            (ident or str(uuid.uuid4()), TENANT, str(record.id), str(job.version_id), str(uuid.uuid4()),
             digest, reason))
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def _past_the_insert_trigger(svc, **kwargs) -> None:
    """The same row in a store whose trigger did not hold it (an older build's, or a file put back)."""
    conn = svc.jobs._conn
    with svc.jobs._lock:
        conn.execute("DROP TRIGGER IF EXISTS document_jobs_settled_on_insert")
    try:
        _insert_ready(svc, **kwargs)
    finally:
        with svc.jobs._lock:
            _ensure_triggers(conn)


@pytest.mark.parametrize("reason", ["no_parse", "!"])
def test_sqlite_a_reason_beside_a_digest_never_displaces_the_last_verified_backup(svc, tmp_path, alerts, reason):  # noqa: F811
    record, job = _queued(svc)
    _run(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    digest = hashlib.sha256(place.read_bytes()).hexdigest()
    dest = tmp_path / "backups"

    def save() -> dict:
        return backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)

    good = save()
    assert good["ok"], good
    _age(Path(good["path"]), 2)
    place.unlink()
    _past_the_insert_trigger(svc, record=record, job=job, digest=digest, reason=reason)
    assert _answer(svc, record) == "not_ready"  # never published
    newer = save()
    checked = backup.verify_document_backup(backup_dir=newer["path"])
    for report in (newer["verification"], checked):
        assert report["ok"] is False and report["contradictory"] == [f"{record.id}/{job.version_id}"], report
        assert "contradictory_settlement" in report["invalid_inventory"]
    assert backup._standing_of(checked) == backup.UNKNOWN
    assert newer["ready_versions"][0][-1] == backup.CONTRADICTORY_MARK
    assert Path(good["path"]).is_dir() and Path(newer["path"]).is_dir()
    assert alerts and alerts[-1][0] == "backup.documents_kept"


@pytest.mark.parametrize(("digest", "attempt", "reason"), [
    (_DIGEST, None, "no_parse"), ("", 2, "no_parse"), ("", None, "!"), ("", None, "NO_PARSE"), (_DIGEST, "", ""),
])
def test_an_insert_takes_only_one_whole_settlement(svc, digest, attempt, reason):  # noqa: F811
    record, job = _queued(svc)
    with svc.jobs._lock, svc.jobs._conn as conn, pytest.raises(sqlite3.DatabaseError, match="recorded once"):
        conn.execute(
            """INSERT INTO document_jobs(id, tenant_id, workspace_id, document_id, version_id, state, stage,
                   idempotency_key, max_attempts, created_at, updated_at, manifest_sha256, published_attempt,
                   unresolved_reason)
               VALUES (?, ?, 'w', ?, ?, 'ready', 'ready', ?, 3, '2090-01-01', '2090-01-01', ?, ?, ?)""",
            (str(uuid.uuid4()), TENANT, str(record.id), str(job.version_id), str(uuid.uuid4()),
             digest, attempt, reason))
    # Controls: one whole settlement, or none, is taken.
    _insert_ready(svc, record=record, job=job, digest=_DIGEST)
    _insert_ready(svc, record=record, job=job, reason="no_parse")
    _insert_ready(svc, record=record, job=job)


def test_control_a_whole_record_still_requires_its_file(svc, tmp_path):  # noqa: F811
    record, job = _queued(svc)
    _run(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    digest = hashlib.sha256(place.read_bytes()).hexdigest()
    dest = tmp_path / "backups"
    good = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    _age(Path(good["path"]), 2)
    place.unlink()
    _insert_ready(svc, record=record, job=job, digest=digest)  # whole, no reason: taken
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert report["ok"] is False and report["verification"]["missing"]
    assert Path(good["path"]).is_dir()


def test_a_contradictory_backup_is_never_deleted_or_capped(tmp_path, alerts):  # noqa: F811
    judged = {
        "verified": {"ok": True, "usable": True, "recorded_ok": True},
        "contradictory": {"ok": False, "usable": True, "recorded_ok": False, "contradictory": ["d/v"]},
    }
    names = ["contradictory-1", "verified-1", "verified-2", "verified-3"]
    for age, name in enumerate(reversed(names)):
        folder = tmp_path / f"document-store-{name}"
        folder.mkdir()
        _age(folder, age + 1)

    def judge(folder: Path) -> dict:
        return judged[folder.name.removeprefix("document-store-").rsplit("-", 1)[0]]

    backup.prune_backups(tmp_path, tmp_path.glob("document-store-*"), retention=1, verify=judge)
    left = sorted(p.name.removeprefix("document-store-") for p in tmp_path.glob("document-store-*"))
    assert left == ["contradictory-1", "verified-3"]
    assert alerts and alerts[-1][0] == "backup.documents_kept"


def test_postgres_a_reason_beside_a_digest_never_displaces_the_last_verified_backup(pg_store, tmp_path):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    manifest = _recorded(pg_store)
    dest = tmp_path / "backups"

    def save() -> dict:
        return backup._perform_installed_pg_backup(dest, retention=1)

    good = save()
    assert good["ok"], good
    _age(Path(good["path"]), 1)
    manifest.unlink()
    assert not save()["ok"] and Path(good["path"]).exists()
    row = psycopg.connect("stand-in")._refs["manifests"][0]
    assert len(row["sha"]) == 64
    row["unresolved_reason"] = "!"
    newer = save()
    assert newer["ok"] is False, newer
    assert "contradictory_settlement" in newer["verification"]["problems"]
    assert newer["ready_versions"][0][-1] == backup.CONTRADICTORY_MARK
    assert Path(good["path"]).is_dir()
    assert backup._standing_of(backup_pg.verify_pg_document_backup(newer["path"])) == backup.UNKNOWN


def test_a_restore_compares_the_reason_exactly(pg_store, tmp_path):  # noqa: F811
    psycopg = pytest.importorskip("psycopg")
    manifest = _recorded(pg_store, sha="")
    row = psycopg.connect("stand-in")._refs["manifests"][0]
    row["unresolved_reason"] = "no_parse"
    manifest.unlink()
    folder = _stand_in_backup(pg_store, tmp_path)
    assert backup_pg.verify_pg_document_backup(folder)["ok"]
    assert _restore(folder, tmp_path / "same")["ok"]  # control: the same reason
    for n, changed in enumerate(("different", "NO_PARSE!", "no_parse ")):
        row["unresolved_reason"] = changed
        with pytest.raises(RuntimeError, match="do not match"):
            _restore(folder, tmp_path / f"restored-{n}")


def test_a_backups_inventory_with_a_reason_not_whole_is_never_unresolved():
    assert backup.inventory_standing("unresolved:no_parse") == backup.STANDING_UNRESOLVED
    for value in ("unresolved:NO_PARSE!", "unresolved:", "unresolved:no parse", "unresolved:unrecorded_at_backup"):
        assert backup.inventory_standing(value) == backup.STANDING_UNRECORDED, value
    assert backup.inventory_standing(backup.CONTRADICTORY_MARK) == backup.STANDING_CONTRADICTORY


# ── Z2: a version that cannot be read keeps its stages ──────────────────────


@pytest.mark.parametrize("failure", ["binary_key", "transient"])
def test_garbage_collection_keeps_a_stage_when_its_version_cannot_be_read(svc, monkeypatch, failure):  # noqa: F811
    record, job, stage, _place = _conflict(svc, monkeypatch)
    other = stage.with_name(stage.name.replace(str(job.id), str(uuid.uuid4())))
    shutil.copyfile(stage, other)
    _age(other)
    if failure == "binary_key":
        # A newer ready row keyed as binary: reading the version raises while decoding it.
        _insert_ready(svc, record=record, job=job, ident=uuid.uuid4().bytes)
        with pytest.raises(ValueError):
            svc.jobs.ready_parse(tenant_id=TENANT, document_id=record.id, version_id=job.version_id)
    else:
        def unavailable(**_kwargs):
            raise sqlite3.OperationalError("the queue is busy")

        monkeypatch.setattr(svc.jobs, "ready_parse", unavailable)
    report = svc.gc.collect()
    assert other.is_file(), failure
    assert any(error.startswith("staged_jobs:") for error in report.errors), report.errors


def test_control_a_stage_whose_names_are_not_a_versions_is_judged_by_its_job(svc):  # noqa: F811
    record, job = _queued(svc)
    _run(svc)
    place = _space(svc).locate_manifest(document_id=record.id, version_id=job.version_id)
    stray = place.with_name(f"{job.version_id}.not-a-job.1.staged.json")
    stray.write_bytes(place.read_bytes())
    _age(stray)
    assert not svc.gc.collect().errors
    assert not stray.exists() and place.is_file()
