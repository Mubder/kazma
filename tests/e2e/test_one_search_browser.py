"""One search and one New Chat (owner, 10 Dec).

There were two of each: the header's search (Ctrl K) and the Sessions panel's
``#session-search``; the header's New Chat and the panel's
``#new-session-btn``. The panel's two are gone. On the Chat page, what the
header search is asked also narrows the Sessions list, and a chip shows the
words with an "x" that clears them.

Held in English and Arabic, on a chat reached by the sidebar: neither removed
control is on the page; typing in the header search narrows the list to the
matching chat and shows the chip; closing the search keeps the narrowing; the
chip's "x" brings every chat back; the header's New Chat opens a new chat, on
a desktop and on a phone (the round icon).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "one-search"
_CLEAR = {"en": "Clear the search and show every session", "ar": "امسح البحث وأظهر كل الجلسات"}


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _plant(title: str) -> str:
    from kazma_ui.reply_sink import record_instant_turn
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-search-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = title
    sm.put(sess)
    assert record_instant_turn(sid, sid, "hello " + title, "Hi.")
    return sid


def _titles(page) -> list[str]:
    return page.evaluate(
        "() => [...document.querySelectorAll('#session-list .session-item')]"
        ".filter((el) => el.offsetParent !== null)"
        ".map((el) => (el.querySelector('.session-title') || el).textContent.trim())"
    )


def _open(p, harness: Harness, lang: str, sid: str, phone: bool = False):
    browser = p.chromium.launch(headless=True)
    if phone:
        context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    else:
        context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
    if phone:
        page.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
    else:
        open_pages(page)
        page.locator("a.nav-link[href='/chat']").first.click()
        page.wait_for_function("location.pathname === '/chat'", timeout=15000)
    if not phone:
        page.locator(".shell-views button").last.click()
    page.locator("#session-list .session-item").first.wait_for(state="attached", timeout=20000)
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
    return browser, page, errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_header_search_narrows_the_sessions_list(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    tag = uuid.uuid4().hex[:6]
    alpha = _plant(f"Alpha plan {tag}")
    _plant(f"Beta notes {tag}")
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, alpha)
        try:
            removed = page.evaluate(
                "() => [!!document.getElementById('session-search'),"
                " !!document.getElementById('new-session-btn')]"
            )
            chip = page.locator("#session-filter")
            before = [t for t in _titles(page) if tag in t]
            page.locator(".header-search").click()
            box = page.locator(".search-overlay input[type='text']")
            box.wait_for(state="visible", timeout=10000)
            box.fill(f"alpha plan {tag}")
            page.wait_for_function("() => !document.getElementById('session-filter').hidden", timeout=10000)
            narrowed = [t for t in _titles(page) if tag in t]
            chip_text = chip.locator(".session-filter-text").inner_text()
            chip_name = chip.get_attribute("aria-label")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            kept = [t for t in _titles(page) if tag in t]
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".chat-sidebar").screenshot(path=str(_SHOTS / f"sessions-narrowed-{lang}.png"))
            chip.click()
            page.wait_for_function("() => document.getElementById('session-filter').hidden", timeout=10000)
            cleared = [t for t in _titles(page) if tag in t]
            page.locator(".header-new-chat").click()
            page.locator(".chat-welcome").wait_for(state="visible", timeout=10000)
        finally:
            browser.close()
    assert errors == []
    assert removed == [False, False]
    assert sorted(before) == sorted([f"Alpha plan {tag}", f"Beta notes {tag}"])
    assert narrowed == [f"Alpha plan {tag}"]
    assert chip_text == f"alpha plan {tag}"
    assert chip_name == _CLEAR[lang]
    assert kept == narrowed
    assert sorted(cleared) == sorted(before)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_phone_has_the_one_new_chat(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant("Phone chat")
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, phone=True)
        try:
            new_chat = page.locator(".header-new-chat")
            visible = new_chat.is_visible()
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(_SHOTS / f"phone-{lang}.png"))
            new_chat.click()
            page.locator(".chat-welcome").wait_for(state="visible", timeout=10000)
        finally:
            browser.close()
    assert errors == []
    assert visible
