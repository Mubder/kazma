"""Shared navigation on 14 Dec. One destination per action on every screen.

The new toolbar supersedes the former pinned language/theme/report layout.
Keep the checks for keyboard order, access to each action, the outer bell,
menu clipping, disabled controls and duplicate actions in both directions.
"""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402
from tests.e2e.test_two_tabs_two_spaces import _soft_nav, _two_spaces  # noqa: E402

_COMMON = ("#space-switcher", ".user-menu-btn", ".header-search", ".header-new-chat", "#notifications-bell")
_HIT = """el => {
    const r = el.getBoundingClientRect();
    return !el.disabled && !el.closest('[inert]') && (el.tabIndex >= 0 || el.matches('[role^="menuitem"]')) &&
        (innerWidth > 820 || (r.width >= 44 && r.height >= 44)) &&
        r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth &&
        el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
}"""


def _one(pg, selector):
    return pg.locator(selector).count() == 1 and pg.locator(selector).evaluate(_HIT)


def _check_action(pg, selector):
    """Detect a misplaced, inaccessible or duplicated action, including a hidden copy."""
    control = pg.locator(selector)
    control.wait_for(state="visible")
    assert _one(pg, selector), selector
    control.evaluate("""el => {
        const copy = el.cloneNode(false);
        copy.hidden = true;
        copy.dataset.plant = 'duplicate';
        el.after(copy);
    }""")
    assert not _one(pg, selector)
    pg.locator('[data-plant="duplicate"]').evaluate("el => el.remove()")
    control.evaluate("el => el.disabled = true")
    assert not _one(pg, selector)
    control.evaluate("el => el.disabled = false")


def _menu(pg, trigger, selector):
    from playwright.sync_api import expect

    opener = pg.locator(trigger)
    opener.focus()
    pg.keyboard.press("Enter")
    menu = pg.locator(selector)
    menu.wait_for(state="visible")
    assert menu.get_attribute("role") == "menu"
    # A menu opened from the sidebar lines up with its control, edge to edge,
    # and stays inside the column (it was a fixed 304 px past the edge).
    fit = menu.evaluate("""(m, opener) => {
        const b = document.querySelector(opener).getBoundingClientRect(), r = m.getBoundingClientRect(),
              side = document.querySelector('.sidebar').getBoundingClientRect();
        return {left: r.left - b.left, right: r.right - b.right,
                inside: r.left >= side.left - .5 && r.right <= side.right + .5};
    }""", trigger)
    assert abs(fit["left"]) <= 1 and abs(fit["right"]) <= 1 and fit["inside"], (selector, fit)
    items = menu.locator('[role="menuitem"], [role="menuitemradio"]')
    expect(items.first).to_be_focused()
    pg.keyboard.press("ArrowDown")
    expect(items.nth(1)).to_be_focused()
    pg.keyboard.press("ArrowUp")
    expect(items.first).to_be_focused()
    pg.keyboard.press("End")
    expect(items.last).to_be_focused()
    pg.keyboard.press("Home")
    expect(items.first).to_be_focused()
    pg.keyboard.press("Escape")
    menu.wait_for(state="hidden")
    expect(opener).to_be_focused()


def _settle(pg):
    pg.wait_for_function("""() => document.getAnimations().every(a =>
        !(a instanceof CSSTransition) || a.playState !== 'running')""")


def _check_page(pg, phone, lang, chat):
    from playwright.sync_api import expect

    controls = [".hamburger-btn" if phone else ".header-collapse"]
    if chat:
        controls.append("#chat-details-trigger")
    controls.extend(_COMMON[2:])
    pg.locator(controls[0]).wait_for()
    _settle(pg)
    assert pg.locator(".page-header").evaluate("""(h, selectors) => {
        const controls = [...h.querySelectorAll('button, a, input, select, [tabindex]')]
            .filter(el => !el.closest('.notif-dropdown') && el.getClientRects().length);
        return controls.length === selectors.length && controls.every((el,i)=>el.matches(selectors[i]));
    }""", controls)
    for selector in controls:
        _check_action(pg, selector)
    xs = [pg.locator(sel).bounding_box()["x"] for sel in controls]
    assert xs == sorted(xs, reverse=lang == "ar")
    pg.locator(controls[0]).focus()
    for sel in controls[1:]:
        pg.keyboard.press("Tab")
        expect(pg.locator(sel)).to_be_focused()
    assert pg.locator("#notifications-bell").evaluate("""el => {
        const box = el.getBoundingClientRect(), edge = el.closest('.page-header').getBoundingClientRect();
        return (document.dir === 'rtl' ? box.left - edge.left : edge.right - box.right)
            <= (innerWidth <= 820 ? 8 : 32);
    }""")
    assert pg.locator("#install-default-model, .sidebar-model-dropdown").count() == 0
    expect(pg.locator("#model-picker-btn")).to_have_count(int(chat))
    if chat:
        _check_action(pg, "#model-picker-btn")
        assert pg.locator("#chat-input-area #model-picker-btn").count() == 1
        pg.locator("#chat-details-trigger").click()
        pg.locator("#chat-details").wait_for()
        pg.keyboard.press("Escape")
        expect(pg.locator("#chat-details-trigger")).to_be_focused()
    pg.locator("#notifications-bell").click()
    pg.locator(".notif-dropdown").wait_for()
    assert pg.locator(".notif-dropdown").evaluate("""el => {
        const r=el.getBoundingClientRect(); return r.left>=0 && r.right<=innerWidth+.5;
    }""")
    pg.locator("#notifications-bell").click()
    if phone:
        pg.locator(".hamburger-btn").focus()
        pg.keyboard.press("Enter")
        pg.locator(".sidebar.mobile-open").wait_for()
        expect(pg.locator(".sidebar-toggle")).to_be_focused()
        _settle(pg)
    for sel in _COMMON[:2]:
        _check_action(pg, sel)
        assert pg.locator(".sidebar " + sel).count() == 1
    _menu(pg, "#space-switcher", "#space-menu")
    _menu(pg, ".user-menu-btn", "#account-menu")
    pg.locator(".user-menu-btn").click()
    menu = pg.locator("#account-menu")
    expect(menu.locator('[role="menuitemradio"]')).to_have_count(5)
    expect(menu.locator('[aria-checked="true"]')).to_have_count(2)
    for sel in ('[data-language="ar"]', '[data-language="en"]', '[data-theme-choice="light"]',
                '[data-theme-choice="dark"]', '[data-theme-choice="auto"]', '#report-problem'):
        pg.locator(sel).scroll_into_view_if_needed()
        _check_action(pg, sel)
    pg.keyboard.press("Escape")
    if phone:
        pg.keyboard.press("Escape")
        expect(pg.locator(".hamburger-btn")).to_be_focused()
        _settle(pg)


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [375, 390, 1280])
def test_single_shell_actions(lang, width):
    from kazma_core.spaces import scope
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        _two_spaces()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": width, "height": 844})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            pg.goto(h.base + "/chat?space=default")
            pg.wait_for_function("() => !!window.kazmaSpace")
            for route in ("/memory", "/settings", "/chat"):
                _soft_nav(pg, route)
                pg.locator(".page-header").wait_for()
                if route == "/chat":
                    pg.locator("#chat-input").wait_for()
                    pg.evaluate("document.querySelector('#setup-wall')?.remove()")
                _check_page(pg, width <= 820, lang, route == "/chat")
        finally:
            browser.close()
            scope.set_enforced(False)


_FIRST_PAINT = """chat => {
    const count = selector => document.querySelectorAll(selector).length;
    const controls = [
        ['.chat-sidebar', '.sidebar .session-slot .chat-sidebar'],
        ['#session-list', '.sidebar .chat-sidebar #session-list'],
        ['#model-picker-btn', '#chat-drop-zone #model-picker-btn'],
        ['#chat-effort', '#chat-model-sheet .chat-effort-slot #chat-effort'],
        ['#read-only-switch', '#chat-add-sheet .chat-mode-options #read-only-switch'],
    ];
    return controls.every(([all, final]) => count(all) === +chat && count(final) === +chat)
        && !count('.drawer-tools, .drawer-space, .composer-dock-top, .header-left .chat-model-bar')
        && count('.sidebar #space-switcher') === 1 && count('.sidebar .user-menu-btn') === 1
        && ![...document.querySelectorAll('.chat-sidebar')].some(el => el.getClientRects().length)
        && (!chat || document.querySelector('#model-picker-btn').getClientRects().length > 0);
}"""


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [390, 1280])
def test_first_paint_has_final_owners(lang, width):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(java_script_enabled=False, viewport={"width": width, "height": 844})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            for route in ("/chat", "/settings", "/memory"):
                assert pg.goto(h.base + route).ok
                assert pg.evaluate(_FIRST_PAINT, route == "/chat"), route
                pg.evaluate("""() => {
                    const old = document.createElement('aside');
                    old.className = 'chat-sidebar';
                    document.querySelector('.main-content').prepend(old);
                }""")
                assert not pg.evaluate(_FIRST_PAINT, route == "/chat")
        finally:
            browser.close()
