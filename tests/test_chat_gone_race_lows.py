"""The three Lows of the review of the delete-chat fix (ec538d779).

L1 -- an Approve that won the race with a chat's going away ran its call on
the deleted chat, and a claimed gate the end took was recorded ``approve``
though its call never ran. Now a drive that carries out a recorded decision
starts only through ``chat_runs_end.begin_drive``, in the same step as it is
registered, and an end takes each gate's token before ending it: one of the
two wins, deterministically. The record keeps the person's decision and says
what became of the call (``hitl_gates.chat_gone_fate``): ``not_run`` when
the end took it first, ``cut`` (an error: it may have run) when its drive had
started. Driven here at the route itself (the delete lands in the step
between recording the decision and starting its drive) and at the end (the
person's Approve lands between the end's read and its write), for every way a
chat goes away.

L2 -- an ended resuming Deny read "while its approved call ran" and the
daily digest counted it as an approval that could not resume. Now every fate
is worded per decision in English and Arabic from the catalog
(``runs.gate_fate.<fate>``): the gate's message, Running work's line, and the
digest's key (a denial is counted as a denial, an expiry as an expiry).

L3 -- after archive and un-archive a cut turn's Continue did not come back
and nothing said why; a turn cut in a chat archived before the start was
skipped without a word. Now archiving ends the cut turn in its checkpoint
and the chat says why, in the reader's language; the start pass does the
same for an archived chat's cut turn, with a log line.

The gates read the product source: every function that records a decision
and starts its drive asks ``begin_drive`` first with no await in between,
and a gone chat's gates end only through ``end_gate``. Planted functions
are their negative controls.
"""

from __future__ import annotations

import ast
import asyncio
import logging
import re
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from kazma_core.safety import hitl_gates
from kazma_core.safety.hitl_gates import CHAT_GONE_FATES, TIMEOUT_ACTOR, TransitionConflict
from kazma_ui import chat_runs_end, reply_sink, runs_chat_turn, turn_resume
from kazma_ui.chat_runs_end import begin_drive, chat_went_away, drive_clock, end_chat_runs
from kazma_ui.i18n import t

import tests.test_chat_gone_ends_runs as _gone
from tests._as_request import as_owner
from tests.test_chat_gone_ends_runs import _waiting_chat

#: The delete-chat tests' fixtures: a private chat store, the real chat and
#: Dashboard routes over it.
store = _gone.store
web = _gone.web

REPO = Path(__file__).resolve().parents[1]
_ARABIC = re.compile(r"[؀-ۿ]")


def _gate(gate_id: str) -> Any:
    row = hitl_gates.gate_for(gate_id)
    assert row is not None
    return row


def _fate(gate_id: str) -> str:
    row = _gate(gate_id)
    return hitl_gates.ended_fate(row.state, row.decision, row.actor, row.ended_reason)


def _both(fate: str) -> str:
    """A gate's message: its fate in Arabic and in English, from the catalog
    (Arabic first, the one order of a text in both languages)."""
    return "\n".join(t(f"runs.gate_fate.{fate}", lang) for lang in ("ar", "en"))


def _claim(gate_id: str, decision: str = "approve", actor: str = "owner", *, resuming: bool = False) -> None:
    """A person's answer, as ``record_gate_decision`` records it."""
    hitl_gates.claim_gate(gate_id, decision, actor)
    if resuming:
        hitl_gates.mark_resuming(gate_id)


# ── L1 at the route: the delete lands between the decision and its drive ──


def _approve_route(monkeypatch: pytest.MonkeyPatch, chat: Any, *, in_the_window: Any = None,
                   real_record: bool = False) -> Any:
    """The real ``/api/approve`` over the real gate registry: the decision is
    recorded as ``record_gate_decision`` records it (claim, resuming), and
    *in_the_window* runs in the step between that and the drive (the scope
    grants, off the loop). The drive itself is recorded, never run."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import auth, hitl_decision, hitl_status, turn_runtime
    from kazma_ui.routes_direct import misc
    from kazma_ui.sse_chat import _streaming as streaming

    payload = {"type": "hitl_approval", "tool": "python_exec", "args": {"code": "print(1)"},
               "interrupt_id": chat.gate_id}
    snapshot = SimpleNamespace(next=("tool_worker",), values={},
                               tasks=[SimpleNamespace(interrupts=[SimpleNamespace(id=chat.gate_id, value=payload)])])
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=snapshot))
    builder = SimpleNamespace(app=FastAPI(), _hitl_state={"graph": graph, "checkpointer": object()},
                              _graph_holder={"graph": graph}, session_store=None)

    async def record(thread_id: str, *, decision: str, interrupt_id: str = "", **_: Any) -> str:
        await asyncio.to_thread(_claim, interrupt_id, hitl_decision.DECISIONS[decision][1], resuming=True)
        return interrupt_id

    def grants(thread_id: str, approved: bool, scope: Any, *_: Any) -> Any:
        if in_the_window is not None:
            in_the_window()
        return scope

    drive = AsyncMock()
    monkeypatch.setattr(auth, "get_kazma_secret", lambda: "")
    monkeypatch.setattr(misc, "_gate_not_pending", AsyncMock(return_value=""))
    monkeypatch.setattr(misc, "_attach_hitl_view", lambda body, *a, **k: body)
    if not real_record:
        monkeypatch.setattr(hitl_status, "persisted_hitl_for_thread", lambda _: None)
    monkeypatch.setattr(turn_runtime, "resolve_session_id", lambda _: chat.session_id)
    monkeypatch.setattr(reply_sink, "resolve_reply_turn", lambda *a: chat.turn_id)
    if not real_record:  # else the real recorder: claim, resuming, then the transcript stamp
        monkeypatch.setattr(hitl_decision, "record_gate_decision", record)
    monkeypatch.setattr(misc, "_apply_scope_grants", grants)
    monkeypatch.setattr(streaming, "_drive_graph_to_journal", drive)
    misc.register_misc_routes(builder)
    with TestClient(builder.app) as client:
        answer = client.post(f"/api/approve/{chat.thread_id}",
                             json={"action": "approve", "interrupt_id": chat.gate_id, "scope": "once"})
    misc._resume_inflight.discard(chat.thread_id)
    return SimpleNamespace(answer=answer, drive=drive)


def test_an_approve_whose_chat_is_deleted_before_its_drive_never_runs(store, monkeypatch) -> None:
    """L1, the second window: the delete lands after the decision is
    recorded and before its drive starts. The call does not run, the person
    is told why, and the record keeps their Approve and says it did not run."""
    chat = _waiting_chat(store)
    seen = _approve_route(monkeypatch, chat,
                          in_the_window=lambda: chat_went_away(chat.thread_id, reason="chat_deleted"))
    assert seen.answer.status_code == 409, seen.answer.text
    assert seen.answer.json()["reason"] == "chat_gone"
    assert seen.answer.json()["error"] == t("chat.decision_chat_gone", "en")
    seen.drive.assert_not_called()
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.actor, gate.ended_reason) == ("settled", "approve", "owner",
                                                                           "chat_deleted"), gate
    assert _fate(chat.gate_id) == "not_run"
    assert gate.message == _both("not_run")
    assert hitl_gates.gate_outcomes_since(0) == {"not_run": 1}
    assert runs_chat_turn._ended_turns()[chat.thread_id].approval == "not_run"


def test_control_the_same_approve_with_its_chat_there_runs(store, monkeypatch) -> None:
    """Control: nothing lands in the window -- the drive starts, once, and
    the gate is resuming (the harness sees a drive when there is one)."""
    chat = _waiting_chat(store)
    seen = _approve_route(monkeypatch, chat)
    assert seen.answer.status_code == 200, seen.answer.text
    assert seen.drive.call_count == 1
    assert _gate(chat.gate_id).state == "resuming"


# ── L1 at the end: the Approve lands between the end's read and its write ──


def _answer_after_the_read(monkeypatch: pytest.MonkeyPatch, gate_id: str, *, resuming: bool) -> list[bool]:
    """The person's Approve lands right after the end has read the gate
    pending, before it writes: the race, deterministically."""
    real = hitl_gates.live_gates
    fired: list[bool] = []

    def read_then_answer(thread_id: str) -> list[Any]:
        rows = real(thread_id)
        if not fired:
            fired.append(True)
            _claim(gate_id, resuming=resuming)
        return rows

    monkeypatch.setattr(hitl_gates, "live_gates", read_then_answer)
    return fired


def _delete(web_: Any, chat: Any) -> None:
    assert web_.client.delete(f"/api/chat/sessions/{chat.session_id}").json() == {"status": "ok"}


def _archive(web_: Any, chat: Any) -> None:
    assert web_.client.post(f"/api/chat/sessions/{chat.session_id}/archive").json()["archived"] is True


def _clear_all(web_: Any, chat: Any) -> None:
    assert web_.client.post("/api/sessions/clear-all").json()["deleted"] is True


def _store_limit(web_: Any, chat: Any) -> None:
    chat_went_away(chat.thread_id, reason="chat_store_full")


def _reset(web_: Any, chat: Any) -> None:
    assert "event: done" in web_.client.post("/api/chat/stream",
                                             json={"session_id": chat.session_id, "message": "/reset"}).text


#: Every way in to the end: the delete route, an archive, clear-all, /reset
#: (on the loop) and the store's limit (from a thread).
WAYS = {"deleted": (_delete, "chat_deleted"), "archived": (_archive, "chat_archived"),
        "clear_all": (_clear_all, "chat_cleared"), "reset": (_reset, "chat_cleared"),
        "store_limit": (_store_limit, "chat_store_full")}


@pytest.mark.parametrize("resuming", [False, True], ids=["claimed", "resuming"])
@pytest.mark.parametrize("way", sorted(WAYS))
def test_an_approve_landing_inside_the_end_is_taken_and_never_runs(store, web, monkeypatch, way,
                                                                   resuming) -> None:
    """L1, the first window, every way a chat goes away: the end read the
    gate pending, the person's Approve landed, the end's write missed. The
    end reads it again and takes it: the decision is kept, the call is
    recorded as not run, and the route's next step can neither resume it nor
    start its drive."""
    chat = _waiting_chat(store)
    fired = _answer_after_the_read(monkeypatch, chat.gate_id, resuming=resuming)
    ender, reason = WAYS[way]
    ender(web, chat)
    assert fired
    gate = _gate(chat.gate_id)
    assert not gate.is_live, gate
    assert (gate.decision, gate.actor, gate.ended_reason) == ("approve", "owner", reason), gate
    assert _fate(chat.gate_id) == "not_run"
    if not resuming:
        with pytest.raises(TransitionConflict):
            hitl_gates.mark_resuming(chat.gate_id)         # the route's next step
    assert begin_drive(chat.thread_id, chat.gate_id, since=drive_clock()) is False


def test_control_the_end_that_wrote_once_leaves_the_approve_to_run(store, web, monkeypatch) -> None:
    """Control: the end as it was on ec538d779 (one write, no second read)
    leaves the claimed gate live; the route resumes it and its drive starts."""
    from kazma_core.safety.hitl_gates import end_gate

    def once(row: Any, outcome: str, reason: str, *, waiting_only: bool) -> str:
        return "not_needed" if end_gate(row.gate_id, row.state, outcome=outcome) is not None else ""

    monkeypatch.setattr(chat_runs_end, "_end_one", once)
    chat = _waiting_chat(store)
    _answer_after_the_read(monkeypatch, chat.gate_id, resuming=False)
    _delete(web, chat)
    assert _gate(chat.gate_id).state == "claimed"
    hitl_gates.mark_resuming(chat.gate_id)                 # the route goes on


def test_a_drive_that_started_first_is_cut_and_its_call_may_have_run(store, web) -> None:
    """L1: the drive started before the chat went away. The end leaves no
    "not run" claim: the gate is an error with the decision kept, worded
    "whether it ran is not known"."""
    chat = _waiting_chat(store)
    _claim(chat.gate_id, resuming=True)
    assert begin_drive(chat.thread_id, chat.gate_id, since=drive_clock()) is True
    _delete(web, chat)
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.ended_reason) == ("error", "approve", "chat_deleted"), gate
    assert _fate(chat.gate_id) == "cut"
    # Arabic first, then English; a call that may have run is named, with how
    # to check it (2026-12, tests/test_unknown_outcome_says_how_to_check.py).
    arabic, english = gate.message.splitlines()
    assert (arabic, english) != tuple(_both("cut").splitlines()), "the call is named, with how to check it"
    assert arabic.startswith(t("runs.gate_fate.cut", "ar")) and "python_exec" in arabic, arabic
    assert english.startswith(t("runs.gate_fate.cut", "en")) and "python_exec" in english, english
    assert hitl_gates.gate_outcomes_since(0) == {"cut": 1}


def test_control_the_same_gate_with_no_drive_is_not_run(store, web) -> None:
    """Control: the same resuming gate whose drive never started."""
    chat = _waiting_chat(store)
    _claim(chat.gate_id, resuming=True)
    _delete(web, chat)
    assert (_gate(chat.gate_id).state, _fate(chat.gate_id)) == ("settled", "not_run")


def test_no_drive_starts_while_its_chat_is_being_ended(store, monkeypatch) -> None:
    """L1: from the moment an end begins, a drive on its thread is refused --
    asked while the end reads the gates, deterministically."""
    chat = _waiting_chat(store)
    real = hitl_gates.live_gates
    asked: list[bool] = []

    def read(thread_id: str) -> list[Any]:
        asked.append(begin_drive(chat.thread_id, "another-gate", since=drive_clock()))
        return real(thread_id)

    monkeypatch.setattr(hitl_gates, "live_gates", read)
    asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", waiting_only=True))
    assert asked == [False]
    # Control: once it is over (archived, not deleted), a new gate's drive starts.
    assert begin_drive(chat.thread_id, "a-later-gate", since=drive_clock()) is True


# ── L2: what happened, per decision, said and counted ───────────────────


@pytest.mark.parametrize("drove", [False, True], ids=["not-driven", "driven"])
@pytest.mark.parametrize(("decision", "actor", "fate", "key"), [
    ("deny", "owner", "denied", "deny"),
    ("deny", TIMEOUT_ACTOR, "expired", "timeout"),
], ids=["deny", "expiry"])
def test_an_ended_denial_is_said_and_counted_as_what_it_was(store, web, decision, actor, fate, key,
                                                           drove) -> None:
    """L2: a resuming Deny (or expiry) whose chat went away is no failed
    resume and no approved call: settled, its decision kept, worded per
    decision, counted as a denial or an expiry."""
    chat = _waiting_chat(store)
    _claim(chat.gate_id, decision, actor, resuming=True)
    if drove:
        assert begin_drive(chat.thread_id, chat.gate_id, since=drive_clock())
    _delete(web, chat)
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.actor) == ("settled", decision, actor), gate
    assert _fate(chat.gate_id) == fate
    assert gate.message == _both(fate)
    assert "approved" not in gate.message
    assert hitl_gates.gate_outcomes_since(0) == {key: 1}


def test_control_an_ended_driven_approve_is_the_one_cut(store, web) -> None:
    """Control: the same with an Approve whose drive started -- the one
    fate that is an error, said differently from a denial."""
    chat = _waiting_chat(store)
    _claim(chat.gate_id, resuming=True)
    begin_drive(chat.thread_id, chat.gate_id, since=drive_clock())
    _delete(web, chat)
    assert _gate(chat.gate_id).state == "error"
    assert t("runs.gate_fate.cut", "en") != t("runs.gate_fate.denied", "en")


def test_every_fate_is_worded_in_english_and_arabic_and_counted() -> None:
    """L2: each fate has its words in both languages, and the digest a word
    for each key a fate is counted under."""
    from kazma_core.observability.daily_digest import _OUTCOME_WORDS
    from kazma_core.safety.hitl_gates import _DIGEST_KEY

    for fate in CHAT_GONE_FATES:
        en, ar = t(f"runs.gate_fate.{fate}", "en"), t(f"runs.gate_fate.{fate}", "ar")
        assert en and en != f"runs.gate_fate.{fate}", fate
        assert _ARABIC.search(ar) and ar != en, fate
    for key in {*_DIGEST_KEY.values(), "not_needed", "cleared"}:
        assert key in _OUTCOME_WORDS, key
    assert "approve" not in _DIGEST_KEY.values()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_running_work_says_what_became_of_the_approval(store, web, lang) -> None:
    """L2: Running work's line for the ended turn says why it ended and what
    became of its approval, in the reader's language."""
    from kazma_core.runs import registry
    from kazma_core.runs.text import ended_word, format_listing

    chat, plain = _waiting_chat(store), _waiting_chat(store, gate=False)
    _claim(chat.gate_id)
    _delete(web, chat)
    _delete(web, plain)
    listing = asyncio.run(registry.list_runs(kinds=("chat_turn",), now=time.time()))
    runs = {run.native_id: run for run in listing.runs}
    assert runs[chat.thread_id].ended_gate == "not_run"
    line = format_listing([runs[chat.thread_id]], {}, lang=lang, include_finished=True)
    assert t("runs.ended.chat_deleted", lang) in line and t("runs.gate_fate.not_run", lang) in line, line
    # Control: a turn that waited on no approval says only why it ended.
    assert runs[plain.thread_id].ended_gate == ""
    assert ended_word("chat_deleted", lang, runs[plain.thread_id].ended_gate) == t("runs.ended.chat_deleted", lang)


# ── L3: a cut turn in an archived chat ends, and the chat says why ───────


def _cut_turn(chat: Any) -> None:
    """A turn a restart cut while a tool ran (left to the owner), its reply
    row still open, as after a restart (no reply turn in memory)."""
    reply_sink.reset_reply_turns()
    turn_resume._left[chat.thread_id] = turn_resume.CutTurn(
        thread_id=chat.thread_id, at=time.time(), next=("tools",), unknown=["python_exec"])


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_archived_chats_cut_turn_ends_and_the_chat_says_why(store, web, lang) -> None:
    """L3: archiving ends the cut turn in its checkpoint (no start brings it
    back) and the chat says why, in the reader's language; un-archived, the
    line is there. Before, nothing was written and the turn came back at the
    next start."""
    from kazma_ui.i18n import set_install_language

    chat = _waiting_chat(store, gate=False)
    _cut_turn(chat)
    set_install_language(lang)
    try:
        _archive(web, chat)
    finally:
        set_install_language("en")
    assert turn_resume.cut_turns() == {}
    assert web.graph.updates and web.graph.updates[-1]["task_status"] == "abandoned"
    assert runs_chat_turn._ended_turns()[chat.thread_id].reason == "chat_archived"
    assert web.client.post(f"/api/chat/sessions/{chat.session_id}/unarchive").json()["status"] == "ok"
    with as_owner():
        rows = store.get(chat.session_id).messages
    assert rows[-1]["role"] == "assistant" and rows[-1]["content"] == t("chat.cut_turn_archived", lang), rows
    assert not any(row.get("open") for row in rows), rows      # the cut turn's row is closed
    if lang == "ar":
        assert _ARABIC.search(rows[-1]["content"])


def test_control_an_archive_with_no_cut_turn_says_nothing_of_one(store, web) -> None:
    chat = _waiting_chat(store, gate=False)
    reply_sink.reset_reply_turns()
    _archive(web, chat)
    with as_owner():
        rows = store.get(chat.session_id).messages
    assert all(row.get("content") != t("chat.cut_turn_archived", "en") for row in rows)
    assert web.graph.updates == []


def _cut_graph() -> tuple[Any, Any]:
    """A real graph whose turn a restart cut before its tools ran."""
    from typing import TypedDict

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict, total=False):
        messages: list
        task_status: str
        auto_continue: bool

    builder = StateGraph(State)
    builder.add_node("think", lambda state: {})
    builder.add_node("tools", lambda state: {})
    builder.add_edge(START, "think")
    builder.add_edge("think", "tools")
    builder.add_edge("tools", END)
    saver = InMemorySaver()
    return builder.compile(checkpointer=saver, interrupt_before=["tools"]), saver


def test_a_start_ends_an_archived_chats_cut_turn_and_says_why(store, monkeypatch, caplog) -> None:
    """L3, the start pass: a turn cut in a chat archived before the start is
    logged, ended in its checkpoint, said in its chat and listed ended -- it
    was skipped without a word. The chat that shows is continued (control)."""
    graph, saver = _cut_graph()
    showing, archived = _waiting_chat(store, gate=False), _waiting_chat(store, gate=False)
    reply_sink.reset_reply_turns()
    with as_owner():
        store.set_archived(archived.session_id, True)
    continued: list[str] = []

    async def fake_continue(graph_: Any, turn: Any, **_: Any) -> tuple[bool, str]:
        continued.append(turn.thread_id)
        return True, "The turn continues."

    monkeypatch.setattr(turn_resume, "continue_turn", fake_continue)

    async def scenario() -> Any:
        for chat in (showing, archived):
            await graph.ainvoke({"messages": [{"role": "user", "content": "go"}]},
                                {"configurable": {"thread_id": chat.thread_id, "checkpoint_ns": ""}})
        await turn_resume.resume_cut_turns(lambda: graph, lambda: saver, delay_s=0)
        return await graph.aget_state({"configurable": {"thread_id": archived.thread_id, "checkpoint_ns": ""}})

    with as_owner(), caplog.at_level(logging.INFO, logger="kazma_ui.turn_resume"):
        snapshot = asyncio.run(scenario())
    assert continued == [showing.thread_id]
    assert snapshot.values.get("task_status") == "abandoned"
    assert any(archived.thread_id[:12] in r.getMessage() and "archived chat" in r.getMessage()
               for r in caplog.records), caplog.text
    with as_owner():
        rows = store.get(archived.session_id).messages
        shown = store.get(showing.session_id).messages
    assert rows[-1]["content"] == t("chat.cut_turn_archived", "en"), rows
    assert all(row.get("content") != t("chat.cut_turn_archived", "en") for row in shown)
    assert runs_chat_turn._ended_turns()[archived.thread_id].reason == "chat_archived"
    assert turn_resume.cut_turns() == {}


# ── the review of e916a8f96: the chat app, an expiry, the alias, the card, the words ──


def _chat_app_drive(monkeypatch: pytest.MonkeyPatch, store_: Any, *, delete_in_the_read: bool) -> Any:
    """A chat app's recorded Approve carried out by the real
    ``_drive_decision`` -> ``_run_resume``; the checkpoint read it awaits
    first is held, and the delete lands in it (deterministically). The call
    is recorded where ``invoke_turn`` would run it."""
    from kazma_gateway.agent_handler import hitl as gw_hitl
    from kazma_ui import turn_runtime

    chat = _waiting_chat(store_)
    since = drive_clock()
    _claim(chat.gate_id, resuming=True)
    ran: list[str] = []

    async def fake_invoke(graph: Any, cmd: Any, cfg: Any, *, thread_id: str = "", **_: Any) -> Any:
        ran.append(thread_id)                    # the approved call runs here
        return {"messages": []}

    monkeypatch.setattr(turn_runtime, "invoke_turn", fake_invoke)

    async def scenario() -> Any:
        held, reading = asyncio.Event(), asyncio.Event()

        class Graph:
            async def aget_state(self, cfg: Any) -> Any:
                reading.set()
                await held.wait()
                return SimpleNamespace(values={"messages": []}, next=(), tasks=())

        cfg = {"configurable": {"thread_id": chat.thread_id, "checkpoint_ns": ""}}
        task = asyncio.create_task(gw_hitl._drive_decision(Graph(), object(), cfg, chat.thread_id, chat.gate_id,
                                                           since=since, whose=None))
        await reading.wait()                     # parked in the checkpoint read
        if delete_in_the_read:
            await end_chat_runs(chat.thread_id, reason="chat_deleted")
        held.set()
        return (await asyncio.gather(task, return_exceptions=True))[0]

    outcome = asyncio.run(scenario())
    return SimpleNamespace(chat=chat, ran=ran, outcome=outcome)


def test_a_chat_apps_approve_whose_chat_is_deleted_mid_drive_never_runs(store, monkeypatch) -> None:
    """M1: the drive is registered in the same step as its token, so the
    delete finds it in its first await and cancels it: the approved call
    never runs, and the gate says it may have (it had started)."""
    seen = _chat_app_drive(monkeypatch, store, delete_in_the_read=True)
    assert seen.ran == []
    assert isinstance(seen.outcome, asyncio.CancelledError), seen.outcome
    gate = _gate(seen.chat.gate_id)
    assert (gate.state, gate.decision, gate.ended_reason) == ("error", "approve", "chat_deleted"), gate
    assert _fate(seen.chat.gate_id) == "cut"


def test_control_the_chat_apps_approve_with_its_chat_there_runs(store, monkeypatch) -> None:
    seen = _chat_app_drive(monkeypatch, store, delete_in_the_read=False)
    assert seen.ran == [seen.chat.thread_id] and isinstance(seen.outcome, tuple), seen.outcome


def test_a_chat_apps_decision_whose_chat_went_first_is_refused_and_its_card_settled(store, web,
                                                                                    monkeypatch) -> None:
    """M1/L3: the chat was archived before the drive: nothing runs and the
    card is stamped settled. The archive's end had no open reply turn to
    stamp it by (as after a restart), so the decision's own stamp,
    "approved", was the card's last word."""
    from kazma_gateway.agent_handler import hitl as gw_hitl
    from kazma_ui.sse_chat._streaming import stamp_hitl_part_state

    chat = _waiting_chat(store)
    since = drive_clock()
    _claim(chat.gate_id, resuming=True)
    reply_sink.reset_reply_turns()
    _archive(web, chat)
    stamp_hitl_part_state(chat.session_id, chat.turn_id, state="approved", thread_id=chat.thread_id,
                          tool="python_exec", payload={"interrupt_id": chat.gate_id}, interrupt_id=chat.gate_id)
    assert _card_state(store, chat) == "approved"            # the late stamp, as in the race
    outcome = asyncio.run(gw_hitl._drive_decision(SimpleNamespace(), object(), {}, chat.thread_id, chat.gate_id,
                                                  since=since, whose=None))
    assert outcome is None
    assert _card_state(store, chat) == "settled"
    assert _fate(chat.gate_id) == "not_run"


def _card_state(store_: Any, chat: Any) -> str:
    with as_owner():
        rows = store_.get(chat.session_id).messages
    cards = [p for row in rows for p in row.get("parts") or () if p.get("type") == "hitl"
             and p.get("interrupt_id") == chat.gate_id]
    return str(cards[-1].get("state")) if cards else ""


@pytest.mark.parametrize("way", ["store_limit", "reset"])
def test_an_expiry_between_a_decision_and_its_drive_does_not_let_it_run(store, way) -> None:
    """L1: the TTL sweep moved the resuming gate to timeout before the end
    read it, so the end took no token; the decision, recorded before the end
    finished, still never drives after it."""
    chat = _waiting_chat(store)
    since = drive_clock()
    _claim(chat.gate_id, resuming=True)
    assert [row.gate_id for row in hitl_gates.expire_due_gates(time.time() + 10 ** 7)] == [chat.gate_id]
    if way == "store_limit":
        chat_went_away(chat.thread_id, reason="chat_store_full")
    else:
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_cleared"))
    assert hitl_gates.live_gates(chat.thread_id) == []
    assert begin_drive(chat.thread_id, chat.gate_id, since=since) is False
    # Control: a decision recorded after the end (the chat goes on) drives.
    assert begin_drive(chat.thread_id, "a-later-gate", since=drive_clock()) is True


def test_a_taken_token_never_refuses_the_next_identical_question(store, web) -> None:
    """L2 (the reviewer's probe): an archive takes a gate; un-archived, the
    same call is asked again on the same thread -- the same alias (a hash of
    thread, tool and arguments). Its drive, named by that alias, starts."""
    from kazma_core.safety.hitl_gates import make_gate_id
    from kazma_ui import hitl_gate_bridge
    from kazma_ui.chat_runs_end import real_gate_id

    chat = _waiting_chat(store, gate=False)
    args = {"code": "print(1)"}
    payload = {"thread_id": chat.thread_id, "tool": "python_exec", "args": args, "interrupt_id": "lg-1"}
    asyncio.run(hitl_gate_bridge.gate_pending_from_payload(payload))
    alias = make_gate_id(chat.thread_id, "python_exec", args)
    assert _gate("lg-1").alias_id == alias
    _archive(web, chat)
    assert web.client.post(f"/api/chat/sessions/{chat.session_id}/unarchive").json()["status"] == "ok"
    asyncio.run(hitl_gate_bridge.gate_pending_from_payload(dict(payload, interrupt_id="lg-2")))
    _claim("lg-2", resuming=True)
    assert real_gate_id(alias) == "lg-2"
    assert begin_drive(chat.thread_id, real_gate_id(alias), since=drive_clock()) is True
    # Control: the gate the archive took is still refused.
    assert begin_drive(chat.thread_id, "lg-1", since=drive_clock()) is False


def test_an_approve_stamped_after_an_archive_leaves_its_card_settled(store, monkeypatch) -> None:
    """L3, through the real route and the real recorder: the archive's end
    runs between the claim and the transcript stamp, with no open reply turn
    to stamp the card by (as after a restart), so the stamp's "approved" is
    the card's last word. The refused drive
    stamps it settled again: un-archived, the card never reads Approved for
    a call that did not run."""
    import kazma_ui.sse_chat._streaming as streaming

    chat = _waiting_chat(store)
    real_stamp = streaming.stamp_hitl_part_state

    def archive_then_stamp(*a: Any, **k: Any) -> Any:
        with as_owner():
            store.set_archived(chat.session_id, True)
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", session_id=chat.session_id,
                                  waiting_only=True))
        return real_stamp(*a, **k)

    monkeypatch.setattr(streaming, "stamp_hitl_part_state", archive_then_stamp)
    reply_sink.reset_reply_turns()      # as after a restart: the end stamps no card
    seen = _approve_route(monkeypatch, chat, real_record=True)
    assert seen.answer.status_code == 409 and seen.answer.json()["reason"] == "chat_gone", seen.answer.text
    seen.drive.assert_not_called()
    assert _card_state(store, chat) == "settled"
    assert _fate(chat.gate_id) == "not_run"


def test_control_without_the_refused_stamp_the_card_reads_approved(store, monkeypatch) -> None:
    import kazma_ui.sse_chat._streaming as streaming

    chat = _waiting_chat(store)
    real_stamp = streaming.stamp_hitl_part_state

    def archive_then_stamp(*a: Any, **k: Any) -> Any:
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", session_id=chat.session_id,
                                  waiting_only=True))
        return real_stamp(*a, **k)

    monkeypatch.setattr(streaming, "stamp_hitl_part_state", archive_then_stamp)
    monkeypatch.setattr(chat_runs_end, "settle_refused_card", lambda *a, **k: False)
    reply_sink.reset_reply_turns()
    _approve_route(monkeypatch, chat, real_record=True)
    assert _card_state(store, chat) == "approved"


#: Words that name why a chat went away: said by ``runs.ended.<reason>``
#: beside a fate, never inside one (an archive is no removal).
_CAUSES = ("went away", "deleted", "archived", "removed", "أُزيلت", "حُذفت", "أُرشفت", "مُسحت")


def test_the_fate_words_name_no_cause_and_the_record_holds_both_languages(store, web) -> None:
    """L4: one wording per cause (the fate never says "removed" for an
    archive), and the gate's message holds both languages."""
    for fate in CHAT_GONE_FATES:
        for lang in ("en", "ar"):
            said = t(f"runs.gate_fate.{fate}", lang)
            assert not any(cause in said for cause in _CAUSES), (fate, lang, said)
    chat = _waiting_chat(store)
    _claim(chat.gate_id)
    _archive(web, chat)
    message = _gate(chat.gate_id).message
    # Arabic first, the one order of a text in both languages (the review of
    # 699e2edc6, L3: English came first here, Arabic first in a chat app).
    assert message.splitlines() == [t("runs.gate_fate.not_run", "ar"), t("runs.gate_fate.not_run", "en")]
    assert _ARABIC.search(message.splitlines()[0])


def _chat_gone_branch(source: str) -> str:
    """The approve fetch's branch for a 409 ``chat_gone`` in chat.js, or ""."""
    start = source.find("res.body.reason === 'chat_gone'")
    generic = source.find("if (res.status === 409) {", start if start >= 0 else 0)
    return source[start:generic] if 0 <= start < generic else ""


def test_the_chat_page_says_why_and_settles_the_card() -> None:
    """L4: the page shows the 409's words (``body.error``, else the catalog's
    ``chat.decision_chat_gone``) and paints the card settled -- it painted
    every other 409 an error and never showed the words."""
    source = (REPO / "kazma-ui/kazma_ui/static/js/chat.js").read_text(encoding="utf-8")
    branch = _chat_gone_branch(source)
    assert branch, "chat.js has no chat_gone branch before its other 409s"
    for needed in ("res.body.error", "chat.decision_chat_gone", "showToast", "state: 'settled'"):
        assert needed in branch, needed
    # Control: the same file without the branch is caught.
    assert _chat_gone_branch(source.replace("res.body.reason === 'chat_gone'", "false")) == ""


# ── the review of 974f2ae85: the store's lock (N1), a refused drive's gate (N2) ──


@pytest.fixture
def small(tmp_path):
    """A chat store that keeps one chat: the next one evicts it."""
    from kazma_ui import session_manager
    from kazma_ui.session_manager import SessionManager

    before = session_manager.peek_session_manager()
    made = SessionManager(max_sessions=1, db_path=str(tmp_path / "small.db"))
    session_manager.set_session_manager(made)
    _gone._clean()
    yield made
    _gone._clean()
    session_manager.set_session_manager(before)
    made.close()


def _an_end_holds_the_thread(chat: Any, ending: threading.Event, held: list[bool], *, store_: Any) -> Any:
    """An archive's end of the chat's thread, at its store write: it holds
    the thread's end lock, waits (bounded) until the eviction is ending the
    same thread, then takes the store's lock -- bounded, so a lock-order
    inversion fails the test instead of hanging it."""
    def run() -> None:
        with chat_runs_end._one_end_at_a_time(chat.thread_id):
            holding.set()
            assert ending.wait(10), "the eviction never ended the chat"
            got = store_._lock.acquire(timeout=2)
            held.append(got)
            if got:
                store_._lock.release()

    holding = threading.Event()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert holding.wait(10)
    return worker


def test_an_eviction_ends_its_chat_after_the_store_lock(small, monkeypatch) -> None:
    """N1 (the reviewer's probe, through the real store): the store's limit
    evicts a chat while an end of its thread holds the end lock and is about
    to write the store. The eviction ends the chat after it released the
    store's lock, so the end gets the store at once and the eviction then
    ends the chat behind it. Before, it waited for the end lock UNDER the
    store's lock: every chat save froze for REST_WAIT_S."""
    monkeypatch.setattr(chat_runs_end, "REST_WAIT_S", 10.0)
    chat = _waiting_chat(small)
    ending, held = threading.Event(), []
    real = chat_runs_end.chat_went_away

    def went_away(*a: Any, **k: Any) -> Any:
        ending.set()                          # the eviction is ending the chat now
        return real(*a, **k)

    monkeypatch.setattr(chat_runs_end, "chat_went_away", went_away)
    worker = _an_end_holds_the_thread(chat, ending, held, store_=small)
    with as_owner():
        small.update_from_dict(f"s-{uuid4().hex[:8]}", {"messages": [{"role": "user", "content": "x"}],
                                                        "thread_id": f"t-{uuid4().hex[:8]}"})
    worker.join(10)
    assert held == [True], "the end waited for the store's lock: the eviction held it"
    assert small.held(chat.session_id) is None
    assert hitl_gates.live_gates(chat.thread_id) == []
    assert _gate(chat.gate_id).ended_reason == "chat_store_full"


def test_control_an_end_under_the_store_lock_freezes_the_store(small, monkeypatch) -> None:
    """Control (the probe as it was): ending the chat under the store's
    lock, the end of the same thread cannot get the store."""
    monkeypatch.setattr(chat_runs_end, "REST_WAIT_S", 3.0)
    chat = _waiting_chat(small, gate=False)
    ending, held = threading.Event(), []
    worker = _an_end_holds_the_thread(chat, ending, held, store_=small)
    with small._lock:
        ending.set()
        chat_went_away(chat.thread_id, reason="chat_store_full")
    worker.join(10)
    assert held == [False]


#: What ends a chat's runs, and the store's own ways to them.
_STORE_ENDERS = frozenset({"chat_went_away", "end_chat_runs", "end_space_runs", "end_every_chat_run",
                           "_chat_went_away"})
#: The store's way to end its evicted chats AFTER its lock: ``_end_evicted``
#: returns while the calling thread still holds the lock (a nested call),
#: and ``_locked`` runs it once its own hold ends. Never an end under it.
_DEFERRING = frozenset({"_end_evicted", "_locked"})


def store_lock_holders_that_end(source: str) -> list[str]:
    """Every call made under the chat store's lock (``with self._lock`` or
    ``with self._locked()``) that reaches what ends a chat's runs, through
    the store's own methods: ``method:line``. An end of a thread may write
    the store, so it never waits under its lock (N1)."""
    tree = ast.parse(source)
    manager = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SessionManager")
    methods = {n.name: n for n in manager.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    def self_calls(node: ast.AST) -> set[str]:
        return {c.func.attr for c in _own(node) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                and isinstance(c.func.value, ast.Name) and c.func.value.id == "self"}

    reaching = {name for name, node in methods.items() if name not in _DEFERRING
                and any(isinstance(c, ast.Call) and _name(c) in _STORE_ENDERS for c in _own(node))}
    while True:
        grown = {name for name, node in methods.items() if name not in reaching and name not in _DEFERRING
                 and self_calls(node) & reaching}
        if not grown:
            break
        reaching |= grown

    def under_the_lock(item: ast.withitem) -> bool:
        expr = item.context_expr
        expr = expr.func if isinstance(expr, ast.Call) else expr
        return isinstance(expr, ast.Attribute) and expr.attr in ("_lock", "_locked") and isinstance(
            expr.value, ast.Name) and expr.value.id == "self"

    found = []
    for name, node in methods.items():
        for block in (n for n in _own(node) if isinstance(n, ast.With) and any(map(under_the_lock, n.items))):
            for stmt in block.body:
                for call in (c for c in ast.walk(stmt) if isinstance(c, ast.Call)):
                    callee = _name(call)
                    is_self = isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) \
                        and call.func.value.id == "self"
                    if callee in _STORE_ENDERS or (is_self and callee in reaching):
                        found.append(f"{name}:{call.lineno}")
    return sorted(set(found))


def test_nothing_ends_a_chat_under_the_store_lock() -> None:
    source = (REPO / "kazma-ui/kazma_ui/session_manager.py").read_text(encoding="utf-8")
    assert not store_lock_holders_that_end(source), (
        "A chat's runs are ended under the chat store's lock: an end of the same thread writes the store, "
        "so both wait and every save freezes (review of 974f2ae85, N1). Queue it (self._evicted) and end "
        "it after the lock (_locked / _end_evicted).")
    assert "self._evicted.append(" in source
    # The deferring pair defers: _end_evicted returns under a held lock first.
    tree = ast.parse(source)
    end_evicted = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_end_evicted")
    first = end_evicted.body[1] if isinstance(end_evicted.body[0], ast.Expr) else end_evicted.body[0]
    assert isinstance(first, ast.If) and "_is_owned" in ast.unparse(first.test), ast.unparse(first)


def test_control_the_eviction_ending_under_the_lock_is_caught() -> None:
    source = (REPO / "kazma-ui/kazma_ui/session_manager.py").read_text(encoding="utf-8")
    old = source.replace("self._evicted.append((evicted, session_id))",
                         'self._chat_went_away(evicted, session_id, "chat_store_full")', 1)
    assert old != source
    found = store_lock_holders_that_end(old)
    assert any(f.startswith("get_or_create:") for f in found) and any(f.startswith("_put:") for f in found), found


def _a_turn_runs(thread_id: str) -> Any:
    """A turn registered as running on *thread_id* (an archive leaves it)."""
    from kazma_ui.active_turns import register_turn

    running = SimpleNamespace(done=lambda: False, cancelled=lambda: False)
    register_turn(thread_id, running)
    return running


def _an_end_that_touches_no_gate(chat: Any, cause: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An end of the chat's thread after which begin_drive refuses, but which
    leaves its gate as it is (N2): an archive that leaves a running turn, the
    approvals step failing, the registry read off."""
    import sqlite3

    from kazma_ui import hitl_gate_bridge
    from kazma_ui.active_turns import unregister_turn

    if cause == "archive_a_turn_runs":
        running = _a_turn_runs(chat.thread_id)
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", waiting_only=True))
        unregister_turn(chat.thread_id, running)
        return
    with monkeypatch.context() as during:
        if cause == "approvals_step_fails":
            def fails(*a: Any, **k: Any) -> Any:
                raise sqlite3.OperationalError("database is locked")

            during.setattr(chat_runs_end, "_end_gates", fails)
        else:
            during.setattr(hitl_gate_bridge, "registry_on", lambda: False)
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", waiting_only=True))


CAUSES = ("archive_a_turn_runs", "approvals_step_fails", "registry_read_off")


@pytest.mark.parametrize("cause", CAUSES)
def test_a_chat_apps_refused_drive_ends_its_gate(store, monkeypatch, cause) -> None:
    """N2, the chat app's branch, each cause: the end left the gate
    resuming, the drive is refused, and the refusal ends the gate (decision
    kept, call not run, the end's reason) -- it stayed resuming until the
    next boot sweep."""
    from kazma_gateway.agent_handler import hitl as gw_hitl

    chat = _waiting_chat(store)
    since = drive_clock()
    _claim(chat.gate_id, resuming=True)
    _an_end_that_touches_no_gate(chat, cause, monkeypatch)
    assert _gate(chat.gate_id).state == "resuming"            # the end left it
    outcome = asyncio.run(gw_hitl._drive_decision(SimpleNamespace(), object(), {}, chat.thread_id, chat.gate_id,
                                                  since=since, whose=None))
    assert outcome is None
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.ended_reason) == ("settled", "approve", "chat_archived"), gate
    assert _fate(chat.gate_id) == "not_run"


def test_control_a_refusal_that_ends_no_gate_leaves_it_resuming(store, monkeypatch) -> None:
    from kazma_gateway.agent_handler import hitl as gw_hitl

    monkeypatch.setattr(chat_runs_end, "_end_refused_gate", lambda *a: "")
    chat = _waiting_chat(store)
    since = drive_clock()
    _claim(chat.gate_id, resuming=True)
    _an_end_that_touches_no_gate(chat, "archive_a_turn_runs", monkeypatch)
    asyncio.run(gw_hitl._drive_decision(SimpleNamespace(), object(), {}, chat.thread_id, chat.gate_id,
                                        since=since, whose=None))
    assert _gate(chat.gate_id).state == "resuming"


def test_the_approve_routes_refused_drive_ends_its_gate(store, monkeypatch) -> None:
    """N2, the web route's branch: an archive that leaves a running turn
    lands between the decision and its drive."""
    from kazma_ui.active_turns import unregister_turn

    chat = _waiting_chat(store)

    def archive_leaving_a_turn() -> None:
        running = _a_turn_runs(chat.thread_id)
        asyncio.run(end_chat_runs(chat.thread_id, reason="chat_archived", waiting_only=True))
        unregister_turn(chat.thread_id, running)

    seen = _approve_route(monkeypatch, chat, in_the_window=archive_leaving_a_turn)
    assert seen.answer.status_code == 409 and seen.answer.json()["reason"] == "chat_gone", seen.answer.text
    seen.drive.assert_not_called()
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.ended_reason) == ("settled", "approve", "chat_archived"), gate


def test_the_watchdogs_refused_drive_ends_its_gate(store, monkeypatch) -> None:
    """N2, the approval watchdog's branch: the expiry is recorded, an archive
    that leaves a running turn lands before its drive; the drive is refused
    and the gate is ended as expired, its call not run."""
    import kazma_core.safety.commitment.resume as resume_mod
    import kazma_ui.delivery as delivery
    import kazma_ui.hitl_decision as hd
    import kazma_ui.hitl_status as hs
    import kazma_ui.hitl_timeout as wd
    import kazma_ui.sse_chat._streaming as streaming
    import kazma_ui.turn_runtime as tr_mod
    from kazma_ui.active_turns import unregister_turn

    chat = _waiting_chat(store)
    drives: list[Any] = []

    async def pending(graph: Any, cfg: Any) -> Any:
        return {"tool": "python_exec", "kind": "security", "interrupt_id": chat.gate_id}, chat.gate_id

    async def record(thread_id: str, *, interrupt_id: str = "", **_: Any) -> str:
        await asyncio.to_thread(_claim, interrupt_id, "deny", TIMEOUT_ACTOR, resuming=True)
        running = _a_turn_runs(thread_id)              # then the archive, leaving that turn
        await end_chat_runs(thread_id, reason="chat_archived", waiting_only=True)
        unregister_turn(thread_id, running)
        return interrupt_id

    class Broker:
        async def emit(self, thread_id: str, frame: Any) -> Any:
            return frame

    async def journal(*a: Any, **k: Any) -> None:
        drives.append(k.get("thread_id"))

    monkeypatch.setattr(resume_mod, "pending_interrupt", pending)
    monkeypatch.setattr(resume_mod, "build_resume_command", lambda *a, **k: "deny-cmd")
    monkeypatch.setattr(hs, "is_resume_claimed", lambda t: False)
    monkeypatch.setattr(hd, "record_gate_decision", record)
    monkeypatch.setattr(delivery, "get_turn_broker", lambda: Broker())
    monkeypatch.setattr(tr_mod, "resolve_session_id", lambda t: chat.session_id)
    monkeypatch.setattr(reply_sink, "resolve_reply_turn", lambda *a, **k: chat.turn_id)
    monkeypatch.setattr(streaming, "_drive_graph_to_journal", journal)
    monkeypatch.setattr(streaming, "mark_thread_unpaused", lambda t: None)
    monkeypatch.setattr(wd, "_chat_app_resumer", None)
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(values={}, next=("tools",))))

    async def scenario() -> None:
        await wd._auto_deny(graph, chat.thread_id, 300.0)
        await asyncio.gather(*list(wd._deny_tasks))

    asyncio.run(scenario())
    assert drives == []
    gate = _gate(chat.gate_id)
    assert (gate.state, gate.decision, gate.ended_reason) == ("settled", "deny", "chat_archived"), gate
    assert _fate(chat.gate_id) == "expired"


# ── the gates ───────────────────────────────────────────────────────────

#: What starts the drive that carries out a recorded decision.
DRIVE_STARTS = frozenset({"create_task", "_run_resume"})


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return {rel: (REPO / rel).read_text(encoding="utf-8", errors="ignore") for rel in listed
            if "_tests/" not in rel and "/tests/" not in rel and (REPO / rel).exists()}


def _name(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _own(fn: ast.AST) -> list[ast.AST]:
    out, stack = [], list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


def _functions(source: str) -> list[tuple[str, ast.AST]]:
    tree = ast.parse(source)
    return [(node.name, node) for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _records_durably(nodes: list[ast.AST]) -> list[int]:
    lines = []
    for node in nodes:
        if isinstance(node, ast.Call) and _name(node) == "record_gate_decision" and any(
                k.arg == "require_durable" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in node.keywords):
            lines.append(node.lineno)
    return lines


def _refusals(nodes: list[ast.AST]) -> list[tuple[int, int]]:
    """The lines of each ``if not begin_drive(...): ... return``: what the
    refusal does starts no drive, so its awaits are not in the step."""
    return [(n.body[0].lineno, n.body[-1].end_lineno or n.body[-1].lineno) for n in nodes
            if isinstance(n, ast.If) and any(isinstance(c, ast.Call) and _name(c) == "begin_drive"
                                             for c in ast.walk(n.test))]


def _calls(nodes: list[ast.AST], names: set[str] | frozenset[str]) -> list[int]:
    return sorted(n.lineno for n in nodes if isinstance(n, ast.Call) and _name(n) in names)


def drives_without_a_token(sources: dict[str, str]) -> tuple[list[str], list[str]]:
    """(every function that records a decision and starts its drive after
    it, the findings): a drive started with no ``begin_drive`` before it in
    the same step, and a ``begin_drive`` whose drive is not registered
    (``register_turn``, what an end cancels) in the same step -- both with
    no await in between. A decider may hand both to a helper of its module
    that does them (the chat app's ``_drive_decision``)."""
    funcs = [(module, name, _own(fn)) for module, source in sources.items() if "begin_drive" in source
             or "record_gate_decision" in source for name, fn in _functions(source)]
    helpers = {name for _, name, nodes in funcs if _calls(nodes, {"begin_drive"})}
    deciders, bad = [], []
    for module, name, nodes in funcs:
        refused = _refusals(nodes)
        awaits = sorted(n.lineno for n in nodes if isinstance(n, ast.Await)
                        and not any(lo <= n.lineno <= hi for lo, hi in refused))
        tokens = _calls(nodes, {"begin_drive"})
        registers = _calls(nodes, {"register_turn"})
        for token in tokens:
            register = min((line for line in registers if line > token), default=None)
            if register is None or any(token < line < register for line in awaits):
                bad.append(f"{module}:{name}:{token} (begin_drive without register_turn in its step)")
        recorded = _records_durably(nodes)
        if not recorded:
            continue
        starts = [line for line in _calls(nodes, DRIVE_STARTS | helpers) if line > min(recorded)]
        if not starts:
            continue
        deciders.append(f"{module}:{name}")
        by_helper = set(_calls(nodes, helpers))
        for start in starts:
            if start in by_helper:
                continue
            token = max((line for line in tokens if min(recorded) < line < start), default=None)
            if token is None or any(token < line < start for line in awaits):
                bad.append(f"{module}:{name}:{start}")
    return sorted(deciders), sorted(bad)


def test_every_drive_of_a_recorded_decision_asks_begin_drive_first() -> None:
    deciders, bad = drives_without_a_token(_product_sources())
    # The enumeration is not empty: the web route, the watchdog, a chat app's button.
    for where in ("routes_direct/misc.py:", "kazma_ui/hitl_timeout.py:", "agent_handler/hitl.py:"):
        assert any(where in d for d in deciders), (where, deciders)
    assert not bad, (
        "A recorded decision's drive starts here without asking kazma_ui.chat_runs_end.begin_drive and "
        "registering the drive (register_turn) in the same step, no await in between: a chat deleted "
        "meanwhile finds nothing to cancel and the approved call runs (reviews of ec538d779 and "
        "e916a8f96): " + ", ".join(bad))


_PLANTED_NO_TOKEN = '''
async def approve(thread_id):
    gate = await record_gate_decision(thread_id, decision="approved", actor="a", require_durable=True)
    task = asyncio.create_task(drive(thread_id))
    register_turn(thread_id, task)
'''
_PLANTED_AWAIT_BETWEEN = '''
async def approve(thread_id):
    gate = await record_gate_decision(thread_id, decision="approved", actor="a", require_durable=True)
    if not begin_drive(thread_id, gate, since=0):
        return
    await asyncio.to_thread(grants, thread_id)
    task = asyncio.create_task(drive(thread_id))
    register_turn(thread_id, task)
'''
_PLANTED_REGISTER_LATE = '''
async def approve(thread_id):
    gate = await record_gate_decision(thread_id, decision="approved", actor="a", require_durable=True)
    await _drive_it(thread_id, gate)


async def _drive_it(thread_id, gate):
    if not begin_drive(thread_id, gate, since=0):
        return None
    before = await graph.aget_state(config)
    register_turn(thread_id, asyncio.current_task())
    return await run(before)
'''
_PLANTED_GOOD = '''
async def approve(thread_id):
    gate = await record_gate_decision(thread_id, decision="approved", actor="a", require_durable=True)
    await asyncio.to_thread(grants, thread_id)
    if not begin_drive(thread_id, gate, since=0):
        return
    task = asyncio.create_task(drive(thread_id))
    register_turn(thread_id, task)
    await _drive_it(thread_id, gate)


async def _drive_it(thread_id, gate):
    if not begin_drive(thread_id, gate, since=0):
        await asyncio.to_thread(stamp, thread_id)
        return None
    register_turn(thread_id, asyncio.current_task())
    return await run()
'''


@pytest.mark.parametrize("planted", [_PLANTED_NO_TOKEN, _PLANTED_AWAIT_BETWEEN, _PLANTED_REGISTER_LATE],
                         ids=["no-token", "await-between", "register-after-an-await"])
def test_control_a_drive_without_its_token_is_caught(planted) -> None:
    deciders, bad = drives_without_a_token({"kazma-ui/kazma_ui/planted.py": planted})
    assert deciders == ["kazma-ui/kazma_ui/planted.py:approve"] and bad, (deciders, bad)
    assert all(b.startswith("kazma-ui/kazma_ui/planted.py:") for b in bad)


def test_control_a_drive_with_its_token_passes() -> None:
    assert drives_without_a_token({"kazma-ui/kazma_ui/planted.py": _PLANTED_GOOD}) == (
        ["kazma-ui/kazma_ui/planted.py:approve"], [])


#: What ends a chat's runs, and what writes a gate's end other than end_gate.
ENDERS = frozenset({"end_chat_runs", "chat_went_away", "end_space_runs", "end_every_chat_run", "_chat_went_away"})
OTHER_GATE_ENDS = frozenset({"settle_gate", "settle_gate_async", "fail_gate", "timeout_gate", "supersede_gate",
                             "settle_thread_gates", "abort_thread_hitl", "expire_due_gates"})
ENDS_MODULE = "kazma-ui/kazma_ui/chat_runs_end.py"
#: Functions on a way out that end a gate otherwise in a branch that is no
#: way out, and why.
DECLARED: dict[tuple[str, str, str], str] = {
    ("kazma-gateway/kazma_gateway/agent_handler/graph.py", "_handler_body", "abort_thread_hitl"):
        "the chat-app command handler: /abort (Stop) releases the turn's cards there, in its own branch; "
        "its /reset branch is the way out, through end_chat_runs",
}


def gone_chat_gates_ended_otherwise(sources: dict[str, str],
                                    declared: dict[tuple[str, str, str], str] | None = None) -> list[str]:
    """Every function on a chat's way out (it calls an ender, or is in the
    end's own module) that ends a gate other than through ``end_gate``:
    ``module:function:line name``. Those rewrite a person's decision, or call
    an approval whose call never ran settled."""
    out = []
    for module, source in sources.items():
        for name, fn in _functions(source):
            calls = [n for n in _own(fn) if isinstance(n, ast.Call)]
            if module != ENDS_MODULE and not any(_name(c) in ENDERS for c in calls):
                continue
            out += [f"{module}:{name}:{c.lineno} {_name(c)}" for c in calls if _name(c) in OTHER_GATE_ENDS
                    and (module, name, _name(c)) not in (DECLARED if declared is None else declared)]
    return sorted(out)


def test_a_gone_chats_gates_end_only_through_end_gate() -> None:
    sources = _product_sources()
    found = gone_chat_gates_ended_otherwise(sources)
    assert not found, (
        "A chat's way out ends a gate here other than through hitl_gates.end_gate (via "
        "kazma_ui.chat_runs_end): it rewrites the person's decision, or records an approval whose call "
        "never ran as settled. " + ", ".join(found))
    # The enumeration reaches the ways out (the end's module), and every
    # declaration is still needed.
    assert "end_gate(" in sources[ENDS_MODULE]
    undeclared = gone_chat_gates_ended_otherwise(sources, declared={})
    for module, name, call in DECLARED:
        assert any(f.startswith(f"{module}:{name}:") and f.endswith(f" {call}") for f in undeclared), (
            module, name, call)


def test_control_a_way_out_that_settles_a_gate_itself_is_caught() -> None:
    planted = '''
async def clear(thread_id):
    await end_chat_runs(thread_id, reason="approvals_cleared")
    for row in await live_gates_async(thread_id):
        await settle_gate_async(row.gate_id, "cleared")
'''
    assert gone_chat_gates_ended_otherwise({"kazma-ui/kazma_ui/planted.py": planted}) == [
        "kazma-ui/kazma_ui/planted.py:clear:5 settle_gate_async"]
    # And the same without the ender is not a way out.
    assert gone_chat_gates_ended_otherwise(
        {"kazma-ui/kazma_ui/planted.py": planted.replace("end_chat_runs", "something_else")}) == []


def test_the_token_is_bounded() -> None:
    """The tokens are memory: a long-running install keeps a bounded number."""
    for _ in range(chat_runs_end._TOKENS_KEPT + 5):
        begin_drive("t-bound", uuid4().hex, since=drive_clock())
    assert len(chat_runs_end._tokens) <= chat_runs_end._TOKENS_KEPT
