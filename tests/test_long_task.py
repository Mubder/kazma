"""Long-task mode: budgets, enable/disable, independence from YOLO."""

from __future__ import annotations

from kazma_core.agent.long_task import (
    PRESETS,
    _is_long_task_active,
    clamp_iterations,
    derive_recursion_limit,
    disable_long_task,
    enable_long_task,
    format_status_message,
    resolve_turn_budgets,
)


def test_derive_recursion_aligns_with_research() -> None:
    # Research 40 must not be capped at 100 steps
    r = derive_recursion_limit(40)
    assert r >= 200
    assert r <= 500
    assert derive_recursion_limit(15) >= 100
    assert derive_recursion_limit(30) > derive_recursion_limit(15)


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


def test_clamp_iterations() -> None:
    assert clamp_iterations(3) == 5
    assert clamp_iterations(200) == 100
    assert clamp_iterations("40") == 40
    assert clamp_iterations("x") == 15


def test_enable_disable_thread(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    # Fresh module path — use enable on a fake thread
    tid = "test-thread-long-1"
    disable_long_task(tid)
    assert _is_long_task_active(tid) is False

    st = enable_long_task(tid, actor="tester", preset="research")
    assert st["active"] is True
    assert st["max_iterations"] == PRESETS["research"]
    assert st["recursion_limit"] >= 200
    assert _is_long_task_active(tid) is True

    budgets = resolve_turn_budgets(tid)
    # The record does not raise this turn's tool rounds.
    assert budgets["max_iterations"] == resolve_turn_budgets(None)["max_iterations"]
    assert budgets["mode"] == "budget"

    disable_long_task(tid, actor="tester")
    assert _is_long_task_active(tid) is False
    base = resolve_turn_budgets(tid)
    # Without long-task, still derives from baseline max_iterations
    assert base["recursion_limit"] == derive_recursion_limit(base["max_iterations"])


def test_custom_iterations() -> None:
    tid = "test-thread-long-custom"
    disable_long_task(tid)
    st = enable_long_task(tid, actor="t", max_iterations=50)
    assert st["max_iterations"] == 50
    assert st["preset"] == "custom"
    assert st["recursion_limit"] == derive_recursion_limit(50)
    disable_long_task(tid)


def test_format_status_message() -> None:
    tid = "test-thread-long-msg"
    disable_long_task(tid)
    off = format_status_message(tid)
    assert "OFF" in off or "off" in off.lower() or "OFF" in off
    enable_long_task(tid, actor="t", preset="deep")
    on = format_status_message(tid)
    assert "ON" in on
    assert "30" in on
    disable_long_task(tid)


def test_mission_mode_hard_wall_not_soft_40() -> None:
    """Mission must raise max_iterations + recursion past Research budget."""
    from kazma_core.agent.long_task import (
        is_mission_mode,
        mission_hard_rounds,
        mission_recursion_limit,
    )

    tid = "test-thread-mission-1"
    disable_long_task(tid)
    st = enable_long_task(tid, actor="tester", mode="mission")
    assert st["active"] is True
    assert st["mode"] == "mission"
    assert is_mission_mode(tid) is True
    # Real wall — not Research soft 40
    assert st["max_iterations"] >= mission_hard_rounds()
    assert st["max_iterations"] >= 100  # must beat budget clamp
    assert st["recursion_limit"] >= 500
    assert st["recursion_limit"] >= mission_recursion_limit() // 2
    budgets = resolve_turn_budgets(tid)
    assert budgets["mode"] == "budget"
    assert budgets["max_iterations"] != st["max_iterations"]
    msg = format_status_message(tid)
    assert "MISSION" in msg or "mission" in msg.lower()
    disable_long_task(tid)
    assert is_mission_mode(tid) is False


def test_mission_preset_alias() -> None:
    tid = "test-thread-mission-alias"
    disable_long_task(tid)
    st = enable_long_task(tid, actor="t", preset="mission")
    assert st["mode"] == "mission"
    assert st["max_iterations"] >= 100
    disable_long_task(tid)


def test_detect_tool_loop() -> None:
    # `tool_call_signature` was removed as dead code (wave-1-7 audit);
    # `normalized_tool_signature` is the surviving one. This test only needs a
    # stable signature string to repeat, so the swap changes nothing it checks.
    from kazma_core.agent.long_task import detect_tool_loop, normalized_tool_signature

    sig = normalized_tool_signature("shell_exec", {"command": "ls"})
    hist = [sig, sig, sig]
    assert detect_tool_loop(hist) == sig
    assert detect_tool_loop([sig, sig]) is None


def test_baseline_research_settings_raise_recursion(monkeypatch) -> None:
    """Even without /long on, high max_iterations must raise recursion_limit."""
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    prev = cs.get("agent.max_iterations")
    try:
        cs.set("agent.max_iterations", 40, category="agent")
        # Ensure no thread long-task
        tid = "no-long-task-thread-xyz"
        disable_long_task(tid)
        b = resolve_turn_budgets(tid)
        assert b["max_iterations"] == 40
        assert b["recursion_limit"] >= 200
    finally:
        if prev is None:
            try:
                cs.delete("agent.max_iterations")
            except Exception:
                pass
        else:
            cs.set("agent.max_iterations", prev, category="agent")


def _with_baseline(monkeypatch, rounds: int) -> None:
    from kazma_core.agent import long_task

    monkeypatch.setattr(long_task, "_baseline_iterations", lambda: rounds)


def test_long_on_never_lowers_the_installs_baseline(monkeypatch) -> None:
    """Live 2026-11-15: the Settings baseline was 100 tool rounds and
    "/long on" set the research preset's 40 -- turning long mode on cut the
    chat's budget. A budget preset only ever raises it."""
    _with_baseline(monkeypatch, 100)
    tid = "long-never-lowers"
    try:
        st = enable_long_task(tid, actor="t")
        assert st["max_iterations"] == 100
        assert resolve_turn_budgets(tid)["max_iterations"] == 100
    finally:
        disable_long_task(tid)


def test_long_on_still_raises_a_low_baseline(monkeypatch) -> None:
    _with_baseline(monkeypatch, 15)
    tid = "long-raises"
    try:
        assert enable_long_task(tid, actor="t")["max_iterations"] == PRESETS["research"]
    finally:
        disable_long_task(tid)


def test_an_explicit_number_is_kept(monkeypatch) -> None:
    _with_baseline(monkeypatch, 100)
    tid = "long-explicit"
    try:
        assert enable_long_task(tid, actor="t", max_iterations=30)["max_iterations"] == 30
    finally:
        disable_long_task(tid)
