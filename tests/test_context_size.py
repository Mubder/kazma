"""The chat page's Context number: what the chat's last model call was sent.

The number counted the visible text, so a chat whose calls sent 13,500 tokens
(instructions, tools, memory and the conversation) read "~760 ctx", and "~188"
after a reload of the same chat. Each call's prompt is in the call ledger. The
supervisor's calls carry the whole conversation and are marked
(``chat_prompt``), so the last one's prompt is the size, and it is the same
after a reload. ``tests/js/test_context_badge.js`` holds what the page shows.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kazma_core.observability import llm_ledger

THREAD = "t-context"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_ledger, "_conn", None)
    conn = llm_ledger._get_conn(str(tmp_path / "llm_calls.db"))
    yield llm_ledger
    conn.close()


def _call(prompt: int, **fields: Any) -> None:
    fields.setdefault("thread_id", THREAD)
    fields.setdefault("chat_prompt", True)
    llm_ledger.record_llm_call(prompt_tokens=prompt, completion_tokens=40, model="m", **fields)


def test_it_is_the_last_calls_prompt_never_the_turns_sum(ledger) -> None:
    for prompt in (12_900, 13_100, 13_512):  # one turn of three calls
        _call(prompt, turn_id="turn-a", cached_tokens=12_000)
    assert ledger.turn_usage("turn-a")["prompt_tokens"] == 39_512
    last = ledger.last_chat_prompt(THREAD)
    assert (last["prompt_tokens"], last["cached_tokens"], last["model"]) == (13_512, 12_000, "m")


def test_a_call_that_is_not_the_conversation_does_not_count(ledger) -> None:
    _call(13_512)
    _call(700, chat_prompt=False)  # a tool's own call on the chat's thread
    _call(0, status="error")  # a call that failed
    _call(90_000, thread_id="another-chat")
    assert ledger.last_chat_prompt(THREAD)["prompt_tokens"] == 13_512


def test_no_count_is_no_number(ledger) -> None:
    assert ledger.last_chat_prompt(THREAD) is None
    assert ledger.last_chat_prompt("") is None
    _call(13_512)
    _call(0)  # the chat moved to a provider that counts no prompt tokens
    assert ledger.last_chat_prompt(THREAD) is None


def test_a_ledger_from_before_opens_and_knows_no_prompt(tmp_path, monkeypatch) -> None:
    old = tmp_path / "llm_calls.db"
    with sqlite3.connect(old) as conn:
        conn.executescript(llm_ledger._SCHEMA.replace(",\n    chat_prompt INTEGER DEFAULT 0", ""))
        conn.execute("INSERT INTO llm_calls (ts, thread_id, prompt_tokens) VALUES ('2026-12-01', ?, 9000)", (THREAD,))
        assert "chat_prompt" not in {row[1] for row in conn.execute("PRAGMA table_info(llm_calls)")}
    monkeypatch.setattr(llm_ledger, "_conn", None)
    opened = llm_ledger._get_conn(str(old))
    try:
        assert llm_ledger.last_chat_prompt(THREAD) is None
        _call(13_512)
        assert llm_ledger.last_chat_prompt(THREAD)["prompt_tokens"] == 13_512
    finally:
        opened.close()


# ── what the page reads ──────────────────────────────────────────────────


def _chat(*messages: tuple[str, str]) -> Any:
    from kazma_ui.session_manager import get_session_manager

    store = get_session_manager()
    session = store.get_or_create("s-context", thread_id=THREAD)
    for role, text in messages:
        session.add_message(role, text)
    store.put(session)
    return session


def _read() -> dict[str, Any]:
    from kazma_ui.sse_chat import create_sse_chat_router

    app = FastAPI()
    app.include_router(create_sse_chat_router(graph=None))
    return TestClient(app).get("/api/chat/capacity", params={"session_id": "s-context"}).json()


def test_the_capacity_bar_answers_it_again_and_again(ledger) -> None:
    _chat(("user", "hello"))
    assert _read()["context"] is None  # asked, not answered yet
    _call(13_512, cached_tokens=12_000)
    _chat(("assistant", "hi"))
    first = _read()["context"]
    assert first == {"prompt_tokens": 13_512, "cached_tokens": 12_000}
    assert _read()["context"] == first  # a reload


def test_a_cleared_chat_is_not_as_big_as_it_was(ledger) -> None:
    from kazma_ui.session_manager import get_session_manager

    session = _chat(("user", "hello"))
    _call(13_512)
    session.messages = []
    get_session_manager().put(session)
    assert _read()["context"] is None
    _chat(("user", "a fresh start"))  # asked after the call the ledger has
    assert _read()["context"] is None
    _call(6_000)
    assert _read()["context"]["prompt_tokens"] == 6_000
