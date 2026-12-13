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
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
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

    def _task_starts() -> None:
        # The task is made inside its turn (task_plan, in the real graph): a
        # record left running before a new turn is a task whose turn is gone,
        # and the new turn ends it (task_liveness).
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
                _task_starts()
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
        assert tp._answer_phrase("Retry!") == "retry"
        assert tp._answer_phrase("  mark   done. ") == "mark done"
        assert tp._answer_phrase("تخطى.") == "تخطى"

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


_PARKING = (
    Path(__file__).resolve().parents[1]
    / "kazma-core" / "kazma_core" / "agent" / "task_parking.py"
)
_CHILD_RUN = (
    Path(__file__).resolve().parents[1]
    / "kazma-core" / "kazma_core" / "agent" / "child_run_tool.py"
)
_CATALOG_INIT = (
    Path(__file__).resolve().parents[1]
    / "kazma-ui" / "kazma_ui" / "i18n" / "catalog" / "__init__.py"
)
_TASK_CATALOG = (
    Path(__file__).resolve().parents[1]
    / "kazma-ui" / "kazma_ui" / "i18n" / "catalog" / "task.py"
)
_NOTE_FORMATTERS = (
    "_format_approval_paused_note",
    "_format_child_end_note",
    "_format_effect_uncertain_question",
)
_TASK_NOTICE_KEYS = (
    "task.approval_paused",
    "task.approval_paused_step",
    "task.child_end",
    "task.effect_uncertain",
)
_HARDCODED_NOTE = ("Paused", "Background ", "The outcome", "توقفت", "انتهت مهمة", "نتيجة ")

_PLANTED_HARDCODED_NOTE = '''
def _format_approval_paused_note(ledger):
    return "Paused at step 2 of 3: waiting for your approval."
'''

_PLANTED_UNGUARDED_NOTIFY = '''
async def notify_approval_parked(ledger):
    sent = False
    waiting_on["notified"] = True
    return sent
'''

_PLANTED_CATALOG_INIT = '''
CATALOG_MODULES = (_swarm, _tool)
'''


def _call_names(fn: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def note_formatter_names(tree: ast.AST) -> list[str]:
    """Every park or end-note formatter in one module, from the source."""
    names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name.startswith("_format_") and ("note" in node.name or "question" in node.name):
            names.append(node.name)
    return sorted(names)


def formatters_missing_catalog(tree: ast.AST) -> list[str]:
    """Formatters that still carry their own sentence, or a pair helper that skips ``t``."""
    missing: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name == "_catalog_pair":
            if "t" not in _call_names(node):
                missing.append("_catalog_pair")
            continue
        if node.name not in note_formatter_names(tree):
            continue
        calls = _call_names(node)
        if "t" not in calls and "_catalog_pair" not in calls:
            missing.append(node.name)
        for child in ast.walk(node):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                text = child.value.strip()
                if text.startswith(_HARDCODED_NOTE):
                    missing.append(f"{node.name}:literal")
    return sorted(set(missing))


def _notified_subscript(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == "notified"
    )


def unguarded_notified_marks(tree: ast.AST) -> list[str]:
    """A ``notified = True`` inside ``notify_approval_parked`` that is not under ``if sent``."""
    fn = next(
        (
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "notify_approval_parked"
        ),
        None,
    )
    if fn is None:
        return ["notify_approval_parked"]
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(fn):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    bad: list[str] = []
    found = False
    for node in ast.walk(fn):
        targets: list[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign) and node.target is not None:
            targets = [node.target]
        else:
            continue
        if not any(_notified_subscript(target) for target in targets):
            continue
        found = True
        cur: ast.AST | None = node
        guarded = False
        while cur in parents:
            cur = parents[cur]
            if isinstance(cur, ast.If) and any(
                isinstance(name, ast.Name) and name.id == "sent" for name in ast.walk(cur.test)
            ):
                guarded = True
                break
        if not guarded:
            bad.append(str(getattr(node, "lineno", 0)))
    if not found:
        bad.append("no-mark")
    return bad


def task_slice_registered(tree: ast.AST) -> bool:
    imported = False
    listed = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "kazma_ui.i18n.catalog":
            for alias in node.names:
                if alias.name == "task" and alias.asname == "_task":
                    imported = True
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "CATALOG_MODULES":
                    elts = getattr(node.value, "elts", ())
                    listed = any(isinstance(elt, ast.Name) and elt.id == "_task" for elt in elts)
    return imported and listed


def task_notice_key_gaps(tree: ast.AST) -> list[str]:
    """Catalog keys for the park and end notes that lack an English or Arabic sentence."""
    table: dict[str, dict[str, str]] = {}
    for node in ast.walk(tree):
        value_node = None
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "TRANSLATIONS" for target in node.targets
        ):
            value_node = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "TRANSLATIONS"
        ):
            value_node = node.value
        if not isinstance(value_node, ast.Dict):
            continue
        for key, value in zip(value_node.keys, value_node.values):
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                continue
            if not isinstance(value, ast.Dict):
                continue
            pair: dict[str, str] = {}
            for lang, text in zip(value.keys, value.values):
                if isinstance(lang, ast.Constant) and isinstance(text, ast.Constant):
                    if isinstance(lang.value, str) and isinstance(text.value, str):
                        pair[lang.value] = text.value.strip()
            table[key.value] = pair
    gaps: list[str] = []
    for key in _TASK_NOTICE_KEYS:
        pair = table.get(key)
        if not pair or not pair.get("en") or not pair.get("ar"):
            gaps.append(key)
    return gaps


def test_park_and_end_notes_come_from_the_catalog_in_both_languages():
    """The goal still picks the language. The words live in the catalog."""
    from kazma_core.agent.child_run_tool import _format_child_end_note
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger
    from kazma_core.agent.task_parking import (
        _format_approval_paused_note,
        _format_effect_uncertain_question,
    )
    from kazma_ui.i18n import t

    steps = [
        LedgerStep(text="Prepare", status="done", id="s1"),
        LedgerStep(text="Send", status="running", id="s2"),
        LedgerStep(text="Report", status="pending", id="s3"),
    ]
    english = TaskLedger(thread_id="t-en", goal="Deploy the release", steps=steps)
    arabic = TaskLedger(thread_id="t-ar", goal="انشر الإصدار على التجارب", steps=steps)
    assert _format_approval_paused_note(english) == t(
        "task.approval_paused_step", "en", step=2, total=3,
    )
    assert _format_approval_paused_note(english).startswith("Paused at step 2 of 3")
    assert _format_approval_paused_note(arabic) == t(
        "task.approval_paused_step", "ar", step=2, total=3,
    )
    assert "توقفت المهمة عند الخطوة 2 من 3" in _format_approval_paused_note(arabic)

    bare = TaskLedger(thread_id="t-bare", goal="Deploy the release")
    assert _format_approval_paused_note(bare) == t("task.approval_paused", "en")

    # With how to check the step, by its effect (a send: where it would have
    # arrived), 2026-12.
    assert _format_effect_uncertain_question(english, tool_name="email_send") == t(
        "task.effect_uncertain", "en", label="email_send", check=t("task.unknown_outcome.check.outbound", "en"),
    )
    assert _format_effect_uncertain_question(arabic, tool_name="email_send") == t(
        "task.effect_uncertain", "ar", label="email_send", check=t("task.unknown_outcome.check.outbound", "ar"),
    )

    ended = _format_child_end_note("Ship it", "research", "c1", "error", summary="disk full")
    head = t("task.child_end", "en", kind="research", child_id="c1", state="error")
    assert ended == f"{head} disk full"
    ended_ar = _format_child_end_note("أوقف البحث", "research", "c1", "cancelled", summary="توقف")
    head_ar = t("task.child_end", "ar", kind="research", child_id="c1", state="cancelled")
    assert ended_ar == f"{head_ar} توقف"


def test_every_park_and_end_note_uses_the_catalog_and_notified_follows_the_send():
    """The class is every park or end-note formatter, plus the notified mark.
    A hardcoded sentence and an unguarded mark are the controls."""
    parking = ast.parse(_PARKING.read_text(encoding="utf-8"), filename=str(_PARKING))
    child = ast.parse(_CHILD_RUN.read_text(encoding="utf-8"), filename=str(_CHILD_RUN))
    found = sorted(note_formatter_names(parking) + note_formatter_names(child))
    assert found == list(_NOTE_FORMATTERS)
    assert formatters_missing_catalog(parking) == []
    assert formatters_missing_catalog(child) == []
    assert "literal" in "".join(formatters_missing_catalog(ast.parse(_PLANTED_HARDCODED_NOTE)))

    assert unguarded_notified_marks(parking) == []
    planted_marks = unguarded_notified_marks(ast.parse(_PLANTED_UNGUARDED_NOTIFY))
    assert planted_marks and planted_marks != ["no-mark"]

    init = ast.parse(_CATALOG_INIT.read_text(encoding="utf-8"), filename=str(_CATALOG_INIT))
    assert task_slice_registered(init) is True
    assert task_slice_registered(ast.parse(_PLANTED_CATALOG_INIT)) is False
    catalog = ast.parse(_TASK_CATALOG.read_text(encoding="utf-8"), filename=str(_TASK_CATALOG))
    assert task_notice_key_gaps(catalog) == []
    assert task_notice_key_gaps(ast.parse("TRANSLATIONS = {}")) == list(_TASK_NOTICE_KEYS)


@pytest.mark.asyncio
async def test_a_failed_or_web_notice_is_not_marked_sent(tmp_path, monkeypatch):
    """``notified`` is set only after a delivered send. A refusal is retried.
    A web origin has no send, so it stays unmarked."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp
    from kazma_ui import hitl_timeout as ht

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 24, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    calls: list[tuple[str, str, bool]] = []
    deliver = {"ok": False}

    def _notify(platform: str, chat: str, _text: str) -> bool:
        calls.append((platform, chat, deliver["ok"]))
        return deliver["ok"]

    tp._register_parking_notifier(_notify)
    try:
        led = store.get_or_create("t-retry")
        led.task_id = "task-retry"
        led.task_state = "running"
        led.goal = "Deploy the release"
        led.origin = {"platform": "telegram", "chat": "chat-retry"}
        store.save(led)
        for _ in range(2):
            act = await ht._handle_task_approval_window(
                "t-retry", {"gate_id": "gate-retry"}, age_s=400.0,
            )
            assert act == "parked"
        cur = store.active_for("t-retry")
        assert cur is not None
        assert [row[2] for row in calls] == [False, False]
        assert cur.waiting_on.get("notified") is not True
        stamp = cur.waiting_on.get("parked_at")
        assert isinstance(stamp, float) and stamp > 0

        deliver["ok"] = True
        act = await ht._handle_task_approval_window(
            "t-retry", {"gate_id": "gate-retry"}, age_s=400.0,
        )
        assert act == "parked"
        cur = store.active_for("t-retry")
        assert cur is not None
        assert [row[2] for row in calls] == [False, False, True]
        assert cur.waiting_on.get("notified") is True
        assert cur.waiting_on.get("parked_at") == stamp

        web = store.get_or_create("t-web")
        web.task_id = "task-web"
        web.task_state = "running"
        web.goal = "Deploy the release"
        web.origin = {"platform": "web", "chat": ""}
        store.save(web)
        before = len(calls)
        for _ in range(2):
            act = await ht._handle_task_approval_window(
                "t-web", {"gate_id": "gate-web"}, age_s=400.0,
            )
            assert act == "parked"
        assert len(calls) == before
        web_row = store.active_for("t-web")
        assert web_row is not None
        assert web_row.waiting_on.get("notified") is not True
    finally:
        tp._register_parking_notifier(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
