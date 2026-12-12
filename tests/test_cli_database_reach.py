"""A process that cannot reach this install's database stops before it reads.

A command run on an install whose data is in PostgreSQL, where
``KAZMA_DATABASE_URL`` was not set, opened the local SQLite stores: empty, so
the Spaces switch read as off and ``kazma receipt`` (and every command) ran as
one operator with nothing kept apart. Every entry point now stops first
(``kazma_core.db.store_reach``), and says why in English and Arabic.
"""

from __future__ import annotations

import ast
import inspect
import json
import sys
import tomllib
from pathlib import Path

import pytest
from kazma_core.db import store_reach
from kazma_core.paths import data_dir
from kazma_ui.i18n import t

_ROOT = Path(__file__).resolve().parents[1]


class _Ran(Exception):
    """The command got past the entry point's checks."""


@pytest.fixture
def cli(monkeypatch):
    """``kazma`` with no .env ladder and no database address; reaching the
    command raises :class:`_Ran`."""
    import kazma_core.env_files as env_files
    import kazma_core.tenant_context as tenant_context

    for name in ("KAZMA_DATABASE_URL", "DATABASE_URL", "KAZMA_DB_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(env_files, "load_env_files", lambda **_k: None)

    def ran(_tenant):
        raise _Ran

    monkeypatch.setattr(tenant_context, "set_current_tenant_id", ran)
    record = data_dir() / "setup_record.json"
    record.unlink(missing_ok=True)

    def run(*argv: str) -> None:
        from kazma_cli.main import main

        monkeypatch.setattr(sys, "argv", ["kazma", *argv])
        main()

    return run


def _postgres_set_up() -> None:
    (data_dir() / "setup_record.json").write_text(json.dumps(
        {"version": 1, "postgres": {"os": "windows", "manager": "winget", "service": "postgresql-x64-18",
                                    "port": 5432, "bin_dir": ""}}), encoding="utf-8")


@pytest.mark.parametrize("command", [("receipt", "show"), ("spaces", "list"), ("status",), ("ask", "hi")])
def test_a_command_with_no_database_address_stops_and_says_why(cli, capsys, command) -> None:
    _postgres_set_up()
    with pytest.raises(SystemExit) as stopped:
        cli(*command)
    assert stopped.value.code == 2
    said = capsys.readouterr().err
    assert t(store_reach.WORDS_KEY, "en") in said and t(store_reach.WORDS_KEY, "ar") in said
    assert "KAZMA_DATABASE_URL" in t(store_reach.WORDS_KEY, "ar")


@pytest.mark.parametrize("command", ["doctor", "setup", "self-check", "uninstall", "version"])
def test_the_repair_and_the_diagnosis_still_run(cli, command) -> None:
    _postgres_set_up()
    with pytest.raises(_Ran):
        cli(command)


def test_an_install_with_the_address_or_without_postgres_runs(cli, monkeypatch) -> None:
    with pytest.raises(_Ran):  # never set up: a SQLite install
        cli("status")
    _postgres_set_up()
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")  # back to SQLite, on purpose
    with pytest.raises(_Ran):
        cli("status")
    monkeypatch.delenv("KAZMA_DB_BACKEND")
    monkeypatch.setenv("KAZMA_DATABASE_URL", "postgresql://kazma@127.0.0.1:5432/kazma")
    with pytest.raises(_Ran):
        cli("status")


def test_a_record_that_cannot_be_read_says_nothing(cli) -> None:
    (data_dir() / "setup_record.json").write_text("{", encoding="utf-8")
    with pytest.raises(_Ran):
        cli("status")


# ── the gate: every entry point asks first ───────────────────────────────


def _entry_points() -> dict[str, tuple[str, str]]:
    """Every process Kazma starts by name: its console scripts, and the
    ``serve.py`` the guard runs. ``{name: (module file, function)}``."""
    scripts = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    found = {}
    for name, target in scripts.items():
        module, function = target.split(":")
        found[name] = (str(Path(inspect.getfile(__import__(module, fromlist=["_"])))), function)
    found["serve.py"] = (str(_ROOT / "serve.py"), "_bootstrap_bind_and_secret")
    return found


def _asks_first(source: str, function: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == function:
            return any(isinstance(call, ast.Call) and getattr(call.func, "id", "") == "stop_without_the_database"
                       for call in ast.walk(node))
    raise AssertionError(f"no function {function}")


def test_every_entry_point_stops_without_the_database() -> None:
    entries = _entry_points()
    assert {"kazma", "kazma-web", "kazma-tui", "serve.py"} <= entries.keys()
    missing = [name for name, (path, function) in entries.items()
               if not _asks_first(Path(path).read_text(encoding="utf-8"), function)]
    assert missing == []


def test_control_an_entry_point_that_does_not_ask_is_found() -> None:
    assert not _asks_first("def main():\n    load_env_files()\n    run()\n", "main")
    assert _asks_first("def main():\n    stop_without_the_database('serve')\n", "main")
