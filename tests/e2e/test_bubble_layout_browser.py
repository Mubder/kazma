"""A person's chat bubble, layout A (owner, approved 10 Dec).

Before, "You · time" sat above the bubble with the "You" circle pinned to its
top. Now the avatar sits at the bubble's foot with a small time under it;
Edit, Copy and Regenerate show on hover (always on a touch screen); the full
date shows on hover over the time; a name shows only in a shared space
(``tests/e2e/test_person_colours_browser.py`` holds the shared case).

Held in English and Arabic, on a chat reached by the sidebar: the avatar's
foot is the bubble's foot, the time is under the avatar, the buttons are
hidden until the bubble is hovered, the time's title is the whole date, and
the Arabic page mirrors the layout. On a phone the buttons are always there.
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

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "bubble-layout"

_GEOMETRY = """() => {
  const row = document.querySelector('.message.message-user');
  const r = (el) => el.getBoundingClientRect();
  const text = r(row.querySelector('.message-text'));
  const avatar = r(row.querySelector('.message-avatar'));
  const timeEl = row.querySelector('.message-meta time');
  const time = r(timeEl);
  return {
    textBottom: text.bottom, textLeft: text.left, textRight: text.right,
    avatarBottom: avatar.bottom, avatarLeft: avatar.left, avatarRight: avatar.right,
    avatarCentre: (avatar.left + avatar.right) / 2,
    timeTop: time.top, timeCentre: (time.left + time.right) / 2,
    timeSize: getComputedStyle(row.querySelector('.message-meta')).fontSize,
    title: timeEl.getAttribute('title') || '',
    actions: getComputedStyle(row.querySelector('.message-actions')).opacity,
    authorTag: !!row.querySelector('.message-author'),
  };
}"""


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _plant() -> str:
    from kazma_ui.reply_sink import record_instant_turn
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-bubble-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Bubble"
    sm.put(sess)
    assert record_instant_turn(sid, sid, "What is the latest stable Python?", "Python 3.15.3.")
    return sid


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
    page.locator(".message-user .message-text").first.wait_for(state="visible", timeout=20000)
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
    return browser, page, errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_avatar_sits_at_the_bubble_foot(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid)
        try:
            page.mouse.move(5, 5)
            page.wait_for_timeout(250)
            rest = page.evaluate(_GEOMETRY)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".message.message-user").first.screenshot(path=str(_SHOTS / f"rest-{lang}.png"))
            page.locator(".message-user .message-text").first.hover()
            page.wait_for_timeout(250)
            hover = page.evaluate(_GEOMETRY)
            page.locator(".message.message-user").first.screenshot(path=str(_SHOTS / f"hover-{lang}.png"))
        finally:
            browser.close()
    assert errors == []
    assert abs(rest["avatarBottom"] - rest["textBottom"]) <= 1, rest
    assert rest["timeTop"] >= rest["avatarBottom"] - 1, rest
    assert abs(rest["timeCentre"] - rest["avatarCentre"]) <= 2, rest
    assert float(rest["timeSize"].rstrip("px")) < 12, rest
    assert "2026" in rest["title"] or "٢٠٢٦" in rest["title"], rest
    assert rest["actions"] == "0" and hover["actions"] == "1", (rest, hover)
    assert not rest["authorTag"], "a name shows only in a shared space"
    if lang == "ar":
        assert rest["avatarLeft"] >= rest["textRight"] - 1, rest
    else:
        assert rest["avatarRight"] <= rest["textLeft"] + 1, rest


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_phone_always_shows_the_buttons(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open(p, harness, lang, sid, phone=True)
        try:
            got = page.evaluate(_GEOMETRY)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(_SHOTS / f"phone-{lang}.png"))
        finally:
            browser.close()
    assert errors == []
    assert got["actions"] == "1", got
