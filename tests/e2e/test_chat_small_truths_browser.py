"""Two small truths of the chat page, in a real Chromium, English and Arabic.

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

The page is reached by the sidebar from another page.
"""

from __future__ import annotations

import json
import os
import re
import time

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, Step, unified_turn_server  # noqa: E402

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
