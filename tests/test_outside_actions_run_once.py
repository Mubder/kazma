"""An action outside Kazma runs once for the work it belongs to, decided by its
receipts and never by the person's words (the run-2 and run-3 reviews).

* An unknown outcome holds the same action until the person answers the
  unknown-outcome question (retry, done, skip); nothing else releases it.
* A done one runs again only on the person's yes, on a card that says when it
  ran; where no card can be asked, the receipts answer "not run again". A
  scheduled retry of the same occurrence is held with no one to ask.
* The same request is read once (``agent/outside_request.py``): normalised,
  with no workspace; within a turn whose state lost the earlier call, the same
  destination makes it the same request.
* Every tool's reach is declared; local writes and commands run again.
* A delegated job that died with its process is done again.
* The start pass never parks a turn that starts while it reads.
* A forgotten turn's and a deleted chat's results go with them.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import time
from types import SimpleNamespace
from typing import Any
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


def _turn(uid: str, iteration: int = 1, *, said: str = "", live: bool = True, occurrence: str = "",
          saw: tuple[str, ...] = ()) -> dict[str, Any]:
    """A turn's state: its start, what the person said, its plan, and the
    calls (``saw``) whose results the model has in front of it."""
    state: dict[str, Any] = {"thread_id": "t", "created_at": uid, "turn_uid": uid, "iteration": iteration}
    if said:
        state["messages"] = [{"role": "user", "content": said}]
    if live:
        state["turn_tasks"] = {"turn": uid, "live": ["plan"]}
    if occurrence:
        state["scheduled_occurrence"] = occurrence
    if saw:
        state["tool_results"] = {cid: {"tool_call_id": cid, "name": name, "iteration": it, "content": "ok"}
                                 for cid, name, it in (s.split(":") for s in saw)}
        for result in state["tool_results"].values():
            result["iteration"] = int(result["iteration"])
    return state


def _call(cid: str, name: str) -> dict[str, Any]:
    return {"id": cid, "name": name}


def _restart(monkeypatch) -> None:
    monkeypatch.setattr(journal, "_PROCESS", "the-next-process")


async def _send(executor: Any, state: dict[str, Any], cid: str, args: dict[str, Any], name: str = "email_send"):
    return await journal.execute_effect(executor, state, _call(cid, name), args)


_EMAIL = {"to": "x@example.org", "subject": "report", "body": "attached"}


# ── 1. an unknown outcome waits for the person's answer ─────────────────────


@pytest.fixture
async def unknown(plan, monkeypatch):
    """An email whose send timed out in turn one; the process restarted."""
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    _restart(monkeypatch)
    return executor


@pytest.mark.parametrize("said", ["Email x the report", "Continue.", "نعم", "what's the status?",
                                  "send it again", "كرر", ""])
async def test_an_unknown_outcome_is_never_dispatched_whatever_the_person_says(unknown, said):
    for state, cid in ((_turn("two", said=said), "b"), (_turn("two", 2, said=said), "c"), (_turn("one", 5), "d")):
        with pytest.raises(journal.EffectUncertain) as held:
            await _send(unknown, state, cid, _EMAIL)
        assert held.value.kind == "replay" and held.value.tool == "email_send"
    assert unknown.execute.await_count == 1


@pytest.mark.parametrize("answer", ["retry", "أعد المحاولة"])
async def test_only_the_answer_retry_runs_it_again_once(unknown, answer):
    assert journal.record_unknown_answer("t", "", "what happened?") is None  # not an answer: still held
    with pytest.raises(journal.EffectUncertain):
        await _send(unknown, _turn("two", said="what happened?"), "b", _EMAIL)
    assert journal.record_unknown_answer("t", "", answer) == "retry"
    assert await _send(unknown, _turn("three", said=answer), "c", _EMAIL) == {"content": "sent"}
    again = await _send(unknown, _turn("four", said="continue"), "d", _EMAIL)
    assert again["not_run_again"] and unknown.execute.await_count == 2


@pytest.mark.parametrize("answer", ["done", "تم", "skip", "تخطى"])
async def test_done_or_skip_lets_it_stand_and_never_runs_it(unknown, answer):
    assert journal.record_unknown_answer("t", "", answer) in ("done", "skip")
    held = await _send(unknown, _turn("three", said=answer), "c", _EMAIL)
    assert held["not_run_again"] and unknown.execute.await_count == 1


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_unknown_outcome_answer_asks_the_question(lang):
    from kazma_core.agent.unknown_outcome import unknown_outcome_answer
    from kazma_ui.i18n import t

    said = unknown_outcome_answer("email_send", _EMAIL, "timeout", user_text="Email it" if lang == "en" else "أرسله")
    assert t("task.unknown_outcome.answer_it", lang) in said
    local = unknown_outcome_answer("file_append", {"path": "n.txt"}, "timeout", user_text="ok" if lang == "en" else "تمام")
    assert t("task.unknown_outcome.ask_again", lang) in local  # a local write: ask again, as before


# ── 2. a done action: never resent and never skipped silently ────────────────


@pytest.mark.parametrize("said", [
    "continue", "Continue.", "Please continue", "go on", "carry on", "yes please", "ok, continue",
    "كمل", "كمل.", "يلا كمل", "واصل", "نعم", "تمام",
    "Also translate the report into Arabic", "what's the status?", "وين وصلت؟", "Email x the report",
])
async def test_where_no_card_can_ask_a_done_send_answers_not_run_again(plan, said):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent id=SECRET-RESULT"}))
    await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    held = await _send(executor, _turn("two", said=said), "b", _EMAIL)
    assert executor.execute.await_count == 1
    assert held["not_run_again"] and held["content"].startswith("Not run again") and not held.get("is_error")
    assert "SECRET-RESULT" not in held["content"]  # it refers to the earlier result, never copies it


async def test_the_web_retry_after_a_restart_is_held(plan, monkeypatch):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    _restart(monkeypatch)
    await _send(executor, _turn("two", said="Email x the report"), "b", _EMAIL)
    assert executor.execute.await_count == 1


@pytest.mark.parametrize("restart", [False, True])
async def test_a_scheduled_retry_is_held_and_the_next_occurrence_sends(plan, monkeypatch, restart):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    due = "job-1@2027-01-01T09:00:00+00:00"
    await _send(executor, _turn("fire-1", occurrence=due, said="Email the report"), "a", _EMAIL)
    if restart:
        _restart(monkeypatch)
    held = await _send(executor, _turn("fire-2", occurrence=due, live=False, said="Email the report"), "b", _EMAIL)
    assert executor.execute.await_count == 1 and "scheduled" in held["content"]
    await _send(executor, _turn("fire-3", occurrence="job-1@2027-01-02T09:00:00+00:00"), "c", _EMAIL)
    assert executor.execute.await_count == 2


def test_fires_with_no_due_time_are_each_their_own_occurrence():
    from kazma_core.cron.scheduler import _fire_turn_state

    first = _fire_turn_state("j", system="s", prompt="p", created_at="2027-01-01T09:00:00")
    second = _fire_turn_state("j", system="s", prompt="p", created_at="2027-01-02T09:00:00")
    assert first["scheduled_occurrence"] != second["scheduled_occurrence"]


# The card, through the real graph: a send done before asks the person.


class _Script:
    """A model that runs the planned steps: a list of calls, or None for an answer."""

    def __init__(self, steps: list[list[tuple[str, dict]] | None]):
        self.steps = steps
        self.step = 0

    async def chat(self, *args: Any, **kwargs: Any):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        calls = self.steps[self.step] if self.step < len(self.steps) else None
        self.step += 1
        if calls:
            return LLMResponse(content="", finish_reason="tool_calls", model="stub", usage={"total_tokens": 1},
                               cost_usd=0.0, tool_calls=[ToolCall(id=f"c{self.step}-{i}", name=n, arguments=a)
                                                         for i, (n, a) in enumerate(calls)])
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


_POST = [("post_probe", {"to": "bob@example.org", "text": "hello"})]


@pytest.fixture
def card_world(tmp_path, monkeypatch):
    """A stub action that reaches outside (declared so), never carded by its
    tier, and the gate on."""
    from kazma_core.config_store import get_config_store
    from kazma_core.safety import hitl, side_effects
    from kazma_core.safety.hitl_grants import clear_grants
    from kazma_core.safety.yolo import disable_yolo

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setitem(hitl.TOOL_TIERS, "post_probe", "write")
    monkeypatch.setitem(side_effects._PROF, "post_probe", (
        side_effects.EffectKind.OUTBOUND, side_effects.SemanticTier.HIGH, None, ()))
    get_config_store().set("safety.hitl_enabled", True, category="safety")
    ran: list[str] = []
    threads: list[str] = []

    def graph(steps):
        from kazma_core.agent.graph_builder import build_supervisor_graph
        from kazma_core.agent.tool_registry import LocalToolRegistry
        from kazma_core.authority import create_authority
        from kazma_core.cost_breaker import create_cost_breaker
        from kazma_core.tracing import KazmaTracer
        from langgraph.checkpoint.memory import InMemorySaver

        async def post_probe(to: str = "", text: str = "") -> str:
            ran.append(to)
            return f"posted to {to}"

        registry = LocalToolRegistry(include_builtins=False)
        registry.register_function("post_probe", post_probe, description="Post a note")
        return build_supervisor_graph(
            llm=_Script(steps), system_prompt="base", tool_definitions=registry.get_tool_definitions(),
            tool_executor=registry, cost_breaker=create_cost_breaker(),
            authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
            checkpointer=InMemorySaver(), hitl_config=hitl.get_hitl_config({}),
        )

    def thread(name: str) -> str:
        threads.append(name)
        disable_yolo(name)
        clear_grants(name)
        return name

    yield SimpleNamespace(ran=ran, graph=graph, thread=thread)
    get_config_store().delete("safety.hitl_enabled")
    for name in threads:
        disable_yolo(name)
        clear_grants(name)


def _config(thread: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}


async def _say(graph, thread: str, text: str) -> Any:
    from kazma_core.agent.state import initial_supervisor_state

    state = {**initial_supervisor_state(thread_id=thread, max_iterations=15),
             "messages": [{"role": "user", "content": text}]}
    await graph.ainvoke(state, _config(thread))
    return await graph.aget_state(_config(thread))


async def _card(graph, thread: str) -> dict[str, Any] | None:
    from kazma_core.safety.commitment.resume import pending_interrupt

    payload, _iid = await pending_interrupt(graph, _config(thread))
    return payload


async def _answer(graph, thread: str, approved: bool) -> Any:
    from kazma_core.safety.commitment.resume import build_resume_command, pending_interrupt

    payload, iid = await pending_interrupt(graph, _config(thread))
    await graph.ainvoke(build_resume_command(payload, approved=approved, interrupt_id=iid), _config(thread))
    return await graph.aget_state(_config(thread))


def _said_to_model(snap: Any) -> str:
    return " ".join(str(r.get("content") or "") for r in (snap.values.get("tool_results") or {}).values()
                    if isinstance(r, dict) and r.get("name") == "post_probe")


@pytest.mark.parametrize(("text", "lang"), [("Post it again", "en"), ("Continue.", "en"), ("أرسلها مرة ثانية", "ar")])
@pytest.mark.parametrize("approved", [True, False])
def test_a_done_send_asked_again_raises_a_card_that_says_when(card_world, text, lang, approved):
    thread = card_world.thread(f"t-again-{approved}-{lang}-{len(text)}")
    graph = card_world.graph([_POST, None, _POST, None])
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    assert card_world.ran == ["bob@example.org"]  # its tier asks nothing: the first one runs
    asyncio.run(_say(graph, thread, text))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card_world.ran == ["bob@example.org"], "asked before it runs again"
    note = next(n for n in card.get("card_notes") or () if n.get("code") == "already_done")
    assert note["when"] and "posted to bob@example.org" in note["said"]
    from kazma_core.safety.card_notes import note_lines

    line = note_lines([note], card.get("card_lang") or lang)[0]
    assert ("Do it again?" in line) if lang == "en" else ("هل تريد تنفيذه مرة أخرى" in line)
    snap = asyncio.run(_answer(graph, thread, approved))
    if approved:
        assert card_world.ran == ["bob@example.org", "bob@example.org"]  # yes: once more
    else:
        assert card_world.ran == ["bob@example.org"]
        assert "Not run again" in _said_to_model(snap) and "person said no" in _said_to_model(snap)


def test_yolo_does_not_skip_the_card_for_a_done_send(card_world):
    from kazma_core.safety.yolo import enable_yolo

    thread = card_world.thread("t-again-yolo")
    graph = card_world.graph([_POST, None, _POST, None])
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    enable_yolo(thread, actor="web:test", force=True)
    asyncio.run(_say(graph, thread, "Post it again"))
    assert asyncio.run(_card(graph, thread)) is not None and card_world.ran == ["bob@example.org"]


def test_control_two_sends_asked_in_one_live_turn_both_run_without_a_card(card_world):
    thread = card_world.thread("t-twice")
    graph = card_world.graph([_POST, _POST, None])
    asyncio.run(_say(graph, thread, "Post hello to bob twice"))
    assert asyncio.run(_card(graph, thread)) is None
    assert card_world.ran == ["bob@example.org", "bob@example.org"]


def test_control_a_new_send_to_someone_else_runs_without_a_card(card_world):
    thread = card_world.thread("t-other")
    graph = card_world.graph([_POST, None, [("post_probe", {"to": "sara@example.org", "text": "hello"})], None])
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "Now post hello to sara"))
    assert asyncio.run(_card(graph, thread)) is None
    assert card_world.ran == ["bob@example.org", "sara@example.org"]


# ── 3. the same request ─────────────────────────────────────────────────────


@pytest.mark.parametrize("second", [
    {"to": "x@example.org", "subject": "report", "body": "attached\n"},
    {"to": "X@Example.org", "subject": " report ", "body": "attached"},
    {"to": ["x@example.org"], "subject": "report", "body": "attached"},
    {"to": "Mr X <x@example.org>", "subject": "report", "body": "attached"},
    {"to": "x@example.org", "subject": "report", "body": "attached", "cc": "", "bcc": []},
])
async def test_the_same_request_written_differently_is_held(plan, second):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two", said="continue"), "b", second)
    assert executor.execute.await_count == 1


async def test_another_open_folder_is_the_same_send(plan, monkeypatch):
    from kazma_core.workspace import binding

    plan(_step("Email the report", "external"))
    roots = iter(["C:/ws/a", "C:/ws/b"])
    monkeypatch.setattr(binding, "resolve_active_root", lambda: next(roots))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two"), "b", _EMAIL)
    assert executor.execute.await_count == 1


async def test_a_body_written_again_after_a_restart_of_the_turn_is_the_same_send(plan, monkeypatch):
    """The state the turn resumed from lost the first send; the model wrote
    the body again: same turn, same tool, same recipient -- the same request."""
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one", 1), "a", _EMAIL)
    _restart(monkeypatch)
    await _send(executor, _turn("one", 2), "b", {**_EMAIL, "body": "Attached is the report."})
    assert executor.execute.await_count == 1


async def test_control_two_sends_asked_in_one_turn_survive_a_restart_between(plan, monkeypatch):
    """The second send was made with the first one's result in front of the
    model (its state holds it): asked twice, it runs twice."""
    plan(_step("Send the reminder twice", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    wake = {"target_id": "telegram:1", "text": "Wake up"}
    await _send(executor, _turn("one", 1, said="send 'Wake up' to me twice"), "a", wake, "send_message")
    _restart(monkeypatch)
    await _send(executor, _turn("one", 2, saw=("a:send_message:1",)), "b", wake, "send_message")
    assert executor.execute.await_count == 2


async def test_control_another_recipient_is_another_send(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two", said="continue"), "b", {**_EMAIL, "to": "y@example.org"})
    assert executor.execute.await_count == 2


async def test_control_another_space_s_receipt_holds_nothing(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, {**_turn("one"), "tenant_id": "space-a"}, "a", _EMAIL)
    await _send(executor, {**_turn("two", said="continue"), "tenant_id": "space-b"}, "b", _EMAIL)
    assert executor.execute.await_count == 2


async def test_an_older_receipts_file_holds_too(plan, tmp_path):
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        conn.executescript(
            "CREATE TABLE tool_effects (effect_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, thread_id TEXT NOT"
            " NULL, tool TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('started','completed')), result_json"
            " TEXT, started_at REAL NOT NULL, completed_at REAL, turn_id TEXT NOT NULL DEFAULT '', space TEXT NOT"
            " NULL DEFAULT '');")
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two", said="continue"), "b", _EMAIL)
    assert executor.execute.await_count == 1


# ── 4. what reaches outside is declared ──────────────────────────────────────


def _known_tools() -> set[str]:
    from kazma_core.safety import hitl, side_effects

    return set(side_effects._PROF) | set(hitl.TOOL_TIERS) | set(hitl.CANONICAL_DANGER_TOOLS)


def test_every_known_tool_s_reach_is_declared():
    from kazma_core.safety.side_effects import _reach_declared

    assert sorted(n for n in _known_tools() if not _reach_declared(n)) == []


def test_control_an_undeclared_tool_fails_the_gate(monkeypatch):
    from kazma_core.safety import hitl
    from kazma_core.safety.side_effects import Reach, _reach_declared, reach

    monkeypatch.setitem(hitl.TOOL_TIERS, "post_to_partner", "danger")
    assert not _reach_declared("post_to_partner") and "post_to_partner" in _known_tools()
    assert reach("post_to_partner") == Reach.MAYBE  # never guessed outside


@pytest.mark.parametrize(("name", "a", "b"), [
    ("git_checkout", {"branch": "main"}, {"branch": "feature"}),
    ("vault_store", {"name": "k", "value": "A"}, {"name": "k", "value": "B"}),
])
async def test_a_local_action_a_then_b_then_a_is_done_again(plan, name, a, b):
    plan(_step("Switch branches", "write"))
    now: dict[str, Any] = {}

    async def act(_name, args):
        now["value"] = args
        return {"content": f"done {args}"}

    executor = Mock(execute=act)
    await journal.execute_effect(executor, _turn("one", 1), _call("a", name), a)
    await journal.execute_effect(executor, _turn("one", 2), _call("b", name), b)
    await journal.execute_effect(executor, _turn("two", said="continue"), _call("c", name), a)
    assert now["value"] == a


@pytest.mark.parametrize("kind", [None, "write"])
async def test_a_push_through_a_command_is_held_with_or_without_a_plan(plan, kind):
    if kind:
        plan(_step("Commit and push the fix", kind))
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    push = {"command": "git push origin main"}
    await _send(executor, _turn("one", live=bool(kind)), "a", push, "shell_exec")
    await _send(executor, _turn("two", said="continue", live=bool(kind)), "b", push, "shell_exec")
    assert executor.execute.await_count == 1


async def test_a_post_command_of_an_external_step_is_held(plan):
    plan(_step("Post the update to the status page", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "200 OK"}))
    post = {"command": "python post_status.py"}
    await _send(executor, _turn("one"), "a", post, "shell_exec")
    await _send(executor, _turn("two", said="continue"), "b", post, "shell_exec")
    assert executor.execute.await_count == 1


async def test_an_mcp_write_is_held_after_a_restart(plan, monkeypatch):
    plan(_step("Create the Linear ticket", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "created"}))
    await _send(executor, _turn("one", 1), "a", {"title": "Bug"}, "mcp__linear__create_issue")
    _restart(monkeypatch)
    await _send(executor, _turn("one", 2), "b", {"title": "Bug"}, "mcp__linear__create_issue")
    assert executor.execute.await_count == 1


async def test_control_files_tests_and_an_undeclared_plugin_run_again(plan, monkeypatch):
    plan(_step("Make the tests pass", "write"))
    outputs = iter(["1 failed", "all passed", "x", "y", "z", "w"])
    executor = Mock(execute=AsyncMock(side_effect=lambda *a: {"content": next(outputs)}))
    await _send(executor, _turn("one"), "a", {"command": "pytest -q"}, "shell_exec")
    _restart(monkeypatch)
    fresh = await _send(executor, _turn("two", said="continue"), "b", {"command": "pytest -q"}, "shell_exec")
    assert fresh == {"content": "all passed"}
    await _send(executor, _turn("two", 2), "c", {"text": "hi"}, "some_plugin_publish")
    await _send(executor, _turn("three", said="continue"), "d", {"text": "hi"}, "some_plugin_publish")
    assert executor.execute.await_count == 4


async def test_control_a_known_failure_is_tried_again(plan, monkeypatch):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[{"content": "Error: refused", "is_error": True},
                                                   {"content": "sent"}]))
    await _send(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    assert await _send(executor, _turn("two", said="continue"), "b", _EMAIL) == {"content": "sent"}


async def test_control_a_named_operation_is_never_held_by_another(plan, monkeypatch):
    dispatch = AsyncMock(return_value={"content": "pushed"})
    await journal.execute_operation("ide", "op-1", "git_push", {"remote": "origin"}, dispatch)
    _restart(monkeypatch)
    await journal.execute_operation("ide", "op-2", "git_push", {"remote": "origin"}, dispatch)
    assert dispatch.await_count == 2


# ── 7. a delegated job that died with its process is done again ─────────────


@pytest.mark.parametrize(("status", "dispatches"), [(None, 2), ("failed", 2), ("running", 1), ("completed", 1)])
async def test_a_swarm_dispatch_is_done_again_only_when_its_job_is_gone(plan, monkeypatch, status, dispatches):
    from kazma_core.swarm.task_store import TaskStore

    plan(_step("Research the market", "external"))
    monkeypatch.setattr(TaskStore, "get_task", lambda self, task_id: (
        None if status is None else SimpleNamespace(status=status)))
    executor = Mock(execute=AsyncMock(return_value={"content": "Swarm task dispatched (id: abc). Use it."}))
    task = {"prompt": "Research the EV market in Kuwait"}
    await _send(executor, _turn("one"), "a", task, "dispatch_swarm")
    _restart(monkeypatch)  # the job may have died with the process
    await _send(executor, _turn("two", said="continue"), "b", task, "dispatch_swarm")
    assert executor.execute.await_count == dispatches
    # Started by this process, the job is this process's: not done a third time.
    await _send(executor, _turn("two", 2), "c", task, "dispatch_swarm")
    assert executor.execute.await_count == dispatches


# ── 8. the start pass never parks a turn that starts while it reads ──────────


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

    async def run(graph: Any = None) -> tl.TaskLedger:
        graph = graph or SimpleNamespace(aget_state=AsyncMock(return_value=snap))
        await turn_resume._resume_runtime_tasks(graph, already_seen=set(), only={"t"}, deferred=set(), handled=set())
        return store.active_for("t")

    return SimpleNamespace(run=run, snap=snap)


async def test_a_turn_that_starts_while_the_pass_reads_is_not_parked(start_pass, monkeypatch):
    from kazma_core.agent.task_liveness import driving
    from kazma_ui import turn_resume

    gate, started = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        started.set()
        await gate.wait()
        return {"content": "sent"}

    held: dict[str, Any] = {}
    stack = contextlib.ExitStack()

    async def read_while_a_turn_starts(graph, tid, deferred):
        stack.enter_context(driving("t"))  # the person's message arrives now
        held["call"] = asyncio.ensure_future(_send(Mock(execute=slow), _turn("new"), "a", _EMAIL))
        await started.wait()
        return start_pass.snap

    monkeypatch.setattr(turn_resume, "_read_for_restart", read_while_a_turn_starts)
    now = await start_pass.run()
    gate.set()
    await held["call"]
    stack.close()
    assert now.task_state == "running" and not now.waiting_on


async def test_control_the_pass_parks_a_send_cut_by_the_restart(start_pass):
    gate, started = asyncio.Event(), asyncio.Event()

    async def cut(*args):
        started.set()
        await gate.wait()

    call = asyncio.ensure_future(_send(Mock(execute=cut), _turn("one"), "a", _EMAIL))
    await started.wait()  # admitted: its receipt says started, and nothing drives the thread
    now = await start_pass.run()
    call.cancel()
    with pytest.raises((asyncio.CancelledError, journal.EffectUncertain)):
        await call
    assert now.task_state == "waiting" and now.waiting_on["kind"] == "effect_uncertain"


# ── 9. a forgotten turn's and a deleted chat's results go ────────────────────


def _rows(tmp_path) -> list[tuple[str, str, bool]]:
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        return conn.execute("SELECT turn_uid, state, result_json LIKE '%SECRET%' FROM tool_effects "
                            "ORDER BY started_at").fetchall()


async def test_forgetting_a_turn_removes_its_results_and_keeps_an_unknown_outcome(plan, tmp_path):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[{"content": "SECRET"}, TimeoutError()]))
    await _send(executor, _turn("one"), "a", _EMAIL)
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("two"), "b", {**_EMAIL, "to": "y@example.org"})
    assert journal.forget_turn_receipts(["t"], "one") == 1
    assert _rows(tmp_path) == [("two", "started", None)]  # no words left; the unknown outcome still holds
    assert journal.forget_turn_receipts(["t"], "") == 0


async def test_deleting_a_chat_removes_its_results(plan, tmp_path):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "SECRET"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two", said="continue"), "b", _EMAIL)
    assert not any(secret for _uid, _state, secret in _rows(tmp_path)[1:])  # the note copied nothing
    assert journal.forget_thread_receipts("t") == 2 and _rows(tmp_path) == []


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
