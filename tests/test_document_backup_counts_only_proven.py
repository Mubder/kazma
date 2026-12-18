"""Only a backup that proves it is complete counts; the rest are bounded.

Recheck 4 proved (Z1, Critical) that two backups of a store still holding a
ready version an older build made -- no record of its published parse, and
a whole parse of another date put in its place -- verified, because a ready
version's manifest was held to its record only when there was one. With a
retention of two they removed both older backups, the last ones holding the
parse the store had published. The same report found a store whose backups
kept failing grew a folder per run, without bound, on both formats; and (D5)
a Postgres backup made with real ``pg_dump`` recorded none of the ready
inventory, so a ready manifest removed with its required and checksum
entries still verified.

The rule now (``backup.prune_backups``, both formats; recheck 5 made it the
one below, ``tests/test_document_backup_retention_judged.py``):

* a backup verifies only when every ready version it requires has its
  recorded publication (``unrecorded_publication`` otherwise), and only a
  verified backup counts; the newest *retention* of them are always kept;
* any other backup is removed only once *retention* newer ones are
  verified, and never while it is the newest usable one; one whose files
  are all intact (an older format, an unrecorded ready version) is never
  capped -- when such backups pile up, ``backup.documents_kept`` says so;
* a positively failed run (not usable, its own failure marker) is also
  capped: at most ``FAILED_BACKUPS_KEPT``, none older than
  ``FAILED_BACKUP_MAX_AGE_S``; one that cannot be read is never removed.

A Postgres backup records its ready inventory, bound to its dump
(``queue_inventory_sha256``), and verification requires each ready
version's manifest in ``required`` and ``checksums`` by its recorded digest.

The Postgres catalog is the stand-in connection of
``tests/test_document_backup_digests.py``; the real ``pg_dump`` case is in
``tests/test_document_pg_backup_restore.py``.

Negative controls: a store whose versions are recorded backs up and prunes
to its window; the newest verified backups survive any number of failures;
a full window of verified backups removes the earlier recovery points; an
unedited Postgres backup verifies and restores.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.storage import legacy_manifest_rel

from tests.test_document_backup_digests import DOC, VER, _age, _dump, _manifest, pg_store  # noqa: F401
from tests.test_document_legacy_publication_upgrade import unrecord
from tests.test_document_parse_published_when_ready import TENANT, TEXT, _queued, _run, svc  # noqa: F401

#: The fields a build before the ready inventory never wrote (recheck 3).
_INVENTORY = ("jobs_backend", "ready_versions", "ready_count", "queue_inventory_sha256", "promoted_versions")
_FAILED_KEPT = 2  # backup.FAILED_BACKUPS_KEPT, stated in the guide


def _as_an_older_build_wrote_it(folder: Path) -> None:
    """A backup as a build before the ready inventory wrote it: verified by
    that build, with none of the inventory."""
    path = folder / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for field in _INVENTORY:
        data.pop(field, None)
    data["verification"] = {**data.get("verification", {}), "ok": True}
    path.write_text(json.dumps(data), encoding="utf-8")


def _older_good_backups(svc, dest: Path, count: int = 2) -> list[Path]:
    """*count* backups an older build wrote of the store as it is now (its
    one ready version holding the published parse), aged."""
    made = []
    for n in range(count):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=10)
        assert report["ok"], report
        folder = Path(report["path"])
        _as_an_older_build_wrote_it(folder)
        _age(folder, 7200 - n * 600)
        made.append(folder)
    assert not any(backup.verify_document_backup(backup_dir=f)["ok"] for f in made)
    return made


def _folders(dest: Path) -> list[Path]:
    return sorted(dest.glob("document-store-*"))


def _held_text(folder: Path, record, job) -> str:
    return (folder / legacy_manifest_rel(str(record.id), str(job.version_id))).read_text(encoding="utf-8")


# ── Z1: an unproven backup never displaces the last good ones ──────────────


def test_backups_with_an_unrecorded_ready_version_never_displace_the_last_good_ones(svc, tmp_path, monkeypatch):
    record, job = _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    older = _older_good_backups(svc, dest)
    # The store now holds the version as an older build left it -- ready, no
    # record -- and a whole parse of another date in place of the published one.
    unrecord(svc, job.id)
    _space = svc.storage.for_space(TENANT)
    _space.write_manifest(document_id=record.id, version_id=job.version_id,
                          manifest=_manifest(str(record.id), str(job.version_id), "Deadline: 8 March"))
    counts = []
    raised: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda key, *_a, **_k: raised.append(key))
    for _ in range(6):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
        assert report["ok"] is False, report["verification"]
        assert "unrecorded_publication" in report["verification"]["invalid_inventory"]
        assert report["verification"]["unrecorded"] == [f"{record.id}/{job.version_id}"]
        assert report["verification"]["usable"] is True
        counts.append(len(_folders(dest)))
        time.sleep(0.01)
    # Recheck 5: each of these runs holds every file intact (usable), so the
    # failed-run cap never removes one; they are said instead of deleted.
    # The older backups holding the published parse are both still there.
    assert counts == [3, 4, 5, 6, 7, 8], counts
    assert raised and set(raised) == {"backup.documents_kept"}
    assert all(folder.is_dir() and TEXT in _held_text(folder, record, job) for folder in older)


def test_control_a_recorded_store_backs_up_and_prunes_to_its_window(svc, tmp_path):
    _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    older = _older_good_backups(svc, dest)
    first = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
    assert first["ok"], first
    assert all(folder.is_dir() for folder in older)  # one verified: the older ones stay
    _age(Path(first["path"]), 60)
    second = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
    assert second["ok"], second
    # The window is full: the earlier recovery points go (FA-204).
    assert _folders(dest) == sorted([Path(first["path"]), Path(second["path"])])


def test_a_store_whose_backups_keep_failing_holds_a_bounded_number(svc, tmp_path):
    record, job = _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    good = []
    for n in range(2):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
        assert report["ok"], report
        _age(Path(report["path"]), 3600 - n * 60)
        good.append(Path(report["path"]))
    published = svc.storage.for_space(TENANT).locate_manifest(document_id=record.id, version_id=job.version_id)
    published.write_text("{}", encoding="utf-8")
    counts = []
    for _ in range(6):
        assert not backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)["ok"]
        counts.append(len(_folders(dest)))
        time.sleep(0.01)
    assert counts == [3, 4, 4, 4, 4, 4], counts
    assert all(backup.verify_document_backup(backup_dir=folder)["ok"] for folder in good)


# ── the rule itself ────────────────────────────────────────────────────────


def _folder(dest: Path, name: str, age: float, *, written_ok: bool | None) -> Path:
    folder = dest / f"document-store-{name}"
    folder.mkdir(parents=True)
    if written_ok is not None:
        (folder / "manifest.json").write_text(json.dumps({"verification": {"ok": written_ok}}), encoding="utf-8")
    then = time.time() - age
    os.utime(folder, (then, then))
    return folder


def _left(dest: Path) -> list[str]:
    return sorted(p.name.removeprefix("document-store-") for p in dest.glob("document-store-*"))


def _judged(*, backup_dir):
    """A verification by the folder's name: "good" ones verify, "earlier"
    ones are an older build's intact copies (usable), the rest are what their
    own manifest says -- unknown without one."""
    name = Path(backup_dir).name
    if "good" in name:
        return {"ok": True, "usable": True, "recorded_ok": True}
    stored, _why = backup.read_backup_manifest(Path(backup_dir))
    if stored is None:
        return {"ok": False, "usable": False, "unreadable": ["manifest.json"], "recorded_ok": None}
    return {"ok": False, "usable": "earlier" in name, "recorded_ok": stored["verification"]["ok"]}


def test_failed_backups_are_held_to_a_count_and_an_age(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "verify_document_backup", _judged)
    day = 86400
    _folder(tmp_path, "good-1", 20 * day, written_ok=True)
    _folder(tmp_path, "failed-old", 15 * day, written_ok=False)
    _folder(tmp_path, "failed-3", 3 * day, written_ok=False)
    _folder(tmp_path, "failed-2", 2 * day, written_ok=None)  # no manifest: unknown (recheck 5)
    _folder(tmp_path, "failed-1", 1 * day, written_ok=False)
    backup._prune_old(tmp_path, retention=3)
    # One verified backup (the window is not full): it is kept; of the failed
    # runs, the newest two, none older than the age bound. A folder with no
    # manifest is unknown, never a failed run, and is kept (recheck 5, A1).
    assert _left(tmp_path) == ["failed-1", "failed-2", "failed-3", "good-1"]


def test_earlier_recovery_points_stay_until_the_window_is_full(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "verify_document_backup", _judged)
    for n in range(1, 5):  # four an older build verified, older than any good one
        _folder(tmp_path, f"earlier-{n}", 5000 - n * 100, written_ok=True)
    _folder(tmp_path, "good-1", 100, written_ok=True)
    backup._prune_old(tmp_path, retention=3)
    # Never counted, never displacing, and -- intact, so usable -- never
    # capped either (recheck 5): all stay beside the one verified backup.
    assert _left(tmp_path) == ["earlier-1", "earlier-2", "earlier-3", "earlier-4", "good-1"]
    _folder(tmp_path, "good-2", 50, written_ok=True)
    _folder(tmp_path, "good-3", 10, written_ok=True)
    backup._prune_old(tmp_path, retention=3)
    # Negative control: a full window of newer verified backups removes them.
    assert _left(tmp_path) == ["good-1", "good-2", "good-3"]


def test_the_newest_verified_backups_are_always_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "verify_document_backup", _judged)
    for n in range(1, 4):
        _folder(tmp_path, f"good-{n}", 1000 - n * 100, written_ok=True)
    for n in range(1, 9):  # many newer failures
        _folder(tmp_path, f"failed-{n}", 100 - n * 10, written_ok=False)
    backup._prune_old(tmp_path, retention=2)
    assert _left(tmp_path) == ["failed-7", "failed-8", "good-2", "good-3"]


# ── Postgres: the same rule, and D5 ────────────────────────────────────────


def _recorded(pg_store, sha: str | None = None) -> Path:
    psycopg = pytest.importorskip("psycopg")

    root, _original = pg_store
    manifest = root / legacy_manifest_rel(DOC, VER)
    for row in psycopg.connect("stand-in")._refs["manifests"]:
        row["sha"] = hashlib.sha256(manifest.read_bytes()).hexdigest() if sha is None else sha
    return manifest


def test_postgres_an_unrecorded_ready_version_never_displaces_the_good_backup(pg_store, tmp_path):
    _recorded(pg_store)
    dest = tmp_path / "backups"
    dest.mkdir()
    good = backup._perform_installed_pg_backup(dest, retention=1)
    assert good["ok"], good
    _age(Path(good["path"]), 3600)
    _recorded(pg_store, sha="")  # the queue's ready row, as an older build left it
    counts = []
    for _ in range(5):
        bad = backup._perform_installed_pg_backup(dest, retention=1)
        assert bad["ok"] is False and "unrecorded_publication" in bad["verification"]["problems"], bad
        counts.append(len(list(dest.glob("document-pg-*"))))
        time.sleep(0.01)
    # Recheck 5: every file of these runs is intact (usable): never capped.
    assert counts == [2, 3, 4, 5, 6], counts
    assert Path(good["path"]).is_dir() and backup_pg.verify_pg_document_backup(good["path"])["ok"]


def _pg_backup(pg_store, tmp_path) -> tuple[Path, dict]:
    root, _original = pg_store
    _recorded(pg_store)
    report = backup_pg.perform_pg_document_backup(dsn="x", storage_root=root, dest_dir=tmp_path / "b", dump=_dump)
    assert report["ok"], report
    folder = Path(report["path"])
    return folder, json.loads((folder / "manifest.json").read_text(encoding="utf-8"))


def test_postgres_a_backup_records_its_ready_inventory_bound_to_the_dump(pg_store, tmp_path):
    folder, data = _pg_backup(pg_store, tmp_path)
    assert data["jobs_backend"] == "postgres" and data["ready_count"] == 1
    rel = legacy_manifest_rel(DOC, VER)
    assert data["ready_versions"] == [[TENANT, DOC, VER, data["checksums"][rel]]]
    assert data["queue_inventory_sha256"] == backup._queue_inventory_digest(data, snapshot_entry="documents.pgdump")
    assert backup_pg.verify_pg_document_backup(folder)["ok"]


@pytest.mark.parametrize("edit", ["entries", "entries_and_inventory", "inventory_emptied", "dump_changed"])
def test_postgres_a_removed_ready_manifest_never_verifies(pg_store, tmp_path, edit):
    folder, data = _pg_backup(pg_store, tmp_path)
    rel = legacy_manifest_rel(DOC, VER)
    if edit.startswith("entries"):
        (folder / rel).unlink()
        data["required"].remove(rel)
        del data["checksums"][rel]
    if edit in ("entries_and_inventory", "inventory_emptied"):
        data["ready_versions"], data["ready_count"] = [], 0
    if edit == "dump_changed":
        (folder / "documents.pgdump").write_bytes(b"PGDMP another")
        data["checksums"]["documents.pgdump"] = hashlib.sha256(b"PGDMP another").hexdigest()
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    result = backup_pg.verify_pg_document_backup(folder)
    assert result["ok"] is False, result
    if edit == "entries":
        assert rel in result["missing"], result
    else:
        assert "queue_inventory_mismatch" in result["problems"], result


def test_postgres_an_older_builds_backup_is_unproven_and_restored_only_when_asked(pg_store, tmp_path):
    folder, data = _pg_backup(pg_store, tmp_path)
    for field in _INVENTORY:
        data.pop(field, None)
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    result = backup_pg.verify_pg_document_backup(folder)
    assert result["ok"] is False and result["older_format"] and not result["missing"] and not result["corrupt"]
    with pytest.raises(RuntimeError, match="verification"):
        backup_pg.restore_pg_document_backup(folder, target_dsn="postgresql://stand-in/db",
                                             storage_root=tmp_path / "refused", restore=lambda *a, **k: 0)
    restored = backup_pg.restore_pg_document_backup(
        folder, target_dsn="postgresql://stand-in/db", storage_root=tmp_path / "restored",
        restore=lambda *a, **k: 0, accept_unproven_inventory=True)
    assert restored["ok"] and (tmp_path / "restored" / legacy_manifest_rel(DOC, VER)).is_file()


def test_postgres_an_unproven_backup_with_a_damaged_file_is_never_restored(pg_store, tmp_path):
    folder, data = _pg_backup(pg_store, tmp_path)
    for field in _INVENTORY:
        data.pop(field, None)
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / legacy_manifest_rel(DOC, VER)).write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="verification"):
        backup_pg.restore_pg_document_backup(
            folder, target_dsn="postgresql://stand-in/db", storage_root=tmp_path / "restored",
            restore=lambda *a, **k: 0, accept_unproven_inventory=True)
