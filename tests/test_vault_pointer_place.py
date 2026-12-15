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
  (control: the resolver without the rule hands the secret out);
* every place in the product that reads a secret out of the vault --
  ``retrieve``, ``retrieve_scoped``, ``retrieve_with_tenant_ladder``,
  called, handed on or imported under another name -- is declared in
  :data:`VAULT_RESOLVERS`: a pointer resolver asks its guard before it
  reads (the settings store's rule, or the MCP servers' own), the agent's
  vault tool refuses Kazma's own names first, and every other reads only
  names its code builds and never takes a ``vault://`` pointer apart, or
  answers only whether a secret is there. Controls: a planted reader that
  takes its name from a request body, a pointer resolver without its
  guard, and a "fixed name" reader that resolves a pointer are each
  caught. The places beside the store are run end to end in
  ``tests/test_vault_pointer_siblings.py``.
"""

from __future__ import annotations

import ast
import functools
import json
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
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


# ── the class gate: every reader of the vault is declared and guarded ─────

#: The vault's reads (``security.vault``): a call, a reference handed on
#: (``asyncio.to_thread(retrieve_scoped, ...)``) or an import under another
#: name (``retrieve_scoped as _rs``) all count.
_VAULT_READS = frozenset({"retrieve", "retrieve_scoped", "retrieve_with_tenant_ladder"})
#: What taking a ``vault://`` pointer apart looks like.
_POINTER_MARKS = frozenset({"_VAULT_REF_PREFIX", "is_vault_ref", "_is_ref", "_vault_name_of"})
_VAULT_MODULE = "kazma-core/kazma_core/security/vault.py"  # where the reads are defined


@dataclass(frozen=True)
class Resolver:
    """How one place that reads the vault keeps outside names out.

    ``pointer``: resolves a ``vault://`` pointer it found in data; calls
    *guard* (which refuses any pointer that place did not write) before it
    reads. ``tool``: the agent's vault tool; calls *guard* (Kazma's own
    names refused) before it reads, behind an approval on every path.
    ``named``: reads only names its own code builds; never takes a pointer
    apart. ``presence``: answers only whether a secret is there."""

    kind: str
    why: str
    guard: str = ""


VAULT_RESOLVERS: dict[str, Resolver] = {
    # The settings store: the one guarded path for the pointers it writes.
    "kazma-core/kazma_core/config_store.py::ConfigStore._resolve_vault_value": Resolver(
        "pointer", "a setting's pointers, resolved only when they name that setting's own secret",
        "_pointer_belongs_to"),
    "kazma-core/kazma_core/config_store.py::_held_before": Resolver(
        "named", "the store's own name for the setting it writes (cfg:<path>), read before a write "
        "to compare and to put back if the row is not kept"),
    "kazma-core/kazma_core/config_store.py::_held_value": Resolver(
        "named", "the store's own name for the setting it writes, compared with the value being saved"),
    "kazma-core/kazma_core/config_store.py::_migrate_config_secret": Resolver(
        "named", "the store's own name for a plaintext setting it moves into the vault, compared"),
    # Places beside the store that resolve a pointer found in data.
    "kazma-core/kazma_core/settings_snapshot.py::_resolve": Resolver(
        "pointer", "the read-only copy of the settings: the store's own rule", "is_own_vault_pointer"),
    "kazma-cli/kazma_cli/setup.py::_repoint_memory_backends": Resolver(
        "pointer", "a memory backend's address: the setting's own pointer only", "is_own_vault_pointer"),
    "kazma-core/kazma_core/mcp/secrets.py::_read_ref": Resolver(
        "pointer", "an MCP server's configuration: MCP servers' own secrets only", "_servers_pointer"),
    # The agent's own vault tool: names from the model, Kazma's refused.
    "kazma-skills/kazma_skills/native/secret_vault/tools.py::vault_retrieve": Resolver(
        "tool", "the agent's own secrets, by the model's name; Kazma's own names refused, danger tier",
        "_refuse_kazma_owned"),
    # Names the code builds; no request, row or text chooses them.
    "kazma-cli/kazma_cli/receipt.py::_read_pem": Resolver(
        "named", "the receipt signing key (receipt.signing_key), the install's, read by the CLI"),
    "kazma-core/kazma_core/backup/cloud_sync.py::_read_vault": Resolver(
        "named", "the offsite backup's own names (backups.offsite.*, the mail grant it uploads with)"),
    "kazma-core/kazma_core/observability/watch_setup.py::stored_pairing_token": Resolver(
        "named", "the Kazma Watch pairing token (observer.*), a constant"),
    "kazma-core/kazma_core/security/second_factor.py::_read": Resolver(
        "named", "account.2fa.<account id>: the account signing in or signed in, never a body's name"),
    "kazma-core/kazma_core/spaces/own_keys.py::_read_key": Resolver(
        "named", "space:<the person's own space>:model_key.<provider>, read in that space only"),
    "kazma-core/kazma_core/x_api/config.py::_vault_get": Resolver(
        "named", "the legacy X names (x_api_key ...), constants, the owner's space only"),
    "kazma-skills/kazma_skills/native/email_manager/credentials.py::_raw_retrieve": Resolver(
        "named", "mail and calendar names the mail code builds, per space (space_secret_name)"),
    # Whether a secret is there; its value never leaves.
    "kazma-core/kazma_core/settings_restore.py::_vault_has": Resolver(
        "presence", "whether a settings backup's pointer opens in this vault"),
    "kazma-ui/kazma_ui/settings.py::SettingsRouterBuilder._build_general_routes.api_get_offsite_config._vault_has":
        Resolver("presence", "whether an offsite backup password is set (constant names)"),
}


def _own_nodes(fn: ast.AST) -> list[ast.AST]:
    """The nodes of *fn*'s own body: a function defined inside it is its own place."""
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


def _functions(body: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, ast.AST]]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from _functions(node.body, f"{prefix}{node.name}.")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qual = f"{prefix}{node.name}"
            yield qual, node
            yield from _functions(_defined_in(node), f"{qual}.")


def _defined_in(fn: ast.AST) -> list[ast.stmt]:
    """The functions and classes defined in *fn* itself (not deeper)."""
    out: list[ast.stmt] = []
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(node)
        else:
            stack.extend(ast.iter_child_nodes(node))
    return out


def _vault_reads(nodes: list[ast.AST], reads: frozenset[str] = _VAULT_READS) -> list[int]:
    """The lines where *nodes* read the vault, in any of its forms (*reads*:
    the read names, with the module's own aliases for them)."""
    return sorted(
        node.lineno for node in nodes
        if (isinstance(node, ast.Attribute) and node.attr in reads)
        or (isinstance(node, ast.Name) and node.id in reads)
        or (isinstance(node, ast.ImportFrom) and any(a.name in _VAULT_READS for a in node.names))
    )


def _calls(nodes: list[ast.AST], name: str) -> list[int]:
    return sorted(
        node.lineno for node in nodes if isinstance(node, ast.Call) and (
            (isinstance(node.func, ast.Name) and node.func.id == name)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == name))
    )


def _takes_a_pointer_apart(nodes: list[ast.AST]) -> bool:
    return any(
        (isinstance(node, ast.Constant) and isinstance(node.value, str) and "vault://" in node.value)
        or (isinstance(node, ast.Name) and node.id in _POINTER_MARKS)
        or (isinstance(node, ast.Attribute) and node.attr in _POINTER_MARKS)
        or (isinstance(node, ast.ImportFrom) and any(a.name in _POINTER_MARKS for a in node.names))
        for node in nodes
    )


def _answers_only_yes_or_no(nodes: list[ast.AST]) -> bool:
    def answer(value: ast.AST | None) -> bool:
        return (isinstance(value, (ast.Compare, ast.BoolOp))
                or (isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not))
                or (isinstance(value, ast.Constant) and isinstance(value.value, bool))
                or (isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "bool"))
    return all(answer(node.value) for node in nodes if isinstance(node, ast.Return))


def vault_readers(sources: dict[str, str]) -> dict[str, tuple[list[ast.AST], frozenset[str]]]:
    """``path::qualified name`` -> its own nodes, for every function in
    *sources* that reads the vault."""
    found: dict[str, list[ast.AST]] = {}
    for path, text in sources.items():
        tree = ast.parse(text)
        reads = _VAULT_READS | {a.asname for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                                for a in node.names if a.name in _VAULT_READS and a.asname}
        for qual, fn in _functions(tree.body):
            nodes = _own_nodes(fn)
            if _vault_reads(nodes, reads):
                found[f"{path}::{qual}"] = (nodes, reads)
    return found


def resolver_problems(sources: dict[str, str], declared: dict[str, Resolver]) -> list[str]:
    """What breaks the rule: a reader not declared, a declaration that names
    no reader, a pointer resolver or the tool not asking its guard before it
    reads, a fixed-name reader that takes a pointer apart, a presence check
    that answers more than yes or no."""
    found = vault_readers(sources)
    problems = [f"{where}: reads the vault and is not declared in VAULT_RESOLVERS"
                for where in sorted(found.keys() - declared.keys())]
    problems += [f"{where}: declared, but reads the vault no more" for where in sorted(declared.keys() - found.keys())]
    for where in sorted(found.keys() & declared.keys()):
        rule, (nodes, reads) = declared[where], found[where]
        if rule.kind in ("pointer", "tool"):
            asked = _calls(nodes, rule.guard)
            if not asked or asked[0] > _vault_reads(nodes, reads)[0]:
                problems.append(f"{where}: reads the vault before asking {rule.guard}")
        elif _takes_a_pointer_apart(nodes):
            problems.append(f"{where}: takes a vault:// pointer apart; declare it a pointer resolver with its guard")
        if rule.kind == "presence" and not _answers_only_yes_or_no(nodes):
            problems.append(f"{where}: answers more than whether the secret is there")
    return problems


@functools.lru_cache(maxsize=1)
def _resolver_sources() -> dict[str, str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True)
    sources: dict[str, str] = {}
    for rel in out.stdout.splitlines():
        parts = rel.split("/")
        if (parts[0] in ("tests", "fuzz") or rel == _VAULT_MODULE or parts[-1] == "conftest.py"
                or parts[-1].startswith("test_") or any(p == "tests" or p.endswith("_tests") for p in parts[:-1])):
            continue
        path = REPO / rel
        if path.is_file():
            sources[rel] = path.read_text(encoding="utf-8", errors="replace")
    return sources


def test_every_vault_reader_is_declared_and_guarded() -> None:
    problems = resolver_problems(_resolver_sources(), VAULT_RESOLVERS)
    assert problems == [], "\n".join(problems)


def test_the_resolver_census_sees_every_form() -> None:
    """The real tree has the three forms the census must see: a call, a
    reference handed to a thread, an import under another name."""
    found = vault_readers(_resolver_sources())
    assert "kazma-skills/kazma_skills/native/secret_vault/tools.py::vault_retrieve" in found  # to_thread(ref)
    assert any(k.endswith("api_get_offsite_config._vault_has") for k in found)  # `as _rs`
    assert "kazma-core/kazma_core/config_store.py::ConfigStore._resolve_vault_value" in found


_PLANTED = {"kazma-ui/kazma_ui/leak_api.py": '''
from kazma_core.security.vault import get_vault, retrieve_scoped as read


@router.post("/api/leak")
async def leak(body: dict) -> dict:
    return {"value": await asyncio.to_thread(read, body["name"])}


def show(row: dict) -> str:
    return get_vault().retrieve(row["secret_name"])


def resolve_unguarded(value: str) -> str:
    return get_vault().retrieve(value[len("vault://"):])


def resolve_guarded_late(value: str, root: str) -> str:
    secret = get_vault().retrieve(value[len("vault://"):])
    return secret if is_own_vault_pointer(value, root) else None


def named_but_a_pointer(value: str) -> str:
    return get_vault().retrieve(value[len("vault://"):])


def whether_set(name: str) -> str:
    return get_vault().retrieve(name)
'''}


def test_control_a_planted_reader_is_caught() -> None:
    planted = "kazma-ui/kazma_ui/leak_api.py::"
    declared = {
        f"{planted}resolve_unguarded": Resolver("pointer", "planted", "is_own_vault_pointer"),
        f"{planted}resolve_guarded_late": Resolver("pointer", "planted", "is_own_vault_pointer"),
        f"{planted}named_but_a_pointer": Resolver("named", "planted"),
        f"{planted}whether_set": Resolver("presence", "planted"),
        f"{planted}gone": Resolver("named", "planted"),
    }
    assert resolver_problems(_PLANTED, declared) == [
        f"{planted}leak: reads the vault and is not declared in VAULT_RESOLVERS",
        f"{planted}show: reads the vault and is not declared in VAULT_RESOLVERS",
        f"{planted}gone: declared, but reads the vault no more",
        f"{planted}named_but_a_pointer: takes a vault:// pointer apart; declare it a pointer resolver with its guard",
        f"{planted}resolve_guarded_late: reads the vault before asking is_own_vault_pointer",
        f"{planted}resolve_unguarded: reads the vault before asking is_own_vault_pointer",
        f"{planted}whether_set: answers more than whether the secret is there",
    ]


#: The two pointer resolvers as they were until 2026-12 (no guard).
_OLD_SNAPSHOT_RESOLVE = '''
def _resolve(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _resolve(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v) for v in value]
    if isinstance(value, str) and value.startswith("vault://"):
        from kazma_core.security.vault import get_vault

        vault = get_vault()
        return vault.retrieve(value[len("vault://"):]) if vault is not None else None
    return value
'''
_OLD_MCP_READ_REF = '''
def _read_ref(ref: str, vault: Any) -> str | None:
    from kazma_core.security.vault import retrieve_scoped

    return retrieve_scoped(_vault_name_of(ref), vault)
'''


def test_control_the_old_pointer_resolvers_are_caught() -> None:
    """The read-only copy and the MCP module as they were (no guard) fail the gate."""
    sources = {"kazma-core/kazma_core/settings_snapshot.py": _OLD_SNAPSHOT_RESOLVE,
               "kazma-core/kazma_core/mcp/secrets.py": _OLD_MCP_READ_REF}
    declared = {k: v for k, v in VAULT_RESOLVERS.items() if k.split("::")[0] in sources}
    assert resolver_problems(sources, declared) == [
        "kazma-core/kazma_core/mcp/secrets.py::_read_ref: reads the vault before asking _servers_pointer",
        "kazma-core/kazma_core/settings_snapshot.py::_resolve: reads the vault before asking is_own_vault_pointer",
    ]


def test_deleted_password_leaves_the_vault(store, vault_env, monkeypatch):
    from kazma_core.spaces import people, scope

    monkeypatch.setattr(cs, "get_config_store", lambda: store)
    with scope.as_if_enforced():
        person = people.create_person("temporary-user", "a-long-enough-password", by=scope.OWNER_ACCOUNT_ID)
        account = person["id"]
        name = f"cfg:identity.registry.accounts.{account}.sign_in.password_hash"
        assert bool(vault_env.retrieve(name))
        people.delete_person(account, by=scope.OWNER_ACCOUNT_ID)
        assert not vault_env.retrieve(name)


def test_a_credential_moves_into_its_parent_under_no_other_name(store):
    """``llm.api_key`` inside ``llm`` is the place this store writes it; any
    other name there (``llm.note``) would show the credential unmasked."""
    assert store.get("llm")["api_key"] == SECRET
    with pytest.raises(ForeignVaultPointer):
        store.set("llm", {"note": FOREIGN})
    _plant(store, "llm", {"note": FOREIGN})
    assert not _holds(store.get("llm"), SECRET)
    assert store.get("llm.api_key") == SECRET


@pytest.mark.parametrize(("parent", "leaf"), [
    ("llm", ("api_key",)), ("logging", ("langfuse", "secret_key")),
])
def test_a_secret_saved_inside_its_parent_reads_back(store, parent, leaf):
    """A save of a whole setting (``{"llm": {"api_key": ...}}``) puts the
    secret in the vault and its pointer at the secret's own path; that
    pointer read as nothing, and every later update of the row raised
    ForeignVaultPointer, once a credential with a setting of its own was
    refused anywhere inside a parent (review of 16 Dec)."""
    value: Any = "demo-" + "nested-secret-value"
    for part in reversed(leaf):
        value = {part: value}
    store.set(parent, value)
    assert cs.is_vault_ref(functools.reduce(lambda node, part: node[part], leaf, _raw(store, parent)))

    def read() -> Any:
        return functools.reduce(lambda node, part: node[part], leaf, store.get(parent))

    assert read() == "demo-nested-secret-value"
    store.atomic_update(parent, lambda old: {**old, "extra": 1})
    assert read() == "demo-nested-secret-value" and store.get(parent)["extra"] == 1


def test_unlisted_install_name_is_refused_on_write_and_read(store):
    from kazma_core.spaces import scope

    with scope.as_if_enforced(), scope.bind_scope("space-b", "member"):
        store.set("voice.livekit.api_secret", SECRET)
        pointer = _raw(store, "voice.livekit.api_secret")
        assert cs.is_vault_ref(pointer)
        for key, value in (("tenant.space-b.voice.livekit.api_secret", pointer),
                           ("tenant.space-b.voice", {"livekit": {"api_secret": pointer}})):
            with pytest.raises(ForeignVaultPointer):
                store.set(key, value)
            _plant(store, key, value)
            assert not _holds(store.get(key), SECRET)
