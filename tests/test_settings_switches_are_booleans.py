"""A switch is stored as a boolean, and an older text row still reads right.

Connecting the GitHub App stored ``git.bot_identity.enabled`` as the text
"true", and Disconnect stored the text "false". The reader asked ``bool()``
of it, so the text "false" left the bot's name on the agent's commits, and a
settings restore listed the switch as changed on every preview.

* Connect and Disconnect store True and False.
* An install that already holds the text reads it as the switch it names.
* A restore of the same switch, in either form, changes nothing. Control: the
  other position of the switch is still a change.
* The class: no product code hands the settings store a switch as text.
  Controls: planted writes of each shape are caught.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from kazma_core import git_identity
from kazma_core import settings_restore as sr
from kazma_core.config_store import ConfigStore, get_config_store

REPO = Path(__file__).resolve().parents[1]
KEY = "git.bot_identity.enabled"
PACKAGES = ("kazma-core/kazma_core", "kazma-gateway/kazma_gateway", "kazma-ui/kazma_ui",
            "kazma-cli/kazma_cli", "kazma-tui/kazma_tui", "kazma-skills/kazma_skills")


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.security import vault as vault_mod
    from kazma_core.spaces import scope
    from kazma_gateway.routers import github as router

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(router, "_ENV_BEFORE_SAVE", None)
    monkeypatch.setattr(router, "_ENV_BOUND", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("GITHUB_PAT", "")
    for name in ("KAZMA_BOT_NAME", "KAZMA_BOT_EMAIL", "KAZMA_GITHUB_APP_ID", "KAZMA_GITHUB_APP_INSTALLATION_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAZMA_VAULT_KEY", "k" * 64)
    vault = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "get_vault", lambda: vault)
    monkeypatch.setattr(git_identity, "get_app_installation_token", lambda: None)
    api = FastAPI()
    api.include_router(router.router)
    store = get_config_store()
    keys = (KEY, "connectors.github.app_id", "connectors.github.app_installation_id",
            "connectors.github.app_slug", "connectors.github.app_private_key",
            "connectors.github.app_private_key_path")
    try:
        with TestClient(api) as client:
            yield client
    finally:
        for key in keys:
            store.delete(key)
        vault.close()


def test_connect_and_disconnect_store_a_boolean(github: Any) -> None:
    body = {"app_id": "999", "app_installation_id": "1"}
    assert github.post("/api/github/app/config", json=body).status_code == 200
    assert get_config_store().get(KEY) is True
    assert git_identity.get_bot_identity() is not None

    assert github.post("/api/github/oauth/revoke").status_code == 200
    assert get_config_store().get(KEY) is False
    assert git_identity.get_bot_identity() is None


@pytest.mark.parametrize(("stored", "on"), [
    ("true", True), ("false", False), ("False", False), ("off", False), ("0", False),
    (True, True), (False, False), ("not a switch", False),
])
def test_a_row_written_before_reads_as_the_switch_it_names(github: Any, stored: Any, on: bool) -> None:
    get_config_store().set(KEY, stored, category="git")
    assert (git_identity.get_bot_identity() is not None) is on


# ── the restore ──────────────────────────────────────────────────────────


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ConfigStore]:
    monkeypatch.delenv("KAZMA_VAULT_KEY", raising=False)
    (tmp_path / "kazma.yaml").write_text("git:\n  bot_identity:\n    enabled: false\n", encoding="utf-8")
    cs = ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(tmp_path / "kazma.yaml"))
    yield cs
    cs.close()


def _changed(store: ConfigStore, backup: str) -> list[str]:
    return sr.restore(backup, store, dry_run=True, vault_has=lambda name: False)["plan"]["changed"]


@pytest.mark.parametrize("held", ["true", True])
@pytest.mark.parametrize("backed_up", ["true", True])
def test_a_restore_of_the_same_switch_changes_nothing(store: ConfigStore, held: Any, backed_up: Any) -> None:
    store.set(KEY, backed_up, category="git")
    backup = sr.backup_text(store)
    store.set(KEY, held, category="git")
    assert _changed(store, backup) == []


@pytest.mark.parametrize("held", ["false", False])
def test_control_the_other_position_is_a_change(store: ConfigStore, held: Any) -> None:
    store.set(KEY, True, category="git")
    backup = sr.backup_text(store)
    store.set(KEY, held, category="git")
    assert _changed(store, backup) == [KEY]


# ── the class ────────────────────────────────────────────────────────────

_TEXT_SWITCH = frozenset({"true", "false"})


def _is_text_switch(node: ast.AST) -> bool:
    """``"true"``, ``"true" if x else "false"`` or ``str(x).lower()``."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and node.value.strip().lower() in _TEXT_SWITCH
    if isinstance(node, ast.IfExp):
        return _is_text_switch(node.body) or _is_text_switch(node.orelse)
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "lower"
            and isinstance(node.func.value, ast.Call) and getattr(node.func.value.func, "id", "") == "str")


def text_switch_writes(source: str) -> list[int]:
    """Lines that hand a settings store a switch as text: the value of a
    ``set(key, value, ...)`` with a category, and of a ``batch_set`` row."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        setter = node.args[0] if node.args and isinstance(node.args[0], ast.Attribute) else None
        args = node.args
        if setter is not None and setter.attr in ("set", "batch_set"):  # to_thread(store.set, ...)
            name, args = setter.attr, node.args[1:]
        if name == "set" and len(args) >= 2 and (len(args) > 2 or any(k.arg == "category" for k in node.keywords)):
            if _is_text_switch(args[1]):
                lines.append(node.lineno)
        elif name == "batch_set":
            lines += [row.lineno for arg in args for row in ast.walk(arg)
                      if isinstance(row, ast.Tuple) and len(row.elts) == 3 and _is_text_switch(row.elts[1])]
    return lines


def test_no_product_code_stores_a_switch_as_text() -> None:
    found = [f"{path.relative_to(REPO).as_posix()}:{line}"
             for package in PACKAGES for path in sorted((REPO / package).rglob("*.py"))
             for line in text_switch_writes(path.read_text(encoding="utf-8"))]
    assert found == [], "store True or False: bool('false') is True, and a restore lists the row as changed"


@pytest.mark.parametrize("planted", [
    'store.set("a.b", "true", category="a")',
    'store.set("a.b", "true" if on else "false", "a")',
    'store.set("a.b", str(on).lower(), category="a")',
    'store.batch_set([("a.c", 1, "a"), ("a.b", "false", "a")])',
    'await asyncio.to_thread(store.batch_set, [("a.b", "true", "a")])',
    'await asyncio.to_thread(store.set, "a.b", "true", category="a")',
])
def test_control_a_planted_text_switch_is_caught(planted: str) -> None:
    assert text_switch_writes(f"async def f():\n    {planted}\n") == [2]


def test_control_a_boolean_and_an_ordinary_text_pass() -> None:
    assert text_switch_writes('store.set("a.b", True, category="a")\nstore.set("a.c", "fast", category="a")\n') == []
