"""A later turn that pauses, or is stopped, shows its own words and no others.

Live 2026-12-16, every time after a chat's first message: while a turn waited
for an approval its reply read the PREVIOUS turn's answer -- under a card
asking to delete a file, "Done. I wrote ..." -- and it was saved, so a reload
showed it too. Answered, the turn's real answer was printed twice, above and
below its approvals. Stopped, the turn kept the previous answer for good, the
page went on saying "Kazma is thinking..." until a reload, and the reload
called the stopped turn "Completed".

Every other approval test has one turn, so the last answer of the chat was
always this turn's. These have two, through the real graph and page. Run from
``tests/e2e/test_steady_turn_steps_browser.py``, which the browser CI job names.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest

pytest.importorskip("playwright")
pytest.importorskip("httpx")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    Step,
    api_client,
    unified_turn_server,
)

FIRST, SECOND = "Kuwait City is the capital.", "The note is written."


class TwoTurns(Script):
    """"Capital?" is answered at once; the next message needs an approved
    file_write first. Counts the tool results of the running turn only."""

    def respond(self, messages: list[dict[str, Any]]) -> Any:
        from kazma_core.llm_provider import LLMResponse

        rows = [m for m in messages or [] if isinstance(m, dict)]
        roles = [str(m.get("role") or m.get("type") or "").lower() for m in rows]
        asked = max((i for i, r in enumerate(roles) if r in ("user", "human")), default=-1)
        if asked >= 0 and "capital" in str(rows[asked].get("content") or "").lower():
            return LLMResponse(content=FIRST, finish_reason="stop", model="harness")
        return super().respond(rows[asked + 1:])


#: The page's console and its turn requests, for a failure's message.
_LOG: list[str] = []


def _log_of(pg: Any) -> None:
    _LOG.clear()
    pg.on("console", lambda m: _LOG.append(f"{m.type}: {m.text}"[:300]))
    pg.on("pageerror", lambda e: _LOG.append(f"pageerror: {e}"[:300]))
    pg.on("request", lambda r: _LOG.append(f"{r.method} {r.url.split('/', 3)[-1]}"[:120])
          if r.method == "POST" else None)


def _send(pg: Any, text: str) -> None:
    pg.fill("#chat-input", text)
    pg.evaluate("() => window.KazmaChat.sendMessage()")


#: The last turn as the page draws it.
_LAST = """() => {
  const all = document.querySelectorAll('.message-assistant');
  const last = all[all.length - 1];
  if (!last) return {count: 0, text: '', header: '', live: 0};
  return {
    count: all.length,
    text: (last.innerText || '').replace(/\\s+/g, ' '),
    header: ((last.querySelector('.turn-header') || {}).innerText || '').replace(/\\s+/g, ' '),
    cls: (last.querySelector('.turn-header') || {}).className || '',
    live: last.querySelectorAll('.hitl-approval-card button:not([disabled])').length,
    running: last.querySelectorAll('.is-running, .state-running, .is-animated').length,
  };
}"""


def _until(pg: Any, what: str, ready: Any, timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    seen: dict[str, Any] = {}
    while time.monotonic() < deadline:
        seen = pg.evaluate(_LAST)
        if ready(seen):
            return seen
        pg.wait_for_timeout(100)
    raise AssertionError(f"{what}: the last turn reads {seen}\nthe page's log:\n" + "\n".join(_LOG[-40:]))


def _paused_second_turn(pg: Any) -> dict[str, Any]:
    _send(pg, "What is the capital?")
    _until(pg, "the first turn ends", lambda s: FIRST in s["text"] and "is-completed" in s["cls"], 120)
    _send(pg, "Now write a note.")
    return _until(pg, "the second turn asks", lambda s: s["count"] == 2 and s["live"] > 0)


def _stored_last(harness: Harness, pg: Any) -> dict[str, Any]:
    sid = pg.evaluate("() => window.KazmaChat.currentSessionId()")
    with api_client(harness.base) as client:
        answer = client.get(f"{harness.base}/api/chat/sessions/{sid}/messages").json()
    messages = answer if isinstance(answer, list) else answer["messages"]
    return messages[-1]


LONG = ("The note is written and checked against what you asked for. It holds one line, the folder has "
        "nothing else in it, and nothing was sent anywhere.")


#: How long the model holds its answer back while the person presses Stop.
HELD_S = 30.0


def _held_after_a_tool() -> Any:
    """The model answers a tool's result only after :data:`HELD_S`: a turn
    with a step done, and the next thinking."""
    from kazma_core.llm_provider import LLMProvider

    inner = LLMProvider.chat_stream

    async def chat_stream(self, messages, *a, **kw):
        if str((messages or [{}])[-1].get("role") or "").lower() == "tool":
            await asyncio.sleep(HELD_S)
        async for delta in inner(self, messages, *a, **kw):
            yield delta

    return mock.patch.object(LLMProvider, "chat_stream", chat_stream)


class LaterTurnCases:
    """Two turns in one chat. A class, so its fixtures are its own."""

    @pytest.fixture(params=["", "I will write the note now."], ids=["says nothing first", "says what it will do"])
    def narration(self, request) -> str:
        return request.param

    @pytest.fixture
    def harness(self, narration) -> Iterator[Harness]:
        script = TwoTurns(steps=[Step("file_write", {"path": "note.md", "content": "hello\n"}, narration)], final=SECOND)
        with unified_turn_server(script=script) as made:
            script.steps[0].args["path"] = os.path.join(made.workspace, "note.md")
            yield made

    @pytest.fixture
    def page(self, harness: Harness):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            pg = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
            _log_of(pg)
            try:
                pg.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
                pg.locator("#chat-input").wait_for(state="visible", timeout=20000)
                yield pg
            finally:
                browser.close()

    def test_a_paused_turn_never_shows_the_answer_before_it(self, page, harness, narration) -> None:
        seen = _paused_second_turn(page)
        assert FIRST not in seen["text"], f"the previous answer under a pending approval: {seen['text']}"
        assert narration in seen["text"]

        page.reload(wait_until="domcontentloaded")
        seen = _until(page, "the turn asks again after a reload", lambda s: s["count"] == 2 and s["live"] > 0)
        assert FIRST not in seen["text"], f"saved as this turn's reply: {seen['text']}"

    def test_an_approved_turn_prints_its_answer_once(self, page, harness, narration) -> None:
        _paused_second_turn(page)
        page.locator(".hitl-approval-card .hitl-approve:not([disabled])").last.click()
        seen = _until(page, "the approved turn ends", lambda s: SECOND in s["text"] and "is-completed" in s["cls"])
        assert seen["text"].count(SECOND) == 1 and FIRST not in seen["text"], seen["text"]

        page.reload(wait_until="domcontentloaded")
        seen = _until(page, "the finished turn after a reload", lambda s: SECOND in s["text"])
        assert seen["text"].count(SECOND) == 1 and FIRST not in seen["text"], seen["text"]

    def test_words_before_and_after_the_approval_keep_their_places(self, page, harness, narration) -> None:
        """A long answer, and a step of its own after the approval: what was said
        before the question, what was said after it, and the answer, each once
        and in that order -- live and after a reload."""
        harness.script.steps.append(Step("file_list", {"path": harness.workspace}, "Now I will look at the folder."))
        harness.script.final = LONG
        _paused_second_turn(page)
        page.locator(".hitl-approval-card .hitl-approve:not([disabled])").last.click()
        said = [t for t in (narration, "Now I will look at the folder.", LONG) if t]

        def in_order(text: str) -> None:
            assert [text.count(t) for t in said] == [1] * len(said), text
            assert sorted(said, key=text.index) == said, text

        in_order(_until(page, "the turn ends", lambda s: LONG in s["text"] and "is-completed" in s["cls"])["text"])
        page.reload(wait_until="domcontentloaded")
        in_order(_until(page, "the finished turn after a reload", lambda s: LONG in s["text"])["text"])

    def test_a_stopped_turn_says_so_at_once_and_after_a_reload(self, page, harness, narration) -> None:
        # A read asks for no approval: the turn is cut while it works.
        harness.script.steps[:] = [Step("file_list", {"path": harness.workspace}, narration)]
        _send(page, "What is the capital?")
        _until(page, "the first turn ends", lambda s: FIRST in s["text"] and "is-completed" in s["cls"], 120)
        with _held_after_a_tool():
            _send(page, "Now look at the folder.")
            _until(page, "the second turn works", lambda s: s["count"] == 2 and "list" in s["text"].lower())
            page.locator("#send-btn").click()  # Stop, while it generates
            stopped = _until(page, "the stopped turn settles without a reload",
                             lambda s: "Stopped" in s["header"] and s["running"] == 0, 20)
            assert FIRST not in stopped["text"] and "thinking" not in stopped["text"].lower(), stopped["text"]
            page.wait_for_timeout(7000)  # the stimulus: the page's own 6 s status read must not undo it
            assert "Stopped" in page.evaluate(_LAST)["header"], page.evaluate(_LAST)

            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                stored = _stored_last(harness, page)
                if not stored.get("open") and not stored.get("pending"):
                    break
                time.sleep(0.2)
            assert FIRST not in str(stored.get("content") or ""), stored
            page.reload(wait_until="domcontentloaded")
            again = _until(page, "the stopped turn after a reload", lambda s: s["count"] == 2 and s["running"] == 0)
            assert FIRST not in again["text"], f"saved as the stopped turn's reply: {again['text']}"
            assert "Stopped" in again["header"], again

    def test_a_turn_stopped_at_its_approval_is_stopped(self, page, harness, narration) -> None:
        """No run to cancel: the turn waits for a person, who stops it instead."""
        _paused_second_turn(page)
        page.locator(".turn-header-stop:visible").last.click()
        stopped = _until(page, "the stopped turn settles without a reload",
                         lambda s: "Stopped" in s["header"] and s["live"] == 0, 20)
        assert FIRST not in stopped["text"], stopped["text"]
        page.wait_for_timeout(7000)  # the stimulus: the page's own 6 s status read must not undo it
        assert "Stopped" in page.evaluate(_LAST)["header"], page.evaluate(_LAST)
        page.reload(wait_until="domcontentloaded")
        again = _until(page, "the stopped turn after a reload", lambda s: s["count"] == 2)
        assert "Stopped" in again["header"] and again["live"] == 0, again
        assert not os.path.exists(harness.script.steps[0].args["path"]), "a stopped turn wrote its file"

    def test_a_running_turn_can_be_stopped_after_a_reload(self, page, harness, narration) -> None:
        """The composer offered an empty Send over a turn still running."""
        harness.script.steps[:] = [Step("file_list", {"path": harness.workspace}, narration)]
        with _held_after_a_tool():
            _send(page, "Please look at the folder.")
            _until(page, "the turn works", lambda s: s["count"] == 1 and "list" in s["text"].lower(), 120)
            page.reload(wait_until="domcontentloaded")
            page.locator("#send-btn.stop-mode").wait_for(state="visible", timeout=20000)
            page.locator("#send-btn").click()
            _until(page, "the stopped turn says so", lambda s: "Stopped" in s["header"], 20)
