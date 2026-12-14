"""The brand follows the theme. The account avatar opens About Kazma.

Check both theme marks, the release, build and uptime, each navigation
link, keyboard order and pointer feedback, in English and Arabic.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

SHOTS = os.environ.get("KAZMA_TEST_SHOTS_DIR", "")


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _visible_marks(pg, selector: str) -> list[str]:
    return pg.evaluate(
        """(sel) => Array.from(document.querySelectorAll(sel))
            .filter(img => img.getClientRects().length > 0 && getComputedStyle(img).display !== 'none')
            .map(img => img.getAttribute('src'))""",
        selector,
    )


def _shot(pg, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_logo_build_card_and_hover(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            host = harness.base.split("//", 1)[1].split(":", 1)[0]
            context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
            context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"{harness.base}/memory", wait_until="domcontentloaded", timeout=30000)
            open_pages(pg)
            pg.locator("a.nav-link[href='/chat']").first.click(force=True)
            pg.wait_for_function("location.pathname === '/chat'", timeout=15000)

            for theme in ("dark", "light"):
                pg.evaluate("(t) => window.syncDocumentColorScheme(t)", theme)
                pg.wait_for_function("(t) => document.documentElement.dataset.theme === t", arg=theme)
                logo = _visible_marks(pg, ".sidebar-header img.logo-img")
                avatar = pg.locator(".user-menu-btn .user-avatar")
                welcome = _visible_marks(pg, "img.welcome-logo")
                suffix = "-dark-theme.png" if theme == "dark" else ".png"
                assert len(logo) == 1 and logo[0] == f"/static/img/kazma-logo{suffix}", (theme, logo)
                assert avatar.count() == 1 and avatar.is_visible()
                assert len(welcome) <= 1 and all(w.endswith(f"kazma-icon{suffix}") for w in welcome), welcome
                pg.wait_for_timeout(500)  # the colours' own transition
                _shot(pg, f"sidebar-{lang}-{theme}")
                toggle = pg.locator(".header-collapse")
                title = pg.locator(".sidebar-header .logo-text")
                title.wait_for()
                toggle.click()
                title.wait_for(state="hidden")
                pg.locator(".sidebar-header .logo-version").wait_for(state="hidden", timeout=10000)  # folds with the name
                folded = ".sidebar.collapsed .sidebar-header img.logo-img"
                pg.locator(f"{folded}:visible").wait_for()
                assert _visible_marks(pg, folded) == logo
                pg.wait_for_function("""() => {
                    const mark = [...document.querySelectorAll('.sidebar-header .logo-img')]
                        .find(el => el.getClientRects().length);
                    const r = mark.getBoundingClientRect();
                    return document.elementFromPoint(r.x+r.width/2, r.y+r.height/2)
                        ?.closest('a.logo') === mark.closest('a.logo');
                }""")
                _shot(pg, f"folded-{lang}-{theme}")
                # Control: hiding the logo as the earlier rail did must be detected.
                planted = pg.add_style_tag(content=".sidebar.collapsed .logo {display:none!important}")
                assert _visible_marks(pg, folded) != logo
                planted.evaluate("el => el.remove()")
                toggle.press("Enter")
                title.wait_for()
                assert _visible_marks(pg, ".sidebar-header img.logo-img") == logo

            # The release is always in view: beside the name, on its row, at its
            # end (left of it in Arabic), inside the sidebar.
            version = pg.locator(".sidebar-header .logo-version")
            assert version.is_visible()
            assert re.fullmatch(r"\d+\.\d+\.\d+\S*", version.inner_text().strip()), version.inner_text()
            assert re.search(r"[0-9a-f]{7,}", version.get_attribute("title") or ""), version.get_attribute("title")
            name_box = pg.locator(".sidebar-header .logo-text").bounding_box()
            tag_box = version.bounding_box()
            side_box = pg.locator("aside.sidebar").bounding_box()
            middle = lambda b: b["y"] + b["height"] / 2  # noqa: E731
            assert abs(middle(name_box) - middle(tag_box)) < name_box["height"] / 2, (name_box, tag_box)
            if lang == "ar":
                assert tag_box["x"] + tag_box["width"] <= name_box["x"] + 1, (name_box, tag_box)
            else:
                assert tag_box["x"] >= name_box["x"] + name_box["width"] - 1, (name_box, tag_box)
            assert side_box["x"] <= tag_box["x"] and tag_box["x"] + tag_box["width"] <= side_box["x"] + side_box["width"]

            # The card names the release and the build, and when it started.
            pg.locator(".user-menu-btn").click()
            pg.locator('[aria-controls="about-kazma"]').click()
            card = pg.locator("#sidebar-build")
            assert card.is_visible()
            ident = pg.locator("#sidebar-build .sidebar-build-id").inner_text()
            assert "·" in ident and len(ident.split()) >= 3, ident
            # The version and the hash are isolates: in Arabic a hash that
            # starts with a digit joined the word before it.
            isolates = pg.locator("#sidebar-build .sidebar-build-id bdi[dir='ltr']").all_inner_texts()
            assert len(isolates) == 2 and isolates[0][:1].isdigit(), isolates
            pg.wait_for_function(
                "() => (document.querySelector('#sidebar-build .sidebar-build-since') || {}).textContent")
            since = pg.locator("#sidebar-build .sidebar-build-since").inner_text().strip()
            assert since, "no 'up since' line"
            assert any(ch.isdigit() for ch in since), since
            pg.keyboard.press("Escape")
            # Not in the chat's session column any more.
            assert pg.locator("#chat-build-badge, .chat-build-badge").count() == 0

            # A hovered menu item gets a backdrop.
            pg.locator(".shell-views button").first.click()
            link = pg.locator("a.nav-link[href='/memory']").first
            before = link.evaluate("el => getComputedStyle(el).backgroundColor")
            link.hover()
            pg.wait_for_timeout(300)
            after = link.evaluate("el => getComputedStyle(el).backgroundColor")
            assert after not in ("rgba(0, 0, 0, 0)", "transparent"), after
            assert after != before, (before, after)
            _shot(pg, f"hover-{lang}")
            for width, height in [(1280, 800), (320, 568), (390, 844), (820, 960), (821, 900)]:
                pg.set_viewport_size({"width": width, "height": height})
                mobile = width <= 820
                pg.set_default_timeout(4500)
                open_pages(pg)
                finder = pg.locator(".page-finder input")
                finder.wait_for()
                _shot(pg, f"menu-{width}-{lang}")
                links = pg.locator(".nav-item:not([hidden]) .nav-link")
                names = links.locator(".nav-label").all_text_contents()
                assert names
                # Search filters rendered labels, never the saved visibility flags.
                before = pg.locator("[data-nav-item][hidden]").count()
                finder.fill("___missing_page___")
                assert not pg.locator(".nav-link:visible").count()
                pg.locator(".nav-no-match").wait_for(timeout=2500)
                assert pg.locator("[data-nav-item][hidden]").count() == before
                for name in names:
                    finder.fill(name)
                    assert links.get_by_text(name, exact=True).first.is_visible(), name
                finder.fill("")
                for group in pg.locator(".nav-group:not(.nav-group-empty)").all():
                    title = group.locator(".nav-group-toggle")
                    items = group.locator(".nav-group-items")
                    if group.get_attribute('data-nav-group') == 'settings' and group.locator('[data-nav-item="settings"]:only-child').count():
                        title.wait_for(state="hidden", timeout=2500)
                        assert items.is_visible()
                        continue
                    title.click()
                    items.wait_for(state="hidden", timeout=2500)
                    title.click()
                    items.wait_for(timeout=2500)
                assert links.count() == len(names)
                assert links.evaluate_all("""links => links.every(link => {
                    const rect = link.querySelector('.nav-icon svg')?.getBoundingClientRect();
                    return rect?.width > 0 && rect.height > 0;
                })""")
                pg.locator(".user-menu-btn").click()
                pg.locator('[aria-controls="about-kazma"]').click()
                card.wait_for()
                assert card.is_visible() and card.inner_text().strip()
                pg.keyboard.press("Escape")
                card.wait_for(state="hidden")
                assert pg.locator(".header-new-chat").count() == 1
                pg.locator(".shell-views button").last.click()
                pg.locator(".session-list").wait_for()
                if mobile:
                    assert pg.locator(".page-header .header-search").is_visible()
                    assert pg.locator(".page-header .header-new-chat").is_visible()
                    assert pg.locator(".header-search").count() == 1
                pg.locator(".nav-links").wait_for(state="hidden", timeout=2500)
                _shot(pg, f"sessions-{width}-{lang}")
                if mobile:
                    assert pg.locator("aside.mobile-open").count() == 1
                    pg.go_back()
                    pg.wait_for_function("() => document.activeElement.matches('.hamburger-btn')")
                else:
                    pg.locator(".shell-views button").first.click()
            assert not errors, errors
            context.close()
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("check", ["rail", "escape", "menu", "drawer"])
def test_sidebar_keyboard_and_navigation(harness, lang, check):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
            page = context.new_page()
            page.set_default_timeout(5000)
            page.goto(harness.base + "/memory", wait_until="domcontentloaded")
            open_pages(page)
            chats = page.locator(".shell-views button").last
            if check == "drawer":
                page.set_viewport_size({"width": 390, "height": 844})
                page.evaluate("window.kazmaBeforeNavigate = () => { window.refused = true; return false; }")
                open_pages(page)
                chats.click()
                page.wait_for_function("() => window.refused")
                page.evaluate("delete window.kazmaBeforeNavigate")
                open_pages(page)
                page.locator('a.nav-link[href="/chat"]').click()
                page.wait_for_function("location.pathname === '/chat'")
                page.wait_for_function("() => !!document.querySelector('.sidebar .chat-sidebar')")
                page.wait_for_function("() => document.querySelector('.sidebar').inert")
                open_pages(page)
                page.locator('a.nav-link[href="/memory"]').click()
                page.wait_for_function("location.pathname === '/memory'")
                open_pages(page)
                chats.click()
                page.locator(".sidebar.sessions-open .session-list").wait_for()
                return
            page.locator('a.nav-link[href="/chat"]').click()
            page.wait_for_function("location.pathname === '/chat'")
            open_pages(page)
            if check == "rail":
                page.locator(".header-collapse").click()
                page.locator(".rail-chats").wait_for()
                page.locator(".rail-chats").press("Enter")
                page.locator(".sidebar .session-list").wait_for()
                expect(chats).to_be_focused()
            elif check == "escape":
                toggle = page.locator(".user-menu-btn")
                for width in (1280, 390):
                    page.set_viewport_size({"width": width, "height": 844})
                    open_pages(page)
                    toggle.click()
                    select = page.locator("#account-menu [data-language=en]")
                    select.wait_for()
                    select.focus()
                    expect(select).to_be_focused()
                    page.keyboard.press("Escape")
                    select.wait_for(state="hidden", timeout=3000)
                    expect(toggle).to_be_focused()
            else:
                for width in (1280, 390):
                    page.set_viewport_size({"width": width, "height": 844})
                    open_pages(page)
                    assert page.locator(".sidebar .user-menu-btn").evaluate("""el => {
                        const r = el.getBoundingClientRect();
                        const a = el.querySelector('.user-avatar').getBoundingClientRect();
                        return (document.dir === 'rtl' ? a.x > r.x+r.width/2 : a.x < r.x+r.width/2)
                            && r.bottom <= innerHeight;
                    }""")
                    arrange = page.locator("[data-nav-arrange]")
                    settings = page.locator('a.nav-link[href="/settings"]')
                    arrange.evaluate("el => el.scrollIntoView({block: 'center'})")
                    assert arrange.bounding_box()["y"] < settings.bounding_box()["y"]
                    arrange.press("Tab")
                    expect(settings).to_be_focused()
        finally:
            browser.close()
