"""An approval the operator gave must be honoured wherever it is checked.

Reported: a tool approved in the Web UI was asked again on Telegram/Discord and
auto-rejected at the 300-second timeout —

    ❌ REJECTED
    Worker: mcp:filesystem
    Task: Tool: mcp__filesystem__get_file_info
    Danger-tier tool 'mcp__filesystem__get_file_info' requires approval

Two code paths gate tools, and they did not agree:

``hitl.requires_approval()``     the agent's own tools. Honours YOLO,
                                 ``has_task_grant`` and ``has_tool_grant``.
``swarm.safety.check()``         MCP servers and swarm workers. Honoured
                                 YOLO **only**.

So "allow this tool" in an approval card created a grant the first path
respected and the second could not see. The operator answered; the second path
never looked, and the 300s timer ran out in front of them.

This is the same defect as the provider layer's two ``test_provider`` routes
and its two frontend halves: one concept, two implementations, drifting until
the difference becomes a bug. The fix there was deletion. Here both paths are
load-bearing, so the invariant is tested instead — every standing-approval
check one path trusts, the other must trust too.
"""

from __future__ import annotations

import pytest


class TestBothGatesHonourTheSameGrants:
    def test_the_swarm_path_consults_every_grant_the_agent_path_does(self):
        """Parsed, not grepped. If someone adds a new standing-approval kind to
        `requires_approval` and not to `check`, an operator's answer starts
        being ignored on one surface again — silently, and only on the surface
        they were not looking at."""
        import ast
        import inspect

        from kazma_core.safety import hitl
        from kazma_core.swarm import safety

        def called_names(source: str) -> set[str]:
            tree = ast.parse(source.lstrip())
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    if isinstance(func, ast.Name):
                        names.add(func.id)
                    elif isinstance(func, ast.Attribute):
                        names.add(func.attr)
            return names

        # The agent path's standing approvals are read in one place since
        # 2026-11-01 (``requires_approval`` -> ``approval_need`` ->
        # ``standing_approval``, which names what let a call run unasked;
        # its YOLO window through ``yolo_holds`` since 2026-12, which reads
        # the person's approvers).
        agent_path = (called_names(inspect.getsource(hitl.standing_approval))
                      | called_names(inspect.getsource(hitl.yolo_holds)))
        # `check` and every SafetyMiddleware method it reaches: the standing
        # grants are read in `_allowed_without_asking`, run in a thread by
        # `_precheck` (Swarm audit SW-S12 moved the settings reads off the
        # loop), so `check`'s own body no longer names them.
        swarm_path: set[str] = set()
        todo, seen = ["check"], set()
        while todo:
            name = todo.pop()
            if name in seen or not callable(getattr(safety.SafetyMiddleware, name, None)):
                continue
            seen.add(name)
            import textwrap

            source = textwrap.dedent(inspect.getsource(getattr(safety.SafetyMiddleware, name)))
            calls = called_names(source)
            # A method handed to a thread (`to_thread(self._precheck, ...)`)
            # is reached too.
            handed = {n.attr for n in ast.walk(ast.parse(source.lstrip()))
                      if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                      and n.value.id == "self"}
            swarm_path |= calls
            todo.extend(calls | handed)
        assert "_allowed_without_asking" in seen, "the walk reaches the grant reader"
        # Since 2026-12 the swarm gate asks the agent path's own answer
        # (it read the window and the grants itself, without the approvers):
        # it then consults every grant that answer does.
        if "standing_approval" in swarm_path:
            swarm_path |= agent_path

        standing = {"is_yolo_active", "has_task_grant", "has_tool_grant"}
        assert standing <= agent_path, "the agent path's reader moved: re-point this test"
        missing = (standing & agent_path) - swarm_path
        assert not missing, (
            "the MCP/swarm gate ignores standing approvals the agent gate "
            f"honours: {sorted(missing)} — an approval given in one surface "
            "will be re-asked and auto-rejected in another"
        )


class TestAToolGrantSuppressesTheSecondAsk:
    """The behaviour, not just the call graph."""

    @pytest.fixture
    def thread(self, tmp_path, monkeypatch):
        from kazma_core.config_store import ConfigStore, set_config_store

        store = ConfigStore(
            db_path=str(tmp_path / "grants.db"),
            yaml_path=str(tmp_path / "none.yaml"),
        )
        try:
            set_config_store(store)
        except Exception:  # pragma: no cover - older signature
            import kazma_core.config_store as cs_mod

            monkeypatch.setattr(cs_mod, "_store", store, raising=False)
        return "thread-under-test"

    def test_granting_a_tool_makes_has_tool_grant_true(self, thread):
        from kazma_core.safety.hitl_grants import grant_tool, has_tool_grant

        tool = "mcp__filesystem__get_file_info"
        assert has_tool_grant(thread, tool) is False
        grant_tool(thread, tool, actor="web:admin")
        assert has_tool_grant(thread, tool) is True

    def test_the_swarm_gate_reads_that_grant(self, thread):
        """The answer the gate actually calls (``standing_approval``, since
        2026-12) -- so the grant and the check cannot drift apart through a
        rename."""
        from kazma_core.safety.hitl import standing_approval
        from kazma_core.safety.hitl_grants import grant_tool
        from kazma_core.safety.unasked import BY_TOOL_GRANT

        tool = "mcp__filesystem__get_file_info"
        assert standing_approval(thread, tool) is None
        grant_tool(thread, tool, actor="web:admin")
        assert standing_approval(thread, tool) == BY_TOOL_GRANT

    def test_a_grant_is_scoped_to_its_thread(self, thread):
        """It must not leak: approving a tool in one conversation cannot
        pre-approve it in another."""
        from kazma_core.safety.hitl import standing_approval
        from kazma_core.safety.hitl_grants import grant_tool

        tool = "mcp__filesystem__get_file_info"
        grant_tool(thread, tool, actor="web:admin")
        assert standing_approval("a-different-thread", tool) is None

    def test_a_grant_is_scoped_to_its_tool(self, thread):
        from kazma_core.safety.hitl import standing_approval
        from kazma_core.safety.hitl_grants import grant_tool

        grant_tool(thread, "mcp__filesystem__get_file_info", actor="web:admin")
        assert standing_approval(thread, "mcp__filesystem__write_file") is None
