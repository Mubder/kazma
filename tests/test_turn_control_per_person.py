"""Spaces S2-05, the second review: another member never steers, stops,
aborts, clears, compacts or cancels a member's turn.

Reem and Omar share a space (``tests/test_approvals_reach_the_asker.py``'s
world). Reem's turn runs or waits in her chat. Through the real routes:

* ``/api/chat/steer``, soft and hard, running and paused: only Reem steers
  her turn. Omar is refused before anything is saved or queued, with a line
  naming her. Her turn is hers whatever rows follow it: whose turn it is
  reads the message that OPENED the running turn, never a steer's row (the
  newest row was a steer, and another member's steer made the turn theirs).
* ``/api/chat/stop`` and ``/api/chat/abort``: only Reem or an owner of the
  space.
* ``/reset`` and ``/compact``: only the chat's opener or an owner, and
  never while another member's turn runs or waits.
* A new message (and a voice utterance) from Omar while Reem's turn runs is
  refused with a line saying the chat is answering her: it would cancel her
  turn. Reem's own new message supersedes it, as before.
* Reem's long task is hers (2026-12): a task names the person whose turn
  made it, and only she steers it or answers its question, whichever way
  the message comes -- a web message or a voice utterance with no turn
  running in this process (the window before a cut turn resumes), a chat
  app's plain message in a group bound to the space, a "done" or a "yes"
  read by the task's question. Omar is told whose task it is, in his
  language, and his message neither enters her task nor starts a turn.

Each with today's code as its control; nothing changes while the install
does not enforce Spaces.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.agent.task_liveness import driving
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import bind_scope

from tests.test_approvals_reach_the_asker import (  # noqa: F401 -- team is the shared fixture
    _as,
    chat_paused,
    team,
)
from tests.test_chat_turn_control_per_person import _said, world  # noqa: F401 -- the chat apps' world

pytestmark = pytest.mark.real_features


class _Superseded(Exception):
    """Raised by a running turn when the route waits for it to end after
    cancelling it: the request superseded the turn."""


class _Running:
    """A turn running on the chat (what the stream route registers). The
    stream route cancels it and then waits for it: the second cancel raises
    ``_Superseded``, so a test sees the supersede without running a turn."""

    def __init__(self) -> None:
        self.cancels = 0

    def done(self) -> bool:
        return False

    def cancelled(self) -> bool:
        return False

    def cancel(self) -> bool:
        self.cancels += 1
        if self.cancels > 1:
            raise _Superseded
        return True

    def add_done_callback(self, _fn: Any) -> None:
        return None


class _NotPaused:
    """A checkpoint with nothing waiting."""

    snapshot = SimpleNamespace(next=(), tasks=[], values={})

    async def aget_state(self, _config: Any) -> Any:
        return self.snapshot


def _client(world: Any, graph: Any) -> Any:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth
    from kazma_ui.sse_chat import create_sse_chat_router

    app = FastAPI()
    app.middleware("http")(auth.create_tenant_middleware())
    app.include_router(create_sse_chat_router(graph_getter=lambda: graph))
    return TestClient(app)


def _with_admin(team: Any) -> None:
    team.principals["admin"] = {"source": "secret", "role": "admin", "username": "owner"}


def _messages(team: Any, world: Any) -> list[str]:
    from kazma_ui.session_manager import get_session_manager

    with bind_scope(team.space, team.accounts["reem"]):
        return [str(m.get("content")) for m in get_session_manager().get(world.session).messages]


def _running(world: Any) -> _Running:
    from kazma_ui.active_turns import register_turn

    turn = _Running()
    register_turn(world.thread, turn)
    return turn


@pytest.fixture(autouse=True)
def _no_turns_or_steers_left():
    from kazma_core.agent.steer import _soft_steer_buffers
    from kazma_ui.active_turns import reset_active_turns

    yield
    reset_active_turns()
    _soft_steer_buffers.clear()


def _no_check(monkeypatch: Any) -> None:
    """Today's routes: no one's turn is asked about."""
    from kazma_ui import sse_chat

    async def nobody(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(sse_chat, "_turn_control", nobody)
    monkeypatch.setattr(sse_chat, "_hard_steer_whose", nobody)


# ── whose turn it is: the message that opened it ────────────────────────


def _newest_user_row(rows: list[dict[str, Any]]) -> str:
    """Today's rule (the control): the newest user row's author."""
    for row in reversed(rows):
        if row.get("role") == "user":
            return str(row.get("author") or "")
    return ""


def _author_after(team: Any, rows: list[dict[str, Any]], rule: Any = None) -> str:
    import secrets

    from kazma_core.spaces import threads
    from kazma_ui import hitl_answerers
    from kazma_ui.session_manager import get_session_manager

    reem = team.accounts["reem"]
    thread, session_id = f"t{secrets.token_hex(6)}", f"s{secrets.token_hex(6)}"
    with bind_scope(team.space, reem):
        threads.record_thread(thread, team.space, reem)
        store = get_session_manager()
        session = store.get_or_create(session_id, thread_id=thread)
        session.messages.extend(rows)
        store.put(session)
    if rule is not None:
        session = SimpleNamespace(messages=rows)
        return rule(session.messages)
    return hitl_answerers.whose_turn(thread).asker


def _rows(team: Any) -> list[dict[str, Any]]:
    reem, omar = team.accounts["reem"], team.accounts["omar"]
    return [
        {"role": "user", "content": "an earlier question", "author": omar},
        {"role": "assistant", "content": "done", "turn_id": "T0", "lifecycle": "closed"},
        {"role": "user", "content": "write my notes", "author": reem},
        {"role": "assistant", "content": "", "turn_id": "T1", "lifecycle": "open"},
        {"role": "user", "content": "/steer! also the title", "author": omar},  # a steer from before the flag
        {"role": "user", "content": "/steer use bullets", "author": omar, "steer": True},
    ]


def test_the_turns_asker_wrote_the_message_that_opened_it(team) -> None:
    assert _author_after(team, _rows(team)) == team.accounts["reem"]


def test_control_the_newest_row_made_the_turn_the_steerers(team) -> None:
    assert _author_after(team, _rows(team), rule=_newest_user_row) == team.accounts["omar"]


# ── /api/chat/steer: soft and hard, running and paused ──────────────────


def _steer(team: Any, who: str, mode: str, *, paused: bool, monkeypatch: Any = None,
           check: bool = True) -> tuple[dict[str, Any], list[str], Any]:
    from kazma_core.agent.steer import _soft_steer_buffers

    if not check:
        _no_check(monkeypatch)
    with chat_paused(team) as world:
        graph = world.hitl_state["graph"] if paused else _NotPaused()
        if not paused:
            _running(world)
        with _client(world, graph) as client:
            got = client.post("/api/chat/steer", json={"session_id": world.session, "text": "use bullets",
                                                         "mode": mode}, headers=_as(team, who))
        assert got.status_code == 200, got.text
        return got.json(), _messages(team, world), list(_soft_steer_buffers.get(world.thread) or [])


@pytest.mark.parametrize("mode", ["soft", "hard"])
@pytest.mark.parametrize("paused", [False, True], ids=["running", "paused"])
def test_only_the_turns_asker_steers_it(team, mode: str, paused: bool) -> None:
    refused, saved, queued = _steer(team, "omar", mode, paused=paused)
    assert refused["ok"] is False and refused["reason"] == "not_your_turn", refused
    assert "reem-s205" in refused["message"], refused
    assert not any("use bullets" in m for m in saved), "nothing of the refused steer is saved"
    assert queued == [], "nothing of the refused steer is queued"
    taken, saved, queued = _steer(team, "reem", mode, paused=paused)
    assert taken["ok"] is True, taken
    assert any("use bullets" in m for m in saved) and queued, (saved, queued)


@pytest.mark.parametrize("mode", ["soft", "hard"])
def test_control_another_members_steer_was_taken(team, monkeypatch, mode: str) -> None:
    taken, saved, queued = _steer(team, "omar", mode, paused=False, monkeypatch=monkeypatch, check=False)
    assert taken["ok"] is True and any("use bullets" in m for m in saved) and queued, (taken, saved)


def test_a_steer_is_refused_when_whose_turn_cannot_be_read(team) -> None:
    from kazma_ui import hitl_answerers
    from kazma_ui.sse_chat import _hard_steer_whose

    def away(_thread_id: str) -> Any:
        raise identity.IdentityUnavailable("the identity store is away")

    with chat_paused(team) as world:
        with bind_scope(team.space, team.accounts["reem"]), pytest.MonkeyPatch.context() as patch:
            patch.setattr(hitl_answerers, "whose_turn", away)
            refused = asyncio.run(_hard_steer_whose(world.thread, "note"))
    assert refused["ok"] is False and refused["reason"] == "identity_unavailable", refused
    assert "could not check" in refused["message"]


def test_a_known_asker_whose_name_cannot_be_read_still_refuses_another(team) -> None:
    from kazma_ui.sse_chat import _hard_steer_whose

    def away() -> dict[str, Any]:
        raise identity.IdentityUnavailable("the identity store is away")

    with chat_paused(team) as world:
        with bind_scope(team.space, team.accounts["omar"]), pytest.MonkeyPatch.context() as patch:
            patch.setattr(identity, "read_registry", away)
            refused = asyncio.run(_hard_steer_whose(world.thread, "note"))
    assert refused["reason"] == "not_your_turn" and "another member" in refused["message"], refused


# ── /api/chat/stop and /api/chat/abort ──────────────────────────────────


def _stop(team: Any, who: str, route: str, monkeypatch: Any = None, check: bool = True) -> tuple[dict, _Running, list]:
    from kazma_ui import turn_abort

    if not check:
        _no_check(monkeypatch)
    _with_admin(team)
    aborted: list[str] = []

    async def _abort(thread_id: str, *_a: Any, **_k: Any) -> dict[str, Any]:
        aborted.append(thread_id)
        return {"ok": True}

    with chat_paused(team) as world, pytest.MonkeyPatch.context() as patch:
        patch.setattr(turn_abort, "abort_turn", _abort)
        turn = _running(world)
        with _client(world, _NotPaused()) as client:
            got = client.post(route, json={"session_id": world.session}, headers=_as(team, who))
        assert got.status_code == 200, got.text
        return got.json(), turn, aborted


def test_only_the_asker_or_an_owner_stops_the_turn(team) -> None:
    refused, turn, _ = _stop(team, "omar", "/api/chat/stop")
    assert refused["cancelled"] is False and refused["refused"] is True, refused
    assert "reem-s205" in refused["message"] and turn.cancels == 0
    for who in ("reem", "admin"):
        stopped, turn, _ = _stop(team, who, "/api/chat/stop")
        assert stopped["cancelled"] is True and turn.cancels == 1, (who, stopped)


def test_only_the_asker_or_an_owner_aborts_the_turn(team) -> None:
    refused, _turn, aborted = _stop(team, "omar", "/api/chat/abort")
    assert refused["ok"] is False and refused["reason"] == "not_your_turn" and aborted == [], refused
    assert "reem-s205" in refused["message"]
    for who in ("reem", "admin"):
        done, _turn, aborted = _stop(team, who, "/api/chat/abort")
        assert done == {"ok": True} and aborted, (who, done)


def test_control_another_member_stopped_and_aborted_the_turn(team, monkeypatch) -> None:
    stopped, turn, _ = _stop(team, "omar", "/api/chat/stop", monkeypatch, check=False)
    assert stopped["cancelled"] is True and turn.cancels == 1
    done, _turn, aborted = _stop(team, "omar", "/api/chat/abort", monkeypatch, check=False)
    assert done == {"ok": True} and aborted


# ── /reset and /compact ─────────────────────────────────────────────────


def _clear(team: Any, who: str, command: str, *, paused: bool, monkeypatch: Any = None,
           check: bool = True) -> tuple[str, list[str]]:
    if not check:
        _no_check(monkeypatch)
    _with_admin(team)
    with chat_paused(team) as world:
        graph = world.hitl_state["graph"] if paused else _NotPaused()
        with _client(world, graph) as client:
            got = client.post("/api/chat/stream", json={"message": command, "session_id": world.session},
                              headers=_as(team, who))
        assert got.status_code == 200, got.text
        return got.text, _messages(team, world)


@pytest.mark.parametrize("command", ["/reset", "/compact"])
def test_another_member_never_clears_or_compacts_while_her_card_waits(team, command: str) -> None:
    text, kept = _clear(team, "omar", command, paused=True)
    assert "event: error" in text and "reem-s205" in text and "busy" in text, text
    assert kept == ["write my notes"]


@pytest.mark.parametrize("command", ["/reset", "/compact"])
def test_only_the_chats_opener_or_an_owner_clears_it(team, command: str) -> None:
    text, kept = _clear(team, "omar", command, paused=False)
    assert "event: error" in text and "reem-s205" in text and "started this chat" in text, text
    assert kept == ["write my notes"]
    for who in ("reem", "admin"):
        text, _kept = _clear(team, who, command, paused=False)
        assert "started this chat" not in text and "busy" not in text, (who, text)


def test_the_owner_never_clears_while_a_members_card_waits(team) -> None:
    text, kept = _clear(team, "admin", "/reset", paused=True)
    assert "reem-s205" in text and kept == ["write my notes"], text


def test_control_another_member_cleared_the_chat(team, monkeypatch) -> None:
    text, kept = _clear(team, "omar", "/reset", paused=True, monkeypatch=monkeypatch, check=False)
    assert "Conversation cleared" in text and kept == [], text


# ── a new message while another member's turn runs ──────────────────────


def _send(team: Any, who: str, monkeypatch: Any, *, check: bool = True) -> tuple[Any, _Running, list[str]]:
    from kazma_ui import sse_chat

    if not check:
        _no_check(monkeypatch)
    # The supersede comes after the provider's key check; this world has none.
    monkeypatch.setattr(sse_chat, "_key_is_usable", lambda _key: True)
    with chat_paused(team) as world:
        turn = _running(world)
        with _client(world, _NotPaused()) as client:
            try:
                got: Any = client.post("/api/chat/stream", json={"message": "and also this",
                                                                  "session_id": world.session},
                                       headers=_as(team, who))
            except _Superseded:
                got = "superseded"
        return got, turn, _messages(team, world)


def test_another_members_message_never_cancels_her_running_turn(team, monkeypatch) -> None:
    got, turn, saved = _send(team, "omar", monkeypatch)
    assert got != "superseded" and turn.cancels == 0
    assert "event: error" in got.text and "answering reem-s205" in got.text, got.text
    assert all("and also this" not in m for m in saved)


def test_her_own_new_message_supersedes_as_before(team, monkeypatch) -> None:
    got, turn, _saved = _send(team, "reem", monkeypatch)
    assert got == "superseded" and turn.cancels >= 1


def test_control_another_members_message_cancelled_her_turn(team, monkeypatch) -> None:
    got, turn, _saved = _send(team, "omar", monkeypatch, check=False)
    assert got == "superseded" and turn.cancels >= 1


def test_a_voice_utterance_never_cancels_her_running_turn(team) -> None:
    from kazma_ui.voice_turn import run_voice_user_turn

    with chat_paused(team) as world, bind_scope(team.space, team.accounts["omar"]):
        turn = _running(world)
        result = asyncio.run(run_voice_user_turn(graph=_NotPaused(), session=None, thread_id=world.thread,
                                                 session_id=world.session, user_text="and also this"))
    assert result.error and "reem-s205" in result.error and turn.cancels == 0, result


# ── nothing changes while Spaces is off ─────────────────────────────────


def test_with_spaces_off_anyone_stops_as_before(team, monkeypatch) -> None:
    from kazma_ui import hitl_answerers

    def asked(*_a: Any, **_k: Any) -> None:
        raise AssertionError("whose turn is not read while Spaces is off")

    monkeypatch.setattr(hitl_answerers, "turn_control_refusal", asked)
    with chat_paused(team) as world:
        turn = _running(world)
        monkeypatch.setattr(scope, "_enforced", False)
        with _client(world, _NotPaused()) as client:
            got = client.post("/api/chat/stop", json={"session_id": world.session}, headers=_as(team, "omar"))
    assert got.json()["cancelled"] is True and turn.cancels == 1


# ── a long task is its person's: its steer and its questions (2026-12) ──


@pytest.fixture
def tasks_on(tmp_path, monkeypatch):
    """The long-task runtime on, its records in a file of this test's own
    (the process's store put back exactly as it was: tests/_ledger_here.py)."""
    from kazma_core.agent import task_ledger
    from kazma_core.config_store import get_config_store

    from tests._ledger_here import ledger_store_in

    store = get_config_store()
    store.set("agent.task_runtime.enabled", True, "agent")
    ledger_store_in(tmp_path, monkeypatch)
    try:
        yield task_ledger
    finally:
        store.delete("agent.task_runtime.enabled")


def _task_of(space: str, asker: str, thread: str, *, waiting: dict[str, Any] | None = None) -> Any:
    """The task *asker*'s turn makes on *thread* (the real ``task_plan``
    create), running, or waiting on *waiting*."""
    from kazma_core.agent import task_plan_tool
    from kazma_core.agent.task_ledger import get_ledger_store

    with bind_scope(space, asker):
        task_plan_tool._apply_task_plan(
            thread, "create", steps=[{"title": "write the notes", "kind": "read"}], after="", step_id="",
            into=None, call_id="", output="", reason="", offset=0, preset=None, current_iter=0)
        store = get_ledger_store()
        led = store.active_for(thread)
        if waiting is not None:
            led.task_state, led.waiting_on = "waiting", dict(waiting)
            store.save(led)
        return store.active_for(thread)


def _task_now(space: str, asker: str, thread: str) -> Any:
    from kazma_core.agent.task_ledger import get_ledger_store

    with bind_scope(space, asker):
        return get_ledger_store().active_for(thread)


def _nobody_asked(monkeypatch: Any) -> None:
    """Today's code: whose task it is is never asked."""
    from kazma_core.agent import task_ledger

    monkeypatch.setattr(task_ledger, "another_persons_task", lambda *_a, **_k: "")


_READ_ONLY = {"kind": "answer", "ref": "read_only"}
_UNKNOWN = {"kind": "effect_uncertain", "ref": "e1", "tool": "file_write", "step_id": "s1"}


def test_a_task_names_the_person_whose_turn_made_it(team, tasks_on) -> None:
    with chat_paused(team) as world:
        led = _task_of(team.space, team.accounts["reem"], world.thread)
    assert led.asker == team.accounts["reem"], "the task's person was not recorded"


def test_a_new_task_on_the_chat_is_its_makers(team, tasks_on) -> None:
    """The chat's record outlives its tasks: Omar's task after Reem's is his."""
    with chat_paused(team) as world:
        first = _task_of(team.space, team.accounts["reem"], world.thread)
        with bind_scope(team.space, team.accounts["reem"]):
            first.task_state = "done"
            tasks_on.get_ledger_store().save(first)
        led = _task_of(team.space, team.accounts["omar"], world.thread)
    assert led.asker == team.accounts["omar"]


# The web chat and voice, with no turn running in this process.


def _web_say(team: Any, who: str, monkeypatch: Any, text: str, *,
             waiting: dict[str, Any] | None = None) -> tuple[str, Any, list[str], list]:
    """*who*'s message on the chat while Reem's task runs (or waits) and no
    turn of hers runs in this process: the stream's text, her task after,
    the saved rows, the turns it started."""
    from kazma_ui import sse_chat

    monkeypatch.setattr(sse_chat, "_key_is_usable", lambda _key: True)
    with chat_paused(team) as world:
        _task_of(team.space, team.accounts["reem"], world.thread, waiting=waiting)
        with _client(world, _NotPaused()) as client:
            got = client.post("/api/chat/stream", json={"message": text, "session_id": world.session},
                              headers=_as(team, who))
        assert got.status_code == 200, got.text
        after = _task_now(team.space, team.accounts["reem"], world.thread)
        return got.text, after, _messages(team, world), list(world.resumed)


@pytest.mark.parametrize("text, line", [
    ("and use bullets", "answering reem-s205"),
    ("واستخدم النقاط من فضلك في الملاحظات", "هذه المحادثة تجيب reem-s205"),
], ids=["en", "ar"])
def test_another_members_message_never_steers_her_task(team, tasks_on, monkeypatch, text, line) -> None:
    said, task, saved, turns = _web_say(team, "omar", monkeypatch, text)
    assert "event: error" in said and line in said, said
    assert task.steer_inbox == [], "Omar's message went into Reem's task"
    assert all(text not in m for m in saved) and turns == [], (saved, turns)
    said, task, _saved, _turns = _web_say(team, "reem", monkeypatch, text)
    assert '"steered"' in said and task.steer_inbox == [text], said


def test_control_today_another_members_message_steers_her_task(team, tasks_on, monkeypatch) -> None:
    _nobody_asked(monkeypatch)
    said, task, _saved, _turns = _web_say(team, "omar", monkeypatch, "and use bullets")
    assert '"steered"' in said and task.steer_inbox == ["and use bullets"], said


@pytest.mark.parametrize("waiting, answer", [(_READ_ONLY, "yes"), (_UNKNOWN, "done"), (_UNKNOWN, "تم")],
                         ids=["read_only", "unknown_outcome", "unknown_outcome_ar"])
def test_another_member_never_starts_a_turn_on_her_waiting_task(team, tasks_on, monkeypatch,
                                                                waiting, answer) -> None:
    said, task, saved, turns = _web_say(team, "omar", monkeypatch, answer, waiting=waiting)
    assert "event: error" in said and "reem-s205" in said, said
    assert turns == [] and task.task_state == "waiting" and task.waiting_on == waiting, (turns, task)
    assert all(answer not in m for m in saved)


def test_control_today_another_member_starts_a_turn_on_her_waiting_task(team, tasks_on, monkeypatch) -> None:
    """The route saves the message that opens a turn right before it runs."""
    _nobody_asked(monkeypatch)
    said, _task, saved, _turns = _web_say(team, "omar", monkeypatch, "done", waiting=_UNKNOWN)
    assert "reem-s205" not in said and "done" in saved, (said, saved)


def _voice_say(team: Any, who: str, text: str) -> tuple[Any, Any]:
    from kazma_ui.voice_turn import run_voice_user_turn

    with chat_paused(team) as world:
        _task_of(team.space, team.accounts["reem"], world.thread)
        with bind_scope(team.space, team.accounts[who]):
            result = asyncio.run(run_voice_user_turn(graph=_NotPaused(), session=None, thread_id=world.thread,
                                                     session_id=world.session, user_text=text))
        return result, _task_now(team.space, team.accounts["reem"], world.thread)


def test_another_members_utterance_never_steers_her_task(team, tasks_on) -> None:
    result, task = _voice_say(team, "omar", "and use bullets")
    assert result.error and "answering reem-s205" in result.error and task.steer_inbox == [], result
    result, task = _voice_say(team, "reem", "and use bullets")
    assert "Added to the running task" in result.text and task.steer_inbox == ["and use bullets"], result


def test_control_today_another_members_utterance_steers_her_task(team, tasks_on, monkeypatch) -> None:
    _nobody_asked(monkeypatch)
    result, task = _voice_say(team, "omar", "and use bullets")
    assert not result.error and task.steer_inbox == ["and use bullets"], result


# The answers the task's question reads.


def _answer(team: Any, who: str, waiting: dict[str, Any], words: str) -> tuple[Any, Any]:
    from kazma_core.agent.task_check import apply_read_only_answer
    from kazma_core.agent.task_parking import _apply_effect_uncertain_answer

    with chat_paused(team) as world:
        led = _task_of(team.space, team.accounts["reem"], world.thread, waiting=waiting)
        with bind_scope(team.space, team.accounts[who]):
            if waiting is _READ_ONLY:
                return apply_read_only_answer(led, words), led
            return _apply_effect_uncertain_answer(led, words), led


@pytest.mark.parametrize("words, decided", [("done", "done"), ("تم", "done"), ("retry", "retry")])
def test_only_she_answers_her_tasks_unknown_outcome(team, tasks_on, words, decided) -> None:
    outcome, led = _answer(team, "omar", _UNKNOWN, words)
    assert outcome is None and led.waiting_on == _UNKNOWN and led.task_state == "waiting", outcome
    outcome, led = _answer(team, "reem", _UNKNOWN, words)
    assert outcome == decided and led.task_state == "running", outcome


@pytest.mark.parametrize("words", ["yes", "نعم", "also check the dates"])
def test_only_she_answers_her_tasks_read_only_question(team, tasks_on, words) -> None:
    outcome, led = _answer(team, "omar", _READ_ONLY, words)
    assert outcome == "another_persons" and led.waiting_on == _READ_ONLY and led.steer_inbox == [], outcome
    outcome, _led = _answer(team, "reem", _READ_ONLY, words)
    assert outcome in ("keep_read_only", "steer"), outcome


def test_control_today_another_member_answers_her_tasks_question(team, tasks_on, monkeypatch) -> None:
    _nobody_asked(monkeypatch)
    outcome, _led = _answer(team, "omar", _UNKNOWN, "done")
    assert outcome == "done"
    outcome, _led = _answer(team, "omar", _READ_ONLY, "no")
    assert outcome == "clear_read_only"


# Whose task a task from before is, and before Spaces.


def test_a_task_from_before_its_person_was_recorded_is_the_chats_openers(team, tasks_on) -> None:
    from kazma_core.agent.task_ledger import TaskOfAnotherPerson, get_ledger_store, steer_running_task

    with chat_paused(team) as world:
        led = _task_of(team.space, team.accounts["reem"], world.thread)
        with bind_scope(team.space, team.accounts["reem"]):
            led.asker = ""
            get_ledger_store().save(led)
        with bind_scope(team.space, team.accounts["omar"]), pytest.raises(TaskOfAnotherPerson) as refused:
            steer_running_task(world.thread, "and use bullets")
        assert refused.value.asker == team.accounts["reem"]
        with bind_scope(team.space, team.accounts["reem"]):
            assert steer_running_task(world.thread, "and use bullets") is True


def test_with_spaces_off_anyone_steers_a_task_as_before(team, tasks_on, monkeypatch) -> None:
    from kazma_core.agent.task_ledger import steer_running_task

    with chat_paused(team) as world:
        _task_of(team.space, team.accounts["reem"], world.thread)
        monkeypatch.setattr(scope, "_enforced", False)
        with bind_scope(team.space, team.accounts["omar"]):
            assert steer_running_task(world.thread, "and use bullets") is True


# A chat app's group bound to the space: the plain message.


async def _gateway_task(w: Any, platform: str, *, waiting: dict[str, Any] | None = None) -> str:
    """Rami's message opens the group's chat in Garden; Dana's task runs
    (or waits) on it, with no turn of hers running: a test that has it
    running holds her turn (``task_liveness.driving``). Returns the thread."""
    await _said(w, platform, "dana", "/space Garden")
    await _said(w, platform, "rami", "hello, which beds need water?")
    thread = w.graph.runs[-1][1]
    _task_of(w.garden["id"], w.who["dana"], thread, waiting=waiting)
    return thread


def _inbox(w: Any, thread: str) -> list[str]:
    return list(_task_now(w.garden["id"], w.who["dana"], thread).steer_inbox)


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
def test_another_members_plain_message_never_steers_her_task(world, tasks_on, platform) -> None:  # noqa: F811
    async def run() -> None:
        thread = await _gateway_task(world, platform)
        runs = len(world.graph.runs)
        # Her task runs: a turn of hers drives it (task_liveness).
        with driving(thread):
            said = await _said(world, platform, "rami", "use roses in the east beds")
            assert "is answering dana-" in said and "your message was not sent" in said, said
            assert _inbox(world, thread) == [] and len(world.graph.runs) == runs, "Rami's message reached her task"
            said = await _said(world, platform, "dana", "use roses in the east beds")
            assert "Added to the running task" in said, said
            assert _inbox(world, thread) == ["use roses in the east beds"]

    asyncio.run(run())


def test_the_chat_apps_refusal_is_in_his_language(world, tasks_on) -> None:  # noqa: F811
    async def run() -> None:
        thread = await _gateway_task(world, "telegram")
        said = await _said(world, "telegram", "rami", "استخدم الورد الجوري في الأحواض الشرقية من فضلك")
        assert "هذه المحادثة تجيب" in said and _inbox(world, thread) == [], said

    asyncio.run(run())


@pytest.mark.parametrize("waiting, answer", [(_READ_ONLY, "no"), (_UNKNOWN, "done"), (_UNKNOWN, "تم")],
                         ids=["read_only", "unknown_outcome", "unknown_outcome_ar"])
def test_another_members_answer_never_reaches_her_waiting_task(world, tasks_on, waiting, answer) -> None:  # noqa: F811
    async def run() -> None:
        thread = await _gateway_task(world, "telegram", waiting=waiting)
        runs = len(world.graph.runs)
        said = await _said(world, "telegram", "rami", answer)
        assert "dana-" in said and len(world.graph.runs) == runs, (said, "Rami's answer started a turn")
        led = _task_now(world.garden["id"], world.who["dana"], thread)
        assert led.task_state == "waiting" and led.waiting_on == waiting

    asyncio.run(run())


def test_control_today_another_members_plain_message_steers_her_task(world, tasks_on, monkeypatch) -> None:  # noqa: F811
    _nobody_asked(monkeypatch)

    async def run() -> None:
        thread = await _gateway_task(world, "telegram")
        with driving(thread):
            said = await _said(world, "telegram", "rami", "use roses in the east beds")
        assert "Added to the running task" in said and _inbox(world, thread) == ["use roses in the east beds"]

    asyncio.run(run())
