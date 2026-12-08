"""Stage 3c: Approvals, parking, task gate TTL (§30 J), and EffectUncertain (§30 G)."""

from __future__ import annotations

import ast
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest


def test_task_gate_ttl_uses_approval_wait_hours_when_runtime_on_and_default_when_off(tmp_path, monkeypatch):
    """§30 J gate test: active runtime task gets approval_wait_hours TTL; switch off gets 30 min."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.safety import hitl_gates as hg

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    hg.set_db_path_for_tests(str(tmp_path / "hitl_gates.db"))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    try:
        # 1. Switch ON + active runtime task -> 24h (or configured 12h) TTL.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
        cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 12, "agent")
        led = store.get_or_create("t-gate-ttl-on")
        led.task_id = "task-ttl-1"
        led.task_state = "running"
        store.save(led)

        t0 = time.time()
        row_on = hg.register_gate(
            hg.GateRow(
                gate_id="g-ttl-on",
                thread_id="t-gate-ttl-on",
                tool="shell_exec",
                args_json='{"command": "echo hi"}',
            )
        )
        assert row_on.expires_at is not None
        ttl_on = row_on.expires_at - t0
        assert 11.9 * 3600 <= ttl_on <= 12.1 * 3600

        # 2. Negative control: switch OFF -> standard 30-min TTL.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        t1 = time.time()
        row_off = hg.register_gate(
            hg.GateRow(
                gate_id="g-ttl-off",
                thread_id="t-gate-ttl-on",
                tool="shell_exec",
                args_json='{"command": "echo hi2"}',
            )
        )
        assert row_off.expires_at is not None
        ttl_off = row_off.expires_at - t1
        assert 1700 <= ttl_off <= 1900
    finally:
        hg.set_db_path_for_tests(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_approval_past_window_parks_sends_one_notice_and_expires_after_wait_hours(tmp_path, monkeypatch):
    """Spec §6 & §16 (stage 3): passing approval_timeout_seconds parks the task,
    sends ONE EN/AR message to origin chat, keeps gate pending; after approval_wait_hours
    expires and marks stopped (approval_expired)."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp
    from kazma_ui import hitl_timeout as ht

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 2, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    notices: list[tuple[str, str, str]] = []
    tp._register_parking_notifier(lambda p, c, t: (notices.append((p, c, t)), True)[1])
    try:
        for tid, goal, expected_word in (
            ("t-park-en", "Deploy release to staging", "Paused at step 2 of 3"),
            ("t-park-ar", "انشر الإصدار على بيئة التجارب", "توقفت المهمة عند الخطوة 2 من 3"),
        ):
            led = store.get_or_create(tid)
            led.task_id = f"task-{tid}"
            led.task_state = "running"
            led.goal = goal
            led.origin = {"platform": "telegram", "chat": f"chat-{tid}"}
            led.steps = [
                tl.LedgerStep(text="Step 1", status="done", id="s1", kind="read"),
                tl.LedgerStep(text="Step 2", status="running", id="s2", kind="external"),
                tl.LedgerStep(text="Step 3", status="pending", id="s3", kind="synthesis"),
            ]
            store.save(led)

            # First tick past 300s window -> parks and sends ONE notice.
            act1 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=400.0)
            assert act1 == "parked"
            cur = store.active_for(tid)
            assert cur is not None
            assert cur.task_state == "waiting"
            assert cur.waiting_on.get("kind") == "approval"
            assert cur.waiting_on.get("ref") == f"gate-{tid}"

            # Second tick still inside 2h -> still parked, NO duplicate notice.
            act2 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=1800.0)
            assert act2 == "parked"

            # The 24h wait is the time stored at park. A small in-memory age
            # with an old parked_at still expires: a restart cleared _first_seen.
            cur.waiting_on["parked_at"] = time.time() - 8000
            store.save(cur)
            act3 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=1.0)
            assert act3 == "expired"
            denied: list[str] = []
            async def _deny(graph, thread_id, timeout_s):
                denied.append(thread_id)
            monkeypatch.setattr(ht, "_auto_deny", _deny)
            gen_before = store.active_for(tid).stop_gen
            await ht._time_out(None, tid, 300.0, act3)
            # The 3a-3f review: an expired task approval stops the task with no
            # deny resume (that gave the model one more turn with tools).
            assert denied == []
            assert store.active_for(tid).stop_gen == gen_before + 1
            stopped = store.active_for(tid)
            assert stopped is not None
            assert stopped.task_state == "stopped"
            assert stopped.stop_reason == "approval_expired"
            assert stopped.waiting_on == {}

        assert len(notices) == 2
        assert "Paused at step 2 of 3" in notices[0][2]
        assert "توقفت المهمة عند الخطوة 2 من 3" in notices[1][2]
    finally:
        tp._register_parking_notifier(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _in_memory_age_uses(source: str) -> list[str]:
    """Body references to the watchdog's in-memory ``age_s``. The wait is a wall time."""
    found: list[str] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef) or node.name != "_handle_task_approval_window":
            continue
        for stmt in node.body:
            for child in ast.walk(stmt):
                if isinstance(child, ast.Name) and child.id == "age_s":
                    found.append("age_s")
    return found


_PLANTED_IN_MEMORY_WINDOW = """
async def _handle_task_approval_window(thread_id, item, *, age_s):
    if age_s >= task_ttl_s:
        return "expired"
    return "parked"
"""


def test_the_approval_window_does_not_read_the_in_memory_clock():
    """The 24-hour decision does not read ``age_s``. A planted copy that does is the control."""
    from kazma_ui import hitl_timeout as ht

    source = Path(ht.__file__).read_text(encoding="utf-8")
    assert _in_memory_age_uses(source) == []
    assert _in_memory_age_uses(_PLANTED_IN_MEMORY_WINDOW) == ["age_s"]


@pytest.mark.asyncio
async def test_an_old_park_expires_from_the_gate_clock_not_a_restarted_timer(tmp_path, monkeypatch):
    """A row parked before ``parked_at`` existed uses the gate's created_at.

    With no wall time at all, a huge in-memory age does not expire the task.
    """
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.safety import hitl_gates as hg
    from kazma_ui import hitl_timeout as ht

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    hg.set_db_path_for_tests(str(tmp_path / "hitl_gates.db"))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 2, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        # No parked_at and no gate time: the restarted in-memory clock is ignored.
        bare = store.get_or_create("t-no-clock")
        bare.task_id = "task-no-clock"
        bare.task_state = "waiting"
        bare.waiting_on = {"kind": "approval", "ref": "gate-no-clock", "notified": True}
        store.save(bare)
        act = await ht._handle_task_approval_window(
            "t-no-clock", {"gate_id": "gate-no-clock"}, age_s=100_000.0,
        )
        assert act == "parked"
        assert "parked_at" not in (store.active_for("t-no-clock").waiting_on or {})

        # The card's own created_at, carried on the item, is the wait.
        carried = store.get_or_create("t-carried")
        carried.task_id = "task-carried"
        carried.task_state = "waiting"
        carried.waiting_on = {"kind": "approval", "ref": "gate-carried", "notified": True}
        store.save(carried)
        act = await ht._handle_task_approval_window(
            "t-carried",
            {"gate_id": "gate-carried", "created_at": time.time() - 9000},
            age_s=1.0,
        )
        assert act == "expired"
        remembered = store.active_for("t-carried").waiting_on.get("parked_at")
        assert remembered is not None and time.time() - float(remembered) > 8000

        # The same clock read from the gate row when the item does not carry it.
        opened = time.time() - 9000
        hg.register_gate(hg.GateRow(
            gate_id="gate-row", thread_id="t-row", tool="shell_exec", args_json="{}",
        ))
        with sqlite3.connect(tmp_path / "hitl_gates.db") as conn:
            conn.execute("UPDATE hitl_gates SET created_at = ? WHERE gate_id = ?", (opened, "gate-row"))
        row_led = store.get_or_create("t-row")
        row_led.task_id = "task-row"
        row_led.task_state = "waiting"
        row_led.waiting_on = {"kind": "approval", "ref": "gate-row", "notified": True}
        store.save(row_led)
        act = await ht._handle_task_approval_window("t-row", {"gate_id": "gate-row"}, age_s=1.0)
        assert act == "expired"
        assert time.time() - float(store.active_for("t-row").waiting_on["parked_at"]) > 8000
    finally:
        hg.set_db_path_for_tests(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_drive_turn_parks_on_interrupt_stops_active_s_and_resumes_from_another_mouth(tmp_path, monkeypatch):
    """Spec §6 & §16 (stage 3): approval interrupt parks task, stops active_s,
    and resumes cleanly from a different mouth (web -> telegram)."""
    from langgraph.types import Command

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tid = "t-cross-mouth-1"
    led = store.get_or_create(tid)
    led.task_id = "task-cm-1"
    led.task_state = "running"
    led.origin = {"platform": "web", "chat": tid}
    store.save(led)

    class _InterruptThenFinishGraph:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, inp: Any, cfg: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                return {"__interrupt__": [{"interrupt_id": "gate-cm-1", "tool": "shell_exec"}]}
            return {"messages": [{"role": "assistant", "content": "Resumed and finished."}]}

    graph = _InterruptThenFinishGraph()
    try:
        # Started on web -> parks at interrupt.
        out1 = await drive_turn(
            graph=graph,
            thread_id=tid,
            graph_input={"messages": [{"role": "user", "content": "Run deploy"}]},
            config={"configurable": {"thread_id": tid}},
            surface=SurfaceProfile(name="web", streams=False),
            origin={"platform": "web", "chat": tid},
            enforce_budget=False,
            wrap_workspace=False,
        )
        assert out1.parked is True
        parked_led = store.active_for(tid)
        assert parked_led is not None
        assert parked_led.task_state == "waiting"
        assert parked_led.waiting_on.get("kind") == "approval"
        active_at_park = float(parked_led.spend.get("active_s") or 0.0)
        assert active_at_park >= 0.0

        # Approved on telegram (different mouth) -> resumes back to running and finishes.
        out2 = await drive_turn(
            graph=graph,
            thread_id=tid,
            graph_input=Command(resume={"approved": True}),
            config={"configurable": {"thread_id": tid}},
            surface=SurfaceProfile(name="telegram", streams=False),
            origin={"platform": "telegram", "chat": "tg-999"},
            enforce_budget=False,
            wrap_workspace=False,
        )
        assert out2.parked is False
        resumed_led = store.active_for(tid)
        assert resumed_led is not None
        assert resumed_led.task_state == "running"
        assert resumed_led.waiting_on == {}
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_effect_uncertain_parks_without_retry_and_answers_en_ar(tmp_path, monkeypatch):
    """Spec §6 & §30 G: unknown outcome parks without retrying and accepts EN/AR answers."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    try:
        led = store.get_or_create("t-eff-1")
        led.task_id = "task-eff-1"
        led.task_state = "running"
        led.goal = "Send summary email"
        led.steps = [
            tl.LedgerStep(text="Send email", status="running", id="s1", kind="external"),
            tl.LedgerStep(text="Report back", status="pending", id="s2", kind="synthesis"),
        ]
        store.save(led)

        parked, q = tp._park_task_effect_uncertain("t-eff-1", "eff-99", tool_name="email_send", step_id="s1")
        assert parked is not None
        assert parked.task_state == "waiting"
        assert parked.waiting_on["kind"] == "effect_uncertain"
        assert "retry, mark done, or skip" in q

        # Unrelated steering text does NOT clear the wait.
        assert tp._apply_effect_uncertain_answer(parked, "Also cc Ahmed") is None
        assert parked.task_state == "waiting"

        # "mark done" resolves s1 as done and advances s2 to running.
        assert tp._apply_effect_uncertain_answer(parked, "mark done") == "done"
        assert parked.task_state == "running"
        assert parked.waiting_on == {}
        assert parked.steps[0].status == "done"
        assert parked.steps[1].status == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_an_approval_answer_never_resumes_an_unknown_outcome_park(tmp_path, monkeypatch):
    """The 3a-3f review (2026-12-08): any approval Command resumed a task parked
    on an unknown outcome, so the send could go on without the person's retry.
    Only an approval park resumes; the control is an approval park."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        for tid, wait in (("t-eff", {"kind": "effect_uncertain", "ref": "eff-1", "tool": "email_send"}),
                          ("t-appr", {"kind": "approval", "ref": "gate-1"})):
            led = store.get_or_create(tid)
            led.task_id, led.task_state, led.waiting_on = f"task-{tid}", "waiting", wait
            store.save(led)
        assert tp.resume_parked_task("t-eff") is False
        assert store.active_for("t-eff").task_state == "waiting"
        assert tp.resume_parked_task("t-appr") is True
        assert store.active_for("t-appr").task_state == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


_SUPERVISOR = (
    Path(__file__).resolve().parents[1]
    / "kazma-core"
    / "kazma_core"
    / "agent"
    / "graph_supervisor.py"
)
_DRAIN_ANSWERS = frozenset({"_apply_effect_uncertain_answer", "apply_read_only_answer"})


def drain_answers_missing(tree: ast.AST) -> list[str]:
    """Answer helpers ``_load_and_drain_task`` does not call.

    A planted drain that applies only the unknown-outcome answer is the control.
    """
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != "_load_and_drain_task":
            continue
        called: set[str] = set()
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            func = child.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in _DRAIN_ANSWERS:
                called.add(name)
        return sorted(_DRAIN_ANSWERS - called)
    return sorted(_DRAIN_ANSWERS)


_PLANTED_DRAIN = (
    "def _load_and_drain_task():\n"
    "    _apply_effect_uncertain_answer(led, text)\n"
)


class _Reply:
    def __init__(self, content: str) -> None:
        self.content = content
        self.tool_calls: list[Any] = []
        self.model = "fake"
        self.usage = {"total_tokens": 4, "prompt_tokens": 2, "completion_tokens": 2}
        self.cost_usd = 0.0
        self.cost_known = True


class _QuietLLM:
    async def chat(self, *args: Any, **kwargs: Any) -> _Reply:
        return _Reply("Noted.")


class _QuietAuthority:
    def __init__(self) -> None:
        self.compactor = self

    async def retrieve_memories(self, query: str, limit: int = 5) -> list[Any]:
        return []

    async def check_and_enforce(self, state: dict[str, Any]) -> dict[str, Any]:
        return state

    def check_context(self, *args: Any, **kwargs: Any) -> dict[str, str]:
        return {"action": "ok"}


class _OpenBreaker:
    def should_halt(self) -> bool:
        return False

    def record_cost(self, cost: float) -> None:
        return None

    def record_user_interaction(self) -> None:
        return None


class _QuietTracer:
    def record_event(self, *args: Any, **kwargs: Any) -> None:
        return None

    def trace_llm_call(self, **kwargs: Any) -> None:
        return None


async def _drive_supervisor(thread_id: str, text: str) -> None:
    from kazma_core.agent.graph_supervisor import supervisor_node

    await supervisor_node(
        {
            "thread_id": thread_id,
            "messages": [{"role": "user", "content": text}],
            "iteration": 0,
            "max_iterations": 5,
        },
        llm=_QuietLLM(),  # type: ignore[arg-type]
        system_prompt="sys",
        tool_definitions=[],
        tool_executor=None,
        cost_breaker=_OpenBreaker(),
        authority=_QuietAuthority(),
        tracer=_QuietTracer(),
    )


@pytest.mark.asyncio
async def test_supervisor_mark_done_finishes_the_step_and_clears_the_wait(tmp_path, monkeypatch):
    """The supervisor node, not only the helper, applies "mark done" to a task
    waiting on an unknown outcome."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        led = store.get_or_create("t-sup-done")
        led.task_id = "task-sup-done"
        led.task_state = "running"
        led.goal = "Send the summary"
        led.steps = [
            tl.LedgerStep(text="Send email", status="running", id="s1", kind="external"),
            tl.LedgerStep(text="Report back", status="pending", id="s2", kind="synthesis"),
        ]
        store.save(led)
        parked, _q = tp._park_task_effect_uncertain(
            "t-sup-done", "eff-1", tool_name="email_send", step_id="s1",
        )
        assert parked is not None and parked.waiting_on.get("kind") == "effect_uncertain"

        await _drive_supervisor("t-sup-done", "mark done")

        after = store.active_for("t-sup-done")
        assert after is not None
        assert after.steps[0].status == "done"
        assert after.waiting_on == {}
        assert after.task_state == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_supervisor_no_clears_the_read_only_wait(tmp_path, monkeypatch):
    """The supervisor node applies the read-only answer "no" and the wait is gone."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        led = store.get_or_create("t-sup-no")
        led.task_id = "task-sup-no"
        led.task_state = "waiting"
        led.goal = "Edit the report"
        led.waiting_on = {"kind": "answer", "ref": "read_only"}
        led.constraints = {"read_only": True}
        led.steps = [tl.LedgerStep(text="Write the report", status="pending", id="s1", kind="write")]
        store.save(led)

        await _drive_supervisor("t-sup-no", "no")

        after = store.active_for("t-sup-no")
        assert after is not None
        assert after.waiting_on == {}
        assert after.constraints.get("read_only") is False
        assert after.task_state == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_the_supervisor_drain_applies_both_answers():
    """Both answers are applied in the supervisor drain. A drain that applies
    only one is the control."""
    assert drain_answers_missing(ast.parse(_PLANTED_DRAIN)) == ["apply_read_only_answer"]
    tree = ast.parse(_SUPERVISOR.read_text(encoding="utf-8"), filename=str(_SUPERVISOR))
    assert drain_answers_missing(tree) == []
