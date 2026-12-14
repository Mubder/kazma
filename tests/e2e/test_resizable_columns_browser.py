"""Columns resize in the browser, in English and Arabic (2026-12-04).

The owner asked for every column to be resizable. One module does it for
every page (``static/js/modules/resizable_columns.js``); here a real browser
reaches pages by the sidebar (soft navigation brings the handle in a swap)
and, in both languages:

- drags the Documents list column: it follows the pointer the way the
  layout reads (in Arabic the list is on the right, so dragging left widens
  it), and a reload keeps the width, applied before the page's scripts run;
- moves it with the keyboard (Right moves the handle right on screen), with
  its aria values following, and Home/End go to the range's ends;
- double-clicks to reset it to the layout's own width;
- at a phone's width hides the handle and stacks the columns, with a stored
  width present;
- drags the IDE's AI chat column, which sits at the END of its row;
- drags the side menu (the page beside it follows; folded, the menu has no
  handle and its icon width), the chat page's session list, Settings'
  section list and Settings -> Providers' list, each named in its language;
- at a phone's width the menu and session drawers keep their own widths
  with stored widths present;
- drags the side menu, the chat list and Settings' list three times in a
  row, before and after a reload, each taking and holding still (no width
  change, no style write while held), and Settings' list fills its column
  with its handle exactly its edge (2026-12-05).

The control: the same drag with the module's RTL flip removed widens the
wrong way in Arabic (so the Arabic check can fail).
Unit tests: ``tests/js/test_resizable_columns.js``; the layouts are held by
``tests/test_resizable_columns_gate.py``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

DOCS = '.col-resizer[data-col="documents-list"]'
DOCS_PANEL = '[data-col-panel="documents-list"]'
NAMES = {"en": "Document list width", "ar": "عرض قائمة المستندات"}
MODULE_PATH = "**/static/js/modules/resizable_columns.js*"


def _soft_nav(pg, href: str) -> None:
    pg.evaluate(
        "(href) => document.querySelector('.sidebar .nav-links a[href=\"' + href + '\"]').click()", href)
    pg.wait_for_function("(p) => location.pathname === p", arg=href, timeout=20000)


def _width(pg, sel: str) -> float:
    return pg.evaluate("(s) => document.querySelector(s).getBoundingClientRect().width", sel)


def _drag(pg, sel: str, dx: float) -> None:
    box = pg.locator(sel).bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + min(box["height"] / 2, 200)
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + dx / 2, y, steps=4)
    pg.mouse.move(x + dx, y, steps=4)
    pg.mouse.up()


def _open(p, h, lang: str, *, viewport=None, route_module=None):
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport=viewport or {"width": 1400, "height": 900})
    ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
    if route_module:
        ctx.route(MODULE_PATH, route_module)
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
    pg.wait_for_function("() => !!window.Alpine && !!window.KazmaColumns", timeout=30000)
    return browser, pg, errors


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_column_drags_keeps_its_width_and_resets(lang: str) -> None:
    from playwright.sync_api import sync_playwright

    rtl = lang == "ar"
    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang)
        try:
            _soft_nav(pg, "/documents")
            handle = pg.locator(DOCS)
            handle.wait_for(state="visible", timeout=20000)
            assert handle.get_attribute("role") == "separator"
            assert handle.get_attribute("aria-orientation") == "vertical"
            assert handle.get_attribute("aria-label") == NAMES[lang]
            pg.wait_for_function("(s) => !!document.querySelector(s).getAttribute('aria-valuenow')",
                                 arg=DOCS, timeout=10000)

            # The layout reads its own way: in Arabic the list is on the right.
            side = pg.evaluate(
                "([h, c]) => document.querySelector(c).getBoundingClientRect().left"
                " > document.querySelector(h).getBoundingClientRect().left", [DOCS, DOCS_PANEL])
            assert side is rtl, f"the list sits on the {'right' if side else 'left'}"

            start = _width(pg, DOCS_PANEL)
            # Away from the list widens it: right in English, left in Arabic.
            _drag(pg, DOCS, -90 if rtl else 90)
            dragged = _width(pg, DOCS_PANEL)
            assert abs(dragged - (start + 90)) <= 4, (start, dragged)
            stored = pg.evaluate("() => localStorage.getItem('kazma.col.documents-list')")
            assert stored == str(round(dragged)), (stored, dragged)
            assert pg.locator(DOCS).get_attribute("aria-valuenow") == stored

            # A reload keeps it, written before the page's own scripts ran.
            pg.reload(wait_until="domcontentloaded")
            early = pg.evaluate(
                "() => (document.getElementById('kazma-column-widths') || {}).textContent || ''")
            assert f"--col-documents-list:{stored}px" in early, early
            pg.locator(DOCS).wait_for(state="visible", timeout=20000)
            assert abs(_width(pg, DOCS_PANEL) - dragged) <= 1

            # The keyboard: Right moves the handle right on screen.
            pg.locator(DOCS).focus()
            pg.keyboard.press("ArrowRight")
            moved = _width(pg, DOCS_PANEL)
            expect = dragged - 16 if rtl else dragged + 16
            assert abs(moved - expect) <= 1, (dragged, moved)
            assert pg.locator(DOCS).get_attribute("aria-valuenow") == str(round(moved))
            pg.keyboard.press("Home")
            assert pg.locator(DOCS).get_attribute("aria-valuenow") == pg.locator(DOCS).get_attribute("aria-valuemin")
            assert abs(_width(pg, DOCS_PANEL) - int(pg.locator(DOCS).get_attribute("aria-valuemin"))) <= 1
            pg.keyboard.press("End")
            assert pg.locator(DOCS).get_attribute("aria-valuenow") == pg.locator(DOCS).get_attribute("aria-valuemax")

            # A double click puts the layout's own width back and forgets it.
            pg.locator(DOCS).dblclick()
            assert abs(_width(pg, DOCS_PANEL) - start) <= 1, (start, _width(pg, DOCS_PANEL))
            assert pg.evaluate("() => localStorage.getItem('kazma.col.documents-list')") is None
            assert errors == [], errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_phone_hides_the_handles_and_stacks(lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 390, "height": 844})
        try:
            pg.evaluate("() => localStorage.setItem('kazma.col.documents-list', '600')")
            pg.goto(f"{h.base}/documents", wait_until="domcontentloaded")
            pg.locator(DOCS_PANEL).wait_for(state="visible", timeout=20000)
            assert not pg.locator(DOCS).is_visible()  # never shown
            grid = pg.evaluate(
                "(c) => document.querySelector(c).parentElement.getBoundingClientRect().width", DOCS_PANEL)
            # Stacked: the list takes the row, not the stored 600px.
            assert abs(_width(pg, DOCS_PANEL) - grid) <= 1, (_width(pg, DOCS_PANEL), grid)
            assert errors == [], errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_ide_chat_column_drags_from_its_end(lang: str) -> None:
    """The AI chat sits at the end of its row: towards it narrows it."""
    from playwright.sync_api import sync_playwright

    rtl = lang == "ar"
    chat = '.col-resizer[data-col="ide-chat"]'
    panel = '[data-col-panel="ide-chat"]'
    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 1600, "height": 900})
        try:
            _soft_nav(pg, "/ide")
            pg.locator(chat).wait_for(state="visible", timeout=20000)
            start = _width(pg, panel)
            # Away from the chat (towards the editor) widens it.
            _drag(pg, chat, 60 if rtl else -60)
            assert abs(_width(pg, panel) - (start + 60)) <= 4, (start, _width(pg, panel))
            assert errors == [], errors
        finally:
            browser.close()


def test_control_without_the_rtl_flip_arabic_drags_the_wrong_way() -> None:
    """The module with its RTL flip removed narrows the Arabic list on the same drag."""
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    src = (Path(__file__).resolve().parents[2] / "kazma-ui" / "kazma_ui" / "static" / "js"
           / "modules" / "resizable_columns.js").read_text(encoding="utf-8")
    broken = src.replace("var sign = dir === 'rtl' ? -1 : 1;", "var sign = 1;")
    assert broken != src

    def serve(route):
        route.fulfill(status=200, content_type="application/javascript", body=broken)

    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, _errors = _open(p, h, "ar", route_module=serve)
        try:
            _soft_nav(pg, "/documents")
            pg.locator(DOCS).wait_for(state="visible", timeout=20000)
            start = _width(pg, DOCS_PANEL)
            _drag(pg, DOCS, -90)
            assert _width(pg, DOCS_PANEL) < start, "control: the broken module still widened it"
        finally:
            browser.close()


SHELL_NAMES = {
    "shell-sidebar": {"en": "Side menu width", "ar": "\u0639\u0631\u0636 \u0627\u0644\u0642\u0627\u0626\u0645\u0629 \u0627\u0644\u062c\u0627\u0646\u0628\u064a\u0629"},
    "settings-nav": {"en": "Settings list width", "ar": "\u0639\u0631\u0636 \u0642\u0627\u0626\u0645\u0629 \u0627\u0644\u0625\u0639\u062f\u0627\u062f\u0627\u062a"},
    "settings-providers": {"en": "Provider list width", "ar": "\u0639\u0631\u0636 \u0642\u0627\u0626\u0645\u0629 \u0627\u0644\u0645\u0632\u0648\u0651\u062f\u064a\u0646"},
}


def _handle(cid: str) -> str:
    return f'.col-resizer[data-col="{cid}"]'


def _panel(cid: str) -> str:
    return f'[data-col-panel="{cid}"]'


def _drag_widens(pg, cid: str, rtl: bool, by: int = 70) -> tuple[float, float]:
    """Drag a start-side column's handle away from it; its width before and after."""
    pg.locator(_handle(cid)).wait_for(state="visible", timeout=20000)
    pg.wait_for_function("(s) => !!document.querySelector(s).getAttribute('aria-valuenow')",
                         arg=_handle(cid), timeout=10000)
    start = _width(pg, _panel(cid))
    _drag(pg, _handle(cid), -by if rtl else by)
    after = _width(pg, _panel(cid))
    assert abs(after - (start + by)) <= 4, (cid, start, after)
    stored = pg.evaluate("(k) => localStorage.getItem(k)", f"kazma.col.{cid}")
    assert stored == str(round(after)), (cid, stored, after)
    return start, after


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_pages_and_chats_share_the_side_menus_width(lang: str) -> None:
    """The side menu is one column: Pages and Chats keep one width and one
    handle (Chats had a width of its own, so the column changed on every
    switch)."""
    from playwright.sync_api import sync_playwright

    rtl = lang == "ar"
    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 1500, "height": 900})
        try:
            # Reached by the sidebar: away and back to the chat.
            _soft_nav(pg, "/documents")
            _soft_nav(pg, "/chat")
            assert pg.locator(_handle("shell-sidebar")).get_attribute("aria-label") == SHELL_NAMES["shell-sidebar"][lang]
            assert pg.locator(_handle("shell-sidebar")).get_attribute("role") == "separator"
            assert pg.locator('[data-col="chat-sessions"], [data-col-panel="chat-sessions"]').count() == 0

            # The side menu: the page beside it moves with it.
            pg.locator(".shell-views button").first.click()
            _start, menu = _drag_widens(pg, "shell-sidebar", rtl, 80)
            edge = pg.evaluate(
                "(rtl) => { const r = document.querySelector('.main-content').getBoundingClientRect();"
                " return rtl ? innerWidth - r.right : r.left; }", rtl)
            assert abs(edge - menu) <= 2, (edge, menu)

            # Folded, the menu is icons only: no handle, its own width.
            pg.locator(".header-collapse").click()
            pg.wait_for_function("() => document.querySelector('.sidebar').classList.contains('collapsed')")
            pg.wait_for_function("() => document.querySelector('.sidebar').getBoundingClientRect().width < 100",
                                 timeout=5000)
            pg.locator(_handle("shell-sidebar")).wait_for(state="hidden", timeout=10000)  # leaves as it collapses
            pg.locator(".header-collapse").click()
            pg.wait_for_function("(w) => Math.abs(document.querySelector('.sidebar')"
                                 ".getBoundingClientRect().width - w) <= 1", arg=menu, timeout=5000)

            # Chats: the same column, the same width, the same handle.
            pg.locator(".shell-views button").last.click()
            pg.locator(".sidebar .chat-sidebar").wait_for(state="visible", timeout=20000)
            assert abs(_width(pg, ".sidebar") - menu) <= 1, (_width(pg, ".sidebar"), menu)
            _start, chats = _drag_widens(pg, "shell-sidebar", rtl, 70)
            pg.locator(".shell-views button").first.click()
            pg.wait_for_function("(w) => Math.abs(document.querySelector('.sidebar')"
                                 ".getBoundingClientRect().width - w) <= 1", arg=chats, timeout=5000)

            # A reload keeps it, in both views.
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("(w) => Math.abs(document.querySelector('.sidebar')"
                                 ".getBoundingClientRect().width - w) <= 1", arg=chats, timeout=20000)
            pg.locator(".shell-views button").last.click()
            pg.locator(".sidebar .chat-sidebar").wait_for(state="visible", timeout=20000)
            assert abs(_width(pg, ".sidebar") - chats) <= 1, (_width(pg, ".sidebar"), chats)
            pg.locator(".shell-views button").first.click()

            # Keys on the menu: Home is its minimum (the menu eases there).
            pg.locator(_handle("shell-sidebar")).focus()
            pg.keyboard.press("Home")
            assert pg.locator(_handle("shell-sidebar")).get_attribute("aria-valuenow") == "200"
            pg.wait_for_function("() => Math.abs(document.querySelector('.sidebar')"
                                 ".getBoundingClientRect().width - 200) <= 1", timeout=5000)
            assert errors == [], errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_settings_list_and_providers_resize(lang: str) -> None:
    from playwright.sync_api import sync_playwright

    rtl = lang == "ar"
    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 1700, "height": 900})
        try:
            _soft_nav(pg, "/settings")
            assert pg.locator(_handle("settings-nav")).get_attribute("aria-label") == SHELL_NAMES["settings-nav"][lang]
            _drag_widens(pg, "settings-nav", rtl, 60)

            pg.locator("#settings-tab-providers_connectors").click()
            pg.locator("#hub-subtab-providers").click()
            assert (pg.locator(_handle("settings-providers")).get_attribute("aria-label")
                    == SHELL_NAMES["settings-providers"][lang])
            _drag_widens(pg, "settings-providers", rtl, 60)
            # Double click: the layout's own width again.
            pg.locator(_handle("settings-providers")).dblclick()
            assert pg.evaluate("() => localStorage.getItem('kazma.col.settings-providers')") is None
            assert errors == [], errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_phone_keeps_the_drawers_own_widths(lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 390, "height": 844})
        try:
            pg.evaluate("() => { localStorage.setItem('kazma.col.shell-sidebar', '450');"
                        " localStorage.setItem('kazma.col.chat-sessions', '420'); }")
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaColumns", timeout=30000)
            # The stored widths stay (they are the desktop's); the drawers ignore them.
            assert pg.evaluate("() => localStorage.getItem('kazma.col.shell-sidebar')") == "450"
            assert pg.evaluate("() => localStorage.getItem('kazma.col.chat-sessions')") == "420"  # an old key
            stored = (_width(pg, ".sidebar"), _width(pg, ".chat-sidebar"))
            assert not pg.locator(_handle("shell-sidebar")).is_visible()  # never shown
            # The drawers' own widths: the same page with nothing stored.
            pg.evaluate("() => localStorage.clear()")
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaColumns", timeout=30000)
            own = (_width(pg, ".sidebar"), _width(pg, ".chat-sidebar"))
            assert all(abs(x - y) <= 1 for x, y in zip(stored, own)), (stored, own)
            assert own[0] < 450 and own[1] < 420, own
            assert errors == [], errors
        finally:
            browser.close()


# ---- a later drag takes, and settles (the owner, 2026-12-05) -----------------
# "resizing the main side menu and the sub menu and chat sessions all worked
# for first time but then all stopped responding with a shaking effect". A
# drag resizes its layout's box; the box's observer asked for a fit, and the
# fit put the last drag's stored width back every frame. Here each column is
# dragged three times in a row, held still mid-drag (its width must not
# move and the width style must not be rewritten), before and after a
# reload with stored widths.

_COUNT_WRITES = """() => { window.__colWrites = 0;
  const el = document.getElementById('kazma-column-widths');
  new MutationObserver(() => { window.__colWrites += 1; })
    .observe(el, {childList: true, characterData: true, subtree: true}); }"""

_HELD_WIDTHS = """(s) => new Promise((done) => { const out = []; let n = 0;
  const f = () => { out.push(Math.round(document.querySelector(s).getBoundingClientRect().width));
    if (++n < 12) requestAnimationFrame(f); else done(out); }; f(); })"""


def _drag_held(pg, cid: str, dx: float) -> tuple[list[int], int]:
    """Drag by dx, hold still a dozen frames: the widths seen and the style writes then."""
    box = pg.locator(_handle(cid)).bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + min(box["height"] / 2, 200)
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + dx, y, steps=6)
    pg.evaluate("() => { window.__colWrites = 0; }")
    held = pg.evaluate(_HELD_WIDTHS, _panel(cid))
    writes = pg.evaluate("() => window.__colWrites")
    pg.mouse.up()
    return held, writes


def _three_drags(pg, cid: str, rtl: bool, sign: int = 1) -> None:
    """Three drags (wider, wider, narrower; *sign* -1 mirrors them)."""
    pg.locator(_handle(cid)).wait_for(state="visible", timeout=20000)
    pg.evaluate(_COUNT_WRITES)
    for by in (40 * sign, 50 * sign, -30 * sign):
        start = _width(pg, _panel(cid))
        held, writes = _drag_held(pg, cid, -by if rtl else by)
        assert abs(held[0] - (start + by)) <= 4, (cid, by, start, held)
        assert len(set(held)) == 1, f"{cid} shook while held: {held}"
        assert writes == 0, f"{cid}: the width style was rewritten {writes}x while held"
        stored = pg.evaluate("(k) => localStorage.getItem(k)", f"kazma.col.{cid}")
        assert stored == str(held[-1]), (cid, stored, held)


def _list_and_handle(pg) -> dict:
    return pg.evaluate("""() => {
      const n = document.querySelector('.settings-nav').getBoundingClientRect();
      const h = document.querySelector('.col-resizer[data-col="settings-nav"]').getBoundingClientRect();
      return {navTop: n.top, navBottom: n.bottom, handleTop: h.top, handleBottom: h.bottom, vh: innerHeight}; }""")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_later_drags_take_and_settle(lang: str) -> None:
    from playwright.sync_api import sync_playwright

    rtl = lang == "ar"
    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, errors = _open(p, h, lang, viewport={"width": 1700, "height": 900})
        try:
            _soft_nav(pg, "/documents")
            _soft_nav(pg, "/chat")
            # Pages widens, Chats narrows back: one width, so the drags add up
            # and stay inside the menu's range.
            for view in (0, 1):  # the one side-menu handle in each view
                pg.locator(".shell-views button").nth(view).click()
                _three_drags(pg, "shell-sidebar", rtl, 1 - 2 * view)
            # With the width stored, a reload, and three more in each view.
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaColumns", timeout=30000)
            for view in (0, 1):
                pg.locator(".shell-views button").nth(view).click()
                _three_drags(pg, "shell-sidebar", rtl, 1 - 2 * view)

            _soft_nav(pg, "/settings")
            _three_drags(pg, "settings-nav", rtl)
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaColumns", timeout=30000)
            _three_drags(pg, "settings-nav", rtl)

            # The list keeps its full height: it reaches the window's foot,
            # and its handle is exactly its edge, scrolled or not.
            box = _list_and_handle(pg)
            assert box["navBottom"] >= box["vh"] - 4, box
            assert abs(box["navTop"] - box["handleTop"]) <= 1 and abs(box["navBottom"] - box["handleBottom"]) <= 1, box
            pg.mouse.move(1200, 500)
            pg.mouse.wheel(0, 2000)
            pg.wait_for_timeout(300)
            box = _list_and_handle(pg)
            assert abs(box["navTop"] - box["handleTop"]) <= 1 and abs(box["navBottom"] - box["handleBottom"]) <= 1, box
            # A window taller than the list: the list still fills its column.
            pg.set_viewport_size({"width": 1700, "height": 1500})
            pg.mouse.wheel(0, -4000)
            pg.wait_for_timeout(300)
            box = _list_and_handle(pg)
            assert box["navBottom"] >= box["vh"] - 4, box
            assert abs(box["navBottom"] - box["handleBottom"]) <= 1, box
            assert errors == [], errors
        finally:
            browser.close()


def test_control_a_fit_mid_drag_undoes_a_later_drag() -> None:
    """The module with its drag guard removed: the second drag does not take."""
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    src = (Path(__file__).resolve().parents[2] / "kazma-ui" / "kazma_ui" / "static" / "js"
           / "modules" / "resizable_columns.js").read_text(encoding="utf-8")
    broken = src.replace("if (drag && drag.id === id) return;", "")
    assert broken != src

    def serve(route):
        route.fulfill(status=200, content_type="application/javascript", body=broken)

    with unified_turn_server() as h, sync_playwright() as p:
        browser, pg, _errors = _open(p, h, "en", viewport={"width": 1700, "height": 900}, route_module=serve)
        try:
            _soft_nav(pg, "/settings")
            pg.locator(_handle("settings-nav")).wait_for(state="visible", timeout=20000)
            _drag(pg, _handle("settings-nav"), 40)
            first = _width(pg, _panel("settings-nav"))
            held, _writes = _drag_held(pg, "settings-nav", 50)
            assert abs(held[-1] - (first + 50)) > 4, ("control: the broken module still took the drag", first, held)
        finally:
            browser.close()
