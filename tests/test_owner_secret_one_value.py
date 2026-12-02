"""The owner's secret is one value, whichever of its two rows is written (Spaces S1-33).

The owner can hold a secret in two vault rows: the one with no tenant
(written before Spaces, or by work that bound none) and the one under the
owner's space, ``default`` (written in a request). Which one a reader gets
depends on whether it has a tenant. Live held its GitHub sign-in that way: a
September token in one row, a July one in the other, web requests reading
July. The switch-on precondition ``vault_copies`` refuses that, and
``kazma spaces migrate`` settles it; this file holds the write side, so a
write never splits the copies again (``vault._owners_twin``):

* Spaces off: a write of the owner's GitHub or X sign-in in either row gives
  the other copy, when it is there, the same value; a delete of one removes
  both. Every other name keeps a copy per tenant, as before
  (``tests/test_vault_space_scope.py`` pins it).
* Spaces on: every name of the owner's space. An owner's save in a request
  wrote ``default`` alone, so the copies the move settled split again and
  the next person was refused.
* Never another tenant's or space's row; never a copy made where there was
  none; no reader changes which row it reads.

Controls: the vault of before (no twin) leaves the copies disagreeing, a
reader with no tenant on the old token, a disconnected token still read, and
the next person refused. Gate: every method of the vault that writes a row
of ``secrets`` is declared with why it keeps the owner's copies one value; a
planted writer is found.
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path
from unittest import mock

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.security import vault as vault_mod
from kazma_core.security.vault import SecretVault
from kazma_core.spaces import preconditions, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.tenant_context import tenant_scope

pytestmark = pytest.mark.real_preconditions

REPO = Path(__file__).resolve().parent.parent
GITHUB = "cfg:connectors.github.oauth_token"
X_KEY = "cfg:connectors.x.api_key"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", "c" * 64)
    v = SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "_vault", v)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
    vault_mod.reset_posture_cache()
    yield v
    v.close()
    vault_mod.reset_posture_cache()


def _as_before():
    """The vault of before: each row written and deleted alone."""
    return mock.patch.object(vault_mod, "_owners_twin", lambda name, tenant: vault_mod._NO_TWIN)


def _plant_split(vault: SecretVault, name: str) -> None:
    """The owner's two rows disagreeing, as live's GitHub sign-in: written by
    the vault of before, with no tenant (September) and under ``default``
    (July)."""
    with _as_before():
        vault.store(name, "the-july-value", tenant_id="default")
        vault.store(name, "the-september-value")


def _values(vault: SecretVault, name: str) -> dict[str | None, str]:
    rows = vault._conn.execute(
        "SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets WHERE name = ?", (name,)).fetchall()
    return {r["tenant_id"]: vault._open_row(r) for r in rows}


# ── Spaces off: the owner's connected accounts ──────────────────────────


@pytest.mark.parametrize("name", [GITHUB, X_KEY])
def test_a_save_in_a_request_gives_the_older_copy_its_value(vault, name) -> None:
    _plant_split(vault, name)
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(name, "the-new-value", category="config")
    assert _values(vault, name) == {None: "the-new-value", OWNER_SPACE_ID: "the-new-value"}
    assert vault.copies_that_disagree() == []
    assert vault.retrieve(name) == "the-new-value"  # a reader with no tenant
    with tenant_scope(OWNER_SPACE_ID):
        assert vault.retrieve(name) == "the-new-value"


def test_control_as_before_a_reader_with_no_tenant_kept_the_old_token(vault) -> None:
    _plant_split(vault, GITHUB)
    with _as_before(), tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "the-new-value", category="config")
    assert vault.retrieve(GITHUB) == "the-september-value"
    assert [e["name"] for e in vault.copies_that_disagree()] == [GITHUB]


def test_the_github_sign_in_saved_through_settings_is_one_value(vault) -> None:
    """The product's own save: the OAuth callback's ``store_oauth_token``
    in a request of the owner's space, through the settings store."""
    from kazma_gateway.routers import github_client

    _plant_split(vault, GITHUB)
    store = get_config_store()
    try:
        with tenant_scope(OWNER_SPACE_ID):
            github_client.store_oauth_token({"access_token": "gho_saved_again", "scope": "repo"})
            assert github_client.get_github_token() == "gho_saved_again"
        assert _values(vault, GITHUB) == {None: "gho_saved_again", OWNER_SPACE_ID: "gho_saved_again"}
        assert github_client.get_github_token() == "gho_saved_again"  # no tenant bound
        assert preconditions._vault_copies()[0] is True
    finally:
        for key in ("connectors.github.oauth_token", "connectors.github.oauth_scope",
                    "connectors.github.oauth_token_type"):
            store.delete(key)


def test_a_write_with_no_tenant_gives_the_request_copy_its_value(vault) -> None:
    _plant_split(vault, GITHUB)
    vault.store(GITHUB, "written-with-no-tenant")
    assert _values(vault, GITHUB) == {None: "written-with-no-tenant", OWNER_SPACE_ID: "written-with-no-tenant"}


def test_no_copy_is_made_where_there_was_none(vault) -> None:
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "only-in-a-request")
    vault.store(X_KEY, "only-with-no-tenant")
    assert _values(vault, GITHUB) == {OWNER_SPACE_ID: "only-in-a-request"}
    assert _values(vault, X_KEY) == {None: "only-with-no-tenant"}


def test_another_tenants_copy_is_never_touched(vault) -> None:
    """The older multi-user mode: a user's own copy is theirs, both ways."""
    _plant_split(vault, GITHUB)
    with tenant_scope("alice"):
        vault.store(GITHUB, "alices-token")
    assert _values(vault, GITHUB) == {None: "the-september-value", OWNER_SPACE_ID: "the-july-value",
                                      "alice": "alices-token"}
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "owners-new-token")
    assert _values(vault, GITHUB)["alice"] == "alices-token"
    with tenant_scope("alice"):
        assert vault.delete(GITHUB) is True
    assert set(_values(vault, GITHUB)) == {None, OWNER_SPACE_ID}


def test_a_delete_of_one_copy_takes_both(vault) -> None:
    _plant_split(vault, GITHUB)
    with tenant_scope(OWNER_SPACE_ID):
        assert vault.delete(GITHUB) is True
    assert _values(vault, GITHUB) == {}
    assert vault.retrieve(GITHUB) is None


def test_control_as_before_a_deleted_token_was_still_read(vault) -> None:
    _plant_split(vault, GITHUB)
    with _as_before(), tenant_scope(OWNER_SPACE_ID):
        vault.delete(GITHUB)
    assert vault.retrieve(GITHUB) == "the-september-value"


def test_any_other_name_keeps_a_copy_per_tenant_while_spaces_is_off(vault) -> None:
    for name in ("note", "cfg:voice.tts.api_key"):
        vault.store(name, "with-no-tenant")
        with tenant_scope(OWNER_SPACE_ID):
            vault.store(name, "in-a-request")
        assert _values(vault, name) == {None: "with-no-tenant", OWNER_SPACE_ID: "in-a-request"}
    with tenant_scope(OWNER_SPACE_ID):
        vault.delete("note")
    assert _values(vault, "note") == {None: "with-no-tenant"}


def test_the_same_value_saved_again_settles_the_copies(vault) -> None:
    """The settings store skips a value it reads back unchanged: a save of
    July in a request read July from its own row and never wrote, leaving a
    reader with no tenant on September (the review, 2026-12-02)."""
    from kazma_core.config_store import _store_config_secret

    _plant_split(vault, GITHUB)
    with tenant_scope(OWNER_SPACE_ID):
        _store_config_secret(vault, GITHUB, "the-july-value")
    # Before: {None: September, default: July} -- the save never wrote.
    assert _values(vault, GITHUB) == {None: "the-july-value", OWNER_SPACE_ID: "the-july-value"}
    assert vault.copies_that_disagree() == []
    with tenant_scope(OWNER_SPACE_ID):
        assert vault.owners_copies_hold(GITHUB, "the-july-value") is True
        assert _store_config_secret(vault, GITHUB, "the-july-value") is False  # now nothing to write
        assert vault.owners_copies_hold(GITHUB, "a-newer-value") is False


def _settings(tmp_path, monkeypatch):
    from kazma_core.config_store import ConfigStore

    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    return ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(tmp_path / "none.yaml"))


def _plant_plaintext(settings, key: str, value: str) -> None:
    """A settings row still holding its secret as plaintext (FA-271's leftover)."""
    import json

    with settings._lock:
        conn = settings._get_conn()
        conn.execute("INSERT OR REPLACE INTO settings (key, value, category, updated_at) VALUES (?, ?, ?, ?)",
                     (key, json.dumps(value), "connectors", "2026-07-29T00:00:00+00:00"))
        conn.commit()
        settings._invalidate_key(key)


@pytest.mark.parametrize("how", ["read", "boot"])
def test_a_plaintext_migration_never_gives_the_newer_copy_an_older_value(vault, tmp_path, monkeypatch, how) -> None:
    """The review's case (2026-12-02): a leftover plaintext row and the row
    with no tenant hold an older token, the ``default`` row a newer one. The
    migration, read or at boot with no tenant bound, is not a save: the
    newer copy stays, and no older token comes back."""
    from kazma_core.config_store import is_vault_ref

    with _as_before():
        vault.store(GITHUB, "the-older-token")
        vault.store(GITHUB, "the-newer-token", tenant_id=OWNER_SPACE_ID)
    settings = _settings(tmp_path, monkeypatch)
    try:
        _plant_plaintext(settings, "connectors.github.oauth_token", "the-older-token")
        if how == "read":
            # The vault held the secret: the read answers the vault's copy, as the pointer reads it.
            assert settings.get("connectors.github.oauth_token") == vault_mod.retrieve_scoped(GITHUB, vault)
        else:
            assert settings.move_plaintext_secrets()[0] == ["connectors.github.oauth_token"]
        with settings._lock:
            raw = settings._get_conn().execute(
                "SELECT value FROM settings WHERE key = ?", ("connectors.github.oauth_token",)).fetchone()
        assert is_vault_ref(__import__("json").loads(raw["value"]))  # the row was still moved
        assert _values(vault, GITHUB)[OWNER_SPACE_ID] == "the-newer-token"
        with tenant_scope(OWNER_SPACE_ID):
            assert vault.retrieve(GITHUB) == "the-newer-token"
    finally:
        settings.close()


def test_control_a_migration_that_settles_hands_the_older_token_back(vault) -> None:
    """The migration's write as a save (3dc977bb3): the copies disagree, so
    it wrote the row with no tenant and gave ``default`` the older token."""
    from kazma_core.config_store import _store_config_secret

    with _as_before():
        vault.store(GITHUB, "the-older-token")
        vault.store(GITHUB, "the-newer-token", tenant_id=OWNER_SPACE_ID)
    _store_config_secret(vault, GITHUB, "the-older-token")  # settle=True, no tenant bound
    assert _values(vault, GITHUB)[OWNER_SPACE_ID] == "the-older-token"


def test_the_boot_move_then_the_settling_keeps_the_newer_token(vault, tmp_path, monkeypatch) -> None:
    """The recheck's case (M1): no row with no tenant, ``default`` NEWER, a
    plaintext row OLDER. The boot's move wrote OLDER with today's date into
    the row with no tenant, and ``kazma spaces migrate`` (``settle_copies``)
    then took it as the newest and gave ``default`` OLDER."""
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "the-newer-token")
    settings = _settings(tmp_path, monkeypatch)
    try:
        _plant_plaintext(settings, "connectors.github.oauth_token", "the-older-token")
        settings.move_plaintext_secrets()
    finally:
        settings.close()
    vault.settle_copies()
    assert _values(vault, GITHUB) == {OWNER_SPACE_ID: "the-newer-token"}


def test_a_migrated_row_ranks_below_every_real_write(vault) -> None:
    """A name with a copy per tenant while Spaces is off: the migration
    writes the row with no tenant (the owner's other row is no twin yet), its
    date the day it moved. Once settled, the real write wins whatever the
    dates say."""
    with tenant_scope(OWNER_SPACE_ID):
        vault.store("note", "saved-for-real")
    assert vault.store_migrated("note", "left-in-plaintext") is True
    assert vault.copies_that_disagree()[0]["wins"]["tenant_id"] == OWNER_SPACE_ID
    assert vault.settle_copies() == ["note"]
    assert _values(vault, "note") == {None: "saved-for-real", OWNER_SPACE_ID: "saved-for-real"}


def test_control_the_ranking_of_before_takes_the_migrated_row(vault) -> None:
    with tenant_scope(OWNER_SPACE_ID):
        vault.store("note", "saved-for-real")
    vault.store_migrated("note", "left-in-plaintext")
    with mock.patch.object(vault_mod, "_is_migrated", lambda metadata: False):
        vault.settle_copies()
    assert _values(vault, "note")[OWNER_SPACE_ID] == "left-in-plaintext"


def test_a_real_write_takes_the_migrated_mark_off(vault) -> None:
    import json

    assert vault.store_migrated(GITHUB, "moved-at-boot") is True
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "saved-in-a-request")  # gives the row with no tenant its value
    marks = {r["tenant_id"]: json.loads(r["metadata"] or "{}").get(vault_mod.MIGRATED)
             for r in vault._conn.execute("SELECT tenant_id, metadata FROM secrets WHERE name = ?", (GITHUB,))}
    assert marks == {None: None, OWNER_SPACE_ID: None}


def test_a_migration_never_overwrites_a_held_value_in_a_request(vault, tmp_path, monkeypatch) -> None:
    """The recheck's L2: read in a request of the owner's space, ``default``
    holding NEWER; the read's lazy move wrote OLDER over it."""
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(GITHUB, "the-newer-token")
    settings = _settings(tmp_path, monkeypatch)
    try:
        _plant_plaintext(settings, "connectors.github.oauth_token", "the-older-token")
        with tenant_scope(OWNER_SPACE_ID):
            assert settings.get("connectors.github.oauth_token") == "the-newer-token"
    finally:
        settings.close()
    assert _values(vault, GITHUB) == {OWNER_SPACE_ID: "the-newer-token"}


def test_the_boot_move_of_a_stored_structure_is_a_migration_too(vault, tmp_path, monkeypatch) -> None:
    """The recheck's L3: a structure under ``connectors.x.`` with a
    credential leaf (legacy ``connectors.x.credentials``) is re-written by
    ``set()``; its leaf has the owner's other copy even with Spaces off, and
    the save gave ``default`` the plaintext value."""
    from kazma_core import config_store

    leaf = "connectors.x.credentials.password"
    vname = config_store._secret_vault_name(leaf, "x") or config_store._vault_secret_name(leaf)
    assert vname.startswith("cfg:connectors.x.") and vault_mod._owners_twin(vname, None) == OWNER_SPACE_ID
    with tenant_scope(OWNER_SPACE_ID):
        vault.store(vname, "the-newer-password")
    settings = _settings(tmp_path, monkeypatch)
    try:
        _plant_plaintext(settings, "connectors.x.credentials", {"username": "me", "password": "the-older-password"})
        moved, left = settings.move_plaintext_secrets()
        assert "connectors.x.credentials" in moved and left == []
    finally:
        settings.close()
    assert _values(vault, vname) == {OWNER_SPACE_ID: "the-newer-password"}


def test_control_as_before_the_same_value_saved_again_left_the_split(vault) -> None:
    from kazma_core.config_store import _store_config_secret

    _plant_split(vault, GITHUB)
    with tenant_scope(OWNER_SPACE_ID), mock.patch.object(SecretVault, "owners_copies_hold",
                                                          lambda self, name, value, tenant_id=None: True):
        assert _store_config_secret(vault, GITHUB, "the-july-value") is False
    assert _values(vault, GITHUB) == {None: "the-september-value", OWNER_SPACE_ID: "the-july-value"}


def test_an_unchanged_value_of_any_other_name_is_still_not_rewritten(vault) -> None:
    from kazma_core.config_store import _store_config_secret

    vault.store("cfg:voice.tts.api_key", "with-no-tenant")
    with tenant_scope(OWNER_SPACE_ID):
        vault.store("cfg:voice.tts.api_key", "in-a-request")
        assert _store_config_secret(vault, "cfg:voice.tts.api_key", "in-a-request") is False
    with tenant_scope("alice"):  # another tenant's write has no twin to settle
        assert vault.owners_copies_hold(GITHUB, "anything") is True


# ── Spaces on: every name of the owner's space ──────────────────────────


def test_after_the_switch_an_owners_save_keeps_the_settled_copies_one(vault, monkeypatch) -> None:
    """The move settles the copies; an owner's save in a request after the
    switch wrote ``default`` alone and the next person was refused."""
    for name in (GITHUB, "note"):
        _plant_split(vault, name)
    assert sorted(vault.settle_copies()) == sorted([GITHUB, "note"])
    monkeypatch.setattr(scope, "_enforced", True)
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        vault.store(GITHUB, "saved-after-the-switch")
        vault.store("note", "noted-after-the-switch")
        assert vault.retrieve(GITHUB) == "saved-after-the-switch"
    assert _values(vault, "note") == {None: "noted-after-the-switch", OWNER_SPACE_ID: "noted-after-the-switch"}
    assert vault.copies_that_disagree() == []
    assert preconditions._vault_copies()[0] is True


def test_control_as_before_the_next_person_was_refused(vault, monkeypatch) -> None:
    _plant_split(vault, GITHUB)
    vault.settle_copies()
    monkeypatch.setattr(scope, "_enforced", True)
    with _as_before(), bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        vault.store(GITHUB, "saved-after-the-switch")
    assert preconditions._vault_copies()[0] is False


def test_another_spaces_secret_has_no_twin(vault, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        vault.store("note", "the-owners")
    with bind_scope("space-b", "someone"):
        vault.store("note", "space-bs")
    assert _values(vault, "note") == {OWNER_SPACE_ID: "the-owners", "space-b": "space-bs"}


@pytest.mark.parametrize("name", ["cfg:voice.tts.api_key", "cfg:backups.offsite.webdav.password"])
def test_an_install_name_has_no_twin_whoever_writes_it(monkeypatch, name) -> None:
    """``_owners_twin`` refuses the install's names itself: before, it named
    the owner's space as the twin of a write with no tenant, and only
    :meth:`SecretVault.store` routing them elsewhere first kept that unused."""
    monkeypatch.setattr(scope, "_enforced", True)
    assert vault_mod.secret_scope(name) == ("install", None)
    for tenant in (None, OWNER_SPACE_ID, "space-b"):
        assert vault_mod._owners_twin(name, tenant) is vault_mod._NO_TWIN


def test_a_name_that_carries_its_space_has_no_twin(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    for name in (f"space:{OWNER_SPACE_ID}:note", f"cfg:tenant.{OWNER_SPACE_ID}.connectors.x.api_key"):
        assert vault_mod._owners_twin(name, None) is vault_mod._NO_TWIN


def test_control_the_twin_rule_of_before_named_one_for_an_install_name(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    name = "cfg:voice.tts.api_key"

    def twin_before(name, tenant_id):
        if vault_mod.is_install_scoped_secret(name) or vault_mod.secret_scope(name)[1] is not None:
            return vault_mod._NO_TWIN
        return OWNER_SPACE_ID if tenant_id is None else (None if tenant_id == OWNER_SPACE_ID else vault_mod._NO_TWIN)

    assert twin_before(name, None) == OWNER_SPACE_ID


# ── Gate: a write skipped for an unchanged value asks the owner's copy ──

#: Functions that return a vault read but are not "a secret read back":
#: name -> why. Without them every setting read would count.
NOT_READERS = {
    "_resolve_vault_value": "the settings store's resolver: returns any setting, a pointer's secret among them",
    "_resolve": "the settings snapshot's resolver: the same, for a snapshot",
}

#: The calls that write a secret: a comparison with a constant still counts
#: when one of these follows it (``if read(n) == "1": return`` then
#: ``store(n, "1")``).
_SECRET_WRITES = frozenset({"store", "store_migrated", "store_install_scoped", "vault_store", "_raw_store",
                            "_store_config_secret"})


def _product_trees() -> dict[str, ast.Module]:
    trees = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-skills", "kazma-tui"):
        for path in (REPO / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            try:
                trees[path.relative_to(REPO).as_posix()] = ast.parse(path.read_text(encoding="utf-8",
                                                                                     errors="replace"))
            except SyntaxError:
                continue
    return trees


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        return getattr(node.func, "attr", None) or getattr(node.func, "id", None)
    return None


def _heads(node: ast.AST) -> list[ast.AST]:
    """What *node* evaluates to, through ``or``/``and``, ``x if c else y``,
    ``await``, ``str()`` and ``.strip()``/``.lower()``."""
    if isinstance(node, ast.BoolOp):
        return [h for v in node.values for h in _heads(v)]
    if isinstance(node, ast.IfExp):
        return _heads(node.body) + _heads(node.orelse)
    if isinstance(node, ast.Await):
        return _heads(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("strip", "lower"):
        return _heads(node.func.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str" and node.args:
        return _heads(node.args[0])
    return [node]


def _return_shape(function: ast.AST) -> tuple[set[str], set[str], dict[str, set[str]]]:
    """What *function* returns, once: the calls at the head of its returns,
    the names at the head of its returns, and for each name it assigns the
    calls at the head of what it assigns."""
    calls: set[str] = set()
    names: set[str] = set()
    assigned: dict[str, set[str]] = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Return) and node.value is not None:
            for head in _heads(node.value):
                if isinstance(head, ast.Name):
                    names.add(head.id)
                elif _call_name(head):
                    calls.add(_call_name(head))
        elif isinstance(node, ast.Assign):
            heads = {_call_name(h) for h in _heads(node.value)} - {None}
            for target in node.targets:
                if isinstance(target, ast.Name) and heads:
                    assigned.setdefault(target.id, set()).update(heads)
    return calls, names, assigned


@functools.lru_cache(maxsize=1)
def _readers() -> frozenset[str]:
    """Every function that reads a secret back, from source: the vault's own
    reads (``retrieve*`` in ``security/vault.py``) and, to a fixed point,
    every product function that returns one -- the call itself, or a name
    bound from it (``vault_retrieve``, ``cred``, ``_read_vault``,
    ``_vault_get``, ...) -- but :data:`NOT_READERS`."""
    trees = _product_trees()
    readers = {n.name for n in ast.walk(trees["kazma-core/kazma_core/security/vault.py"])
               if isinstance(n, ast.FunctionDef) and n.name.startswith("retrieve")}
    shapes = [(fn.name, _return_shape(fn)) for tree in trees.values() for fn in ast.walk(tree)
              if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name not in NOT_READERS]
    while True:
        new = {name for name, (calls, names, assigned) in shapes if name not in readers and (
            calls & readers or any(assigned.get(n, set()) & readers for n in names))}
        if not new:
            return frozenset(readers)
        readers |= new


#: Comparisons of a value read back that need not ask ``owners_copies_hold``:
#: (file, function, text of the comparison or the line before it) -> why.
UNCHANGED_SKIPS_DECLARED = {
    ("kazma-core/kazma_core/config_store.py", "_store_config_secret", "if not isinstance(vault, SecretVault):"):
        "a stand-in vault (tests): every product caller passes _try_get_vault()'s SecretVault",
    ("kazma-core/kazma_core/config_store.py", "_store_config_secret", "tenant_scope(None)"):
        "a stand-in vault's install name: written with no tenant, one row, no twin",
    ("kazma-skills/kazma_skills/native/email_manager/refreshed_grants.py", "_holds", "cred(env_key, vault_key)"):
        "whether this place still holds a grant, not a skipped write; the mailbox's and calendar's "
        "tokens are one row each (install names, or the owner's space by name: no twin)",
    ("kazma-skills/kazma_skills/native/email_manager/refreshed_grants.py", "_keep_microsoft_mail",
     "email.microsoft.oauth_address"):
        "the owner's mailbox address: its name carries the owner's space (secret_scope), one row, no twin",
}


def _calls_reader(node: ast.AST, readers: frozenset[str]) -> bool:
    return any(_call_name(n) in readers for n in ast.walk(node))


def _asks(node: ast.AST) -> bool:
    """A real, un-negated call of ``owners_copies_hold`` in *node*: not
    under ``not``, and not compared but with ``is True``/``== True``."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return False
    if isinstance(node, ast.Compare):
        return (len(node.ops) == 1 and isinstance(node.ops[0], (ast.Is, ast.Eq))
                and isinstance(node.comparators[0], ast.Constant) and node.comparators[0].value is True
                and _asks(node.left))
    if _call_name(node) == "owners_copies_hold" and isinstance(node.func, ast.Attribute):
        return True
    return any(_asks(child) for child in ast.iter_child_nodes(node))


def _unchanged_skips(files: dict[str, str], readers: frozenset[str] | None = None,
                     ) -> list[tuple[str, str, int, bool]]:
    """``(file, innermost function, line, asks)`` for every ``==``/``!=``
    with a value read back from the vault on either side -- a call of one of
    :func:`_readers`, or a name the function bound from one. A comparison
    with a constant counts only when a secret write follows it in the
    function (``state == "ok"`` is a status). *asks* when the comparison is
    one operand of an ``and`` whose other operands call
    ``owners_copies_hold`` for real. Each comparison once."""
    readers = readers if readers is not None else _readers()
    out = []
    for rel, source in files.items():
        tree = ast.parse(source)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

        def visit(node: ast.AST, function: str, bound: set[str], writes: list[int]) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    visit(child, getattr(child, "name", function), set(),
                          [n.lineno for n in ast.walk(child) if _call_name(n) in _SECRET_WRITES])
                    continue
                if isinstance(child, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and child.value is not None \
                        and _calls_reader(child.value, readers):
                    targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                    bound |= {t.id for t in targets if isinstance(t, ast.Name)}
                if isinstance(child, ast.Compare) and any(isinstance(o, (ast.Eq, ast.NotEq)) for o in child.ops):
                    sides = [child.left, *child.comparators]
                    read = [side for side in sides if _calls_reader(side, readers) or any(
                        isinstance(n, ast.Name) and n.id in bound for n in ast.walk(side))]
                    others = [side for side in sides if side not in read]
                    status = bool(others) and all(isinstance(side, ast.Constant) for side in others) \
                        and not any(line >= child.lineno for line in writes)
                    if read and not status:
                        top, up = child, parents.get(child)
                        while isinstance(up, ast.BoolOp) and isinstance(up.op, ast.And):
                            top, up = up, parents.get(up)
                        asks = top is not child and any(
                            _asks(v) for v in top.values if child not in set(ast.walk(v)))
                        out.append((rel, function, child.lineno, asks))
                visit(child, function, bound, writes)

        visit(tree, "<module>", set(), [])
    return out


@functools.lru_cache(maxsize=1)
def _product_vault_readers() -> dict[str, str]:
    readers = _readers()
    files = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-skills", "kazma-tui"):
        for path in (REPO / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(f"{reader}(" in text for reader in readers):
                files[path.relative_to(REPO).as_posix()] = text
    return files


def _undeclared_skips(files: dict[str, str]) -> list[str]:
    problems = []
    for rel, function, line, asks in _unchanged_skips(files):
        if asks:
            continue
        lines = files[rel].splitlines()
        near = "\n".join(lines[max(line - 2, 0):line])
        if any(r == rel and f == function and marker in near for r, f, marker in UNCHANGED_SKIPS_DECLARED):
            continue
        problems.append(f"{rel}:{line} {function}")
    return problems


def test_the_readers_are_found_from_source() -> None:
    """The wrappers the first gates named by hand, and the ones they missed
    (``_vault_get`` reads X's names, which have the owner's other copy)."""
    assert {"retrieve", "retrieve_scoped", "retrieve_with_tenant_ladder", "vault_retrieve", "cred",
            "_read_vault", "_vault_get"} <= _readers()
    assert not set(NOT_READERS) & _readers()


def test_every_write_skipped_as_unchanged_asks_the_owners_copy() -> None:
    files = _product_vault_readers()
    assert _undeclared_skips(files) == []
    found = {(rel, fn, asks) for rel, fn, _, asks in _unchanged_skips(files)}
    assert ("kazma-core/kazma_core/config_store.py", "_store_config_secret", True) in found
    # The email sites the first gate missed (a wrapper, the read on the right).
    assert {("kazma-skills/kazma_skills/native/email_manager/refreshed_grants.py", fn, False)
            for fn in ("_holds", "_keep_microsoft_mail")} <= found


def test_every_declared_skip_is_still_there() -> None:
    files = _product_vault_readers()
    sites = _unchanged_skips(files)
    for rel, function, marker in UNCHANGED_SKIPS_DECLARED:
        lines = files[rel].splitlines()
        assert any(r == rel and f == function and not asks
                   and marker in "\n".join(lines[max(line - 2, 0):line])
                   for r, f, line, asks in sites), (rel, function, marker)


#: Each form a gate missed: (planted source, the comparison's line).
_PLANTS = {
    "read then compare": ("def save(vault, name, value):\n    if vault.retrieve(name) == value:\n        return False\n", 2),
    "reversed": ("def save(vault, name, value):\n    if value != vault.retrieve(name):\n        vault.store(name, value)\n", 2),
    "vault_retrieve": ("def save(name, value):\n    if vault_retrieve(name) == value:\n        return\n", 2),
    "cred": ("def save(name, value):\n    return cred('ENV', name) == value\n", 2),
    "_read_vault": ("def save(name, value):\n    same = _read_vault(name) == value\n", 2),
    "_vault_get": ("def save(name, value):\n    if _vault_get(name) == value:\n        return\n", 2),
    "retrieve_scoped": ("def save(name, value, v):\n    if retrieve_scoped(name, v) == value:\n        return\n", 2),
    "retrieve_with_tenant_ladder": ("def save(v, name, value):\n"
                                    "    if v.retrieve_with_tenant_ladder(name) == value:\n        return\n", 2),
    "nested parentheses": ("def save(vault, value):\n    if vault.retrieve(name_of(key(1))) == value:\n        return\n", 2),
    "bound first": ("def save(vault, name, value):\n    old = vault.retrieve(name)\n    if old == value:\n        return\n", 3),
    "outside if/return/assign": ("def save(vault, name, value):\n    assert vault.retrieve(name) != value\n", 2),
    "a constant, then a write": ("def save(vault, name):\n    if vault.retrieve(name) == '1':\n        return\n"
                                 "    vault.store(name, '1')\n", 2),
    "inverted ask": ("def save(vault, name, value):\n"
                     "    if vault.retrieve(name) == value and not vault.owners_copies_hold(name, value):\n"
                     "        return\n", 2),
    "ask is False": ("def save(vault, name, value):\n"
                     "    if vault.retrieve(name) == value and vault.owners_copies_hold(name, value) is False:\n"
                     "        return\n", 2),
    "ask == False": ("def save(vault, name, value):\n"
                     "    if vault.retrieve(name) == value and vault.owners_copies_hold(name, value) == False:\n"
                     "        return\n", 2),
    "ask named in a string": ("def save(vault, name, value):\n"
                              "    if vault.retrieve(name) == value and 'owners_copies_hold':\n        return\n", 2),
    "unrelated ask": ("def save(vault, name, value):\n    vault.owners_copies_hold(name, value)\n"
                      "    if vault.retrieve(name) == value:\n        return\n", 3),
}


@pytest.mark.parametrize("form", sorted(_PLANTS))
def test_control_each_planted_form_is_found(form) -> None:
    source, line = _PLANTS[form]
    # Read with the readers found in the product (the product's own sites are
    # the gate's test above; scanning them again per form only costs time).
    assert _undeclared_skips({"kazma-core/kazma_core/planted.py": source}) == [
        f"kazma-core/kazma_core/planted.py:{line} save"]


def test_control_a_real_ask_passes_a_status_check_passes_and_a_nested_function_reports_once() -> None:
    asks = ("def save(vault, name, value):\n"
            "    if vault.retrieve(name) == value and vault.owners_copies_hold(name, value):\n        return\n"
            "def save_too(vault, name, value):\n"
            "    if vault.retrieve(name) == value and vault.owners_copies_hold(name, value) is True:\n        return\n")
    status = "def state(vault, name):\n    return vault.retrieve(name) == 'ok'\n"
    nested = ("def outer(vault, value):\n    def inner(name):\n"
              "        return vault.retrieve(name) == value\n    return inner\n")
    assert _undeclared_skips({"kazma-core/kazma_core/planted.py": asks}) == []
    assert _unchanged_skips({"kazma-core/kazma_core/planted.py": status}) == []
    assert _unchanged_skips({"kazma-core/kazma_core/planted.py": nested}) == [
        ("kazma-core/kazma_core/planted.py", "inner", 3, False)]


# ── Gate: who writes as a migration ─────────────────────────────────────

#: Every call that writes a secret as a migration (``settle=False``, or
#: ``store_migrated``): (file, function) -> why it is one.
MIGRATION_WRITERS = {
    ("kazma-core/kazma_core/config_store.py", "_store_config_secret"):
        "the one door: settle=False goes to store_migrated",
    ("kazma-core/kazma_core/config_store.py", "_resolve_vault_value"):
        "the lazy migration of a leftover plaintext row on read",
    ("kazma-core/kazma_core/config_store.py", "move_plaintext_secrets"):
        "the boot's move of a stored structure's plaintext leaves",
}


def _migration_writes(files: dict[str, str]) -> set[tuple[str, str]]:
    found = set()
    for rel, source in files.items():
        def visit(node: ast.AST, function: str) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit(child, child.name)
                    continue
                if isinstance(child, ast.Call) and (
                        _call_name(child) == "store_migrated"
                        or any(k.arg == "settle" and isinstance(k.value, ast.Constant) and k.value.value is False
                               for k in child.keywords)):
                    found.add((rel, function))
                visit(child, function)

        visit(ast.parse(source), "<module>")
    return found


def _migration_files() -> dict[str, str]:
    files = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-skills", "kazma-tui"):
        for path in (REPO / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "settle" in text or "store_migrated" in text:
                files[path.relative_to(REPO).as_posix()] = text
    return files


def test_every_migration_write_is_declared() -> None:
    """A migration's write never settles the owner's copies and never
    overwrites a held value: a save passed as one would lose a real change."""
    assert _migration_writes(_migration_files()) == set(MIGRATION_WRITERS)


def test_control_a_planted_migration_write_is_found() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "def save(store, key, value):\n    store.set(key, value, settle=False)\n"
        "def save_too(vault, name, value):\n    vault.store_migrated(name, value)\n")}
    assert _migration_writes({**_migration_files(), **planted}) - set(MIGRATION_WRITERS) == {
        ("kazma-ui/kazma_ui/planted.py", "save"), ("kazma-ui/kazma_ui/planted.py", "save_too")}


# ── Gate: every writer of a secret row is declared ──────────────────────

#: Each method of the vault that writes a row of ``secrets``, with why the
#: owner's copies stay one value through it.
WRITERS = {
    "store": "gives the owner's other copy the value written (_owners_twin, _give_twin); store_migrated "
             "calls it only where neither copy holds a value",
    "_give_twin": "that copy's own write; takes a migrated copy's mark off (a real value now)",
    "_reseal": "seals a row again: its own value, or the one settle_copies or _give_twin gives every copy",
    "settle_copies": "gives every copy the winning copy's value (a real write ranks above a migrated one)",
    "delete": "deletes the owner's other copy with it",
    "_write_install_scoped": "an install name: every copy the same value",
    "store_install_once": "an install name, refused otherwise: one row",
    "import_space_sealed": "the rows of a space moved in, never the owner's (refused)",
    "erase_space": "every row of one space, never the owner's (refused)",
}

_WRITES = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+secrets\b", re.IGNORECASE)


def _writers(source: str) -> set[str]:
    found: set[str] = set()
    for cls in ast.walk(ast.parse(source)):
        if not isinstance(cls, ast.ClassDef):
            continue
        for method in cls.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(method):
                text = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else (
                    "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
                    if isinstance(node, ast.JoinedStr) else "")
                if _WRITES.search(text):
                    found.add(method.name)
    return found


def _vault_source() -> str:
    return (REPO / "kazma-core" / "kazma_core" / "security" / "vault.py").read_text(encoding="utf-8")


def test_every_writer_of_a_secret_row_is_declared() -> None:
    assert _writers(_vault_source()) == set(WRITERS)


def test_control_a_planted_writer_is_found() -> None:
    planted = _vault_source() + (
        "\n\nclass Planted:\n    def rotate(self, conn):\n"
        "        conn.execute(\"UPDATE secrets SET encrypted_value = ? WHERE id = ?\", (b'', 'x'))\n")
    assert _writers(planted) - set(WRITERS) == {"rotate"}
