"""A drill never calls a copy that is still on its way a failure (2026-12-05).

On live the owner switched the encrypted cloud copy on, clicked Back Up Now
and then Prove a restore, as the page's steps say, and got FAIL 46/48:
``cloud:postgres`` (the dump's snapshot reached the bucket eleven seconds
after the drill listed it: Back Up Now queues the dump as a task) and
``cloud:wal_archive`` (the WAL archive's first encrypted copy waited for the
15-minute sweep). Twenty minutes later the same drill passed 51/51.

``copy_window`` answers whether a copy is still on its way, bounded; every
drill check that reads a copy asks it first (``restore_drill._missing_copy``)
and says "still being copied" (unverified, no alert) inside the window, and
FAIL past it -- each case below has that control. Switching the copy on sends
the WAL archive at once, off the event loop.

The class gate at the end enumerates, from Kazma's real source, every step
that writes a copy (a restic backup, a provider's upload) and every drill
check that fails on a missing copy, with negative controls.

restic, Postgres, the bucket and the clock are stubbed: no network, no
install data.
"""

from __future__ import annotations

import ast
import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from kazma_core.backup import copy_window, restore_drill, universal, wal_archive
from kazma_core.backup import encrypted_cloud as ec
from kazma_core.backup import restic_repo as rr
from kazma_core.backup import restore as restore_mod
from kazma_core.backup.restore_drill import DrillResult
from kazma_core.config_store import get_config_store

_REPO = "s3:https://demo-account.r2.cloudflarestorage.com/kazma-backup/kazma-restic"
_GRACE = copy_window.COPY_GRACE_S
_ROOT = Path(__file__).resolve().parents[1]

_KEYS = (ec.ENABLED_KEY, ec.SWITCHED_ON_KEY, ec.WAL_COPY_KEY, ec.DRILL_KEY, ec.LAST_COPY_KEY,
         rr.PASSWORD_OFFSITE_ACK_KEY)


@pytest.fixture
def store():
    s = get_config_store()
    for key in _KEYS:
        s.delete(key)
    yield s
    for key in _KEYS:
        s.delete(key)


@pytest.fixture
def later(monkeypatch):
    """Move copy_window's clock forward by *seconds* (the drill reads it)."""
    def move(seconds: float) -> None:
        now = time.time() + seconds
        monkeypatch.setattr(copy_window, "time", SimpleNamespace(time=lambda: now))
    return move


@pytest.fixture
def no_dumps(tmp_path, monkeypatch):
    folder = tmp_path / "pg"
    folder.mkdir()
    monkeypatch.setattr("kazma_core.db.pg_backup.pg_backup_dir", lambda: folder)
    return folder


@pytest.fixture
def idle(monkeypatch):
    """No backup is running in this process."""
    monkeypatch.setattr(universal, "_backup_progress", {"phase": "idle"})


def _running(monkeypatch, generation: int) -> None:
    """The backup that writes folder *generation* is running here (its
    copies are made at its end)."""
    monkeypatch.setattr(universal, "_backup_progress",
                        {"phase": "offsite", "detail": "Encrypted cloud copy…", "started_ts": generation + 1.0})


def _status(res: DrillResult, name: str) -> dict:
    rows = [c for c in res.checks if c["check"] == name]
    assert rows, (name, res.summary())
    return rows[-1]


@pytest.fixture
def cloud(monkeypatch, tmp_path, no_dumps, idle):
    """A cloud copy whose newest generation restores and checks clean, with
    no Postgres dump in it and no WAL archive here: each test changes one
    thing."""
    generation = int(time.time()) - 30
    point = restore_mod.RestorePoint(generation=generation, snapshot_id="abc12345", taken_at="t", repo=_REPO)
    monkeypatch.setattr(ec, "repo_for_backup", lambda: _REPO)
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "ensure_password", lambda **_: ("demo-pass", False))
    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: [point])
    monkeypatch.setattr(rr, "restore", lambda *a, **k: rr.ResticResult(ok=True))
    monkeypatch.setattr(restore_mod, "_find_backup_root", lambda tree: tmp_path)
    monkeypatch.setattr(restore_mod, "_postgres_not_used", lambda root: False)
    clean = DrillResult(backup_dir="x")
    clean.add("manifest:present", True)
    monkeypatch.setattr(restore_drill, "verify_backup", lambda root, scratch_dir=None: clean)
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: generation)
    monkeypatch.setattr(wal_archive, "archive_set_up", lambda: False)
    return SimpleNamespace(point=point, generation=generation)


def _drill(tmp_path: Path) -> DrillResult:
    res = DrillResult(backup_dir="(encrypted cloud copy)")
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    restore_drill._cloud_drill(res, scratch)
    return res


# ── The Postgres dump Back Up Now queued ──────────────────────────────────


def test_a_queued_dump_is_still_being_copied_not_a_failure(cloud, tmp_path):
    from kazma_core.memory.task_queue import enqueue_task

    assert enqueue_task("native_pg_backup", {})        # Back Up Now queues it beside the backup
    res = _drill(tmp_path)
    row = _status(res, "cloud:postgres")
    assert row["status"] == "unverified" and row.get("copying"), res.summary()
    assert "still being copied" in row["detail"] and "native_pg_backup" in row["detail"]
    assert res.verdict == "UNVERIFIED" and res.only_copying and not res.failures


def test_control_a_queued_dump_past_the_grace_is_a_failure(cloud, tmp_path, later):
    from kazma_core.memory.task_queue import enqueue_task

    enqueue_task("native_pg_backup", {})
    later(_GRACE + 60)                                  # it never ran: the copy never came
    res = _drill(tmp_path)
    assert _status(res, "cloud:postgres")["status"] == "failed", res.summary()
    assert res.verdict == "FAIL" and not res.only_copying


def test_a_fresh_dump_newer_than_the_copys_is_still_being_copied(cloud, tmp_path, no_dumps):
    (no_dumps / f"pg_shared_{int(time.time()) - 20}.dump").write_bytes(b"PGDMP")
    res = _drill(tmp_path)
    assert _status(res, "cloud:postgres").get("copying"), res.summary()


def test_control_a_dump_older_than_the_grace_that_never_arrived_fails(cloud, tmp_path, no_dumps):
    (no_dumps / f"pg_shared_{int(time.time()) - _GRACE - 60}.dump").write_bytes(b"PGDMP")
    res = _drill(tmp_path)
    assert _status(res, "cloud:postgres")["status"] == "failed", res.summary()


def test_control_with_no_dump_on_its_way_the_missing_dump_fails(cloud, tmp_path):
    res = _drill(tmp_path)
    assert _status(res, "cloud:postgres")["status"] == "failed"
    assert _status(res, "cloud:postgres")["detail"] == "no Postgres dump in the encrypted cloud copy"


# ── The WAL archive's first encrypted copy ────────────────────────────────


def _wal_drill(tmp_path: Path, monkeypatch, listed: list | None = None) -> DrillResult:
    """The WAL archive's copy read back from a repository that answers with
    *listed* (``[]``: it holds no ``pgwal`` snapshot; None: it could not be
    listed)."""
    monkeypatch.setattr(rr, "snapshots_listed", lambda *a, **k: listed)
    res = DrillResult(backup_dir="x")
    restore_drill._check_cloud_wal(_REPO, "demo-pass", tmp_path, res)
    return res


def test_the_wal_copy_just_after_the_switch_on_is_still_being_copied(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - 60, category="system")
    row = _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive")
    assert row["status"] == "unverified" and row.get("copying") and "switched on" in row["detail"]


def test_control_a_listing_that_failed_inside_the_window_is_a_failure(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - 60, category="system")
    row = _status(_wal_drill(tmp_path, monkeypatch, listed=None), "cloud:wal_archive")
    assert row["status"] == "failed" and "could not be listed" in row["detail"], (
        "a copy that could not be read is not one on its way")


def test_control_a_wal_copy_that_failed_since_the_switch_on_is_a_failure(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - 120, category="system")
    store.set(ec.WAL_COPY_KEY, {"at": time.time() - 30, "ok": False, "error": "HTTP 403"}, category="system")
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive")["status"] == "failed"


def test_a_wal_copy_kazmas_own_stop_cut_short_is_still_on_its_way(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - 120, category="system")
    store.set(ec.WAL_COPY_KEY, {"at": time.time() - 30, "ok": False, "interrupted": True}, category="system")
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive").get("copying")


def test_a_wal_copy_from_before_the_switch_on_is_not_this_switch_ons(store, tmp_path, monkeypatch):
    store.set(ec.WAL_COPY_KEY, {"at": time.time() - 3 * 86400, "ok": True, "segment": "x"}, category="system")
    store.set(ec.SWITCHED_ON_KEY, time.time() - 60, category="system")
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive").get("copying")


def test_control_the_wal_copy_past_the_grace_is_a_failure(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - _GRACE - 60, category="system")
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive")["status"] == "failed"


def test_control_a_good_wal_copy_since_the_switch_on_and_none_there_fails(store, tmp_path, monkeypatch):
    store.set(ec.SWITCHED_ON_KEY, time.time() - 120, category="system")
    store.set(ec.WAL_COPY_KEY, {"at": time.time() - 30, "ok": True, "segment": "x"}, category="system")
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive")["status"] == "failed"


def test_control_a_switch_on_of_unknown_time_opens_no_window(store, tmp_path, monkeypatch):
    assert _status(_wal_drill(tmp_path, monkeypatch, listed=[]), "cloud:wal_archive")["status"] == "failed"


# ── The newest backup, still copying at its end ───────────────────────────


def test_the_newest_backup_still_being_copied_is_not_a_failure(cloud, tmp_path, monkeypatch):
    newer = cloud.generation + 600
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: newer)
    _running(monkeypatch, newer)
    row = _status(_drill(tmp_path), "cloud:current")
    assert row["status"] == "unverified" and row.get("copying") and "still running" in row["detail"]


def test_control_a_newer_backup_no_running_backup_is_copying_fails(cloud, tmp_path, monkeypatch):
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: cloud.generation + 600)
    assert _status(_drill(tmp_path), "cloud:current")["status"] == "failed"


def test_control_a_running_backup_does_not_cover_an_older_backup_it_is_not_writing(cloud, tmp_path, monkeypatch):
    newer = cloud.generation + 600
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: newer)
    _running(monkeypatch, newer + 3600)     # a later backup: it is not copying `newer`
    assert _status(_drill(tmp_path), "cloud:current")["status"] == "failed"


def test_control_a_stale_backup_progress_opens_no_window(cloud, tmp_path, monkeypatch):
    old = int(time.time()) - 3600
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: old)
    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: [
        restore_mod.RestorePoint(generation=old - 600, snapshot_id="a", taken_at="t", repo=_REPO)])
    _running(monkeypatch, old)               # an hour in: universal calls it stale (30 min)
    assert _status(_drill(tmp_path), "cloud:current")["status"] == "failed"


def test_the_first_copy_still_being_made_is_not_no_copy(cloud, tmp_path, monkeypatch):
    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: [])
    _running(monkeypatch, cloud.generation)
    assert _status(_drill(tmp_path), "cloud:generation").get("copying")


def test_control_no_copy_and_no_backup_running_fails(cloud, tmp_path, monkeypatch):
    monkeypatch.setattr(restore_mod, "list_restore_points", lambda repo, pw: [])
    assert _status(_drill(tmp_path), "cloud:generation")["status"] == "failed"


def test_the_scheduled_backup_task_still_running_covers_its_folder(cloud, tmp_path, monkeypatch):
    import sqlite3

    from kazma_core.memory.task_queue import enqueue_task
    from kazma_core.paths import memory_ops_db

    tid = enqueue_task("universal_backup", {})
    conn = sqlite3.connect(memory_ops_db())
    try:
        with conn:                                      # commits; closed below
            conn.execute("UPDATE memory_task_queue SET status = 'processing' WHERE id = ?", (tid,))
    finally:
        conn.close()
    newer = int(time.time())
    monkeypatch.setattr(restore_drill, "_newest_local_generation", lambda: newer)
    assert _status(_drill(tmp_path), "cloud:current").get("copying")


# ── The zip's upload, and the daily drill's newest folder ──────────────────


def _folder(base: Path, name: int, offsite: dict | None) -> Path:
    d = base / str(name)
    d.mkdir(parents=True)
    if offsite is not None:
        (d / "manifest.json").write_text(json.dumps({"offsite": offsite}), encoding="utf-8")
    return d


def test_a_zip_upload_in_flight_is_still_being_copied(tmp_path, monkeypatch):
    gen = int(time.time()) - 10
    d = _folder(tmp_path, gen, {"status": "pending", "note": "cloud upload in flight at archive time"})
    _running(monkeypatch, gen)
    res = DrillResult(backup_dir="x")
    restore_drill._check_offsite_object(d, res)
    assert _status(res, "offsite:object").get("copying"), res.summary()


def test_control_a_zip_upload_still_pending_with_no_backup_running_fails(tmp_path, idle):
    d = _folder(tmp_path, int(time.time()) - 10, {"status": "pending"})
    res = DrillResult(backup_dir="x")
    restore_drill._check_offsite_object(d, res)
    row = _status(res, "offsite:object")
    assert row["status"] == "failed" and "never finished" in row["detail"]


@pytest.fixture
def backups(tmp_path, monkeypatch):
    base = tmp_path / "universal"
    base.mkdir()
    monkeypatch.setattr(universal, "_universal_dir", lambda: base)
    monkeypatch.setattr(restore_drill, "_latest_pg_dump", lambda: None)
    monkeypatch.setattr("kazma_core.db.pg_backup.pg_backup_enabled", lambda: False)
    seen: list[str] = []

    def verify(backup_dir, pg_dump=None, scratch_dir=None):
        seen.append(Path(backup_dir).name)
        res = DrillResult(backup_dir=str(backup_dir))
        res.add("manifest:present", (Path(backup_dir) / "manifest.json").is_file())
        return res

    monkeypatch.setattr(restore_drill, "verify_backup", verify)
    return SimpleNamespace(base=base, seen=seen)


def _two_backups(base: Path) -> tuple[int, int]:
    import os

    older, newest = int(time.time()) - 86400, int(time.time()) - 20
    _folder(base, older, {"skipped": "zip off"})
    _folder(base, newest, None)                       # still writing: no manifest yet
    os.utime(base / str(older), (older, older))
    return older, newest


def test_the_daily_drill_proves_the_newest_finished_backup_while_one_is_written(backups, monkeypatch):
    older, newest = _two_backups(backups.base)
    _running(monkeypatch, newest)
    res = restore_drill.run_drill()
    assert backups.seen == [str(older)]
    assert _status(res, "backup:newest").get("copying") and res.only_copying, res.summary()


def test_control_a_backup_with_no_manifest_and_nothing_writing_it_fails(backups, idle):
    _older, newest = _two_backups(backups.base)
    res = restore_drill.run_drill()
    assert backups.seen == [str(newest)]
    assert _status(res, "manifest:present")["status"] == "failed" and res.verdict == "FAIL"


# ── Said, kept, and alerted only on a real failure ────────────────────────


def test_the_kept_verdict_names_what_is_still_being_copied(store, monkeypatch):
    def body(res, scratch):
        res.add("cloud:restore", True)
        restore_drill._missing_copy(res, "cloud:postgres", "none", "a Postgres dump is queued")

    monkeypatch.setattr(restore_drill, "_cloud_drill", body)
    restore_drill.run_cloud_drill()
    kept = store.get(ec.DRILL_KEY)
    assert kept["verdict"] == "UNVERIFIED" and kept["copying"] == ["cloud:postgres"] and kept["only_copying"] is True


def _deep(monkeypatch, cloud_result: DrillResult) -> DrillResult:
    monkeypatch.setattr(restore_drill, "_latest_pg_dump", lambda: None)
    monkeypatch.setattr("kazma_core.db.pg_backup.pg_backup_enabled", lambda: False)
    monkeypatch.setattr(restore_drill, "_check_restic_data", lambda res: None)
    monkeypatch.setattr(ec, "repo_for_backup", lambda: _REPO)
    monkeypatch.setattr(restore_drill, "run_cloud_drill", lambda **_k: cloud_result)
    monkeypatch.setattr(universal, "latest_universal_backup", lambda: None)
    return restore_drill.run_deep_drill()


@pytest.fixture
def alerted(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *a, **k: sent.append(key) or True)
    return sent


def test_the_weekly_deep_drill_inside_the_window_alerts_nobody(monkeypatch, alerted):
    inner = DrillResult(backup_dir="cloud")
    inner.add("cloud:restore", True)
    restore_drill._missing_copy(inner, "cloud:wal_archive", "gone", "switched on 2 min ago")
    deep = _deep(monkeypatch, inner)
    assert deep.only_copying and _status(deep, "cloud:wal_archive").get("copying")
    restore_drill._report(deep, "deep: ")
    assert alerted == []
    now = 1_800_000_000.0
    due_again = restore_drill._stamp_after(deep, now, restore_drill.DEEP_DRILL_INTERVAL_HOURS)
    assert due_again + restore_drill.DEEP_DRILL_INTERVAL_HOURS * 3600 == now + _GRACE, (
        "it falls due again once the window has passed, not in a week")


def test_control_the_weekly_deep_drill_past_the_window_alerts(monkeypatch, alerted):
    inner = DrillResult(backup_dir="cloud")
    restore_drill._missing_copy(inner, "cloud:wal_archive", "gone", "")
    deep = _deep(monkeypatch, inner)
    restore_drill._report(deep, "deep: ")
    assert alerted == ["backup.restore_drill_failed"]
    assert restore_drill._stamp_after(deep, 5.0, restore_drill.DEEP_DRILL_INTERVAL_HOURS) == 5.0


def test_a_real_failure_beside_a_copy_on_its_way_still_alerts(alerted):
    res = DrillResult(backup_dir="x")
    res.add("cloud:restore", False, "restic could not read the snapshot")
    restore_drill._missing_copy(res, "cloud:postgres", "none", "a dump is queued")
    restore_drill._report(res, "")
    assert alerted == ["backup.restore_drill_failed"]


# ── Switching on sends the WAL archive at once, off the loop ──────────────


@pytest.fixture
def client(tmp_path, store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router

    monkeypatch.setattr(ec, "switch_on_problem", lambda **_k: "")
    monkeypatch.setattr(ec, "page_state", lambda: {"state": "new"})
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "settings.html").write_text("ok")
    app = FastAPI()
    app.include_router(create_settings_router(
        MagicMock(), get_config_store(), Jinja2Templates(directory=str(tmp_path / "templates"))))
    # One event loop for the whole test, as the server has: a client made
    # without `with` runs each request on its own loop and closes it with the
    # response, so the switch-on's background WAL copy (spawn_background) was
    # cancelled before its worker thread started whenever the runner was busy
    # (CI on d51db7c2f: "the switch-on sent no WAL copy").
    with TestClient(app) as test_client:
        yield test_client


def test_switching_on_sends_the_wal_archive_once_off_the_loop(client, store, monkeypatch):
    import asyncio

    calls: list[dict] = []
    done = threading.Event()

    def push() -> dict:
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        calls.append({"on_loop": on_loop})
        done.set()
        return {"ok": True}

    monkeypatch.setattr(wal_archive, "push_encrypted_now", push)
    before = time.time()
    saved = client.put("/api/settings/backup/encrypted-cloud", json={"enabled": True, "passphrase_offsite": True})
    assert saved.status_code == 200 and saved.json()["state"] == "new"
    assert done.wait(10), "the switch-on sent no WAL copy"
    assert calls == [{"on_loop": False}], "one push, in a worker thread, never on the event loop"
    assert store.get(ec.ENABLED_KEY) is True and float(store.get(ec.SWITCHED_ON_KEY)) >= before

    # Saved again while on: no second push, and the switch-on time stays.
    kept = store.get(ec.SWITCHED_ON_KEY)
    client.put("/api/settings/backup/encrypted-cloud", json={"enabled": True})
    client.put("/api/settings/backup/encrypted-cloud", json={"enabled": False})
    assert len(calls) == 1 and store.get(ec.SWITCHED_ON_KEY) == kept


def test_a_failed_first_wal_copy_never_fails_the_switch_on(client, store, monkeypatch, alerted):
    def refused(*_a, **_k):
        raise OSError("the archive folder could not be read")

    monkeypatch.setattr(wal_archive, "archive_set_up", lambda: True)
    monkeypatch.setattr(wal_archive, "archive_dir_for", lambda record=None: Path("archive"))
    monkeypatch.setattr(wal_archive, "_push_encrypted", refused)
    real = wal_archive.push_encrypted_now
    answers: list[dict] = []
    done = threading.Event()

    def watched() -> dict:
        try:
            answers.append(real())
        finally:
            done.set()
        return answers[-1]

    monkeypatch.setattr(wal_archive, "push_encrypted_now", watched)
    saved = client.put("/api/settings/backup/encrypted-cloud", json={"enabled": True, "passphrase_offsite": True})
    assert saved.status_code == 200
    # The push the switch-on started, waited for before this test's patches go.
    assert done.wait(10), "the switch-on sent no WAL copy"
    assert answers == [{"ok": False, "error": "OSError"}], "said and answered, never raised"
    assert "backup.restic_snapshot_failed" in alerted


def test_the_first_copy_asks_the_switch_and_never_goes_plain(store, monkeypatch):
    monkeypatch.setattr(wal_archive, "archive_set_up", lambda: True)
    monkeypatch.setattr(wal_archive, "_push_offsite", lambda *a, **k: pytest.fail("never the plain push"))
    monkeypatch.setattr(wal_archive, "_push_encrypted", lambda *a, **k: pytest.fail("switched off: nothing goes"))
    assert wal_archive.push_encrypted_now()["skipped"] == "the encrypted cloud copy is off"


def test_a_good_wal_copy_from_before_the_switch_on_is_made_again(store, tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "000000010000000000000001").write_bytes(b"x")
    monkeypatch.setattr(ec, "repo_for_backup", lambda: _REPO)
    monkeypatch.setattr(rr, "restic_available", lambda: True)
    monkeypatch.setattr(rr, "ensure_password", lambda **_: ("demo-pass", False))
    sent: list[list[str]] = []

    def backup(repo, pw, paths, **_k):
        sent.append(paths)
        return rr.ResticResult(ok=True, detail={"snapshot_id": "s1"})

    monkeypatch.setattr(rr, "backup", backup)
    mark = {"segment": "000000010000000000000001", "bases": []}
    store.set(ec.WAL_COPY_KEY, {"at": time.time() - 86400, "ok": True, "repo": _REPO, **mark}, category="system")
    store.set(ec.SWITCHED_ON_KEY, time.time() - 5, category="system")
    out = wal_archive._push_encrypted(archive, root=tmp_path / "bases")
    assert out["ok"] and len(sent) == 1, "a copy of an earlier switch-on is made again"
    assert float(store.get(ec.WAL_COPY_KEY)["at"]) >= float(store.get(ec.SWITCHED_ON_KEY))
    # Control: now current, nothing new: nothing is sent.
    assert wal_archive._push_encrypted(archive, root=tmp_path / "bases")["ok"] and len(sent) == 1


# ── The page's words, in both languages ───────────────────────────────────


def test_the_page_says_still_being_copied_in_english_and_arabic():
    import re

    from kazma_ui.i18n.catalog.settings import TRANSLATIONS as STRINGS

    for key in ("settings.bkc.drill_copying", "settings.bkc.copying_backup",
                "settings.bkc.copying_postgres", "settings.bkc.copying_wal"):
        assert STRINGS[key]["en"] and re.search(r"[؀-ۿ]", STRINGS[key]["ar"]), key
    for lang in ("en", "ar"):
        assert "{time}" in STRINGS["settings.bkc.drill_copying"][lang]
        assert "{what}" in STRINGS["settings.bkc.drill_copying"][lang]
    js = (_ROOT / "kazma-ui/kazma_ui/static/js/settings_ops.js").read_text(encoding="utf-8")
    for name, window in copy_window.CHECKS.items():
        if name.startswith("cloud:"):
            assert f"'{name}'" in js, f"the page has no words for {name}, which the cloud drill can report"


# ── The class gate: every writer and every check, from the source ─────────


def _git_files(prefix: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", prefix], cwd=_ROOT, capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line.endswith(".py")]


def _copy_writes(source: str) -> list[str]:
    """The outermost functions of *source* that write a copy: a restic
    backup (``restic_repo.backup``, or ``backup`` imported from it under
    any name) or a provider's ``upload_file``."""
    tree = ast.parse(source)
    restic_names = {a.asname or a.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    and (node.module or "").endswith("backup.restic_repo") for a in node.names if a.name == "backup"}
    found: list[str] = []

    def writes(call: ast.Call) -> bool:
        f = call.func
        if isinstance(f, ast.Attribute):
            return f.attr == "upload_file" or (f.attr == "backup" and isinstance(f.value, ast.Name)
                                               and f.value.id in {"restic_repo", "rr"})
        return isinstance(f, ast.Name) and f.id in restic_names

    for top in tree.body:
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(isinstance(n, ast.Call) and writes(n) for n in ast.walk(top)):
                found.append(top.name)
    return found


def test_every_step_that_writes_a_copy_names_its_window():
    seen: set[tuple[str, str]] = set()
    for rel in _git_files("kazma-core/kazma_core") + _git_files("kazma-ui/kazma_ui"):
        if rel.endswith("backup/restic_repo.py") or rel.endswith("backup/cloud_sync.py"):
            continue                    # the writers' own definitions, not steps that write a copy
        source = (_ROOT / rel).read_text(encoding="utf-8")
        if "backup" not in source and "upload_file" not in source:
            continue
        for fn in _copy_writes(source):
            seen.add((rel, fn))
    missing = sorted(seen - set(copy_window.WRITERS))
    assert not missing, (
        f"these write a copy a drill may read back, and no window answers for them: {missing}. "
        "Add each to copy_window.WRITERS with its window (or 'none: <why>' when no drill reads it)")
    stale = sorted(set(copy_window.WRITERS) - seen)
    assert not stale, f"copy_window.WRITERS names steps that no longer write a copy: {stale}"
    for where, window in copy_window.WRITERS.items():
        assert window in copy_window.WINDOWS or window.startswith("none: "), (where, window)


def test_control_the_writer_scan_finds_an_undeclared_copy():
    sample = (
        "from kazma_core.backup.restic_repo import backup as rb\n"
        "def _new_copy(p):\n    return rb('repo', 'pw', [p])\n"
        "async def _new_upload(provider):\n    async def inner():\n        await provider.upload_file('a', 'b')\n"
        "    return await inner()\n"
        "def _reads_only():\n    return restic_repo.snapshots('r', 'p')\n"
    )
    assert _copy_writes(sample) == ["_new_copy", "_new_upload"]


def _missing_copy_calls(source: str) -> dict[str, set[str]]:
    """For each check name ``_missing_copy`` is called with in *source*, the
    ``copy_window`` functions called in the same function."""
    tree = ast.parse(source)
    out: dict[str, set[str]] = {}
    for top in tree.body:
        if not isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        windows = {n.func.attr for n in ast.walk(top) if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                   and n.func.value.id == "copy_window"}
        for n in ast.walk(top):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_missing_copy"
                    and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant)):
                out.setdefault(n.args[1].value, set()).update(windows)
    return out


def _bare_failures(source: str) -> list[str]:
    """``function:check`` for each check of :data:`copy_window.CHECKS` that a
    function fails directly (``res.add(<name>, False, ...)``) without
    judging that check through ``_missing_copy`` anywhere in it. Where it
    does, its other failures of the check are other faults, judged in
    place (a copy that is there and wrong: a segment the record names and
    the copy lacks, a dump that will not restore)."""
    tree = ast.parse(source)
    bad = []
    for top in tree.body:
        if not isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        judged = {n.args[1].value for n in ast.walk(top) if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Name) and n.func.id == "_missing_copy"
                  and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant)}
        for n in ast.walk(top):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "add"
                    and len(n.args) >= 2 and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value in copy_window.CHECKS and n.args[0].value not in judged
                    and isinstance(n.args[1], ast.Constant) and n.args[1].value is False):
                bad.append(f"{top.name}:{n.args[0].value}")
    return bad


def test_every_check_that_reads_a_copy_asks_its_window_first():
    source = (_ROOT / "kazma-core/kazma_core/backup/restore_drill.py").read_text(encoding="utf-8")
    calls = _missing_copy_calls(source)
    for name, window in copy_window.CHECKS.items():
        assert name in calls, f"{name} is never judged through _missing_copy"
        assert f"{window}_copying" in calls[name], (
            f"{name} must ask copy_window.{window}_copying where it may be missing; its function asks {calls[name]}")
        assert callable(getattr(copy_window, f"{window}_copying"))
    assert _bare_failures(source) == [], "a missing copy is failed without asking whether it is on its way"


def test_control_the_check_scan_catches_a_bare_missing_copy_and_a_wrong_window():
    sample = (
        "def _drill(res):\n"
        "    res.add('cloud:postgres', False, 'no Postgres dump in the encrypted cloud copy')\n"
        "    _missing_copy(res, 'cloud:wal_archive', 'gone', copy_window.pg_dump_copying())\n"
        "    res.add('cloud:wal_archive', False, 'a segment the record names is not in it')\n"
    )
    assert _bare_failures(sample) == ["_drill:cloud:postgres"]
    assert _missing_copy_calls(sample) == {"cloud:wal_archive": {"pg_dump_copying"}}
    assert "wal_copying" not in _missing_copy_calls(sample)["cloud:wal_archive"]


def test_the_grace_is_three_sweeps_of_the_real_cadence():
    source = (_ROOT / "kazma-core/kazma_core/memory/worker_bootstrap.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    cadence = next(n.value.value for n in tree.body if isinstance(n, ast.Assign)
                   and any(getattr(t, "id", "") == "_COMMITMENT_GC_INTERVAL_MINUTES" for t in n.targets))
    assert copy_window.SWEEP_MINUTES == cadence
    assert copy_window.COPY_GRACE_S == 3 * cadence * 60
