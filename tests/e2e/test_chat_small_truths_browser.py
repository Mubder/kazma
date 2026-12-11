"""Two small truths of the chat page, in a real Chromium, English and Arabic.

* A brand-new chat is not asked about until its first message (live, 11
  Dec 2026: once Spaces is enforced the server answers an unwritten chat's
  ``/status`` and ``/messages`` with 404, and every focus and reconcile tick
  on a new chat put errors in the console). Control: after the first
  message the page asks again.
* Every approval button's accessible name is the words it shows (live, 6
  Dec: "Approve once" was read out as "This call only", its title).

The page is reached by the sidebar from another page.
"""

from __future__ import annotations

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
