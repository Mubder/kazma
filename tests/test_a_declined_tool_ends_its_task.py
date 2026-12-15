"""A tool the person declines ends the plan with the model's answer (live 2026-12-15).

The owner asked, in the web chat, for a three-step plan: add 17 and 25,
multiply by 3, write the number in Arabic words. Kazma planned it and asked
to run ``python_exec``; the owner declined the card. The model then did the
three steps by hand and said so. What the page showed:

* A -- the task check had only one way to close step 1 (a successful call),
  so it sent the model back three times and stopped the task "no_progress",
  "0/3", with step 1 "running" under a turn marked Completed;
* B -- each time it was sent back the model wrote its answer again, and the
  stop summary took the place of the last one: the page showed the answers
  as narration and the summary after the Approvals block;
* C -- the answer, demoted to narration, showed its Markdown raw.

What holds now, in English and Arabic:

* a declined call blocks the step it was asked for, with the decline as the
  reason (``task_check._block_declined_steps``), and a written answer after
  a decline ends the task there (``declined:<tools>``): the model is asked
  once, never sent back past the person's "no";
* the turn keeps that answer and says the stop once after it, from the
  catalog (``graph_respond._say_task``, ``task.stopped.declined``);
* no step of an ended task is shown running (``plan_card.step_status``).

The page side (the answer and narration as Markdown, no running step under a
finished turn) is ``tests/e2e/test_plan_card_browser.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_long_runs_stage2d_safety_and_acceptance import (
    _TC,
    _FakeResp,
    _NoopControls,
    _RealPlanToolExecutor,
    _setup_env,
)

_PROMPT = {
    "en": ("Plan this first, then do the steps in order: 1) add 17 and 25, 2) multiply the result "
           "by 3, 3) write the final number in Arabic words."),
    "ar": "خطط أولًا ثم نفّذ الخطوات بالترتيب: اجمع 17 و25، ثم اضرب الناتج في 3، ثم اكتب الرقم النهائي بالكلمات.",
}
_STEPS = {
    "en": ["Add 17 and 25", "Multiply the result by 3", "Write the final number in Arabic words"],
    "ar": ["اجمع 17 و25", "اضرب الناتج في 3", "اكتب الرقم النهائي بالكلمات"],
}
_BY_HAND = {
    "en": ("Partial: the Python tool call was denied, so I did the steps by hand:\n\n"
           "1. **Add 17 and 25:** 42\n2. **Multiply the result by 3:** 126\n"
           "3. **The final number in Arabic words:** مئة وستة وعشرون"),
    "ar": ("رُفض تشغيل بايثون، فنفّذت الخطوات يدويًا:\n\n"
           "1. **جمع 17 و25:** 42\n2. **الضرب في 3:** 126\n3. **بالكلمات:** مئة وستة وعشرون"),
}

_DEFS = [
    {"type": "function", "function": {"name": "task_plan", "description": "plan",
                                      "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "python_exec", "description": "run",
                                      "parameters": {"type": "object", "properties": {}}}},
]


class _DeclinedThenByHand:
    """Plans three steps, asks for python_exec, then answers by hand, as many
    times as it is asked: ``answers`` counts them."""

    def __init__(self, lang: str) -> None:
        self.lang = lang
        self.calls = 0
        self.answers = 0

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        if not tools:  # the intent engine's own calls offer no tools
            return _FakeResp(content="ok")
        self.calls += 1
        if self.calls == 1:
            steps = [{"title": t, "kind": "synthesis" if i == 2 else "read"}
                     for i, t in enumerate(_STEPS[self.lang])]
            return _FakeResp(tool_calls=[_TC(id="plan-1", name="task_plan",
                                             arguments={"action": "create", "steps": steps})])
        if self.calls == 2:
            return _FakeResp(tool_calls=[_TC(id="py-1", name="python_exec",
                                             arguments={"code": "print((17 + 25) * 3)"})])
        self.answers += 1
        return _FakeResp(content=_BY_HAND[self.lang])

    async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        return await self.ainvoke(messages, tools=tools, **kwargs)


def _graph(llm: Any) -> Any:
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core.agent.graph_builder import build_supervisor_graph

    controls = _NoopControls()
    return build_supervisor_graph(
        llm=llm, system_prompt="You are Kazma.", tool_definitions=_DEFS,
        tool_executor=_RealPlanToolExecutor(), cost_breaker=controls, authority=controls,
        tracer=controls, checkpointer=MemorySaver(),
        hitl_config={"enabled": True, "require_approval_for": ["python_exec"]},
        task_runtime_on=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["en", "ar"])
async def test_the_declined_plan_ends_with_its_answer_through_the_real_graph(tmp_path, monkeypatch, lang):
    from langgraph.types import Command

    from kazma_core.agent.plan_card import frame_for
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent.turn import run_agent_turn
    from kazma_ui.i18n import t, t_plural

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    tid = f"t-declined-{lang}"
    llm = _DeclinedThenByHand(lang)
    graph = _graph(llm)
    config = {"configurable": {"thread_id": tid}, "recursion_limit": 80}
    try:
        state = {**initial_supervisor_state(thread_id=tid),
                 "messages": [{"role": "user", "content": _PROMPT[lang]}]}
        asked = await run_agent_turn(graph=graph, thread_id=tid, state=state, config=config, persist=False)
        assert asked.interrupted, "python_exec did not ask on its card"
        turn = await run_agent_turn(graph=graph, thread_id=tid, config=config, persist=False,
                                    state=Command(resume={"approved": False, "reason": "user denied"}))

        # B: the model was asked once after the decline, and the turn says
        # its answer once with the stop once after it. Sent back, it wrote
        # the answer three times and the summary took the last one's place.
        assert llm.answers == 1, llm.answers
        head = t_plural("task.stopped.declined", 1, lang, tools="python_exec")
        assert turn.text.count(_BY_HAND[lang]) == 1, turn.text
        assert turn.text.count(head) == 1, turn.text
        assert turn.text.index(_BY_HAND[lang]) < turn.text.index(head), turn.text
        assert turn.text.count(t("task.stopped.continue", lang)) == 1, turn.text
        assert "no_progress" not in turn.text and "[running]" not in turn.text, turn.text

        # A: the step whose tool was declined is blocked by it; the task
        # ended on the person's "no"; no step is shown running.
        led = tl.get_ledger_store().active_for(tid)
        assert led.task_state == "stopped" and led.stop_reason == "declined:python_exec", led
        first = led.steps[0]
        assert first.status == "blocked" and "python_exec" in first.blocked_reason, first
        assert first.evidence.get("declined_call") == "py-1", first.evidence
        card = frame_for(tid, since=0.0)
        assert [s["status"] for s in card["steps"]] == ["blocked", "unfinished", "unfinished"], card
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _ledger(*steps: Any, state: str = "running") -> Any:
    from kazma_core.agent.task_ledger import TaskLedger

    return TaskLedger(thread_id="t-unit", goal="Add and multiply", steps=list(steps),
                      task_id="task-unit", task_state=state)


def _step(sid: str, status: str, *, kind: str = "read", opened: int = 1) -> Any:
    from kazma_core.agent.task_ledger import LedgerStep

    return LedgerStep(text=f"Step {sid}", status=status, id=sid, kind=kind, opened_at_iter=opened)


def _declined(cid: str = "py-1", *, iteration: int = 2) -> dict[str, Any]:
    return {cid: {"tool_call_id": cid, "name": "python_exec", "iteration": iteration, "is_error": True,
                  "content": "Tool 'python_exec' denied by user. Operation not executed."}}


def test_a_declined_call_blocks_the_step_it_was_asked_for_once():
    from kazma_core.agent.task_check import _block_declined_steps

    led = _ledger(_step("s1", "running"), _step("s2", "pending"), _step("s3", "pending", kind="synthesis"))
    state = {"tool_results": _declined(), "iteration": 3}
    assert _block_declined_steps(led, state) is True
    assert [s.status for s in led.steps] == ["blocked", "running", "pending"]
    assert led.steps[0].blocked_reason == "the person declined python_exec"
    assert led.steps[1].opened_at_iter == 3
    # The same call is said once: the next check leaves the next step alone.
    assert _block_declined_steps(led, state) is False
    assert [s.status for s in led.steps] == ["blocked", "running", "pending"]


@pytest.mark.parametrize("why,steps,result", [
    ("a step opened after the call was not what it was asked for",
     [("s1", "running", "read", 5)], None),
    ("a summary step closes from the answer, not from a tool",
     [("s1", "running", "synthesis", 1)], None),
    ("an approval that expired unanswered is not a decline",
     [("s1", "running", "read", 1)],
     {"py-1": {"tool_call_id": "py-1", "name": "python_exec", "iteration": 2, "is_error": True,
               "outcome": "terminal", "content": "Approval for tool 'python_exec' expired unanswered."}}),
])
def test_what_a_decline_does_not_block(why, steps, result):
    from kazma_core.agent.task_check import _block_declined_steps

    led = _ledger(*(_step(sid, st, kind=kind, opened=opened) for sid, st, kind, opened in steps))
    assert _block_declined_steps(led, {"tool_results": result or _declined(), "iteration": 6}) is False, why
    assert led.steps[0].status == "running", why


@pytest.mark.asyncio
async def test_a_decline_ends_the_task_only_at_the_models_answer(tmp_path, monkeypatch):
    """Still working (a claim after the decline), the task goes on; the
    model's written answer ends it. Without the decline the check sends the
    model back for its open step, as before (the control)."""
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    store = tl.get_ledger_store()
    try:
        for tid in ("t-claim", "t-answer", "t-no-decline"):
            led = store.get_or_create(tid)
            led.task_id, led.task_state, led.goal = f"task-{tid}", "running", "Add and multiply"
            led.steps = [_step("s1", "running"), _step("s2", "pending")]
            store.save(led)
        talk = [{"role": "user", "content": "Add 17 and 25, then multiply by 3"},
                {"role": "assistant", "content": "By hand: 42, then 126."}]

        working = await task_check_node({"thread_id": "t-claim", "messages": talk, "iteration": 3,
                                         "exit_cause": "claim_check", "tool_results": _declined()})
        assert working["next_node"] == NodeName.SUPERVISOR
        assert store.active_for("t-claim").task_state == "running"

        answered = await task_check_node({"thread_id": "t-answer", "messages": talk, "iteration": 3,
                                          "tool_results": _declined()})
        assert answered["next_node"] == NodeName.RESPOND
        ended = store.active_for("t-answer")
        assert (ended.task_state, ended.stop_reason) == ("stopped", "declined:python_exec")

        control = await task_check_node({"thread_id": "t-no-decline", "messages": talk, "iteration": 3})
        assert control["next_node"] == NodeName.SUPERVISOR
        assert store.active_for("t-no-decline").task_state == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_no_step_of_an_ended_task_is_shown_running(lang):
    from kazma_core.agent.plan_card import _format_lines, _steps_of
    from kazma_ui.i18n import t

    steps = (_step("s1", "done"), _step("s2", "running"), _step("s3", "pending"))
    stopped = _ledger(*steps, state="stopped")
    assert [s["status"] for s in _steps_of(stopped)] == ["done", "unfinished", "unfinished"]
    lines = _format_lines(_steps_of(stopped), lang=lang)
    assert lines.count(t("chat.plan_unfinished", lang)) == 2, lines
    assert t("chat.plan_running", lang) not in lines, lines
    # Control: a task still running shows its running step running.
    assert [s["status"] for s in _steps_of(_ledger(*steps))] == ["done", "running", "pending"]


@pytest.mark.parametrize("lang,user_text", [("en", "Finish the audit"), ("ar", "أكمل التدقيق")])
def test_the_stopped_summary_is_the_catalogs_in_the_persons_language(lang, user_text):
    from kazma_core.agent.task_check import format_stopped_task_summary, format_unpriced_calls_note
    from kazma_ui.i18n import t, t_plural

    led = _ledger(_step("s1", "done"), _step("s2", "running"), state="stopped")
    led.stop_reason = "no_progress"
    led.spend["unpriced_calls"] = 2
    summary = format_stopped_task_summary(led, user_text=user_text)
    lines = summary.split("\n")
    assert lines[0] == t("task.stopped.head", lang, reason="no_progress")
    done = t("task.stopped.step", lang, id="s1", title="Step s1", status=t("chat.plan_done", lang))
    assert lines[1] == t("task.stopped.done", lang, done=1, total=2, steps=done)
    still = t("task.stopped.step", lang, id="s2", title="Step s2", status=t("chat.plan_unfinished", lang))
    assert lines[2] == t("task.stopped.open", lang, n=1, steps=still)
    assert lines[3] == "- " + t_plural("task.unpriced_calls", 2, lang)
    assert lines[4] == t("task.stopped.continue", lang)
    assert format_unpriced_calls_note(led, user_text=user_text) == t_plural("task.unpriced_calls", 2, lang)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason,keeps", [("declined:python_exec", True), ("no_progress", False)])
async def test_only_the_persons_no_keeps_the_answer_above_the_stop(tmp_path, monkeypatch, reason, keeps):
    """A stop the person's "no" made keeps the answer written after it; any
    other stop still says its summary in place of the model's claim."""
    from kazma_core.agent.graph_respond import respond_node
    from kazma_core.agent.task_check import format_stopped_task_summary
    from kazma_core.agent.turn_tasks import with_live

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    try:
        store = tl.get_ledger_store()
        led = store.get_or_create("t-keep")
        led.task_id, led.task_state, led.stop_reason = "task-keep", "stopped", reason
        led.goal = "Add and multiply"
        led.steps = [_step("s1", "blocked"), _step("s2", "running")]
        store.save(led)
        answer = "By hand: **42**, then **126**."
        state = {"thread_id": "t-keep", "turn_uid": "its-turn"}
        out = await respond_node({**state, "turn_tasks": with_live(state, "task-keep"), "messages": [
            {"role": "user", "content": "Add 17 and 25, then multiply by 3"},
            {"role": "assistant", "content": answer}]}, llm=None)  # type: ignore[arg-type]
        final = out["messages"][-1]["content"]
        summary = format_stopped_task_summary(store.active_for("t-keep"), user_text="Add 17 and 25, then multiply by 3")
        assert final.count(summary) == 1, final
        assert (answer in final) is keeps, final
        if keeps:
            assert final == f"{answer}\n\n{summary}"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
