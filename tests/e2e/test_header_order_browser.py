"""The header's order, in a real browser (the owner, 5 Dec 2026).

On phones through 820 px the owner approved the compact design over the
12 Dec version of the 5 Dec rule. Keep the bell pinned and put language,
theme and Report in the drawer footer. Check touch size, occlusion, focus
order and an unreachable example for each. The desktop contract remains.

On desktop what is always there is pinned at the header's outer edge, from the edge in:
the language, the theme, the bell, Report; then the account, then what
changes with the page and the space (the space chip, New private chat, New
chat). The outer edge is the right in English and the left in Arabic: the
row follows the page's direction, with no markup of its own per language.

Measured on the chat page reached by the sidebar, desktop and phone, in
English and Arabic: the positions; the bell's list opens wholly inside the
window; on a phone the four in their respective views are inside the window and not covered; the
keyboard reaches them in the order they are seen.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402
from tests.e2e.test_two_tabs_two_spaces import _soft_nav  # noqa: E402

PINNED = {  # from the outer edge inward
    "language": ".page-header .lang-toggle",
    "theme": ".page-header .theme-toggle:not(.lang-toggle)",
    "bell": "#notifications-bell",
    "report": "#report-problem",
}
INNER = {"account": ".page-header .user-menu-btn", "new_chat": ".page-header .header-new-chat"}

BOXES = """(sels) => Object.fromEntries(Object.entries(sels).map(([k, s]) => {
  const el = document.querySelector(s);
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return [k, {left: r.left, right: r.right, top: r.top, bottom: r.bottom,
              covered: !(hit && (hit === el || el.contains(hit)))}];
}))"""


def _reachable(pg, selector: str) -> bool:
    return pg.locator(selector).evaluate("""el => {
        const r = el.getBoundingClientRect();
        return !el.disabled && !el.closest('[inert]') && el.tabIndex >= 0 &&
            r.width >= 44 && r.height >= 44 && r.top >= 0 && r.left >= 0 &&
            r.bottom <= innerHeight && r.right <= innerWidth &&
            el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }""")


def _phone_order(pg, lang: str) -> None:
    bell = PINNED["bell"]
    top = [".hamburger-btn", ".chat-sessions-btn", ".header-new-chat", bell]
    footer = [".drawer-tools .lang-toggle", ".drawer-tools .theme-toggle:not(.lang-toggle)",
              ".drawer-tools #report-problem"]
    for controls in (top, footer):
        if controls is footer:
            pg.locator(top[0]).focus()
            pg.keyboard.press("Enter")
            pg.wait_for_function("""() => document.querySelector('.sidebar.mobile-open')?.getBoundingClientRect().left >= 0
                && document.querySelector('.sidebar').getBoundingClientRect().right <= innerWidth""")
            pg.wait_for_function("() => document.activeElement.matches('.sidebar-toggle')")
        else:
            pg.locator(top[0]).focus()
        for selector in controls:
            assert _reachable(pg, selector), selector
        centers = [pg.locator(sel).evaluate("el => el.getBoundingClientRect().x") for sel in controls]
        assert centers == sorted(centers, reverse=lang == "ar")
        if controls is top:
            assert pg.locator(bell).evaluate("""el => {
                const r = el.getBoundingClientRect();
                return (document.dir === 'rtl' ? r.left : innerWidth - r.right) <= 8;
            }""")
        order = []
        for _ in range(80):
            focused = pg.evaluate("(sels) => sels.find(s => document.activeElement.matches(s))", controls)
            if focused:
                order.append(focused)
                if focused == controls[-1]:
                    break
            pg.keyboard.press("Tab")
        assert order == controls
        for selector in (footer if controls is footer else [bell]):
            pg.locator(selector).evaluate("el => el.disabled = true")
            assert not _reachable(pg, selector)
            pg.locator(selector).evaluate("el => el.disabled = false")
    # Disabling a focused button moves focus to the document.
    pg.locator(footer[-1]).focus()
    pg.keyboard.press("Escape")
    pg.wait_for_function("() => document.activeElement.matches('.hamburger-btn')")
    pg.locator(bell).click()
    menu = pg.locator(".notif-dropdown")
    menu.wait_for(state="visible")
    r = menu.bounding_box()
    assert r["x"] >= 0 and r["x"] + r["width"] <= pg.viewport_size["width"] + 0.5


def _open_chat(pg, base: str) -> None:
    pg.goto(f"{base}/memory", wait_until="domcontentloaded")
    _soft_nav(pg, "/chat")
    pg.locator("#chat-input").wait_for(state="visible", timeout=30000)


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_pinned_four_stand_at_the_outer_edge(lang, size):
    from playwright.sync_api import sync_playwright

    viewport = {"width": 1280, "height": 860} if size == "desktop" else {"width": 375, "height": 812}
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport=viewport)
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            _open_chat(pg, h.base)
            if size == "phone":
                _phone_order(pg, lang)
                return
            boxes = pg.evaluate(BOXES, {**PINNED, **INNER})
            width = viewport["width"]
            for name in PINNED:
                b = boxes[name]
                assert 0 <= b["left"] and b["right"] <= width, (name, b)
                assert not b["covered"], (name, b)
            order = ["language", "theme", "bell", "report", "account", "new_chat"]
            same_row = [n for n in order if abs(boxes[n]["top"] - boxes["language"]["top"]) < 4]
            assert same_row[:4] == order[:4], boxes  # a phone may wrap the rest
            for outer, inner in zip(same_row, same_row[1:], strict=False):
                if lang == "en":
                    assert boxes[outer]["left"] > boxes[inner]["left"], (outer, inner, boxes)
                else:
                    assert boxes[outer]["right"] < boxes[inner]["right"], (outer, inner, boxes)
            # The language is at the very edge of the whole header row.
            edge = pg.evaluate(
                "(ar) => { const xs = [...document.querySelectorAll('.page-header .header-right > *')]"
                ".filter(e => e.offsetParent !== null).map(e => e.getBoundingClientRect());"
                " return ar ? Math.min(...xs.map(r => r.left)) : Math.max(...xs.map(r => r.right)); }",
                lang == "ar")
            lang_box = boxes["language"]
            assert (lang_box["left"] if lang == "ar" else lang_box["right"]) == pytest.approx(edge, abs=0.5)

            # The bell's list opens wholly inside the window.
            pg.locator("#notifications-bell").click()
            menu = pg.locator(".notif-dropdown")
            menu.wait_for(state="visible", timeout=10000)
            r = menu.bounding_box()
            assert r["x"] >= 0 and r["x"] + r["width"] <= width + 0.5, r
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_keyboard_follows_the_order_seen(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            _open_chat(pg, h.base)
            pg.locator(".page-header .header-new-chat").focus()
            names = {**{v: k for k, v in INNER.items()}, **{v: k for k, v in PINNED.items()}}
            seen: list[str] = []
            for _ in range(20):
                pg.keyboard.press("Tab")
                hit = pg.evaluate("(sels) => sels.find(s => document.activeElement === document.querySelector(s)) || ''",
                                  list(names))
                if hit:
                    seen.append(names[hit])
                if hit == PINNED["language"]:
                    break
            assert seen == ["account", "report", "bell", "theme", "language"], seen
        finally:
            browser.close()
