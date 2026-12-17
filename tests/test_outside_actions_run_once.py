"""An action outside Kazma runs once across a restart, a "continue" and a
scheduled retry; a local write or command always runs again (run-2 review).

The receipts (``agent/effect_journal.Fence``) never repeat an outside call by
themselves: a done one answers "not run again", one whose outcome is unknown
ends the turn on the unknown-outcome answer, and only the person's own
request (or their "retry" of an unknown outcome) runs it again. A timed-out
picture, deck or research run stays a tool error the model works with.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent import effect_journal as journal
from kazma_core.agent import task_ledger as tl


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


def _step(title: str, kind: str, sid: str = "s1", status: str = "running") -> tl.LedgerStep:
    return tl.LedgerStep(title, id=sid, kind=kind, status=status)


def _turn(uid: str, iteration: int = 1, *, said: str = "", live: bool = True, occurrence: str = "") -> dict:
    """A turn's state: its start, what the person said in it, its plan."""
    state: dict = {"thread_id": "t", "created_at": uid, "turn_uid": uid, "iteration": iteration}
    if said:
        state["messages"] = [{"role": "user", "content": said}]
    if live:
        state["turn_tasks"] = {"turn": uid, "live": ["plan"]}
    if occurrence:
        state["scheduled_occurrence"] = occurrence
    return state


def _call(cid: str, name: str) -> dict:
    return {"id": cid, "name": name}


def _restart(monkeypatch) -> None:
    monkeypatch.setattr(journal, "_PROCESS", "the-next-process", raising=False)


_EMAIL = {"to": "x@example.org", "subject": "report", "body": "attached"}


# ── outside actions run once ────────────────────────────────────────────────


@pytest.mark.parametrize("said", ["continue", "كمل", "yes", "mark done"])
async def test_a_sent_email_is_not_sent_again_after_continue(plan, said):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent id=42"}))
    await journal.execute_effect(executor, _turn("one", said="Email x the report"),
                                 _call("a", "email_send"), _EMAIL)
    again = await journal.execute_effect(executor, _turn("two", said=said), _call("b", "email_send"), _EMAIL)
    assert executor.execute.await_count == 1
    assert again["not_run_again"] is True
    assert again["content"].startswith("Not run again") and "sent id=42" in again["content"]
    assert not again.get("is_error")  # a done step stays provable by it


@pytest.mark.parametrize("name", ["mcp__linear__create_issue", "some_plugin_publish"])
async def test_an_mcp_or_plugin_write_is_not_repeated_after_a_restart(plan, monkeypatch, name):
    plan(_step("Create the Linear ticket", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "created"}))
    await journal.execute_effect(executor, _turn("one", 1), _call("a", name), {"title": "Bug"})
    _restart(monkeypatch)
    await journal.execute_effect(executor, _turn("one", 2), _call("b", name), {"title": "Bug"})
    await journal.execute_effect(executor, _turn("two", 1, said="continue"), _call("c", name), {"title": "Bug"})
    assert executor.execute.await_count == 1


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("restart", [False, True])
async def test_a_scheduled_retry_sends_once_and_the_next_occurrence_sends_again(plan, monkeypatch, live, restart):
    store = plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    occurrence = "job-1@2027-01-01T09:00:00+00:00"
    await journal.execute_effect(executor, _turn("fire-1", occurrence=occurrence, said="Email the report"),
                                 _call("a", "email_send"), _EMAIL)
    if restart:
        _restart(monkeypatch)
    # The retry plans again: the send is now its second step, under another id.
    ledger = store.active_for("t")
    ledger.steps = [_step("Read the data", "read", "s1", "done"), _step("Email the report", "external", "s2")]
    assert store.save(ledger)
    await journal.execute_effect(executor, _turn("fire-2", occurrence=occurrence, live=live, said="Email the report"),
                                 _call("b", "email_send"), _EMAIL)
    assert executor.execute.await_count == 1
    # Control: the next day's occurrence is a new send.
    await journal.execute_effect(executor, _turn("fire-3", occurrence="job-1@2027-01-02T09:00:00+00:00",
                                                 said="Email the report"), _call("c", "email_send"), _EMAIL)
    assert executor.execute.await_count == 2


async def test_a_post_command_of_an_external_step_runs_once(plan, monkeypatch):
    plan(_step("Post the update to the status page", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "200 OK"}))
    post = {"command": "curl -X POST https://status.example.org -d up"}
    await journal.execute_effect(executor, _turn("one"), _call("a", "shell_exec"), post)
    await journal.execute_effect(executor, _turn("two", said="continue"), _call("b", "shell_exec"), post)
    _restart(monkeypatch)
    await journal.execute_effect(executor, _turn("two", 3), _call("c", "shell_exec"), post)
    assert executor.execute.await_count == 1


async def test_an_unknown_outcome_is_never_repeated_by_itself_and_retry_runs_it(plan, monkeypatch):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await journal.execute_effect(executor, _turn("one", said="Email the report"), _call("a", "email_send"), _EMAIL)
    _restart(monkeypatch)
    for state, cid in ((_turn("one", 5), "b"), (_turn("two", said="continue"), "c"), (_turn("three"), "d")):
        with pytest.raises(journal.EffectUncertain) as held:
            await journal.execute_effect(executor, state, _call(cid, "email_send"), _EMAIL)
        assert held.value.kind == "replay" and held.value.tool == "email_send"
    assert executor.execute.await_count == 1
    # The person answers the unknown outcome with "retry": it runs, once.
    sent = await journal.execute_effect(executor, _turn("four", said="retry"), _call("e", "email_send"), _EMAIL)
    assert sent == {"content": "sent"} and executor.execute.await_count == 2
    again = await journal.execute_effect(executor, _turn("five", said="continue"), _call("f", "email_send"), _EMAIL)
    assert again["not_run_again"] and executor.execute.await_count == 2


# ── controls: what still runs ───────────────────────────────────────────────


async def test_the_person_asking_again_in_their_own_words_sends_again(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await journal.execute_effect(executor, _turn("one", said="Email the report"), _call("a", "email_send"), _EMAIL)
    await journal.execute_effect(executor, _turn("two", said="Send that report to x@example.org once more"),
                                 _call("b", "email_send"), _EMAIL)
    assert executor.execute.await_count == 2


async def test_a_second_send_in_the_same_live_turn_runs(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    for i in range(2):
        await journal.execute_effect(executor, _turn("one", i + 1), _call(f"c{i}", "email_send"), _EMAIL)
    assert executor.execute.await_count == 2


async def test_a_known_failure_is_tried_again_everywhere(plan, monkeypatch):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[
        {"content": "Error: SMTP refused", "is_error": True},
        {"content": "Error: SMTP refused", "is_error": True},
        {"content": "sent"},
    ]))
    await journal.execute_effect(executor, _turn("one", 1), _call("a", "email_send"), _EMAIL)
    _restart(monkeypatch)
    await journal.execute_effect(executor, _turn("one", 2), _call("b", "email_send"), _EMAIL)
    sent = await journal.execute_effect(executor, _turn("two", said="continue"), _call("c", "email_send"), _EMAIL)
    assert sent == {"content": "sent"} and executor.execute.await_count == 3


async def test_a_file_written_a_then_b_is_written_a_again_after_continue(plan, monkeypatch):
    plan(_step("Tune the config", "write"))
    disk: dict[str, str] = {}

    async def write(name, args):
        disk[args["path"]] = args["content"]
        return {"content": "wrote " + args["content"]}

    executor = Mock(execute=write)
    await journal.execute_effect(executor, _turn("one", 1), _call("a", "file_write"), {"path": "c.txt", "content": "A"})
    await journal.execute_effect(executor, _turn("one", 2), _call("b", "file_write"), {"path": "c.txt", "content": "B"})
    _restart(monkeypatch)
    out = await journal.execute_effect(executor, _turn("two", said="continue"), _call("c", "file_write"),
                                       {"path": "c.txt", "content": "A"})
    assert disk["c.txt"] == "A" and out == {"content": "wrote A"}


async def test_tests_run_three_times_then_run_fresh_after_continue(plan, monkeypatch):
    plan(_step("Make the tests pass", "write"))
    outputs = iter(["3 failed", "2 failed", "1 failed", "all passed", "all passed"])
    executor = Mock(execute=AsyncMock(side_effect=lambda *a: {"content": next(outputs)}))
    run = {"command": "pytest -q"}
    for i in range(3):
        await journal.execute_effect(executor, _turn("one", i + 1), _call(f"a{i}", "shell_exec"), run)
    _restart(monkeypatch)
    seen = [(await journal.execute_effect(executor, _turn("two", i + 1, said="continue"),
                                          _call(f"b{i}", "shell_exec"), run))["content"] for i in range(2)]
    assert seen == ["all passed", "all passed"] and executor.execute.await_count == 5


async def test_a_named_operation_is_never_held_by_another(plan, monkeypatch):
    """The IDE names each operation: a new id is a new deliberate act."""
    dispatch = AsyncMock(return_value={"content": "pushed"})
    await journal.execute_operation("ide", "op-1", "git_push", {"remote": "origin"}, dispatch)
    _restart(monkeypatch)
    await journal.execute_operation("ide", "op-2", "git_push", {"remote": "origin"}, dispatch)
    assert dispatch.await_count == 2


# ── a timed-out picture, deck or research run stays a tool error ─────────────


@pytest.mark.parametrize("name", ["generate_image", "generate_pptx", "run_research_pipeline"])
async def test_an_export_timeout_is_a_tool_error_and_the_turn_goes_on(tmp_path, monkeypatch, name):
    from kazma_core.agent import graph_tool_worker
    from kazma_core.agent.state import NodeName, initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    state = initial_supervisor_state(thread_id="export")
    state["messages"] = [{"role": "user", "content": "make it"}]
    state["tool_calls_pending"] = [{"id": "1", "name": name, "arguments": {"prompt": "a cat"}}]

    async def stalled(*args):
        await asyncio.Event().wait()

    out = await graph_tool_worker.tool_worker_node(
        state, tool_executor=Mock(execute=AsyncMock(side_effect=stalled)), tracer=Mock(), hitl_config=None)
    assert not out.get("turn_failed") and out["next_node"] != NodeName.RESPOND
    result = out["tool_calls_done"][0]
    assert result["is_error"] and "timed out" in result["content"] and "unknown" not in result["content"]
    # Nothing is held for a restart either: the call keeps no receipt.
    assert not (tmp_path / "tool_effects.db").exists()


async def test_control_an_email_timeout_ends_the_turn_on_the_unknown_outcome(tmp_path, monkeypatch):
    from kazma_core.agent import graph_tool_worker
    from kazma_core.agent.state import initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    state = initial_supervisor_state(thread_id="send")
    state["messages"] = [{"role": "user", "content": "send it"}]
    state["tool_calls_pending"] = [{"id": "1", "name": "email_send", "arguments": _EMAIL}]

    async def stalled(*args):
        await asyncio.Event().wait()

    out = await graph_tool_worker.tool_worker_node(
        state, tool_executor=Mock(execute=AsyncMock(side_effect=stalled)), tracer=Mock(), hitl_config=None)
    assert out["turn_failed"]


# ── the start pass never parks a turn that is running ────────────────────────


@pytest.fixture
def start_pass(plan, monkeypatch):
    from kazma_core.agent import task_runtime_config
    from kazma_ui import turn_resume

    monkeypatch.setattr(task_runtime_config, "task_runtime_enabled", lambda: True)
    monkeypatch.setattr(turn_resume, "_whose_turn_goes_on", AsyncMock(return_value=(None, "")))
    monkeypatch.setattr(turn_resume, "continue_turn", AsyncMock(return_value=(True, "")))
    store = plan()
    led = store.active_for("t")
    led.goal, led.task_created_at = "Email it", time.time() - 5
    led.steps = [_step("Email it", "external")]
    assert store.save(led)
    snap = SimpleNamespace(values={"messages": [], **_turn("one")}, next=("tool_worker",), tasks=[])
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=snap))

    async def run() -> tl.TaskLedger:
        await turn_resume._resume_runtime_tasks(graph, already_seen=set(), only={"t"}, deferred=set(), handled=set())
        return store.active_for("t")

    return run


async def test_the_start_pass_leaves_a_turn_whose_send_is_running(start_pass):
    from kazma_core.agent.task_liveness import driving

    gate, started = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        started.set()
        await gate.wait()
        return {"content": "sent"}

    with driving("t"):
        call = asyncio.ensure_future(journal.execute_effect(Mock(execute=slow), _turn("one"),
                                                            _call("a", "email_send"), _EMAIL))
        await started.wait()
        now = await start_pass()
        gate.set()
        await call
    assert now.task_state == "running" and not now.waiting_on


async def test_control_the_start_pass_parks_a_cut_send(start_pass):
    gate, started = asyncio.Event(), asyncio.Event()

    async def cut(*args):
        started.set()
        await gate.wait()

    call = asyncio.ensure_future(journal.execute_effect(Mock(execute=cut), _turn("one"),
                                                        _call("a", "email_send"), _EMAIL))
    await started.wait()  # admitted: its receipt says started, and nothing drives the thread
    now = await start_pass()
    call.cancel()
    with pytest.raises((asyncio.CancelledError, journal.EffectUncertain)):
        await call
    assert now.task_state == "waiting" and now.waiting_on["kind"] == "effect_uncertain"
