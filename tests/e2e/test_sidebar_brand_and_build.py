"""The brand follows the theme. The account avatar opens About Kazma.

Check both theme marks, the release, build and uptime, each navigation
link, keyboard order and pointer feedback, in English and Arabic.

The account button names the person (their display name, set in My
account, right to left when Arabic) and shows their role as a badge in the
role's own colour (Admin amber, Operator blue, Viewer neutral), in both
themes, at 1280 and 390 px.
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
                pg.locator(".sidebar-header .logo-version").wait_for(state="hidden")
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


PASSWORD = "a-long-enough-password-1"
ROLE_TONE = {"admin": "--warning", "operator": "--info", "viewer": "--text-muted"}

#: The role badge's ink, tint and edge, and what its role's tokens resolve to
#: on this page now (a probe styled with them).
_BADGE_COLOURS = """({role, toneToken}) => {
    const badge = document.querySelector('.sidebar #account-role');
    const probe = document.createElement('span');
    probe.style.color = `var(--role-${role})`;
    probe.style.backgroundColor = `var(--role-${role}-subtle)`;
    probe.style.border = `1px solid var(--role-${role}-border)`;
    const tone = document.createElement('span');
    tone.style.color = `var(${toneToken})`;
    document.body.append(probe, tone);
    const got = getComputedStyle(badge), want = getComputedStyle(probe);
    const out = {
        got: [got.color, got.backgroundColor, got.borderTopColor],
        want: [want.color, want.backgroundColor, want.borderTopColor],
        tone: getComputedStyle(tone).color,
    };
    probe.remove(); tone.remove();
    return out;
}"""


def _sign_in(pg, base: str, name: str) -> None:
    pg.goto(f"{base}/login", wait_until="domcontentloaded")
    pg.fill("#username", name)
    pg.fill("#password", PASSWORD)
    with pg.expect_navigation():
        pg.click("#btnUser")
    pg.wait_for_function("() => location.pathname !== '/login' && !!window.Alpine", timeout=20000)


def _role_badge_colours(pg, role: str) -> dict:
    arg = {"role": role, "toneToken": ROLE_TONE[role]}
    # The theme's colours ease in: wait until the badge wears its role's.
    pg.wait_for_function(f"(a) => {{ const c = ({_BADGE_COLOURS})(a); "
                         "return JSON.stringify(c.got) === JSON.stringify(c.want); }", arg=arg)
    return pg.evaluate(_BADGE_COLOURS, arg)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_account_button_names_the_person_and_badges_the_role(lang: str) -> None:
    from kazma_core.security import platform_rbac
    from kazma_core.spaces import identity
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "account-button-test-secret-" + "x" * 24
        for role in ROLE_TONE:
            platform_rbac.create_local_user(f"{role}-e2e", PASSWORD, role=role)
        admin = next(a["id"] for a in identity.list_accounts() if a.get("name") == "admin-e2e")
        identity.set_display_name(admin, "Bader Admin")
        browser = p.chromium.launch()
        seen: dict[tuple[str, str], tuple] = {}
        try:
            for role in ROLE_TONE:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
                pg = context.new_page()
                errors: list[str] = []
                pg.on("pageerror", lambda e: errors.append(str(e)))
                _sign_in(pg, h.base, f"{role}-e2e")
                badge = pg.locator(".sidebar #account-role")
                name = pg.locator(".sidebar #account-name")
                word = t(f"common.role_{role}", lang)
                for width in (1280, 390):
                    pg.set_viewport_size({"width": width, "height": 900 if width > 390 else 844})
                    open_pages(pg)
                    badge.wait_for()
                    pg.wait_for_function("(w) => document.querySelector('.sidebar #account-role')"
                                         ".textContent.trim() === w", arg=word)
                    if lang == "en":
                        assert badge.inner_text().strip() == role.capitalize()  # Admin, not admin
                    assert badge.get_attribute("data-role") == role and "role-badge" in badge.get_attribute("class")
                    expected_name = "Bader Admin" if role == "admin" else f"{role}-e2e"
                    pg.wait_for_function("(n) => document.querySelector('.sidebar #account-name')"
                                         ".textContent === n", arg=expected_name)
                    assert name.get_attribute("translate") == "no"
                    for theme in ("dark", "light"):
                        pg.evaluate("(t) => window.syncDocumentColorScheme(t)", theme)
                        pg.wait_for_function("(t) => document.documentElement.dataset.theme === t", arg=theme)
                        colours = _role_badge_colours(pg, role)
                        assert colours["got"] == colours["want"], (role, theme, colours)
                        assert colours["got"][0] == colours["tone"], (role, theme, colours)
                        seen[(role, theme)] = tuple(colours["got"])
                        _shot(pg, f"account-{role}-{lang}-{width}-{theme}")
                assert not errors, errors
                if role == "admin":
                    _rename_in_my_account(pg, lang)
                context.close()
        finally:
            browser.close()
    for theme in ("dark", "light"):
        inks = {seen[(role, theme)][0] for role in ROLE_TONE}
        assert len(inks) == 3, f"each role its own colour ({theme}): {seen}"


def _rename_in_my_account(pg, lang: str) -> None:
    """My account sets a new name; the button follows with no reload; an
    Arabic name reads right to left, at both widths."""
    pg.set_viewport_size({"width": 1280, "height": 900})
    open_pages(pg)
    pg.locator(".sidebar .user-menu-btn").click()
    pg.locator('#account-menu a[href="/settings?tab=account"]').click()
    pg.wait_for_function("() => location.pathname === '/settings'")
    field = pg.locator("#account-display-name-input")
    field.wait_for()
    pg.wait_for_function("() => document.querySelector('#account-display-name-input').value === 'Bader Admin'")
    assert pg.locator("#account-username").input_value() == "admin-e2e"
    assert pg.locator("#account-username").get_attribute("readonly") is not None
    name = pg.locator(".sidebar #account-name")
    assert name.evaluate("el => getComputedStyle(el).direction") == "ltr"
    pg.evaluate("() => { window.__notReloaded = true; }")
    arabic = "بدر الكاظمي"
    field.fill(f"  {arabic}  ")
    with pg.expect_response(lambda r: r.url.endswith("/api/account/name")) as saved:
        pg.locator("#account-display-name-save").click()
    assert saved.value.status == 200
    for width in (1280, 390):
        pg.set_viewport_size({"width": width, "height": 900 if width > 390 else 844})
        open_pages(pg)
        pg.wait_for_function("(n) => document.querySelector('.sidebar #account-name').textContent === n", arg=arabic)
        assert name.is_visible()
        assert name.evaluate("el => getComputedStyle(el).direction") == "rtl"
        assert pg.locator(".sidebar .user-avatar span").inner_text().strip() == arabic[0]
        assert pg.evaluate("() => window.__notReloaded === true"), "the button changed without a reload"
        _shot(pg, f"account-renamed-{lang}-{width}")
    assert pg.evaluate("() => document.documentElement.lang") == lang
