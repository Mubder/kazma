"""Findings of the live burn-in of the long-task runtime (2026-12-08).

A multi-step request that skipped the plan was sent back by TASK_CHECK (the
no-plan bounce), and the next model call failed with HTTP 400: DeepSeek's
thinking mode refused "The `reasoning_content` in the thinking mode must be
passed back to the API". The bounce added its note as a system note after the
model's answer; the provider moves system notes to the head
(``hoist_system_messages``), so the request ended with the assistant's own
answer -- a continuation, which needs that answer's reasoning, and Kazma does
not keep it. Every route of the check back to the supervisor now ends the
request with the graph's own prompt (a user-role ``[KAZMA_`` message,
``plan_fence.is_graph_nudge``) when the answer would be last.

The class gate: every route of ``task_check`` back to the supervisor goes
through ``_back_to_supervisor``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

_SEVERAL = (
    "1. Find today's date in Kuwait.\n"
    "2. Search the web for the latest Python release.\n"
    "3. Write a short summary."
)


@pytest.fixture
def runtime_on(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        yield
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _as_sent(messages: list[dict]) -> list[dict]:
    """The request as the provider sends it (system notes hoisted)."""
    from kazma_core.llm_provider import hoist_system_messages

    return hoist_system_messages([dict(m) for m in messages])


@pytest.mark.asyncio
async def test_the_bounce_never_ends_the_request_with_the_answer(runtime_on):
    from kazma_core.agent.plan_fence import is_graph_nudge
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node

    res = await task_check_node({
        "thread_id": "t-burnin-bounce",
        "messages": [
            {"role": "system", "content": "base"},
            {"role": "user", "content": _SEVERAL},
            {"role": "assistant", "content": "Kuwait is UTC+3; Python 3.15.3 is current."},
        ],
        "iteration": 2,
        "max_iterations": 15,
    })
    assert res["next_node"] == NodeName.SUPERVISOR and res["no_plan_bounce"] == 1
    sent = _as_sent(res["messages"])
    assert sent[-1]["role"] == "user", [m["role"] for m in sent]
    assert is_graph_nudge(sent[-1]["content"])


def test_a_route_back_after_a_tool_result_adds_no_prompt():
    """The control: a request that already ends with a tool result (the
    model's next step) gets nothing added."""
    from kazma_core.agent.task_check import _back_to_supervisor

    messages = [
        {"role": "user", "content": _SEVERAL},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function",
                                                             "function": {"name": "task_plan", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "step s1 done"},
    ]
    assert _back_to_supervisor(messages)["messages"] == messages


def _supervisor_routes_outside_the_helper(source: str) -> list[int]:
    """Lines of dict literals that route to the supervisor outside ``_back_to_supervisor``."""
    tree = ast.parse(source)
    inside: set[int] = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name == "_back_to_supervisor":
            inside.update(id(n) for n in ast.walk(fn))
    found: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict) or id(node) in inside:
            continue
        for key, value in zip(node.keys, node.values):
            if (isinstance(key, ast.Constant) and key.value == "next_node"
                    and "SUPERVISOR" in ast.unparse(value)):
                found.append(node.lineno)
    return found


def test_every_route_back_goes_through_the_helper():
    from kazma_core.agent import task_check

    source = Path(task_check.__file__).read_text(encoding="utf-8")
    assert _supervisor_routes_outside_the_helper(source) == []
    planted = (
        "def node(messages):\n"
        "    return {'messages': messages, 'next_node': NodeName.SUPERVISOR}\n"
    )
    assert _supervisor_routes_outside_the_helper(planted) == [2]


def test_the_persons_language_is_read_past_the_graphs_prompt():
    """The continue prompt is English; an Arabic task's words stay Arabic."""
    from kazma_core.agent.task_check import TASK_CHECK_CONTINUE, _latest_user_message

    arabic = "نفذ 3 خطوات وأبلغني"
    assert _latest_user_message([
        {"role": "user", "content": arabic},
        {"role": "assistant", "content": "تم."},
        {"role": "user", "content": TASK_CHECK_CONTINUE},
    ]) == arabic


#: Every reader of "what the person last said" in the turn's graph.
_PERSON_READERS = {
    "kazma-core/kazma_core/agent/task_check.py": "_latest_user_message",
    "kazma-core/kazma_core/agent/graph_tool_worker.py": "_last_user_text",
    "kazma-core/kazma_core/agent/research_policy.py": "_last_user_text",
}


def _reads_through_the_helper(source: str, name: str) -> bool:
    fn = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
    return "latest_person_text(" in ast.unparse(fn)


def test_every_person_reader_skips_the_graphs_prompts():
    from kazma_core.agent.graph_tool_worker import _last_user_text
    from kazma_core.agent.task_check import TASK_CHECK_CONTINUE

    for rel, name in _PERSON_READERS.items():
        assert _reads_through_the_helper((ROOT / rel).read_text(encoding="utf-8"), name), rel
    respond = (ROOT / "kazma-core/kazma_core/agent/graph_respond.py").read_text(encoding="utf-8")
    assert "latest_person_text(messages)" in respond
    state = {"messages": [{"role": "user", "content": "delete the draft"},
                          {"role": "user", "content": TASK_CHECK_CONTINUE}]}
    assert _last_user_text(state) == "delete the draft"
    planted = "def _last_user_text(messages):\n    return messages[-1]['content']\n"
    assert not _reads_through_the_helper(planted, "_last_user_text")


class _ToolRecorderLLM:
    def __init__(self) -> None:
        self.offered: list[list[str]] = []

    async def chat(self, messages, tools=None, **kwargs):
        from tests.test_long_runs_stage2_forget import _FakeResp

        self.offered.append([str((t.get("function") or {}).get("name") or "") for t in (tools or [])])
        return _FakeResp()

    async def ainvoke(self, messages, tools=None, **kwargs):
        return await self.chat(messages, tools=tools, **kwargs)


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": name,
                                             "parameters": {"type": "object", "properties": {}}}}


async def _offered_tools(monkeypatch, *, runtime_on: bool) -> list[str]:
    from kazma_core import config_store as cs_mod
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from tests._no_models import keep_models_out
    from tests.test_long_runs_stage2_forget import _NoopControls

    keep_models_out(monkeypatch)
    cs_mod.get_config_store().set("agent.task_runtime.enabled", runtime_on, "agent")
    llm = _ToolRecorderLLM()
    graph = build_supervisor_graph(
        llm=llm, system_prompt="base",  # type: ignore[arg-type]
        tool_definitions=[_tool("task_plan"), _tool("task_ledger_update"), _tool("web_search")],
        tool_executor=None, cost_breaker=_NoopControls(), authority=_NoopControls(), tracer=_NoopControls(),
        task_runtime_on=runtime_on,
    )
    await graph.ainvoke({"messages": [{"role": "user", "content": "Hi"}], "thread_id": f"t-tools-{runtime_on}",
                         "max_iterations": 3},
                        config={"configurable": {"thread_id": f"t-tools-{runtime_on}"}, "recursion_limit": 15})
    assert llm.offered
    return llm.offered[0]


@pytest.mark.asyncio
async def test_with_the_runtime_on_the_old_ledger_tool_is_not_offered(runtime_on, monkeypatch):
    """After the no-plan bounce the model picked ``task_ledger_update`` over
    ``task_plan`` and its write asked for an approval (live burn-in,
    2026-12-09). The tool is gone with the switch on or off. The control:
    ``task_plan`` is offered only while the runtime is on."""
    on = await _offered_tools(monkeypatch, runtime_on=True)
    assert "task_plan" in on and "task_ledger_update" not in on
    off = await _offered_tools(monkeypatch, runtime_on=False)
    assert "task_ledger_update" not in off and "task_plan" not in off


async def _first_prompt(monkeypatch, text: str, *, runtime_on: bool) -> str:
    from kazma_core import config_store as cs_mod
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from tests._no_models import keep_models_out
    from tests.test_long_runs_stage2_forget import _NoopControls, _PromptRecorderLLM

    keep_models_out(monkeypatch)
    cs_mod.get_config_store().set("agent.task_runtime.enabled", runtime_on, "agent")
    llm = _PromptRecorderLLM()
    graph = build_supervisor_graph(
        llm=llm, system_prompt="base",  # type: ignore[arg-type]
        tool_definitions=[], tool_executor=None,
        cost_breaker=_NoopControls(), authority=_NoopControls(), tracer=_NoopControls(),
        task_runtime_on=runtime_on,
    )
    tid = f"t-plan-first-{runtime_on}-{abs(hash(text)) % 10000}"
    await graph.ainvoke({"messages": [{"role": "user", "content": text}], "thread_id": tid, "max_iterations": 3},
                        config={"configurable": {"thread_id": tid}, "recursion_limit": 15})
    assert llm.prompts
    return llm.prompts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "words"), [
    (_SEVERAL, "record them as steps with task_plan"),
    ("1. ابحث عن آخر إصدار من بايثون.\n2. اكتب ملخصاً قصيراً.", "سجّلها خطواتٍ باستخدام task_plan"),
])
async def test_a_request_with_several_parts_is_told_to_plan_first(runtime_on, monkeypatch, text, words):
    """Told only after its answer (the no-plan bounce), deepseek-flash answered
    and then sent a second answer saying all was done (live burn-in,
    2026-12-09). The first call now says to plan first, in the person's
    language. A one-part request, and the switch off, get no note (controls)."""
    assert words in await _first_prompt(monkeypatch, text, runtime_on=True)
    assert "task_plan" not in await _first_prompt(monkeypatch, "What is 2 + 2?", runtime_on=True)
    assert words not in await _first_prompt(monkeypatch, text, runtime_on=False)


def test_a_tainted_turn_lets_the_task_plan_itself_and_still_asks_for_effects():
    """The memory-poisoning rule asks before every effect once recalled memory
    quotes outside text. ``task_plan`` writes only the task's own record, and
    every long task in such a turn stopped at an approval for its own plan
    (live burn-in, 2026-12-09). Since 2026-12-17 its declared effect says so
    (``EffectKind.WORKING_STATE``), as the scratchpad's does; drafts, an
    undeclared tool and real writes still ask (the controls)."""
    from kazma_core.safety.outside_text_fetch import OutsideText, memory_taint_asks
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile

    seen = OutsideText(read=True, memory=True)
    assert get_effect_profile("task_plan").effect is EffectKind.WORKING_STATE
    assert memory_taint_asks("task_plan", {"action": "create", "steps": []}, seen, "plan it") is False
    assert memory_taint_asks("update_scratchpad", {}, seen, "plan it") is False
    for tool in ("x_draft_posts", "save_proposal", "file_write", "task_ledger_update"):
        assert memory_taint_asks(tool, {}, seen, "plan it") is True, tool
    assert memory_taint_asks("task_plan", {}, OutsideText(), "plan it") is False


def test_steps_run_side_by_side_and_planned_after_all_close():
    """The live burn-in task (2026-12-09): the model read the clock and ran two
    searches at once, then created the plan, then closed steps 1-3 together.
    Every claim names a different successful call of this turn: all three
    close, and the summary step becomes the running one."""
    import time

    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    now = time.time()
    calls = {
        cid: {"tool_call_id": cid, "name": name, "content": "ok", "is_error": False,
              "iteration": 0, "completed_at": now - 3.0}
        for cid, name in (("c-clock", "current_datetime"), ("c-py", "web_search"), ("c-node", "web_search"))
    }
    led = TaskLedger(
        thread_id="t-side", task_id="task-side", task_state="running", task_created_at=now,
        steps=[
            LedgerStep(text="Clock", status="running", id="s1", kind="read", opened_at_iter=1,
                       pending_claim={"kind": "read", "call_id": "c-clock"}),
            LedgerStep(text="Python", status="pending", id="s2", kind="read",
                       pending_claim={"kind": "read", "call_id": "c-py"}),
            LedgerStep(text="Node", status="pending", id="s3", kind="read",
                       pending_claim={"kind": "read", "call_id": "c-node"}),
            LedgerStep(text="Summary", status="pending", id="s4", kind="synthesis"),
        ],
    )
    accepted, refusals = _verify_pending_claims(led, {"iteration": 1, "tool_results": calls})
    assert accepted is True and refusals == []
    assert [s.status for s in led.steps] == ["done", "done", "done", "running"]


def test_a_claim_may_name_the_tool_and_each_call_closes_one_step():
    """deepseek-flash closed its steps with ``call_id="web_search"``: every
    claim was "not found" and the task stopped with nothing done (live
    burn-in, 2026-12-09). A tool name resolves to the earliest unused
    successful call of that tool this turn; a third claim on two searches
    is refused (the control)."""
    import time

    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    now = time.time()
    calls = {
        "call_00_a": {"tool_call_id": "call_00_a", "name": "current_datetime", "content": "ok",
                      "is_error": False, "iteration": 0, "completed_at": now - 3},
        "call_00_b": {"tool_call_id": "call_00_b", "name": "web_search", "content": "ok",
                      "is_error": False, "iteration": 1, "completed_at": now - 2},
        "call_00_c": {"tool_call_id": "call_00_c", "name": "web_search", "content": "ok",
                      "is_error": False, "iteration": 1, "completed_at": now - 1},
    }
    led = TaskLedger(
        thread_id="t-names", task_id="task-names", task_state="running", task_created_at=now,
        steps=[
            LedgerStep(text="Clock", status="running", id="s1", kind="read",
                       pending_claim={"kind": "read", "call_id": "current_datetime"}),
            LedgerStep(text="Python", status="pending", id="s2", kind="read",
                       pending_claim={"kind": "read", "call_id": "web_search"}),
            LedgerStep(text="Node", status="pending", id="s3", kind="read",
                       pending_claim={"kind": "read", "call_id": "web_search"}),
            LedgerStep(text="More", status="pending", id="s4", kind="read",
                       pending_claim={"kind": "read", "call_id": "web_search"}),
        ],
    )
    accepted, refusals = _verify_pending_claims(led, {"iteration": 2, "tool_results": calls})
    assert accepted is True
    assert [s.status for s in led.steps[:3]] == ["done", "done", "done"]
    assert {led.steps[1].evidence["call_id"], led.steps[2].evidence["call_id"]} == {"call_00_b", "call_00_c"}
    assert led.steps[3].status != "done" and any("web_search" in r for r in refusals)


def test_two_claims_in_one_hop_both_survive(runtime_on, monkeypatch):
    """The model closed steps 2 and 3 in one hop. Both calls read the same
    record and the second save dropped the first claim (live burn-in,
    2026-12-09). The read is forced to interleave: both claims survive."""
    import threading
    import time

    from kazma_core.agent import task_plan_tool as tpt
    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store

    store = get_ledger_store()
    led = store.get_or_create("t-two-claims")
    led.task_id, led.task_state = "task-two", "running"
    led.steps = [LedgerStep(text=t, status=st, id=i, kind="read")
                 for i, t, st in (("s1", "Clock", "running"), ("s2", "Python", "pending"), ("s3", "Node", "pending"))]
    store.save(led)
    real_get = store.get_or_create

    def _slow_read(thread_id, tenant_id=None):
        copy = real_get(thread_id, tenant_id)
        time.sleep(0.2)  # the other call reads the same record meanwhile
        return copy

    monkeypatch.setattr(store, "get_or_create", _slow_read)
    errors: list[BaseException] = []

    def _claim(step: str, call: str) -> None:
        try:
            tpt._execute_task_plan_sync(thread_id="t-two-claims", action="done", step_id=step, call_id=call)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=_claim, args=a) for a in (("s2", "c-py"), ("s3", "c-node"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert errors == []
    claims = {s.id: s.pending_claim.get("call_id") for s in real_get("t-two-claims").steps}
    assert claims["s2"] == "c-py" and claims["s3"] == "c-node"


def test_a_short_summary_closes_its_step_and_a_bare_done_does_not():
    """200 characters refused a real three-sentence summary (105) and the task
    stopped (live burn-in, 2026-12-09)."""
    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    summary = ("It is 01:08 on 9 December in Kuwait. Python 3.15.3 is the latest stable release. "
               "Node.js 26 is LTS.")
    led = TaskLedger(thread_id="t-synth", task_id="task-synth", task_state="running", steps=[
        LedgerStep(text="Summary", status="running", id="s1", kind="synthesis",
                   pending_claim={"kind": "synthesis", "output": summary}),
        LedgerStep(text="Again", status="pending", id="s2", kind="synthesis",
                   pending_claim={"kind": "synthesis", "output": "done"}),
    ])
    accepted, refusals = _verify_pending_claims(led, {"iteration": 1, "tool_results": {}})
    assert accepted is True and led.steps[0].status == "done"
    assert led.steps[1].status != "done" and any("synthesis output" in r for r in refusals)


def test_a_claim_may_name_the_tool_with_a_label_after_it():
    """deepseek-flash wrote call ids like "web_search:latest_stable_Python_release"
    and "functions.web_search:0" (live burn-in, 2026-12-09). The leading tool
    name resolves to a real unused call; a name no call carries is refused."""
    import time

    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    now = time.time()
    calls = {cid: {"tool_call_id": cid, "name": "web_search", "content": "ok", "is_error": False,
                   "iteration": 1, "completed_at": now - n}
             for n, cid in ((2, "call_00_b"), (1, "call_00_c"))}
    led = TaskLedger(thread_id="t-label", task_id="task-label", task_state="running", steps=[
        LedgerStep(text="Python", status="running", id="s1", kind="read",
                   pending_claim={"kind": "read", "call_id": "web_search:latest_stable_Python_release"}),
        LedgerStep(text="Node", status="pending", id="s2", kind="read",
                   pending_claim={"kind": "read", "call_id": "functions.web_search:0"}),
        LedgerStep(text="Mail", status="pending", id="s3", kind="read",
                   pending_claim={"kind": "read", "call_id": "email_list:inbox"}),
    ])
    accepted, refusals = _verify_pending_claims(led, {"iteration": 2, "tool_results": calls})
    assert accepted is True and [s.status for s in led.steps[:2]] == ["done", "done"]
    assert led.steps[2].status != "done" and any("email_list" in r for r in refusals)


@pytest.mark.asyncio
async def test_the_answer_closes_the_summary_step_and_ends_the_task(runtime_on):
    """The model wrote the summary as its answer and left the summary step
    open; asked to close it, it sent a second answer saying the summary was
    "in the previous reply" (live burn-in, 2026-12-09). Its answer now closes
    the step and the task ends with that answer. A too-short answer does not
    close it (the control)."""
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store

    summary = ("It is 02:09 on Wednesday 9 December in Kuwait. Python 3.15.2 is the latest stable "
               "release, and Node.js 26.14.0 is the current LTS.")
    for tid, answer, closes in (("t-sum-ok", summary, True), ("t-sum-short", "Done.", False)):
        store = get_ledger_store()
        led = store.get_or_create(tid)
        led.task_id, led.task_state = f"task-{tid}", "running"
        led.steps = [LedgerStep(text="Clock", status="done", id="s1", kind="read"),
                     LedgerStep(text="Summary", status="running", id="s2", kind="synthesis")]
        store.save(led)
        res = await task_check_node({
            "thread_id": tid, "iteration": 3, "max_iterations": 15,
            "messages": [{"role": "user", "content": _SEVERAL}, {"role": "assistant", "content": answer}],
        })
        after = store.active_for(tid) or store.history(tid, limit=1)[0]
        if closes:
            assert res["next_node"] == NodeName.RESPOND
            assert after.steps[1].status == "done" and after.task_state == "done"
        else:
            assert after.steps[1].status != "done"


@pytest.mark.asyncio
async def test_the_check_redraws_the_plan_card_when_it_closes_steps(runtime_on):
    """The check closed every step, but only the plan tool's own saves redrew
    the card: a finished task showed step 1 running (live burn-in,
    2026-12-09). Every save of the check now redraws it; the gate keeps every
    save of the check behind the one helper."""
    import asyncio

    from kazma_core.agent import task_check
    from kazma_core.agent.plan_card import reset_plan_listener, set_plan_listener
    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store

    store = get_ledger_store()
    led = store.get_or_create("t-redraw")
    led.task_id, led.task_state = "task-redraw", "running"
    led.steps = [LedgerStep(text="Clock", status="done", id="s1", kind="read"),
                 LedgerStep(text="Summary", status="running", id="s2", kind="synthesis")]
    store.save(led)
    seen: list[str] = []
    tokens = set_plan_listener(seen.append)
    try:
        await task_check.task_check_node({
            "thread_id": "t-redraw", "iteration": 2, "max_iterations": 15,
            "messages": [{"role": "user", "content": _SEVERAL},
                         {"role": "assistant", "content": "It is 02:36 in Kuwait; Python 3.15.3 and Node 26.14.0 are current."}],
        })
        await asyncio.sleep(0.05)
    finally:
        reset_plan_listener(tokens)
    assert "t-redraw" in seen
    src = Path(task_check.__file__).read_text(encoding="utf-8")
    body = src[src.index("async def _save_ledger("):]
    body = body[: body.index("\ndef ")]
    assert src.count("get_ledger_store().save") == body.count("get_ledger_store().save") == 1


@pytest.mark.asyncio
async def test_a_task_finished_this_turn_is_not_sent_back_to_plan(runtime_on):
    """The task finished, so no record was active, and the no-plan bounce
    read that as "no plan": told to plan, the model answered a second time
    that all four steps were done (live burn-in, 2026-12-09). A turn that
    called task_plan is not bounced; the same turn without that call still
    is (the control)."""
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store

    store = get_ledger_store()
    led = store.get_or_create("t-finished")
    led.task_id, led.task_state = "task-finished", "done"
    led.steps = [LedgerStep(text="Clock", status="done", id="s1", kind="read")]
    led.complete()
    store.save(led)
    plan_call = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "task_plan", "arguments": "{}"}}]}
    plan_result = {"role": "tool", "tool_call_id": "call_1", "content": "ok"}
    answer = {"role": "assistant", "content": "It is 02:46 in Kuwait; Python 3.15.2 and Node 26.14.0 are current."}
    for messages, bounced in (
        ([{"role": "user", "content": _SEVERAL}, plan_call, plan_result, answer], False),
        ([{"role": "user", "content": _SEVERAL}, answer], True),
    ):
        res = await task_check_node({"thread_id": "t-finished", "iteration": 6,
                                     "max_iterations": 15, "messages": messages})
        assert (res["next_node"] == NodeName.SUPERVISOR) is bounced, res.get("next_node")


def test_the_card_shows_a_task_that_finished_in_the_turn(runtime_on):
    """A finished task is no longer active, so its last change (the final
    step done) never reached the card, which kept that step running (live
    burn-in, 2026-12-09). Read with the turn's start, the card shows it; a
    task that ended before the turn began does not show (the control)."""
    import time

    from kazma_core.agent.plan_card import frame_for
    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store

    turn_start = time.time()
    store = get_ledger_store()
    led = store.get_or_create("t-card-done")
    led.task_id, led.task_state = "task-card-done", "done"
    led.steps = [LedgerStep(text="Clock", status="done", id="s1", kind="read"),
                 LedgerStep(text="Summary", status="done", id="s2", kind="synthesis")]
    led.complete()
    store.save(led)
    frame = frame_for("t-card-done", since=turn_start)
    assert frame is not None and [s["status"] for s in frame["steps"]] == ["done", "done"]
    assert frame_for("t-card-done") is None
    assert frame_for("t-card-done", since=time.time() + 60) is None


def test_every_plan_reader_in_a_turn_passes_its_start():
    """The class: every reader of the card during a turn names when the turn
    began, or a task that finishes in it loses its last change."""
    readers = {
        "kazma-ui/kazma_ui/sse_chat/_streaming.py": "to_thread(frame_for, thread_id, since=since)",
        "kazma-gateway/kazma_gateway/agent_handler/plan_message.py": "to_thread(frame_for, self.thread_id, since=self.since)",
        "kazma-core/kazma_core/cli/ask.py": "to_thread(cli_event, tid, _plan_lang, since=_plan_since)",
        "kazma-ui/kazma_ui/a2a_api.py": 'to_thread(frame_for, f"a2a-{task.id}", since=0.0)',
    }
    for rel, call in readers.items():
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert call in src, rel
        reads = [ln for ln in src.splitlines() if "to_thread(frame_for" in ln or "to_thread(cli_event" in ln]
        assert reads and all("since=" in ln for ln in reads), (rel, reads)
    streaming = (ROOT / "kazma-ui/kazma_ui/sse_chat/_streaming.py").read_text(encoding="utf-8")
    assert streaming.count("_task_plan_frame(thread_id)") == 0
    assert streaming.count("_task_plan_frame(thread_id, _plan_since)") == 4


_QUOTED_PHRASES = (
    ("The file does not exist yet.", "policy"),
    ("Note: approval denied for the old plan.", "user_deny"),
    ("raised NotImplementedError in the parser", "hard"),
    ("access denied for guests", "policy"),
)


def test_a_call_that_worked_is_judged_by_its_own_words():
    """A memory search whose recalled note said "does not exist" was classed
    a policy refusal; the check refused it as evidence and the task stopped
    with that step open (live burn-in, 2026-12-09). Data inside the fence is
    what memory, a page or a file says, not the tool's verdict. The same
    words as the tool's own message keep their class (the control)."""
    from kazma_core.agent.task_check import _is_successful_tool_result
    from kazma_core.agent.tool_loop_breaker import classify_tool_result
    from kazma_core.safety.prompt_fence import fence_untrusted

    for phrase, own_class in _QUOTED_PHRASES:
        fenced = fence_untrusted(f'[{{"content": "{phrase}"}}]', source="memory_search")
        tr = {"name": "memory_search", "content": fenced, "is_error": False}
        tr["outcome"] = classify_tool_result(tr).value
        assert tr["outcome"] == "ok", (phrase, tr["outcome"])
        assert _is_successful_tool_result(tr)
        own = {"name": "file_read", "content": phrase, "is_error": False}
        assert classify_tool_result(own).value == own_class, phrase
    source_code = fence_untrusted("raise RefusedBeforeEffect(reason)", source="file_read")
    assert _is_successful_tool_result({"name": "file_read", "content": source_code})
    assert not _is_successful_tool_result({"name": "x", "content": "RefusedBeforeEffect: no"})


def _raw_reads(body: str) -> list[str]:
    """Pattern reads of the raw result text in a classifier body."""
    import re

    return re.findall(r"\.search\(content\)|in content\.lower\(\)|content\.startswith\(\"Safety:\"\)", body)


def test_the_classifier_reads_no_quoted_data():
    """The class: no wording check in ``classify_tool_result`` reads the raw
    result text; it reads the tool's own words. A planted old body is caught
    (the control)."""
    import inspect

    from kazma_core.agent.tool_loop_breaker import classify_tool_result

    assert _raw_reads('if _SILENT_DEATH.search(content):\n    if "x" in content.lower():')
    body = inspect.getsource(classify_tool_result)
    assert _raw_reads(body) == []
    assert "outside_fences(content)" in body


class _PlanAdapter:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.edits: list[tuple[str, str]] = []

    async def plan_send(self, target, text):
        self.sent.append(text)
        return "m1"

    async def plan_edit(self, target, message_id, text):
        self.edits.append((message_id, text))
        return True


class _PlanManager:
    def __init__(self) -> None:
        self.adapter = _PlanAdapter()
        self.out: list[str] = []

    def adapter_named(self, platform):
        return self.adapter

    async def send(self, message):
        self.out.append(message.text)
        return True


@pytest.mark.asyncio
async def test_a_paused_turn_s_plan_message_is_edited_to_its_end(runtime_on):
    """On Telegram the plan stayed on "1 running, the rest pending" after the
    turn paused for an approval and finished in the resume (live burn-in,
    2026-12-09). The paused turn parks its plan message; the resume edits
    that same message to the task's end. Without the parked plan nothing is
    edited (the control)."""
    import time

    from kazma_core.agent.task_ledger import LedgerStep, get_ledger_store
    from kazma_gateway.agent_handler import hitl
    from kazma_gateway.agent_handler.plan_message import PlanMessage, park_plan, parked_plan

    for parks in (True, False):
        tid = f"t-plan-resume-{parks}"
        store = get_ledger_store()
        led = store.get_or_create(tid)
        led.task_id, led.task_state = f"task-{tid}", "running"
        led.steps = [LedgerStep(text="Clock", status="running", id="s1", kind="read"),
                     LedgerStep(text="Summary", status="pending", id="s2", kind="synthesis")]
        store.save(led)
        manager = _PlanManager()
        plan = PlanMessage(manager, platform="telegram", ctx={"chat_id": "1"}, thread_id=tid,
                           lang="en", since=time.time() - 1)
        await plan.push(finished=True, waiting=True)
        assert len(manager.adapter.sent) == 1
        if parks:
            park_plan(plan)
        led = store.active_for(tid)
        for step in led.steps:
            step.status = "done"
        led.task_state = "done"
        led.complete()
        store.save(led)
        await hitl._deliver_resume(
            manager, platform="telegram", target_id="telegram:1", ctx={"chat_id": "1"},
            thread_id=tid, result_state={"messages": [{"role": "assistant", "content": "All done."}]},
            chained=None, fallback_text="Approved.",
        )
        if parks:
            assert manager.adapter.edits, "the parked plan message was not edited"
            message_id, text = manager.adapter.edits[-1]
            assert message_id == "m1" and "Running" not in text and "Pending" not in text, text
            assert parked_plan(tid) is None
        else:
            assert manager.adapter.edits == []


def test_every_pause_parks_the_plan_and_every_resume_continues_it():
    """The class: each HITL pause exit of the chat-app turn parks its plan
    message, and the resume runner and its delivery use it."""
    graph_src = (ROOT / "kazma-gateway/kazma_gateway/agent_handler/graph.py").read_text(encoding="utf-8")
    pauses = graph_src.count("await _persist_hitl_pause(")
    assert pauses >= 2 and graph_src.count("await _park_plan_at_pause(_plan_msg)") == pauses
    hitl_src = (ROOT / "kazma-gateway/kazma_gateway/agent_handler/hitl.py").read_text(encoding="utf-8")
    run = hitl_src[hitl_src.index("async def _run_resume("):hitl_src.index("async def _deliver_resume(")]
    deliver = hitl_src[hitl_src.index("async def _deliver_resume("):hitl_src.index("CHAT_APP_PLATFORMS = ")]
    assert "parked_plan(thread_id)" in run and "take_plan(thread_id)" in deliver
