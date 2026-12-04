"""Behavioural regression tests for the 2026-08-29 security audit.

One test per finding that had an exploitable behaviour, written so it fails
against the pre-fix code. The static (grep-shaped) findings are covered by
``tests/test_static_gates.py`` instead.
"""

from __future__ import annotations

import json

import pytest

# ── F-01: loopback trust behind a reverse proxy ──────────────────────────

@pytest.fixture
def clean_auth_env(monkeypatch):
    for var in (
        "KAZMA_TRUSTED_PROXIES",
        "KAZMA_TRUST_LAN",
        "KAZMA_DEMO_MODE",
        "KAZMA_LOOPBACK_AUTOLOGIN",
        "KAZMA_PRODUCTION",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_SECRET", "regression-test-secret")
    yield


class _FakeRequest:
    """Minimal Request stand-in for the auth helpers (they only touch these).

    HTTP/1.1 always carries a ``Host`` header, so default it to the peer —
    the DNS-rebinding Host guard (audit H-7) must see a realistic loopback
    request. Override it with an explicit headers entry to simulate a
    rebound origin.
    """

    def __init__(self, peer: str, headers: dict[str, str] | None = None):
        self.client = type("C", (), {"host": peer})()
        merged = {"host": peer}
        for key, value in (headers or {}).items():
            merged[key.lower()] = value
        self.headers = merged
        self.cookies: dict[str, str] = {}


def test_loopback_peer_not_trusted_when_proxy_declared(clean_auth_env, monkeypatch):
    """F-01: a proxied loopback peer must not be treated as the local operator."""
    from kazma_ui.auth import _peer_trust_allowed, _should_auto_issue_cookie

    req = _FakeRequest("127.0.0.1")

    # No proxy declared: direct localhost use keeps working.
    assert _peer_trust_allowed(req) is True
    assert _should_auto_issue_cookie(req, "regression-test-secret") is True

    # Proxy declared: the peer is the proxy, so it proves nothing.
    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "127.0.0.1")
    assert _peer_trust_allowed(req) is False
    assert _should_auto_issue_cookie(req, "regression-test-secret") is False


def test_loopback_autologin_requires_local_host_header(clean_auth_env):
    """H-7: DNS rebinding — loopback peer + attacker Host must NOT auto-login.

    Under rebinding the attacker's domain resolves to 127.0.0.1: the peer
    is loopback and Origin matches Host (both attacker-controlled), so only
    requiring the Host itself to name the local machine stops the cookie
    from being minted for the attacker's origin.
    """
    from kazma_ui.auth import _should_auto_issue_cookie, websocket_is_authenticated

    rebound = _FakeRequest("127.0.0.1", {"host": "attacker.example:9090"})
    assert _should_auto_issue_cookie(rebound, "regression-test-secret") is False

    local = _FakeRequest("127.0.0.1", {"host": "127.0.0.1:9090"})
    assert _should_auto_issue_cookie(local, "regression-test-secret") is True

    localhost_name = _FakeRequest("127.0.0.1", {"host": "localhost:9090"})
    assert _should_auto_issue_cookie(localhost_name, "regression-test-secret") is True

    # Same guard on the WebSocket handshake.
    ws_rebound = _FakeRequest("127.0.0.1", {"host": "attacker.example:9090"})
    ws_rebound.query_params = {}
    assert websocket_is_authenticated(ws_rebound) is False


def test_undeclared_proxy_revokes_peer_trust(clean_auth_env, monkeypatch):
    """F-01 follow-up: a proxy the operator did not declare fails CLOSED.

    KAZMA_TRUSTED_PROXIES is a claim about the topology, and a wrong claim
    used to fail open silently — under Docker the proxy's address is the
    bridge IP, so `127.0.0.1` is the natural guess and it is wrong.

    Forwarded headers only come from a proxy. Seeing one from a peer that is
    not on the allowlist proves the claim is wrong (or a client is spoofing),
    and either way peer address has stopped being evidence.
    """
    from kazma_ui import auth

    auth.reset_proxy_detection()
    try:
        # Same-host nginx, variable never set — the original F-01 topology.
        proxied = _FakeRequest("127.0.0.1", {"x-forwarded-for": "203.0.113.9"})
        assert auth._peer_trust_allowed(proxied) is False
        assert auth.undeclared_proxy_detected() is True

        # The latch holds for the process: a later header-less request from
        # the same peer must not silently restore the bypass.
        assert auth._peer_trust_allowed(_FakeRequest("127.0.0.1")) is False
        assert auth._should_auto_issue_cookie(
            _FakeRequest("127.0.0.1"), "regression-test-secret"
        ) is False
    finally:
        auth.reset_proxy_detection()


def test_wrong_proxy_address_fails_closed(clean_auth_env, monkeypatch):
    """F-01 follow-up: the Docker mis-guess (127.0.0.1 vs the bridge IP)."""
    from kazma_ui import auth

    auth.reset_proxy_detection()
    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "127.0.0.1")  # wrong guess
    try:
        # The real proxy is the Docker bridge, which we were not told about.
        req = _FakeRequest("172.17.0.1", {"x-forwarded-for": "203.0.113.9"})
        assert auth._peer_trust_allowed(req) is False
        health = auth.proxy_health()
        assert health["state"] == "undeclared_proxy"
        assert health["observed_proxy_peer"] == "172.17.0.1"
        # The hint names the address to set, so the fix needs no guessing.
        assert "172.17.0.1" in health["hint"]
    finally:
        auth.reset_proxy_detection()


def test_declared_proxy_is_not_flagged(clean_auth_env, monkeypatch):
    """A correctly declared proxy must not trip the detector."""
    from kazma_ui import auth

    auth.reset_proxy_detection()
    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "172.17.0.1")
    try:
        req = _FakeRequest("172.17.0.1", {"x-forwarded-for": "203.0.113.9"})
        assert auth._peer_trust_allowed(req) is False  # proxied: no peer trust
        assert auth.undeclared_proxy_detected() is False
        assert auth.proxy_health()["state"] == "declared"
        # …and the real client is read from the forwarded header.
        assert auth._client_host(req) == "203.0.113.9"
    finally:
        auth.reset_proxy_detection()


def test_direct_localhost_still_auto_logs_in(clean_auth_env):
    """The detector must not break the single-operator laptop case."""
    from kazma_ui import auth

    auth.reset_proxy_detection()
    try:
        req = _FakeRequest("127.0.0.1")  # no forwarded headers, no proxy set
        assert auth._peer_trust_allowed(req) is True
        assert auth._should_auto_issue_cookie(req, "regression-test-secret") is True
        assert auth.proxy_health()["state"] == "direct"
    finally:
        auth.reset_proxy_detection()


def test_forwarded_for_only_honoured_from_trusted_proxy(clean_auth_env, monkeypatch):
    """F-01: a spoofed X-Forwarded-For from a direct client is ignored."""
    from kazma_ui.auth import _client_host

    spoofed = _FakeRequest("203.0.113.7", {"x-forwarded-for": "127.0.0.1"})
    assert _client_host(spoofed) == "203.0.113.7"  # not the spoofed value

    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "10.0.0.1")
    via_proxy = _FakeRequest("10.0.0.1", {"x-forwarded-for": "203.0.113.9, 10.0.0.1"})
    assert _client_host(via_proxy) == "203.0.113.9"


def test_websocket_peer_trust_disabled_behind_proxy(clean_auth_env, monkeypatch):
    """F-01: the WS handshake must not auto-trust a proxied loopback peer."""
    from kazma_ui.auth import websocket_is_authenticated

    ws = _FakeRequest("127.0.0.1")           # no Origin header (curl-style)
    ws.query_params = {}
    assert websocket_is_authenticated(ws) is True   # direct bind: allowed

    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "127.0.0.1")
    assert websocket_is_authenticated(ws) is False  # proxied: denied


# ── F-02: recursive secret masking ───────────────────────────────────────

def test_mask_deep_recurses_into_lists():
    """F-02: a list of provider dicts must have its nested api_key masked."""
    from kazma_ui.settings import MASK, mask_deep

    payload = {
        "providers.list": [
            {"name": "deepseek", "base_url": "https://api.deepseek.com/v1",
             "api_key": "sk-live-value-must-not-leak", "enabled": True},
            {"name": "openai", "api_key": "", "enabled": False},
        ],
        "connectors.x.api_key": "xoxb-also-secret",
        "workspace.selected_path": "/home/me/project",
    }
    out = mask_deep(payload)

    assert out["providers.list"][0]["api_key"] == MASK
    assert out["providers.list"][0]["name"] == "deepseek"       # non-secret kept
    assert out["providers.list"][0]["enabled"] is True          # bools untouched
    assert out["providers.list"][1]["api_key"] == ""            # empty stays empty
    assert out["connectors.x.api_key"] == MASK
    assert out["workspace.selected_path"] == "/home/me/project"

    assert "sk-live-value-must-not-leak" not in json.dumps(out)


def test_mask_deep_handles_json_encoded_values():
    """F-02: secrets inside JSON-encoded config strings are masked too."""
    from kazma_ui.settings import mask_deep

    out = mask_deep({"models.profiles": json.dumps([{"api_key": "sk-nested"}])})
    assert "sk-nested" not in json.dumps(out)


# ── F-03: shell_exec argument policy ─────────────────────────────────────

@pytest.mark.parametrize(
    "command,blocked_flag",
    [
        ("find . -maxdepth 0 -exec whoami +", "-exec"),
        ("find . -name '*.py' -delete", "-delete"),
        ("git clone --upload-pack=echo file:///tmp/x", "--upload-pack"),
        ("git -c core.gitProxy=whoami status", "-c"),
        ("tar --use-compress-program=whoami -cf x.tar .", "--use-compress-program"),
        # Audit 2026-10-26 AUD-085: by subcommand, not by flag.
        ("uv run python -V", "uv run"),
        ("uv tool run cowsay hi", "uv tool"),
        ("uv pip install --with=evil x", "uv pip"),
        ("git config alias.x !whoami", "git config"),
        ("git config core.fsmonitor whoami", "git config"),
    ],
)
async def test_shell_exec_blocks_exec_capable_arguments(command, blocked_flag, monkeypatch):
    """F-03: an allowlisted binary must not be able to run another program."""
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.safety import post_hitl

    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    # The policy is about the arguments, not about what this machine has
    # installed: on CI (no uv, 2026-11-09) "could not resolve 'uv'" refused
    # first and the uv rule was never reached. A binary the machine lacks
    # keeps its bare name; nothing runs, the refusal comes before.
    real_resolve = post_hitl.resolve_shell_binary
    monkeypatch.setattr(post_hitl, "resolve_shell_binary",
                        lambda argv0, **kw: real_resolve(argv0, **kw) or argv0)

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    # A refusal before the process starts is RefusedBeforeEffect (the
    # registry answers it as "Error: ..."; agent/tool_refusal).
    with pytest.raises(RefusedBeforeEffect) as refused:
        await registry._tools["shell_exec"].func(command, timeout=10)
    assert blocked_flag in str(refused.value)


async def test_shell_exec_still_allows_ordinary_commands(tmp_path):
    """F-03: the argument policy must not break normal allowlisted use."""
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    import subprocess
    from kazma_core.ide.workspace_scope import workspace_path_scope

    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    async with workspace_path_scope(tmp_path):
        result = await registry._tools["shell_exec"].func("git status --short", timeout=15)
        # Reading git's configuration stays allowed (AUD-085 refuses writes).
        read = await registry._tools["shell_exec"].func("git config --list", timeout=15)
    assert not result.startswith("Error:")
    assert not read.startswith("Error:"), read


# ── F-04: HITL default-deny ──────────────────────────────────────────────

@pytest.mark.parametrize(
    "tool",
    ["file_append", "git_push", "git_merge", "send_message", "send_file",
     "vault_store", "memory_delete_entity", "github_create_issue"],
)
def test_side_effecting_tools_require_approval(tool):
    """F-04: tools with destructive or outbound effects must be gated."""
    from kazma_core.safety.hitl import get_hitl_config, requires_approval

    assert requires_approval(tool, get_hitl_config({})) is True


def test_unknown_tool_defaults_to_requiring_approval():
    """F-04: approval is the default; exemption must be explicit."""
    from kazma_core.safety.hitl import get_hitl_config, requires_approval

    assert requires_approval("some_tool_added_next_week", get_hitl_config({})) is True


@pytest.mark.parametrize("tool", ["file_read", "web_search", "memory_search", "git_status"])
def test_read_only_tools_still_run_unapproved(tool):
    """F-04: default-deny must not start prompting on ordinary reads."""
    from kazma_core.safety.hitl import get_hitl_config, requires_approval

    assert requires_approval(tool, get_hitl_config({})) is False


# ── F-05: tenant isolation fails closed ──────────────────────────────────

def test_tenant_resolution_failure_scopes_to_nothing(monkeypatch):
    """F-05: a failed tenant lookup must match no rows, not every row."""
    import kazma_ui.routes_direct as rd

    def _boom():
        raise RuntimeError("config store down")

    monkeypatch.setattr("kazma_ui.memory_api._memory_tenant_id", _boom)
    tid = rd._mem_tid()
    assert tid == "__unscoped__"

    sql, params = rd._tenant_clause(tid)
    assert sql.strip() and params == ["__unscoped__"], (
        "unscoped tenant produced an empty predicate — that is a cross-tenant read"
    )


# ── F-11: expired sessions are swept ─────────────────────────────────────

def test_expired_sessions_are_purged(monkeypatch, tmp_path):
    """F-11: expired session records must not accumulate forever."""
    from kazma_core.security import web_sessions

    store: dict[str, dict] = {
        "web_session.aaa": {"expires_at": 1.0, "actor": "old"},        # expired
        "web_session.bbb": {"expires_at": 4e9, "actor": "live"},       # live
        "other.key": {"keep": True},
    }

    class _Store:
        def get_category(self, category):
            assert category == "auth"
            return dict(store)

        def delete(self, key):
            store.pop(key, None)
            return True

        # The sweep also keeps when each session was last used (2026-12-04).
        def get(self, key, default=None):
            return store.get(key, default)

        def atomic_update(self, key, fn, category=None):
            store[key] = fn(store.get(key))

    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Store())
    assert web_sessions.purge_expired_sessions() == 1
    assert "web_session.aaa" not in store
    assert "web_session.bbb" in store
    assert "other.key" in store


# ── F-13: rate limiter eviction ──────────────────────────────────────────

def test_rate_limiter_evicts_lru_not_everything(monkeypatch):
    """F-13: hitting the key cap must not reset other principals' windows."""
    from kazma_ui import rate_limit

    rate_limit._windows.clear()
    monkey_cap = 8
    monkeypatch.setattr(rate_limit, "_MAX_TRACKED_KEYS", monkey_cap)
    try:
        victim = ("bucket", "victim")
        for _ in range(3):
            rate_limit._allow(victim, limit=100)
        assert len(rate_limit._windows[victim]) == 3

        # Flood with distinct keys, as an attacker varying its cookie would.
        for i in range(monkey_cap * 3):
            rate_limit._allow(("bucket", f"flood-{i}"), limit=100)

        assert len(rate_limit._windows) <= monkey_cap
        # The victim was evicted rather than *reset*, and no other live window
        # was silently cleared — the map never dropped to zero entries.
        assert rate_limit._windows, "eviction wiped the entire map (the F-13 bug)"
    finally:
        rate_limit._windows.clear()


# ── F-15: always-open prefixes are normalised ────────────────────────────

def test_always_open_prefix_matching_is_slash_insensitive():
    """F-15: a trailing slash must not silently disable a prefix entry."""
    from kazma_ui import auth

    assert auth.is_always_open("/api/github/oauth/callback")
    assert auth.is_always_open("/api/github/oauth/callback/extra")
    # /api/auth/* is NOT blanket-open: each pre-login route is listed explicitly.
    assert auth.is_always_open("/api/auth/login")
    assert not auth.is_always_open("/api/auth/tokens/create")


# ── Audit O2: exception details do not reach clients ─────────────────────

def test_safe_error_hides_internals(monkeypatch):
    """O2: client-facing errors carry a code + ref, never paths or SQL."""
    from kazma_core.errors import safe_error

    monkeypatch.delenv("KAZMA_VERBOSE_ERRORS", raising=False)
    exc = FileNotFoundError("no such file: C:\\Users\\me\\secret\\config.db")
    info = safe_error(exc, log=False)

    assert info.code == "not_found"
    assert "C:\\Users" not in str(info)
    assert "config.db" not in str(info)
    assert info.ref in str(info)


def test_safe_error_redacts_even_in_verbose_mode(monkeypatch):
    """O2: verbose mode still never echoes a credential."""
    from kazma_core.errors import safe_error

    monkeypatch.setenv("KAZMA_VERBOSE_ERRORS", "1")
    info = safe_error(ValueError("bad token sk-abcdefghijklmnop"), log=False)
    assert "sk-abcdefghijklmnop" not in str(info)
