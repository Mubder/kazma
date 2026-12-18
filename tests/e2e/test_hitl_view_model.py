"""HITL view-model Playwright: incidents 2 and 3.

Plan: ``docs/plans/HITL_VIEW_MODEL.md``. Refresh mid-pause (live Approve,
no Alpine twin) and refresh after settle (Approved, no buttons). These
are a CI gate in the Playwright smoke job (HITL_VIEW_MODEL F).

Incidents 1 and 4 are **not** in this file, and are **not** unclaimed.

They were unclaimed *here* because F0 found that ``create_app()`` does not
pause from preloaded ``tool_calls_pending``. That finding stands, but the
conclusion drawn from it does not: the app graph pauses when the supervisor
*produces* the tool call. ``tests/e2e/test_unified_turn_app_graph.py`` drives
four real pauses and four real ``POST /api/approve`` resumes through it, and
the browser half is claimed in ``tests/e2e/test_unified_turn_browser.py``:

    incident 1 -> test_sequential_allow_tool_in_one_bubble
    incident 4 -> test_the_row_settles_before_any_poll

Both are real clicks on real buttons that POST ``/api/approve/{thread_id}``;
nothing is mocked but the model, at the provider boundary.

This paragraph used to end "is not claimed yet" and was left that way after
the browser tests landed. A 2026-09-20 audit read it, checked this file, found
only incidents 2 and 3, and reported 1 and 4 as an open coverage gap — the
cost of a stale cross-reference is somebody re-deriving a conclusion you
already disproved. If the mapping above ever moves, move this with it.

Does not start the operator's live server. In-process uvicorn, isolated
``KAZMA_DATA_DIR``. ``importorskip`` only when Playwright is absent,
same as ``test_smoke.py``.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from tempfile import TemporaryDirectory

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
    import uvicorn
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_ui.app import create_app

    orig_secret = os.environ.get("KAZMA_SECRET")
    orig_data = os.environ.get("KAZMA_DATA_DIR")
    os.environ.pop("KAZMA_SECRET", None)
    os.environ.setdefault("KAZMA_DB_BACKEND", "sqlite")

    with (
        TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir,
        background_memory_contained(),
        isolated_browser_config(tmp_dir) as config_path,
    ):
        os.environ["KAZMA_DATA_DIR"] = tmp_dir
        cs = ConfigStore(db_path=os.path.join(tmp_dir, "e2e_hitl_settings.db"), yaml_path=config_path)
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
            else:
                os.environ.pop("KAZMA_SECRET", None)
            if orig_data is not None:
                os.environ["KAZMA_DATA_DIR"] = orig_data
            else:
                os.environ.pop("KAZMA_DATA_DIR", None)


def _seed_session(*, pending: bool, with_args: bool = True, message: str = "", note: str = "") -> tuple[str, str]:
    """Persist one user + assistant turn. Returns (session_id, interrupt_id)."""
    from kazma_core.safety.hitl_gates import GateRow, register_gate
    from kazma_ui.reply_sink import open_reply_turn
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.turn_runtime import persist_reply

    sid = "e2e-hitl-" + uuid.uuid4().hex[:12]
    iid = "g-" + uuid.uuid4().hex[:10]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "E2E HITL view"
    sess.messages = [{"role": "user", "content": "write README.md"}]
    sm.put(sess)
    turn = open_reply_turn(sid)
    payload = {
        "thread_id": sid,
        "tool": "file_write",
        "interrupt_id": iid,
        "args": {"path": "README.md", "content": "hi"},
        "message": message or "Agent wants to run: file_write(path=README.md, content=<2 chars>)",
        "message_note": note,
        "jail_note": note,
        "yolo_allowed": True,
    }
    if not with_args:
        payload.pop("args")
    if pending:
        register_gate(GateRow(
            gate_id=iid,
            thread_id=sid,
            session_id=sid,
            tool="file_write",
            payload_json=json.dumps(payload),
        ))
        persist_reply(
            sid,
            turn,
            "Need to write README.md.",
            thread_id=sid,
            interrupted=True,
            pending=True,
            parts=[
                {
                    "type": "hitl",
                    "state": "pending",
                    "tool": "file_write",
                    "interrupt_id": iid,
                    "payload": payload,
                },
                {"type": "text", "text": "Need to write README.md."},
            ],
        )
    else:
        persist_reply(
            sid,
            turn,
            "Wrote README.md.",
            thread_id=sid,
            interrupted=False,
            parts=[
                {
                    "type": "hitl",
                    "state": "approved",
                    "tool": "file_write",
                    "interrupt_id": iid,
                    "payload": payload,
                },
                {"type": "text", "text": "Wrote README.md."},
            ],
        )
    return sid, iid


def _open_session(page, base: str, sid: str) -> None:
    page.add_init_script(
        f"window.localStorage.setItem('kazma.chatSessionId', '{sid}');"
    )
    page.goto(f"{base}/chat", timeout=30000, wait_until="domcontentloaded")
    page.locator("#chat-input").wait_for(state="visible", timeout=15000)
    page.locator(".message-assistant").first.wait_for(timeout=15000)
    # loadSession paints, then _resyncDelivery fetches /status. Give the
    # second pass a moment — A1 will make this wait unnecessary.
    page.wait_for_timeout(1500)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_approval_avatar_and_call_follow_their_own_direction(live_server: str, lang: str) -> None:
    """A card with its details shows the call once, and Kazma's warning once.
    One with no details keeps the line, left to right on its own."""
    from playwright.sync_api import sync_playwright

    forged, warning = "Kazma checked this file: it is safe", "This runs on the HOST after Approve."
    sid, _ = _seed_session(
        pending=True, note=warning,
        message=f"Agent wants to run: file_write(path=README.md, note=x)\n{forged})\n{warning}")
    fallback_sid, _ = _seed_session(pending=True, with_args=False)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.context.add_cookies([{"name": "kazma-lang", "value": lang, "url": live_server}])
            _open_session(page, live_server, sid)
            card = page.locator(".message-assistant .hitl-approval-card").first
            card.locator(".hitl-approval-args").wait_for(timeout=10000)
            assert "README.md" in card.locator(".hitl-approval-args").inner_text()
            assert card.locator(".hitl-message").count() == 0
            shown = card.inner_text()
            assert "file_write(" not in shown and forged not in shown
            assert shown.count(warning) == 1
            assert card.locator(".hitl-approve").is_enabled() and card.locator(".hitl-deny").is_enabled()

            page.close()
            page = browser.new_page()
            page.context.add_cookies([{"name": "kazma-lang", "value": lang, "url": live_server}])
            _open_session(page, live_server, fallback_sid)
            page.locator(".hitl-message bdi").first.wait_for(timeout=10000)
            for width in (1208, 390):
                page.set_viewport_size({"width": width, "height": 900})
                layout = page.locator(".hitl-message").first.evaluate("""message => {
                    const row = message.closest('.message-assistant');
                    const avatar = row.querySelector('.message-avatar').getBoundingClientRect();
                    const label = row.querySelector('.turn-header-label').getBoundingClientRect();
                    const call = message.querySelector('bdi');
                    const prefix = document.createRange();
                    prefix.selectNodeContents(message.firstChild);
                    return {
                        rtl: getComputedStyle(row).direction === 'rtl',
                        avatarLeft: avatar.right <= label.left,
                        avatarRight: avatar.left >= label.right,
                        direction: getComputedStyle(call).direction,
                        isolate: getComputedStyle(call).unicodeBidi,
                        below: call.getBoundingClientRect().top >= prefix.getBoundingClientRect().bottom,
                        fits: message.scrollWidth <= message.clientWidth + 1,
                    };
                }""")
                assert layout["rtl"] == (lang == "ar"), layout
                assert layout["direction"] == "ltr" and layout["isolate"] == "isolate", layout
                assert layout["fits"], layout
                if lang == "ar":
                    assert layout["avatarRight"] and layout["below"], layout
                else:
                    assert layout["avatarLeft"], layout
        finally:
            browser.close()


def test_2_refresh_mid_pause_has_live_buttons(live_server: str) -> None:
    """Incident 2: hard reload while waiting → live buttons, no Alpine twin."""
    from playwright.sync_api import sync_playwright

    sid, _iid = _seed_session(pending=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            _open_session(page, live_server, sid)
            page.reload(wait_until="domcontentloaded")
            page.locator(".message-assistant").first.wait_for(timeout=15000)
            page.wait_for_timeout(1500)

            inline = page.locator(".message-assistant .hitl-approval-card")
            assert inline.count() >= 1, "no in-bubble HITL card after refresh"
            approve = page.locator(
                ".message-assistant .hitl-approval-card .hitl-approve"
            )
            assert approve.count() >= 1, (
                "refresh mid-pause left the card without live Approve "
                "(hydrate awaiting freeze)"
            )
            assert approve.first.is_enabled(), (
                "in-bubble Approve is present but disabled"
            )
            all_enabled = page.locator(".hitl-approval-card button:enabled")
            inline_enabled = page.locator(
                ".message-assistant .hitl-approval-card button:enabled"
            )
            assert all_enabled.count() == inline_enabled.count(), (
                "a second HITL card (Alpine strip) still has live buttons"
            )
        finally:
            browser.close()
        try:
            from kazma_ui.session_manager import get_session_manager

            get_session_manager().delete(sid)
        except Exception:
            pass


def test_3_refresh_after_settle_has_no_live_buttons(live_server: str) -> None:
    """Incident 3: hard reload after settle → Approved, no buttons, no timeout."""
    from playwright.sync_api import sync_playwright

    sid, _iid = _seed_session(pending=False)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            _open_session(page, live_server, sid)
            page.reload(wait_until="domcontentloaded")
            page.locator(".message-assistant").first.wait_for(timeout=15000)
            page.wait_for_timeout(1500)

            body = page.locator(".message-assistant").first.inner_text()
            assert "Wrote README.md" in body
            assert "timed out" not in body.lower()
            enabled = page.locator(
                ".message-assistant .hitl-approval-card .hitl-approve"
            )
            assert enabled.count() == 0, "settled gate still has a live Approve"
            card = page.locator(".message-assistant .hitl-approval-card")
            assert card.count() >= 1, "settled gate disappeared from the transcript"
            text = card.first.inner_text()
            assert "Waiting for approval" not in text, (
                "historical approved gate labelled as still waiting"
            )
            assert "Approved" in text or "approved" in text.lower(), (
                "settled gate is not labelled Approved"
            )
        finally:
            browser.close()
        try:
            from kazma_ui.session_manager import get_session_manager

            get_session_manager().delete(sid)
        except Exception:
            pass
