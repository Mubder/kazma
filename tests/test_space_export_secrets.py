"""A space's export never holds a secret's value (2026-12).

The export read each of the space's settings through the settings store's
resolving ``get``: a connected account's token, kept as a ``vault://``
pointer, came out in ``settings.json`` in plain text, beside a
``secrets.json`` that lists names only. In a shared space the owner who
exported got the token of an account another member connected.

Now one helper reads a space's settings as stored
(``space_data.space_settings``) for the count, the export, the erase and the
move, and the export writes each secret as ``{"secret": true}``.

* behaviour: secrets planted for space A -- a connected account's token and a
  mail account's password inside a mapping kept by space, one of them in
  Arabic -- are in no entry of A's export; the rest of A's settings are;
* gate: in the modules that count, export, erase and move a space, every
  read of the settings store is declared (:data:`READS`), and the resolving
  ``get`` reads no space's setting for what they write out; the export of
  before is the planted control.
"""

from __future__ import annotations

import ast
import json
import uuid
import zipfile
from pathlib import Path

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import space_data
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope

from tests._space_world import A, plant_world

ROOT = Path(__file__).resolve().parents[1]

#: The modules that count, export, erase and move a space.
MODULES = (
    "kazma-core/kazma_core/spaces/space_data.py",
    "kazma-core/kazma_core/spaces/space_move.py",
)

#: Every read of the settings store in :data:`MODULES`: ``file::function`` ->
#: (the reads, why). A new one is declared here, or read through
#: ``space_data.space_settings``.
READS: dict[str, tuple[tuple[str, ...], str]] = {
    "space_data.py::space_settings": (("get_all",), "the one read of a space's settings, as stored"),
    "space_data.py::forget_chat_state": (("get_all",), "a chat's state keys, to delete them: no value leaves"),
    "space_move.py::_check_settings": (("get",), "an import asks whether a key is here already: no value leaves"),
    "space_move.py::importing_spaces": (("get",), "the import journal, Kazma's own record: no space's setting"),
    "space_move.py::_settle": (("get",), "the import journal, Kazma's own record: no space's setting"),
}


@pytest.fixture
def world(monkeypatch, tmp_path):
    yield from plant_world(monkeypatch, tmp_path)


def test_an_export_holds_no_secrets_value(world, tmp_path) -> None:
    token = f"xtok-{uuid.uuid4().hex}"
    password = f"كلمة-سر-{uuid.uuid4().hex[:12]}"
    store = get_config_store()
    # As the space's owner exports it: bound to the space (the route's scope).
    with bind_scope(A, OWNER_ACCOUNT_ID):
        store.set(f"tenant.{A}.connectors.x.access_token", token, category="x")
        store.set("email.accounts_by_space",
                  {A: [{"alias": "work", "address": "a@example.com", "password": password}]}, category="email")
        stored = {key: value for group in store.get_all().values() for key, value in group.items()}
        # Planted as Kazma keeps them: a pointer, never the value.
        assert str(stored[f"tenant.{A}.connectors.x.access_token"]).startswith("vault://")
        held = json.dumps(stored, ensure_ascii=False)
        assert token not in held and password not in held
        # The resolving read gives the secret back: what the export used to write.
        assert store.get(f"tenant.{A}.connectors.x.access_token") == token

        target = tmp_path / "a.zip"
        space_data.export_space(A, target)
    with zipfile.ZipFile(target) as zipped:
        entries = {name: zipped.read(name) for name in zipped.namelist()}
    holding = sorted(name for name, data in entries.items()
                     if token.encode() in data or password.encode("utf-8") in data)
    assert holding == [], holding
    settings = json.loads(entries["settings.json"])
    assert settings[f"tenant.{A}.connectors.x.access_token"] == {"secret": True}
    assert settings["email.accounts_by_space"][A][0]["password"] == {"secret": True}
    assert settings["email.accounts_by_space"][A][0]["alias"] == "work"
    assert settings[f"tenant.{A}.connectors.x.handle"] == world["words"][A]
    assert space_data.count_space(A)["settings"] == len(settings)


# ── the gate ────────────────────────────────────────────────────────────


def _store_reads(source: str, module: str) -> dict[str, set[str]]:
    """``module::function`` -> the settings-store methods it reads with
    (``get``, ``get_all``): on a name bound to ``get_config_store()``, or on
    the call itself."""
    out: dict[str, set[str]] = {}
    for func in ast.walk(ast.parse(source)):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        bound = {target.id for node in ast.walk(func) if isinstance(node, ast.Assign)
                 and isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") == "get_config_store"
                 for target in node.targets if isinstance(target, ast.Name)}
        for node in ast.walk(func):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("get", "get_all")):
                continue
            owner = node.func.value
            if (isinstance(owner, ast.Name) and owner.id in bound) or (
                    isinstance(owner, ast.Call) and getattr(owner.func, "id", "") == "get_config_store"):
                out.setdefault(f"{module}::{func.name}", set()).add(node.func.attr)
    return out


def _every_read() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for rel in MODULES:
        found.update(_store_reads((ROOT / rel).read_text(encoding="utf-8"), Path(rel).name))
    return found


def test_every_settings_read_where_a_space_is_written_out_is_declared() -> None:
    found = _every_read()
    declared = {name: set(reads) for name, (reads, _why) in READS.items()}
    assert found == declared, (
        "a read of the settings store in the modules that export a space: read a space's settings through "
        "space_data.space_settings (as stored, a secret never resolved), or declare it in READS with why "
        f"no value leaves. Found {found}")


def test_control_the_export_of_before_is_found() -> None:
    before = '''
def export_space(space, target):
    store = get_config_store()
    settings = {key: store.get(key) for key in _settings_keys(space, [])}
'''
    assert _store_reads(before, "space_data.py") == {"space_data.py::export_space": {"get"}}
