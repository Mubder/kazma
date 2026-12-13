"""A new, empty chat offers the memory choice before its first message
(resilience plan I), in English and Arabic, reached by the sidebar.

A new chat is in no list yet, so its menu -- where "Don't remember" lived --
was out of reach until a first turn had already been remembered. The empty
chat now shows the choice; choosing it keeps the chat out of memory at once
(the chat's memory state reads "not remembered"), and it goes away with the
first message.

Its look (owner, 9 Dec): the capacity-pill style, in the violet memory tone
(``--person-violet``), turning amber (``--warning``) once memory is off.

Its timing (2026-12). The handler sent its write for the chat open at the
click, then read the chat open when the answer came to file it: a chat opened
meanwhile showed the other chat's "memory off", and its first message could be
remembered against the person's wish. Nothing held the first turn while the
write was out either, so Enter could start a turn the writer saw before the
choice. Each test below holds or fails the page's memory requests at the
browser's edge, reads every request's target chat, and reads the saved state
straight from the server (not through the page) -- and each fails on the old
handler:

* a delayed answer holds the first turn on every way of sending (Enter,
  Ctrl+Enter, Send, a mode button, a welcome chip, the slash menu, live
  voice), leaves the draft, its selection and its attachment, says why, and
  sends nothing once the answer lands;
* a failed answer says so, leaves a retry, and keeps holding;
* repeated clicks send one request, and a reversed choice is held the same;
* an answer that lands after New Chat stays with its own chat;
* switching A -> B -> A keeps each chat's choice its own;
* an older read answering after a newer write changes nothing;
* a reload, and leaving the page and coming back, read the choice back from
  the server; a failed read is never taken as "on".

The open chat's state, for the page's other scripts (the redesign draws the
choice its own way): ``KazmaChat.memoryChoiceState()`` returns ``{chat,
state, held}`` and ``document`` fires ``kazma:memory-choice`` with the same
object on each change. The tests below read both: the state follows the open
chat (A -> B -> A), says "confirmed-off" only once the server saved it, is
"unknown" after a failed write or read (never "on"), files the chat menu's
Memory... answers too, and each event differs from the one before.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, Script, api_client, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

LANGS = ["en", "ar"]
_MEMORY = "**/api/memory/v2/chats/*/memory"
_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "memory-choice"
_TONE = """(token) => {
  const btn = document.getElementById('chat-memory-choice');
  const probe = document.createElement('span');
  probe.style.color = 'var(' + token + ')';
  document.body.appendChild(probe);
  const want = getComputedStyle(probe).color;
  probe.remove();
  const st = getComputedStyle(btn, '::before');
  return {color: st.color, want: want, radius: st.borderTopLeftRadius,
          weight: st.fontWeight, bg: st.backgroundColor};
}"""
#: Waits for the memory button's colour to reach *token* once its
#: transition ends, instead of a fixed pause before the colour checks.
_SETTLED = "(token) => { const r = (" + _TONE + ")(token); return r.color === r.want; }"
_CHOICE = """() => {
  const b = document.getElementById('chat-memory-choice');
  return {pressed: b.getAttribute('aria-pressed'), state: b.getAttribute('data-state'),
          text: b.textContent.trim(), hidden: b.hidden,
          chat: window.KazmaChat ? window.KazmaChat.currentSessionId() : ''};
}"""
#: Every toast's words, one entry per toast, kept: a toast leaves after a
#: few seconds.
_TOASTS = """(() => {
  window.__toastsSeen = [];
  const done = new WeakSet();
  const keep = () => document.querySelectorAll('.toast').forEach((el) => {
    const text = el.textContent.trim();
    if (text && !done.has(el)) { done.add(el); window.__toastsSeen.push(text); }
  });
  new MutationObserver(keep).observe(document, {childList: true, subtree: true, characterData: true});
})()"""
#: Every ``kazma:memory-choice`` event's detail, in order, from page load.
_STATES = """(() => {
  window.__memoryStates = [];
  document.addEventListener('kazma:memory-choice', (e) => {
    window.__memoryStates.push(Object.assign({}, e.detail));
  });
})()"""
_DRAFT = """() => {
  const i = document.getElementById('chat-input');
  return {value: i.value, start: i.selectionStart, end: i.selectionEnd,
          chips: document.querySelectorAll('#chat-attachments .chat-attach-chip').length,
          welcome: !!document.querySelector('#chat-messages .chat-welcome'),
          bubbles: document.querySelectorAll('#chat-messages .message').length};
}"""


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _word(key: str, language: str) -> str:
    from kazma_ui.i18n import TRANSLATIONS

    entry = TRANSLATIONS.get(key)
    assert entry and entry.get(language), f"catalog word missing: {key} ({language})"
    return entry[language]


class Wire:
    """What the page asks the server, seen where it leaves the browser.

    Every memory read and write is recorded with the chat its address names
    and its body; writes (and, when asked, reads) are held until the test
    answers them. Every chat turn the page starts and every socket it opens
    is recorded too.
    """

    def __init__(self, page: Any) -> None:
        self.memory: list[dict[str, Any]] = []
        self.held_writes: list[Any] = []
        self.held_reads: list[Any] = []
        self.hold_writes = True
        self.hold_reads = False
        self.fail_reads = False
        self.sends: list[dict[str, Any]] = []
        self.sockets: list[str] = []
        #: Memory requests whose answer reached the page: (method, chat).
        self.answered: list[tuple[str, str]] = []
        page.route(_MEMORY, self._memory)
        page.route("**/api/setup/status", self._setup_done)
        page.on("request", self._request)
        page.on("requestfinished", self._finished)
        page.on("requestfailed", self._finished)
        page.on("websocket", lambda ws: self.sockets.append(ws.url))

    def _memory(self, route: Any) -> None:
        req = route.request
        chat = unquote(req.url.split("/chats/", 1)[1].split("/memory", 1)[0])
        body = req.post_data_json if req.method == "PUT" else None
        self.memory.append({"method": req.method, "chat": chat, "body": body})
        if req.method == "PUT" and self.hold_writes:
            self.held_writes.append(route)
        elif req.method == "GET" and self.fail_reads:
            route.fulfill(status=503, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "unavailable"}))
        elif req.method == "GET" and self.hold_reads:
            self.held_reads.append(route)
        else:
            route.continue_()

    @staticmethod
    def _setup_done(route: Any) -> None:
        # The harness has no real model, so the chat page's setup wall would
        # cover the composer and the choice; the server's answer, set up.
        answer = route.fetch()
        body = answer.json()
        body["ready"] = True
        route.fulfill(response=answer, json=body)

    def _finished(self, req: Any) -> None:
        if "/api/memory/v2/chats/" in req.url and req.url.endswith("/memory"):
            chat = unquote(req.url.split("/chats/", 1)[1].split("/memory", 1)[0])
            self.answered.append((req.method, chat))

    def _request(self, req: Any) -> None:
        if req.method == "POST" and "/api/chat/stream" in req.url:
            try:
                body = req.post_data_json or {}
            except Exception:  # noqa: BLE001 - a body that is not JSON is still a send
                body = {"raw": req.post_data}
            self.sends.append(body)

    def writes(self) -> list[dict[str, Any]]:
        return [m for m in self.memory if m["method"] == "PUT"]

    def reads(self, chat: str) -> list[dict[str, Any]]:
        return [m for m in self.memory if m["method"] == "GET" and m["chat"] == chat]


def _until(page: Any, ok: Callable[[], bool], what: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not ok() and time.monotonic() < deadline:
        page.wait_for_timeout(50)  # lets Playwright hand over routes and events
    assert ok(), what


@contextmanager
def _chat(h: Harness, language: str) -> Iterator[tuple[Any, Wire, list[str]]]:
    """A fresh browser on Chat, reached by the sidebar, in *language*."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            context.add_cookies([dict(name="kazma-lang", value=language, url=h.base)])
            context.add_init_script(_TOASTS)
            context.add_init_script(_STATES)
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            wire = Wire(page)
            page.goto(h.base + "/dashboard", wait_until="domcontentloaded")
            page.wait_for_function("() => !!window.Alpine")
            _to_chat(page)
            yield page, wire, errors
        finally:
            browser.close()


def _to_chat(page: Any) -> None:
    page.click('nav a[href="/chat"], aside a[href="/chat"]', timeout=15000)
    page.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
    page.wait_for_selector("#chat-memory-choice:not([hidden])", timeout=20000)
    # The page opens its chat once the models are read (a new one, or the
    # one it had): the choice belongs to that chat.
    page.wait_for_function("() => window.KazmaChat && !!window.KazmaChat.currentSessionId()", timeout=20000)


def _choice(page: Any) -> dict[str, Any]:
    return page.evaluate(_CHOICE)


def _draft(page: Any) -> dict[str, Any]:
    return page.evaluate(_DRAFT)


def _state(page: Any) -> dict[str, Any]:
    """The open chat's memory state, as the page offers it to other scripts."""
    return page.evaluate("""() => {
        const choice = window.KazmaChat.memoryChoiceState();
        const composer = document.getElementById('chat-input-area');
        if (composer.dataset.chatMemoryState !== choice.state ||
            composer.hasAttribute('data-memory-held') !== choice.held) {
            throw new Error('The composer does not match the open chat memory choice');
        }
        return choice;
    }""")


def _said(page: Any) -> list[tuple[str, str, bool]]:
    """Every ``kazma:memory-choice`` event so far: (chat, state, held)."""
    return [(e["chat"], e["state"], e["held"]) for e in page.evaluate("() => window.__memoryStates || []")]


def _is(chat: str, state: str, held: bool) -> dict[str, Any]:
    return {"chat": chat, "state": state, "held": held}


def _in_order(said: list[tuple[str, str, bool]], *wanted: tuple[str, str, bool]) -> bool:
    """Whether *wanted* were said in this order (others may come between)."""
    at = 0
    for item in wanted:
        try:
            at = said.index(item, at) + 1
        except ValueError:
            return False
    return True


def _saved(h: Harness, chat: str) -> Any:
    """The chat's memory state as the server keeps it, asked apart from the page."""
    with api_client(h.base) as client:
        r = client.get(f"{h.base}/api/memory/v2/chats/{quote(chat, safe='')}/memory")
        assert r.status_code == 200, r.text
        return r.json().get("remembered")


def _plant_empty_chat(title: str) -> str:
    """A chat in the sidebar with no message yet."""
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-memory-choice-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = title
    sm.put(sess)
    return sid


def _open_listed(page: Any, sid: str) -> None:
    page.wait_for_selector(f'.session-item[data-session-id="{sid}"]', state="attached", timeout=20000)
    page.evaluate("(sid) => document.querySelector('.session-item[data-session-id=\"' + sid + '\"]').click()", sid)
    page.wait_for_function(
        "(sid) => window.KazmaChat.currentSessionId() === sid && "
        "!document.getElementById('chat-memory-choice').hidden", arg=sid, timeout=20000)


def _set_draft(page: Any, text: str) -> None:
    page.locator("#chat-input").fill(text)
    page.evaluate("() => document.getElementById('chat-input').setSelectionRange(2, 7)")


def _toasts(page: Any, text: str) -> int:
    return sum(text in seen for seen in page.evaluate("() => window.__toastsSeen || []"))


def _toast(page: Any, text: str) -> None:
    _until(page, lambda: _toasts(page, text) > 0, f"no toast said: {text}")


def _held(page: Any, wire: Wire, why: str, send: Callable[[], Any]) -> None:
    """*send* is held: nothing goes out, and the page says *why* once more."""
    said = _toasts(page, why)
    send()
    _until(page, lambda: bool(wire.sends) or _toasts(page, why) > said, f"the page neither sent nor said: {why}")
    assert wire.sends == [], f"a chat turn was sent before the memory choice was saved: {wire.sends}"


def _stays(page: Any, ok: Callable[[], bool], ms: int, what: str | Callable[[], str]) -> None:
    """*ok* holds at every look for *ms*: what did not happen, still has not."""
    deadline = time.monotonic() + ms / 1000
    while time.monotonic() < deadline:
        assert ok(), what() if callable(what) else what
        page.wait_for_timeout(50)


def _sends_nothing_more(page: Any, wire: Wire, count: int, ms: int) -> None:
    """Nothing is sent on its own: the sends stay at *count* for *ms*."""
    _stays(page, lambda: len(wire.sends) == count, ms, lambda: f"a message was sent on its own: {wire.sends}")


@pytest.mark.parametrize("language", LANGS)
def test_an_empty_chat_offers_dont_remember(harness: Harness, language: str) -> None:
    with _chat(harness, language) as (page, wire, errors):
        wire.hold_writes = False
        choice = page.locator("#chat-memory-choice")
        from playwright.sync_api import expect

        # Pressed means opting out, so keep the name of that action stable.
        expect(choice).to_have_accessible_name(_word("chat.memory_choice", language))
        expect(choice).to_have_attribute("aria-pressed", "false")
        assert choice.inner_text().strip() == _word("nav.memory", language)
        assert choice.get_attribute("aria-description") == choice.get_attribute("title") == _word(
            "chat.memory_choice", language)
        assert choice.locator('[data-icon="brain"] svg').is_visible()
        page.mouse.move(5, 5)
        page.wait_for_function(_SETTLED, arg="--person-violet", timeout=15000)
        dock = page.locator(".composer-dock")
        geometry = dock.bounding_box()
        button_box = choice.bounding_box()
        on = page.evaluate(_TONE, "--person-violet")
        _SHOTS.mkdir(parents=True, exist_ok=True)
        choice.screenshot(path=str(_SHOTS / f"choice-{language}-on.png"))
        choice.click()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        page.mouse.move(5, 5)
        page.wait_for_function(_SETTLED, arg="--warning", timeout=15000)  # the colour's transition
        assert dock.bounding_box() == geometry, "The longer memory label displaced the composer"
        assert choice.bounding_box() == button_box, "Memory off moved the adjacent buttons"
        expect(choice).to_have_accessible_name(_word("chat.memory_choice", language))
        assert choice.inner_text().strip() == _word("chat.memory_off_indicator", language)
        assert choice.get_attribute("aria-description") == choice.get_attribute("title") == _word(
            "chat.memory_choice_set", language)
        assert choice.locator('[data-icon="brain"] svg').is_visible()
        off = page.evaluate(_TONE, "--warning")
        choice.screenshot(path=str(_SHOTS / f"choice-{language}-off.png"))
        assert on["color"] == on["want"], on
        assert on["radius"] == "8px" and on["weight"] == "600", on
        assert on["bg"] not in ("rgba(0, 0, 0, 0)", "transparent"), on
        assert off["color"] == off["want"], off
        session = page.evaluate("() => window.KazmaChat.currentSessionId()")
        assert session, "the new chat has its id"
        assert _saved(harness, session) is False
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_a_delayed_answer_holds_the_first_turn_on_every_way_of_sending(harness: Harness, language: str) -> None:
    with _chat(harness, language) as (page, wire, errors):
        page.set_input_files("#file-input", files=[
            {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"kept beside the draft"}])
        page.wait_for_selector("#chat-attachments .chat-attach-chip", timeout=10000)
        _set_draft(page, "my first private words")
        before = _draft(page)
        assert before["chips"] == 1 and (before["start"], before["end"]) == (2, 7), before

        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote the memory choice")
        chat = _choice(page)["chat"]
        assert chat and wire.writes() == [{"method": "PUT", "chat": chat, "body": {"remember": False}}]
        assert _choice(page)["pressed"] == "false", "'off' shown before the server said so"

        # Every way the page sends, while the choice is out.
        wait = _word("chat.memory_choice_wait", language)
        _held(page, wire, wait, lambda: page.locator("#chat-input").press("Enter"))
        _held(page, wire, wait, lambda: page.locator("#chat-input").press("Control+Enter"))
        _held(page, wire, wait, lambda: page.click("#send-btn"))
        _held(page, wire, wait, lambda: page.evaluate(
            "() => document.querySelector('#capacity-bar [data-cap=\"/plan on\"]').click()"))
        # The welcome chips send through KazmaChat.sendPrompt.
        _held(page, wire, wait, lambda: page.evaluate("() => window.KazmaChat.sendPrompt('/help')"))
        _held(page, wire, wait, lambda: page.evaluate("() => window.KazmaVoice.startStreaming()"))
        assert not [s for s in wire.sockets if "/ws/voice" in s], f"live voice started: {wire.sockets}"
        assert _draft(page) == before, f"the draft changed: {_draft(page)} != {before}"
        shown = _choice(page)
        assert shown["state"] == "saving" and shown["text"] == _word("common.saving", language), shown
        notice = page.locator("#memory-choice-notice")
        assert notice.is_visible() and notice.inner_text() == _word("chat.memory_choice_saving", language)
        assert shown["pressed"] == "false", shown
        # The slash menu's immediate commands (/help answers on the page itself).
        page.locator("#chat-input").fill("/he")
        _held(page, wire, wait, lambda: page.locator(".chat-slash-item[data-cmd='/help']").click())
        slash = _draft(page)
        assert slash["value"] == "/he" and slash["welcome"] and slash["bubbles"] == 0, slash
        _set_draft(page, "my first private words")
        assert _draft(page) == before

        assert _saved(harness, chat) is True, "nothing reached the server yet"
        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        assert _choice(page)["state"] == "off"
        assert _saved(harness, chat) is False
        _sends_nothing_more(page, wire, 0, 1500)  # never sent on its own once saved
        assert _draft(page) == before

        page.locator("#chat-input").press("Enter")
        _until(page, lambda: len(wire.sends) == 1, "the first message was not sent once the choice was saved")
        assert wire.sends[0].get("session_id") == chat, wire.sends
        assert _saved(harness, chat) is False
        assert len(wire.writes()) == 1
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_a_failed_answer_says_so_keeps_holding_and_retries(harness: Harness, language: str) -> None:
    with _chat(harness, language) as (page, wire, errors):
        _set_draft(page, "keep this out")
        before = _draft(page)
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote the memory choice")
        chat = _choice(page)["chat"]
        wire.held_writes.pop(0).fulfill(status=503, content_type="application/json",
                                        body=json.dumps({"ok": False, "error": "unavailable"}))
        unsaved = _word("chat.memory_choice_unsaved", language)
        _until(page, lambda: ("PUT", chat) in wire.answered, "the failed write never answered")
        # The page has taken the failure in: the choice no longer shows as saving.
        _until(page, lambda: _choice(page)["state"] != "saving", "the failed write still shows as saving")
        _held(page, wire, unsaved, lambda: page.locator("#chat-input").press("Enter"))
        _held(page, wire, unsaved, lambda: page.click("#send-btn"))
        _toast(page, _word("chat.memory_choice_not_saved", language))
        shown = _choice(page)
        assert shown["state"] == "failed" and shown["pressed"] == "false", shown
        assert shown["text"] == _word("common.retry", language), shown
        notice = page.locator("#memory-choice-notice")
        assert notice.is_visible() and notice.inner_text() == _word("chat.memory_choice_retry", language)
        assert _draft(page) == before
        assert _saved(harness, chat) is True

        page.locator("#chat-memory-choice").click()  # the retry
        _until(page, lambda: len(wire.held_writes) == 1, "the retry never wrote")
        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        assert wire.writes() == [{"method": "PUT", "chat": chat, "body": {"remember": False}}] * 2
        assert _saved(harness, chat) is False
        _sends_nothing_more(page, wire, 0, 1000)
        page.locator("#chat-input").press("Enter")
        _until(page, lambda: len(wire.sends) == 1, "the message was not sent after the retry saved")
        page.locator(".memory-off-indicator").wait_for(state="visible")
        assert page.locator(".memory-off-indicator").inner_text() == _word("chat.memory_off_indicator", language)
        assert wire.sends[0].get("session_id") == chat
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_repeated_clicks_send_one_write_and_a_reversal_is_held_too(harness: Harness, language: str) -> None:
    with _chat(harness, language) as (page, wire, errors):
        page.evaluate("() => { const b = document.getElementById('chat-memory-choice');"
                      " b.click(); b.click(); b.click(); }")
        _until(page, lambda: len(wire.held_writes) >= 1, "the page never wrote the memory choice")
        _stays(page, lambda: len(wire.writes()) == 1, 800, lambda: f"one choice, several writes: {wire.writes()}")
        chat = _choice(page)["chat"]
        assert wire.writes() == [{"method": "PUT", "chat": chat, "body": {"remember": False}}], wire.writes()
        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        assert _saved(harness, chat) is False

        # The person changes their mind: "Remember it". Held the same way.
        _set_draft(page, "after all")
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the reversal never wrote")
        assert wire.writes()[-1] == {"method": "PUT", "chat": chat, "body": {"remember": True}}
        assert _choice(page)["pressed"] == "true", "'on' shown before the server said so"
        _held(page, wire, _word("chat.memory_choice_wait", language),
              lambda: page.locator("#chat-input").press("Enter"))
        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'false'",
            timeout=15000)
        shown = _choice(page)
        assert shown["state"] == "on" and shown["text"] == _word("nav.memory", language), shown
        assert page.locator("#chat-memory-choice").get_attribute("aria-description") == _word(
            "chat.memory_choice", language)
        page.locator("#memory-choice-notice").wait_for(state="hidden", timeout=5000)
        assert _saved(harness, chat) is True
        assert len(wire.writes()) == 2
        _sends_nothing_more(page, wire, 0, 800)
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_an_answer_after_new_chat_stays_with_its_own_chat(harness: Harness, language: str) -> None:
    with _chat(harness, language) as (page, wire, errors):
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote the memory choice")
        first = _choice(page)["chat"]
        page.click(".header-new-chat")
        page.wait_for_function("(a) => window.KazmaChat.currentSessionId() !== a", arg=first, timeout=15000)
        second = _choice(page)
        assert second["chat"] and second["chat"] != first
        assert second["pressed"] == "false", f"B took A's choice: {second}"

        wire.held_writes.pop(0).continue_()
        _until(page, lambda: ("PUT", first) in wire.answered, "A's write never answered")
        _stays(page, lambda: _choice(page)["pressed"] == "false", 1000, "A's answer painted B")
        after = _choice(page)
        assert after["chat"] == second["chat"]
        assert _saved(harness, first) is False
        assert second["state"] == "on" and after["state"] == "on", (second, after)
        assert _saved(harness, second["chat"]) is True
        assert [w["chat"] for w in wire.writes()] == [first]

        _set_draft(page, "B is remembered")
        page.locator("#chat-input").press("Enter")
        _until(page, lambda: len(wire.sends) == 1, "B's first message was held by A's choice")
        assert wire.sends[0].get("session_id") == second["chat"]
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_switching_a_b_a_keeps_each_chats_choice(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory choice A")
    b = _plant_empty_chat("Memory choice B")
    with _chat(harness, language) as (page, wire, errors):
        _open_listed(page, a)
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote A's choice")
        assert wire.writes() == [{"method": "PUT", "chat": a, "body": {"remember": False}}]

        _open_listed(page, b)
        _until(page, lambda: _choice(page)["pressed"] != "mixed", "B's memory state was never read")
        shown_b = _choice(page)
        assert shown_b["pressed"] == "false", f"B took A's choice: {shown_b}"

        _open_listed(page, a)
        _set_draft(page, "A's first words")
        _held(page, wire, _word("chat.memory_choice_wait", language),
              lambda: page.locator("#chat-input").press("Enter"))
        back = _choice(page)
        assert back["state"] == "saving" and back["pressed"] == "false", f"A lost its pending choice: {back}"

        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        assert _saved(harness, a) is False and _saved(harness, b) is True

        _open_listed(page, b)
        _until(page, lambda: _choice(page)["state"] == "on", "B did not come back as remembered")
        assert _choice(page)["pressed"] == "false"
        _open_listed(page, a)
        _until(page, lambda: _choice(page)["pressed"] == "true", "A came back without its choice")
        assert [w["chat"] for w in wire.writes()] == [a]
        assert wire.reads(b), "B, opened, was never read from the server"
        _sends_nothing_more(page, wire, 0, 500)
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_an_older_read_answering_after_a_newer_write_changes_nothing(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory choice reversed")
    with _chat(harness, language) as (page, wire, errors):
        wire.hold_reads = True
        _open_listed(page, a)
        _until(page, lambda: len(wire.held_reads) == 1, "the page never read A's memory state")
        stale_read = wire.held_reads.pop(0)
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote A's choice")
        wire.held_writes.pop(0).continue_()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        # The read was asked first and answers last, with what it saw then.
        stale_read.fulfill(status=200, content_type="application/json",
                           body=json.dumps({"ok": True, "remembered": True, "memories": 0}))
        _until(page, lambda: ("GET", a) in wire.answered, "the older read never answered")
        _stays(page, lambda: _choice(page)["pressed"] == "true", 1000, "the older read won")
        shown = _choice(page)
        assert shown["pressed"] == "true" and shown["state"] == "off", f"the older read won: {shown}"
        assert _saved(harness, a) is False
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_a_reload_reads_the_choice_back_and_a_failed_read_is_not_on(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory choice reload")
    with _chat(harness, language) as (page, wire, errors):
        wire.hold_writes = False
        _open_listed(page, a)
        page.locator("#chat-memory-choice").click()
        page.wait_for_function(
            "() => document.getElementById('chat-memory-choice').getAttribute('aria-pressed') === 'true'",
            timeout=15000)
        assert _saved(harness, a) is False

        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(
            "(sid) => window.KazmaChat && window.KazmaChat.currentSessionId() === sid", arg=a, timeout=20000)
        _until(page, lambda: _choice(page)["pressed"] == "true", "after a reload the chat showed memory on")
        shown = _choice(page)
        assert shown["state"] == "off" and not shown["hidden"], shown
        assert wire.reads(a), "the reload never read the chat's memory state"

        wire.fail_reads = True
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(
            "(sid) => window.KazmaChat && window.KazmaChat.currentSessionId() === sid", arg=a, timeout=20000)
        _until(page, lambda: _choice(page)["state"] == "unknown", "a failed read was taken as an answer")
        unknown = _choice(page)
        assert unknown["text"] == _word("common.memory_unknown", language)
        assert unknown["pressed"] == "mixed", f"a failed read showed memory on: {unknown}"
        assert _saved(harness, a) is False
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_leaving_the_page_drops_the_answer_and_coming_back_reads_it(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory choice leave")
    with _chat(harness, language) as (page, wire, errors):
        _open_listed(page, a)
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote A's choice")
        page.evaluate("() => document.querySelector('nav a[href=\"/dashboard\"], aside a[href=\"/dashboard\"]').click()")
        page.wait_for_function("() => location.pathname === '/dashboard'", timeout=20000)
        wire.held_writes.pop(0).continue_()
        _until(page, lambda: _saved(harness, a) is False, "A's write never landed")
        _to_chat(page)
        page.wait_for_function("(sid) => window.KazmaChat.currentSessionId() === sid", arg=a, timeout=20000)
        _until(page, lambda: _choice(page)["pressed"] == "true", "back on Chat, A showed memory on")
        assert not [t for t in page.evaluate("() => window.__toastsSeen || []")
                    if _word("chat.memory_choice_not_saved", language) in t]
        assert [w["chat"] for w in wire.writes()] == [a]
        assert wire.sends == []
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_the_state_follows_the_open_chat_and_says_off_only_once_saved(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory state A")
    b = _plant_empty_chat("Memory state B")
    with _chat(harness, language) as (page, wire, errors):
        minted = _state(page)
        assert minted["chat"] and minted["state"] == "confirmed-on" and not minted["held"], (
            f"a chat the page minted, never written: {minted}")
        _open_listed(page, a)
        _until(page, lambda: _state(page) == _is(a, "confirmed-on", False), f"A was never read: {_state(page)}")
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote A's choice")
        assert _state(page) == _is(a, "pending", True), _state(page)

        _open_listed(page, b)
        _until(page, lambda: _state(page) == _is(b, "confirmed-on", False), f"B was never read: {_state(page)}")
        _open_listed(page, a)
        _until(page, lambda: _state(page)["chat"] == a, "the state never came back to A")
        assert _state(page) == _is(a, "pending", True), f"A lost its pending choice: {_state(page)}"
        assert not [s for s in _said(page) if s[1] == "confirmed-off"], (
            f"'off' said before the server saved it: {_said(page)}")

        wire.held_writes.pop(0).continue_()
        _until(page, lambda: _state(page) == _is(a, "confirmed-off", False), f"A's saved choice: {_state(page)}")
        said = _said(page)
        assert said[-1] == (a, "confirmed-off", False), said
        assert all(x != y for x, y in zip(said, said[1:])), f"an event said no change: {said}"
        assert _in_order(said, (minted["chat"], "confirmed-on", False), (a, "confirmed-on", False),
                         (a, "pending", True), (b, "confirmed-on", False), (a, "pending", True),
                         (a, "confirmed-off", False)), said
        assert _saved(harness, a) is False and _saved(harness, b) is True
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_the_state_is_unknown_after_a_failed_write_or_read(harness: Harness, language: str) -> None:
    c = _plant_empty_chat("Memory state unread")
    with _chat(harness, language) as (page, wire, errors):
        chat = _state(page)["chat"]
        assert _state(page) == _is(chat, "confirmed-on", False), _state(page)
        page.locator("#chat-memory-choice").click()
        _until(page, lambda: len(wire.held_writes) == 1, "the page never wrote the memory choice")
        wire.held_writes.pop(0).fulfill(status=503, content_type="application/json",
                                        body=json.dumps({"ok": False, "error": "unavailable"}))
        _until(page, lambda: _state(page)["state"] != "pending", "the failed write still pending")
        # It may have landed: not known, and the first turn still waits.
        assert _state(page) == _is(chat, "unknown", True), _state(page)
        assert _said(page)[-1] == (chat, "unknown", True)

        wire.fail_reads = True
        _open_listed(page, c)
        _until(page, lambda: ("GET", c) in wire.answered, "C was never read")
        _stays(page, lambda: _state(page) == _is(c, "unknown", False), 800,
               lambda: f"a failed read was taken as an answer: {_state(page)}")
        assert not [s for s in _said(page) if s[0] == c and s[1] != "unknown"], _said(page)
        assert errors == [], errors


@pytest.mark.parametrize("language", LANGS)
def test_the_chat_menus_answers_are_the_chats_state_too(harness: Harness, language: str) -> None:
    a = _plant_empty_chat("Memory state menu")
    with _chat(harness, language) as (page, wire, errors):
        wire.hold_writes = False
        _open_listed(page, a)
        _until(page, lambda: _state(page) == _is(a, "confirmed-on", False), f"A was never read: {_state(page)}")
        # The dialog is not under test here: the person says yes.
        page.evaluate("() => { window.kazmaConfirm = () => Promise.resolve(true); }")
        item = page.locator(f'.session-item[data-session-id="{a}"]')

        def from_menu() -> None:
            item.hover()
            item.locator(".session-more").click()
            page.locator(f'.session-menu[data-menu="{a}"] [data-menu-action="memory"]').click()

        from_menu()
        _until(page, lambda: _state(page) == _is(a, "confirmed-off", False), f"the menu's 'off': {_state(page)}")
        assert wire.writes()[-1] == {"method": "PUT", "chat": a, "body": {"remember": False, "forget_past": True}}
        assert _saved(harness, a) is False
        from_menu()
        _until(page, lambda: _state(page) == _is(a, "confirmed-on", False), f"the menu's 'on': {_state(page)}")
        assert wire.writes()[-1] == {"method": "PUT", "chat": a, "body": {"remember": True}}
        assert _saved(harness, a) is True
        assert errors == [], errors
