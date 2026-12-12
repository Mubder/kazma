"""A stopped task's ending is said in the turn it ended in, never in a later one.

The bug (2026-12): a long task stopped -- by its own checks, a Stop, a lost
approval -- and its record stayed the chat's latest. The respond step read
that record at the end of EVERY later turn and, finding it ``stopped``, put
the stopped-task summary in place of the model's real answer: "what is 2 + 2"
was answered with "Task stopped before completion (reason: no_progress)", turn
after turn, until a new task replaced the record. The plan card had the same
leak: the stopped task's steps came back at the end of every later turn.

What holds now:

* the summary replaces the answer only in a turn the task was live in (its
  running turn, or the turn that answered its question); a later turn keeps
  its own answer, in English and Arabic;
* the plan card shows a finished or stopped task only in the turn it changed
  in;
* the turn that stopped the task still says so (the honest end is kept).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_long_runs_stage2d_safety_and_acceptance import (
    _TC,
    _FakeResp,
    _build_real_graph,
    _setup_env,
)

_STOPPED_EN = "Task stopped before completion"
_STOPPED_AR = "توقّفت المهمة قبل اكتمالها"
_LATER = [
    ("en", "What is 2 + 2?", "2 + 2 is 4."),
    ("ar", "كم يساوي ٢ + ٢؟", "٢ + ٢ يساوي ٤."),
]


def _stopped_task(tl: Any, thread_id: str, *, reason: str = "no_progress") -> Any:
    from kazma_core.agent.task_ledger import LedgerStep

    store = tl.get_ledger_store()
    led = store.get_or_create(thread_id)
    led.goal = "Compare three agent frameworks and write a report"
    led.task_id = f"task-{thread_id}"
    led.task_state = "stopped"
    led.stop_reason = reason
    led.steps = [
        LedgerStep(text="Search the frameworks", status="done", id="s1", kind="read"),
        LedgerStep(text="Write the report", status="running", id="s2", kind="write"),
    ]
    store.save(led)
    return led


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer", _LATER)
async def test_a_later_turn_keeps_its_own_answer(tmp_path, monkeypatch, lang, question, answer):
    """The respond step of a turn the stopped task never ran in: the answer is
    the model's, not the old task's summary."""
    from kazma_core.agent.graph_respond import respond_node

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        _stopped_task(tl, f"t-later-{lang}")
        out = await respond_node(
            {
                "thread_id": f"t-later-{lang}",
                "turn_uid": "a-later-turn",
                "messages": [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ],
            },
            llm=None,  # type: ignore[arg-type]
        )
        final = out["messages"][-1]["content"]
        assert answer in final
        assert _STOPPED_EN not in final and _STOPPED_AR not in final
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer", _LATER)
async def test_the_turn_the_task_ran_in_still_says_it_stopped(tmp_path, monkeypatch, lang, question, answer):
    """The honest end is kept: in the turn the task was live in, the summary
    replaces the model's claim."""
    from kazma_core.agent.graph_respond import respond_node
    from kazma_core.agent.turn_tasks import with_live

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        led = _stopped_task(tl, f"t-own-{lang}")
        state = {"thread_id": f"t-own-{lang}", "turn_uid": "its-own-turn"}
        out = await respond_node(
            {
                **state,
                "turn_tasks": with_live(state, led.task_id),
                "messages": [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": "All done! Everything is complete."},
                ],
            },
            llm=None,  # type: ignore[arg-type]
        )
        final = out["messages"][-1]["content"]
        assert "All done!" not in final
        assert (_STOPPED_AR if lang == "ar" else _STOPPED_EN) in final
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


class _StopsThenAnswersLLM:
    """Turn 1: plans a two-step task and never closes a step, so the task
    check stops it (no progress). Any later turn: answers the question."""

    def __init__(self, later_answer: str) -> None:
        self.later_answer = later_answer
        self.planned = False

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        from kazma_core.agent.plan_fence import latest_person_text

        asked = latest_person_text(list(messages or []))
        if "framework" in asked or "أطر" in asked:
            # Only the supervisor's call offers tools; the intent engine's
            # classifier call must not take the plan.
            if not self.planned and tools:
                self.planned = True
                return _FakeResp(content="Planning.", tool_calls=[_TC(
                    id="plan-1", name="task_plan", arguments={"action": "create", "steps": [
                        {"title": "Search the frameworks", "kind": "read"},
                        {"title": "Summarize them", "kind": "synthesis"},
                    ]})])
            return _FakeResp(content="Still working on it.")
        return _FakeResp(content=self.later_answer)

    async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        return await self.ainvoke(messages, tools=tools, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,question,answer", _LATER)
async def test_two_real_turns_the_stop_is_said_once(tmp_path, monkeypatch, lang, question, answer):
    """A real graph, two turns of one chat through the one turn driver: the
    first ends with the stopped summary, the second -- an unrelated question
    -- with its own answer."""
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    tid = f"t-two-turns-{lang}"
    first = ("Compare three agent frameworks for me" if lang == "en"
             else "قارن لي بين ثلاثة أطر للوكلاء")
    graph = _build_real_graph(_StopsThenAnswersLLM(answer), runtime_on=True, checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": tid}, "recursion_limit": 80}
    try:
        state1 = {**initial_supervisor_state(thread_id=tid), "messages": [{"role": "user", "content": first}]}
        turn1 = await run_agent_turn(graph=graph, thread_id=tid, state=state1, config=config, persist=False)
        led = tl.get_ledger_store().history(tid, limit=1)[0]
        assert led.task_state == "stopped", led
        assert (_STOPPED_AR if lang == "ar" else _STOPPED_EN) in turn1.text

        state2 = {**initial_supervisor_state(thread_id=tid),
                  "messages": [*turn1.state["messages"], {"role": "user", "content": question}]}
        turn2 = await run_agent_turn(graph=graph, thread_id=tid, state=state2, config=config, persist=False)
        assert answer in turn2.text, turn2.text
        assert _STOPPED_EN not in turn2.text and _STOPPED_AR not in turn2.text
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.parametrize("state", ["stopped", "done"])
def test_the_plan_card_of_an_earlier_task_is_not_shown_again(tmp_path, monkeypatch, state):
    """``plan_card.frame_for`` at the end of a later turn: a task that ended
    before the turn began shows no card; one that changed in it does."""
    import time

    from kazma_core.agent.plan_card import frame_for

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        led = _stopped_task(tl, f"t-card-{state}")
        if state == "done":
            led.task_state = "done"
            led.complete()
            tl.get_ledger_store().save(led)
        ended_at = tl.get_ledger_store().history(led.thread_id, limit=1)[0].updated_at
        assert frame_for(led.thread_id, since=ended_at + 5.0) is None
        assert frame_for(led.thread_id, since=None) is None
        # The turn it ended in still shows it.
        assert frame_for(led.thread_id, since=ended_at - 1.0) is not None
        assert time.time() >= ended_at
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


# ── The class: every place a task record becomes words at a turn's end ───
#
# The respond step read the chat's latest task record at every turn's end;
# so did the plan card. Any place that turns a task record into the words or
# the card a turn ends with is the same bug in waiting. The gate finds each,
# from the source (a call, or a call handed to ``asyncio.to_thread``, of the
# functions that word a task's end or draw its card), and tries each on a
# later turn of a chat whose task stopped before that turn began: nothing of
# the old task may come out. A place that cannot have a later turn is
# declared with why.

_WORDERS = frozenset({
    "format_stopped_task_summary", "format_unpriced_calls_note", "ended_notice", "frame_for", "cli_event",
    "unread_notice",
})


async def _leaks_respond(tl: Any, tid: str, since: float) -> bool:
    from kazma_core.agent.graph_respond import respond_node

    out = await respond_node({"thread_id": tid, "turn_uid": "later", "messages": [
        {"role": "user", "content": "What is 2 + 2?"}, {"role": "assistant", "content": "2 + 2 is 4."}]},
        llm=None)  # type: ignore[arg-type]
    final = out["messages"][-1]["content"]
    return _STOPPED_EN in final or "2 + 2 is 4." not in final


async def _leaks_cli(tl: Any, tid: str, since: float) -> bool:
    from kazma_core.agent.plan_card import cli_event

    return cli_event(tid, "en", since=since) is not None


async def _leaks_web_frame(tl: Any, tid: str, since: float) -> bool:
    from kazma_ui.sse_chat._streaming import _task_plan_frame

    return await _task_plan_frame(tid, since) is not None


async def _leaks_chat_app_card(tl: Any, tid: str, since: float) -> bool:
    from kazma_gateway.agent_handler.plan_message import PlanMessage

    sent: list[Any] = []

    class _Manager:
        def adapter_named(self, _platform: str) -> None:
            return None

        async def send(self, out_msg: Any) -> bool:
            sent.append(out_msg)
            return True

    plan = PlanMessage(_Manager(), platform="telegram", ctx={"chat_id": "c-1"}, thread_id=tid, lang="en",
                       since=since)
    await plan.push(finished=True)
    return bool(sent)


_PROBES = {
    "respond": _leaks_respond, "cli": _leaks_cli, "web_frame": _leaks_web_frame,
    "chat_app_card": _leaks_chat_app_card,
}

#: Every place found, and the probe that tries it (or why none can).
SAID_IN_ITS_TURN: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/agent/graph_respond.py", "_apply_task_runtime_reply"): "respond",
    ("kazma-core/kazma_core/agent/graph_respond.py", "_say_task"): "respond",
    ("kazma-core/kazma_core/agent/graph_respond.py", "_say_unread_at_end"): "respond",
    ("kazma-core/kazma_core/agent/turn_tasks.py", "ended_notice"): "respond",
    ("kazma-core/kazma_core/agent/plan_card.py", "cli_event"): "cli",
    ("kazma-core/kazma_core/cli/ask.py", "_invoke_supervisor._emit_plan"): "cli",
    ("kazma-ui/kazma_ui/sse_chat/_streaming.py", "_task_plan_frame"): "web_frame",
    ("kazma-gateway/kazma_gateway/agent_handler/plan_message.py", "PlanMessage.push"): "chat_app_card",
    ("kazma-ui/kazma_ui/a2a_api.py", "_shown"):
        "declared: an A2A task runs on a thread of its own (a2a-<id>), one task and no later turn",
}


def _sources() -> dict[str, str]:
    import subprocess
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py"],
                            cwd=repo, capture_output=True, text=True, check=True).stdout.split()
    return {rel: (repo / rel).read_text(encoding="utf-8", errors="ignore") for rel in listed
            if "/tests/" not in rel and (repo / rel).exists()}


def worders(sources: dict[str, str]) -> set[tuple[str, str]]:
    """Every product function that words a task's end or draws its card."""
    from tests.test_task_without_a_turn import _calls, _functions

    return {(rel, name) for rel, text in sources.items() if any(w in text for w in _WORDERS)
            for name, fn in _functions(text) if _calls(fn) & _WORDERS}


def test_every_place_a_task_becomes_end_words_is_known() -> None:
    found = worders(_sources())
    assert found == set(SAID_IN_ITS_TURN), (
        f"a place that words a task's end or draws its card needs a probe here: {found ^ set(SAID_IN_ITS_TURN)}")
    for how in SAID_IN_ITS_TURN.values():
        assert how in _PROBES or how.startswith("declared: "), how


async def _leaks(tmp_path: Any, monkeypatch: Any) -> dict[str, bool]:
    """Each probe on a later turn of a chat whose task stopped before it."""
    import time

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        out: dict[str, bool] = {}
        for name, probe in _PROBES.items():
            led = _stopped_task(tl, f"t-probe-{name}")
            ended = tl.get_ledger_store().history(led.thread_id, limit=1)[0].updated_at
            since = max(time.time(), ended) + 1.0     # the later turn began after the stop
            out[name] = await probe(tl, led.thread_id, since)
        return out
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_no_place_says_an_earlier_turns_task_again(tmp_path, monkeypatch) -> None:
    leaked = await _leaks(tmp_path, monkeypatch)
    assert leaked == dict.fromkeys(_PROBES, False), leaked


def _old_frame_for(thread_id: str, *, since: float | None = None) -> dict[str, Any] | None:
    """``plan_card.frame_for`` as it was: the active record whatever its state."""
    from kazma_core.agent.plan_card import _steps_of, _waiting
    from kazma_core.agent.task_ledger import get_ledger_store

    led = get_ledger_store().active_for(thread_id)
    if led is None or not led.task_id:
        return None
    return {"steps": _steps_of(led), "waiting": _waiting(led)}


@pytest.mark.asyncio
async def test_control_the_old_readings_are_caught(tmp_path, monkeypatch) -> None:
    """The probes see the bug: the respond step reading any record as this
    turn's, the card drawing the active record whatever its state."""
    from kazma_core.agent import plan_card, turn_tasks

    monkeypatch.setattr(turn_tasks, "live_this_turn", lambda state: {f"task-{state.get('thread_id')}"})
    monkeypatch.setattr(plan_card, "frame_for", _old_frame_for)
    leaked = await _leaks(tmp_path, monkeypatch)
    assert leaked == dict.fromkeys(_PROBES, True), leaked


def test_control_a_new_place_is_found() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "async def end_card(tid):\n"
        "    return await asyncio.to_thread(frame_for, tid)\n"
        "def summary(led):\n"
        "    return format_stopped_task_summary(led)\n")}
    assert worders(planted) == {("kazma-ui/kazma_ui/planted.py", "end_card"),
                                ("kazma-ui/kazma_ui/planted.py", "summary")}
