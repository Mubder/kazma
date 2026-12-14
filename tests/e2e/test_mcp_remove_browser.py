"""The MCP page's Remove asks first and says what the server answered, in a
browser, reached by the sidebar, in English and in Arabic (2026-12-14).

Remove was the page's one htmx button: ``hx-delete`` sent the DELETE at the
first click, and ``hx-on::after-request`` toasted "Server removed" after any
response, a refusal (``{"status": "error"}``) or a 500 included, while the
server stayed configured. Removing a server also forgets the keys saved for
it. Now it asks (``kazmaConfirm``), deletes through ``kazmaSave``, and only
``{"status": "ok"}`` removes the card and says "removed"; any other answer is
said as an error, and the card stays.

The DELETE is answered by the page (``page.route``): nothing is removed from
the harness's configuration. The negative control is the old button, run on
the htmx this checkout no longer ships (read from git): it says "removed" over
the refusal the new button reports.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from tests.e2e._shell_navigation import open_pages  # noqa: E402
from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
NAME = "demo server"
DELETE = "**/api/mcp/servers/demo%20server"
REFUSAL = "Removed in-memory but not persisted: disk full"
#: The last commit on main that shipped htmx (the negative control's library).
HTMX_AT = "ee1f21957:kazma-ui/kazma_ui/static/js/htmx.min.js"

WORDS = {
    "en": {"removed": "Server removed", "failed": "Failed to remove server: ",
           "status_500": "Request failed (500)", "ask": f"Remove {NAME}?"},
    "ar": {"removed": "أُزيل الخادم", "failed": "تعذّرت إزالة الخادم: ",
           "status_500": "فشل الطلب (500)", "ask": f"إزالة {NAME}؟"},
}


def _servers(self) -> list[dict]:
    return [{"name": NAME, "transport": "stdio", "command": ["demo-mcp"], "url": "", "env": {},
             "working_dir": None, "enabled": True, "status": "stopped", "tool_count": 0, "tools": []}]


def _answer(status: int, body: dict | None):
    def fulfil(route):
        if route.request.method != "DELETE":
            route.continue_()
            return
        route.fulfill(status=status, content_type="application/json" if body is not None else "text/html",
                      body=json.dumps(body) if body is not None else "<html>Internal Server Error</html>")
    return fulfil


def _open_mcp(page, base: str) -> None:
    """Home, then the MCP page by the sidebar."""
    page.goto(base + "/", wait_until="domcontentloaded")
    open_pages(page)
    link = page.locator(".sidebar a.nav-link[href='/mcp']").first
    if not link.is_visible():
        # The link sits in a folded group of the arranged menu: open it.
        page.evaluate("""() => {
            const a = document.querySelector(".sidebar a.nav-link[href='/mcp']");
            for (let el = a && a.parentElement; el; el = el.parentElement) {
                if (el.tagName === 'DETAILS') el.open = true;
            }
        }""")
    link.click()
    page.wait_for_function("location.pathname === '/mcp'", timeout=20000)
    page.locator(".mcp-card", has_text=NAME).wait_for(state="visible", timeout=20000)
    page.wait_for_function("() => typeof window.removeMcpServer === 'function'", timeout=20000)


def _toasts(page) -> list[str]:
    return [t.strip() for t in page.locator(".toast").all_inner_texts()]


def _remove(page, confirm: bool) -> None:
    page.locator(".mcp-card", has_text=NAME).locator("button.btn-danger").click()
    modal = page.locator(".modal-overlay:has(#modal-title)")
    modal.wait_for(state="visible", timeout=5000)
    buttons = modal.locator(".modal-footer .btn")
    (buttons.last if confirm else buttons.first).click()
    modal.wait_for(state="detached", timeout=5000)


def _clear_toasts(page) -> None:
    page.evaluate("() => Alpine.store('toast').clear()")
    page.wait_for_function("() => !document.querySelector('.toast')")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_remove_asks_and_says_a_failure(lang, monkeypatch):
    from kazma_core.agent_runner import KazmaAgent
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(KazmaAgent, "get_mcp_servers", _servers)
    words = WORDS[lang]
    errors: list[str] = []
    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport={"width": 1366, "height": 900})
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            deletes: list[str] = []
            pg.on("request", lambda r: deletes.append(r.url) if r.method == "DELETE" else None)
            _open_mcp(pg, h.base)
            card = pg.locator(".mcp-card", has_text=NAME)
            assert pg.locator("[hx-delete], [hx-post], [hx-get]").count() == 0

            # Declined: the question names the server; nothing is sent.
            pg.evaluate("""() => { const real = window.kazmaSave; window.__saves = 0;
                window.kazmaSave = (...a) => { window.__saves += 1; return real(...a); }; }""")
            pg.locator(".mcp-card", has_text=NAME).locator("button.btn-danger").click()
            modal = pg.locator(".modal-overlay:has(#modal-title)")
            modal.wait_for(state="visible", timeout=5000)
            assert words["ask"] in modal.locator("#modal-title").inner_text()
            modal.locator(".modal-footer .btn").first.click()
            modal.wait_for(state="detached", timeout=5000)
            # Declining settles the question at once: a frame later, nothing went.
            pg.evaluate("new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)))")
            assert pg.evaluate("window.__saves") == 0 and deletes == [] and card.count() == 1

            # Refused (200 {"status": "error"}) and failed (500, no JSON):
            # said as an error, never "removed"; the card stays.
            for status, body, said in ((200, {"status": "error", "error": REFUSAL}, REFUSAL),
                                       (500, None, words["status_500"])):
                pg.route(DELETE, _answer(status, body))
                _clear_toasts(pg)
                _remove(pg, confirm=True)
                pg.locator(".toast", has_text=words["failed"] + said).first.wait_for(timeout=10000)
                assert not any(words["removed"] in t for t in _toasts(pg)), _toasts(pg)
                assert card.count() == 1
                assert card.locator("button.btn-danger").is_enabled()
                pg.unroute(DELETE)
            assert len(deletes) == 2

            # Accepted: the card goes and "removed" is said.
            pg.route(DELETE, _answer(200, {"status": "ok"}))
            _clear_toasts(pg)
            _remove(pg, confirm=True)
            pg.locator(".toast", has_text=words["removed"]).first.wait_for(timeout=10000)
            card.wait_for(state="detached", timeout=5000)
        finally:
            browser.close()
    assert errors == [], errors


def test_control_the_old_htmx_button_says_removed_over_a_refusal(monkeypatch):
    """Negative control: the button as it was, on the htmx it loaded, toasts
    "Server removed" when the server refused the removal."""
    from kazma_core.agent_runner import KazmaAgent
    from playwright.sync_api import sync_playwright

    old_htmx = subprocess.run(["git", "show", HTMX_AT], cwd=REPO, capture_output=True,
                              text=True, encoding="utf-8", check=True).stdout
    monkeypatch.setattr(KazmaAgent, "get_mcp_servers", _servers)
    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            pg = browser.new_context(viewport={"width": 1366, "height": 900}).new_page()
            _open_mcp(pg, h.base)
            pg.add_script_tag(content=old_htmx)
            # The template's button before 2026-12-14, in place of the new one.
            pg.evaluate("""(msg) => {
                const now = document.querySelector('.mcp-card button.btn-danger');
                const old = document.createElement('button');
                old.className = 'btn btn-sm btn-danger old-remove';
                old.setAttribute('hx-delete', '/api/mcp/servers/demo%20server');
                old.setAttribute('hx-on::after-request', `showToast(${JSON.stringify(msg)}, 'success')`);
                old.textContent = 'Remove';
                now.replaceWith(old);
                window.htmx.process(old);
            }""", WORDS["en"]["removed"])
            pg.route(DELETE, _answer(200, {"status": "error", "error": REFUSAL}))
            with pg.expect_response(lambda r: r.request.method == "DELETE"):
                pg.locator(".old-remove").click()
            pg.locator(".toast", has_text=WORDS["en"]["removed"]).first.wait_for(timeout=10000)
            assert not any(REFUSAL in t for t in _toasts(pg))
        finally:
            browser.close()
