"""A backup is deleted only when it is positively known to be superseded.

Recheck 5 proved two ways retention removed the last good recovery point:

* A1 (Critical): a read of a verified backup's ``manifest.json`` refused
  once (a permission, an antivirus lock) made that backup look like a
  failed run; it was 16 days old, so the failed-run age bound deleted it --
  with no verified replacement -- on both formats.
* A2 (High): a damaged copy an older build wrote (its manifest file gone,
  its own success flag kept) displaced the only intact copy: both counted as
  "earlier recovery points" by the flag alone.

The one rule now (``backup.prune_backups``, both formats): each backup is
judged ``verified`` (usable and proven complete), ``usable`` (every file it
recorded there and intact by its own checksum), ``failed`` (not usable, and
its own run recorded that it failed), ``damaged`` (not usable, no failure
marker of its own) or ``unknown`` (anything could not be read). A backup is
removed only when at least *retention* newer ones are verified and it is not
the newest usable one; an unknown one is never removed nor counted as a
failed run; only failed runs are also capped (2, none older than 14 days).
What is kept and cannot be judged or proven is said through
``backup.documents_kept``.

Negative controls: a full window of newer verified backups still removes an
older good one; a readable failed run is still capped; an unedited backup
still verifies.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from kazma_core.documents import backup, backup_pg
from kazma_core.documents.storage import legacy_manifest_rel

from tests.test_document_backup_counts_only_proven import _as_an_older_build_wrote_it, _pg_backup
from tests.test_document_backup_digests import _flip, pg_store  # noqa: F401
from tests.test_document_parse_published_when_ready import TENANT, _queued, _run, svc  # noqa: F401

_DAY = 86400


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


@pytest.fixture
def alerts(monkeypatch):
    raised: list[tuple] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *args, **kwargs: raised.append((key, *args)))
    return raised


def _refuse_reads_of(monkeypatch, path: Path) -> list[int]:
    """Every read of *path* refused once more (a permission, a lock): the
    probe of recheck 5, A1."""
    denied: list[int] = []
    real = Path.read_text

    def busy(self, *args, **kwargs):
        if self == path:
            denied.append(1)
            raise PermissionError("temporary permission failure")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy)
    return denied


# ── A1: a read error is unknown, never a failed run ─────────────────────────


def test_a_read_error_never_deletes_the_last_good_backup(svc, tmp_path, monkeypatch, alerts):
    record, job = _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    good = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
    assert good["ok"], good
    folder = Path(good["path"])
    _age(folder, 16 * _DAY)
    # The next run fails: the store's published manifest is damaged.
    svc.storage.for_space(TENANT).locate_manifest(document_id=record.id, version_id=job.version_id).write_text(
        "{}", encoding="utf-8")
    with monkeypatch.context() as patch:
        denied = _refuse_reads_of(patch, folder / "manifest.json")
        failed = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
    assert failed["ok"] is False and denied
    assert folder.is_dir(), "a read error deleted the last good backup"
    assert backup.verify_document_backup(backup_dir=folder)["ok"]
    assert [key for key, *_ in alerts] == ["backup.documents_kept"]


def test_postgres_a_read_error_never_deletes_the_older_intact_dump(pg_store, tmp_path, monkeypatch, alerts):
    root, original = pg_store
    folder, data = _pg_backup(pg_store, tmp_path)
    for field in ("jobs_backend", "ready_versions", "ready_count", "queue_inventory_sha256", "promoted_versions"):
        data.pop(field, None)
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    dest = folder.parent
    checked = backup_pg.verify_pg_document_backup(folder)
    assert checked["older_format"] and not checked["missing"] and not checked["corrupt"]  # an older build's, intact
    _age(folder, 16 * _DAY)
    _flip(original)  # the next run fails
    with monkeypatch.context() as patch:
        denied = _refuse_reads_of(patch, folder / "manifest.json")
        bad = backup._perform_installed_pg_backup(dest, retention=2)
    assert bad["ok"] is False and denied
    assert folder.is_dir(), "a read error deleted the older intact dump"
    assert alerts and alerts[0][0] == "backup.documents_kept"
    assert backup_pg.verify_pg_document_backup(folder)["usable"]


def _check_clock_rollback(make, verify):
    earlier = make()
    assert earlier["ok"]
    before = Path(earlier["path"])
    _age(before, -60)  # the clock steps back before the retry
    retry = make()
    latest = Path(retry["path"])
    assert retry["ok"] and verify(latest)["ok"]
    assert before.is_dir()  # do not guess which one is newer by the clock
    _age(before, 120)
    _age(latest, 60)
    final = make()
    assert final["ok"] and verify(Path(final["path"]))["ok"]
    assert not before.exists() and not latest.exists()


def test_sqlite_retention_keeps_the_result_after_clock_rollback(svc, tmp_path):
    _queued(svc)
    _run(svc)
    _check_clock_rollback(
        lambda: backup.perform_document_backup(
            storage_root=svc.storage.root, dest_dir=tmp_path / "backups", retention=1),
        lambda path: backup.verify_document_backup(backup_dir=path),
    )


def test_pg_retention_keeps_the_result_after_clock_rollback(pg_store, tmp_path):
    _check_clock_rollback(
        lambda: backup._perform_installed_pg_backup(tmp_path / "backups", retention=1),
        backup_pg.verify_pg_document_backup,
    )


def test_an_unreadable_backup_is_unknown_not_failed(tmp_path):
    folder = tmp_path / "document-store-1"
    folder.mkdir()
    assert backup._standing_of(backup.verify_document_backup(backup_dir=folder)) == backup.UNKNOWN
    (folder / "manifest.json").write_text("{not json", encoding="utf-8")
    assert backup._standing_of(backup.verify_document_backup(backup_dir=folder)) == backup.UNKNOWN
    # Negative control: a run that recorded its own failure, with nothing to
    # restore, is a failed run.
    (folder / "manifest.json").write_text(json.dumps({"verification": {"ok": False}, "checksums": {}}),
                                          encoding="utf-8")
    assert backup._standing_of(backup.verify_document_backup(backup_dir=folder)) == backup.FAILED


def test_control_a_full_window_of_newer_verified_backups_removes_an_older_good_one(svc, tmp_path):
    _queued(svc)
    _run(svc)
    dest = tmp_path / "backups"
    made = []
    for n in range(3):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=2)
        assert report["ok"], report
        _age(Path(report["path"]), (3 - n) * 600)
        made.append(Path(report["path"]))
    backup._prune_old(dest, retention=2)
    assert sorted(dest.glob("document-store-*")) == sorted(made[1:])


# ── A2: a damaged copy never displaces an intact one ────────────────────────


def _older_build_backups(svc, dest: Path) -> tuple[Path, Path, Path]:
    """Two backups an older build wrote (verified by it, none of the
    inventory), the older intact; the newer then loses its ready manifest
    but keeps its own success flag. Returns (intact, damaged, the manifest's place)."""
    record, job = _queued(svc)
    _run(svc)
    made = []
    for days in (3, 1):
        report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=10)
        assert report["ok"], report
        folder = Path(report["path"])
        _as_an_older_build_wrote_it(folder)
        _age(folder, days * _DAY)
        made.append(folder)
    rel = legacy_manifest_rel(str(record.id), str(job.version_id))
    (made[1] / rel).unlink()
    return made[0], made[1], rel


def test_a_damaged_newer_copy_never_displaces_the_only_intact_one(svc, tmp_path, alerts):
    dest = tmp_path / "backups"
    intact, damaged, rel = _older_build_backups(svc, dest)
    assert backup.verify_document_backup(backup_dir=damaged)["missing"] == [rel]
    backup._prune_old(dest, retention=1)
    assert intact.is_dir(), "the only intact recovery point was removed"
    assert damaged.is_dir()  # not usable, but never positively superseded either
    assert backup._standing_of(backup.verify_document_backup(backup_dir=intact)) == backup.USABLE
    assert backup._standing_of(backup.verify_document_backup(backup_dir=damaged)) == backup.DAMAGED


def test_control_once_a_newer_backup_verifies_both_older_ones_go(svc, tmp_path):
    dest = tmp_path / "backups"
    intact, damaged, _rel = _older_build_backups(svc, dest)
    report = backup.perform_document_backup(storage_root=svc.storage.root, dest_dir=dest, retention=1)
    assert report["ok"], report
    assert sorted(dest.glob("document-store-*")) == [Path(report["path"])]


# ── the rule itself ─────────────────────────────────────────────────────────


_JUDGED = {
    "verified": {"ok": True, "usable": True, "recorded_ok": True},
    "usable": {"ok": False, "usable": True, "recorded_ok": True},
    "usable-failed": {"ok": False, "usable": True, "recorded_ok": False},
    "failed": {"ok": False, "usable": False, "recorded_ok": False},
    "damaged": {"ok": False, "usable": False, "recorded_ok": True},
    "unknown": {"ok": False, "usable": False, "unreadable": ["manifest.json"], "recorded_ok": None},
}


def _folder(dest: Path, name: str, age_days: float) -> Path:
    folder = dest / f"document-store-{name}"
    folder.mkdir(parents=True)
    _age(folder, age_days * _DAY)
    return folder


def _prune(dest: Path, retention: int) -> list[str]:
    def judge(folder: Path) -> dict:
        kind = folder.name.removeprefix("document-store-").rsplit("-", 1)[0]
        return _JUDGED[kind]

    backup.prune_backups(dest, dest.glob("document-store-*"), retention=retention, verify=judge)
    return sorted(p.name.removeprefix("document-store-") for p in dest.glob("document-store-*"))


def test_only_positively_failed_runs_are_capped(tmp_path, alerts):
    for n, age in enumerate((20, 15, 3, 2, 1)):
        _folder(tmp_path, f"failed-{n}", age)
    _folder(tmp_path, "unknown-1", 30)
    _folder(tmp_path, "usable-failed-1", 30)
    _folder(tmp_path, "damaged-1", 30)
    left = _prune(tmp_path, retention=2)
    # Of the failed runs, the newest two, none older than 14 days; an
    # unknown, a usable failed run and a damaged copy are never capped.
    assert left == ["damaged-1", "failed-3", "failed-4", "unknown-1", "usable-failed-1"]


def test_a_backup_goes_only_when_enough_newer_ones_are_verified(tmp_path, alerts):
    _folder(tmp_path, "usable-1", 10)
    _folder(tmp_path, "damaged-1", 9)
    _folder(tmp_path, "verified-1", 5)
    assert _prune(tmp_path, retention=2) == ["damaged-1", "usable-1", "verified-1"]
    _folder(tmp_path, "verified-2", 4)
    # Negative control: two newer verified ones supersede both older copies.
    assert _prune(tmp_path, retention=2) == ["verified-1", "verified-2"]


def test_an_unknown_backup_is_never_removed_even_when_superseded(tmp_path, alerts):
    _folder(tmp_path, "unknown-1", 10)
    for n in range(3):
        _folder(tmp_path, f"verified-{n}", 3 - n)
    assert _prune(tmp_path, retention=2) == ["unknown-1", "verified-1", "verified-2"]
    assert alerts and alerts[-1][0] == "backup.documents_kept"


def test_the_newest_usable_backup_stays_until_a_newer_one_verifies(tmp_path, alerts):
    _folder(tmp_path, "verified-1", 10)
    _folder(tmp_path, "usable-1", 5)  # newer than every verified one
    _folder(tmp_path, "failed-1", 1)
    assert _prune(tmp_path, retention=1) == ["failed-1", "usable-1", "verified-1"]


def test_backups_that_pile_up_unproven_are_said_not_deleted(tmp_path, alerts):
    for n in range(6):
        _folder(tmp_path, f"usable-{n}", 10 - n)
    assert len(_prune(tmp_path, retention=2)) == 6
    assert [key for key, *_ in alerts] == ["backup.documents_kept"]
    # Negative control: as many as the rule itself keeps raise nothing.
    for path in list(tmp_path.glob("document-store-usable-*"))[:2]:
        for child in path.iterdir():
            child.unlink()
        path.rmdir()
    alerts.clear()
    _prune(tmp_path, retention=2)
    assert alerts == []
