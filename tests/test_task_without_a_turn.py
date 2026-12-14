"""A task whose turn is gone takes no steer: the message gets its own turn.

The bug (2026-12): when the turn that ran a long task died -- a restart the
start pass did not continue, a crash, a cut or cancelled turn -- the task's
record still said ``running``. Every later message in that chat, on the web,
by voice and in the chat apps, was put in the task's steer inbox with "Added
to the running task", and only a running turn reads that inbox: nothing ran,
and the person's messages went nowhere, message after message.

What holds now (``agent/task_liveness.py``):

* a message is steered only into a task something drives right now: a turn
  in this process (the one turn driver, or a registered turn), or an
  approval the turn waits on;
* otherwise the message goes to a turn like any other, and the turn that
  opens on such a task ends it honestly (stopped, ``turn_gone``, its child
  runs asked to stop) and its answer says so plainly, in the person's
  language, once;
* steering a task a turn really drives works as before, and so does a resume
  (it opens no turn and ends nothing).
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_long_runs_stage2d_safety_and_acceptance import _FakeResp, _build_real_graph, _setup_env

_CASES = [
    ("en", "What is 2 + 2?", "2 + 2 is 4.", "The earlier task in this chat was ended"),
    ("ar", "كم يساوي ٢ + ٢؟", "٢ + ٢ يساوي ٤.", "انتهت المهمة السابقة في هذه المحادثة"),
]
_STEERED = ("Added to the running task", "أُضيفت رسالتك إلى المهمة الجارية")


def _task_left_running(tl: Any, thread_id: str, *, unread: list[str] | None = None) -> Any:
    """A task whose record says running while no turn runs it (its turn died)."""
    from kazma_core.agent.task_ledger import LedgerStep

    store = tl.get_ledger_store()
    led = store.get_or_create(thread_id)
    led.goal = "Compare three agent frameworks and write a report"
    led.task_id = f"task-{thread_id}"
    led.task_state = "running"
    led.steps = [
        LedgerStep(text="Search the frameworks", status="done", id="s1", kind="read"),
        LedgerStep(text="Write the report", status="running", id="s2", kind="write"),
        LedgerStep(text="Summarize", status="pending", id="s3", kind="synthesis"),
    ]
    led.steer_inbox = list(unread or [])
    store.save(led)
    return led


class _AnswersLLM:
    """Answers the person's latest message; counts its calls."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls = 0

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        self.calls += 1
        return _FakeResp(content=self.answer)

    async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        return await self.ainvoke(messages, tools=tools, **kwargs)


def _gateway(llm: Any) -> tuple[Any, list[Any]]:
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_gateway.agent_handler.graph import create_graph_handler

    sent: list[Any] = []

    class _Manager:
        async def send(self, out_msg: Any) -> None:
            sent.append(out_msg)

        async def send_typing(self, *a: Any, **kw: Any) -> None:
            return None

    graph = _build_real_graph(llm, runtime_on=True, checkpointer=MemorySaver())
    return create_graph_handler(graph=graph, manager=_Manager(), system_prompt="You are Kazma."), sent


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer,told", _CASES)
async def test_a_chat_app_message_reaches_a_turn_when_nothing_runs_the_task(
        tmp_path, monkeypatch, lang, question, answer, told):
    """Telegram, a real graph: the message is answered, the dead task is
    ended (``turn_gone``) and the answer says so; nothing goes to its inbox."""
    from kazma_gateway.agent_handler.graph import _resolve_thread_in_place
    from kazma_gateway.gateway import IncomingMessage

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    llm = _AnswersLLM(answer)
    handler, sent = _gateway(llm)
    msg = IncomingMessage(platform="telegram", sender_id=f"telegram:user-{lang}", text=question,
                          context_metadata={"chat_id": f"chat-{lang}"})
    tid = _resolve_thread_in_place(msg, msg.sender_id)
    try:
        _task_left_running(tl, tid)
        await asyncio.wait_for(handler(msg), timeout=60.0)
        texts = [str(getattr(m, "text", "") or "") for m in sent]
        assert llm.calls >= 1, f"no turn ran for the message: {texts}"
        assert not any(s in t for t in texts for s in _STEERED), texts
        assert any(answer in t and told in t for t in texts), texts
        from kazma_core.agent.task_liveness import TURN_GONE

        led = tl.get_ledger_store().history(tid, limit=1)[0]
        assert (led.task_state, led.stop_reason) == ("stopped", TURN_GONE), led
        assert question not in led.steer_inbox
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer,told", _CASES)
async def test_a_web_message_reaches_a_turn_when_nothing_runs_the_task(
        tmp_path, monkeypatch, lang, question, answer, told):
    """The web chat's stream route, a real graph: the same."""
    import uuid

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_ui.active_turns import get_active_turn, reset_active_turns
    from kazma_ui.delivery import reset_turn_broker
    from kazma_ui.session_manager import get_session_manager, reset_session_manager
    from kazma_ui.sse_chat import create_sse_chat_router

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    reset_active_turns()
    reset_turn_broker()
    reset_session_manager()
    llm = _AnswersLLM(answer)
    sid = f"orphan-web-{lang}-{uuid.uuid4().hex[:8]}"
    tid = f"t-{sid}"
    try:
        get_session_manager().get_or_create(sid, thread_id=tid)
        _task_left_running(tl, tid)
        app = FastAPI()
        graph = _build_real_graph(llm, runtime_on=True, checkpointer=MemorySaver())
        app.include_router(create_sse_chat_router(graph=graph, system_prompt="You are Kazma."))
        with TestClient(app) as client:
            body = client.post("/api/chat/stream", json={"message": question, "session_id": sid}).text
        drive = get_active_turn(tid)
        if drive is not None and not drive.done():
            await asyncio.wait_for(drive, timeout=30.0)
        assert '"steered"' not in body and not any(s in body for s in _STEERED), body[:600]
        assert llm.calls >= 1, f"no turn ran for the message: {body[:600]}"
        from kazma_core.agent.task_liveness import TURN_GONE

        led = tl.get_ledger_store().history(tid, limit=1)[0]
        assert (led.task_state, led.stop_reason) == ("stopped", TURN_GONE), led
        final = graph.get_state({"configurable": {"thread_id": tid}}).values["messages"][-1]["content"]
        assert answer in final and told in final, final
        # What the page is sent: the done frame carries the same answer.
        assert "event: done" in body and told in body.split("event: done", 1)[1], body[-800:]
    finally:
        reset_active_turns()
        reset_turn_broker()
        reset_session_manager()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer,told", _CASES)
async def test_a_voice_utterance_is_not_steered_into_a_task_nothing_runs(
        tmp_path, monkeypatch, lang, question, answer, told):
    """Voice decides with the same rule: no "added to the running task"."""
    from kazma_ui.sse_chat import _streaming
    from kazma_ui.voice_turn import run_voice_user_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    drives: list[str] = []

    async def _drive(*_a: Any, **_k: Any) -> None:
        drives.append(question)

    monkeypatch.setattr(_streaming, "_drive_graph_to_journal", _drive)
    tid = f"t-voice-orphan-{lang}"
    try:
        _task_left_running(tl, tid)
        result = await run_voice_user_turn(
            graph=object(), session=type("S", (), {"id": "s1", "messages": []})(),
            thread_id=tid, session_id="s1", user_text=question,
        )
        assert not any(s in str(result.text or "") for s in _STEERED), result
        assert drives == [question], "the utterance did not reach a turn"
        assert tl.get_ledger_store().active_for(tid).steer_inbox == []
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.parametrize("text", ["Also check the Q4 numbers", "أضف ملخص الربع الرابع"])
def test_a_steer_goes_only_into_a_task_something_drives(tmp_path, monkeypatch, text):
    """``steer_running_task``, every surface's one decision."""
    from kazma_core.agent.task_ledger import steer_running_task
    from kazma_core.agent.task_liveness import driving

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        _task_left_running(tl, "t-steer-rule")
        assert steer_running_task("t-steer-rule", text) is False
        assert tl.get_ledger_store().active_for("t-steer-rule").steer_inbox == []
        with driving("t-steer-rule"):
            assert steer_running_task("t-steer-rule", text) is True
        assert tl.get_ledger_store().active_for("t-steer-rule").steer_inbox == [text]
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_a_resume_or_a_drive_already_holding_the_thread_ends_nothing(tmp_path, monkeypatch):
    """The driver ends a task only as a NEW turn opens on it with nothing
    else driving it: a resume (no input) opens no turn, and a thread another
    drive holds, or an approval waits on, keeps its task."""
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn
    from kazma_core.agent.task_liveness import driving

    class _Graph:
        async def ainvoke(self, inp: Any, cfg: dict[str, Any]) -> dict[str, Any]:
            return {"messages": [{"role": "assistant", "content": "ok"}]}

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)

    async def _drive(tid: str, graph_input: Any) -> None:
        await drive_turn(graph=_Graph(), thread_id=tid, graph_input=graph_input,
                         config={"configurable": {"thread_id": tid}}, surface=SurfaceProfile(name="t"),
                         enforce_budget=False, wrap_workspace=False)

    try:
        _task_left_running(tl, "t-resume")
        await _drive("t-resume", None)
        assert tl.get_ledger_store().active_for("t-resume").task_state == "running"

        _task_left_running(tl, "t-held")
        with driving("t-held"):
            await _drive("t-held", {"messages": [{"role": "user", "content": "hi"}]})
        assert tl.get_ledger_store().active_for("t-held").task_state == "running"

        _task_left_running(tl, "t-new")
        await _drive("t-new", {"messages": [{"role": "user", "content": "hi"}]})
        assert tl.get_ledger_store().history("t-new", limit=1)[0].task_state == "stopped"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_an_approval_waiting_on_the_thread_keeps_its_task_steerable(tmp_path, monkeypatch):
    """A turn paused at an approval card is open: its resume reads the inbox."""
    from kazma_core.agent import task_liveness
    from kazma_core.agent.task_ledger import steer_running_task

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        _task_left_running(tl, "t-card")
        monkeypatch.setattr(task_liveness, "_approval_waits", lambda tid: tid == "t-card")
        assert steer_running_task("t-card", "and the dates too") is True
        assert task_liveness.end_task_without_a_turn("t-card") is None
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_the_start_pass_holds_a_task_it_waits_to_continue(tmp_path, monkeypatch):
    """After a restart the start pass waits on a task's child runs before it
    continues the turn: meanwhile the task is driven, so a message steers it
    rather than ending a task about to continue."""
    from kazma_core.agent import child_run_tool
    from kazma_core.agent.task_liveness import task_is_driven
    from kazma_ui import turn_resume

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    seen: list[bool] = []

    async def _wait(kind: str, cid: str, timeout_s: float) -> str:
        from kazma_ui.active_turns import running_turn_count

        assert running_turn_count() >= 1
        seen.append(task_is_driven("t-reattach"))
        return "done"

    async def _whose(_tid: str) -> tuple[Any, str]:
        return None, ""

    async def _continue(*_a: Any, **_k: Any) -> tuple[bool, str]:
        return True, ""

    monkeypatch.setattr(child_run_tool, "wait_for_child_run_impl", _wait)
    monkeypatch.setattr(turn_resume, "_whose_turn_goes_on", _whose)
    monkeypatch.setattr(turn_resume, "continue_turn", _continue)
    try:
        _task_left_running(tl, "t-reattach")
        turn = turn_resume.CutTurn(thread_id="t-reattach", at=0.0, next=("supervisor",))
        await turn_resume._reattach_and_continue(object(), turn, [{"kind": "research", "id": "r1"}])
        assert seen == [True]
        assert task_is_driven("t-reattach") is False
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.parametrize(
    "question,total,unread,said",
    [
        ("What is 2 + 2?", 1, 1, ("0 of 1 step was done.", "1 message you sent to it was never read; send it again")),
        ("What is 2 + 2?", 3, 2, ("0 of 3 steps were done.", "2 messages you sent to it were never read")),
        ("كم يساوي ٢ + ٢؟", 1, 1, ("أُنجزت 0 من خطوة واحدة.", "لم تُقرأ رسالة واحدة أرسلتها إليها")),
        ("كم يساوي ٢ + ٢؟", 2, 2, ("أُنجزت 0 من خطوتين.", "لم تُقرأ رسالتان أرسلتهما إليها")),
        ("كم يساوي ٢ + ٢؟", 3, 3, ("أُنجزت 0 من 3 خطوات.", "لم تُقرأ 3 رسائل أرسلتها إليها")),
        ("كم يساوي ٢ + ٢؟", 11, 11, ("أُنجزت 0 من 11 خطوةً.", "لم تُقرأ 11 رسالةً أرسلتها إليها")),
    ],
)
def test_the_ended_notice_says_each_count_in_its_form(question, total, unread, said):
    """"1 steps" and "3 خطوات" for every number were the one-form labels:
    each count is said in its plural form, in the person's language."""
    from kazma_core.agent.turn_tasks import ended_notice

    notice = ended_notice({"id": "t", "done": 0, "total": total, "unread": unread}, question)
    for part in said:
        assert part in notice, notice


# ── The class: every decision that a task record is live ─────────────────
#
# A record saying ``running`` (or not yet done / stopped) was read as "a turn
# runs this task" by whatever looked. The steer decision is the one that sent
# messages nowhere; any decision of the kind is the same bug in waiting. The
# gate finds every product comparison of a task record's state that reads it
# as live, from the source, and holds each to the rule: ask ``task_liveness``
# (or hold the thread as driven), or be declared here with why it may not.

REPO = Path(__file__).resolve().parents[1]

#: The calls that ask whether a task has a turn behind it, or hold one.
ASKS = frozenset({"task_is_driven", "end_task_without_a_turn", "_driven_here", "driving"})

#: Readers of a task record as live that need not ask, and why.
LIVE_INSIDE_A_TURN: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/agent/graph_supervisor.py", "supervisor_node._load_and_drain_task"):
        "inside the turn: its opening already ended a task no turn drove (task_driver.drive_turn)",
    ("kazma-core/kazma_core/agent/task_check.py", "task_check_node"):
        "the TASK_CHECK node, inside the task's own turn",
    ("kazma-core/kazma_core/agent/task_check.py", "_task_under_step_budget"):
        "the task check's step budget, inside the task's own turn",
    ("kazma-core/kazma_core/agent/task_check.py", "_accrue_active_time"):
        "the task check's active-time clock, inside the task's own turn",
    ("kazma-core/kazma_core/agent/task_driver.py", "_apply_runtime_config"):
        "read by drive_turn after the opening ended a task no turn drove",
    ("kazma-core/kazma_core/agent/task_ledger.py", "turn_uses_task_budget"):
        "read as the turn starts (its budgets), after the opening ended a task no turn drove",
    ("kazma-core/kazma_core/agent/task_parking.py", "park_task_for_approval"):
        "drive_turn parks the task its own graph paused, holding the thread",
    ("kazma-core/kazma_core/agent/task_parking.py", "resume_parked_task"):
        "the driver holds the thread and resets the clock before resuming its checkpoint",
    ("kazma-core/kazma_core/agent/task_parking.py", "_park_task_effect_uncertain"):
        "boot recovery or a failed drive parks the task for its person without starting any work",
    ("kazma-core/kazma_core/agent/task_parking.py", "record_active_seconds"):
        "drive_turn adds its own run's time while it holds the thread; an ended task is left as it is",
    ("kazma-core/kazma_core/agent/graph_respond.py", "_say_this_turns_task"):
        "this turn's answer, only for a task this turn saw live: it takes what the task ended with",
    ("kazma-core/kazma_core/agent/task_plan_tool.py", "_has_active_task"):
        "the task_plan tool, called by the model inside a turn",
    ("kazma-core/kazma_core/agent/plan_card.py", "frame_for"):
        "the plan card shows a running task's steps; it routes nothing",
    ("kazma-core/kazma_core/safety/hitl_gates.py", "register_gate"):
        "an approval's lifetime, registered by the paused turn itself",
    ("kazma-ui/kazma_ui/turn_resume.py", "_resume_runtime_tasks"):
        "the start pass: it is what continues (or ends) a task a restart left running",
}

#: Every caller of the steer decision, and the behavioural tests above that
#: send a message through it to a task no turn drives.
STEER_CALLERS: dict[tuple[str, str], tuple[str, ...]] = {
    ("kazma-ui/kazma_ui/sse_chat/__init__.py", "_steer_chat_task"): (
        "test_a_web_message_reaches_a_turn_when_nothing_runs_the_task",
        "test_a_voice_utterance_is_not_steered_into_a_task_nothing_runs",
    ),
    ("kazma-gateway/kazma_gateway/agent_handler/graph.py", "create_graph_handler._steer_task"): (
        "test_a_chat_app_message_reaches_a_turn_when_nothing_runs_the_task",
    ),
}

_TERMINAL = {"done", "stopped"}


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return {rel: (REPO / rel).read_text(encoding="utf-8", errors="ignore") for rel in listed
            if "/tests/" not in rel and (REPO / rel).exists()}


def _own_nodes(fn: ast.AST) -> list[ast.AST]:
    """The nodes of *fn* outside the functions defined inside it."""
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


def _functions(source: str) -> list[tuple[str, ast.AST]]:
    found: list[tuple[str, ast.AST]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((f"{prefix}{child.name}", child))
                visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(ast.parse(source), "")
    return found


def _words(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return {e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return set()


def _is_task_state(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "task_state") or (
        isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
        and node.slice.value == "task_state")


def _reads_live(fn: ast.AST) -> bool:
    """A comparison of a task record's state that reads it as live: against
    "running", or against the ended states (not done, not stopped)."""
    for node in _own_nodes(fn):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        if not any(_is_task_state(s) for s in sides):
            continue
        words = set().union(*(_words(s) for s in sides))
        if "running" in words or _TERMINAL <= words:
            return True
    return False


def _called(node: ast.Call) -> str:
    """The name *node* calls; ``asyncio.to_thread(f, ...)`` calls ``f``."""
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    if name == "to_thread" and node.args:
        inner = node.args[0]
        return inner.attr if isinstance(inner, ast.Attribute) else inner.id if isinstance(inner, ast.Name) else ""
    return name


def _calls(fn: ast.AST) -> set[str]:
    return {_called(n) for n in _own_nodes(fn) if isinstance(n, ast.Call)}


def unasked_live_readers(sources: dict[str, str],
                         declared: dict[tuple[str, str], str] | None = None) -> list[tuple[str, str]]:
    """Every product function that reads a task record as live without
    asking whether a turn is behind it, and is not declared."""
    declared = LIVE_INSIDE_A_TURN if declared is None else declared
    return sorted((rel, name) for rel, text in sources.items() for name, fn in _functions(text)
                  if _reads_live(fn) and not (_calls(fn) & ASKS) and (rel, name) not in declared)


def steer_callers(sources: dict[str, str]) -> set[tuple[str, str]]:
    """Every product function that calls the steer decision."""
    return {(rel, name) for rel, text in sources.items() if "steer_running_task" in text
            for name, fn in _functions(text) if "steer_running_task" in _calls(fn)}


def test_every_reader_of_a_task_as_live_asks_whether_a_turn_is_behind_it() -> None:
    sources = _product_sources()
    assert unasked_live_readers(sources) == [], (
        "a task record read as live with no turn asked: call task_liveness.task_is_driven, or declare it "
        "in LIVE_INSIDE_A_TURN with why")
    every = {(rel, name) for rel, text in sources.items() for name, fn in _functions(text) if _reads_live(fn)}
    assert set(LIVE_INSIDE_A_TURN) <= every, f"declared but gone: {set(LIVE_INSIDE_A_TURN) - every}"
    asked = {(rel, name) for rel, text in sources.items() for name, fn in _functions(text)
             if _reads_live(fn) and _calls(fn) & ASKS}
    assert ("kazma-core/kazma_core/agent/task_ledger.py", "steer_running_task") in asked, asked


def test_every_caller_of_the_steer_decision_is_tried_on_a_task_nothing_runs() -> None:
    callers = steer_callers(_product_sources())
    assert callers == set(STEER_CALLERS), (
        f"a new caller of steer_running_task needs a behavioural test here: {callers ^ set(STEER_CALLERS)}")
    for tests in STEER_CALLERS.values():
        assert all(callable(globals().get(name)) for name in tests), tests


def test_control_a_router_that_reads_running_alone_is_found() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "def route(store, tid, text):\n"
        "    led = store.active_for(tid)\n"
        "    if led.task_state == 'running':\n"
        "        led.steer_inbox.append(text)\n"
        "def also(led):\n"
        "    return led.task_state not in ('done', 'stopped', 'failed')\n"
        "def asks(led, tid):\n"
        "    return led.task_state == 'running' and task_is_driven(tid)\n")}
    assert unasked_live_readers(planted, declared={}) == [
        ("kazma-ui/kazma_ui/planted.py", "also"), ("kazma-ui/kazma_ui/planted.py", "route")]
    real = _product_sources()
    rel = "kazma-core/kazma_core/agent/task_ledger.py"
    reverted = {rel: real[rel].replace(" or not task_is_driven(tid)", "")}
    assert (rel, "steer_running_task") in unasked_live_readers(reverted), "the old steer decision is not found"
    assert steer_callers({"x.py": "async def f(t, x):\n    return await asyncio.to_thread(steer_running_task, t, x)\n"}) \
        == {("x.py", "f")}


@pytest.mark.asyncio
async def test_control_the_old_rule_sends_the_message_nowhere(tmp_path, monkeypatch):
    """With the old rule (a running record is live), the chat-app message is
    steered and no turn runs: the behavioural tests above catch it."""
    from kazma_core.agent import task_liveness
    from kazma_gateway.agent_handler.graph import _resolve_thread_in_place
    from kazma_gateway.gateway import IncomingMessage

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    monkeypatch.setattr(task_liveness, "task_is_driven", lambda _tid: True)
    llm = _AnswersLLM("2 + 2 is 4.")
    handler, sent = _gateway(llm)
    msg = IncomingMessage(platform="telegram", sender_id="telegram:user-c", text="What is 2 + 2?",
                          context_metadata={"chat_id": "chat-c"})
    tid = _resolve_thread_in_place(msg, msg.sender_id)
    try:
        _task_left_running(tl, tid)
        await asyncio.wait_for(handler(msg), timeout=60.0)
        assert llm.calls == 0 and any(_STEERED[0] in str(m.text) for m in sent), [m.text for m in sent]
        assert tl.get_ledger_store().active_for(tid).steer_inbox == ["What is 2 + 2?"]
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
