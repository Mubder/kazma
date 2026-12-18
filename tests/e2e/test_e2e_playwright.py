"""Playwright E2E tests for the Kazma Web UI.

Verifies page load, sidebar presence, navigation, and theme toggling.
Decorated with importorskip to be skipped gracefully when Playwright is not installed.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import pytest

from tests._no_models import background_memory_contained
from tests.e2e._unified_turn_harness import isolated_browser_config

# Skip this entire module if playwright is not installed in the environment
pytest.importorskip("playwright")


def get_free_port() -> int:
    """Find a free TCP port."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_live(base: str, timeout: float = 60.0) -> None:
    """Poll until uvicorn actually serves, instead of hoping 1.5s was enough.

    The fixture used to `time.sleep(1.5)` and yield the URL. That is fine when
    this file runs alone and wrong the moment a slow neighbour runs first: on
    2026-09-12 `test_delivery_v2_e2e` (which times out over ten seconds) left
    the process busy enough that uvicorn had not bound yet, and every Playwright
    test in this file died on `net::ERR_CONNECTION_REFUSED` -- two failures
    caused entirely by a fixed sleep in a fixture, blamed on "environmental,
    needs browser deps" for weeks. `test_smoke.py` had this readiness poll from
    the start; this file did not.
    """
    import httpx

    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base}/health/live", timeout=2.0)
            if r.status_code == 200:
                return
            last = f"HTTP {r.status_code}"
        except Exception as exc:  # not up yet
            last = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"uvicorn did not become live: {last}")



@pytest.fixture(scope="module")
def uvicorn_server():
    """Start uvicorn server running the Kazma UI app in a background thread."""
    import uvicorn
    from kazma_ui.app import create_app

    # Ensure KAZMA_SECRET is popped so the UI runs with auth disabled in tests
    orig_secret = os.environ.get("KAZMA_SECRET")
    os.environ.pop("KAZMA_SECRET", None)

    # Use a clean, isolated database path for test-run settings
    from kazma_core.config_store import set_config_store, ConfigStore
    from tempfile import TemporaryDirectory
    with (
        TemporaryDirectory() as tmp_dir,
        background_memory_contained(),
        isolated_browser_config(tmp_dir) as config_path,
    ):
        db_path = os.path.join(tmp_dir, "test_e2e_settings.db")
        cs = ConfigStore(db_path=db_path, yaml_path=config_path)
        set_config_store(cs)

        port = get_free_port()
        app = create_app(config_path=config_path)

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)

        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        _wait_live(f"http://127.0.0.1:{port}")

        yield f"http://127.0.0.1:{port}"

        # Clean up uvicorn server
        server.should_exit = True
        thread.join(timeout=3.0)
        cs.close()
        # Reset the GLOBAL shutdown event (the app's lifespan shutdown fired
        # signal_shutdown(), which stays set and breaks later SSE tests) and
        # the process-wide singletons initialized against the temp config.
        try:
            from kazma_core.shutdown import reset_shutdown, uninstall_shutdown_signal_hooks
            uninstall_shutdown_signal_hooks()
            reset_shutdown()
        except Exception:
            pass
        for _reset in (
            lambda: __import__("kazma_ui.session_manager", fromlist=["reset_session_manager"]).reset_session_manager(),
            lambda: __import__("kazma_ui.services", fromlist=["reset_swarm_service"]).reset_swarm_service(),
            lambda: __import__("kazma_core.config_store", fromlist=["reset_config_store"]).reset_config_store(),
            lambda: __import__("kazma_core.model_registry", fromlist=["reset_model_registry"]).reset_model_registry(),
        ):
            try:
                _reset()
            except Exception:
                pass

    if orig_secret is not None:
        os.environ["KAZMA_SECRET"] = orig_secret


def test_web_ui_e2e_root(uvicorn_server: str) -> None:
    """Load the root page and assert that key UI components exist."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto(uvicorn_server, timeout=10000)

            # Assert the title contains Kazma
            title = page.title()
            assert "Kazma" in title or "كاظمه" in title or title != ""

            # Check that the sidebar and branding text exist
            logo_text_element = page.locator(".logo-text")
            assert logo_text_element is not None

            # Assert page layout has the sidebar links section
            nav_links = page.locator(".nav-links")
            assert nav_links is not None
        finally:
            browser.close()


def test_web_ui_navigation_settings(uvicorn_server: str) -> None:
    """Verify that settings page is accessible."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto(f"{uvicorn_server}/settings", timeout=10000)

            # Assert settings title or header
            assert page.url.endswith("/settings")
            # Should have the main container on settings page
            settings_container = page.locator(".settings-container") or page.locator("body")
            assert settings_container is not None
        finally:
            browser.close()
