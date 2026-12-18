"""When the repeat card asks (the run-5 review).

The card stays the only way an action outside Kazma that might repeat an
earlier one runs (``effect_journal.Fence.asks``), and it asks only where a
call can repeat the earlier work:

* **Unknown outcome** (a started receipt, a result its tool reported
  unknown, a swarm job a restart cut): every later call of the same tool in
  the thread and space asks, wherever it goes and however it is worded. The
  guard outlives a forget of its turn and the 90-day prune, with no words.
* **Done**: only a replay of the same work -- the same turn (resumed after a
  restart), the same plan task and step, the same scheduled occurrence (held
  there), a re-run of the same delegated job. There, where a call goes is
  read as a set of receivers with the tool's defaults filled in: a cc added
  or one recipient dropped is the same person.
* A new turn that continues no plan asks nothing about earlier done actions.

Also: the receipts' answers are a space's rows; each declared destination
field is a parameter of its tool; a plain Approve is never recorded as
"again" on receipts its card did not show; a chat app's task grant is no
answer; the CLI's own "y" counts under Spaces; the receipts file is made once
under many first calls.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from contextlib import closing
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent import effect_journal as journal
from kazma_core.agent import task_ledger as tl

from tests.test_outside_actions_run_once import (  # noqa: F401 - card_world is a fixture
    _POST,
    _answers,
    _card,
    _people,
    _press,
    _said_to_model,
    _say,
    card_world,
    hold_the_step,
)


@pytest.fixture(autouse=True)
def _steps_hold_their_calls(monkeypatch):
    """Each turn's state holds its step's calls, as the tool worker's does
    (``hold_the_step``; the review-6 finding H1)."""
    hold_the_step(monkeypatch)


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """An isolated data folder and plan store; returns a saver of the plan."""
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)

    def save(*steps: tl.LedgerStep) -> tl.TaskLedgerStore:
        assert store.save(tl.TaskLedger(thread_id="t", task_id="plan", task_state="running", steps=list(steps)))
        return store

    return save


def _turn(uid: str, iteration: int = 1, *, said: str = "", live: bool = False, thread: str = "t",
          space: str = "") -> dict[str, Any]:
    """A person's turn; *live*: it continues the chat's plan."""
    state: dict[str, Any] = {"thread_id": thread, "created_at": uid, "turn_uid": uid, "iteration": iteration}
    if said:
        state["messages"] = [{"role": "user", "content": said}]
    if live:
        state["turn_tasks"] = {"turn": uid, "live": ["plan"]}
    if space:
        state["tenant_id"] = space
    return state


def _call(cid: str, name: str) -> dict[str, Any]:
    return {"id": cid, "name": name}


def _restart(monkeypatch) -> None:
    monkeypatch.setattr(journal, "_PROCESS", "the-next-process")


async def _run(executor: Any, state: dict[str, Any], cid: str, args: dict[str, Any], name: str):
    try:
        return await journal.execute_effect(executor, state, _call(cid, name), args)
    except journal.EffectUncertain:
        return "HELD"


_EMAIL = {"to": "bob@example.org", "subject": "Invoice", "body": "Attached."}


# ── 1. an unknown outcome: every later call of its tool asks ────────────────


async def _unknown_then(executor, name, first, second, monkeypatch, *, said="post it"):
    """Turn one: *first* times out (unknown); the person is told a card asks
    before it runs again. Restart. Turn two (a new turn, no plan) calls
    *second*: (what the person was told, the card, turn two's result)."""
    from kazma_core.agent.unknown_outcome import unknown_outcome_answer

    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", said=said), _call("a", name), first)
    told = unknown_outcome_answer(name, first, "timeout", user_text=said)
    _restart(monkeypatch)
    two = _turn("two", said=said)
    card = journal.repeat_of(two, _call("b", name), second)
    return told, card, await _run(executor, two, "b", second, name)


_UNKNOWN_THEN_ANY = [
    # calls naming no destination
    ("github_create_issue", {"title": "Crash on start", "body": "Steps."}, None),
    ("x_post", {"text": "We launch today!", "proposal_id": "p-1"}, None),
    ("send_file", {"file_path": "report.pdf", "caption": "The report"}, None),
    ("x_upload_media", {"file_path": "chart.png"}, None),
    ("create_event", {"summary": "Board review", "start": "2027-01-03T10:00"}, None),
    # the same place written another way
    ("send_message", {"target_id": "42", "text": "Your code is 1234"},
     {"target_id": "42", "backend": "telegram", "text": "Your code is 1234"}),
    ("email_send", _EMAIL, {**_EMAIL, "cc": "alice@example.org"}),
    ("email_send", {**_EMAIL, "to": ["bob@example.org", "sara@example.org"]}, _EMAIL),
    ("git_push", {"branch": "main"}, {"remote": "origin", "branch": "main"}),
    # another place altogether, and an MCP server's own field names
    ("email_send", _EMAIL, {**_EMAIL, "to": "sara@example.org", "subject": "Hello"}),
    ("mcp__stripe__create_refund", {"payment_intent": "pi_123", "amount": 500}, None),
]


@pytest.mark.parametrize(("name", "first", "second"), _UNKNOWN_THEN_ANY,
                         ids=[f"{n}-{i}" for i, (n, _a, _b) in enumerate(_UNKNOWN_THEN_ANY)])
async def test_an_unknown_outcome_asks_every_later_call_of_its_tool(plan, monkeypatch, name, first, second):
    """The run-5 review: a call naming no destination, or the same place
    written another way (a default written out, a cc added, one recipient
    dropped), ran again in a later turn with no card -- after the person was
    told a card would ask."""
    from kazma_ui.i18n import t

    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "done"}]))
    told, card, out = await _unknown_then(executor, name, first, second if second is not None else first,
                                          monkeypatch)
    assert t("task.unknown_outcome.card_asks", "en") in told
    assert card is not None and card.kind == "unknown" and card.answers == journal.UNKNOWN_ANSWERS
    assert out == "HELD" and executor.execute.await_count == 1


async def test_control_an_unknown_outcome_asks_nothing_of_another_tool_thread_or_space(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()] + [{"content": "sent"}] * 3))
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", space="space-a"), _call("a", "email_send"), _EMAIL)
    _restart(monkeypatch)
    await _run(executor, _turn("two", space="space-a"), "b", {"target_id": "telegram:1", "text": "hi"},
               "send_message")
    await _run(executor, _turn("two", thread="another-chat", space="space-a"), "c", _EMAIL, "email_send")
    await _run(executor, _turn("two", space="space-b"), "d", _EMAIL, "email_send")
    assert executor.execute.await_count == 4


async def test_the_card_names_the_earlier_place_only_when_it_is_this_one(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one"), _call("a", "email_send"), _EMAIL)
    same = journal.repeat_of(_turn("two"), _call("b", "email_send"), {**_EMAIL, "cc": "alice@example.org"})
    other = journal.repeat_of(_turn("two"), _call("b", "email_send"), {**_EMAIL, "to": "sara@example.org"})
    assert same.destination == "bob@example.org; alice@example.org" and other.destination == ""


# ── 2. done: asked only where the same work can be replayed ─────────────────


_SAME_WORK_OTHER_FORM = [
    ("send_message", {"target_id": "42", "text": "Your code is 1234"},
     {"target_id": "42", "backend": "telegram", "text": "Your code is 1234"}),
    ("send_message", {"target_id": "telegram:42", "text": "a"}, {"target_id": "42", "backend": "telegram", "text": "b"}),
    ("email_send", _EMAIL, {**_EMAIL, "cc": "alice@example.org"}),
    ("email_send", {**_EMAIL, "to": ["bob@example.org", "sara@example.org"]}, {**_EMAIL, "body": "Sent again."}),
    ("git_push", {"branch": "main"}, {"remote": "origin", "branch": "main"}),
    ("github_follow", {"users": ["alice", "bob"]}, {"users": "bob"}),
    ("mcp__slack__send_message", {"channelId": "C1", "text": "hi"}, {"channel_id": "C1", "text": "hello"}),
]


@pytest.mark.parametrize(("name", "first", "second"), _SAME_WORK_OTHER_FORM,
                         ids=[f"{n}-{i}" for i, (n, _a, _b) in enumerate(_SAME_WORK_OTHER_FORM)])
async def test_a_resumed_turn_s_replay_asks_however_its_place_is_written(plan, monkeypatch, name, first, second):
    """The same turn, resumed after a restart whose checkpoint lost the first
    result: the call may replay it -- asked, however its place is written."""
    executor = Mock(execute=AsyncMock(return_value={"content": "done"}))
    await _run(executor, _turn("one"), "a", first, name)
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    card = journal.repeat_of(resumed, _call("b", name), second)
    assert card is not None and card.kind == "done"
    held = await _run(executor, resumed, "b", second, name)
    assert held["not_run"] and held["refused"] and executor.execute.await_count == 1


@pytest.mark.parametrize(("name", "first", "second"), [
    ("email_send", _EMAIL, {**_EMAIL, "to": "sara@example.org"}),
    ("send_message", {"target_id": "42", "text": "a"}, {"target_id": "42", "backend": "discord", "text": "a"}),
    ("git_push", {"branch": "main"}, {"remote": "upstream", "branch": "main"}),
    ("mcp__slack__send_message", {"channelId": "C1", "text": "hi"}, {"channelId": "C2", "text": "hi"}),
    ("x_post", {"text": "Launch"}, {"text": "Launch", "reply_to_id": "123"}),
])
async def test_control_a_resumed_turn_s_call_to_another_place_runs(plan, monkeypatch, name, first, second):
    executor = Mock(execute=AsyncMock(return_value={"content": "done"}))
    await _run(executor, _turn("one"), "a", first, name)
    _restart(monkeypatch)
    assert journal.repeat_of(_turn("one", 2), _call("b", name), second) is None
    await _run(executor, _turn("one", 2), "b", second, name)
    assert executor.execute.await_count == 2


async def test_a_plan_step_continued_in_a_later_turn_asks_and_its_next_step_does_not(plan):
    """The same plan task and step is the same work; the plan's next step is
    new work, even to the same person."""
    store = plan(tl.LedgerStep("Email Bob the invoice", id="s1", kind="external", status="running"),
                 tl.LedgerStep("Email Bob the receipt", id="s2", kind="external", status="pending"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one", live=True), "a", _EMAIL, "email_send")
    held = await _run(executor, _turn("two", said="continue", live=True), "b", _EMAIL, "email_send")
    assert held["not_run"] and executor.execute.await_count == 1
    ledger = store.active_for("t")
    ledger.steps[0].status, ledger.steps[1].status = "done", "running"
    assert store.save(ledger)
    receipt = {**_EMAIL, "subject": "Receipt"}
    assert journal.repeat_of(_turn("three", live=True), _call("c", "email_send"), receipt) is None
    await _run(executor, _turn("three", said="continue", live=True), "c", receipt, "email_send")
    assert executor.execute.await_count == 2


async def test_a_scheduled_retry_to_the_same_chat_written_another_way_is_held(plan, monkeypatch):
    """The run-5 review: the retry wrote the chat with its default backend,
    and the digest went out twice."""
    due = "job-9@2027-01-04T07:00:00+00:00"
    executor = Mock(execute=AsyncMock(return_value={"content": "delivered"}))
    fire1 = {"thread_id": "cron-job-9", "created_at": "f1", "turn_uid": "f1", "iteration": 1,
             "scheduled_occurrence": due}
    await _run(executor, fire1, "a", {"target_id": "42", "text": "Good morning! 3 meetings today."}, "send_message")
    _restart(monkeypatch)
    fire2 = {**fire1, "created_at": "f2", "turn_uid": "f2"}
    held = await _run(executor, fire2, "b", {"target_id": "42", "backend": "telegram",
                                             "text": "Good morning! You have 3 meetings."}, "send_message")
    assert executor.execute.await_count == 1 and held["scheduled"] and held["not_run"]
    # Control: the next occurrence sends.
    nxt = {**fire1, "created_at": "f3", "turn_uid": "f3", "scheduled_occurrence": "job-9@2027-01-05T07:00:00+00:00"}
    await _run(executor, nxt, "c", {"target_id": "42", "text": "Good morning!"}, "send_message")
    assert executor.execute.await_count == 2


# ── 3. how often the card asks ─────────────────────────────────────────────


async def test_rate_five_different_emails_to_one_person_in_five_ordinary_turns_ask_none(plan):
    """The run-5 review measured 4 cards of 5 (every later turn's new email
    to the same person, for 90 days). The target: none."""
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    asked = 0
    for i in range(5):
        state = _turn(f"turn-{i}", said=f"email bob about topic {i}")
        args = {"to": "bob@example.org", "subject": f"Topic {i}", "body": f"Notes about topic {i}."}
        asked += journal.repeat_of(state, _call(f"c{i}", "email_send"), args) is not None
        await _run(executor, state, f"c{i}", args, "email_send")
    assert asked == 0 and executor.execute.await_count == 5


async def test_rate_a_restarted_turn_s_replay_always_asks(plan, monkeypatch):
    """The target: always. Five turns, each sent once and cut by a restart
    before its checkpoint held the result; each turn's replay asks."""
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    asked = 0
    for i in range(5):
        args = {"to": "bob@example.org", "subject": f"Topic {i}", "body": f"Notes about topic {i}."}
        await _run(executor, _turn(f"turn-{i}"), f"a{i}", args, "email_send")
        monkeypatch.setattr(journal, "_PROCESS", f"process-{i}")
        resumed = _turn(f"turn-{i}", 2)
        asked += journal.repeat_of(resumed, _call(f"b{i}", "email_send"), args) is not None
        assert (await _run(executor, resumed, f"b{i}", args, "email_send"))["not_run"]
    assert asked == 5 and executor.execute.await_count == 5


async def test_control_a_deliberate_second_send_in_the_same_turn_runs(plan):
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    one = _turn("one", 1, said="email bob the agenda, then the minutes")
    await _run(executor, one, "a", {**_EMAIL, "subject": "Agenda"}, "email_send")
    two = {**_turn("one", 2), journal.SEEN_KEY: json.loads(json.dumps(one[journal.SEEN_KEY]))}
    assert journal.repeat_of(two, _call("b", "email_send"), {**_EMAIL, "subject": "Minutes"}) is None
    await _run(executor, two, "b", {**_EMAIL, "subject": "Minutes"}, "email_send")
    assert executor.execute.await_count == 2


# ── 4. where a call goes: MCP fields, and the declared fields are real ─────


_MCP = [
    ("mcp__linear__create_issue", {"teamId": "TEAM-1", "title": "Bug"}),
    ("mcp__linear__create_comment", {"issueId": "ISS-9", "body": "Fixed"}),
    ("mcp__discord__send_message", {"channelId": "123456", "message": "hello"}),
    ("mcp__telegram__send_message", {"chatId": "42", "text": "hello"}),
    ("mcp__atlassian__jira_add_comment", {"issue_key": "PROJ-7", "comment": "Done"}),
    ("mcp__stripe__create_refund", {"payment_intent": "pi_123", "amount": 500}),
    ("mcp__google_calendar__create_event", {"calendarId": "primary", "summary": "Sync"}),
    ("mcp__trello__add_card", {"listId": "L1", "name": "Card"}),
]


@pytest.mark.parametrize(("name", "args"), _MCP, ids=[n.split("__", 2)[2] + "@" + n.split("__")[1] for n, _ in _MCP])
def test_an_mcp_write_names_where_it_goes(name, args):
    """The run-5 review: an MCP server's own names (``teamId``, ``issue_key``,
    ``payment_intent``...) read as naming no destination."""
    from kazma_core.agent.outside_request import destination_key, destination_text
    from kazma_core.safety.side_effects import Reach, is_read_only, reach

    assert not is_read_only(name) and reach(name) == Reach.OUTSIDE
    assert destination_key(name, args) and destination_text(name, args)
    # Any spelling of the field is the same field.
    snake = {"".join("_" + c.lower() if c.isupper() else c for c in k): v for k, v in args.items()}
    assert destination_key(name, snake) == destination_key(name, args)


def test_control_snake_case_mcp_fields_are_read_and_another_value_is_another_place():
    from kazma_core.agent.outside_request import destination_key

    assert destination_key("mcp__slack__slack_post_message", {"channel_id": "C1", "text": "hi"})
    assert destination_key("mcp__slack__slack_post_message", {"channel_id": "C1"}) != destination_key(
        "mcp__slack__slack_post_message", {"channel_id": "C2"})
    assert destination_key("mcp__x__y", {"text": "hi"}) == ""


#: Tools a destination is declared for with no function of their own in this
#: install, and why.
_NO_FUNCTION_HERE = {
    "code_exec": "a tier entry of the code-execution family; its calls are python_exec's",
}


def _tool_parameters() -> dict[str, set[str]]:
    """Every registered tool's parameters, and every native skill tool's."""
    import importlib
    import inspect
    from pathlib import Path

    import kazma_skills.native as native
    from kazma_core.agent.tool_registry import LocalToolRegistry

    found: dict[str, set[str]] = {}
    for definition in LocalToolRegistry(include_builtins=True).get_tool_definitions():
        function = definition.get("function", definition)
        found[function["name"]] = set((function.get("parameters") or {}).get("properties") or {})
    # Every skill folder with tools, a package or not.
    for folder in sorted(p for root in native.__path__ for p in Path(root).iterdir() if (p / "tools.py").is_file()):
        tools = importlib.import_module(f"kazma_skills.native.{folder.name}.tools")
        for name, function in inspect.getmembers(tools, inspect.isfunction):
            if name not in found and function.__module__ == tools.__name__:
                found[name] = set(inspect.signature(function).parameters)
    return found


def _undeclared_fields(destinations: dict[str, tuple[str, ...]], parameters: dict[str, set[str]]) -> dict:
    return {tool: [f for f in fields if f not in parameters.get(tool, set())]
            for tool, fields in destinations.items()
            if fields and tool not in _NO_FUNCTION_HERE
            and (tool not in parameters or any(f not in parameters[tool] for f in fields))}


def test_every_declared_destination_field_is_a_parameter_of_its_tool():
    """The run-5 review: create_event declared "attendees", which the
    calendar tool does not take (an event's guests were never read), and
    email_send declared "bcc"."""
    from kazma_core.safety.side_effects import DESTINATIONS

    assert _undeclared_fields(DESTINATIONS, _tool_parameters()) == {}


def test_control_a_planted_field_the_tool_does_not_take_fails_the_gate():
    from kazma_core.safety.side_effects import DESTINATIONS

    planted = {**DESTINATIONS, "create_event": ("attendees",), "email_send": ("to", "cc", "bcc")}
    assert _undeclared_fields(planted, _tool_parameters()) == {"create_event": ["attendees"],
                                                               "email_send": ["bcc"]}


# ── 5. a swarm job a restart cut ────────────────────────────────────────────


class _Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def register(self, *args: Any, **kwargs: Any):
        def wrap(fn):
            self.tools[fn.__name__] = fn
            return fn
        return wrap


class _Engine:
    worker_names = ["probe"]

    def __init__(self) -> None:
        self.tasks: list[Any] = []

    async def dispatch(self, task: Any) -> None:
        self.tasks.append(task)

    def register_task_handle(self, *_: Any) -> None:
        pass

    def unregister_task_handle(self, *_: Any) -> None:
        pass


@pytest.fixture
def swarm(plan, monkeypatch):
    """The real ``dispatch_swarm`` tool on an engine that keeps the jobs it
    is given, and the job store's answers (*jobs*, by job id)."""
    import kazma_core.swarm as swarm_pkg
    import kazma_core.swarm.single_operator as single
    from kazma_core.agent.tool_builtins import system
    from kazma_core.swarm.task_store import TaskStore

    engine = _Engine()
    monkeypatch.setattr(swarm_pkg, "get_swarm_engine", lambda: engine)
    monkeypatch.setattr(single, "swarm_write_refusal", lambda: "")
    jobs: dict[str, Any] = {}
    monkeypatch.setattr(TaskStore, "get_task", lambda self, task_id: jobs.get(task_id))
    registry = _Registry()
    system.register_system_tools(registry)

    async def execute(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        out = await registry.tools["dispatch_swarm"](**args)
        await asyncio.sleep(0)
        return {"content": out}

    return SimpleNamespace(engine=engine, jobs=jobs, dispatcher=Mock(execute=execute))


def _worker_state(job: Any) -> dict[str, Any]:
    """The state the job's worker keys its receipts by (``swarm.worker``)."""
    from kazma_core.swarm.blackboard import SwarmDispatchContext
    from kazma_core.swarm.worker import _effect_state_for

    context = SwarmDispatchContext("", metadata=dict(job.metadata), task_id=job.id)
    return {**_effect_state_for(f"swarm-probe-{job.id}", context), "iteration": 1}


_BRIEF = {"prompt": "Research the market and email Bob the brief", "worker": "probe"}


async def test_a_swarm_job_a_restart_cut_asks_and_its_rerun_sees_what_the_first_run_sent(swarm, monkeypatch):
    """The run-5 review: TaskStore marked the cut job FAILED ("external
    effects may already have completed... automatic replay was refused"),
    the dispatch read as "done again" with no card, and the new job's worker
    emailed Bob a second time (its receipts were keyed by its own id)."""
    sent: list[str] = []

    async def send(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        sent.append(args["to"])
        return {"content": "sent"}

    await journal.execute_effect(swarm.dispatcher, _turn("one"), _call("d1", "dispatch_swarm"), _BRIEF)
    first = swarm.engine.tasks[-1]
    assert first.metadata["effect_scope"]
    await journal.execute_effect(Mock(execute=send), _worker_state(first), _call("w1", "email_send"), _EMAIL)
    _restart(monkeypatch)
    # What TaskStore.requeue_orphaned_running writes at start for the job the exit cut.
    swarm.jobs[first.id] = SimpleNamespace(status="failed", metadata={"execution_outcome": "unknown"})
    resumed = _turn("one", 2)
    card = journal.repeat_of(resumed, _call("d2", "dispatch_swarm"), _BRIEF)
    assert card is not None and card.kind == "unknown"
    assert await _run(swarm.dispatcher, resumed, "d2", _BRIEF, "dispatch_swarm") == "HELD"
    assert len(swarm.engine.tasks) == 1  # never dispatched again unasked
    # "Send it again": the job runs again, keyed by the first dispatch.
    assert journal.record_card_answer(resumed, _call("d2", "dispatch_swarm"), card.receipts, "again")
    await journal.execute_effect(swarm.dispatcher, resumed, _call("d2", "dispatch_swarm"), _BRIEF)
    second = swarm.engine.tasks[-1]
    assert second.id != first.id and second.metadata["effect_scope"] == first.metadata["effect_scope"]
    out = await _run(Mock(execute=send), _worker_state(second), "w1", _EMAIL, "email_send")
    assert out["not_run"] and sent == ["bob@example.org"]


async def test_control_a_job_that_did_nothing_runs_again_and_a_new_dispatch_s_worker_sends(swarm, monkeypatch):
    sent: list[str] = []

    async def send(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        sent.append(args["to"])
        return {"content": "sent"}

    await journal.execute_effect(swarm.dispatcher, _turn("one"), _call("d1", "dispatch_swarm"), _BRIEF)
    first = swarm.engine.tasks[-1]
    _restart(monkeypatch)
    swarm.jobs[first.id] = SimpleNamespace(status="failed", metadata={"execution_outcome": "none_invoked"})
    await journal.execute_effect(swarm.dispatcher, _turn("one", 2), _call("d2", "dispatch_swarm"), _BRIEF)
    second = swarm.engine.tasks[-1]
    assert second.metadata["effect_scope"] != first.metadata["effect_scope"]
    # One job's own two workers (a handoff carries the work on) both send.
    await journal.execute_effect(Mock(execute=send), _worker_state(second), _call("w1", "email_send"), _EMAIL)
    handed = {**_worker_state(second), "created_at": "swarm-target", "thread_id": _worker_state(second)["thread_id"]}
    await journal.execute_effect(Mock(execute=send), handed, _call("w2", "email_send"), _EMAIL)
    assert sent == ["bob@example.org", "bob@example.org"]


# ── 6. a plain Approve is never "again" on receipts its card did not show ──


def _flaky(monkeypatch, *, times: int) -> None:
    """The receipts read "database is locked" *times* times, then fine."""
    real = journal._EffectJournal._earlier
    calls = {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] <= times:
            raise sqlite3.OperationalError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(journal._EffectJournal, "_earlier", staticmethod(flaky))


def _unknown_post(world: Any, monkeypatch, thread: str, graph: Any) -> None:
    from kazma_core.agent import graph_tool_worker

    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    world.hang["first"] = True
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    if asyncio.run(_card(graph, thread)) is not None:  # its tier carded it
        asyncio.run(_press(graph, thread, approved=True))
    assert world.ran == []


@pytest.mark.parametrize("earlier", ["unknown", "done"])
def test_a_plain_approve_of_a_card_that_could_not_read_the_receipts_is_asked_again(card_world, monkeypatch,
                                                                                  earlier):
    """The run-5 review: the card pass could not read the receipts (one
    "database is locked"), the person saw an ordinary card, and its Approve
    was recorded as "again" on the receipts read at resume: the post went out
    a second time. Now that Approve is no answer about the repeat: the card is
    shown again as it is, and only its own answer runs the call."""
    from kazma_core.safety import hitl

    monkeypatch.setitem(hitl.TOOL_TIERS, "post_probe", "danger")  # an ordinary card asks, as email_send's
    thread = card_world.thread(f"t-plain-{earlier}")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST})
    if earlier == "unknown":
        _unknown_post(card_world, monkeypatch, thread, graph)
    else:
        card_world.long_task(thread)
        asyncio.run(_say(graph, thread, "Post hello to bob"))
        asyncio.run(_press(graph, thread, approved=True))
        assert card_world.ran == ["bob@example.org"]
    ran = list(card_world.ran)
    _flaky(monkeypatch, times=1)
    asyncio.run(_say(graph, thread, "continue"))
    plain = asyncio.run(_card(graph, thread))
    assert plain is not None and "effect_card" not in plain and plain["always_ask"] is True
    asyncio.run(_press(graph, thread, approved=True))  # the web's Approve on the plain card
    shown = asyncio.run(_card(graph, thread))
    assert card_world.ran == ran and _answers(card_world) == []
    assert shown is not None and shown["effect_card"]["kind"] == earlier
    asyncio.run(_press(graph, thread, approved=True, effect_answer="again"))
    assert card_world.ran == [*ran, "bob@example.org"] and [a for a, _by in _answers(card_world)] == ["again"]


def test_a_call_whose_receipts_cannot_be_read_never_runs_on_a_plain_approve(card_world, monkeypatch):
    thread = card_world.thread("t-unreadable")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST})
    _unknown_post(card_world, monkeypatch, thread, graph)
    _flaky(monkeypatch, times=10_000)
    asyncio.run(_say(graph, thread, "continue"))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card["always_ask"] is True  # its tier asks nothing: carded anyway
    snap = asyncio.run(_press(graph, thread, approved=True))
    assert card_world.ran == [] and "could not be read" in _said_to_model(snap)


def test_control_with_the_receipts_read_the_repeat_card_shows_at_once(card_world, monkeypatch):
    thread = card_world.thread("t-plain-ctl")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST})
    _unknown_post(card_world, monkeypatch, thread, graph)
    asyncio.run(_say(graph, thread, "continue"))
    assert asyncio.run(_card(graph, thread))["effect_card"]["kind"] == "unknown"


@pytest.mark.parametrize("gate", ["yolo", "approvals off"])
def test_an_unknown_outcome_with_no_destination_asks_under_yolo_and_with_approvals_off(card_world, monkeypatch,
                                                                                      gate):
    """The run-5 review: a post naming no destination timed out, the person
    was told a card asks before it runs again, and "continue" ran it."""
    from kazma_core.safety import side_effects
    from kazma_core.safety.yolo import enable_yolo

    monkeypatch.setitem(side_effects.DESTINATIONS, "post_probe", ())  # as github_create_issue
    thread = card_world.thread(f"t-nodest-{gate[:3]}")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST}, hitl_on=gate == "yolo")
    if gate == "yolo":
        enable_yolo(thread, actor="web:test", force=True)
    _unknown_post(card_world, monkeypatch, thread, graph)
    asyncio.run(_say(graph, thread, "continue"))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card["effect_card"]["kind"] == "unknown" and card_world.ran == []


# ── 7. who answers: a chat app's task grant, the CLI's own "y" ─────────────


def _repeat_payload(calls: dict[str, list[str]] | None = None) -> dict[str, Any]:
    return {"type": "hitl_approval", "kind": "security", "tool": "email_send", "args": {"to": "bob@example.org"},
            "tools": [{"id": "c1", "name": "email_send", "args": {"to": "bob@example.org"}}],
            "card_notes": [{"code": "already_done", "when": "2027-01-01 09:00 UTC", "tool": "email_send",
                            "destination": "bob@example.org"}],
            "card_lang": "en", "always_ask": True, "yolo_allowed": False, "interrupt_id": "g1",
            "effect_card": {"kind": "done", "answers": ["again", "no"], "calls": calls or {"c1": ["r1"]}}}


async def test_a_chat_app_task_grant_is_no_answer_to_a_repeat_card(monkeypatch):
    """The run-5 review: "Approve for task" (every danger tool of the
    thread) answered a repeat card in a chat app; the web refuses it."""
    from kazma_gateway.agent_handler import hitl as gw_hitl
    from kazma_ui.routes_direct.misc import _repeat_answer

    monkeypatch.setattr(gw_hitl, "_payload_command_cut", lambda pending: False)
    sent: list[Any] = []
    manager = SimpleNamespace(send=AsyncMock(side_effect=lambda m: sent.append(m)))
    msg = SimpleNamespace(platform="telegram", context_metadata={"chat_id": "1"}, sender_id="1", text="")
    assert _repeat_answer(_repeat_payload(), {}, True, "tool") == (None, True)
    assert await gw_hitl._chat_approval_stopped(msg, manager, {"chat_id": "1"}, "thread-1", _repeat_payload(),
                                                approved=True, is_task_grant=True, lang="en")
    assert "only its own answers decide" in sent[-1].text
    # Control: the card's own answer, a one-time Approve, is not stopped.
    assert not await gw_hitl._chat_approval_stopped(msg, manager, {"chat_id": "1"}, "thread-1", _repeat_payload(),
                                                    approved=True, is_task_grant=False, lang="en")


def test_the_cli_and_acp_resume_names_who_answered():
    """``kazma ask`` and ACP resume through one call: it carries the
    repeat card's answerer (the run-5 review: it carried none)."""
    import ast
    import inspect

    from kazma_core.cli import ask as cli_ask

    tree = ast.parse(inspect.getsource(cli_ask._invoke_supervisor).replace("\r\n", "\n").strip("\n"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "build_resume_command"]
    assert len(calls) == 1
    spread = [k.value for k in calls[0].keywords if k.arg is None]
    assert any(isinstance(v, ast.Call) and getattr(v.func, "id", "") == "_repeat_answer_of" for v in spread)


@pytest.mark.parametrize(("decision", "answer"), [({"approved": True}, "again"),
                                                  ({"approved": False, "effect_answer": "no"}, "no")])
async def test_the_cli_s_own_answer_counts_once_spaces_is_enforced(plan, monkeypatch, decision, answer):
    """kazma ask / ACP run bound to the owner's account (spaces.machine):
    the person's own "y" is theirs, not another person's."""
    from kazma_core.agent.graph_tool_worker import _keep_repeat_answer, _repeat_answer
    from kazma_core.cli.ask import _repeat_answer_of
    from kazma_core.safety.commitment.resume import build_resume_command
    from kazma_core.spaces import identity, scope

    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    state = _turn("one", 2)
    card = journal.repeat_of(state, _call("b", "email_send"), _EMAIL)
    payload = _repeat_payload({"b": list(card.receipts)})
    monkeypatch.setattr(scope, "spaces_enforced", lambda: True)
    monkeypatch.setattr(identity, "owns_space", lambda who, space: False)
    tokens = scope.set_scope(scope.OWNER_SPACE_ID, "the-cli-account")
    try:
        cmd = build_resume_command(payload, approved=bool(decision.get("approved")), reason="cli",
                                   interrupt_id="g1", **_repeat_answer_of(payload, decision))
        said = _repeat_answer(cmd.resume, bool(cmd.resume["approved"]))
        kept = await asyncio.to_thread(_keep_repeat_answer, state, _call("b", "email_send"), card, cmd.resume, said)
        # Control: the same resume with no answerer is another person's.
        bare = build_resume_command(payload, approved=True, reason="cli", interrupt_id="g1")
        refused = await asyncio.to_thread(_keep_repeat_answer, state, _call("b", "email_send"), card,
                                          bare.resume, "again")
    finally:
        scope.reset_scope(tokens)
    assert cmd.resume["answered_by"] == "the-cli-account" and said == answer and kept and not refused
    assert _repeat_answer_of({"tool": "x"}, decision) == {}  # nothing for any other card


# ── 8. the answers are a space's rows ───────────────────────────────────────


@pytest.fixture
def world(monkeypatch, tmp_path):
    from tests._space_world import plant_world

    yield from plant_world(monkeypatch, tmp_path)


def test_a_space_s_count_export_and_erase_take_the_card_answers(world) -> None:
    """The run-5 review: tool_effect_answers had no space column and no rule,
    and the store list only constructed the receipts' store, so the walk
    never met the table -- once any outside call had made it, a space's count,
    export and erase were refused."""
    from kazma_core import paths
    from kazma_core.spaces import space_data

    from tests._space_world import A

    path = paths.data_dir() / "tool_effects.db"
    with closing(sqlite3.connect(str(path))) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {r[1] for r in conn.execute("PRAGMA table_info(tool_effect_answers)")}
    assert "tool_effect_answers" in tables and "space" in columns
    assert space_data.count_space(A)["rows"] >= 1


def test_control_a_planted_table_with_no_rule_in_the_receipts_refuses_the_count(world) -> None:
    from kazma_core import paths
    from kazma_core.spaces import space_data

    from tests._space_world import A

    with closing(sqlite3.connect(str(paths.data_dir() / "tool_effects.db"))) as conn, conn:
        conn.execute("CREATE TABLE tool_effect_notes (effect_id TEXT, note TEXT)")
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.count_space(A)
    assert refused.value.code == "unknown_table"


async def test_an_answer_carries_its_receipt_s_space(plan, monkeypatch, tmp_path):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", space="space-a"), _call("a", "email_send"), _EMAIL)
    state = _turn("two", space="space-a")
    card = journal.repeat_of(state, _call("b", "email_send"), _EMAIL)
    assert journal.record_card_answer(state, _call("b", "email_send"), card.receipts, "skip")
    with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn:
        assert conn.execute("SELECT space FROM tool_effect_answers").fetchall() == [("space-a",)]


# ── 9. the receipts file: made once; an unknown outcome's guard stays ──────


@pytest.mark.parametrize("callers", [2, 8])
def test_many_first_calls_make_the_receipts_file_once(tmp_path, callers):
    """The run-5 review: two calls of one step reaching a receipts file that
    did not exist yet asked for its WAL together, and one was refused ("Effect
    receipts require WAL support"): 13 of 40 trials."""
    failed: list[str] = []
    for trial in range(15):
        path = tmp_path / f"r{trial}" / "tool_effects.db"
        gate = threading.Barrier(callers)
        ids = frozenset(f"e{n}" for n in range(callers))  # siblings of one step: pending together

        def go(n: int, _path=path, _gate=gate) -> None:
            _gate.wait()
            try:
                fence = journal.Fence(turn_at="one", process=journal._PROCESS, seen=ids)
                journal._EffectJournal(_path).begin(f"e{n}", "h", "t", "email_send", fence=fence, outside=True)
            except Exception as exc:  # noqa: BLE001 - counted
                failed.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=go, args=(n,)) for n in range(callers)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    assert failed == []


def test_a_receipts_file_put_back_older_at_its_path_is_made_again(tmp_path):
    """Made once per file: a file replaced at the same path by an older one
    (a restore) is made again, never taken as made."""
    path = tmp_path / "tool_effects.db"
    journal._EffectJournal(path).ensure()
    for leftover in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        leftover.unlink(missing_ok=True)
    with closing(sqlite3.connect(str(path))) as conn, conn:
        conn.execute("CREATE TABLE tool_effects (effect_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, "
                     "thread_id TEXT NOT NULL, tool TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT, "
                     "started_at REAL NOT NULL, completed_at REAL)")
    fence = journal.Fence(turn_at="one", process=journal._PROCESS)
    assert journal._EffectJournal(path).begin("e1", "h", "t", "email_send", fence=fence, outside=True) is None


async def test_parallel_sends_of_one_step_on_a_fresh_install_both_go(tmp_path, monkeypatch):
    withheld = 0
    for i in range(10):
        monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / f"x{i}"))
        executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
        state = {**_turn(f"one-{i}"), "tool_calls_pending": [_call("a", "email_send"), _call("b", "email_send")]}
        outs = await asyncio.gather(
            journal.execute_effect(executor, state, _call("a", "email_send"), {"to": "a@example.org"}),
            journal.execute_effect(executor, state, _call("b", "email_send"), {"to": "b@example.org"}),
            return_exceptions=True)
        withheld += sum(isinstance(o, BaseException) for o in outs)
    assert withheld == 0


def _receipts(tmp_path) -> list[tuple]:
    with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn:
        return conn.execute("SELECT tool, state, request_hash, destination, turn_uid, result_json, space, "
                            "thread_id FROM tool_effects ORDER BY started_at").fetchall()


@pytest.mark.parametrize("how", ["reported", "started"])
@pytest.mark.parametrize("gone_by", ["forget", "prune"])
async def test_an_unknown_outcome_s_guard_outlives_forget_and_prune_with_no_words(plan, tmp_path, how, gone_by):
    """The run-5 review: a tool that reported its outcome unknown left a
    completed receipt, and forgetting its turn -- or the 90-day prune --
    removed it with its words: the same send ran in a later turn unasked."""
    first: Any = ({"content": "SMTP said 451 after DATA; PRIVATE-WORDS", "effect_uncertain": True}
                  if how == "reported" else TimeoutError())
    executor = Mock(execute=AsyncMock(side_effect=[first, {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", space="space-a"), _call("a", "email_send"), _EMAIL)
    if gone_by == "forget":
        journal.forget_turn_receipts(["t"], "one")
    else:
        journal._EffectJournal(tmp_path / "tool_effects.db").prune_completed(days=90, now=time.time() + 91 * 86400)
    [(tool, state, request_hash, destination, turn_uid, result_json, space, thread)] = _receipts(tmp_path)
    assert (tool, space, thread) == ("email_send", "space-a", "t")
    assert request_hash == "" and destination == "" and turn_uid == "" and "PRIVATE" not in str(result_json)
    card = journal.repeat_of(_turn("two", space="space-a"), _call("b", "email_send"), _EMAIL)
    assert card is not None and card.kind == "unknown" and card.destination == ""
    assert await _run(executor, _turn("two", space="space-a"), "b", _EMAIL, "email_send") == "HELD"
    assert executor.execute.await_count == 1


@pytest.mark.parametrize("gone_by", ["forget", "prune"])
async def test_control_a_done_or_answered_receipt_goes_whole(plan, tmp_path, gone_by):
    executor = Mock(execute=AsyncMock(side_effect=[{"content": "sent"}, TimeoutError()]))
    await journal.execute_effect(executor, _turn("one"), _call("a", "email_send"), _EMAIL)
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", 2), _call("b", "send_message"), {"target_id": "1"})
    state = _turn("one", 3)
    card = journal.repeat_of(state, _call("c", "send_message"), {"target_id": "1"})
    assert journal.record_card_answer(state, _call("c", "send_message"), card.receipts, "went_out")
    if gone_by == "forget":
        journal.forget_turn_receipts(["t"], "one")
    else:
        journal._EffectJournal(tmp_path / "tool_effects.db").prune_completed(days=90, now=time.time() + 91 * 86400)
    assert _receipts(tmp_path) == []


async def test_a_call_finishing_after_its_turn_was_forgotten_keeps_no_words(plan, tmp_path):
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(*_args: Any) -> dict[str, Any]:
        started.set()
        await release.wait()
        return {"content": "sent id=PRIVATE-WORDS"}

    run = asyncio.ensure_future(journal.execute_effect(Mock(execute=slow), _turn("one"), _call("a", "email_send"),
                                                       _EMAIL))
    await started.wait()
    await asyncio.to_thread(journal.forget_turn_receipts, ["t"], "one")
    release.set()
    await run
    [(_tool, state, *_rest, result_json, _space, _thread)] = _receipts(tmp_path)
    assert state == "completed" and "PRIVATE" not in str(result_json)


# ── 10. the review-6 findings, each with its control ───────────────────────


def _receipt(tmp_path: Any, effect_id: str) -> dict[str, Any]:
    with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM tool_effects WHERE effect_id = ?", (effect_id,)).fetchone()
    return dict(row) if row else {}


def _all_receipts(tmp_path: Any) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM tool_effects ORDER BY started_at")]


async def _cut(executor: Any, state: dict[str, Any], cid: str, args: dict[str, Any], name: str = "email_send"):
    """*cid* is admitted and its outcome left unknown (it timed out)."""
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, state, _call(cid, name), args)


# H1 -- the running call's own identity never counts as "covered"


@pytest.mark.parametrize("answer", ["again", "skip"])
async def test_h1_send_it_again_from_the_worker_s_state_settles_the_unknown_outcome(plan, monkeypatch, tmp_path,
                                                                                   answer):
    """The review-6 finding H1: the tool worker's state holds the step's
    calls, so at its own receipt the call answered for read as "covered":
    "Send it again" ran it, never settled the unknown outcome, and every later
    call of the tool kept asking. Control: "Skip" answers one call only."""
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    two = _turn("two")
    card = journal.repeat_of(two, _call("b", "email_send"), _EMAIL)
    assert two["tool_calls_pending"] == [_call("b", "email_send")]  # as the tool worker holds it
    assert card is not None and card.kind == "unknown"
    assert journal.record_card_answer(two, _call("b", "email_send"), card.receipts, answer)
    out = await _run(executor, two, "b", _EMAIL, "email_send")
    later = journal.repeat_of(_turn("three"), _call("c", "email_send"), {**_EMAIL, "to": "sara@example.org"})
    if answer == "again":
        assert out == {"content": "sent"} and _receipt(tmp_path, card.receipts[0])["answer"] == "again"
        assert later is None, f"a settled outcome asked a later turn's send elsewhere: {later}"
    else:
        assert out["not_run"] and executor.execute.await_count == 1
        assert later is not None and later.kind == "unknown"


@pytest.mark.parametrize("answer", ["again", "skip"])
def test_h1_on_the_graph_send_it_again_settles_and_a_new_post_elsewhere_runs(card_world, monkeypatch, answer):
    from kazma_core.agent import graph_tool_worker

    world = card_world
    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    world.hang["first"] = True
    thread = world.thread(f"t-h1-{answer}")
    graph = world.graph({"Post hello to bob": _POST, "continue": _POST,
                         "Post hello to sara": [("post_probe", {"to": "sara@example.org", "text": "hi"})]})
    asyncio.run(_say(graph, thread, "Post hello to bob"))  # hangs: its outcome is unknown
    asyncio.run(_say(graph, thread, "continue"))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card["effect_card"]["kind"] == "unknown"
    asyncio.run(_press(graph, thread, approved=answer == "again", effect_answer=answer))
    asyncio.run(_say(graph, thread, "Post hello to sara"))  # a new turn, no plan, another person
    again = asyncio.run(_card(graph, thread))
    if answer == "again":
        assert again is None and world.ran == ["bob@example.org", "sara@example.org"], (again, world.ran)
    else:
        assert again is not None and again["effect_card"]["kind"] == "unknown" and world.ran == []


# M1 -- only an outside receipt makes a later call ask


async def test_m1_a_local_command_s_unknown_outcome_never_cards_a_later_outside_one(plan, monkeypatch, tmp_path):
    """The review-6 finding M1: a ``pytest -q`` that timed out carded every
    later ``git push`` of the chat as a possible repeat."""
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "pushed"}]))
    await _cut(executor, _turn("one", said="run the tests"), "a", {"command": "pytest -q"}, "shell_exec")
    _restart(monkeypatch)
    two, push = _turn("two", said="push it"), {"command": "git push origin main"}
    assert journal.repeat_of(two, _call("b", "shell_exec"), push) is None
    assert await _run(executor, two, "b", push, "shell_exec") == {"content": "pushed"}
    assert [r["reach"] for r in _all_receipts(tmp_path)] == ["local", "outside"]


@pytest.mark.parametrize("old", [False, True], ids=["outside-command", "old-schema-row"])
async def test_m1_control_an_outside_or_old_receipt_still_asks_and_keeps_its_reach(plan, monkeypatch, tmp_path,
                                                                                  old):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    await _cut(executor, _turn("one"), "a", {"command": "curl -X POST https://api.example.com/x"}, "shell_exec")
    if old:  # a receipt from before the column: its reach is not known, so it is outside
        with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn, conn:
            conn.execute("UPDATE tool_effects SET reach = ''")
    journal.forget_turn_receipts(["t"], "one")  # the guard stays with no words, its reach kept
    _restart(monkeypatch)
    card = journal.repeat_of(_turn("two"), _call("b", "shell_exec"), {"command": "git push origin main"})
    assert card is not None and card.kind == "unknown"
    [row] = _all_receipts(tmp_path)
    assert row["reach"] == ("" if old else "outside") and row["request_hash"] == ""


# M2 -- a writer is asked about their own receipts; only they or the owner answer


async def test_m2_another_writer_is_asked_about_their_own_receipts_and_answers_none_of_another_s(
        plan, monkeypatch, tmp_path):
    """The review-6 finding M2: in a shared chat, another member's call was
    carded about the first member's unknown send, and that member's "It went
    out" settled it for the first."""
    from kazma_core.spaces import scope

    _people(monkeypatch, "shared")
    monkeypatch.setattr(scope, "_enforced", True)
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    with scope.bind_scope("shared", "asker"):
        await _cut(executor, _turn("one", space="shared"), "a", _EMAIL)
    _restart(monkeypatch)
    [first] = _all_receipts(tmp_path)
    assert first["person"] == "asker"
    carol = {**_EMAIL, "to": "carol@example.org"}
    with scope.bind_scope("shared", "member"):
        two = _turn("two", space="shared")
        assert journal.repeat_of(two, _call("b", "email_send"), carol) is None  # its own receipts only
        assert await _run(executor, two, "b", carol, "email_send") == {"content": "sent"}
        taken = journal.record_card_answer(two, _call("x", "email_send"), [first["effect_id"]], "went_out",
                                           by="member")
    assert not taken and taken.why == "not_yours"
    # A call that names nobody (no one bound) is read against every receipt.
    nobody = journal.repeat_of(_turn("four", space="shared"), _call("d", "email_send"), carol)
    assert nobody is not None and nobody.receipts == (first["effect_id"],)
    journal.forget_turn_receipts(["t"], "one")  # its guard keeps whose it was, as an id: no words
    assert _receipt(tmp_path, first["effect_id"])["person"] == "asker"
    with scope.bind_scope("shared", "asker"):
        three = _turn("three", space="shared")
        card = journal.repeat_of(three, _call("c", "email_send"), _EMAIL)
        assert card is not None and card.kind == "unknown" and card.receipts == (first["effect_id"],)
        # The space's owner answers it too (spaces.approvals.answer_refusal, own=True).
        assert journal.record_card_answer(three, _call("c", "email_send"), card.receipts, "skip", by="owner")


async def test_m2_control_with_spaces_off_every_call_of_the_chat_asks_as_before(plan, monkeypatch):
    from kazma_core.spaces import scope

    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    with scope.bind_scope("shared", "asker"):
        await _cut(executor, _turn("one", space="shared"), "a", _EMAIL)
    _restart(monkeypatch)
    with scope.bind_scope("shared", "member"):
        card = journal.repeat_of(_turn("two", space="shared"), _call("b", "email_send"),
                                 {**_EMAIL, "to": "carol@example.org"})
    assert card is not None and card.kind == "unknown"


# L1 -- forgetting a chat closes its cut turn: Continue never replays a done send


@pytest.fixture
def cut_turn(plan, monkeypatch):
    """Turn one sent to Bob (done) and to Sara (its outcome unknown); a
    restart lost the tool node's checkpoint, so its step is still pending.
    Continue drives the chat app's turn from that checkpoint: the step's
    calls run again (``_continuer``, as the gateway's)."""
    from kazma_core.memory import forget
    from kazma_ui import turn_resume
    from kazma_ui.active_turns import unregister_turn

    pending = [_call("a", "email_send"), _call("b", "email_send")]
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    state = {**_turn("one"), "tool_calls_pending": pending}
    world = SimpleNamespace(executor=executor, pending=pending, continued=[])

    async def continuer(**kwargs: Any) -> None:
        world.continued.append(kwargs["thread_id"])
        resumed = {**_turn("one"), "tool_calls_pending": pending}
        for call, args in zip(pending, (_EMAIL, {**_EMAIL, "to": "sara@example.org"}), strict=True):
            await _run(executor, resumed, call["id"], args, "email_send")

    async def setup() -> turn_resume.CutTurn:
        await journal.execute_effect(executor, state, pending[0], _EMAIL)
        executor.execute.side_effect = [TimeoutError()]
        await _cut(executor, state, "b", {**_EMAIL, "to": "sara@example.org"})
        executor.execute.side_effect = None
        _restart(monkeypatch)
        return turn_resume.CutTurn(thread_id="t", at=time.time(), next=("tool_worker",), platform="telegram",
                                   target="telegram:1", unknown=["email_send"], turn_uid="one",
                                   started=time.time() - 60)

    monkeypatch.setattr(turn_resume, "_continuer", continuer)
    monkeypatch.setattr(turn_resume, "_whose_turn_goes_on", AsyncMock(return_value=(None, "")))
    monkeypatch.setattr(forget, "rewind_memory", AsyncMock())  # memory past the request: not this test's
    world.setup = setup
    world.graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(
        values={"messages": [], **_turn("one")}, next=("tool_worker",), tasks=[])), aupdate_state=AsyncMock())
    yield world
    turn_resume._left.pop("t", None)
    unregister_turn("t")


def _forget_the_chat() -> None:
    """What ``forget.forget_chat`` leaves that this reads: its journal entry
    naming the chat's keys, and its receipts gone."""
    from kazma_core.memory import forget_journal
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    forget_journal.append("chat", tenant_id=OWNER_SPACE_ID, session_key="t",
                          detail=forget_journal.chat_detail(["t"], []))
    journal.forget_thread_receipts("t")


async def _settle() -> None:
    from kazma_ui.active_turns import get_active_turn

    task = get_active_turn("t")
    if task is not None:
        await task


def _abandoned(graph: Any) -> bool:
    return any((c.args[1] or {}).get("task_status") == "abandoned" for c in graph.aupdate_state.await_args_list)


@pytest.mark.parametrize("order", ["forget, then the start pass", "the start pass offers it, forget, Continue"])
async def test_l1_forgetting_the_chat_closes_its_cut_turn_in_either_order(cut_turn, monkeypatch, order):
    """The review-6 finding L1: the person forgot the chat while its cut
    turn was offered; Continue replayed the step, and the send to Bob -- its
    receipt taken by the forget -- went a second time."""
    from kazma_ui import turn_resume

    world = cut_turn
    turn = await world.setup()
    monkeypatch.setattr(turn_resume, "_resume_runtime_tasks", AsyncMock(return_value=0))
    monkeypatch.setattr(turn_resume, "_find_cut_turns", AsyncMock(return_value=[turn]))
    if order.startswith("forget"):
        _forget_the_chat()
        assert await turn_resume._resume_pass(world.graph, object(), {"t"}, set()) == 0
        assert "t" not in turn_resume.cut_turns()  # never offered
        started, words = await turn_resume.continue_turn(world.graph, turn)  # a Continue of it anyway
    else:
        await turn_resume._resume_pass(world.graph, object(), {"t"}, set())
        assert "t" in turn_resume.cut_turns()  # offered: Continue or Close
        _forget_the_chat()
        started, words = await turn_resume.continue_turn(world.graph, turn_resume.cut_turns()["t"])
    assert not started and "forgotten" in words and "t" not in turn_resume.cut_turns()
    await _settle()
    assert world.continued == [] and _abandoned(world.graph)
    assert world.executor.execute.await_count == 2, "the cut step's done send to Bob went again"


async def test_l1_a_forget_journal_that_cannot_be_read_holds_the_turn_unclosed(cut_turn, monkeypatch):
    from kazma_core.memory import forget_journal
    from kazma_ui import turn_resume

    world = cut_turn
    turn = await world.setup()
    turn_resume._left["t"] = turn

    def locked(*_a: Any, **_k: Any) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(forget_journal, "forgotten_since", locked)
    started, words = await turn_resume.continue_turn(world.graph, turn)
    await _settle()
    assert not started and "could not be read" in words and "t" in turn_resume.cut_turns()
    assert world.continued == [] and not _abandoned(world.graph) and world.executor.execute.await_count == 2


async def test_l1_control_without_a_forget_continue_replays_the_receipt_and_sends_nothing(cut_turn):
    from kazma_ui import turn_resume

    world = cut_turn
    turn = await world.setup()
    started, _words = await turn_resume.continue_turn(world.graph, turn)
    await _settle()
    assert started and world.continued == ["t"] and not _abandoned(world.graph)
    assert world.executor.execute.await_count == 2  # Bob's receipt answered; Sara's unknown outcome held


# L2 -- an answer whose receipts were forgotten while the card waited


async def test_l2_a_no_after_the_receipts_were_forgotten_is_the_call_s_own_decision(plan, monkeypatch):
    """The review-6 finding L2: the chat was forgotten while the card waited;
    the No was kept nowhere, and the worker said it came from someone whose
    task it is not. Now it is the call's own decision: its replay never runs.
    Control: "Do this one too" has nothing left to repeat, and runs."""
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    card = journal.repeat_of(resumed, _call("b", "email_send"), _EMAIL)
    assert card is not None and card.kind == "done"
    journal.forget_thread_receipts("t")  # the chat is forgotten while the card waits
    asked = {**_call("b", "email_send"), "arguments": _EMAIL}  # the call as the tool worker holds it
    kept = journal.record_card_answer(resumed, asked, card.receipts, "no")
    assert kept and kept.decided and kept.why == journal.ANSWER_GONE
    out = await _run(executor, resumed, "b", _EMAIL, "email_send")  # its replay
    assert out["not_run"] and out["forgotten"] and executor.execute.await_count == 1
    again = journal.record_card_answer(resumed, _call("c", "email_send"), card.receipts, "again")
    assert not again and again.why == journal.ANSWER_GONE
    assert await _run(executor, resumed, "c", _EMAIL, "email_send") == {"content": "sent"}


@pytest.mark.parametrize(("answer", "runs"), [("no", False), ("again", True)])
def test_l2_on_the_graph_the_answer_is_worded_by_its_real_cause(card_world, answer, runs):
    from kazma_ui.i18n import t

    thread = card_world.thread(f"t-l2-{answer}")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, "Post it again": _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "Post it again"))
    assert asyncio.run(_card(graph, thread))["effect_card"]["kind"] == "done"
    journal.forget_thread_receipts(thread)
    snap = asyncio.run(_press(graph, thread, approved=runs, effect_answer=answer))
    said = _said_to_model(snap)
    assert card_world.ran == ["bob@example.org"] * (2 if runs else 1)
    assert "did not come from the person" not in said
    if not runs:
        assert t("task.repeat_answer.forgotten", "en", tool="post_probe") in said


# L3 -- every store read on the card path fails closed


@pytest.mark.parametrize("store", ["swallowing", "raising"])
def test_l3_a_plan_store_that_cannot_be_read_is_a_repeat_unread(plan, monkeypatch, tmp_path, store):
    """The review-6 finding L3: the plan was read outside the card's guard
    (a crash), and the store's own read swallowed the failure as "no plan"
    (a call of a plan's step read as a new turn's: not asked)."""
    plan(tl.LedgerStep("Email the report", id="s1", kind="external", status="running"))
    journal._EffectJournal(tmp_path / "tool_effects.db").ensure()

    def broken(self: Any, thread_id: str, tenant_id: Any = None, *, strict: bool = False) -> Any:
        if strict or store == "raising":
            raise sqlite3.OperationalError("database is locked")
        return None  # what TaskLedgerStore.active_for answers on a failed read unless strict

    monkeypatch.setattr(tl.TaskLedgerStore, "active_for", broken)
    for name, args in (("shell_exec", {"command": "git push origin main"}), ("email_send", _EMAIL)):
        with pytest.raises(journal.RepeatUnread):
            journal.repeat_of(_turn("two", live=True), _call("b", name), args)


async def test_l3_control_a_readable_plan_cards_the_step_s_repeat(plan):
    plan(tl.LedgerStep("Email the report", id="s1", kind="external", status="running"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one", live=True), "a", _EMAIL, "email_send")
    card = journal.repeat_of(_turn("two", live=True), _call("b", "email_send"), _EMAIL)
    assert card is not None and card.kind == "done"


async def test_l3_an_answer_that_cannot_be_kept_is_a_repeat_unread(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    two = _turn("two")
    card = journal.repeat_of(two, _call("b", "email_send"), _EMAIL)

    def locked(self: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(journal._EffectJournal, "_connect", locked)
    with pytest.raises(journal.RepeatUnread):
        journal.record_card_answer(two, _call("b", "email_send"), card.receipts, "again")


def test_l3_on_the_graph_an_answer_that_cannot_be_kept_is_said_not_a_crash(card_world, monkeypatch):
    from kazma_ui.i18n import t

    thread = card_world.thread("t-l3")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, "Post it again": _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "Post it again"))
    assert asyncio.run(_card(graph, thread)) is not None

    def locked(*_a: Any, **_k: Any) -> int:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(journal._EffectJournal, "record_answer", locked)
    snap = asyncio.run(_press(graph, thread, approved=True, effect_answer="again"))
    assert card_world.ran == ["bob@example.org"] and _answers(card_world) == []
    assert t("task.repeat_answer.unread", "en", tool="post_probe") in _said_to_model(snap)


# L4 -- the same place written another way is one place


def _remotes(tmp_path: Any, monkeypatch: Any) -> None:
    """A workspace whose repository config names origin and a fork (never
    git, never the network)."""
    from kazma_core.workspace import binding

    root = tmp_path / "work"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/acme/app.git\n'
        '[remote "fork"]\n\turl = git@github.com:someone/app.git\n', encoding="utf-8")
    monkeypatch.setattr(binding, "resolve_active_root", lambda: root)


_ONE_PLACE = [
    ("dispatch_notification", {"channel": "telegram", "recipient_id": "telegram:42", "text": "x"},
     {"channel": "telegram", "recipient_id": "42", "text": "y"}),
    ("send_message", {"target_id": "telegram:42", "backend": "telegram"}, {"target_id": "42"}),
    ("git_push", {"branch": "main"}, {"remote": "https://github.com/acme/app.git", "branch": "main"}),
    ("git_push", {"remote": "fork", "branch": "main"}, {"remote": "git@github.com:someone/app", "branch": "main"}),
    ("shell_exec", {"command": "git push origin main"}, {"command": "git push origin main --quiet"}),
    ("shell_exec", {"command": "git add -A && git push"}, {"command": "git push https://github.com/acme/app"}),
    ("shell_exec", {"command": "curl -X POST https://api.example.com/hook -d a=1"},
     {"command": "curl --data 'a=2' https://api.example.com/hook"}),
    ("shell_exec", {"command": "npm publish"}, {"command": "  npm   publish "}),  # names nothing: its text
]
_OTHER_PLACE = [
    ("dispatch_notification", {"channel": "telegram", "recipient_id": "telegram:42"},
     {"channel": "discord", "recipient_id": "42"}),
    ("send_message", {"target_id": "discord:42", "backend": "telegram"}, {"target_id": "42"}),
    ("git_push", {"branch": "main"}, {"remote": "fork", "branch": "main"}),
    ("shell_exec", {"command": "git push origin main"}, {"command": "git push origin dev"}),
    ("shell_exec", {"command": "git push origin main"}, {"command": "git push fork main"}),
    ("shell_exec", {"command": "curl -X POST https://api.example.com/hook"},
     {"command": "curl -X POST https://api.example.com/other"}),
    ("shell_exec", {"command": "npm publish"}, {"command": "npm publish --tag next"}),
]


@pytest.mark.parametrize(("tool", "one", "two"), _ONE_PLACE,
                         ids=[f"{n}-{i}" for i, (n, _a, _b) in enumerate(_ONE_PLACE)])
def test_l4_the_same_place_written_another_way_is_one_place(tmp_path, monkeypatch, tool, one, two):
    """The review-6 finding L4: ``telegram:42`` and ``42`` on Telegram, a
    remote's name and its address, a push with ``--quiet`` read as two places:
    a replay of the same work written another way went with no card."""
    from kazma_core.agent.outside_request import destination_key, same_destination

    _remotes(tmp_path, monkeypatch)
    assert same_destination(destination_key(tool, one), destination_key(tool, two))


@pytest.mark.parametrize(("tool", "one", "two"), _OTHER_PLACE,
                         ids=[f"{n}-{i}" for i, (n, _a, _b) in enumerate(_OTHER_PLACE)])
def test_l4_control_another_place_is_another_place(tmp_path, monkeypatch, tool, one, two):
    from kazma_core.agent.outside_request import destination_key, same_destination

    _remotes(tmp_path, monkeypatch)
    assert not same_destination(destination_key(tool, one), destination_key(tool, two))


async def test_l4_a_resumed_turn_s_push_written_another_way_asks(plan, tmp_path, monkeypatch):
    _remotes(tmp_path, monkeypatch)
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    await _run(executor, _turn("one"), "a", {"command": "git push origin main"}, "shell_exec")
    _restart(monkeypatch)
    card = journal.repeat_of(_turn("one", 2), _call("b", "shell_exec"),
                             {"command": "git push https://github.com/acme/app.git main --quiet"})
    assert card is not None and card.kind == "done"


# L5 -- "always" on a repeat card from the CLI or ACP is never a tool grant


async def test_l5_always_on_a_repeat_card_stores_no_grant_and_asks_again(monkeypatch):
    """The review-6 finding L5: ``kazma ask`` and ACP stored a tool grant
    for "always" on a repeat card, which the web refuses."""
    from kazma_core.cli import ask
    from kazma_core.safety import hitl_grants, unasked

    granted: list[str] = []
    monkeypatch.setattr(hitl_grants, "grant_tool",
                        lambda thread, name, actor: granted.append(name) or {"active": True})
    monkeypatch.setattr(unasked, "card_answered", lambda *a, **k: None)
    events: list[dict[str, Any]] = []
    always = iter([{"approved": True, "always": True}] * 3)
    assert await ask._decide_once(lambda p: next(always), _repeat_payload(), events.append) == {"approved": False}
    assert [e["event"] for e in events] == ["hitl_refused", "hitl_refused"]
    assert ask._grant_asked_tools("thread-1", _repeat_payload(), actor="cli-allow-always") == [] and granted == []
    then_once = iter([{"approved": True, "always": True}, {"approved": True}])
    assert await ask._decide_once(lambda p: next(then_once), _repeat_payload(), events.append) == {"approved": True}
    # Control: an ordinary card's "always" grants its tool for the chat. Not
    # one-time either: a card that says always_ask takes no grant at all
    # (hitl_grants.one_time_only reads the card, 2026-12-18).
    plain = {k: v for k, v in _repeat_payload().items() if k not in ("effect_card", "always_ask")}
    assert (await ask._decide_once(lambda p: {"approved": True, "always": True}, plain, events.append))["always"]
    assert ask._grant_asked_tools("thread-1", plain, actor="cli-allow-always") == ["email_send"]


def test_l5_run_ask_decides_every_card_through_the_one_rule():
    import ast
    import inspect

    from kazma_core.cli import ask as cli_ask

    tree = ast.parse(inspect.getsource(cli_ask._invoke_supervisor).replace("\r\n", "\n").strip("\n"))
    called = {getattr(n.func, "id", "") for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert "_decide_once" in called and "hitl_decide" not in called


# L7 -- a swarm Retry is the person's new run, keyed by its own


async def test_l7_a_retried_job_keys_its_calls_by_its_own_run(swarm, monkeypatch):
    """The review-6 finding L7: Retry copied the original's dispatch key, so
    the retried job's sends read as possible repeats of the original's, on a
    card no worker can show: the job could never send. Control: a job that
    kept the original's key is held so."""
    from kazma_core.swarm.task_control import build_retry_task

    sent: list[str] = []

    async def send(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        sent.append(args["to"])
        return {"content": "sent"}

    await journal.execute_effect(swarm.dispatcher, _turn("one"), _call("d1", "dispatch_swarm"), _BRIEF)
    first = swarm.engine.tasks[-1]
    await journal.execute_effect(Mock(execute=send), _worker_state(first), _call("w1", "email_send"), _EMAIL)
    retried = build_retry_task(task_id=first.id, history={first.id: first}, active_tasks={}, task_store=None)
    assert "effect_scope" not in retried.metadata and retried.metadata["retry_of"] == first.id
    out = await journal.execute_effect(Mock(execute=send), _worker_state(retried), _call("w1", "email_send"),
                                       _EMAIL)
    assert out == {"content": "sent"} and sent == ["bob@example.org", "bob@example.org"]
    kept_key = SimpleNamespace(id="kept-key", metadata=dict(first.metadata))
    held = await journal.execute_effect(Mock(execute=send), _worker_state(kept_key), _call("w1", "email_send"),
                                        _EMAIL)
    assert held["not_run"] and held["refused"] and len(sent) == 2
