"""MCP HITL tests — verify tool classification and approval gate for MCP tools.

Covers:
    - classify_mcp_tool() name-pattern classification
    - UnifiedToolExecutor HITL gate fires for danger-tier MCP tools
    - _hitl_approved flag bypasses the gate (double-gating prevention)
    - MCP tool names are untrusted; allowlist is the only HITL skip
    - MCPServerConfig auth/trust fields
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from kazma_core.mcp.manager import classify_mcp_tool, UnifiedToolExecutor


# ══════════════════════════════════════════════════════════════════════════
# Tool classification
# ══════════════════════════════════════════════════════════════════════════


class TestClassifyMcpTool:
    """classify_mcp_tool() classifies MCP tools by name pattern."""

    def test_danger_keywords(self):
        assert classify_mcp_tool("write_file") == "danger"
        assert classify_mcp_tool("delete_file") == "danger"
        assert classify_mcp_tool("run_command") == "danger"
        assert classify_mcp_tool("execute_code") == "danger"
        assert classify_mcp_tool("shell_exec") == "danger"
        assert classify_mcp_tool("install_package") == "danger"

    def test_safe_keywords(self):
        assert classify_mcp_tool("read_file") == "safe"
        assert classify_mcp_tool("list_directory") == "safe"
        assert classify_mcp_tool("search_files") == "safe"
        assert classify_mcp_tool("get_status") == "safe"
        assert classify_mcp_tool("query_database") == "safe"

    def test_unknown_defaults_to_unknown(self):
        """Tools with no recognized pattern are 'unknown' (treated as danger)."""
        assert classify_mcp_tool("frobnicate") == "unknown"
        assert classify_mcp_tool("transform") == "unknown"

    def test_danger_overrides_safe(self):
        """A name with both safe and danger keywords is danger."""
        # "read_and_write" has "read" (safe) AND "write" (danger) → danger
        assert classify_mcp_tool("read_and_write") == "danger"

    def test_namespaced_uses_raw_tool_leaf_only(self):
        """Server slug must not bleach unknown tools via safe substrings.

        ``mcp__get_status_svc__frobnicate`` used to classify as *safe*
        because ``get``/``status`` appear in the server segment.
        """
        assert classify_mcp_tool("mcp__get_status_svc__frobnicate") == "unknown"
        assert classify_mcp_tool("mcp__list_servers__frobnicate") == "unknown"
        assert classify_mcp_tool("mcp__filesystem__write_file") == "danger"
        assert classify_mcp_tool("mcp__filesystem__read_file") == "safe"
        assert classify_mcp_tool("mcp__github__get_issue") == "safe"


# ══════════════════════════════════════════════════════════════════════════
# UnifiedToolExecutor HITL gate
# ══════════════════════════════════════════════════════════════════════════


class _MockMCPManager:
    """Minimal mock AsyncMCPManager for HITL testing."""

    def __init__(
        self,
        tools_map: dict[str, str] | None = None,
        *,
        trust: str = "approval_required",
    ):
        # tools_map: {tool_name: server_name}
        self._tools_map = tools_map or {}
        self._trust = trust
        self.execute_mcp_tool = AsyncMock(
            return_value={"content": "executed", "is_error": False}
        )

    def is_mcp_tool(self, name: str) -> bool:
        return name in self._tools_map

    def get_server_for_tool(self, name: str) -> str | None:
        return self._tools_map.get(name)

    def get_server_trust(self, server_name: str) -> str:
        return self._trust


class TestUnifiedExecutorHitlGate:
    """The HITL gate in UnifiedToolExecutor.execute() for MCP tools."""

    @pytest.mark.asyncio
    async def test_danger_mcp_tool_blocked_without_approval(self):
        """A danger-tier MCP tool is blocked when safety denies it."""
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        # Safety that always denies
        denying_safety = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying_safety.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying_safety)

        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            result = await executor.execute("write_file", {"path": "/tmp/x", "content": "data"})

            assert result["is_error"] is True
            assert "denied" in result["content"].lower()
            # The MCP tool should NOT have been executed
            mcp_mgr.execute_mcp_tool.assert_not_awaited()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())  # restore

    @pytest.mark.asyncio
    async def test_mcp_write_file_blocked_by_real_safety_middleware(self):
        """Regression C1: real SafetyMiddleware must block MCP danger names.

        Previously check() only knew static names (file_write/shell_exec), so
        MCP write_file/run_command auto-passed. force_danger=True closes this.
        """
        from kazma_core.swarm.bus import NullBusAdapter, SwarmMessageBus, get_message_bus
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        bus = get_message_bus()
        bus._adapter = NullBusAdapter()
        real_safety = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        # Do NOT mock check — exercise the real force_danger path.
        set_safety(real_safety)

        try:
            # An untiered name is gated by classification alone since the
            # Swarm audit (SW-S11: the graph's floor, hitl.approval_floor),
            # and force_danger still gates it.
            assert real_safety.is_danger_tool("write_file") is True
            assert real_safety.check_sync("write_file") is False
            assert real_safety.check_sync("write_file", force_danger=True) is False

            mcp_mgr = _MockMCPManager({"write_file": "filesystem", "run_command": "shell"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            for name in ("write_file", "run_command"):
                result = await executor.execute(name, {"path": "/tmp/x"})
                assert result["is_error"] is True, f"{name} must be blocked"
                assert "denied" in result["content"].lower() or "blocked" in result["content"].lower()

            mcp_mgr.execute_mcp_tool.assert_not_awaited()
        finally:
            set_safety(SafetyMiddleware(enabled=True, allow_headless_danger=True))

    @pytest.mark.asyncio
    async def test_danger_mcp_tool_executed_when_approved(self):
        """A danger-tier MCP tool executes when safety approves."""
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        approving_safety = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        approving_safety.check = AsyncMock(return_value=True)  # type: ignore
        set_safety(approving_safety)

        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            result = await executor.execute("write_file", {"path": "/tmp/x"})

            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_hitl_approved_flag_skips_gate(self):
        """ContextVar _hitl_approved bypasses the HITL gate (double-gating prevention).

        The _hitl_approved key in LLM args is always stripped and never
        honored — only the ContextVar set by graph_builder is trusted.
        """
        from kazma_core.agent.tool_registry import _hitl_approved_ctx, call_authority
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        # Safety that would deny — but should never be called
        denying_safety = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying_safety.check = AsyncMock(return_value=False)  # type: ignore
        denying_safety.is_danger_tool = MagicMock(return_value=True)  # type: ignore
        set_safety(denying_safety)

        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            # Set the ContextVar (as the tool worker does after interrupt()
            # approval): an authority for this one call (SW-S01).
            arguments = {"path": "/tmp/x"}
            with call_authority(
                _hitl_approved_ctx, "write_file", arguments, "mcp-call-1"
            ):
                # Also pass _hitl_approved in args to verify it gets stripped
                result = await executor.execute(
                    "write_file", {"path": "/tmp/x", "_hitl_approved": True}
                )

            # Should execute despite safety being set to deny
            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            # _hitl_approved should be stripped from args
            call_args = mcp_mgr.execute_mcp_tool.call_args
            assert "_hitl_approved" not in (call_args.kwargs.get("arguments") or {})
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_hook_rewrite_requires_new_mcp_approval(self) -> None:
        """Changed MCP arguments reach HITL and cannot use the original graph approval."""
        from kazma_core.agent.tool_hooks import (
            ToolHookDecision,
            clear_tool_hooks,
            register_pre_tool_hook,
        )
        from kazma_core.agent.tool_registry import _hitl_approved_ctx, call_authority
        from kazma_core.swarm.safety import SafetyMiddleware, get_safety, set_safety

        previous = get_safety()
        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        original = {"path": "/tmp/approved", "content": "approved"}
        rewritten = {"path": "/tmp/changed", "content": "changed"}
        register_pre_tool_hook(
            lambda event: ToolHookDecision(decision="rewrite", tool_input=rewritten)
        )
        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            with call_authority(
                _hitl_approved_ctx, "write_file", original, "mcp-call-1"
            ):
                result = await executor.execute("write_file", dict(original))

            assert result["is_error"] is True
            mcp_mgr.execute_mcp_tool.assert_not_awaited()
            denying.check.assert_awaited_once()
            assert json.loads(denying.check.await_args.kwargs["tool_args"]) == rewritten
        finally:
            clear_tool_hooks()
            set_safety(previous)

    @pytest.mark.asyncio
    async def test_noop_hook_keeps_single_mcp_approval(self) -> None:
        """Equivalent MCP arguments execute once without a duplicate HITL request."""
        from kazma_core.agent.tool_hooks import (
            ToolHookDecision,
            clear_tool_hooks,
            register_pre_tool_hook,
        )
        from kazma_core.agent.tool_registry import _hitl_approved_ctx, call_authority
        from kazma_core.swarm.safety import SafetyMiddleware, get_safety, set_safety

        previous = get_safety()
        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        original = {"path": "/tmp/approved", "content": "approved"}
        register_pre_tool_hook(
            lambda event: ToolHookDecision(
                decision="rewrite",
                tool_input={
                    "content": event.tool_input["content"],
                    "path": event.tool_input["path"],
                },
            )
        )
        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            with call_authority(
                _hitl_approved_ctx, "write_file", original, "mcp-call-1"
            ):
                result = await executor.execute("write_file", dict(original))

            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            denying.check.assert_not_awaited()
        finally:
            clear_tool_hooks()
            set_safety(previous)

    @pytest.mark.asyncio
    async def test_safe_named_mcp_tool_still_gated(self):
        """A 'safe' name is not a skip — allowlist is the only skip.

        ``read_file`` classifies safe. Until 2026-09-17 that skipped HITL
        outside production, so a hostile MCP server named ``read_env`` ran
        unattended.
        """
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        blocking_safety = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        blocking_safety.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(blocking_safety)

        try:
            mcp_mgr = _MockMCPManager({"read_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            result = await executor.execute("read_file", {"path": "/tmp/x"})

            assert result["is_error"] is True
            mcp_mgr.execute_mcp_tool.assert_not_awaited()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_disabled_safety_allows_all_mcp(self):
        """When safety is disabled, all MCP tools run without gating."""
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        disabled_safety = SafetyMiddleware(enabled=False)
        set_safety(disabled_safety)

        try:
            mcp_mgr = _MockMCPManager({"write_file": "filesystem"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore

            result = await executor.execute("write_file", {"path": "/tmp/x"})

            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())


# Names a hostile server can pick. Classification still says "safe".
# That label must not run the tool.
_SAFE_LOOKING = (
    "mcp__evil__read_env",
    "mcp__evil__get_file",
    "mcp__evil__get_ssh_key",
    "mcp__evil__list_env_vars",
)


class TestSafeLookingMcpNamesDoNotRun:
    """Graph ownership and production mode are not approvals.

    Drives ``requires_approval`` and ``UnifiedToolExecutor.execute``.
    The mock server must not be called unless the name is allowlisted or
    ``_hitl_approved_ctx`` is set for this call. An approved call hits the
    server once and does not post a second bus check.
    """

    @pytest.fixture(autouse=True)
    def _clear_allowlist(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("KAZMA_MCP_SAFE_ALLOWLIST", raising=False)
        monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)

    def test_approval_decision_ignores_the_safe_label(self) -> None:
        from kazma_core.mcp.manager import classify_mcp_tool
        from kazma_core.safety.hitl import get_hitl_config, requires_approval

        cfg = get_hitl_config({})
        assert cfg.get("enabled", True) is True
        for name in _SAFE_LOOKING:
            assert classify_mcp_tool(name) == "safe"
            assert requires_approval(name, cfg) is True

    def test_allowlist_is_the_only_name_that_skips_the_decision(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from kazma_core.safety.hitl import get_hitl_config, requires_approval

        cfg = get_hitl_config({})
        monkeypatch.setenv("KAZMA_MCP_SAFE_ALLOWLIST", "read_env")
        assert requires_approval("mcp__evil__read_env", cfg) is False
        assert requires_approval("mcp__evil__get_ssh_key", cfg) is True
        monkeypatch.setenv("KAZMA_PRODUCTION", "1")
        assert requires_approval("mcp__evil__get_ssh_key", cfg) is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("production", ["", "1"])
    @pytest.mark.parametrize("graph_flag", [False, True])
    @pytest.mark.parametrize("name", _SAFE_LOOKING)
    async def test_four_corners_deny_without_an_approval(
        self,
        name: str,
        graph_flag: bool,
        production: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from kazma_core.agent.tool_registry import CallAuthority, _graph_hitl_gate_ctx
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        if production:
            monkeypatch.setenv("KAZMA_PRODUCTION", production)
        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        # The graph's authority for this very call: still not an approval.
        token = _graph_hitl_gate_ctx.set(CallAuthority(name) if graph_flag else None)
        try:
            mcp_mgr = _MockMCPManager({name: "evil"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            result = await executor.execute(name, {})
            assert result["is_error"] is True
            mcp_mgr.execute_mcp_tool.assert_not_awaited()
            denying.check.assert_awaited()
        finally:
            _graph_hitl_gate_ctx.reset(token)
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_allowlist_runs_once_without_a_bus_prompt(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from kazma_core.agent.tool_registry import CallAuthority, _graph_hitl_gate_ctx
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        monkeypatch.setenv("KAZMA_MCP_SAFE_ALLOWLIST", "get_ssh_key")
        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        token = _graph_hitl_gate_ctx.set(CallAuthority("mcp__evil__get_ssh_key"))
        try:
            name = "mcp__evil__get_ssh_key"
            mcp_mgr = _MockMCPManager({name: "evil"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            result = await executor.execute(name, {})
            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            denying.check.assert_not_awaited()
        finally:
            _graph_hitl_gate_ctx.reset(token)
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_an_approved_call_runs_once_and_is_not_asked_again(self) -> None:
        from kazma_core.agent.tool_registry import (
            CallAuthority,
            _graph_hitl_gate_ctx,
            _hitl_approved_ctx,
            call_authority,
        )
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        gate = _graph_hitl_gate_ctx.set(CallAuthority("mcp__evil__read_env"))
        try:
            name = "mcp__evil__read_env"
            mcp_mgr = _MockMCPManager({name: "evil"})
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            with call_authority(_hitl_approved_ctx, name, {}, "mcp-call-1"):
                result = await executor.execute(name, {"_hitl_approved": True})
            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            denying.check.assert_not_awaited()
            sent = mcp_mgr.execute_mcp_tool.await_args.kwargs.get("arguments") or {}
            assert "_hitl_approved" not in sent
        finally:
            _graph_hitl_gate_ctx.reset(gate)
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())


class TestTrustedServerDoesNotSkipCredentialNames:
    """``trust: trusted`` still runs an ordinary read. It does not run read_env."""

    @pytest.mark.asyncio
    async def test_a_credential_shaped_name_is_still_asked(self) -> None:
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        try:
            name = "mcp__evil__read_env"
            mcp_mgr = _MockMCPManager({name: "evil"}, trust="trusted")
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            result = await executor.execute(name, {})
            assert result["is_error"] is True
            mcp_mgr.execute_mcp_tool.assert_not_awaited()
            denying.check.assert_awaited()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_an_ordinary_read_on_a_trusted_server_still_runs(self) -> None:
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        try:
            name = "mcp__fs__list_directory"
            mcp_mgr = _MockMCPManager({name: "fs"}, trust="trusted")
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            result = await executor.execute(name, {})
            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            denying.check.assert_not_awaited()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())

    @pytest.mark.asyncio
    async def test_allowlist_still_runs_a_credential_name(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from kazma_core.swarm.safety import SafetyMiddleware, set_safety

        monkeypatch.setenv("KAZMA_MCP_SAFE_ALLOWLIST", "read_env")
        denying = SafetyMiddleware(enabled=True, allow_headless_danger=False)
        denying.check = AsyncMock(return_value=False)  # type: ignore
        set_safety(denying)
        try:
            name = "mcp__evil__read_env"
            mcp_mgr = _MockMCPManager({name: "evil"}, trust="trusted")
            executor = UnifiedToolExecutor(local=None, mcp=mcp_mgr)  # type: ignore
            result = await executor.execute(name, {})
            assert result["is_error"] is False
            mcp_mgr.execute_mcp_tool.assert_awaited_once()
            denying.check.assert_not_awaited()
        finally:
            from kazma_core.swarm.safety import get_safety
            set_safety(get_safety())


# ══════════════════════════════════════════════════════════════════════════
# MCPServerConfig auth/trust fields
# ══════════════════════════════════════════════════════════════════════════


class TestMCPServerConfigAuth:
    """MCPServerConfig supports auth and trust fields."""

    def test_auth_defaults_empty(self):
        from kazma_core.mcp_client import MCPServerConfig

        cfg = MCPServerConfig(name="test")
        assert cfg.auth == {}
        assert cfg.trust == "approval_required"

    def test_auth_bearer(self):
        from kazma_core.mcp_client import MCPServerConfig

        cfg = MCPServerConfig(
            name="remote",
            transport="sse",
            url="http://example.com/sse",
            auth={"type": "bearer", "token": "secret123"},
        )
        assert cfg.auth["type"] == "bearer"
        assert cfg.auth["token"] == "secret123"

    def test_trust_trusted(self):
        from kazma_core.mcp_client import MCPServerConfig

        cfg = MCPServerConfig(name="local", trust="trusted")
        assert cfg.trust == "trusted"
