"""The action chips under a chat bubble.

Each button is a coloured line icon with a catalog name, in English and
Arabic, in the light theme and the dark one. "Smaller" (owner, 10 Dec):
24 x 22 px with a 13 px icon, 4 px apart, 6 px corners; a phone keeps the
finger-sized area (``--tap``, 44 px). The chat is reached by the sidebar. Helpful and Not helpful are
one pair and the choice is still there after a reload. Copy shows a check.
Read aloud, while speaking, is filled and named Stop reading.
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

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "message-actions"
_THEMES = ("dark", "light")
_USER = "What is the latest stable Python?"
_ANSWER = "Python 3.15.3 is the latest stable release."

_NAMES = {
    "en": {
        "edit": "Edit",
        "copy": "Copy",
        "regenerate": "Regenerate",
        "speak": "Read aloud",
        "up": "Helpful",
        "down": "Not helpful",
        "copied": "Copied",
        "stop": "Stop reading",
    },
    "ar": {
        "edit": "تعديل",
        "copy": "نسخ",
        "regenerate": "إعادة التوليد",
        "speak": "قراءة بصوت عالٍ",
        "up": "مفيد",
        "down": "غير مفيد",
        "copied": "تم النسخ",
        "stop": "أوقف القراءة",
    },
}

# kind, colour class, icon name, how to find the button
_USER_BUTTONS = (
    ("edit", "msg-act-edit", "edit", "[data-action='edit']"),
    ("copy", "msg-act-copy", "copy", "[data-action='copy']"),
    ("regenerate", "msg-act-retry", "refresh", "[data-action='regenerate']"),
)
_ANSWER_BUTTONS = (
    ("speak", "msg-act-speak", "volume", "[data-action='speak']"),
    ("up", "msg-act-up", "thumbs-up", "[data-reaction='up']"),
    ("down", "msg-act-down", "thumbs-down", "[data-reaction='down']"),
    ("copy", "msg-act-copy", "copy", "[data-action='copy']"),
)


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _plant() -> str:
    from kazma_ui.reply_sink import record_instant_turn
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-act-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Message actions"
    sm.put(sess)
    assert record_instant_turn(sid, sid, _USER, _ANSWER)
    return sid


def _open(p, harness: Harness, lang: str, sid: str, phone: bool = False):
    browser = p.chromium.launch(headless=True)
    if phone:
        context = browser.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
        )
    else:
        context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
    if phone:
        page.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
    else:
        _hide_wall(page)
        open_pages(page)
        page.locator("a.nav-link[href='/chat']").first.click()
        page.wait_for_function("location.pathname === '/chat'", timeout=15000)
    page.locator(".message-user .message-actions button").first.wait_for(state="visible", timeout=20000)
    page.locator(".message-assistant .message-actions button").first.wait_for(state="visible", timeout=20000)
    _hide_wall(page)
    return browser, page


def _hide_wall(page) -> None:
    page.evaluate(
        "() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }"
    )


def _theme(page, theme: str) -> None:
    page.evaluate("(t) => document.documentElement.setAttribute('data-theme', t)", theme)


def _assert_buttons(page, root: str, lang: str, buttons) -> None:
    row = page.locator(f"{root} .message-actions")
    assert row.count() == 1
    # A person's own buttons show on hover (bubble layout A, 10 Dec).
    page.locator(f"{root} .message-text").first.hover()
    page.wait_for_timeout(250)
    for kind, tone, icon, sel in buttons:
        btn = row.locator(sel)
        assert btn.count() == 1, kind
        cls = btn.get_attribute("class") or ""
        assert tone in cls, (kind, cls)
        assert (btn.get_attribute("aria-label") or "") == _NAMES[lang][kind]
        assert (btn.get_attribute("title") or "") == _NAMES[lang][kind]
        assert (btn.locator("[data-icon]").get_attribute("data-icon") or "") == icon
        assert btn.locator("svg").count() == 1
        assert (btn.inner_text() or "").strip() == ""
    box = page.evaluate(
        """(root) => {
          const btn = document.querySelector(root + ' .message-actions button');
          const svg = btn.querySelector('svg');
          const b = btn.getBoundingClientRect();
          const s = svg.getBoundingClientRect();
          const st = getComputedStyle(btn);
          const row = getComputedStyle(btn.parentElement);
          return { h: b.height, w: b.width, icon: s.height, opacity: st.opacity,
                   radius: st.borderTopLeftRadius, gap: row.columnGap };
        }""",
        root,
    )
    assert box["h"] == 22, box
    assert box["w"] == 24, box
    assert box["icon"] == 13, box
    assert box["radius"] == "6px", box
    assert box["gap"] == "4px", box
    assert box["opacity"] == "1", box
    ratios = page.evaluate(
        """(root) => {
          function lin(c) {
            c = c / 255;
            return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
          }
          function L(rgb) {
            return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
          }
          function parse(s) {
            return String(s).match(/[\\d.]+/g).map(Number);
          }
          function ratio(el) {
            const fg = parse(getComputedStyle(el).color).slice(0, 3);
            const layers = [];
            let node = el;
            while (node) {
              const bg = parse(getComputedStyle(node).backgroundColor);
              layers.push(bg);
              if (bg.length < 4 || bg[3] >= 1) break;
              node = node.parentElement;
            }
            let acc = [255, 255, 255];
            for (let i = layers.length - 1; i >= 0; i--) {
              const bg = layers[i];
              const a = bg.length > 3 ? (bg[3] > 1 ? bg[3] / 255 : bg[3]) : 1;
              acc = [
                bg[0] * a + acc[0] * (1 - a),
                bg[1] * a + acc[1] * (1 - a),
                bg[2] * a + acc[2] * (1 - a),
              ];
            }
            const a = L(fg), b = L(acc);
            return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
          }
          return Array.from(document.querySelectorAll(root + ' .message-actions button')).map((el) => ({
            name: el.getAttribute('aria-label'),
            ratio: ratio(el),
          }));
        }""",
        root,
    )
    for item in ratios:
        assert item["ratio"] >= 4.5, item


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_user_message_actions(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    _SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid)
        try:
            if lang == "ar":
                assert page.locator("html").get_attribute("dir") == "rtl"
            for theme in _THEMES:
                _theme(page, theme)
                _assert_buttons(page, ".message-user", lang, _USER_BUTTONS)
                page.locator(".message-user").first.screenshot(
                    path=str(_SHOTS / f"{lang}-user-{theme}.png")
                )
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_answer_message_actions(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    _SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid)
        try:
            for theme in _THEMES:
                _theme(page, theme)
                _assert_buttons(page, ".message-assistant", lang, _ANSWER_BUTTONS)
                page.locator(".message-assistant").first.screenshot(
                    path=str(_SHOTS / f"{lang}-answer-{theme}.png")
                )
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_reaction_pair_survives_a_reload(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid)
        try:
            up = page.locator(".message-assistant [data-reaction='up']")
            down = page.locator(".message-assistant [data-reaction='down']")
            assert up.get_attribute("aria-pressed") == "false"
            assert down.get_attribute("aria-pressed") == "false"
            up.click()
            assert up.get_attribute("aria-pressed") == "true"
            assert "is-on" in (up.get_attribute("class") or "")
            assert down.get_attribute("aria-pressed") == "false"
            assert "is-on" not in (down.get_attribute("class") or "")
            page.reload(wait_until="domcontentloaded")
            page.locator(".message-assistant [data-reaction='up']").wait_for(state="visible", timeout=20000)
            _hide_wall(page)
            up = page.locator(".message-assistant [data-reaction='up']")
            down = page.locator(".message-assistant [data-reaction='down']")
            assert up.get_attribute("aria-pressed") == "true"
            assert "is-on" in (up.get_attribute("class") or "")
            assert down.get_attribute("aria-pressed") == "false"
            down.click()
            assert down.get_attribute("aria-pressed") == "true"
            assert up.get_attribute("aria-pressed") == "false"
            page.reload(wait_until="domcontentloaded")
            page.locator(".message-assistant [data-reaction='down']").wait_for(state="visible", timeout=20000)
            _hide_wall(page)
            up = page.locator(".message-assistant [data-reaction='up']")
            down = page.locator(".message-assistant [data-reaction='down']")
            assert down.get_attribute("aria-pressed") == "true"
            assert "is-on" in (down.get_attribute("class") or "")
            assert up.get_attribute("aria-pressed") == "false"
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_copy_shows_a_check(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    word = _NAMES[lang]["copied"]
    back = _NAMES[lang]["copy"]
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid)
        try:
            for root in (".message-assistant", ".message-user"):
                btn = page.locator(f"{root} [data-action='copy']")
                btn.click()
                page.wait_for_function(
                    """([root, word]) => {
                      const el = document.querySelector(root + " [data-action='copy']");
                      const icon = el && el.querySelector('[data-icon]');
                      return !!el && el.getAttribute('aria-label') === word
                        && !!icon && icon.getAttribute('data-icon') === 'check';
                    }""",
                    arg=[root, word],
                    timeout=5000,
                )
                page.wait_for_function(
                    """([root, word]) => {
                      const el = document.querySelector(root + " [data-action='copy']");
                      return !!el && el.getAttribute('aria-label') === word
                        && el.querySelector('[data-icon]').getAttribute('data-icon') === 'copy';
                    }""",
                    arg=[root, back],
                    timeout=4000,
                )
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_read_aloud_fills_while_speaking(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid)
        held: list = []
        try:
            page.route("**/api/voice/tts", lambda route: held.append(route))
            speak = page.locator(".message-assistant .speak-action")
            speak.click()
            page.wait_for_function(
                """(word) => {
                  const el = document.querySelector('.speak-action');
                  return !!el && el.classList.contains('is-speaking') && el.classList.contains('is-on')
                    && el.getAttribute('aria-label') === word;
                }""",
                arg=_NAMES[lang]["stop"],
                timeout=5000,
            )
            anim = page.evaluate(
                "() => getComputedStyle(document.querySelector('.speak-action .msg-wave')).animationName"
            )
            assert anim == "kazma-speak-wave", anim
            page.emulate_media(reduced_motion="reduce")
            stopped = page.evaluate(
                "() => getComputedStyle(document.querySelector('.speak-action .msg-wave')).animationName"
            )
            assert stopped == "none", stopped
            speak.click()
            page.wait_for_function(
                """(word) => {
                  const el = document.querySelector('.speak-action');
                  return !!el && !el.classList.contains('is-speaking') && !el.classList.contains('is-on')
                    && el.getAttribute('aria-label') === word;
                }""",
                arg=_NAMES[lang]["speak"],
                timeout=5000,
            )
        finally:
            for route in held:
                try:
                    route.abort()
                except Exception:
                    pass
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_phone_keeps_the_finger_sized_buttons(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, sid, phone=True)
        try:
            sizes = page.evaluate(
                "() => [...document.querySelectorAll('.message-actions .msg-action')]"
                ".map((b) => { const r = b.getBoundingClientRect(); return [r.width, r.height]; })"
            )
            page.locator(".message-assistant").first.screenshot(path=str(_SHOTS / f"{lang}-phone.png"))
        finally:
            browser.close()
    assert sizes, "no message buttons on the phone"
    assert all(w >= 44 and h >= 44 for w, h in sizes), sizes


# The code block's copy button and its wrapped text (2026-12-18), English and
# Arabic: each path of the one copy helper, the old call's control, and no
# sideways scroll at desktop and phone widths. Its cases are in their own
# module, run here with this file's browser job and its harness.
from tests.e2e._copy_browser_cases import (  # noqa: E402,F401
    test_a_refused_clipboard_still_copies,
    test_both_refused_shows_the_text_selected,
    test_control_the_old_direct_call_does_not_copy,
    test_the_code_block_copies_its_exact_text,
    test_the_whole_code_is_in_view_without_a_sideways_scroll,
)
