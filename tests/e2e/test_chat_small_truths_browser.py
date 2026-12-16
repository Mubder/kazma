"""Small truths of the chat page, in a real Chromium, English and Arabic.

* A brand-new chat is not asked about until its first message (live, 11
  Dec 2026: once Spaces is enforced the server answers an unwritten chat's
  ``/status`` and ``/messages`` with 404, and every focus and reconcile tick
  on a new chat put errors in the console). Control: after the first
  message the page asks again.
* Every approval button's accessible name is the words it shows (live, 6
  Dec: "Approve once" was read out as "This call only", its title).
* A chat not sent yet shows its modes and limits (13 Dec 2026: the capacity
  bar's read answered it ``ok: false``, and the bar kept the template's
  placeholder). Control: main's old answer, served to the page, leaves the
  placeholder.
* Pressing Long in a new chat does not name it (16 Dec 2026: the chat was
  called "/long on"): it is "New chat" until something is asked, and then the
  question is its name.
* What a command answers is in view. ``/help`` is drawn by the page itself,
  and landed a screen below what was shown; ``/long``'s quick answer stayed
  just under it. A reader who then scrolls up is left where they are.
* The Context number is what the last model call was sent, the server's count,
  and the same after a reload. Before the first answer it is an estimate and
  says so (it counted the visible text alone: 760 for 13,500).

The page is reached by the sidebar from another page.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Harness, Script, Step, unified_turn_server  # noqa: E402

NEW_CHAT = "button.header-btn[title*='Ctrl+N']"


def _to_chat_by_the_sidebar(pg, base: str, lang: str) -> None:
    pg.context.add_cookies([{"name": "kazma-lang", "value": lang, "url": base}])
    pg.goto(f"{base}/memory", wait_until="domcontentloaded")
    pg.wait_for_function("() => !!document.querySelector('.sidebar .nav-links a[href=\"/chat\"]')", timeout=30000)
    pg.evaluate("() => document.querySelector('.sidebar .nav-links a[href=\"/chat\"]').click()")
    pg.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
    pg.locator("#chat-input").wait_for(state="visible", timeout=30000)
    pg.wait_for_function("() => !!window.KazmaChat && !!localStorage.getItem('kazma.chatSessionId')",
                         timeout=30000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_new_chat_is_not_asked_about_until_its_first_message(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="Hello there.")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            pg = browser.new_page()
            asked: list[str] = []
            pg.on("request", lambda r: asked.append(r.url) if "/api/chat/sessions/" in r.url else None)
            _to_chat_by_the_sidebar(pg, h.base, lang)
            before = pg.evaluate("() => localStorage.getItem('kazma.chatSessionId')")
            pg.click(NEW_CHAT)
            pg.wait_for_function("(prev) => localStorage.getItem('kazma.chatSessionId') !== prev",
                                 arg=before, timeout=10000)
            fresh = pg.evaluate("() => localStorage.getItem('kazma.chatSessionId')")
            asked.clear()
            # What made the page ask before: focus, a tab shown again.
            for _ in range(3):
                pg.evaluate("() => { window.dispatchEvent(new Event('focus'));"
                            " document.dispatchEvent(new Event('visibilitychange')); }")
                pg.wait_for_timeout(300)
            about = re.compile(rf"/api/chat/sessions/{re.escape(fresh)}/(status|messages)")
            assert [u for u in asked if about.search(u)] == [], asked
            # Control: once it holds a message, the page asks about it again.
            pg.fill("#chat-input", "hello")
            pg.evaluate("() => window.KazmaChat.sendMessage()")
            pg.wait_for_function("() => /Hello there\\./.test(document.body.textContent)", timeout=60000)
            asked.clear()
            pg.evaluate("() => window.dispatchEvent(new Event('focus'))")
            deadline = time.monotonic() + 15
            while not any(about.search(u) for u in asked) and time.monotonic() < deadline:
                pg.wait_for_timeout(100)  # lets Playwright hand us the requests
            assert any(about.search(u) for u in asked), asked
        finally:
            browser.close()


def _capacity_status_on_arrival(pg, base: str, lang: str) -> tuple[dict, str]:
    """The capacity bar's first answer on a chat not sent yet, and what the
    bar's status says once the page has painted it."""
    with pg.expect_response(lambda r: "/api/chat/capacity" in r.url, timeout=30000) as answered:
        _to_chat_by_the_sidebar(pg, base, lang)
    snap = answered.value.json()
    pg.wait_for_timeout(500)  # the answer's .then has run
    return snap, pg.evaluate("() => document.getElementById('capacity-status').textContent")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_chat_not_sent_yet_shows_its_modes_and_limits(lang):
    from kazma_core.config_store import get_config_store
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    chat_word = t("chat.mode_chat", lang)
    with unified_turn_server(Script(steps=[], final="Hello there.")) as h, sync_playwright() as p:
        # A budget no placeholder has: the bar shows the server's answer.
        get_config_store().set("agent.max_iterations", 23, category="agent")
        browser = p.chromium.launch()
        try:
            pg = browser.new_page()
            snap, status = _capacity_status_on_arrival(pg, h.base, lang)
            # The page may register its empty chat (POST /api/chat/sessions)
            # before or after this read: before, the chat has a thread and
            # answers its own snapshot; after, it answers the draft. Either
            # way the bar shows the server's values, never the error (CI
            # 2026-12-13 read the registered order in Arabic). The draft's own
            # contract is held by tests/test_capacity_draft.py.
            assert snap["ok"] is True and snap["max_iterations"] == 23, snap
            assert (snap["draft"], snap["thread_id"] == "") in ((True, True), (False, False)), snap
            assert status == f"{chat_word} · 23", status

            # Control: the answer main gave a chat not sent yet shows no
            # server value: the redesigned bar says the read was unavailable,
            # so the line above is the answer's.
            old = browser.new_page()
            old.route("**/api/chat/capacity**", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": False, "reason": "missing_session"})))
            snap, status = _capacity_status_on_arrival(old, h.base, lang)
            assert snap == {"ok": False, "reason": "missing_session"}
            assert status == t("common.unavailable", lang), status
            assert "23" not in status, status
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_every_approval_button_is_named_as_it_reads(lang):
    from playwright.sync_api import sync_playwright

    script = Script(steps=[Step(tool="file_write", args={"path": "", "content": "x"},
                                narration="Writing the file.")], final="All done here.")
    with unified_turn_server(script) as h, sync_playwright() as p:
        script.steps[0].args["path"] = os.path.join(h.workspace, f"names-{lang}.txt")
        browser = p.chromium.launch()
        try:
            pg = browser.new_page()
            _to_chat_by_the_sidebar(pg, h.base, lang)
            pg.fill("#chat-input", "write the file")
            pg.evaluate("() => window.KazmaChat.sendMessage()")
            card = pg.locator(".hitl-approval-card").last
            card.locator(".hitl-approve").wait_for(state="visible", timeout=60000)
            buttons = card.locator(".hitl-approval-actions button")
            assert buttons.count() >= 2
            for i in range(buttons.count()):
                button = buttons.nth(i)
                shown = button.inner_text().strip()
                assert shown, f"button {i} shows no words"
                # The name a screen reader says is the shown words, never the hint.
                assert button.get_attribute("aria-label") == shown, (shown, button.get_attribute("aria-label"))
                assert card.get_by_role("button", name=shown, exact=True).count() == 1, shown
            once = card.locator(".hitl-approve")
            assert once.get_attribute("title") and once.get_attribute("title") != once.inner_text().strip()
            card.locator(".hitl-deny").click()
            pg.wait_for_function("() => /All done here\\./.test(document.body.textContent)", timeout=60000)
        finally:
            browser.close()


# ── commands, a chat's name and the Context number ───────────────────────

SENT = 13_512
ANSWER = "Failaka is an island in Kuwait Bay."


@dataclass
class _Counted(Script):
    """A model that says what it was sent, as a provider does."""

    def respond(self, messages: list[dict[str, Any]]) -> Any:
        answer = super().respond(messages)
        answer.usage = {"prompt_tokens": SENT, "completion_tokens": 20, "total_tokens": SENT + 20}
        return answer


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server(_Counted(steps=[], final=ANSWER)) as h:
        yield h


@pytest.fixture(params=["en", "ar"])
def page(request, harness) -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            pg = context.new_page()
            pg.lang = request.param
            pg.base = harness.base
            yield pg
        finally:
            browser.close()


def _open_chat(pg: Any, session_id: str = "") -> None:
    if session_id:
        pg.goto(f"{pg.base}/memory", wait_until="domcontentloaded")
        pg.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", session_id)
    _to_chat_by_the_sidebar(pg, pg.base, pg.lang)


def _send(pg: Any, text: str) -> None:
    pg.fill("#chat-input", text)
    pg.evaluate("() => window.KazmaChat.sendMessage()")


def _open_title(pg: Any) -> str:
    return pg.evaluate("() => (document.querySelector('.session-item.active .session-title') || {}).textContent || ''")


def _long_chat(rows: int = 24) -> str:
    """A saved chat several screens tall; its session id."""
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-view-" + uuid.uuid4().hex[:12]
    store = get_session_manager()
    session = store.get_or_create(sid, thread_id=sid)
    session.title = "A long chat"
    for n in range(rows):
        session.add_message("user", f"question {n}")
        session.add_message("assistant", f"answer {n}\n\n" + "More of the answer. " * 40)
    store.put(session)
    return sid


#: How far the end of the last message is below what is shown (px).
_BELOW = """() => {
  const box = document.getElementById('chat-messages');
  const rows = box.querySelectorAll('.message');
  return Math.round(rows[rows.length - 1].getBoundingClientRect().bottom - box.getBoundingClientRect().bottom);
}"""


#: Every value an expression has over the next two seconds of frames.
_SEEN = """(expression) => new Promise((done) => {
  const read = new Function('return ' + expression), seen = new Set(), until = performance.now() + 2000;
  const look = () => { seen.add(read()); performance.now() < until ? requestAnimationFrame(look) : done([...seen]); };
  look();
})"""


def test_a_command_never_names_the_chat(page) -> None:
    from kazma_ui.i18n import t

    _open_chat(page)
    # By the page's own click: the setup card may stand over the composer.
    page.wait_for_function("() => { const b = document.querySelector(\".capacity-pill[data-cap='/long on']\");"
                           " if (!b || b.disabled) return false; b.click(); return true; }", timeout=30000)
    page.wait_for_function("() => document.querySelectorAll('#chat-messages .message-assistant').length > 0",
                           timeout=30000)
    page.wait_for_function("(w) => ((document.querySelector('.session-item.active .session-title')||{}).textContent"
                           "||'').trim() === w", arg=t("chat.untitled_chat", page.lang), timeout=15000)

    _send(page, "Where is Failaka?")
    page.wait_for_function("(a) => document.getElementById('chat-messages').textContent.includes(a)",
                           arg=ANSWER, timeout=60000)
    page.wait_for_function("() => /^Where is Failaka/.test((document.querySelector('.session-item.active "
                           ".session-title')||{}).textContent||'')", timeout=15000)
    # The server names it the same: the list of a fresh page.
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => !!document.querySelector('.session-item.active .session-title')", timeout=30000)
    assert _open_title(page) == "Where is Failaka?"


@pytest.mark.parametrize("command", ["/help", "/long on"])
def test_what_a_command_answers_is_in_view(page, command) -> None:
    sid = _long_chat()
    _open_chat(page, sid)
    page.wait_for_function("() => document.querySelectorAll('#chat-messages .message').length >= 48", timeout=30000)
    page.wait_for_function(f"() => ({_BELOW})() <= 80", timeout=10000)  # it opens at its end
    page.evaluate("() => { document.getElementById('chat-messages').scrollTop = 300; }")  # reading further up
    assert page.evaluate(_SEEN, "document.getElementById('chat-messages').scrollTop") == [300]

    before = page.locator("#chat-messages .message-assistant").count()
    _send(page, command)
    page.wait_for_function("(n) => document.querySelectorAll('#chat-messages .message-assistant').length > n",
                           arg=before, timeout=30000)
    page.wait_for_function(f"() => ({_BELOW})() <= 80", timeout=10000)

    # A reader who scrolls up again is left there.
    page.evaluate("() => { document.getElementById('chat-messages').scrollTop = 300; }")
    assert page.evaluate(_SEEN, "document.getElementById('chat-messages').scrollTop") == [300]


def test_the_context_read_after_a_reply_leaves_the_mode_buttons_alone(page) -> None:
    """The number is read again once a reply ends. Read as the whole bar is,
    it held the mode buttons until it answered: they went dead a second time
    after every reply, and a click in that moment waited or was lost."""
    _open_chat(page)
    ready = "() => [...document.querySelectorAll('.capacity-pill[data-cap]')].every((b) => !b.disabled)"
    page.wait_for_function(ready, timeout=30000)
    page.evaluate("""() => {
      const real = window.fetch;
      window.__asked = 0;
      const held = new Promise((go) => { window.__answer = go; });
      window.fetch = async (...args) => {
        const response = await real(...args);
        if (String(args[0]).includes('/api/chat/capacity?')) { window.__asked += 1; await held; }
        return response;
      };
    }""")
    _send(page, "Where is Failaka?")
    page.wait_for_function("(a) => document.getElementById('chat-messages').textContent.includes(a)",
                           arg=ANSWER, timeout=60000)
    page.wait_for_function("() => window.__asked > 0", timeout=15000)
    assert page.evaluate(ready), "the number's own read holds the buttons"
    # Control: a read of the whole bar does hold them until it answers.
    page.evaluate("() => { window.KazmaChat.refreshCapacity(); }")
    page.wait_for_function("() => [...document.querySelectorAll('.capacity-pill[data-cap]')].every((b) => b.disabled)")
    page.evaluate("() => window.__answer()")
    page.wait_for_function(ready, timeout=15000)


def test_a_reader_who_scrolls_up_as_the_page_jumps_is_left_there(page) -> None:
    """The jump's own scroll event comes a frame later. A reader who moves
    within that frame was compared with where the view was before the jump,
    read as not having moved up, and pulled back to the end."""
    _open_chat(page, _long_chat())
    page.wait_for_function("() => document.querySelectorAll('#chat-messages .message').length >= 48", timeout=30000)
    page.wait_for_function(f"() => ({_BELOW})() <= 80", timeout=10000)
    page.evaluate("() => { document.getElementById('chat-messages').scrollTop = 300; }")
    assert page.evaluate(_SEEN, "document.getElementById('chat-messages').scrollTop") == [300]

    page.evaluate("""() => {
      const box = document.getElementById('chat-messages');
      const real = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop');
      window.__moved = false;
      Object.defineProperty(box, 'scrollTop', { configurable: true, get() { return real.get.call(box); },
        set(to) {
          real.set.call(box, to);
          if (window.__moved || to < 1000) return;
          window.__moved = true;
          queueMicrotask(() => real.set.call(box, 300));  // the reader, in the same frame
        } });
    }""")
    _send(page, "/long on")
    page.wait_for_function("() => window.__moved", timeout=30000)
    assert page.evaluate(_SEEN, "document.getElementById('chat-messages').scrollTop") == [300]


def test_the_context_number_is_what_the_last_call_was_sent(page) -> None:
    from kazma_ui.i18n import t

    sent = "13.5k " + t("chat.ctx_unit", page.lang)

    sid = _long_chat(rows=2)
    _open_chat(page, sid)
    # A chat whose calls were not counted: an estimate, and it says so.
    estimate = t("chat.ctx_estimate", page.lang).replace("~{n}", "").strip()
    page.wait_for_function("(w) => document.getElementById('context-size').textContent.includes(w)",
                           arg=estimate, timeout=30000)

    _send(page, "Where is Failaka?")
    page.wait_for_function("(a) => document.getElementById('chat-messages').textContent.includes(a)",
                           arg=ANSWER, timeout=60000)
    page.wait_for_function("(w) => document.getElementById('context-size').textContent.trim() === w",
                           arg=sent, timeout=15000)
    assert "13,512" in page.evaluate("() => document.getElementById('context-size').title")

    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("(a) => document.getElementById('chat-messages').textContent.includes(a)",
                           arg=ANSWER, timeout=30000)
    page.wait_for_function("(w) => document.getElementById('context-size').textContent.trim() === w",
                           arg=sent, timeout=15000)
    # Nothing paints the estimate back.
    assert page.evaluate(_SEEN, "document.getElementById('context-size').textContent.trim()") == [sent]
