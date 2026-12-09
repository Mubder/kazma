"""Turn budgets: Settings baseline, no wave raise from a preset."""

from __future__ import annotations

from kazma_core.agent.long_task import resolve_turn_budgets


def test_a_task_budget_sets_the_hop_count_and_a_preset_does_not_lower_settings() -> None:
    """The runtime hop count is max_steps * 3 + 20, at least 100.

    Live 2026-11-15: turning a budget on must not lower Settings
    ``agent.max_iterations``. The baseline hop count is that setting's
    own formula, not the task budget.
    """
    from kazma_core.agent.task_runtime_config import (
        baseline_recursion_limit,
        get_task_budget,
        task_recursion_limit,
    )

    steps = int(get_task_budget("long")["max_steps"])
    assert task_recursion_limit(preset="long") == max(100, steps * 3 + 20)
    assert task_recursion_limit(preset="mission") == task_recursion_limit(preset="long")
    assert task_recursion_limit(max_steps=10) == 100
    assert baseline_recursion_limit(100) == 500
    assert baseline_recursion_limit(15) == 100
    # A long preset's hop count is not what a non-task turn uses.
    assert baseline_recursion_limit(15) != task_recursion_limit(preset="long")


def test_the_router_does_not_extend_a_mission_wave() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    builder = (root / "kazma-core/kazma_core/agent/graph_builder.py").read_text(encoding="utf-8")
    supervisor = (root / "kazma-core/kazma_core/agent/graph_supervisor.py").read_text(encoding="utf-8")
    assert "is_mission_mode" not in builder
    assert "is_mission_mode" not in supervisor


def test_long_on_never_lowers_the_installs_baseline() -> None:
    """Live 2026-11-15: Settings was 100 tool rounds and ``/long on`` set 40.

    A preset does not change the turn's tool rounds, down or up. The hop
    count is the preset's when that is higher than Settings' own count.
    Negative control: a chat left on Standard is not given Long's hops,
    and a high Settings count is not lowered.
    """
    from kazma_core.agent.task_preset import clear_chat_preset, set_chat_preset
    from kazma_core.agent.task_runtime_config import (
        baseline_recursion_limit,
        task_recursion_limit,
    )
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    prev = cs.get("agent.max_iterations")
    tid = "long-never-lowers"
    other = "long-never-lowers-other"
    try:
        cs.set("agent.max_iterations", 100, category="agent")
        set_chat_preset(tid, "long", actor="t")
        assert resolve_turn_budgets(tid)["max_iterations"] == 100
        assert resolve_turn_budgets(other)["max_iterations"] == 100
        assert resolve_turn_budgets(other)["recursion_limit"] == baseline_recursion_limit(100)
        cs.set("agent.max_iterations", 15, category="agent")
        assert resolve_turn_budgets(tid)["max_iterations"] == 15
        assert resolve_turn_budgets(tid)["recursion_limit"] == task_recursion_limit(preset="long")
        assert resolve_turn_budgets(other)["recursion_limit"] == max(
            baseline_recursion_limit(15),
            task_recursion_limit(preset="standard"),
        )
    finally:
        clear_chat_preset(tid, actor="t")
        if prev is None:
            try:
                cs.delete("agent.max_iterations")
            except Exception:
                pass
        else:
            cs.set("agent.max_iterations", prev, category="agent")


def test_baseline_research_settings_raise_recursion() -> None:
    """Even without /long on, high max_iterations must raise recursion_limit."""
    from kazma_core.agent.task_runtime_config import baseline_recursion_limit
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    prev = cs.get("agent.max_iterations")
    try:
        cs.set("agent.max_iterations", 40, category="agent")
        tid = "no-long-task-thread-xyz"
        budgets = resolve_turn_budgets(tid)
        assert budgets["max_iterations"] == 40
        assert budgets["recursion_limit"] == baseline_recursion_limit(40)
        assert budgets["recursion_limit"] == 220
        assert budgets["mission_hard_rounds"] == 0
        assert budgets["mode"] == "budget"
    finally:
        if prev is None:
            try:
                cs.delete("agent.max_iterations")
            except Exception:
                pass
        else:
            cs.set("agent.max_iterations", prev, category="agent")
