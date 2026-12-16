"""What a turn says is saved by the run that says it, once, whatever ends it.

The browser's request read the run's words back from the journal and saved
them too, all runs joined together. A review of the Stop and approval fixes
(2026-12-16) drove the real stream, store and Stop route over a small graph
and found: an approved turn lost its last words when it was stopped, and its
approved card then said "Denied"; a steered answer was stored three times; a
narration before a silent tool call twice; a turn stopped before its first
word kept an error about an approval card nobody asked for; and a turn that
had just finished could be marked stopped.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from typing import Any, TypedDict

import httpx
import pytest
from fastapi import FastAPI
from kazma_core.llm_stream import emit_token_delta, emit_tool_activity
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt

pytestmark = pytest.mark.asyncio

_STORY = "The note is written and here is a long story about it. "
_STEERED = "Switching to the topic you named, as asked. " + "One more line of the whole answer. " * 6


class _State(TypedDict, total=False):
    messages: list
    task_status: str
    auto_continue: bool
    tool_calls_pending: list
    thread_id: str
    last_model: str
    workspace_root: str


def _asks(text: str, call: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text, "tool_calls": [{"id": call}]}


def _says(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


class _Model:
    """Plays one scenario: *play* gets the messages and how many tools ran."""

    def __init__(self, play: Callable[..., Any]) -> None:
        self.play = play
        self.thinking = False  # it was asked, and says nothing yet
        self.hold = asyncio.Event()  # never set

    async def supervisor(self, state: _State, config: RunnableConfig) -> dict[str, Any]:
        tid = config["configurable"]["thread_id"]
        messages = list(state["messages"])
        ran = sum(1 for m in messages if m["role"] == "tool")

        async def say(text: str) -> None:
            for word in text.split(" "):
                emit_token_delta(word + " ", thread_id=tid)
                await asyncio.sleep(0)

        return {"messages": [*messages, await self.play(self, say, messages, ran)]}

    @staticmethod
    async def tools(state: _State, config: RunnableConfig) -> dict[str, Any]:
        tid = config["configurable"]["thread_id"]
        messages = list(state["messages"])
        call = messages[-1]["tool_calls"][0]["id"]
        name = "file_write" if call.startswith("gated") else "file_list"
        if name == "file_write":
            interrupt({"type": "hitl_approval", "tool": name, "args": {"path": "x"}, "message": "ok?"})
        emit_tool_activity("start", name, call_id=call, inputs={"path": "x"}, thread_id=tid)
        emit_tool_activity("end", name, call_id=call, result="ok", thread_id=tid)
        return {"messages": [*messages, {"role": "tool", "content": "ok", "tool_call_id": call}]}

    def graph(self) -> Any:
        g = StateGraph(_State)
        g.add_node("supervisor", self.supervisor)
        g.add_node("tools", self.tools)
        g.set_entry_point("supervisor")
        g.add_conditional_edges("supervisor", lambda s: "tools" if s["messages"][-1].get("tool_calls") else END,
                                {"tools": "tools", END: END})
        g.add_edge("tools", "supervisor")
        return g.compile(checkpointer=MemorySaver())


class _Chat:
    """One chat over the real chat routes."""

    def __init__(self, play: Callable[..., Any]) -> None:
        from kazma_ui.sse_chat import create_sse_chat_router

        self.sid = "s-" + uuid.uuid4().hex[:8]
        self.model = _Model(play)
        self.graph = self.model.graph()
        app = FastAPI()
        app.include_router(create_sse_chat_router(graph=self.graph))
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)), base_url="http://127.0.0.1", timeout=60)

    def ask(self, text: str = "please do it") -> asyncio.Task:
        async def send() -> str:
            return (await self.http.post("/api/chat/stream", json={"message": text, "session_id": self.sid})).text

        return asyncio.create_task(send())

    async def stop(self) -> dict[str, Any]:
        return (await self.http.post("/api/chat/stop", json={"session_id": self.sid})).json()

    @property
    def tid(self) -> str:
        from kazma_ui.session_manager import get_session_manager

        return str(getattr(get_session_manager().get(self.sid), "thread_id", "") or "")

    def row(self) -> dict[str, Any]:
        """The newest reply row ({} before it has one)."""
        from kazma_ui.session_manager import get_session_manager

        session = get_session_manager().get(self.sid)
        last = (getattr(session, "messages", None) or [{}])[-1]
        return last if last.get("role") == "assistant" else {}

    def texts(self) -> list[str]:
        return [" ".join(str(p["text"]).split()) for p in self.row().get("parts") or [] if p.get("type") == "text"]

    def cards(self) -> list[tuple[str, str]]:
        return [(p["tool"], p["state"]) for p in self.row().get("parts") or [] if p.get("type") == "hitl"]

    async def until(self, what: Callable[[], Any], why: str, timeout: float = 20.0) -> None:
        end = time.monotonic() + timeout
        while not what():
            assert time.monotonic() < end, f"never: {why}; the row: {self.row()}"
            await asyncio.sleep(0.01)

    async def resume(self, answer: Any) -> asyncio.Task:
        from kazma_ui.active_turns import register_turn
        from kazma_ui.reply_sink import resolve_reply_turn
        from kazma_ui.sse_chat._streaming import _drive_graph_to_journal, mark_thread_unpaused

        tid = self.tid
        run = asyncio.create_task(_drive_graph_to_journal(
            self.graph, Command(resume=answer), {"configurable": {"thread_id": tid, "checkpoint_ns": ""}},
            thread_id=tid, session_id=self.sid, reply_turn_id=resolve_reply_turn(tid, self.sid)))
        register_turn(tid, run)
        mark_thread_unpaused(tid)
        return run

    async def approve(self) -> asyncio.Task:
        """What ``/api/approve`` does once its checks have passed."""
        from kazma_ui.hitl_decision import record_gate_decision
        from kazma_ui.hitl_status import persisted_hitl_for_thread
        from kazma_ui.reply_sink import resolve_reply_turn

        await self.until(lambda: ("file_write", "pending") in self.cards(), "the card")
        part = persisted_hitl_for_thread(self.tid) or {}
        await record_gate_decision(
            self.tid, decision="approved", actor="me", tool="file_write", payload=part.get("payload"),
            interrupt_id=part.get("interrupt_id") or "", session_id=self.sid,
            turn_id=resolve_reply_turn(self.tid, self.sid), require_durable=True)
        return await self.resume({"approved": True})

    async def steer(self) -> asyncio.Task:
        from kazma_ui.sse_chat._streaming import is_thread_paused

        await self.until(lambda: is_thread_paused(self.tid), "the steer's pause")
        return await self.resume({"action": "apply"})

    async def close(self, *tasks: asyncio.Task) -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.http.aclose()


@pytest.fixture
async def chat_of(monkeypatch):
    # The model is the small graph: no provider, so no key to ask for.
    monkeypatch.setattr("kazma_ui.sse_chat._is_cloud_url", lambda _url: False)
    made: list[tuple[_Chat, list[asyncio.Task]]] = []

    def make(play: Callable[..., Any]) -> tuple[_Chat, list[asyncio.Task]]:
        made.append((_Chat(play), []))
        return made[-1]

    yield make
    for chat, tasks in made:
        await chat.close(*tasks)


# ── a run that was stopped ────────────────────────────────────────────


async def _write_then_tell(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if not ran:
        await say("I will write it.")
        return _asks("I will write it.", "gated")
    await say(_STORY)
    await model.hold.wait()
    return _says(_STORY)


async def test_a_stop_after_the_approval_keeps_the_words_and_the_answer(chat_of):
    chat, tasks = chat_of(_write_then_tell)
    tasks.append(chat.ask())
    tasks.append(await chat.approve())
    from kazma_ui.delivery import get_turn_broker

    def streamed() -> str:
        frames = get_turn_broker().resume(chat.tid, 0)[0]
        return "".join(str(f["data"].get("content") or "") for f in frames if f.get("type") == "token")

    await chat.until(lambda: "story about it." in streamed(), "the words after the approval")
    answer = await chat.stop()
    assert answer["cancelled"] and answer["stopped"], answer
    await chat.until(lambda: len(chat.texts()) == 2, "the words said after the approval are saved")
    assert chat.texts() == ["I will write it.", _STORY.strip()]
    assert chat.cards() == [("file_write", "approved")], "the write was approved, and it ran"
    assert chat.row()["stopped"] is True and not chat.row().get("open")


async def test_a_stop_while_the_card_waits_says_denied(chat_of):
    """Control: a card nobody answered is the one a stop does settle."""
    chat, tasks = chat_of(_write_then_tell)
    tasks.append(chat.ask())
    await chat.until(lambda: ("file_write", "pending") in chat.cards(), "the card")
    assert (await chat.stop())["stopped"] is True
    assert chat.cards() == [("file_write", "denied")] and chat.texts() == ["I will write it."]


async def _wait_for_ever(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if "capital" in str(messages[-1]["content"]):
        await say("Kuwait City.")
        return _says("Kuwait City.")
    model.thinking = True
    await model.hold.wait()
    return _says("never")


@pytest.mark.parametrize("ended_by", ["stop", "a newer message"])
async def test_a_turn_ended_before_its_first_word_says_no_error(chat_of, ended_by):
    from kazma_ui.session_manager import get_session_manager

    chat, tasks = chat_of(_wait_for_ever)
    await chat.ask("what is the capital")
    assert chat.texts() == ["Kuwait City."]
    tasks.append(chat.ask())
    await chat.until(lambda: chat.model.thinking, "the second turn's model is asked")
    if ended_by == "stop":
        assert (await chat.stop())["stopped"] is True
        await asyncio.wait_for(tasks[0], 20)
        assert chat.row()["stopped"] is True and not chat.row().get("pending") and not chat.row().get("open")
        assert chat.row()["content"] == "" and chat.texts() == []
        return
    await chat.ask("what is the capital")
    await asyncio.wait_for(tasks[0], 20)
    rows = [m for m in get_session_manager().get(chat.sid).messages if m["role"] == "assistant"]
    assert "⚠️" not in json.dumps([m["content"] for m in rows], ensure_ascii=False)
    assert not any(m.get("open") or m.get("pending") for m in rows), rows


async def _capital_when_told(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if "capital" not in str(messages[-1]["content"]):
        return await _wait_for_ever(model, say, messages, ran)
    await model.go.wait()
    await say("Kuwait City.")
    return _says("Kuwait City.")


async def test_a_newer_message_reads_its_own_turn_to_the_end(chat_of):
    """The replaced turn's ``done`` comes after the new turn has begun. It
    ended the new message's stream and closed its reply while it ran."""
    from kazma_ui.delivery import get_turn_broker
    from kazma_ui.reply_sink import current_reply_turn

    chat, tasks = chat_of(_capital_when_told)
    chat.model.go = asyncio.Event()
    tasks.append(chat.ask())
    await chat.until(lambda: chat.model.thinking, "the first turn's model is asked")
    first = current_reply_turn(chat.tid)
    tasks.append(chat.ask("what is the capital"))
    await chat.until(lambda: current_reply_turn(chat.tid) not in ("", first), "the new turn is open")
    second = current_reply_turn(chat.tid)

    def ended() -> list[str]:
        frames = get_turn_broker().resume(chat.tid, 0)[0]
        return [f["data"].get("turn_id") for f in frames if f.get("type") == "done"]

    await chat.until(lambda: first in ended(), "the replaced turn has ended")
    await asyncio.wait_for(tasks[0], 20)
    assert not tasks[1].done(), "the new message is still being answered"
    assert current_reply_turn(chat.tid) == second, "and its turn is still open"
    chat.model.go.set()
    body = await asyncio.wait_for(tasks[1], 20)
    assert "Kuwait" in body and body.count("event: done") == 1 and first not in body
    assert chat.texts() == ["Kuwait City."] and chat.row()["turn_id"] == second and not chat.row().get("open")


async def _plain_tool(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if not ran:
        await say("I will look at the folder.\n")
        return _asks("I will look at the folder.", "free")
    await model.hold.wait()
    return _says("never")


async def test_a_stop_after_a_tool_keeps_the_narration_once(chat_of):
    chat, tasks = chat_of(_plain_tool)
    tasks.append(chat.ask())
    await chat.until(lambda: any(p.get("state") == "done" for p in chat.row().get("parts") or []), "the tool ran")
    await chat.stop()
    await asyncio.wait_for(tasks[0], 20)
    assert chat.texts() == ["I will look at the folder."]


async def test_a_turn_that_has_just_finished_is_not_marked_stopped(chat_of, monkeypatch):
    """The run has ended and its answer is being saved: there is nothing to stop."""
    import threading

    import kazma_ui.turn_usage as usage

    reading, go_on, real = threading.Event(), threading.Event(), usage.turn_totals

    def held(*args: Any, **kwargs: Any) -> Any:
        reading.set()
        go_on.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(usage, "turn_totals", held)
    chat, tasks = chat_of(_wait_for_ever)
    tasks.append(chat.ask("what is the capital"))
    try:
        await chat.until(reading.is_set, "the answer is being saved")
        from kazma_ui.active_turns import is_turn_running

        await chat.until(lambda: not is_turn_running(chat.tid), "the run has ended")
        answer = await chat.stop()
    finally:
        go_on.set()
    body = await asyncio.wait_for(tasks[0], 20)
    assert answer == {"cancelled": False}
    assert "event: done" in body and chat.texts() == ["Kuwait City."]
    assert "stopped" not in chat.row()


# ── each thing said once ──────────────────────────────────────────────


async def _look_then_ask(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if not ran:
        await say("I will look, then write it.\n")
        return _asks("I will look, then write it.", "free")
    if ran == 1:
        return _asks("", "gated")  # goes on to the gated tool without a word
    await say("Done.")
    return _says("Done.")


async def test_a_silent_call_to_a_gated_tool_does_not_repeat_the_narration(chat_of):
    chat, tasks = chat_of(_look_then_ask)
    tasks.append(chat.ask())
    await chat.until(lambda: ("file_write", "pending") in chat.cards(), "the card")
    assert chat.texts() == ["I will look, then write it."]
    await (await chat.approve())
    assert chat.texts() == ["I will look, then write it.", "Done."]


async def _two_then_silent(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    said = ["First I look.", "Now once more.", ""][min(ran, 2)]
    if said:
        await say(said)
    return _asks(said, f"free{ran}") if ran < 2 else _says("")


async def test_a_turn_that_ends_on_a_tool_does_not_repeat_its_last_words(chat_of):
    chat, _tasks = chat_of(_two_then_silent)
    await asyncio.wait_for(chat.ask(), 20)
    assert chat.texts() == ["First I look.", "Now once more."]


async def _the_same_again(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    await say("Done." if ran else "Looking. Done.")
    return _says("Done.") if ran else _asks("Looking. Done.", "free")


async def test_an_answer_that_ends_like_the_narration_is_still_said(chat_of):
    """Control: words said after the tool are an answer, whatever they repeat."""
    chat, _tasks = chat_of(_the_same_again)
    await asyncio.wait_for(chat.ask(), 20)
    assert chat.texts() == ["Looking. Done.", "Done."]


async def _steered(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if not ran:
        await say("I will search.")
        return _asks("I will search.", "free")
    interrupt({"type": "hard_steer", "text": "the topic"})
    await say(_STEERED)
    return _says(_STEERED.strip())


async def test_a_steered_answer_is_stored_once(chat_of):
    chat, tasks = chat_of(_steered)
    tasks.append(chat.ask())
    await (await chat.steer())
    await asyncio.wait_for(tasks[0], 20)
    assert chat.texts() == ["I will search.", _STEERED.strip()]
    assert chat.cards() == [], "a steer asks nothing"


async def _fails_after(model: _Model, say: Any, messages: list, ran: int) -> dict[str, Any]:
    if not ran:
        await say("I will write it.")
        return _asks("I will write it.", "gated")
    if ran == 1:
        await say("Now I look at the folder.")
        return _asks("Now I look at the folder.", "free")
    await say("The folder holds one")
    raise RuntimeError("provider broke")


async def test_a_resumed_run_that_fails_keeps_each_text_once(chat_of):
    chat, tasks = chat_of(_fails_after)
    tasks.append(chat.ask())
    await asyncio.gather(await chat.approve(), return_exceptions=True)
    assert chat.texts() == ["I will write it.", "Now I look at the folder.", "The folder holds one"]


async def test_the_row_still_says_what_the_turn_ran_with(chat_of):
    """The request no longer saves text; the model and the usage it stamps stay
    (tests/test_reply_keeps_the_answering_model.py says which model is which)."""
    chat, _tasks = chat_of(_wait_for_ever)
    await asyncio.wait_for(chat.ask("what is the capital"), 20)
    row = chat.row()
    assert row["run_model"] and "tokens" in row and row["content"] == "Kuwait City."
