"""Capacity slash commands: /long, /long yolo, /unrestricted — independent knobs."""

from __future__ import annotations

from kazma_core.agent.capacity_commands import (
    apply_capacity_command,
    is_capacity_command,
    snapshot_capacity,
)
from kazma_core.agent.long_task import resolve_turn_budgets
from kazma_core.agent.task_preset import chat_preset, clear_chat_preset
from kazma_core.safety.yolo import disable_yolo, is_yolo_active


def _tid(name: str) -> str:
    return f"cap-{name}"


def setup_function() -> None:
    for name in ("combo", "long-only", "consume", "off-both", "help"):
        clear_chat_preset(_tid(name), actor="test")
        disable_yolo(_tid(name), actor="test")


def test_is_capacity_command_requires_slash_on_web() -> None:
    assert is_capacity_command("/long yolo", require_slash=True) is True
    assert is_capacity_command("/unrestricted", require_slash=True) is True
    assert is_capacity_command("long on", require_slash=True) is False
    assert is_capacity_command("long on", require_slash=False) is True
    assert is_capacity_command("hello long", require_slash=False) is False


def test_long_does_not_enable_yolo() -> None:
    tid = _tid("long-only")
    r = apply_capacity_command(tid, "/long on", actor="t")
    assert r.handled is True
    assert r.long_active is True
    assert r.yolo_active is False
    assert is_yolo_active(tid) is False
    clear_chat_preset(tid, actor="t")


def test_long_yolo_enables_both() -> None:
    tid = _tid("combo")
    r = apply_capacity_command(tid, "/long yolo", actor="t")
    assert r.handled is True
    assert r.long_active is True
    assert r.yolo_active is True
    assert "YOLO" in r.reply
    snap = snapshot_capacity(tid)
    assert snap["long_active"] is True
    assert snap["yolo_active"] is True
    assert snap["max_iterations"] >= 15
    disable_yolo(tid, actor="t")
    clear_chat_preset(tid, actor="t")


def test_unrestricted_chooses_the_unrestricted_preset() -> None:
    """Stage 6: /unrestricted picks the Unrestricted task preset and YOLO.

    It does not raise the turn's tool-round budget. The negative control is
    another chat, which stays on Standard.
    """
    tid = _tid("combo")
    r = apply_capacity_command(tid, "/unrestricted", actor="t")
    assert r.handled is True
    assert r.long_active is True
    assert r.yolo_active is True
    assert chat_preset(tid) == "unrestricted"
    assert chat_preset(_tid("long-only")) == "standard"
    budgets = resolve_turn_budgets(tid)
    assert budgets["mode"] == "budget"
    assert budgets["max_iterations"] < 100
    disable_yolo(tid, actor="t")
    clear_chat_preset(tid, actor="t")


def test_yolo_off_does_not_kill_budget() -> None:
    tid = _tid("combo")
    apply_capacity_command(tid, "/long yolo", actor="t")
    disable_yolo(tid, actor="t")
    assert chat_preset(tid) == "long"
    assert is_yolo_active(tid) is False
    clear_chat_preset(tid, actor="t")


def test_long_off_does_not_clear_yolo() -> None:
    tid = _tid("combo")
    apply_capacity_command(tid, "/long yolo", actor="t")
    apply_capacity_command(tid, "/long off", actor="t")
    assert chat_preset(tid) == "standard"
    assert is_yolo_active(tid) is True
    disable_yolo(tid, actor="t")


def test_unrestricted_off_clears_both() -> None:
    tid = _tid("off-both")
    apply_capacity_command(tid, "/unrestricted", actor="t")
    r = apply_capacity_command(tid, "/unrestricted off", actor="t")
    assert r.handled is True
    assert chat_preset(tid) == "standard"
    assert is_yolo_active(tid) is False


def test_an_old_long_record_does_not_raise_the_turn_rounds() -> None:
    """An old enabled payload (iterations, mission, turn count) does not raise the turn.

    Negative control: the baseline with no thread is the same number.
    """
    from kazma_core.agent.task_preset import _record_key
    from kazma_core.config_store import get_config_store

    tid = _tid("consume")
    get_config_store().set(
        _record_key(tid),
        {
            "enabled": True,
            "preset": "research",
            "mode": "mission",
            "max_iterations": 40,
            "remaining_turns": 1,
        },
        category="agent",
    )
    assert resolve_turn_budgets(tid)["max_iterations"] == resolve_turn_budgets(None)["max_iterations"]
    assert resolve_turn_budgets(tid)["mode"] == "budget"
    assert resolve_turn_budgets(tid)["mission_hard_rounds"] == 0
    clear_chat_preset(tid, actor="t")


def test_unknown_sub_returns_help() -> None:
    tid = _tid("help")
    r = apply_capacity_command(tid, "/long bananas", actor="t")
    assert r.handled is True
    assert "Usage" in r.reply
    assert r.rewrite_user_text is None
    clear_chat_preset(tid, actor="t")


def test_long_mission_with_pasted_body_falls_through() -> None:
    """A battery paste starting `/long mission` must still reach the graph."""
    tid = _tid("combo")
    body = "You are running Part A of the Kazma full-system battery."
    r = apply_capacity_command(tid, "/long mission\n\n" + body, actor="t")
    assert r.handled is True
    assert r.long_active is True
    assert r.rewrite_user_text == body
    clear_chat_preset(tid, actor="t")


def test_long_mission_alone_has_no_rewrite() -> None:
    tid = _tid("long-only")
    r = apply_capacity_command(tid, "/long mission", actor="t")
    assert r.handled is True
    assert r.long_active is True
    assert r.rewrite_user_text is None
    clear_chat_preset(tid, actor="t")


def test_capacity_offers_only_grants_this_person_can_start(monkeypatch) -> None:
    """A draft and a saved chat must agree even when the install permits YOLO."""
    from kazma_core.agent.capacity_commands import draft_capacity
    from kazma_core.spaces import approvals, features, identity, scope

    monkeypatch.setenv("KAZMA_ALLOW_YOLO", "1")
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(scope, "current_scope", lambda: scope.Scope(space_id="test", asker="reader"))
    monkeypatch.setattr(scope, "bound_asker", lambda: "reader")
    monkeypatch.setattr(identity, "owns_space", lambda *_: False)
    monkeypatch.setattr(approvals, "standing_grant_refusal", lambda person=None: None)

    monkeypatch.setattr(features, "feature_refusal", lambda key: "off" if key == "images_voice" else None)
    assert not draft_capacity()["voice_allowed"]
    monkeypatch.setattr(features, "feature_refusal", lambda key: None)
    assert snapshot_capacity(_tid("voice"))["voice_allowed"]

    def check(yolo, unrestricted):
        for snapshot in (draft_capacity(), snapshot_capacity(_tid("grant"))):
            assert snapshot["yolo_allowed"] is yolo
            assert snapshot["unrestricted_allowed"] is unrestricted

    monkeypatch.setenv("KAZMA_PLAN_MODE", "0")
    assert not draft_capacity()["plan_allowed"]
    monkeypatch.setenv("KAZMA_PLAN_MODE", "1")
    assert draft_capacity()["plan_allowed"]
    check(True, False)
    monkeypatch.setattr(identity, "owns_space", lambda *_: True)
    check(True, True)
    monkeypatch.setenv("KAZMA_ALLOW_YOLO", "0")
    check(False, False)
    monkeypatch.setenv("KAZMA_ALLOW_YOLO", "1")
    for reason in ("approvers_decide", "identity_unavailable"):
        monkeypatch.setattr(approvals, "standing_grant_refusal", lambda person=None, why=reason: why)
        check(False, False)


def test_only_the_command_line_selects_options():
    from kazma_core.agent.capacity_commands import _split_command_and_body

    for task in ("Review invoices", "mission report", "off site meeting", "راجع التقارير", "٣ تقارير"):
        for command in ("/long", "/long yolo", "/mission", "/unrestricted"):
            assert _split_command_and_body(command + "\n\n" + task) == (command, task)
