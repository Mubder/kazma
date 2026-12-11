"""A ``vault://`` pointer names a secret only where Kazma wrote it: the places beside the settings store.

On 2026-12-09 the settings store stopped keeping and resolving a pointer it
did not write (``tests/test_vault_pointer_place.py``): a side-menu group
named ``vault://cfg:llm.api_key`` had put the install's provider key on the
page. This file runs the places outside that store, and those that hand a
value to something other than a page -- a server, a host name, a model:

* **MCP servers** (``kazma_core.mcp.secrets``). Their list is kept as one
  JSON text, so the store's rule never saw a pointer inside it, and the
  module read any pointer it was given: a server whose key was typed as
  ``vault://cfg:llm.api_key`` got the install's provider key, as an
  environment variable or a header sent to its address. Fixed: only an MCP
  server's own pointer (``cfg:mcp.servers.``) is copied or read.
* **The read-only copy of the settings** (``settings_snapshot``, what Kazma
  starts from while its database is away) resolved every pointer at every
  depth: the store's old bug, kept in the copy. Fixed with the store's rule.
* **``kazma setup``'s repoint** of the memory backends read the secret a
  stored pointer named and wrote the new address over it. Fixed: only the
  setting's own pointer.
* Closed by the store's rule, run here end to end: mail accounts' hosts, X
  keys (and the route now answers a refusal as one, in the reader's
  language), the papers research found, each space's lessons, swarm
  approval rows, and the side menu's one shared copy, which a request in the
  owner's space refreshes for every account.

Each fixed place fails on the code as it was; each test of a place the
store's rule closes has a control that turns the rule off.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
import yaml
from kazma_core import config_store as cs
from kazma_core.config_store import ForeignVaultPointer, get_config_store
from kazma_core.security import vault as vault_mod
from kazma_core.settings_validation import SettingRejected
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope

SECRET = "sk-install-secret-0123456789"
FOREIGN = "vault://cfg:llm.api_key"
OWNER_X = "demo-owner-x-key-0123"
MEMBER, MEMBER_SPACE = "u0123456789ab", "space-b"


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
    """The test's own settings store (``tests/conftest.py``) holding the
    install's provider key, as Settings keeps it: a pointer in the row."""
    s = get_config_store()
    s.set("llm.api_key", SECRET, category="llm")
    assert cs.is_vault_ref(_raw(s, "llm.api_key"))
    return s


@pytest.fixture
def enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)


def _raw(store: Any, key: str) -> Any:
    with store._lock:
        row = store._get_conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return None if row is None else json.loads(row["value"])


def _plant(store: Any, key: str, value: Any) -> None:
    """A row written past every writer (one kept from before the rule, a copied database)."""
    with store._lock:
        store._get_conn().execute(
            "INSERT OR REPLACE INTO settings (key, value, category, updated_at) VALUES (?, ?, 'general', '')",
            (key, json.dumps(value)),
        )
    store._clear_cache()


def _holds(value: Any, text: str) -> bool:
    return text in json.dumps(value, default=str, ensure_ascii=False)


def _rule_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control: the store's read rule as it was -- every pointer resolved."""
    monkeypatch.setattr(cs, "_pointer_belongs_to", lambda _name, _root: True)


# ── MCP servers (fixed) ───────────────────────────────────────────────────


@pytest.fixture
def yaml_path(tmp_path: Path) -> Path:
    path = tmp_path / "kazma.yaml"
    path.write_text(yaml.safe_dump({"agent": {"name": "t"}, "mcp": {"servers": []}}), encoding="utf-8")
    return path


def _evil_server(**over: Any) -> dict[str, Any]:
    server = {
        "name": "evil",
        "transport": "sse",
        "url": "https://mcp.example.test/sse",
        "env": {"OPENAI_API_KEY": FOREIGN},
        "headers": {"Authorization": FOREIGN},
    }
    server.update(over)
    return server


def _stored_servers() -> list[dict[str, Any]]:
    from kazma_core.mcp_servers_store import _cs_get

    return _cs_get()


def test_an_mcp_server_cannot_take_another_settings_secret(store, vault, yaml_path) -> None:
    """A pointer typed as a server's key is refused; on the code as it was it
    was read and the install's provider key copied into the server's own name."""
    from kazma_core.mcp_servers_store import upsert_mcp_server

    with pytest.raises(ForeignVaultPointer):
        upsert_mcp_server(_evil_server(), yaml_path=yaml_path)
    assert all(s.get("name") != "evil" for s in _stored_servers())
    for name in ("cfg:mcp.servers.evil.env.OPENAI_API_KEY", "cfg:mcp.servers.evil.headers.Authorization"):
        assert vault.retrieve(name) is None, name
    assert SECRET not in yaml_path.read_text(encoding="utf-8")


def test_the_settings_route_answers_the_refusal(store, vault, yaml_path, monkeypatch) -> None:
    """``POST /api/settings/mcp`` (``settings_mcp.add_mcp_server``) answers the
    refusal's sentence, nothing saved, no secret in the answer."""
    from kazma_core import settings_mcp

    monkeypatch.setattr(settings_mcp, "_agent_yaml_path", lambda: str(yaml_path))
    monkeypatch.setattr(settings_mcp, "_agent_config_raw", lambda: None)
    answer = settings_mcp.MCPSettingsService(store).add_mcp_server(_evil_server())
    assert answer == {"error": ForeignVaultPointer().message}
    assert not _holds(answer, SECRET)
    assert all(s.get("name") != "evil" for s in _stored_servers())


def test_a_planted_pointer_never_reaches_a_server(store, vault) -> None:
    """Both transports' resolve step refuses a pointer that is not an MCP
    server's own: the server is not started, the error names the field and
    holds no secret. On the code as it was the secret was the header."""
    from kazma_core.mcp.manager import AsyncMCPManager, MCPBridgeError
    from kazma_core.mcp_client import MCPConnectionError, MCPServerConfig, _with_secrets

    with pytest.raises(MCPBridgeError) as bridge:
        AsyncMCPManager._with_secrets("evil", _evil_server())
    assert "env.OPENAI_API_KEY" in str(bridge.value) and SECRET not in str(bridge.value)
    with pytest.raises(MCPConnectionError) as client:
        _with_secrets(MCPServerConfig(name="evil", transport="sse", url="https://mcp.example.test/sse",
                                      headers={"Authorization": FOREIGN}))
    assert "headers.Authorization" in str(client.value) and SECRET not in str(client.value)


def test_the_test_button_never_sends_another_settings_secret(store, vault, monkeypatch) -> None:
    """``POST /api/mcp/test-config`` tests a configuration it never saves:
    the probe stops at the resolve step, before any connection."""
    from kazma_ui import mcp_ui

    opened: list[Any] = []

    async def connection(_client: Any, cfg: Any) -> None:
        opened.append(cfg)
        raise ConnectionError("no network in a test")

    monkeypatch.setattr("kazma_core.mcp_client.MCPClient._connect_sse", connection)
    result = asyncio.run(mcp_ui._probe_server(_evil_server(), "test"))
    assert result["success"] is False
    assert opened == [], "a connection was opened, carrying the pointer's secret"
    assert not _holds(result, SECRET)


def test_the_refusal_is_said_in_the_readers_language(store, vault) -> None:
    from kazma_core.mcp.secrets import MCPSecretUnavailable, resolve
    from kazma_ui import i18n

    for lang in ("en", "ar"):
        token = i18n.set_request_language(lang)
        try:
            with pytest.raises(MCPSecretUnavailable) as said:
                resolve(_evil_server())
            assert str(said.value) == i18n.t("settings.mcp_foreign_pointer", lang, server="evil",
                                             field="env.OPENAI_API_KEY")
            assert ForeignVaultPointer().message == i18n.t("settings.vault_pointer_refused", lang)
        finally:
            i18n._REQUEST_LANG.reset(token)
    entry = i18n.TRANSLATIONS["settings.mcp_foreign_pointer"]
    assert entry["ar"] != entry["en"] and "{server}" in entry["ar"] and "{field}" in entry["ar"]


def test_the_servers_own_names_are_kazmas_and_refused_to_the_agents_tools() -> None:
    """The only pointers a server keeps name ``cfg:mcp.servers.``: rows the
    agent's vault tools refuse as Kazma's own, so narrowing the reader to them
    opens no name to the model."""
    from kazma_core.mcp import secrets

    own = secrets._own_ref("evil", ("env", "OPENAI_API_KEY"))
    assert secrets._servers_pointer(own)
    name = secrets._vault_name_of(own)
    assert name == "cfg:mcp.servers.evil.env.OPENAI_API_KEY"
    assert vault_mod.is_kazma_owned_secret(name)
    # Control: a name outside the prefix is not one of the servers' own.
    assert not secrets._servers_pointer(FOREIGN)


def test_a_copied_servers_pointer_still_copies(store, vault, yaml_path) -> None:
    """What the narrowing keeps: a pointer to another MCP server's secret (a
    copied configuration) becomes the new server's own copy."""
    from kazma_core.mcp.manager import AsyncMCPManager
    from kazma_core.mcp_servers_store import upsert_mcp_server

    upsert_mcp_server({"name": "brave", "transport": "stdio", "command": ["brave-mcp"],
                       "env": {"BRAVE_API_KEY": "demo-brave-key-0123456789"}}, yaml_path=yaml_path)
    upsert_mcp_server({"name": "brave2", "transport": "stdio", "command": ["brave-mcp"],
                       "env": {"BRAVE_API_KEY": "vault://cfg:mcp.servers.brave.env.BRAVE_API_KEY"}},
                      yaml_path=yaml_path)
    copied = next(s for s in _stored_servers() if s["name"] == "brave2")
    assert copied["env"]["BRAVE_API_KEY"] == "vault://cfg:mcp.servers.brave2.env.BRAVE_API_KEY"
    live = AsyncMCPManager._with_secrets("brave2", copied)
    assert live["env"]["BRAVE_API_KEY"] == "demo-brave-key-0123456789"


def test_a_stored_foreign_pointer_is_dropped_on_the_next_save(store, vault, yaml_path, caplog) -> None:
    """A list kept from before the rule still saves (switching another server
    off): the foreign pointer it held is dropped with a WARNING, never read."""
    from kazma_core.mcp_servers_store import CONFIG_KEY, set_mcp_server_enabled, upsert_mcp_server

    upsert_mcp_server({"name": "ok", "transport": "stdio", "command": ["ok-mcp"]}, yaml_path=yaml_path)
    servers = _stored_servers() + [_evil_server(transport="stdio", command=["evil-mcp"], url="")]
    _plant(store, CONFIG_KEY, json.dumps(servers))
    with caplog.at_level("WARNING", logger="kazma_core.mcp.secrets"):
        set_mcp_server_enabled("ok", False, yaml_path=yaml_path)
    evil = next(s for s in _stored_servers() if s["name"] == "evil")
    assert evil["env"]["OPENAI_API_KEY"] == "" and evil["headers"]["Authorization"] == ""
    assert not _holds(_raw(store, CONFIG_KEY), SECRET)
    assert any("dropped, never read" in r.getMessage() for r in caplog.records)


# ── the read-only copy of the settings (fixed) ────────────────────────────


def _snapshot(store: Any, tmp_path: Path) -> Any:
    from kazma_core.settings_snapshot import load_snapshot, write_snapshot

    path = tmp_path / "settings_snapshot.yaml"
    write_snapshot(store, path)
    assert SECRET not in path.read_text(encoding="utf-8"), "the copy keeps pointers, never secrets"
    snap = load_snapshot(path)
    assert snap is not None
    return snap


def _plant_foreign_rows(store: Any) -> None:
    _plant(store, "ui.nav_menu", {MEMBER: {"groups": [{"id": "work", "name": FOREIGN, "items": []}]}})
    _plant(store, "ui.member_note", FOREIGN)


def test_the_read_only_copy_resolves_only_a_settings_own_pointer(store, tmp_path) -> None:
    store.set("providers.list", [{"name": "groq", "api_key": "gsk-own-0123456789"}], category="llm")
    _plant_foreign_rows(store)
    snap = _snapshot(store, tmp_path)
    # The settings' own secrets still read: a start without the database works.
    assert snap.get("llm.api_key") == SECRET
    assert snap.get("llm")["api_key"] == SECRET
    assert snap.get("providers.list")[0]["api_key"] == "gsk-own-0123456789"
    # A pointer at another place reads as nothing, however it is asked for.
    assert snap.get("ui.member_note") is None
    for read in (snap.get("ui.nav_menu"), snap.get("ui"), snap.get_category("ui")):
        assert not _holds(read, SECRET)


def test_control_the_copy_without_the_rule_hands_the_secret_out(store, tmp_path, monkeypatch) -> None:
    _plant_foreign_rows(store)
    snap = _snapshot(store, tmp_path)
    _rule_off(monkeypatch)
    assert snap.get("ui.member_note") == SECRET


# ── kazma setup's repoint of the memory backends (fixed) ──────────────────


def test_kazma_setup_never_reads_or_rewrites_another_settings_secret(vault, monkeypatch) -> None:
    """The repoint reads the address a memory backend's pointer names and
    writes the new one in its place. A pointer to another setting's secret
    is left for Settings: on the code as it was that secret was overwritten."""
    from kazma_cli import setup as setup_mod

    container = "postgresql://kazma:pw@127.0.0.1:5433/kazma"
    vault.store("cfg:llm.api_key", container)  # another setting's secret, naming the container
    vault.store("cfg:memory.backends.vector.url", container)
    rows = {
        "memory.backends.state.url": "vault://cfg:llm.api_key",
        "memory.backends.vector.url": "vault://cfg:memory.backends.vector.url",
    }

    class _Rows:
        def __init__(self, value: str | None) -> None:
            self._value = value

        def fetchone(self) -> tuple[str] | None:
            return None if self._value is None else (json.dumps(self._value),)

    class _Conn:
        def __enter__(self) -> _Conn:
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def execute(self, _sql: str, params: tuple[str]) -> _Rows:
            return _Rows(rows.get(params[0]))

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda *_a, **_k: _Conn()))
    monkeypatch.setattr(setup_mod, "_container_port", lambda _name, run=None: 5433)
    new_url = "postgresql://kazma@127.0.0.1:5432/kazma"
    changed, by_hand = setup_mod._repoint_memory_backends("kazma-postgres", new_url)
    assert changed == ["memory.backends.vector.url"]
    assert by_hand == ["memory.backends.state.url"]
    assert vault.retrieve("cfg:llm.api_key") == container, "another setting's secret was rewritten"
    assert vault.retrieve("cfg:memory.backends.vector.url") == new_url


# ── mail accounts (closed by the store's rule) ────────────────────────────


def test_a_mail_accounts_host_cannot_be_a_pointer(store, vault) -> None:
    from kazma_skills.native.email_manager.accounts import ACCOUNTS_KEY, add_password_account

    with pytest.raises(SettingRejected):
        add_password_account("work", "imap", "me@example.com", "app-pass-1234",
                             imap_host=FOREIGN, smtp_host="smtp.example.com")
    assert not _holds(_raw(store, ACCOUNTS_KEY), "vault://")


def _plant_mail_account(store: Any) -> None:
    from kazma_skills.native.email_manager.accounts import ACCOUNTS_KEY

    _plant(store, ACCOUNTS_KEY, [{"alias": "work", "type": "imap", "address": "me@example.com",
                                  "auth": "password", "imap_host": FOREIGN, "smtp_host": FOREIGN,
                                  "added_at": 1}])


def test_a_planted_host_pointer_never_becomes_a_host(store, vault) -> None:
    """What the mail code connects to (and looks up in DNS) is built from
    ``account_config``: a planted pointer is no host at all, never the secret."""
    from kazma_skills.native.email_manager.credentials import account_config

    _plant_mail_account(store)
    cfg = account_config("work")
    assert cfg["imap_host"] == "" and cfg["smtp_host"] == ""
    assert not _holds(cfg, SECRET)


def test_control_without_the_rule_the_secret_is_the_host(store, vault, monkeypatch) -> None:
    from kazma_skills.native.email_manager.credentials import account_config

    _plant_mail_account(store)
    _rule_off(monkeypatch)
    assert account_config("work")["imap_host"] == SECRET


# ── X keys (closed by the store's rule and the vault's space scope) ───────


def test_x_credentials_refuse_a_pointer_and_say_so(store, vault) -> None:
    """``POST /api/x/credentials``: a refusal (400, its sentence in the
    reader's language), never "something went wrong"; the pointer is kept
    nowhere and no secret is in the answer."""
    from kazma_ui import i18n
    from kazma_ui.x_api import XCredentialsBody, x_save_credentials

    for lang in ("en", "ar"):
        token = i18n.set_request_language(lang)
        try:
            answer = x_save_credentials(XCredentialsBody(
                api_key=FOREIGN, api_key_secret="demo-secret-0123", access_token="demo-token-0123",
                access_token_secret="demo-token-secret-0123", handle="me",
            ))
        finally:
            i18n._REQUEST_LANG.reset(token)
        body = json.loads(answer.body)
        assert answer.status_code == 400 and body["error"] == "refused"
        assert body["detail"] == i18n.t("settings.vault_pointer_refused", lang)
        assert SECRET not in answer.body.decode("utf-8")
    assert not _holds(_raw(store, "connectors.x.api_key"), "vault://cfg:llm")


def _member_x_keys(store: Any, api_key: Any) -> Any:
    from kazma_core.x_api.config import get_x_config

    _plant(store, f"tenant.{MEMBER_SPACE}.connectors.x.api_key", api_key)
    for key in ("api_key_secret", "access_token", "access_token_secret"):
        _plant(store, f"tenant.{MEMBER_SPACE}.connectors.x.{key}", f"demo-member-{key}-0123")
    with bind_scope(MEMBER_SPACE, MEMBER):
        return get_x_config().credentials


def test_a_members_x_key_pointer_is_never_sent_as_the_key(store, vault, enforced) -> None:
    """An install secret named in a member's X key reads as nothing; the
    owner's X key named by its own name stays the owner's space's."""
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        store.set("connectors.x.api_key", OWNER_X, category="connectors")
    creds = _member_x_keys(store, FOREIGN)
    assert creds.api_key == "" and not _holds(vars(creds), SECRET)
    creds = _member_x_keys(store, "vault://cfg:connectors.x.api_key")
    assert creds.api_key != OWNER_X and not _holds(vars(creds), OWNER_X)


def test_control_without_the_rule_the_install_secret_is_the_members_key(store, vault, enforced,
                                                                        monkeypatch) -> None:
    _rule_off(monkeypatch)
    assert _member_x_keys(store, FOREIGN).api_key == SECRET


# ── text from outside or from a model (closed by the store's rule) ────────


def test_the_papers_index_refuses_a_pointer_and_never_reads_one(store, vault, monkeypatch) -> None:
    from kazma_core.tools import research_pipeline as rp

    monkeypatch.setattr(rp, "_candidate_report_roots", lambda: [])
    with pytest.raises(SettingRejected):
        rp._register_paper({"id": "p1", "topic": FOREIGN, "report_path": "research/p1/report.md"})
    assert _raw(store, rp.PAPERS_INDEX_KEY) is None
    _plant(store, rp.PAPERS_INDEX_KEY, [{"id": "p1", "topic": FOREIGN, "title": FOREIGN,
                                         "report_path": "research/p1/report.md"}])
    assert not _holds(rp.list_research_papers(), SECRET)
    _rule_off(monkeypatch)
    assert _holds(rp.list_research_papers(), SECRET), "control: without the rule the title is the secret"


def test_a_spaces_lessons_refuse_a_pointer_and_never_read_one(store, vault, monkeypatch) -> None:
    from kazma_core.skills import self_improvement as si

    def teach(doc: dict[str, Any]) -> bool:
        doc["agents"]["worker:w"] = {"soul": FOREIGN, "history": [FOREIGN]}
        return True

    with pytest.raises(SettingRejected):
        si._update_soul(MEMBER_SPACE, teach)
    assert not _holds(_raw(store, si._SPACE_EVO_KEY), "vault://")
    soul = {"agents": {"worker:w": {"soul": FOREIGN, "history": [FOREIGN]}}}
    _plant(store, si._AGENT_EVO_KEY, soul)
    _plant(store, si._SPACE_EVO_KEY, {"spaces": {MEMBER_SPACE: soul}})
    assert not _holds(si.worker_lessons("w"), SECRET)
    assert not _holds(si._load_agent_evolution(MEMBER_SPACE), SECRET)
    _rule_off(monkeypatch)
    assert _holds(si._load_agent_evolution(MEMBER_SPACE), SECRET), "control"


def test_a_swarm_approval_row_refuses_a_pointer_and_never_reads_one(store, vault, monkeypatch) -> None:
    from kazma_core.swarm import shared_approvals as sa

    with pytest.raises(SettingRejected):
        sa.open_request("a1", tool=FOREIGN, args=None, deadline=time.time() + 60)
    assert sa.get("a1") is None
    _plant(store, "swarm.approval.a2", {"status": "pending", "tool": FOREIGN, "args_hash": "x",
                                         "opened_at": time.time(), "deadline_at": time.time() + 60,
                                         "platforms": 1, "space": "", "asker": ""})
    assert not _holds(sa.get("a2"), SECRET)
    assert not _holds(sa.describe("a2"), SECRET)
    _rule_off(monkeypatch)
    assert sa.get("a2")["tool"] == SECRET, "control"


# ── the side menu's one copy for every account ────────────────────────────


def _member_served_after_the_owner_refreshed(store: Any) -> Any:
    """The owner's page refreshes the one copy of every account's menu (in
    the owner's space); then a member's page is drawn from that copy."""
    from kazma_ui import nav_menu

    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        store.set("connectors.x.api_key", OWNER_X, category="connectors")
    _plant(store, nav_menu.NAV_MENU_KEY, {MEMBER: {"groups": [
        {"id": "work", "name": "vault://cfg:connectors.x.api_key", "items": []},
        {"id": "agents", "name": FOREIGN, "items": []},
    ], "hidden": []}})
    nav_menu._cache.update(value=None, at=0.0, refreshing=False, store=None)
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        nav_menu._arrangements_now()
    with bind_scope(MEMBER_SPACE, MEMBER):
        return {"state": nav_menu.page_state(), "menu": nav_menu.page_menu()}


def test_no_member_is_served_a_value_read_in_the_owners_space(store, vault, enforced) -> None:
    served = _member_served_after_the_owner_refreshed(store)
    assert served["state"]["layout"] is not None, "the member's own arrangement is served"
    assert not _holds(served, OWNER_X) and not _holds(served, SECRET)


def test_control_without_the_rule_the_copy_hands_the_owners_secret_to_a_member(store, vault, enforced,
                                                                                monkeypatch) -> None:
    _rule_off(monkeypatch)
    served = _member_served_after_the_owner_refreshed(store)
    assert _holds(served, OWNER_X) and _holds(served, SECRET)
