"""The side menu each person arranges, in a real browser, in English and
Arabic (the owner's request of 2026-11-19).

Reached by the sidebar (soft navigation runs the page scripts again), the
person opens Arrange menu and, with the controls a keyboard reaches and with
drag and drop: names a group, moves the IDE up and into another group,
drags Memory above Chat, hides Time Travel. Saved, the page is reloaded and
the menu is as they left it: the name, the order, the item hidden (drawn
with ``hidden``, shown again in Edit mode). Settings offers no hide. Cancel
puts back what was changed; Reset brings the default back, kept over a
reload. On a phone width the Edit controls fit the drawer.

Negative control: the first look at the page is the default menu (the IDE
under Agents & tools, Time Travel shown, Council under Work: its feature is
on for the owner), so the checks after the reload are the saved layout's,
not the page's own.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402


def _t(key: str, lang: str, **kw: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **kw)


def _soft_nav(pg, href: str) -> None:
    """Follow a sidebar link the way a person does: a click nav.js handles."""
    pg.evaluate(
        "(href) => document.querySelector('.sidebar .nav-links a[href=\"' + href + '\"]').click()", href)
    pg.wait_for_function("(p) => location.pathname === p", arg=href, timeout=20000)


#: Work as the catalog draws it for the owner (``nav_menu.ITEMS``; Council
#: is shown where its feature is on, ``tests/test_nav_menu.py``).
_WORK = ["chat", "workspace", "council"]


def _items(pg, group: str) -> list[str]:
    return pg.evaluate(
        "(g) => Array.from(document.querySelectorAll('[data-nav-group=\"' + g + '\"] [data-nav-item]'))"
        ".map((el) => el.dataset.navItem)", group)


def _title(pg, group: str) -> str:
    # Its text, not as drawn: the heading's style upper-cases English.
    return (pg.locator(f'[data-nav-group="{group}"] [data-nav-group-title]').text_content() or "").strip()


def _wait_ready(pg) -> None:
    pg.wait_for_function(
        "() => { const el = document.querySelector('.sidebar'); return el && el._x_dataStack; }",
        timeout=20000)


def _arrange(pg) -> None:
    pg.locator("[data-nav-arrange]").click()
    pg.locator('[data-nav-group="work"] [data-nav-group-name]').wait_for(state="visible", timeout=10000)


def _saved(pg) -> None:
    with pg.expect_response(lambda r: "/api/nav-menu" in r.url and r.request.method == "PUT") as answer:
        pg.locator("[data-nav-save]").click()
    assert answer.value.status == 200, answer.value.text()
    pg.locator("[data-nav-arrange]").wait_for(state="visible", timeout=10000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_person_arranges_the_menu_and_it_is_kept(lang):
    from playwright.sync_api import sync_playwright

    name = "My tools" if lang == "en" else "أدواتي"
    ide = _t("nav.ide", lang)
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            _wait_ready(pg)
            _soft_nav(pg, "/dashboard")
            _wait_ready(pg)
            assert pg.evaluate("() => document.documentElement.dir") == ("rtl" if lang == "ar" else "ltr")

            # The default menu (the control): the IDE under Agents & tools.
            assert _items(pg, "work") == _WORK
            assert _items(pg, "agents")[-1] == "ide"
            assert pg.locator('[data-nav-item="replay"]').is_visible()
            # Outside Edit mode a link drags as the browser drags it (to a
            # new tab, the bookmarks bar): the menu does not stop it.
            assert pg.evaluate(
                "() => { const ev = new DragEvent('dragstart', {bubbles: true, cancelable: true});"
                " document.querySelector('[data-nav-item=\"memory\"] .nav-link').dispatchEvent(ev);"
                " return ev.defaultPrevented; }") is False

            _arrange(pg)
            # Every control has its name, in the page's language.
            assert pg.get_by_role("button", name=_t("nav.move_up", lang, item=ide)).count() == 1
            assert pg.get_by_role("combobox", name=_t("nav.move_to_group", lang, item=ide)).count() == 1
            settings = _t("nav.settings", lang)
            assert pg.get_by_role("button", name=_t("nav.hide_item", lang, item=settings)).count() == 0

            pg.locator('[data-nav-group="work"] [data-nav-group-name]').fill(name)
            # The keyboard's way: up, then into Work.
            pg.get_by_role("button", name=_t("nav.move_up", lang, item=ide)).click()
            assert _items(pg, "agents")[-2:] == ["ide", "mcp"]
            pg.get_by_role("combobox", name=_t("nav.move_to_group", lang, item=ide)).select_option("work")
            assert _items(pg, "work") == [*_WORK, "ide"]
            # Drag and drop, by the handle: Memory above Chat.
            pg.locator('[data-nav-item="memory"] .nav-drag-handle').drag_to(
                pg.locator('[data-nav-item="chat"] .nav-link'), target_position={"x": 20, "y": 4})
            assert _items(pg, "work")[:2] == ["memory", "chat"], _items(pg, "work")
            replay = _t("nav.replay", lang)
            pg.get_by_role("button", name=_t("nav.hide_item", lang, item=replay)).click()
            assert pg.get_by_role("button", name=_t("nav.hide_item", lang, item=replay)).get_attribute(
                "aria-pressed") == "true"
            _saved(pg)
            assert _title(pg, "work") == name
            pg.locator('[data-nav-item="replay"]').wait_for(state="hidden", timeout=10000)  # hidden on the save

            # Kept over a reload.
            pg.reload(wait_until="domcontentloaded")
            _wait_ready(pg)
            assert _title(pg, "work") == name
            assert _items(pg, "work") == ["memory", *_WORK, "ide"]
            assert "ide" not in _items(pg, "agents") and "memory" not in _items(pg, "knowledge")
            assert pg.locator('[data-nav-item="replay"]').get_attribute("hidden") is not None
            assert not pg.locator('[data-nav-item="replay"]').is_visible()  # never shown

            # Edit mode shows the hidden item; Cancel puts back what changed.
            _arrange(pg)
            assert pg.locator('[data-nav-item="replay"]').is_visible()
            pg.get_by_role("button", name=_t("nav.hide_item", lang, item=_t("nav.chat", lang))).click()
            pg.locator("[data-nav-cancel]").click()
            assert pg.locator('[data-nav-item="chat"]').is_visible()
            pg.locator('[data-nav-item="replay"]').wait_for(state="hidden", timeout=10000)  # hidden again on Cancel

            # Reset: the default, kept over a reload.
            _arrange(pg)
            with pg.expect_response(lambda r: "/api/nav-menu" in r.url) as answer:
                pg.locator("[data-nav-reset]").click()
            assert answer.value.status == 200
            pg.locator("[data-nav-arrange]").wait_for(state="visible", timeout=10000)
            assert _items(pg, "work") == _WORK
            pg.reload(wait_until="domcontentloaded")
            _wait_ready(pg)
            assert _items(pg, "work") == _WORK
            assert _items(pg, "agents")[-1] == "ide"
            assert _title(pg, "work") == _t("nav.primary", lang)
            assert pg.locator('[data-nav-item="replay"]').is_visible()
            assert errors == [], errors
        finally:
            browser.close()


def test_on_a_phone_the_edit_controls_fit_the_drawer():
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 375, "height": 812})
            context.add_cookies([{"name": "kazma-lang", "value": "ar", "url": h.base}])
            pg = context.new_page()
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            _wait_ready(pg)
            pg.locator(".hamburger-btn").click()
            pg.wait_for_timeout(400)
            _arrange(pg)
            pg.wait_for_timeout(300)
            overflow = pg.evaluate(
                "() => { const side = document.querySelector('.sidebar').getBoundingClientRect();"
                " return Array.from(document.querySelectorAll('.nav-item-tools')).filter((el) => {"
                " const r = el.getBoundingClientRect(); return r.width && (r.left < side.left - 1"
                " || r.right > side.right + 1); }).length; }")
            assert overflow == 0, f"{overflow} rows of Edit controls leave the drawer"
        finally:
            browser.close()
