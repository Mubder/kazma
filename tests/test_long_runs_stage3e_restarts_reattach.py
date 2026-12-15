"""Stage 3e: Restarts (guard reload model), EffectUncertain park, and child-run re-attach (Spec §12, §16)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import pytest


@dataclass
class _FakeSnap:
    values: dict[str, Any]
    next: tuple[str, ...] = ("supervisor",)
    tasks: tuple[Any, ...] = ()


class _FakeGraph:
    def __init__(self, snaps: dict[str, _FakeSnap]) -> None:
        self._snaps = snaps

    async def aget_state(self, cfg: dict[str, Any]) -> _FakeSnap | None:
        tid = str((cfg.get("configurable") or {}).get("thread_id") or "")
        return self._snaps.get(tid)


class _EmptyCheckpointer:
    async def alist(self, *_a: Any, **_kw: Any):
        if False:
            yield None


@pytest.mark.asyncio
async def test_restart_mid_sending_tool_parks_effect_uncertain_never_retries(tmp_path, monkeypatch):
    """Spec §12 & §16 (stage 3): a restart in the middle of a sending tool (started
    receipt in tool_effects.db) parks with effect_uncertain and NEVER re-runs it."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import effect_journal as ej
    from kazma_core.agent import task_ledger as tl
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tid = "t-restart-sending"
    led = store.get_or_create(tid)
    led.task_id = "task-rs-1"
    led.task_state = "running"
    led.goal = "Send quarterly report email"
    led.task_created_at = 100.0
    led.budget = {"preset": "standard", "max_active_s": 3600}
    led.spend = {"steps": 1, "tokens": 100, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 12.0}
    store.save(led)

    try:
        # Plant a 'started' (incomplete) receipt in tool_effects.db as left by a mid-tool reload.
        journal = ej._EffectJournal(tmp_path / "tool_effects.db")
        journal.begin("eff-send-1", "hash-1", tid, "email_send")

        resumed: list[str] = []

        async def _fake_continue(graph: Any, turn: Any, *, drive: Any = None):
            resumed.append(turn.thread_id)
            return True, "continued"

        monkeypatch.setattr(tr, "continue_turn", _fake_continue)
        tr._left.clear()
        graph = _FakeGraph({tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"})})
        count = await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert count == 0
        assert resumed == []
        assert tid in tr.cut_turns()

        parked = store.active_for(tid)
        assert parked is not None
        assert parked.task_state == "waiting"
        assert parked.waiting_on.get("kind") == "effect_uncertain"
        assert parked.waiting_on.get("tool") == "email_send"
    finally:
        tr._left.clear()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_restart_while_research_runs_reattaches_and_continues(tmp_path, monkeypatch):
    """Spec §12 & §16 (stage 4): a restart while research runs re-attaches through
    wait_for_child_run_impl, waits for research to finish, then continues the task."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.tools import research_session as rs
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(crt, "_POLL_INTERVAL_S", 0.01)
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    sess = rs.create_session("Solar storage 2026")
    rs.update_session(sess.id, status="done", stage="done", summary="LFP dominates.", sources=4)

    tid = "t-restart-research"
    led = store.get_or_create(tid)
    led.task_id = "task-rs-2"
    led.task_state = "running"
    led.goal = "Research solar storage and summarize"
    led.budget = {"preset": "standard", "max_active_s": 3600}
    led.spend = {"steps": 2, "tokens": 500, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 25.0}
    led.upsert_child_run("research", sess.id, "running", stop_gen=0)
    store.save(led)

    continued_event = asyncio.Event()
    resumed: list[str] = []

    async def _fake_continue(graph: Any, turn: Any, *, drive: Any = None):
        resumed.append(turn.thread_id)
        continued_event.set()
        return True, "continued"

    monkeypatch.setattr(tr, "continue_turn", _fake_continue)
    tr._left.clear()
    try:
        graph = _FakeGraph({tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"})})
        count = await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert count == 1
        await asyncio.wait_for(continued_event.wait(), timeout=3.0)
        assert resumed == [tid]

        cur = store.active_for(tid)
        assert cur is not None
        assert any(c.get("id") == sess.id and c.get("state") == "done" for c in cur.child_runs)
    finally:
        tr._left.clear()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_restart_respects_budget_asker_left_and_switch_off(tmp_path, monkeypatch):
    """Spec §12: exhausted active_s budget stops task; asker_left stops task;
    switch OFF skips runtime ledger scan."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    # 1. Exhausted active_s -> stopped with budget.
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    led_b = store.get_or_create("t-restart-budget")
    led_b.task_id = "task-b"
    led_b.task_state = "running"
    led_b.budget = {"preset": "standard", "max_active_s": 60}
    led_b.spend = {"steps": 1, "tokens": 10, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 61.0}
    store.save(led_b)

    # 2. Asker left space -> stopped with asker_left.
    led_l = store.get_or_create("t-restart-left")
    led_l.task_id = "task-l"
    led_l.task_state = "running"
    led_l.budget = {"preset": "standard", "max_active_s": 3600}
    store.save(led_l)

    async def _fake_whose(tid: str):
        if tid == "t-restart-left":
            return None, "The person who started this turn is no longer in its space, so it does not go on."
        return None, ""

    monkeypatch.setattr(tr, "_whose_turn_goes_on", _fake_whose)
    try:
        graph = _FakeGraph({
            "t-restart-budget": _FakeSnap(values={"messages": []}),
            "t-restart-left": _FakeSnap(values={"messages": []}),
        })
        count = await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert count == 0
        assert store.active_for("t-restart-budget").task_state == "stopped"
        assert store.active_for("t-restart-budget").stop_reason == "budget"
        assert store.active_for("t-restart-left").task_state == "stopped"
        assert store.active_for("t-restart-left").stop_reason == "asker_left"

        # 3. Switch OFF -> runtime tasks are not scanned.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        led_off = store.get_or_create("t-restart-off")
        led_off.task_id = "task-off"
        led_off.task_state = "running"
        store.save(led_off)
        count_off = await tr.resume_cut_turns(lambda: _FakeGraph({"t-restart-off": _FakeSnap(values={"messages": []})}), lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert count_off == 0
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_reattach_waits_as_the_asker_and_not_for_one_who_left(monkeypatch):
    """Takeover review (2026-12-08): the re-attach after a restart waited on
    the child run with nothing bound, so with Spaces enforced its reads saw
    nothing. It now waits as the turn's asker; an asker who left the space
    is not re-attached (the control)."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.spaces import scope as scope_mod
    from kazma_ui import turn_resume as tr
    from kazma_ui.hitl_answerers import GateWhose

    seen: list[tuple[str, str] | None] = []

    async def _fake_wait(kind: str, cid: str, *, timeout_s: float = 0.0) -> str:
        bound = scope_mod.current_scope()
        seen.append((bound.space_id, bound.asker) if bound is not None else None)
        return "done"

    monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
    monkeypatch.setattr(crt, "wait_for_child_run_impl", _fake_wait)
    turn = tr.CutTurn(thread_id="t-reattach-asker", at=0.0, next=(), platform="web", target="", user_text="x")
    child = [{"kind": "research", "id": "rs-1"}]

    async def _whose(thread_id: str):
        return GateWhose(space_id="space-b", asker="bob", tools=()), ""

    monkeypatch.setattr(tr, "_whose_turn_goes_on", _whose)
    await tr._reattach_and_continue(object(), turn, child)
    assert seen == [("space-b", "bob")]

    async def _left(thread_id: str):
        return None, "the asker left this space"

    monkeypatch.setattr(tr, "_whose_turn_goes_on", _left)
    await tr._reattach_and_continue(object(), turn, child)
    assert seen == [("space-b", "bob")], "an asker who left must not be re-attached"


@pytest.mark.asyncio
async def test_a_restart_inside_30_minutes_still_parks_a_started_send(tmp_path, monkeypatch):
    """The 3a-3f review (2026-12-08): inside 30 minutes the legacy cut-turn
    pass took the thread first (Continue offered) and the runtime pass skipped
    it, so a ``started`` receipt was never parked. The runtime pass now runs
    first and the legacy pass leaves its threads alone."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import effect_journal as ej
    from kazma_core.agent import task_ledger as tl
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    tid = "t-restart-recent"
    led = store.get_or_create(tid)
    led.task_id, led.task_state, led.task_created_at = "task-rs-9", "running", 100.0
    led.origin = {"platform": "telegram", "chat": "4242"}
    led.budget = {"preset": "standard", "max_active_s": 3600}
    store.save(led)
    try:
        ej._EffectJournal(tmp_path / "tool_effects.db").begin("eff-send-9", "hash-9", tid, "email_send")
        resumed: list[str] = []

        async def _fake_continue(graph: Any, turn: Any, *, drive: Any = None):
            resumed.append(turn.thread_id)
            return True, "continued"

        async def _legacy_sees_it(checkpointer: Any, graph: Any, *, archived: list, **kwargs: Any) -> list:
            return [tr.CutTurn(thread_id=tid, at=time.time(), next=("supervisor",), platform="web",
                               target="", user_text="send it")]

        monkeypatch.setattr(tr, "continue_turn", _fake_continue)
        monkeypatch.setattr(tr, "_find_cut_turns", _legacy_sees_it)
        from kazma_core.agent import task_parking as tp
        asked: list[tuple[str, str, str]] = []
        tp._register_parking_notifier(lambda p, c, t: (asked.append((p, c, t)), True)[1])
        tr._left.clear()
        graph = _FakeGraph({tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"})})
        await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert resumed == [], "a started send must never be continued"
        await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert resumed == [], "the legacy pass must still respect the parked task on the next boot"
        parked = store.active_for(tid)
        assert parked.task_state == "waiting" and parked.waiting_on.get("kind") == "effect_uncertain"
        # The question reached the origin chat once (it was built and dropped).
        assert len(asked) == 1 and "email_send" in asked[0][2]
    finally:
        tp._register_parking_notifier(None)
        tr._left.clear()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_reattach_keeps_waiting_while_the_child_runs(tmp_path, monkeypatch):
    """A 600 s wait that is still running is not the end. Re-attach loops until
    every child kind is terminal, and does not continue when ``stop_gen`` moves
    while a child is still running (the control)."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.tool_loop_breaker import STILL_RUNNING_PREFIX
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    continued: list[str] = []

    async def _continue(graph, turn, *, drive=None):
        continued.append(turn.thread_id)
        return True, "continued"

    async def _whose(_tid: str):
        return None, ""

    monkeypatch.setattr(tr, "continue_turn", _continue)
    monkeypatch.setattr(tr, "_whose_turn_goes_on", _whose)

    still_left = {kind: 1 for kind in crt.CHILD_RUN_KINDS}
    waits: list[tuple[str, float]] = []

    async def _wait(kind: str, cid: str, timeout_s: float = 60.0) -> str:
        waits.append((kind, timeout_s))
        if still_left[kind] > 0:
            still_left[kind] -= 1
            return f"{STILL_RUNNING_PREFIX} {kind} {cid} is still running."
        return '{"kind":"%s","state":"done"}' % kind

    monkeypatch.setattr(crt, "wait_for_child_run_impl", _wait)
    tid = "t-reattach-loop"
    led = store.get_or_create(tid)
    led.task_id, led.task_state, led.stop_gen = "task-loop", "running", 4
    store.save(led)
    turn = tr.CutTurn(thread_id=tid, at=0.0, next=(), platform="web", target="", user_text="go")
    children = [{"kind": kind, "id": f"c-{kind}"} for kind in crt.CHILD_RUN_KINDS]
    try:
        await tr._reattach_and_continue(object(), turn, children)
        assert continued == [tid]
        assert waits == [(kind, 600.0) for kind in crt.CHILD_RUN_KINDS for _once in (0, 1)]

        continued.clear()
        waits.clear()

        async def _still_then_stopped(kind: str, cid: str, timeout_s: float = 60.0) -> str:
            waits.append((kind, timeout_s))
            cur = store.active_for("t-reattach-moved")
            cur.stop_gen = int(cur.stop_gen or 0) + 1
            store.save(cur)
            return f"{STILL_RUNNING_PREFIX} {kind} {cid} is still running."

        monkeypatch.setattr(crt, "wait_for_child_run_impl", _still_then_stopped)
        moved = store.get_or_create("t-reattach-moved")
        moved.task_id, moved.task_state, moved.stop_gen = "task-moved", "running", 1
        store.save(moved)
        turn_moved = tr.CutTurn(
            thread_id="t-reattach-moved", at=0.0, next=(), platform="web", target="", user_text="go"
        )
        await tr._reattach_and_continue(object(), turn_moved, [{"kind": "research", "id": "rs-moved"}])
        assert continued == []
        assert len(waits) == 1
    finally:
        tl.reset_ledger_store()


def _ledger_writes_outside_asker(source: str) -> list[str]:
    """Names of ledger writes in ``_resume_runtime_tasks`` that sit outside
    ``with as_the_asker(...)``. The boot listing is not one of these writes."""
    import ast

    tree = ast.parse(source)
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    bad: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "_resume_runtime_tasks":
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name not in {"set_stopped", "_park_task_effect_uncertain"}:
                continue
            cur: ast.AST | None = sub
            bound = False
            while cur is not None and cur is not node:
                if isinstance(cur, ast.With):
                    for item in cur.items:
                        call = item.context_expr
                        if isinstance(call, ast.Call):
                            fn = call.func
                            called = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                            if called == "as_the_asker":
                                bound = True
                cur = parents.get(cur)
            if not bound:
                bad.append(name)
    return bad


@pytest.mark.asyncio
async def test_resume_ledger_writes_run_as_the_asker(tmp_path, monkeypatch):
    """A restart's budget stop, asker-left stop and effect_uncertain park run
    as the asker. Another space's row is not written (the control), and an
    asker who cannot be read is not written with nothing bound."""
    import inspect

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import effect_journal as ej
    from kazma_core.agent import task_ledger as tl
    from kazma_core.spaces import scope as scope_mod
    from kazma_core.spaces import threads
    from kazma_ui import turn_resume as tr
    from kazma_ui.hitl_answerers import GateWhose

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    space_a, space_b = "space-a", "space-b"
    threads.record_thread("t-bind-budget", space_a, "alice")
    threads.record_thread("t-bind-left", space_a, "alice")
    threads.record_thread("t-bind-uncertain", space_a, "alice")
    threads.record_thread("t-bind-other", space_a, "alice")
    threads.record_thread("t-bind-unread", space_a, "alice")

    def _row(tid: str, **extra: Any):
        led = store.get_or_create(tid)
        led.task_id = f"task-{tid}"
        led.task_state = "running"
        led.budget = {"preset": "standard", "max_active_s": 3600}
        led.spend = {"steps": 1, "tokens": 1, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 1.0}
        for key, value in extra.items():
            setattr(led, key, value)
        store.save(led)

    _row("t-bind-budget", budget={"preset": "standard", "max_active_s": 60},
         spend={"steps": 1, "tokens": 1, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 61.0})
    _row("t-bind-left")
    _row("t-bind-uncertain", task_created_at=100.0)
    _row("t-bind-other", budget={"preset": "standard", "max_active_s": 60},
         spend={"steps": 1, "tokens": 1, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 90.0})
    _row("t-bind-unread", budget={"preset": "standard", "max_active_s": 60},
         spend={"steps": 1, "tokens": 1, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 90.0})

    seen: list[tuple[str, tuple[str, str] | None]] = []

    real_stop = store.set_stopped

    def _spy_stop(thread_id: str, reason: str, *, stop_gen: int) -> bool:
        bound = scope_mod.current_scope()
        seen.append((f"stop:{thread_id}:{reason}", None if bound is None else (bound.space_id, bound.asker)))
        return real_stop(thread_id, reason, stop_gen=stop_gen)

    monkeypatch.setattr(store, "set_stopped", _spy_stop)
    from kazma_core.agent import task_parking as tp

    real_park = tp._park_task_effect_uncertain

    def _spy_park(*args: Any, **kwargs: Any):
        bound = scope_mod.current_scope()
        seen.append(("park", None if bound is None else (bound.space_id, bound.asker)))
        return real_park(*args, **kwargs)

    monkeypatch.setattr(tp, "_park_task_effect_uncertain", _spy_park)
    # An asker who may no longer act has the task stopped with its children
    # (2026-12), through the one stop: watched there, as the asker.
    from kazma_core.agent import task_stop

    real_stop_all = task_stop.stop_task_and_children

    async def _spy_stop_all(thread_id: str, *, reason: str = "cancelled", **kwargs: Any):
        bound = scope_mod.current_scope()
        seen.append((f"stop:{thread_id}:{reason}", None if bound is None else (bound.space_id, bound.asker)))
        return await real_stop_all(thread_id, reason=reason, **kwargs)

    monkeypatch.setattr(task_stop, "stop_task_and_children", _spy_stop_all)
    ej._EffectJournal(tmp_path / "tool_effects.db").begin("eff-bind", "hash-bind", "t-bind-uncertain", "email_send")

    alice = GateWhose(space_id=space_a, asker="alice", tools=())
    bob = GateWhose(space_id=space_b, asker="bob", tools=())

    async def _whose(tid: str):
        if tid == "t-bind-left":
            return alice, "The person who started this turn is no longer in its space, so it does not go on."
        if tid == "t-bind-other":
            return bob, ""
        if tid == "t-bind-unread":
            return None, "Whose turn this is cannot be read right now; try again."
        return alice, ""

    monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
    monkeypatch.setattr(tr, "_whose_turn_goes_on", _whose)
    monkeypatch.setattr(tr, "continue_turn", _no_continue)
    graph = _FakeGraph({
        tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"})
        for tid in ("t-bind-left", "t-bind-uncertain", "t-bind-budget", "t-bind-other", "t-bind-unread")
    })
    try:
        await tr.resume_cut_turns(lambda: graph, lambda: _EmptyCheckpointer(), delay_s=0.0)
        assert store.active_for("t-bind-budget").task_state == "stopped"
        assert store.active_for("t-bind-budget").stop_reason == "budget"
        assert store.active_for("t-bind-left").stop_reason == "asker_left"
        parked = store.active_for("t-bind-uncertain")
        assert parked.task_state == "waiting" and parked.waiting_on.get("kind") == "effect_uncertain"
        # The other space's binding cannot write space-a's row.
        assert store.active_for("t-bind-other").task_state == "running"
        # Nothing bound: the row is left running.
        assert store.active_for("t-bind-unread").task_state == "running"
        assert ("stop:t-bind-unread:budget", None) not in seen
        assert ("stop:t-bind-budget:budget", (space_a, "alice")) in seen
        assert ("stop:t-bind-left:asker_left", (space_a, "alice")) in seen
        assert ("park", (space_a, "alice")) in seen
        assert ("stop:t-bind-other:budget", (space_b, "bob")) in seen

        src = inspect.getsource(tr._resume_runtime_tasks)
        assert _ledger_writes_outside_asker(src) == []
        planted = "def _resume_runtime_tasks():\n    store.set_stopped('t', 'budget', stop_gen=0)\n"
        assert _ledger_writes_outside_asker(planted) == ["set_stopped"]
    finally:
        tr._left.clear()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


async def _no_continue(graph: Any, turn: Any, *, drive: Any = None):
    return False, "not continued"


@pytest.mark.asyncio
async def test_an_asker_who_left_is_still_named(monkeypatch):
    """The stop for an asker who left must still know which space to bind."""
    from kazma_core.spaces import identity
    from kazma_core.spaces import scope as scope_mod
    from kazma_ui import turn_resume as tr
    from kazma_ui import hitl_answerers

    monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
    monkeypatch.setattr(
        hitl_answerers, "whose_turn", lambda thread_id: hitl_answerers.GateWhose("space-a", "alice", ())
    )
    monkeypatch.setattr(identity, "asker_left", lambda space_id, asker: True)
    whose, refusal = await tr._whose_turn_goes_on("t-left-named")
    assert whose is not None and whose.space_id == "space-a" and whose.asker == "alice"
    assert "no longer in its space" in refusal
