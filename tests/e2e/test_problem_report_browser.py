"""The problem report in a browser (2026-11-14, REMAINING 3.1): the ? beside the
bell, on a page reached by the sidebar. The report is shown whole before it is
sent; with no inbox set it is saved and the dialog says where. Arabic too.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from tempfile import TemporaryDirectory

import pytest

from tests._no_models import background_memory_contained
from tests.e2e._unified_turn_harness import isolated_browser_config
from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")
httpx = pytest.importorskip("httpx")

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def kazma(monkeypatch):
    import uvicorn
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_ui.app import create_app

    for name in list(os.environ):
        if name.endswith("_API_KEY") or name in ("KAZMA_MODEL", "KAZMA_PROVIDER", "KAZMA_SECRET"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    with (
        TemporaryDirectory() as tmp,
        background_memory_contained(),
        isolated_browser_config(tmp) as config_path,
    ):
        store = ConfigStore(db_path=os.path.join(tmp, "settings.db"), yaml_path=config_path)
        set_config_store(store)
        store.set("support.report_url", "", category="support")  # saved here, never sent
        port = _free_port()
        app = create_app(config_path=config_path)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{base}/health/live", timeout=2.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
            yield base
        finally:
            server.should_exit = True
            thread.join(timeout=10.0)
            store.close()
            from kazma_core.model_registry import reset_model_registry
            from kazma_core.shutdown import reset_shutdown, uninstall_shutdown_signal_hooks
            from kazma_ui.session_manager import reset_session_manager

            uninstall_shutdown_signal_hooks()
            reset_shutdown()
            reset_session_manager()
            reset_model_registry()


def test_the_report_dialog_shows_the_report_then_keeps_it(kazma) -> None:
    from playwright.sync_api import sync_playwright

    base = kazma
    host = base.split("//", 1)[1].split(":", 1)[0]
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            pg = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US").new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(base + "/", wait_until="domcontentloaded")
            open_pages(pg)
            pg.locator("a.nav-link[href='/settings']").first.click()
            pg.wait_for_function("location.pathname === '/settings'", timeout=15000)
            pg.locator(".user-menu-btn").click()
            pg.locator("#report-problem").click()
            pg.locator("#report-dialog").wait_for(state="visible", timeout=10000)
            assert pg.locator("#report-send").is_disabled(), "nothing is sent before it is shown"
            pg.locator("#report-note").fill("The PDF of my notes came out empty")
            pg.locator("#report-show").click()
            preview = pg.locator(".report-preview")
            preview.wait_for(state="visible", timeout=60000)
            text = preview.inner_text()
            assert '"note": "The PDF of my notes came out empty"' in text and '"where": "/settings"' in text
            assert '"kind": "kazma-problem-report"' in text
            pg.locator("#report-send").click()
            result = pg.locator("#report-result")
            result.wait_for(state="visible", timeout=60000)
            assert "Not sent (no inbox is set" in result.inner_text() and "problem_reports" in result.inner_text()

            ar_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ar_ctx.add_cookies([{"name": "kazma-lang", "value": "ar", "domain": host, "path": "/"}])
            ar = ar_ctx.new_page()
            ar.on("pageerror", lambda exc: errors.append(str(exc)))
            ar.goto(base + "/", wait_until="domcontentloaded")
            open_pages(ar)
            ar.locator("a.nav-link[href='/settings']").first.click()
            ar.wait_for_function("location.pathname === '/settings'", timeout=15000)
            ar.locator(".user-menu-btn").click()
            ar.locator("#report-problem").click()
            ar.locator("#report-dialog-title").wait_for(state="visible", timeout=10000)
            assert ar.locator("#report-dialog-title").inner_text() == "الإبلاغ عن مشكلة"
            assert ar.evaluate("document.documentElement.dir") == "rtl"
        finally:
            browser.close()
    assert errors == [], errors


def test_the_dialog_and_settings_say_a_report_went_to_kazmas_developers(kazma, monkeypatch) -> None:
    """2026-12-04: the dialog said "Sent" and not to whom. A report sent to
    Kazma's own inbox now says it went to Kazma's developers and names the
    host, in English and Arabic; Settings -> System says where reports go."""
    from playwright.sync_api import sync_playwright

    from kazma_core.config_store import get_config_store
    from kazma_core.support import problem_report

    # The inbox itself is not reached: the send answers as Kazma's inbox does.
    get_config_store().set("support.report_url", problem_report.DEFAULT_REPORT_URL, category="support")
    monkeypatch.setattr(problem_report, "send", lambda report, **k: problem_report.SendResult(
        True, "k7m2p9q4rt", host="status.kazma.ai", developers=True))
    base = kazma
    host = base.split("//", 1)[1].split(":", 1)[0]
    errors: list[str] = []
    expected = {
        "en": ("Sent to Kazma's developers", "Problem reports now go to Kazma's developers"),
        "ar": ("أُرسل إلى مطوّري كاظمه", "تذهب بلاغات المشكلات الآن إلى مطوّري كاظمه"),
    }
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            for lang, (sent_words, settings_words) in expected.items():
                ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
                if lang == "ar":
                    ctx.add_cookies([{"name": "kazma-lang", "value": "ar", "domain": host, "path": "/"}])
                pg = ctx.new_page()
                pg.on("pageerror", lambda exc: errors.append(str(exc)))
                pg.goto(base + "/", wait_until="domcontentloaded")
                open_pages(pg)
                pg.locator("a.nav-link[href='/settings']").first.click()
                pg.wait_for_function("location.pathname === '/settings'", timeout=15000)
                pg.locator(".user-menu-btn").click()
                pg.locator("#report-problem").click()
                pg.locator("#report-dialog").wait_for(state="visible", timeout=10000)
                pg.locator("#report-note").fill("The PDF of my notes came out empty")
                pg.locator("#report-show").click()
                pg.locator(".report-preview").wait_for(state="visible", timeout=60000)
                pg.locator("#report-send").click()
                result = pg.locator("#report-result")
                result.wait_for(state="visible", timeout=60000)
                said = result.inner_text()
                assert sent_words in said and "status.kazma.ai" in said and "k7m2p9q4rt" in said, said
                pg.keyboard.press("Escape")

                pg.locator("button.settings-tab[role='tab']").nth(_tab_index(pg, "system")).click()
                goes = pg.locator("#report-url-goes")
                goes.wait_for(state="visible", timeout=20000)
                line = goes.inner_text()
                assert settings_words in line and "status.kazma.ai" in line, line
                ctx.close()
        finally:
            browser.close()
    assert errors == [], errors


def _tab_index(pg, name: str) -> int:
    """The index of the Settings tab whose click handler opens *name*."""
    handlers = pg.locator("button.settings-tab[role='tab']").evaluate_all(
        "els => els.map(e => e.getAttribute('@click') || '')")
    return handlers.index(f"onTabChange('{name}')")
