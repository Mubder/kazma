"""A secret written for a row is kept only if the row is (2026-12).

A secret went to the vault first and the row that names it second, and
nothing undid the first when the second did not happen:

* adding a mail account whose row was refused (a server name typed as a
  ``vault://`` pointer, the store away) left its password in the vault under
  ``email.account.<alias>.password``, a name no row listed;
* a Settings save refused with "Settings changed. Reload and review"
  (``batch_set``'s revision) had already written its new key: the old row's
  pointer named the new key, so the refused save took effect anyway;
* an MCP server list whose save failed kept the secrets written for it.

Now every writer opens ``secret_with_row.secrets_follow_the_row`` around its
secrets and its row; each vault write notes what it replaced, and a block
whose row was not written puts every secret back. The behavioural tests
below fail on the code as it was (the control: the play-back turned off).

The class gate reads the product source. (1) Every function that writes the
vault (a call to, or a reference of, a vault's ``store``) is declared in
:data:`VAULT_WRITERS`: its write is noted for its row's block, or the vault
is the record (no row names the secret), with why. (2) From every function
that notes a write, its callers are walked up the product: each call must
sit in a block (a ``with secrets_follow_the_row()``, a method the store's
``_secrets_with_the_row`` wraps, a callback handed to a function that opens
one), or the caller is declared in :data:`NOT_A_ROW_WRITE` with why. A chain
that reaches a caller no product code calls, with no block on the way, is a
writer that leaves its secrets behind. Negative controls: a planted module,
and the old writers (the mail account, ``ConfigStore.set``, MCP's list).
"""

from __future__ import annotations

import ast
import functools
import json
import logging
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from kazma_core import config_store as cs
from kazma_core.config_store import ConfigRevisionConflict, ForeignVaultPointer, get_config_store
from kazma_core.security import secret_with_row
from kazma_core.security import vault as vault_mod
from kazma_core.security.secret_with_row import note_secret_written, secrets_follow_the_row
from kazma_core.settings_validation import SettingRejected

ROOT = Path(__file__).resolve().parents[1]

OLD_KEY = "sk-old-provider-key-0123456789"
NEW_KEY = "sk-new-provider-key-9876543210"
FOREIGN = "vault://cfg:llm.api_key"


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", "unit-test-vault-key-32bytes-long!!")
    vault_mod.reset_vault()
    v = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "_vault", v)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
    vault_mod.reset_posture_cache()
    yield v
    vault_mod.reset_vault()
    vault_mod.reset_posture_cache()


@pytest.fixture
def store(vault):
    """The test's own settings store (``tests/conftest.py``), holding a
    provider key as Settings keeps it: a pointer in the row."""
    s = get_config_store()
    s.set("llm.api_key", OLD_KEY, category="llm")
    assert cs.is_vault_ref(_raw(s, "llm.api_key"))
    return s


def _raw(store: Any, key: str) -> Any:
    with store._lock:
        row = store._get_conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return None if row is None else json.loads(row["value"])


def _play_back_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control: the writers as they were -- nothing put back."""
    monkeypatch.setattr(secret_with_row, "_play_back", lambda _block: None)


# ── the block itself ─────────────────────────────────────────────────────


def test_a_block_puts_back_only_what_its_own_row_did_not_keep() -> None:
    undone: list[str] = []
    note_secret_written("outside", lambda: undone.append("outside"))  # no block: nothing noted
    with pytest.raises(RuntimeError):
        with secrets_follow_the_row():
            note_secret_written("a", lambda: undone.append("a"))
            with secrets_follow_the_row() as inner:
                note_secret_written("kept", lambda: undone.append("kept"))
                inner.kept()
            note_secret_written("b", lambda: undone.append("b"))
            raise RuntimeError("the row was not written")
    assert undone == ["b", "a"], "newest first; a secret whose own row was kept stays"
    with secrets_follow_the_row():
        note_secret_written("c", lambda: undone.append("c"))  # returned without kept()
    assert undone[-1] == "c"


def test_a_secret_that_cannot_be_put_back_is_said_and_the_failure_kept(caplog) -> None:
    def broken() -> None:
        raise OSError("vault away")

    caplog.set_level(logging.WARNING, logger="kazma_core.security.secret_with_row")
    with pytest.raises(ValueError, match="the refusal"):
        with secrets_follow_the_row():
            note_secret_written("email.account.work.password", broken)
            raise ValueError("the refusal")
    assert "email.account.work.password" in caplog.text and "could not be put back" in caplog.text


# ── mail accounts ────────────────────────────────────────────────────────


def _password(alias: str) -> str:
    from kazma_skills.native.email_manager.accounts import account_secret

    return account_secret(alias, "password")


def test_a_refused_mail_account_leaves_no_password(store, vault) -> None:
    from kazma_skills.native.email_manager.accounts import add_password_account, stored_account

    with pytest.raises(SettingRejected):
        add_password_account("work", "imap", "me@example.com", "app-pass-1234",
                             imap_host=FOREIGN, smtp_host="smtp.example.com")
    assert stored_account("work") is None
    assert _password("work") == "", "the refused account's password stayed in the vault"


def test_control_the_old_order_left_the_password(store, vault, monkeypatch) -> None:
    from kazma_skills.native.email_manager.accounts import add_password_account

    _play_back_off(monkeypatch)
    with pytest.raises(SettingRejected):
        add_password_account("work", "imap", "me@example.com", "app-pass-1234", imap_host=FOREIGN)
    assert _password("work") == "app-pass-1234"


def test_a_refused_change_keeps_the_accounts_old_password(store, vault) -> None:
    from kazma_skills.native.email_manager.accounts import add_password_account, stored_account

    add_password_account("work", "imap", "me@example.com", "old-pass-1234", imap_host="imap.example.com")
    with pytest.raises(SettingRejected):
        add_password_account("work", "imap", "me@example.com", "new-pass-5678", imap_host=FOREIGN)
    assert _password("work") == "old-pass-1234"
    assert stored_account("work")["imap_host"] == "imap.example.com"


def test_a_sign_in_whose_row_fails_leaves_no_token(store, vault, monkeypatch) -> None:
    from kazma_skills.native.email_manager import accounts

    def away(_rows):
        raise RuntimeError("the settings store is away")

    monkeypatch.setattr(accounts, "_save", away)
    with pytest.raises(RuntimeError):
        accounts.upsert_oauth_account("work", "gmail", "me@example.com", "access-1", "refresh-1", "mail")
    assert accounts.account_secret("work", "access_token") == ""
    assert accounts.account_secret("work", "refresh_token") == ""
    _play_back_off(monkeypatch)  # control
    with pytest.raises(RuntimeError):
        accounts.upsert_oauth_account("work", "gmail", "me@example.com", "access-1", "refresh-1", "mail")
    assert accounts.account_secret("work", "refresh_token") == "refresh-1"


# ── the settings store ───────────────────────────────────────────────────


def _conflicting_save(store: Any) -> None:
    store.set("settings.test_revision", 3, category="general")
    with pytest.raises(ConfigRevisionConflict):
        store.batch_set([("llm.api_key", NEW_KEY, "llm"), ("settings.test_revision", 2, "general")],
                        expected=("settings.test_revision", 1))


def test_a_save_refused_for_a_newer_revision_keeps_the_old_key(store, vault) -> None:
    _conflicting_save(store)
    assert store.get("llm.api_key") == OLD_KEY


def test_control_the_refused_save_took_effect_before(store, vault, monkeypatch) -> None:
    _play_back_off(monkeypatch)
    _conflicting_save(store)
    assert store.get("llm.api_key") == NEW_KEY


def test_a_new_secret_whose_row_is_not_written_is_not_kept(store, vault, monkeypatch) -> None:
    def away(*_a, **_k):
        raise RuntimeError("the settings store is away")

    monkeypatch.setattr(type(store), "_statement_lock", away)
    with pytest.raises(RuntimeError):
        store.set("connectors.x.api_key", "x-key-0123456789", category="x")
    assert vault.retrieve(cs._vault_entry_name("connectors.x.api_key")) is None


def test_a_lease_already_held_keeps_the_old_secret(store, vault) -> None:
    assert store.set_if_absent("llm.api_key", NEW_KEY) is False
    assert store.get("llm.api_key") == OLD_KEY


# ── MCP servers ──────────────────────────────────────────────────────────


@pytest.fixture
def yaml_path(tmp_path: Path) -> Path:
    path = tmp_path / "kazma.yaml"
    path.write_text(yaml.safe_dump({"agent": {"name": "t"}, "mcp": {"servers": []}}), encoding="utf-8")
    return path


def test_an_mcp_list_that_is_not_saved_keeps_no_secret(store, vault, yaml_path, monkeypatch) -> None:
    from kazma_core import mcp_servers_store

    def away(*_a, **_k):
        raise RuntimeError("the settings store is away")

    monkeypatch.setattr(mcp_servers_store, "_cs_set", away)
    server = {"name": "docs", "transport": "sse", "url": "https://mcp.example.test/sse",
              "env": {"DOCS_TOKEN": "docs-token-0123456789"}}
    name = "cfg:mcp.servers.docs.env.DOCS_TOKEN"
    with pytest.raises(RuntimeError):
        mcp_servers_store.upsert_mcp_server(server, yaml_path=yaml_path)
    assert vault.retrieve(name) is None
    _play_back_off(monkeypatch)  # control
    with pytest.raises(RuntimeError):
        mcp_servers_store.upsert_mcp_server(server, yaml_path=yaml_path)
    assert vault.retrieve(name) == "docs-token-0123456789"


def test_a_server_refused_later_takes_back_the_secrets_before_it(store, vault, yaml_path) -> None:
    from kazma_core.mcp_servers_store import upsert_mcp_server

    with pytest.raises(ForeignVaultPointer):
        upsert_mcp_server({"name": "two", "transport": "sse", "url": "https://mcp.example.test/sse",
                           "env": {"A_TOKEN": "a-token-0123456789", "B_TOKEN": FOREIGN}}, yaml_path=yaml_path)
    assert vault.retrieve("cfg:mcp.servers.two.env.A_TOKEN") is None


# ── the class gate ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Writer:
    """How a function that writes the vault keeps its row and its secret together.

    ``noted``: its write is noted for the row's block by *guard* (a
    ``path::function`` that calls ``note_secret_written``). ``record``: no row
    names the secret -- the vault entry is its record -- *why* says so."""

    kind: str
    why: str
    guard: str = ""


_ACCOUNTS = "kazma-skills/kazma_skills/native/email_manager/accounts.py"

#: Every product function that writes the vault itself.
VAULT_WRITERS: dict[str, Writer] = {
    "kazma-core/kazma_core/config_store.py::_write_config_secret": Writer(
        "noted", "the settings store's write; the save notes it, its put-back is the undo",
        "kazma-core/kazma_core/config_store.py::_store_config_secret"),
    "kazma-skills/kazma_skills/native/email_manager/credentials.py::_raw_store": Writer(
        "noted", "the mail and calendar write by name: an extra account's secrets, written for "
        "the account list, are noted one level up; a main account's fixed names are their record",
        f"{_ACCOUNTS}::_vault_put"),
    "kazma-core/kazma_core/config_store.py::_migrate_config_secret": Writer(
        "record", "a plaintext value its row already holds, moved into the vault: a row not "
        "rewritten keeps the plaintext, and the next read moves it again"),
    "kazma-cli/kazma_cli/receipt.py::_signing_key": Writer(
        "record", "the install's receipt signing key, written once under its fixed name"),
    "kazma-cli/kazma_cli/setup.py::_repoint_memory_backends": Writer(
        "record", "rewrites the secret a stored pointer already names with its new address; "
        "no row is written for it"),
    "kazma-core/kazma_core/backup/cloud_sync.py::_write_vault": Writer(
        "record", "an offsite store's token under its fixed name, read by that name"),
    "kazma-core/kazma_core/observability/watch_setup.py::WatchSetup.setup": Writer(
        "record", "the watch's pairing token under its fixed name; the next setup reuses it"),
    "kazma-core/kazma_core/security/second_factor.py::_write": Writer(
        "record", "the owner's second factor: the vault entry is the record"),
    "kazma-core/kazma_core/spaces/own_keys.py::set_key": Writer(
        "record", "a person's own model key: the vault entry is the record, no row names it"),
    "kazma-ui/kazma_ui/settings.py::SettingsRouterBuilder._build_general_routes._store_vault_global": Writer(
        "record", "an offsite store's password under its fixed name"),
    "kazma-skills/kazma_skills/native/secret_vault/tools.py::vault_store": Writer(
        "record", "the agent's own secret under the name it chose"),
}

#: Callers on a noted write's way up that write no row for it, with why.
NOT_A_ROW_WRITE: dict[str, str] = {
    "kazma-core/kazma_core/config_store.py::ConfigStore._move_structure": (
        "a plaintext move: with a migration, _secret_to_vault moves the value by the one rule "
        "(_migrate_config_secret), never a save's write"),
    f"{_ACCOUNTS}::persist_account_tokens": (
        "refreshed tokens of an account whose row stays as it was: the vault entries are their record"),
}

_WRITES = frozenset({"store", "store_install_scoped", "store_install_once", "migrate_plaintext"})
_OPEN = "secrets_follow_the_row"
_NOTE = "note_secret_written"


@functools.lru_cache(maxsize=1)
def _product_sources() -> tuple[tuple[str, str], ...]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    # Line ends as the repository keeps them: a Windows checkout's CRLF read as LF.
    return tuple((rel, (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")) for rel in sorted(listed)
                 if "/tests/" not in rel and not rel.endswith("security/vault.py") and (ROOT / rel).exists())


def _own(node: ast.AST) -> list[ast.AST]:
    """*node*'s own nodes: not those of a function defined inside it."""
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(child)
        stack.extend(ast.iter_child_nodes(child))
    return out


def _named(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


@dataclass
class _Function:
    node: Any
    uses: list[tuple[str, Any]]  # every name it calls or names, with the node
    notes: bool  # calls note_secret_written
    opens: bool  # calls secrets_follow_the_row (its own body or one defined inside it)
    writes_vault: bool  # writes a vault itself (a call or a reference of its ``store``)


@functools.cache
def _facts(rel: str, text: str) -> dict[str, _Function]:
    """``path::Qual.name`` -> what the gate reads of it, for one file (cached)."""
    out: dict[str, _Function] = {}

    def walk(node: ast.AST, quals: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not isinstance(child, ast.ClassDef):
                    own = _own(child)
                    uses = [(_named(n.func) if isinstance(n, ast.Call) else _named(n), n) for n in own
                            if isinstance(n, (ast.Call, ast.Name, ast.Attribute))]
                    out[f"{rel}::{'.'.join([*quals, child.name])}"] = _Function(
                        node=child,
                        uses=[(name, n) for name, n in uses if name],
                        notes=any(isinstance(n, ast.Call) and _named(n.func) == _NOTE for n in own),
                        opens=any(isinstance(n, ast.Call) and _named(n.func) == _OPEN for n in ast.walk(child)),
                        writes_vault=any(
                            isinstance(n, ast.Attribute) and n.attr in _WRITES
                            and ("vault" in ast.unparse(n.value).lower() or ast.unparse(n.value) in ("v", "_v"))
                            for n in own),
                    )
                walk(child, [*quals, child.name])
            else:
                walk(child, quals)

    walk(ast.parse(text), [])
    return out


def _functions(sources) -> dict[str, _Function]:
    out: dict[str, _Function] = {}
    for rel, text in sources:
        out.update(_facts(rel, text))
    return out


def vault_writer_problems(sources, declared: dict[str, Writer] = VAULT_WRITERS) -> list[str]:
    functions = _functions(sources)
    writers = {qual for qual, fn in functions.items() if fn.writes_vault}
    problems = [f"{qual}: writes the vault and is not declared in VAULT_WRITERS" for qual in sorted(writers - set(declared))]
    problems += [f"{qual}: declared, writes the vault no more" for qual in sorted(set(declared) - writers)]
    for qual, writer in sorted(declared.items()):
        if writer.kind == "noted":
            guard = functions.get(writer.guard)
            if guard is None or not guard.notes:
                problems.append(f"{qual}: its guard {writer.guard} notes no write")
        elif writer.kind != "record" or len(writer.why.split()) < 6:
            problems.append(f"{qual}: say why the vault is the record")
    return problems


@functools.cache
def _parents(node: ast.AST) -> dict[int, ast.AST]:
    return {id(child): parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}


def _in_a_block(fn: ast.AST, use: ast.AST, openers: frozenset[str]) -> bool:
    """Whether *use* sits in a block: *fn* wrapped by a decorator that opens
    one, a ``with secrets_follow_the_row()`` around it, or a callback handed
    to a function that opens one."""
    if any(_named(d.func if isinstance(d, ast.Call) else d) in openers for d in fn.decorator_list):
        return True
    parents = _parents(fn)
    node = use
    while id(node) in parents:
        parent = parents[id(node)]
        if isinstance(parent, ast.With) and any(
                isinstance(item.context_expr, ast.Call) and _named(item.context_expr.func) == _OPEN
                for item in parent.items):
            return True
        if isinstance(node, ast.Lambda) and isinstance(parent, ast.Call) and _named(parent.func) in openers:
            return True
        node = parent
    return False


def _short(qual: str) -> str:
    return qual.rsplit("::", 1)[-1].rsplit(".", 1)[-1]


def _index(functions: dict[str, _Function]) -> tuple[frozenset[str], dict[str, list[tuple[str, Any]]]]:
    openers = frozenset(_short(qual) for qual, fn in functions.items() if fn.opens)
    uses: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for qual, fn in functions.items():
        for name, node in fn.uses:
            uses[name].append((qual, node))
    return openers, uses


def unkept_uses(sources, name: str) -> list[str]:
    """The functions that use *name* outside any block (the rule the walk applies)."""
    functions = _functions(sources)
    openers, uses = _index(functions)
    return sorted({user for user, node in uses.get(name, [])
                   if _short(user) != name and not _in_a_block(functions[user].node, node, openers)})


def row_write_problems(sources, not_a_row: dict[str, str] = NOT_A_ROW_WRITE) -> list[str]:
    functions = _functions(sources)
    openers, uses = _index(functions)
    noting = [qual for qual, fn in functions.items() if fn.notes]
    problems: list[str] = []
    used: set[str] = set()
    queue = [(_short(qual), (qual,)) for qual in noting]
    seen = {_short(qual) for qual in noting}
    while queue:
        name, chain = queue.pop()
        callers = [(user, node) for user, node in uses.get(name, []) if _short(user) != name]
        if not callers and len(chain) > 1:
            problems.append(" <- ".join(reversed(chain)) + ": no block keeps the secret with its row")
        for user, node in callers:
            if _in_a_block(functions[user].node, node, openers):
                continue
            if user in not_a_row:
                used.add(user)
                continue
            if _short(user) not in seen:
                seen.add(_short(user))
                queue.append((_short(user), (*chain, user)))
    problems += [f"{qual}: NOT_A_ROW_WRITE excuses nothing now" for qual in sorted(set(not_a_row) - used)]
    return sorted(problems)


def test_every_vault_writer_is_declared() -> None:
    assert not vault_writer_problems(_product_sources())
    assert all(len(why.split()) >= 6 for why in NOT_A_ROW_WRITE.values())


def test_every_secret_written_for_a_row_is_kept_with_it() -> None:
    problems = row_write_problems(_product_sources())
    assert not problems, (
        "A secret is written to the vault on the way to a row with no block that puts it back "
        "when the row is not written (secret_with_row.secrets_follow_the_row):\n  " + "\n  ".join(problems))


_PLANTED = '''
from kazma_core.security.secret_with_row import note_secret_written, secrets_follow_the_row

def _put(name, value):
    vault.store(name, value)
    note_secret_written(name, lambda: None)

def add(alias, pw):
    _put(alias, pw)
    save_row(alias)

def add_kept(alias, pw):
    with secrets_follow_the_row() as row:
        _put(alias, pw)
        save_row(alias)
        row.kept()

def _keep(fn):
    with secrets_follow_the_row() as row:
        fn()
        row.kept()

def add_handed(alias, pw):
    _keep(lambda: _put(alias, pw))
'''


def test_control_a_planted_writer_is_caught() -> None:
    planted = (("kazma-core/kazma_core/leaky.py", _PLANTED),)
    assert vault_writer_problems(planted, {}) == [
        "kazma-core/kazma_core/leaky.py::_put: writes the vault and is not declared in VAULT_WRITERS"]
    assert row_write_problems(planted, {}) == [
        "kazma-core/kazma_core/leaky.py::add <- kazma-core/kazma_core/leaky.py::_put: "
        "no block keeps the secret with its row"]


def _as_it_was(rel: str, old: str, new: str) -> tuple[tuple[str, str], ...]:
    """The product with one writer put back as it was."""
    out = []
    for path, text in _product_sources():
        if path == rel:
            assert text.count(new) == 1, (rel, new[:60])
            text = text.replace(new, old)
        out.append((path, text))
    return tuple(out)


def test_control_the_writers_as_they_were_are_caught() -> None:
    """The store's ``set`` without its block, MCP's list without its block,
    the mail write that noted nothing: each is what the gate reports."""
    old_set = _as_it_was("kazma-core/kazma_core/config_store.py",
                         "    @_ONE_KEY\n    def set(self, key: str, value: Any, category",
                         "    @_ONE_KEY\n    @_secrets_with_the_row()\n    def set(self, key: str, value: Any, category")
    assert "kazma-core/kazma_core/config_store.py::ConfigStore.set" in unkept_uses(old_set, "_prepare_value_for_storage")
    assert "kazma-core/kazma_core/config_store.py::ConfigStore.set" not in unkept_uses(
        _product_sources(), "_prepare_value_for_storage")
    old_mcp = _as_it_was("kazma-core/kazma_core/mcp_servers_store.py",
                         "    if True:\n        servers = [_canonical_server(externalize(",
                         "    with secrets_follow_the_row() as row:\n        servers = [_canonical_server(externalize(")
    assert "kazma-core/kazma_core/mcp_servers_store.py::_write_everywhere" in unkept_uses(old_mcp, "externalize")
    old_mail = _as_it_was(_ACCOUNTS, "\n", "\n    note_secret_written(name, put_back)\n")
    assert any("_raw_store: its guard" in p for p in vault_writer_problems(old_mail))
