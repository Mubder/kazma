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
        assert vault.owners_copies_hold(GITHUB, "the-july-value") is False
        assert _store_config_secret(vault, GITHUB, "the-july-value") is True
        assert vault.owners_copies_hold(GITHUB, "the-july-value") is True
        assert _store_config_secret(vault, GITHUB, "the-july-value") is False  # now nothing to write
    assert _values(vault, GITHUB) == {None: "the-july-value", OWNER_SPACE_ID: "the-july-value"}
    assert vault.copies_that_disagree() == []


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

#: Comparisons of a value read back from the vault that need not ask
#: ``owners_copies_hold``: (file, function, what the line before holds) -> why.
UNCHANGED_SKIPS_DECLARED = {
    ("kazma-core/kazma_core/config_store.py", "_store_config_secret", "tenant_scope(None)"):
        "a stand-in vault's install name: written with no tenant, one row, no twin",
}

_READ_BACK = re.compile(r"\.retrieve\([^)]*\)\s*(?:==|!=)")


def _unchanged_skips(files: dict[str, str]) -> list[tuple[str, str, int, bool]]:
    """``(file, function, line, asks)`` for every comparison of a value read
    back from the vault; *asks* when the same statement asks
    ``owners_copies_hold``."""
    out = []
    for rel, source in files.items():
        for top in ast.walk(ast.parse(source)):
            if not isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(top):
                if not isinstance(node, (ast.If, ast.Return, ast.Assign)):
                    continue
                test = node.test if isinstance(node, ast.If) else node.value
                text = ast.get_source_segment(source, test) or ""
                if test is not None and _READ_BACK.search(text):
                    out.append((rel, top.name, node.lineno, "owners_copies_hold" in text))
    return out


def _product_vault_readers() -> dict[str, str]:
    files = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-skills", "kazma-tui"):
        for path in (REPO / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if _READ_BACK.search(text):
                files[path.relative_to(REPO).as_posix()] = text
    return files


def _undeclared_skips(files: dict[str, str]) -> list[str]:
    problems = []
    for rel, function, line, asks in _unchanged_skips(files):
        if asks:
            continue
        before = files[rel].splitlines()[line - 2] if line >= 2 else ""
        if any(r == rel and f == function and marker in before for r, f, marker in UNCHANGED_SKIPS_DECLARED):
            continue
        problems.append(f"{rel}:{line} {function} skips a write it reads back unchanged without "
                        "asking owners_copies_hold")
    return problems


def test_every_write_skipped_as_unchanged_asks_the_owners_copy() -> None:
    files = _product_vault_readers()
    assert _undeclared_skips(files) == []
    found = {(rel, fn, asks) for rel, fn, _, asks in _unchanged_skips(files)}
    assert ("kazma-core/kazma_core/config_store.py", "_store_config_secret", True) in found


def test_control_a_planted_skip_that_does_not_ask_is_found() -> None:
    planted = {"kazma-core/kazma_core/planted.py": (
        "def save(vault, name, value):\n"
        "    if vault.retrieve(name) == value:\n"
        "        return False\n"
        "    vault.store(name, value)\n"
        "    return True\n")}
    assert _undeclared_skips({**_product_vault_readers(), **planted}) == [
        "kazma-core/kazma_core/planted.py:2 save skips a write it reads back unchanged without "
        "asking owners_copies_hold"]


# ── Gate: every writer of a secret row is declared ──────────────────────

#: Each method of the vault that writes a row of ``secrets``, with why the
#: owner's copies stay one value through it.
WRITERS = {
    "store": "gives the owner's other copy the value written (_owners_twin, _give_twin)",
    "_give_twin": "that copy's own write",
    "_reseal": "seals a row again: its own value, or the one settle_copies or _give_twin gives every copy",
    "settle_copies": "gives every copy the winning copy's value",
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
