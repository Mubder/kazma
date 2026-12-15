"""Migration import must not mutate live SQLite before PG validation (audit C-2)."""

from __future__ import annotations

import hashlib
import sqlite3
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

from kazma_core.migration.bundle import BUNDLE_VERSION, KazmaBundle, Manifest
from kazma_core.migration.importer import import_bundle

import pytest

# Verified against a real Postgres; the CI Postgres job runs every test
# carrying this marker (scripts/postgres_suite.py).
pytestmark = pytest.mark.postgres


def _write_pg_bundle(path: Path, *, dump_bytes: bytes = b"not-a-real-pg-dump") -> Path:
    files: dict[str, bytes | str] = {
        "meta.env": "KAZMA_VAULT_KEY=\n",
        "config.yaml": "agent:\n  name: x\n",
        "pathmap.json": "{}\n",
        "data/cron.db": b"LIVE-SHOULD-NOT-SEE-THIS",
        "data/postgres.dump": dump_bytes,
    }
    hashes = {
        name: hashlib.sha256(
            data.encode() if isinstance(data, str) else data
        ).hexdigest()
        for name, data in files.items()
    }
    manifest = Manifest(
        bundle_version=BUNDLE_VERSION,
        source_workspace_root="",
        source_data_dir="",
        file_hashes=hashes,
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", manifest.to_json())
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def _write_live_sqlite(path: Path, marker: str) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES (?)", (marker,))
    conn.commit()
    conn.close()


def _live_marker(path: Path) -> str:
    conn = sqlite3.connect(str(path))
    row = conn.execute("SELECT v FROM t").fetchone()
    conn.close()
    return str(row[0]) if row else ""


def test_sqlite_target_aborts_before_swap(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "kazma-data"
    data.mkdir()
    live = data / "cron.db"
    _write_live_sqlite(live, "ORIGINAL-LIVE")
    bundle = _write_pg_bundle(tmp_path / "b.zip")

    monkeypatch.setattr("kazma_core.paths.data_dir", lambda **_: data)

    with patch("kazma_core.db.backend.is_postgres", return_value=False):
        report = import_bundle(
            bundle,
            target_workspace_root=str(tmp_path),
        )

    assert report.ok is False
    assert any("Postgres dump" in e and "SQLite" in e for e in report.errors)
    assert _live_marker(live) == "ORIGINAL-LIVE"
    assert report.files_restored == []


def test_corrupt_pg_dump_leaves_live_sqlite(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "kazma-data"
    data.mkdir()
    live = data / "cron.db"
    _write_live_sqlite(live, "ORIGINAL-LIVE")
    bundle = _write_pg_bundle(tmp_path / "b.zip", dump_bytes=b"CORRUPT")

    monkeypatch.setattr("kazma_core.paths.data_dir", lambda **_: data)

    _fake_tools(monkeypatch, tmp_path)
    report = import_bundle(bundle, target_workspace_root=str(tmp_path), server_stopped=True)

    assert report.ok is False
    assert any("pg_restore failed" in e for e in report.errors)
    assert _live_marker(live) == "ORIGINAL-LIVE"
    assert report.files_restored == []


def _fake_tools(monkeypatch, tmp_path):
    from kazma_core.migration import pg_bridge

    monkeypatch.setattr("kazma_core.db.backend.is_postgres", lambda: True)
    monkeypatch.setattr("kazma_core.db.backend.get_database_url", lambda: "postgresql://test")
    # The configured database is the one restored into; the refusal test
    # below sets this False to see the restore stop before the tool runs.
    monkeypatch.setattr("kazma_core.db.availability.kazma_database", lambda dsn, *, by_identity: True)
    monkeypatch.setattr("kazma_core.security.file_access.restrict_to_owner", lambda path: True)
    monkeypatch.setattr(pg_bridge, "_create_kazma_functions", lambda dsn: None)
    monkeypatch.setattr(pg_bridge, "_close_kazma_functions", lambda *args: None)
    script = tmp_path / "fake_restore.py"
    script.write_text(
        "import sys, pathlib\n"
        "pathlib.Path(__file__).with_suffix('.args').write_text(' '.join(sys.argv[1:]))\n"
        "print('pg_restore: error: fatal archive error', file=sys.stderr)\n"
        "sys.exit(1)\n"
    )
    monkeypatch.setattr(pg_bridge, "resolve_pg_restore", lambda: [sys.executable, str(script)])
    monkeypatch.setattr(pg_bridge, "resolve_pg_dump", lambda: [
        sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'PGDMP' + bytes(2048))",
    ])
    return script.with_suffix(".args")


def test_restore_rejects_exit_one_in_a_single_transaction(tmp_path, monkeypatch):
    from kazma_core.migration import pg_bridge

    args = _fake_tools(monkeypatch, tmp_path)
    dump = tmp_path / "broken.dump"
    dump.write_bytes(b"CORRUPT")
    with pytest.raises(pg_bridge.PgBridgeError, match="exit 1"):
        pg_bridge.restore_database(dump, "postgresql://test")
    assert {"--single-transaction", "--exit-on-error", "--clean", "--if-exists"} <= set(args.read_text().split())
    with pytest.raises(pg_bridge.PgBridgeError, match="exit 1"):
        pg_bridge.restore_database(dump, "postgresql://test", strict=False)


def test_alert_restore_command_fails_on_fatal_exit_one(tmp_path, monkeypatch, capsys):
    from scripts import pg_backup

    _fake_tools(monkeypatch, tmp_path)
    dump = tmp_path / "pg_shared_1700000000.dump"
    dump.write_bytes(b"CORRUPT")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: None)
    monkeypatch.setattr("kazma_core.db.pg_backup.latest_pg_backup", lambda: dump)
    monkeypatch.setattr("kazma_core.db.pg_backup.pg_backup_dir", lambda: tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    for args in (["--latest"], ["--file", dump.name]):
        monkeypatch.setattr(sys, "argv", ["pg_backup.py", "restore", *args])
        assert pg_backup.main() == 1
        out = capsys.readouterr()
        assert "Done" not in out.out and "pg_restore" in out.err and "فشل" in out.err


def test_restore_refuses_an_unverified_target_before_running_the_tool(tmp_path, monkeypatch, capsys):
    from scripts import pg_backup

    args = _fake_tools(monkeypatch, tmp_path)
    dump = tmp_path / "pg_shared_1700000000.dump"
    dump.write_bytes(b"PGDMP")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: None)
    monkeypatch.setattr("kazma_core.db.pg_backup.latest_pg_backup", lambda: dump)
    monkeypatch.setattr("kazma_core.db.availability.kazma_database", lambda dsn, *, by_identity: False)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "argv", ["pg_backup.py", "restore", "--latest"])
    assert pg_backup.main() == 1
    assert not args.exists()
    err = capsys.readouterr().err
    assert "Cannot verify" in err and "تعذّر" in err


def test_restore_diagnostics_in_both_languages():
    from kazma_core.language_lock import operator_message

    for count, arabic, english in (
        (0, "لم يكتب", "0 diagnostic lines"),
        (1, "سطرًا تشخيصيًا واحدًا", "one diagnostic line"),
        (2, "سطرين تشخيصيين", "2 diagnostic lines"),
        (3, "3 أسطر تشخيصية", "3 diagnostic lines"),
        (11, "11 سطرًا تشخيصيًا", "11 diagnostic lines"),
        (100, "100 سطر تشخيصي", "100 diagnostic lines"),
    ):
        message = operator_message("settings.restore.diagnostics", count=count)
        assert arabic in message and english in message


def test_migrate_command_stops_on_fatal_exit_one(tmp_path, monkeypatch, capsys):
    from kazma_cli import migrate

    data = tmp_path / "target"
    data.mkdir()
    bundle = _write_pg_bundle(tmp_path / "b.zip")
    monkeypatch.setattr("kazma_core.paths.data_dir", lambda **_: data)
    monkeypatch.setattr("kazma_core.migration.importer._live_server_detected", lambda: (False, ""))
    _fake_tools(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as stopped:
        migrate.run(["import", str(bundle), "--force", "--workspace", str(tmp_path)])
    assert stopped.value.code == 1
    out = capsys.readouterr().out
    assert "pg_restore failed" in out and "فشل" in out
    assert "Import complete" not in out and "safe to ignore" not in out
