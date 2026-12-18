"""Kazma as an app, in a real browser (REMAINING 4.1): Chrome's own
installability check finds nothing missing on a page reached by the sidebar,
the manifest it reads is Kazma's, and with the network gone a navigation gets
the offline page from the service worker.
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


def test_chrome_finds_kazma_installable_and_shows_the_offline_page(kazma) -> None:
    from playwright.sync_api import sync_playwright

    base = kazma
    errors: list[str] = []
    with sync_playwright() as p:
        # Chrome refuses installation in an incognito context. Use a new
        # disposable profile so installability is tested in normal browsing.
        ctx = p.chromium.launch_persistent_context(
            user_data_dir="", headless=True,
            viewport={"width": 1280, "height": 900}, locale="en-US",
        )
        try:
            pg = ctx.new_page()
            pg.on("pageerror", lambda exc: errors.append(str(exc)))
            pg.goto(base + "/", wait_until="domcontentloaded")
            open_pages(pg)
            pg.locator("a.nav-link[href='/chat']").first.click()
            pg.wait_for_function("location.pathname === '/chat'", timeout=15000)
            # The service worker is active (registered at load, claims the page).
            pg.wait_for_function(
                """async () => {
                    const registration = await navigator.serviceWorker.getRegistration();
                    return !!registration?.active && registration.active === navigator.serviceWorker.controller
                        && registration.active.state === 'activated';
                }""", timeout=20000)
            cdp = ctx.new_cdp_session(pg)
            got = cdp.send("Page.getAppManifest")
            assert got.get("url", "").endswith("/manifest.webmanifest"), got
            assert not got.get("errors"), got.get("errors")
            assert '"name": "Kazma"' in got["data"] or '"name":"Kazma"' in got["data"]
            installability = cdp.send("Page.getInstallabilityErrors")
            assert installability.get("installabilityErrors") == [], installability
            # The network goes: a navigation is answered with the offline page.
            ctx.set_offline(True)
            pg.goto(base + "/dashboard", wait_until="domcontentloaded")
            assert "Kazma is not answering right now" in pg.content()
            ctx.set_offline(False)
        finally:
            ctx.close()
    assert errors == [], errors
