"""A document backup trusts the published-parse record and binds its inventory.

* D5 (partly fixed): with the job queue on Postgres the backup records which
  versions were ready (their manifests are required). Verified later from the
  backup alone, an emptied ready list -- or a lost backend marker together
  with both lists -- made the backup's own missing manifest optional, and it
  verified. The backup now records its backend and its queue inventory
  explicitly and binds them to its snapshot by one digest
  (``queue_inventory_sha256``, over the backend, both lists, the counts and
  the snapshot's own digest); verification fails closed when the marker or
  the inventory is missing, the binding does not hold, or the inventory says
  something the snapshot contradicts (a queue said to be in the snapshot that
  is not there).
* The record (recheck 3's root cause): both backups took any manifest that
  was whole and consistent with itself. A different whole parse of the same
  version put in place of the published one was backed up as good, and
  retention then removed the backup that held the parse the store recorded.
  A ready version's manifest is now kept only when its bytes hash to the
  digest recorded at its ready transition, on SQLite, beside a Postgres queue
  and on Postgres.

The Postgres queue is played by the two reads the backup makes of it, and
the Postgres catalog by the stand-in connection of
``tests/test_document_backup_digests.py`` (no server, no ``pg_dump``).

Negative controls: an unedited mixed backup verifies; the recorded manifest
backs up and verifies on SQLite and on Postgres.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.storage import legacy_manifest_rel, manifest_rel

from tests.test_document_backup_digests import DOC, VER, _age, _dump, _manifest, pg_store  # noqa: F401
from tests.test_document_backup_ready_and_spaces import _mixed
from tests.test_document_parse_published_when_ready import TENANT, _queued, _run, svc  # noqa: F401


def _stored(report) -> tuple[Path, dict]:
    path = Path(report["path"]) / "manifest.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


# ── D5: the inventory is bound to the snapshot ─────────────────────────────


@pytest.mark.parametrize("keep_manifest", [False, True])
@pytest.mark.parametrize("loss", ["empty", "backend"])
def test_an_edited_queue_inventory_never_verifies(svc, monkeypatch, tmp_path, loss, keep_manifest):
    _mixed(svc, monkeypatch, keep_manifest=keep_manifest)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"] is keep_manifest, report
    path, data = _stored(report)
    assert data["ready_versions"]
    if loss == "empty":
        data["ready_versions"] = []
    else:
        del data["jobs_backend"], data["ready_versions"], data["promoted_versions"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not backup.verify_document_backup(backup_dir=report["path"])["ok"]


def test_a_backend_marker_the_snapshot_contradicts_never_verifies(svc, monkeypatch, tmp_path):
    """Marked as a queue inside the snapshot, re-bound by the backup's own
    rule: the snapshot holds live versions and no queue, so it is not one."""
    _mixed(svc, monkeypatch, keep_manifest=False)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    path, data = _stored(report)
    data.update(jobs_backend="sqlite", ready_versions=[], promoted_versions=None, ready_count=0)
    data["queue_inventory_sha256"] = backup._queue_inventory_digest(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    result = backup.verify_document_backup(backup_dir=report["path"])
    assert not result["ok"] and "queue_not_in_snapshot" in result["invalid_inventory"], result


def test_control_an_unedited_mixed_backup_verifies(svc, monkeypatch, tmp_path):
    _mixed(svc, monkeypatch, keep_manifest=True)
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"], report
    assert backup.verify_document_backup(backup_dir=report["path"])["ok"]


# ── the record: a ready version's manifest is the recorded one ─────────────


def _replace(svc, record, job, text="Deadline: 8 March") -> str:
    """A different whole parse of the same version at its manifest's place."""
    space = svc.storage.for_space(TENANT)
    space.write_manifest(document_id=record.id, version_id=job.version_id,
                         manifest=_manifest(str(record.id), str(job.version_id), text))
    return manifest_rel(TENANT, str(record.id), str(job.version_id))


def test_sqlite_a_whole_replacement_of_a_published_manifest_fails_the_backup(svc, tmp_path):
    record, job = _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    good = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    rel = _replace(svc, record, job)
    bad = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert bad["ok"] is False and rel in bad["verification"]["corrupt"], bad["verification"]
    assert Path(good["path"]).is_dir() and backup.verify_document_backup(backup_dir=good["path"])["ok"]
    assert not backup.verify_document_backup(backup_dir=bad["path"])["ok"]


def test_sqlite_control_the_recorded_manifest_backs_up(svc, tmp_path):
    _queued_record, _job = _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    for _ in range(2):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
        assert report["ok"], report
        assert backup.verify_document_backup(backup_dir=report["path"])["ok"]


def test_mixed_a_whole_replacement_of_a_published_manifest_fails_the_backup(svc, monkeypatch, tmp_path):
    seeded = _mixed(svc, monkeypatch, keep_manifest=True)
    rel = manifest_rel("default", seeded.document_id, seeded.version_id)
    root = Path(svc.storage.root)
    (root / rel).write_text(json.dumps(_manifest(seeded.document_id, seeded.version_id, "Deadline: 8 March")),
                            encoding="utf-8")
    report = backup.perform_document_backup(dest_dir=tmp_path / "backups")
    assert report["ok"] is False and rel in report["verification"]["corrupt"], report["verification"]


def test_postgres_a_whole_replacement_of_a_published_manifest_fails_the_backup(pg_store, tmp_path):
    psycopg = pytest.importorskip("psycopg")

    root, _original = pg_store
    refs = psycopg.connect("stand-in")._refs
    manifest = root / legacy_manifest_rel(DOC, VER)
    for row in refs["manifests"]:  # the queue's ready row carries the record
        row["sha"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    dest = tmp_path / "backups"
    dest.mkdir()
    good = backup._perform_installed_pg_backup(dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    manifest.write_text(json.dumps(_manifest(DOC, VER, "deadline 8 March")), encoding="utf-8")
    bad = backup._perform_installed_pg_backup(dest, retention=1)
    assert bad["ok"] is False, bad
    assert legacy_manifest_rel(DOC, VER) in bad["verification"]["corrupt"], bad["verification"]
    assert Path(good["path"]).is_dir() and backup_pg.verify_pg_document_backup(good["path"])["ok"]


def test_postgres_control_the_recorded_manifest_backs_up(pg_store, tmp_path):
    psycopg = pytest.importorskip("psycopg")

    root, _original = pg_store
    refs = psycopg.connect("stand-in")._refs
    manifest = root / legacy_manifest_rel(DOC, VER)
    for row in refs["manifests"]:
        row["sha"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path, dump=_dump)
    assert report["ok"], report


# ── an upgrade never removes every older recovery point at once ────────────


def test_older_backups_an_upgrade_no_longer_verifies_stay_until_the_window_is_full(tmp_path, monkeypatch):
    import os
    import time

    def folders(names_ages):
        now = time.time()
        for name, age in names_ages:
            folder = tmp_path / f"document-store-{name}"
            folder.mkdir()
            # Verified by the build that wrote it: an earlier recovery point.
            (folder / "manifest.json").write_text(json.dumps({"verification": {"ok": True}}), encoding="utf-8")
            os.utime(folder, (now - age, now - age))

    monkeypatch.setattr(backup, "verify_document_backup", lambda *, backup_dir: {"ok": "new" in backup_dir.name})
    folders([("older-1", 3000), ("older-2", 2000), ("new-1", 100)])
    assert backup._prune_old(tmp_path, retention=3) == 0  # one new backup: the older ones stay
    folders([("new-2", 50), ("new-3", 10)])
    # Negative control: with the window full, they go with the rest (FA-204).
    assert backup._prune_old(tmp_path, retention=3) == 2
    assert sorted(p.name for p in tmp_path.glob("document-store-*")) == [
        "document-store-new-1", "document-store-new-2", "document-store-new-3"]
