from __future__ import annotations

from kazma_core.agent.tool_registry import LocalToolRegistry
from kazma_core.safety.hitl import TOOL_TIERS
from kazma_core.safety.side_effects import _PROF


def test_historical_names_are_classified_but_inert():
    registry = LocalToolRegistry()
    for name in ("code_exec", "run_tests", "git_push_pull"):
        assert TOOL_TIERS[name] == "danger"
        assert name in _PROF
        assert registry.get_tool(name) is None

    # Control against a registry that failed to load its built-ins.
    for name in ("python_exec", "run_unit_tests"):
        assert registry.get_tool(name) is not None
