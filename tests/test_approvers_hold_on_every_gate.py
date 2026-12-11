"""A standing approval holds only as the approvers say, on every gate (2026-12).

``hitl.standing_approval`` read a person's approvers (N4): a YOLO window,
task grant or tool grant the person made BEFORE the admin sent their cards
to approvers stops holding. Two of the three gates did not ask it:

* the chat graph's live config turned its gate off on the YOLO window alone
  (``get_hitl_config``), and its re-check before a card approved on it;
* the swarm bus (MCP servers, swarm workers) read YOLO and both grants
  itself;
* the commitment gate's mode read the window too.

So her own window kept skipping her cards there. ``hitl.yolo_holds`` is now
the one answer for a window and ``standing_approval`` for every standing
approval; each gate asks them. Reem and Omar share a space
(``tests/test_approvals_reach_the_asker.py``'s world); each case has the
approvers removed as its control. The gate reads every function that reads
a window or a grant raw.
"""

from __future__ import annotations

import ast
import asyncio
import secrets
from pathlib import Path
from typing import Any

import pytest
from kazma_core.spaces.scope import bind_scope

from tests.test_approvals_reach_the_asker import team  # noqa: F401 -- the shared fixture
from tests.test_approvals_review_fixes import _set_approvers

pytestmark = pytest.mark.real_features

REPO = Path(__file__).resolve().parents[1]


def _her_own(team: Any, kind: str) -> str:
    """Reem's own standing approval on a new chat, made while she has no
    approvers. Returns the thread."""
    from kazma_core.safety.hitl_grants import grant_tool
    from kazma_core.safety.task_grants import grant_task
    from kazma_core.safety.yolo import enable_yolo

    thread = f"t{secrets.token_hex(6)}"
    with bind_scope(team.space, team.accounts["reem"]):
        if kind == "yolo":
            enable_yolo(thread, actor="reem", force=True)
        elif kind == "task":
            grant_task(thread, actor="reem")
        else:
            grant_tool(thread, "file_write", actor="reem")
    return thread


def _clear(team: Any, thread: str) -> None:
    from kazma_core.safety.hitl_grants import clear_grants
    from kazma_core.safety.task_grants import clear_task_grant
    from kazma_core.safety.yolo import disable_yolo

    with bind_scope(team.space, team.accounts["reem"]):
        disable_yolo(thread, actor="test")
        clear_task_grant(thread)
        clear_grants(thread, actor="test")


class _Thread:
    """The thread a gate reads (``hitl.get_current_thread_id``)."""

    def __init__(self, thread: str):
        self.thread = thread

    def __enter__(self) -> None:
        from kazma_core.safety.hitl import set_current_thread_id

        self.token = set_current_thread_id(self.thread)

    def __exit__(self, *_exc: Any) -> None:
        from kazma_core.safety.hitl import reset_current_thread_id

        reset_current_thread_id(self.token)


def _with_approvers(team: Any, read: Any) -> tuple[Any, Any]:
    """*read*() for Reem with Omar as her approver, then with none."""
    _set_approvers(team.accounts["reem"], [team.accounts["omar"]])
    try:
        with bind_scope(team.space, team.accounts["reem"]):
            held = read()
    finally:
        _set_approvers(team.accounts["reem"], [])
    with bind_scope(team.space, team.accounts["reem"]):
        free = read()
    return held, free


# ── each gate ────────────────────────────────────────────────────────────


def test_the_chat_graphs_config_keeps_her_gate_on(team) -> None:
    from kazma_core.safety.hitl import get_hitl_config

    thread = _her_own(team, "yolo")
    try:
        def read() -> tuple[bool, bool]:
            with _Thread(thread):
                cfg = get_hitl_config({})
            return cfg["enabled"], cfg["yolo"]

        held, free = _with_approvers(team, read)
        assert held == (True, False), "her own window does not turn her gate off"
        assert free == (False, True), "control: with no approvers it does"
    finally:
        _clear(team, thread)


def test_the_graphs_re_check_reads_the_approvers(team) -> None:
    from kazma_core.safety.hitl import yolo_holds

    thread = _her_own(team, "yolo")
    try:
        held, free = _with_approvers(team, lambda: yolo_holds(thread))
        assert held is False and free is True
    finally:
        _clear(team, thread)


@pytest.mark.parametrize("kind", ["yolo", "task", "tool"])
def test_the_swarm_bus_asks_her(team, kind: str) -> None:
    from kazma_core.swarm.safety import SafetyMiddleware

    thread = _her_own(team, kind)
    try:
        held, free = _with_approvers(team, lambda: SafetyMiddleware()._allowed_without_asking(
            "file_write", "{}", "task-1", thread, False))
        assert held is False, f"her own {kind} does not skip the bus's card"
        assert free is True, "control: with no approvers it does"
    finally:
        _clear(team, thread)


def test_the_commitment_gates_mode_reads_the_approvers(team) -> None:
    from kazma_core.safety.commitment.authorize import _effective_mode

    thread = _her_own(team, "yolo")
    try:
        held, free = _with_approvers(team, lambda: _effective_mode({"mode": "balanced"}, thread))
        assert (held, free) == ("balanced", "yolo")
    finally:
        _clear(team, thread)


def test_a_real_turn_asks_her_though_her_window_is_open(team, monkeypatch) -> None:
    """The chat graph end to end: her own window, approvers set -> a card,
    and the call does not run."""
    from tests.test_answered_card_decides_its_calls import _graph, _Script, _turn

    from kazma_core.config_store import get_config_store
    from kazma_core.safety import hitl

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setitem(hitl.TOOL_TIERS, "wipe_probe", "danger")
    monkeypatch.setitem(hitl.TOOL_TIERS, "send_probe", "danger")
    get_config_store().set("safety.hitl_enabled", True, category="safety")
    thread = _her_own(team, "yolo")
    ran: list[str] = []
    _set_approvers(team.accounts["reem"], [team.accounts["omar"]])
    try:
        graph = _graph(_Script([[("wipe_probe", {"path": "~/cache"})]]), ran)
        with bind_scope(team.space, team.accounts["reem"]):
            snap = asyncio.run(_turn(graph, thread))
        cards = [i.value for t in (snap.tasks or ()) for i in (getattr(t, "interrupts", None) or ())]
        assert [c.get("tool") for c in cards] == ["wipe_probe"], "her turn paused at its card"
        assert ran == [], "the call waits for an approver"
    finally:
        _set_approvers(team.accounts["reem"], [])
        _clear(team, thread)
        get_config_store().delete("safety.hitl_enabled")


# ── gate: every reader of a window or a grant asks the one answer ────────

#: Raw reads of a standing approval.
RAW = {"is_yolo_active", "has_task_grant", "has_tool_grant"}

#: The answers that read the approvers.
ANSWERS = {"safety/hitl.py:yolo_holds", "safety/hitl.py:standing_approval"}

#: Raw readers that let no call skip a card, with why.
DECLARED = {
    "agent/capacity_commands.py:_flags": "shows the chat's YOLO state on the page",
    "safety/hitl_grants.py:list_grants": "lists the grants for /yolo status and the page",
}


def _raw_readers(sources: dict[str, str]) -> set[str]:
    found: set[str] = set()
    for name, text in sources.items():
        for fn in ast.walk(ast.parse(text)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name in RAW:
                continue
            used = set()
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    used.add(getattr(node.func, "attr", getattr(node.func, "id", "")))
                elif isinstance(node, ast.Name) and node.id in RAW:
                    used.add(node.id)  # handed to a thread
            if used & RAW:
                found.add(f"{name}:{fn.name}")
    return found


def _product_sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in REPO.glob("kazma-*/kazma_*"):
        for path in root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(r in text for r in RAW):
                out[path.relative_to(root).as_posix()] = text
    return out


def test_every_raw_reader_is_the_one_answer_or_declared() -> None:
    readers = _raw_readers(_product_sources())
    assert ANSWERS <= readers, "the answers moved: re-point this gate"
    assert sorted(readers - ANSWERS - set(DECLARED)) == []
    assert sorted(set(DECLARED) - readers) == [], "a stale declaration"


def test_control_a_gate_that_reads_the_window_itself_is_caught() -> None:
    planted = {"swarm/safety.py": (
        "def _allowed(tid):\n"
        "    from kazma_core.safety.yolo import is_yolo_active\n"
        "    return is_yolo_active(tid)\n"
        "def _later(tid):\n"
        "    return asyncio.to_thread(has_task_grant, tid)\n")}
    assert _raw_readers(planted) == {"swarm/safety.py:_allowed", "swarm/safety.py:_later"}


def test_with_spaces_off_a_window_holds_as_before(monkeypatch) -> None:
    from kazma_core.safety.hitl import yolo_holds
    from kazma_core.safety.yolo import disable_yolo, enable_yolo
    from kazma_core.spaces import scope

    monkeypatch.setattr(scope, "_enforced", False)
    thread = f"t{secrets.token_hex(6)}"
    enable_yolo(thread, actor="web:owner", force=True)
    try:
        assert yolo_holds(thread) is True
    finally:
        disable_yolo(thread, actor="test")
    assert yolo_holds(thread) is False
