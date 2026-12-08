"""The Read-only switch pins the lock without a question, and Arabic does too.

"review only, don't change anything" locks a turn in both languages. The
same thing-scoped exemption as English: a change that names what is outside
does not lock the whole turn.
"""

from __future__ import annotations

from kazma_core.agent.task_check import _read_only_question_due
from kazma_core.agent.task_ledger import LedgerStep, TaskLedger
from kazma_core.agent.turn_input import parse_hard_constraints, pin_read_only
from tests._growth import stays_linear


def test_arabic_review_only_locks_the_turn() -> None:
    locked = parse_hard_constraints("مراجعة فقط، لا تغيّر أي شيء")
    assert "read_only" in locked
    plain = parse_hard_constraints("لا تغيّر شيئاً")
    assert "read_only" in plain


def test_arabic_change_outside_does_not_lock() -> None:
    """Negative control: the exemption, same as "don't change anything outside"."""
    assert "read_only" not in parse_hard_constraints("لا تغيّر أي شيء خارج هذا المجلد")
    assert "read_only" not in parse_hard_constraints("don't change anything outside this folder")
    assert "read_only" in parse_hard_constraints("don't change anything")


def test_the_switch_pins_the_lock_and_does_not_ask() -> None:
    state: dict = {"hard_constraints": []}
    pin_read_only(state)
    assert state["read_only_pinned"] is True
    assert "read_only" in state["hard_constraints"]
    ledger = TaskLedger(
        thread_id="t",
        steps=[LedgerStep(text="Write the file", status="pending", id="s1", kind="write")],
    )
    assert _read_only_question_due(state, ledger) is False
    # The phrase lock, with no switch, still asks.
    asked = {"hard_constraints": ["read_only"]}
    assert _read_only_question_due(asked, ledger) is True


def test_the_audit_pattern_stays_linear() -> None:
    from kazma_core.agent.turn_input import _AUDIT_ONLY_RE

    assert stays_linear(
        lambda text: _AUDIT_ONLY_RE.search(text),
        lambda n: "لا تغير " * n,
        80,
        4,
    )


def test_a_read_only_turn_keeps_the_plan_tool_and_drops_writes() -> None:
    """Spec section 13: under the read-only lock the model gets the read tools
    plus ``task_plan``. Its "write" tier made the strict allowlist drop it, so
    a read-only long task never started (live burn-in, 2026-12-08). The
    control: a real write stays out."""
    from kazma_core.agent.turn_input import filter_tools_for_constraints

    def _tool(name: str) -> dict:
        return {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}

    locked = parse_hard_constraints("Read only: change nothing.")
    assert "read_only" in locked
    kept = filter_tools_for_constraints(
        [_tool("task_plan"), _tool("file_write"), _tool("web_search")], locked
    )
    names = [t["function"]["name"] for t in kept]
    assert "task_plan" in names and "web_search" in names
    assert "file_write" not in names
