"""Tour the rendered menu after a direct entry, including both sides of the drawer breakpoint."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from tests.e2e._unified_turn_harness import unified_turn_server

SIZES = ((320, 568), (390, 844), (430, 932), (768, 1024), (769, 1024),
         (820, 1180), (821, 1180), (1024, 768), (1280, 800), (1440, 900))
FITS = """() => document.documentElement.scrollWidth <= innerWidth &&
    document.querySelector('.page-header').getBoundingClientRect().width <= innerWidth &&
    document.querySelector('.page-body').getBoundingClientRect().width <= innerWidth &&
    document.querySelector('.page-body').scrollWidth <= document.querySelector('.page-body').clientWidth + 1"""
OPEN = """() => {
    const r = document.querySelector('.sidebar.mobile-open')?.getBoundingClientRect();
    return r && r.left >= 0 && r.right <= innerWidth;
}"""


def open_pages(page, mobile: bool) -> None:
    """Use the same visible controls as a person, also on a return to Chat."""
    if mobile:
        page.locator(".hamburger-btn").click()
        page.wait_for_function(OPEN)
        assert page.locator("aside.mobile-open").count() == 1
    elif page.locator("html.sessions-view").count():
        page.locator(".shell-views button").first.click()


def _visit(page, path: str, mobile: bool, theme: str) -> None:
    open_pages(page, mobile)
    link = page.locator(f'.nav-links a[href="{path}"]').first
    if mobile:
        assert link.bounding_box()["height"] >= 44
    link.click()
    page.wait_for_function("(p) => location.pathname === p && !document.body.classList.contains('kazma-soft-nav')",
                           arg=urlsplit(path).path)
    page.wait_for_function("() => !!window.syncDocumentColorScheme && !!window.Alpine")
    page.evaluate("t => window.syncDocumentColorScheme(t)", theme)
    page.wait_for_function("() => !document.querySelector('aside.mobile-open')")
    assert page.evaluate(FITS), (page.viewport_size, path)
    assert page.locator("html").get_attribute("data-theme") == theme


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_mobile_tour(lang: str, theme: str) -> None:
    from playwright.sync_api import sync_playwright

    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            context.add_init_script("""localStorage.setItem('kazma.col.shell-sidebar', '460');
                localStorage.setItem('kazma.col.chat-sessions', '440');""")
            # The harness signs in without an account. Give this layout tour a
            # synthetic account state. Authentication has its own browser suite.
            context.route("**/api/account/second-factor?*", lambda route: route.fulfill(json={"ok": True, "on": False}))
            page = context.new_page()
            requests = []
            page.on("request", lambda r: requests.append(urlsplit(r.url).path)
                    if "kazma-soft-nav" in r.headers else None)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            for width, height in SIZES:
                mobile = width <= 820
                page.set_viewport_size({"width": width, "height": height})
                page.goto(h.base + "/dashboard", wait_until="domcontentloaded")
                page.wait_for_function("() => !!document.querySelector('.sidebar')._x_dataStack")
                assert page.locator("html").get_attribute("lang") == lang
                paths = page.locator(".nav-item:not([hidden]) a.nav-link").evaluate_all(
                    "els => [...new Set(els.map(el => el.getAttribute('href')))]")
                assert "/chat" in paths and "/dashboard" in paths
                paths.remove("/dashboard")
                for path in ["/chat", *[v for v in paths if v != "/chat"], "/dashboard"]:
                    requests.clear()
                    _visit(page, path, mobile, theme)
                    assert requests == [urlsplit(path).path], requests
                    if path == "/chat" and mobile:
                        page.locator(".chat-sessions-btn").click()
                        page.wait_for_function("() => document.querySelector('.chat-sidebar.mobile-open')")
                        assert page.locator("aside.mobile-open").count() == 1
                        page.go_back()
                        page.wait_for_function("() => !document.querySelector('aside.mobile-open')", timeout=3500)
                        page.wait_for_function("() => document.activeElement.matches('.chat-sessions-btn')", timeout=3500)
                        assert requests == ["/chat"], requests
                        page.evaluate("document.documentElement.style.fontSize = '200%'")
                        assert page.evaluate(FITS), width
                        page.evaluate("document.documentElement.style.removeProperty('font-size')")
                page.go_back()
                page.wait_for_function("(p) => location.pathname === p", arg=urlsplit(paths[-1]).path)
                page.go_forward()
                page.wait_for_function("() => location.pathname === '/dashboard'")
                assert not errors, (width, errors)
            # Control: an oversized page must trip the same width check.
            page.add_style_tag(content=".page-body { width: 200vw !important; min-width: 200vw !important; }")
            assert not page.evaluate(FITS)
        finally:
            browser.close()
