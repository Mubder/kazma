"""Every restore brings X back paused, and the owner's override back off.

A restore brings back X as it was: its queues, the connected account's
verification, an owner override of the release qualification
(``x_api.owner_override``). A migration import paused X at once; a
whole-install restore from the universal backup (``backup.restore``) and a
Postgres point-in-time restore (``kazma restore postgres``) did not, so an
override on at backup time came back on with no one's click, and X published
from restored queues with an account nobody had tested again.

Each restore now brings a note into the data folder the restored install
starts on (``backup.restore_marker``): every universal backup carries it in
its assets, and ``kazma restore postgres`` writes it. The first start acts on it before any X loop
runs: X paused as after a migration, and the restore time recorded, which
voids an override accepted before it. While the note waits, X reads as paused
and the override as restored.

The whole-install restore is driven through ``restore_files`` on a real
universal backup of a real settings database (restic replaced by what it
does, ``tests/test_restore_layout.py``). Controls: the restored record is
really there, and without the note it would hold; an override accepted
after the restore, for the account tested again, holds.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from kazma_core.backup import restore_marker
from kazma_core.config_store import ConfigStore, get_config_store, set_config_store
from kazma_core.tenant_context import tenant_scope
from kazma_core.x_api import owner_override
from kazma_core.x_api.account_binding import credential_revision
from kazma_core.x_api.config import XCredentials
from kazma_core.x_api.owner_override import ACKNOWLEDGEMENT_VERSION, OVERRIDE_KEY
from kazma_core.x_api.restore import restore_paused

ACCOUNT = "101"
CREDS = XCredentials("k", "s", "t", "ts")


def _account(at: float) -> dict:
    """The connected account as Settings' Test leaves it, verified at *at*."""
    return {"id": ACCOUNT, "username": "KazmaAI", "protected": False,
            "credential_revision": credential_revision(CREDS), "verified_at": at}


def _override(at: float) -> dict:
    return {"enabled": True, "accepted_by": "owner", "accepted_at": at, "account_id": ACCOUNT,
            "acknowledgement": ACKNOWLEDGEMENT_VERSION}


@pytest.fixture
def own_data(tmp_path, monkeypatch):
    """A data folder of the test's own, X's credentials fixed, X's stores in it."""
    from kazma_core.x_api.schedule import reset_x_scheduled_store

    folder = tmp_path / "kazma-data"
    folder.mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(folder))
    monkeypatch.setattr("kazma_core.x_api.config._load_credentials", lambda: CREDS)
    reset_x_scheduled_store(folder / "x_scheduled.db")
    yield folder
    reset_x_scheduled_store(tmp_path / "after_scheduled.db")


@pytest.fixture
def started_on(monkeypatch):
    """Start on a settings database: the store every reader asks, put back after."""
    before = get_config_store()
    opened: list[ConfigStore] = []

    def start(settings_db: Path, yaml_path: Path) -> ConfigStore:
        store = ConfigStore(db_path=str(settings_db), yaml_path=str(yaml_path))
        opened.append(store)
        set_config_store(store)
        return store

    yield start
    set_config_store(before)
    for store in opened:
        store.close()


# ── the whole-install restore (backup.restore.restore_files) ─────────────


@pytest.fixture
def backup_with_override_on(tmp_path, monkeypatch):
    """A real universal backup of an install whose override is on."""
    from kazma_core.backup import universal

    data = tmp_path / "src" / "kazma-data"
    data.mkdir(parents=True)
    (data.parent / ".env").write_text("KAZMA_VAULT_KEY=demo-not-a-key", encoding="utf-8")
    (data.parent / "kazma.yaml").write_text("agent: {}\n", encoding="utf-8")
    source = ConfigStore(db_path=str(data / "settings.db"), yaml_path=str(data.parent / "kazma.yaml"))
    source.set("connectors.x.account", _account(time.time() - 60), category="connectors")
    source.set(OVERRIDE_KEY, _override(time.time() - 30), category="connectors")
    source.close()
    base = data / "backups" / "universal"
    base.mkdir(parents=True)
    monkeypatch.setattr(universal, "_data_dir", lambda: data)
    monkeypatch.setattr(universal, "_universal_dir", lambda: base)
    monkeypatch.setattr(universal, "_backup_progress", {"phase": "idle"})
    monkeypatch.setattr(universal, "_offsite_sync", lambda dest: {"skipped": "test"})
    monkeypatch.setattr(universal, "_snapshot_to_restic", lambda dest: None)
    monkeypatch.setattr(universal, "_pg_dump_state", lambda: {})
    monkeypatch.setattr(universal, "_rebuilt_dirs", lambda: set())
    import kazma_core.backup.neo4j_backup as neo

    monkeypatch.setattr(neo, "export_graph", lambda dest: type("R", (), {"as_dict": lambda self: {}})())
    monkeypatch.setattr(universal, "_alert_on_backup_gaps", lambda *a, **k: None)
    universal.perform_universal_backup(trigger="test")
    return next(p for p in base.iterdir() if (p / "manifest.json").is_file())


def test_a_whole_install_restore_brings_x_back_paused_and_the_override_off(
        tmp_path, monkeypatch, backup_with_override_on, started_on):
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.schedule import reset_x_scheduled_store

    from tests.test_restore_layout import _restore

    import json

    # The backup carries the note in its assets, and says so.
    manifest = json.loads((backup_with_override_on / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["restore_note"] is True and manifest["complete"] is True
    assert (backup_with_override_on / "assets" / restore_marker.MARKER_NAME).is_file()
    res, target = _restore(tmp_path, monkeypatch, backup_with_override_on)
    steps = {step["step"]: step for step in res.steps}
    assert steps["assemble"]["ok"] and steps["layout readable by Kazma"]["ok"], res.steps
    restored = target / "kazma-data"
    assert (restored / restore_marker.MARKER_NAME).is_file()  # laid out with the assets

    # The restored install, before its first start acted on the note.
    monkeypatch.setenv("KAZMA_DATA_DIR", str(restored))
    monkeypatch.setattr("kazma_core.x_api.config._load_credentials", lambda: CREDS)
    reset_x_scheduled_store(restored / "x_scheduled.db")
    started_on(restored / "settings.db", target / "kazma.yaml")
    with tenant_scope("default"):
        # The record really came back with the backup, on ...
        assert owner_override._stored_record()["enabled"] is True
        assert owner_override.override_state()["reason"] == "restored" and restore_paused()
        # ... and without the note it would hold: the gap this closes.
        note = restored / restore_marker.MARKER_NAME
        aside = restored / "note-aside"
        note.rename(aside)
        assert owner_override.override_state()["active"]
        aside.rename(note)

        # The first start (kazma_ui.app._on_startup) acts on the note.
        assert restore_marker.apply_pending() is True
        assert not note.exists()
        state = owner_override.override_state()
        assert (state["enabled"], state["active"], state["reason"]) == (True, False, "restored")
        assert restore_paused() and get_x_config().account_id == ""  # X waits for its account
        assert not restore_marker.apply_pending()  # once

        # The control: the account tested again, the override turned on again, holds.
        get_config_store().set("connectors.x.account", _account(time.time() + 1), category="connectors")
        assert get_x_config().account_id == ACCOUNT
        assert owner_override.override_state()["reason"] == "restored"  # still not by itself
        assert owner_override.set_override(enabled=True, actor="owner")["active"]
    reset_x_scheduled_store(tmp_path / "after_scheduled.db")


# ── the Postgres point-in-time restore (kazma restore postgres) ──────────


def test_a_postgres_point_in_time_restore_leaves_the_note(tmp_path, monkeypatch, own_data, started_on, capsys):
    from kazma_cli import setup as cli_setup
    from kazma_core import postgres_service
    from kazma_core.backup import wal_archive

    store = started_on(own_data / "settings.db", tmp_path / "kazma.yaml")
    with tenant_scope("default"):
        store.set("connectors.x.account", _account(time.time() - 60), category="connectors")
        store.set(OVERRIDE_KEY, _override(time.time() - 30), category="connectors")
        assert owner_override.override_state()["active"]  # the control: on before the restore
    record = {"wal_archive_dir": str(tmp_path / "wal")}
    monkeypatch.setattr(postgres_service, "read_record", lambda: {"postgres": record})
    monkeypatch.setattr(wal_archive, "generation_for", lambda to, rec: rec)
    monkeypatch.setattr(wal_archive, "_base_root", lambda gen: tmp_path / "base")
    monkeypatch.setattr(wal_archive, "restore_to", lambda *a, **k: ["start the restored server"])
    assert cli_setup.run_restore(["postgres", "--to", "2026-12-18 10:00", "--into", str(tmp_path / "pitr")]) == 0
    assert "X publishing is paused" in capsys.readouterr().out
    with tenant_scope("default"):
        assert restore_marker.pending() and restore_paused()
        assert owner_override.override_state()["reason"] == "restored"
        assert restore_marker.apply_pending()
        assert owner_override.override_state()["reason"] == "restored" and restore_paused()


# ── a migration import whose settings came whole from a Postgres dump ────


def test_a_migration_with_a_postgres_dump_pauses_x(tmp_path, own_data, started_on):
    from kazma_core.migration.importer import ImportReport, _guard_restored_x

    store = started_on(own_data / "settings.db", tmp_path / "kazma.yaml")
    with tenant_scope("default"):
        store.set("connectors.x.account", _account(time.time() - 60), category="connectors")
        store.set(OVERRIDE_KEY, _override(time.time() - 30), category="connectors")
        # The control: no X database and no dump, nothing to guard.
        assert _guard_restored_x([], ImportReport())
        assert not restore_paused() and owner_override.override_state()["active"]
        assert _guard_restored_x([], ImportReport(), settings_whole=True)
        assert restore_paused() and owner_override.override_state()["reason"] == "restored"


# ── the first start acts on the note ─────────────────────────────────────


def test_the_first_start_acts_on_the_note_before_x_runs(tmp_path, own_data):
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    assert not restore_marker.apply_pending()  # the control: no note, nothing done
    assert not get_config_store().get("system.x.restore_paused", False)
    restore_marker.write(own_data, source="test")
    try:
        with TestClient(create_app()):
            assert not restore_marker.pending()
            assert get_config_store().get("system.x.restore_paused") is True
            assert get_config_store().get("system.x.restore_verification_after", 0) > time.time() - 300
    finally:
        (own_data / restore_marker.MARKER_NAME).unlink(missing_ok=True)
        get_config_store().delete("system.x.restore_paused")
        get_config_store().delete("system.x.restore_verification_after")


def test_resume_acts_on_a_note_no_start_acted_on(tmp_path, own_data, started_on):
    from kazma_core.x_api.restore import resume_verified_account

    store = started_on(own_data / "settings.db", tmp_path / "kazma.yaml")
    with tenant_scope("default"):
        store.set("connectors.x.account", _account(time.time() - 60), category="connectors")
        restore_marker.write(own_data, source="test")
        with pytest.raises(ValueError, match="after this restore"):
            resume_verified_account()
        assert not restore_marker.pending() and restore_paused()
        # The control: tested again after the restore, it resumes.
        store.set("connectors.x.account", _account(time.time() + 1), category="connectors")
        resume_verified_account()
        assert not restore_paused()
