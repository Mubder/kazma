"""A ``vault://`` pointer is a pointer only where the settings store made it.

The store keeps a secret setting's value in the vault and a
``vault://<name>`` pointer in its row; a read resolves the pointer. Two rules
now hold, one on each side:

* **Write** (``ConfigStore._kept_pointer``, inside
  ``_prepare_value_for_storage``, the one preparation every writer --
  ``set``, ``set_if_absent``, ``atomic_update``, ``batch_set`` -- runs): an
  incoming string that starts with ``vault://`` is kept only when it is the
  pointer already stored at that place, the name the store's own write there
  makes, or a pointer carried by restore or a space's move
  (``carrying_stored_pointers``). Anything else is refused
  (``ForeignVaultPointer``, a ``SettingRejected``: the routes answer 400).
* **Read** (``_resolve_vault_value``): a pointer is resolved only when it
  names a secret of the setting being read (``_pointer_belongs_to``); any
  other is read as nothing, with a WARNING.

Gates, each with a negative control (AGENTS.md section 28, 35):

* every function of the settings store that writes a settings row runs the
  preparation, or is a declared store-internal pointer writer; and no other
  product module writes the settings tables;
* every public writer the store has, found from its source, refuses a
  pointer to another setting's secret, top-level and nested;
* the read rule: a pointer planted past the writers resolves to nothing
  (control: the resolver without the rule hands the secret out).
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from kazma_core import config_store as cs
from kazma_core.config_store import ConfigStore, ForeignVaultPointer, carrying_stored_pointers
from kazma_core.security import vault as vault_mod
from kazma_core.settings_validation import SettingRejected

REPO = Path(__file__).resolve().parents[1]
STORE_SOURCE = "kazma-core/kazma_core/config_store.py"
SECRET = "sk-install-secret-0123456789"
FOREIGN = "vault://cfg:llm.api_key"


@pytest.fixture
def vault_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", "unit-test-vault-key-32bytes-long!!")
    vault_mod.reset_vault()
    v = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "_vault", v)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
    yield v
    vault_mod.reset_vault()


@pytest.fixture
def store(vault_env, tmp_path: Path):
    s = ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(tmp_path / "missing.yaml"))
    s.set("llm.api_key", SECRET, category="llm")
    yield s
    s.close()


def _raw(store: ConfigStore, key: str) -> Any:
    with store._lock:
        row = store._get_conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return None if row is None else json.loads(row["value"])


def _plant(store: ConfigStore, key: str, value: Any) -> None:
    """A row written past every writer (an old row, a copied database)."""
    with store._lock:
        conn = store._get_conn()
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category, updated_at) VALUES (?, ?, 'general', '')",
            (key, json.dumps(value)),
        )
    store._clear_cache()


def _holds(value: Any, text: str) -> bool:
    return text in json.dumps(value, default=str)


# ── the store's own secrets still work ────────────────────────────────────


def test_the_stores_own_pointers_still_resolve(store) -> None:
    assert cs.is_vault_ref(_raw(store, "llm.api_key"))
    assert store.get("llm.api_key") == SECRET
    store.set("connectors.x.credentials", {"password": "pw-123456"}, category="x")
    assert store.get("connectors.x.credentials") == {"password": "pw-123456"}
    store.set("providers.list", [{"name": "groq", "api_key": "gsk-abcdef"}], category="llm")
    assert store.get("providers.list")[0]["api_key"] == "gsk-abcdef"
    # A read-modify-write hands the stored pointers back: they are kept.
    store.atomic_update("providers.list", lambda rows: [*rows, {"name": "other", "base_url": "x"}], "llm")
    assert store.get("providers.list")[0]["api_key"] == "gsk-abcdef"
    store.atomic_update("connectors.x.credentials", lambda d: {**d, "user": "me"}, "x")
    assert store.get("connectors.x.credentials")["password"] == "pw-123456"


def test_restore_carries_its_pointers(store) -> None:
    pointer = _raw(store, "llm.api_key")
    store.delete("llm.api_key")
    with carrying_stored_pointers():
        store.set("llm.api_key", pointer, category="llm")
    assert _raw(store, "llm.api_key") == pointer


# ── the write side ────────────────────────────────────────────────────────


def test_a_side_menu_name_cannot_hold_a_pointer(store, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_ui import nav_menu

    monkeypatch.setattr(cs, "get_config_store", lambda: store)
    monkeypatch.setattr(nav_menu, "get_config_store", lambda: store, raising=False)
    nav_menu._cache.update(value=None, at=0.0, refreshing=False, store=None)
    layout = {"groups": [{"id": "work", "name": FOREIGN, "items": []}], "hidden": []}
    with pytest.raises(SettingRejected):
        nav_menu.save_layout("u0123456789ab", layout)
    nav_menu._cache.update(value=None, at=0.0, refreshing=False, store=None)
    assert not _holds(nav_menu._read_menus(), SECRET)
    assert not _holds(_raw(store, nav_menu.NAV_MENU_KEY), "vault://")


def _public_writers() -> list[str]:
    """The store's public methods that run the write preparation, read from
    its source: a writer added later is in this list without anyone adding it."""
    tree = ast.parse((REPO / STORE_SOURCE).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "ConfigStore":
            return sorted(
                fn.name for fn in node.body
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not fn.name.startswith("_")
                and any(isinstance(n, ast.Attribute) and n.attr == "_prepare_value_for_storage"
                        for n in ast.walk(fn))
            )
    raise AssertionError("no ConfigStore class")


def _write_with(store: ConfigStore, writer: str, key: str, value: Any) -> None:
    if writer == "set":
        store.set(key, value, category="general")
    elif writer == "set_if_absent":
        store.set_if_absent(key, value, category="general")
    elif writer == "atomic_update":
        store.atomic_update(key, lambda _old: value, "general")
    elif writer == "batch_set":
        store.batch_set([(key, value, "general")])
    else:
        raise AssertionError(f"a new writer, {writer}: teach this gate how to call it")


def test_the_writers_are_found_from_the_source() -> None:
    assert {"set", "atomic_update", "batch_set"} <= set(_public_writers())


@pytest.mark.parametrize("shape", ["top", "nested", "in_a_list", "sensitive_named"])
def test_every_writer_refuses_a_pointer_to_another_settings_secret(store, shape: str) -> None:
    values = {
        "top": ("ui.member_note", FOREIGN),
        "nested": ("ui.nav_menu", {"u1": {"groups": [{"id": "g", "name": FOREIGN}]}}),
        "in_a_list": ("email.accounts", [{"id": "a1", "host": FOREIGN}]),
        "sensitive_named": ("email.accounts", [{"id": "a1", "password": FOREIGN}]),
    }
    key, value = values[shape]
    for writer in _public_writers():
        with pytest.raises(ForeignVaultPointer):
            _write_with(store, writer, key, value)
        assert not _holds(_raw(store, key), "vault://"), writer
        assert not _holds(store.get(key), SECRET), writer


# ── the read side ─────────────────────────────────────────────────────────


def test_a_planted_pointer_reads_as_nothing(store) -> None:
    _plant(store, "ui.nav_menu", {"u1": {"groups": [{"id": "g", "name": FOREIGN}]}})
    _plant(store, "ui.member_note", FOREIGN)
    assert not _holds(store.get("ui.nav_menu"), SECRET)
    assert store.get("ui.member_note") is None
    assert not _holds(store.get_category("general"), SECRET)


def test_control_the_resolver_without_the_rule_hands_the_secret_out(store, monkeypatch) -> None:
    """Negative control: with the read rule switched off the planted pointer
    resolves -- the test above would catch the old resolver."""
    monkeypatch.setattr(cs, "_pointer_belongs_to", lambda _name, _root: True)
    _plant(store, "ui.member_note", FOREIGN)
    assert store.get("ui.member_note") == SECRET


def test_a_spaces_row_cannot_name_an_install_secret(store) -> None:
    """A space's own row may name its secrets without the space's prefix
    (they are kept in that space) -- never an install secret's name."""
    _plant(store, "tenant.space-b.llm", {"api_key": FOREIGN})
    assert not _holds(store.get("tenant.space-b.llm"), SECRET)
    with pytest.raises(ForeignVaultPointer):
        store.set("tenant.space-b.llm.api_key", FOREIGN)


# ── the class gate: every settings-row writer runs the preparation ───────

_ROW_WRITE = re.compile(r"\b(INSERT\s+(OR\s+\w+\s+)?INTO|UPDATE|REPLACE\s+INTO)\s+(kazma_settings|settings)\b", re.I)

#: The store's own functions that write a row without the preparation, and why.
STORE_INTERNAL = {
    "_mark_stale_settings_table": "a notice row in a shadowed SQLite table; holds no setting's value",
    "_swap_db_value": "the plaintext move: writes the pointer the store just made (compare-and-set)",
    "_write_db_value": "the pointer update after the store put the secret in the vault",
}

#: Scripts that copy whole settings tables between databases, never a value from a request.
COPIERS = {
    "scripts/migrate_sqlite_to_postgres.py",
    "scripts/postgres_upgrade_drill.py",
}


def row_writers_without_preparation(source: str) -> list[str]:
    """The top-level functions and methods in *source* whose SQL writes a
    settings row and which never call ``_prepare_value_for_storage``."""
    tree = ast.parse(source)
    found: list[str] = []
    scopes: list[ast.AST] = list(tree.body)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            scopes += node.body
    for fn in scopes:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        writes = any(isinstance(n, ast.Constant) and isinstance(n.value, str) and _ROW_WRITE.search(n.value)
                     for n in ast.walk(fn))
        prepares = any(isinstance(n, ast.Attribute) and n.attr == "_prepare_value_for_storage"
                       for n in ast.walk(fn))
        if writes and not prepares:
            found.append(fn.name)
    return sorted(found)


def _product_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines()
            if not p.startswith(("tests/", "fuzz/")) and "/tests/" not in p and (REPO / p).is_file()]


def test_every_settings_row_writer_runs_the_preparation() -> None:
    store_text = (REPO / STORE_SOURCE).read_text(encoding="utf-8")
    assert row_writers_without_preparation(store_text) == sorted(STORE_INTERNAL)
    others = []
    for rel in _product_files():
        if rel == STORE_SOURCE or rel in COPIERS:
            continue
        text = (REPO / rel).read_text(encoding="utf-8", errors="replace")
        if _ROW_WRITE.search(text) and row_writers_without_preparation(text):
            others.append(rel)
    assert others == [], ("these write the settings tables past ConfigStore; a pointer they "
                          f"store is never checked: {others}")


def test_control_a_planted_row_writer_is_reported() -> None:
    planted = '''
class ConfigStore:
    def set(self, key, value):
        to_store = self._prepare_value_for_storage(key, value)
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, to_store))

    def put_raw(self, key, value):
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

def side_door(conn, key, value):
    conn.execute("UPDATE kazma_settings SET value = %s WHERE key = %s", (value, key))
'''
    assert row_writers_without_preparation(planted) == ["put_raw", "side_door"]
