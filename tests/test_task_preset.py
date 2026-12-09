"""Stage 6: /long, mission and /unrestricted choose a task preset.

The record holds preset, actor and since. It does not raise the turn's
tool rounds. English and Arabic status name the preset and the budget
numbers. A second chat is the negative control.
"""

from __future__ import annotations

from kazma_core.agent.capacity_commands import apply_capacity_command
from kazma_core.agent.long_task import resolve_turn_budgets
from kazma_core.agent.task_preset import _preset_record, chat_preset, clear_chat_preset, preset_status_reply
from kazma_core.agent.task_runtime_config import get_task_budget
from kazma_core.safety.yolo import disable_yolo


def _tid(name: str) -> str:
    return f"preset-{name}"


def setup_function() -> None:
    for name in ("a", "b", "research", "deep", "chat", "custom", "unified", "off", "current"):
        clear_chat_preset(_tid(name), actor="test")
        disable_yolo(_tid(name), actor="test")


def test_long_stores_only_the_preset() -> None:
    tid = _tid("a")
    apply_capacity_command(tid, "/long on", actor="nour")
    raw = _preset_record(tid)
    assert raw is not None
    assert set(raw) == {"preset", "actor", "since"}
    assert raw["preset"] == "long"
    assert raw["actor"] == "nour"
    assert chat_preset(tid) == "long"
    assert chat_preset(_tid("b")) == "standard"
    assert resolve_turn_budgets(tid)["mode"] == "budget"
    clear_chat_preset(tid, actor="t")


def test_mission_is_long_and_off_is_standard() -> None:
    tid = _tid("a")
    apply_capacity_command(tid, "/mission", actor="nour")
    assert chat_preset(tid) == "long"
    apply_capacity_command(tid, "/long off", actor="nour")
    assert chat_preset(tid) == "standard"
    assert _preset_record(tid) is None


def test_an_old_record_maps_to_long_and_unified_maps_to_unrestricted() -> None:
    """A stored record from the old command is not read as Standard.

    research, deep, chat and custom, while enabled, are Long. unified is
    Unrestricted. A disabled old preset stays Standard. Other old fields
    do not change the preset. Negative control: a current long record stays
    long, and a second chat stays Standard.
    """
    from kazma_core.agent.task_preset import _record_key
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    shapes = {
        "research": {"enabled": True, "preset": "research", "mode": "mission", "max_iterations": 40},
        "deep": {"enabled": True, "preset": "deep", "remaining_turns": 3},
        "chat": {"preset": "chat", "actor": "old"},
        "custom": {"enabled": "yes", "preset": "custom"},
    }
    try:
        for name, payload in shapes.items():
            tid = _tid(name)
            store.set(_record_key(tid), payload, category="agent")
            assert chat_preset(tid) == "long", name
            assert chat_preset(_tid("b")) == "standard"
        unified = _tid("unified")
        store.set(
            _record_key(unified),
            {"preset": "mission", "unified": True, "expires_at": 1, "max_iterations": 400},
            category="agent",
        )
        assert chat_preset(unified) == "unrestricted"
        off = _tid("off")
        store.set(_record_key(off), {"enabled": False, "preset": "research"}, category="agent")
        assert chat_preset(off) == "standard"
        current = _tid("current")
        store.set(_record_key(current), {"preset": "long", "actor": "n", "since": 1}, category="agent")
        assert chat_preset(current) == "long"
    finally:
        for name in (*shapes, "unified", "off", "current"):
            clear_chat_preset(_tid(name), actor="t")


def test_status_names_the_budget_in_english_and_arabic() -> None:
    tid = _tid("a")
    apply_capacity_command(tid, "/long", actor="nour")
    budget = get_task_budget("long")
    english = preset_status_reply(tid, "what is the budget")
    arabic = preset_status_reply(tid, "ما الميزانية")
    assert "Long" in english
    assert f"Steps: {budget['max_steps']}." in english
    assert str(budget["max_tokens"]) in english
    assert "مطوّل" in arabic
    assert f"الخطوات: {budget['max_steps']}." in arabic
    assert english != arabic
    # Negative control: the step count is Long's, not Standard's.
    assert f"Steps: {get_task_budget('standard')['max_steps']}." not in english
    clear_chat_preset(tid, actor="t")
