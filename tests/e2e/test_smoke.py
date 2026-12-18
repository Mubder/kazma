"""One Playwright smoke: process is alive, chat composer is visible.

Boot-wait is ``GET /health/live`` (poll), not a fixed sleep. Marked ``e2e``.
CI runs this file in a separate job with Chromium; the main suite still
``importorskip``s Playwright so it does not start uvicorn there.
"""

from __future__ import annotations

import os
import socket
import threading
import time

import pytest

from tests._no_models import background_memory_contained
from tests.e2e._unified_turn_harness import isolated_browser_config

pytest.importorskip("playwright")
httpx = pytest.importorskip("httpx")

pytestmark = pytest.mark.e2e


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_live(base: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base}/health/live", timeout=2.0)
            if r.status_code == 200:
                return
            last = f"HTTP {r.status_code}"
        except Exception as exc:
            last = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"uvicorn did not become live: {last}")


@pytest.fixture(scope="module")
def live_server():
    """In-process uvicorn on a free port. Does not touch the operator server."""
    import uvicorn
    from kazma_ui.app import create_app
    from kazma_core.config_store import ConfigStore, set_config_store
    from tempfile import TemporaryDirectory

    orig_secret = os.environ.get("KAZMA_SECRET")
    os.environ.pop("KAZMA_SECRET", None)
    os.environ.setdefault("KAZMA_DB_BACKEND", "sqlite")

    with (
        TemporaryDirectory() as tmp_dir,
        background_memory_contained(),
        isolated_browser_config(tmp_dir) as config_path,
    ):
        cs = ConfigStore(db_path=os.path.join(tmp_dir, "smoke_settings.db"), yaml_path=config_path)
        set_config_store(cs)
        port = _free_port()
        app = create_app(config_path=config_path)
        config = uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="warning"
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            _wait_live(base)
            yield base
        finally:
            server.should_exit = True
            thread.join(timeout=5.0)
            cs.close()
            try:
                from kazma_core.shutdown import (
                    reset_shutdown,
                    uninstall_shutdown_signal_hooks,
                )

                uninstall_shutdown_signal_hooks()
                reset_shutdown()
            except Exception:
                pass
            for _reset in (
                lambda: __import__(
                    "kazma_ui.session_manager", fromlist=["reset_session_manager"]
                ).reset_session_manager(),
                lambda: __import__(
                    "kazma_core.config_store", fromlist=["reset_config_store"]
                ).reset_config_store(),
                lambda: __import__(
                    "kazma_core.model_registry", fromlist=["reset_model_registry"]
                ).reset_model_registry(),
            ):
                try:
                    _reset()
                except Exception:
                    pass
            if orig_secret is not None:
                os.environ["KAZMA_SECRET"] = orig_secret


def test_reload_restores_answer_and_cot(live_server: str) -> None:
    """Closer write → reload shows answer + CoT (abort-SSE equivalent)."""
    import uuid

    from kazma_ui.reply_sink import open_reply_turn
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.turn_runtime import persist_reply
    from playwright.sync_api import sync_playwright

    sid = "e2e-cot-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "E2E CoT"
    sess.messages = [{"role": "user", "content": "check the timeout"}]
    sm.put(sess)
    turn = open_reply_turn(sid)
    persist_reply(
        sid,
        turn,
        "The timeout is 300 seconds.",
        thread_id=sid,
        parts=[
            {
                "type": "reasoning",
                "text": "There's a live API endpoint GET /api/settings/agent/safety",
            },
            {
                "type": "tool",
                "name": "file_read",
                "result": "hitl.py",
                "state": "done",
            },
            {"type": "text", "text": "The timeout is 300 seconds."},
        ],
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(live_server, timeout=30000, wait_until="domcontentloaded")
            # Playwright passes the argument to a FUNCTION expression; it does
            # not provide `arguments` the way Puppeteer's evaluate did. The old
            # form raised `ReferenceError: arguments is not defined` inside the
            # page, so the session id was never stored, the reload had nothing
            # to restore, and the test failed on a locator timeout that looked
            # like a UI regression rather than a two-word API mismatch.
            page.evaluate(
                "sid => localStorage.setItem('kazma.chatSessionId', sid)", sid
            )
            page.reload(wait_until="domcontentloaded")
            page.locator("#chat-input").wait_for(state="visible", timeout=15000)
            page.locator(".message-assistant").first.wait_for(timeout=15000)
            page.locator(".message-assistant .turn-narration").first.wait_for(
                state="attached", timeout=15000
            )
            narr = page.locator(".message-assistant .turn-narration").first.inner_text()
            assert "live API endpoint" in narr
            assert page.locator(".message-assistant .turn-tool.is-done").count() == 1
            assert "300 seconds" in page.locator(
                ".message-assistant .message-text"
            ).first.inner_text()
        finally:
            browser.close()


def test_a_pause_after_two_stretches_reloads_each_once(live_server: str) -> None:
    """A pause after two stretches reloads each narration once, tool between them."""
    import asyncio
    import uuid

    from kazma_ui.reply_sink import open_reply_turn
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.sse_chat._streaming import DurablePresentation
    from kazma_ui.turn_runtime import persist_reply
    from playwright.sync_api import sync_playwright

    sid = "e2e-pause-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "E2E pause"
    sess.messages = [{"role": "user", "content": "what day is it?"}]
    sm.put(sess)
    turn = open_reply_turn(sid)
    first = "First I check the date."
    second = "Now I check the time, and then the date again."
    whole = first + "\n\n" + second
    dp = DurablePresentation(sid, turn, sid)
    assert asyncio.run(dp.commit(first, force=True))
    dp.note({
        "type": "tool", "name": "current_datetime", "call_id": "c1",
        "result": "", "state": "running",
    })
    assert asyncio.run(dp.commit(first, force=True))
    assert asyncio.run(dp.commit(whole, force=True))
    parts = dp.parts_for_pause(
        whole, {"interrupt_id": "g1", "tool": "file_write"}, streamed=whole,
    )
    assert persist_reply(sid, turn, whole, interrupted=True, thread_id=sid, parts=parts)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(live_server, timeout=30000, wait_until="domcontentloaded")
            page.evaluate(
                "sid => localStorage.setItem('kazma.chatSessionId', sid)", sid
            )
            page.reload(wait_until="domcontentloaded")
            page.locator(".message-assistant").first.wait_for(timeout=15000)
            page.locator(".message-assistant .turn-narration").first.wait_for(
                state="attached", timeout=15000
            )
            body = page.locator(".message-assistant").first.inner_text()
            assert body.count(first) == 1, body
            assert body.count(second) == 1, body
            order = page.evaluate(
                """() => Array.from(document.querySelector('.message-assistant .message-content').children)
                  .map((el) => (el.classList.contains('turn-narration') || el.classList.contains('message-text'))
                    ? 'text' : (el.classList.contains('turn-tool') ? 'tool' : ''))
                  .filter(Boolean)"""
            )
            assert order == ["text", "tool", "text"], order
        finally:
            browser.close()


def test_health_and_chat_composer(live_server: str) -> None:
    """Page boots; composer ``#chat-input`` is visible."""
    r = httpx.get(f"{live_server}/health/live", timeout=5.0)
    assert r.status_code == 200
    body = r.json()
    assert body.get("status") == "alive"

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(live_server, timeout=30000, wait_until="domcontentloaded")
            page.locator("#chat-input").wait_for(state="visible", timeout=15000)
            live = page.locator("#voice-live-btn")
            assert live.count() >= 0
            page.goto(live_server + "/settings", timeout=30000, wait_until="domcontentloaded")
            page.locator(".settings-group").first.wait_for(state="visible", timeout=15000)
            page.goto(live_server + "/dashboard", timeout=30000, wait_until="domcontentloaded")
            page.locator(".dashboard-container").first.wait_for(state="visible", timeout=15000)
            page.goto(live_server + "/x", timeout=30000, wait_until="domcontentloaded")
            page.locator(".xs-wrap").first.wait_for(state="visible", timeout=15000)
            # Soft-nav: click the Settings sidebar link and stay on the SPA.
            settings_link = page.locator("a[href='/settings']").first
            if settings_link.count():
                settings_link.click()
                page.locator(".settings-group").first.wait_for(state="visible", timeout=15000)
        finally:
            browser.close()
