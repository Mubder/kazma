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
- drags the IDE's AI chat column, which sits at the END of its row.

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
            assert not pg.locator(DOCS).is_visible()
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
