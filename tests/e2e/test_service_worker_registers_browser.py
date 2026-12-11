"""The service worker registers in Chromium, once, with no error on the page.

Live, 11 Dec 2026: the in-app browser said "An unknown error occurred when
fetching the script" for ``/sw.js``. Here a real Chromium reaches the chat
page and, by the sidebar, another page, in English and Arabic: the worker
is active, the page asked ``/sw.js`` once per page load, and no error was
printed. A browser that refuses it is held quiet by the page
(``tests/test_one_service_worker_registration.py``).
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_worker_registers_once_and_quietly(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            asked: list[str] = []
            pg.on("request", lambda r: asked.append(r.url) if r.url.endswith("/sw.js") else None)
            pg.goto(f"{h.base}/chat", wait_until="load")
            pg.wait_for_function(
                "navigator.serviceWorker.getRegistration().then(r => !!(r && r.active))", timeout=20000)
            assert pg.evaluate("() => window.kazmaServiceWorker().then(r => !!r)") is True
            pg.evaluate("() => document.querySelector('.sidebar .nav-links a[href=\"/memory\"]').click()")
            pg.wait_for_function("() => location.pathname === '/memory'", timeout=20000)
            assert pg.evaluate("() => window.kazmaServiceWorker().then(r => !!r)") is True
            page_asks = [u for u in asked]
            assert len(page_asks) <= 2, page_asks  # the register at load (and the browser's own update check)
            assert [e for e in errors if "ServiceWorker" in e or "sw.js" in e] == [], errors
        finally:
            browser.close()
