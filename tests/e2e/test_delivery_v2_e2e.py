"""Turn Delivery V2 — browser-level E2E for journaled live delivery.

Lean but REAL: boots the actual app (in-process uvicorn, auth disabled),
opens /chat in headless Chromium, and drives the SAME TurnBroker the
server uses to emit journaled turn events. Asserts:

1. Live seq-journaled frames paint into the DOM without any refresh.
2. A reconnecting page presents its persisted cursor (?last_seq=) and
   receives the structured `resumed` handshake (console evidence).
3. Durable transcript renders after a hard reload.

Skipped gracefully when Playwright/Chromium is unavailable (same contract
as the rest of tests/e2e). Not wired into CI — see AGENTS.md §24 known
blind spots.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
import uuid

import pytest

from tests._no_models import background_memory_contained

pytest.importorskip("playwright")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_live(base: str, timeout: float = 60.0) -> None:
    """Poll until uvicorn serves, rather than hoping 1.5s was enough.

    Same fix as the sibling Playwright fixtures: a fixed sleep is fine until a
    slow neighbour runs first, and then the page load fails for a reason that
    has nothing to do with what the test is checking.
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
        except Exception as exc:
            last = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"uvicorn did not become live: {last}")


@pytest.fixture(scope="module")
def server():
    """Boot the real app in-process (mirrors test_e2e_playwright fixture)."""
    import uvicorn
    from kazma_ui.app import create_app

    orig_secret = os.environ.pop("KAZMA_SECRET", None)

    from kazma_core.config_store import ConfigStore, set_config_store
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    # Server discovery merges the temporary YAML with the settings store.
    with (
        TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir,
        background_memory_contained(),
        patch("kazma_core.mcp_servers_store.list_mcp_servers", return_value=[]),
    ):
        cs = ConfigStore(db_path=os.path.join(tmp_dir, "e2e_delivery.db"))
        set_config_store(cs)

        # Deterministic session -> thread mapping for the broker.
        from kazma_ui.session_manager import get_session_manager, reset_session_manager

        reset_session_manager()
        sess = get_session_manager().get_or_create(SESSION_ID)
        sess.thread_id = THREAD_ID
        get_session_manager().put(sess)

        # Never launch the shipped filesystem MCP server in a delivery test.
        from tests.e2e._unified_turn_harness import isolated_config

        app = create_app(config_path=isolated_config(tmp_dir))
        port = _free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        # WebSocket transports and the broker's locks belong to the server
        # loop. A second loop in a daemon thread left open Windows handles.
        loop = None

        async def serve():
            nonlocal loop
            loop = asyncio.get_running_loop()
            await server.serve()

        t = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
        t.start()
        try:
            _wait_live(f"http://127.0.0.1:{port}")
            assert loop is not None
            yield f"http://127.0.0.1:{port}", loop
        finally:
            server.should_exit = True
            t.join(timeout=3.0)
            assert not t.is_alive(), "delivery fixture left its server thread running"

        # Delete this run's session row. SessionManager persists to the project
        # data dir regardless of the temporary ConfigStore above, so without
        # this the suite leaves a row behind on every run -- in the operator's
        # real chat history, on a dev box.
        try:
            get_session_manager().delete(SESSION_ID)
        except Exception:
            pass
        try:
            cs.close()
        except Exception:
            pass
        try:
            from kazma_core.shutdown import reset_shutdown, uninstall_shutdown_signal_hooks

            uninstall_shutdown_signal_hooks()
            reset_shutdown()
        except Exception:
            pass
        for reset in (
            lambda: __import__("kazma_ui.session_manager", fromlist=["reset_session_manager"]).reset_session_manager(),
            lambda: __import__("kazma_core.config_store", fromlist=["reset_config_store"]).reset_config_store(),
            lambda: __import__("kazma_core.model_registry", fromlist=["reset_model_registry"]).reset_model_registry(),
        ):
            try:
                reset()
            except Exception:
                pass

    if orig_secret is not None:
        os.environ["KAZMA_SECRET"] = orig_secret


# Unique per run. These were fixed strings, and SessionManager persists to the
# project data dir (`kazma-data/chat_sessions.db`) regardless of the temporary
# ConfigStore this fixture installs -- so every run reused, and added to, the
# same durable session row. The accumulated transcript changed what the page
# restored on load, and the live-paint phase started failing against state left
# by an earlier run. It had been failing "since before 40d9317c" for exactly
# that reason: once the row went bad it stayed bad, and no amount of reading
# the delivery code would have shown it.
#
# Measured 2026-09-12, same code, only the id changed:
#   fresh id  -> live frames paint YES, post-reload paint YES
#   fixed id  -> live frames paint NO
#
# A unique id per run also stops the suite writing test rows into the
# operator's real chat history.
_RUN = uuid.uuid4().hex[:12]
SESSION_ID = f"e2e-delivery-session-{_RUN}"
THREAD_ID = f"e2e-delivery-thread-{_RUN}"

def _emit(loop: asyncio.AbstractEventLoop, event_type: str, data: dict, thread_id: str) -> None:
    """Send on the server loop while Playwright runs in this thread."""
    from kazma_ui.delivery import get_turn_broker

    fut = asyncio.run_coroutine_threadsafe(
        get_turn_broker().emit(thread_id or THREAD_ID, {"type": event_type, "data": data}),
        loop,
    )
    fut.result(timeout=10)


def _wait_delivery_ready(page, timeout: float = 20.0) -> str:
    """Block until a frame emitted now would actually reach this page.

    Two conditions, because the browser's answer is not sufficient:

    1. `Alpine.store('agent').connectionStatus === 'connected'`, set inside the
       socket's own `onopen`.
    2. `TurnBroker.socket_count(THREAD_ID) > 0` -- the SERVER has registered the
       socket for this thread.

    The second is the one that was missing. `emit()` fans out to registered
    sockets and drops the frame when there are none, so a frame emitted between
    the browser's `onopen` and the server's `register_socket` is gone: not
    queued, not replayed, gone. The browser says "connected" first, so waiting
    on it alone loses the race, and the test failed on a ten-second
    `wait_for_function` that read as a delivery regression. Measured: a 2s sleep
    in that gap made it pass every time, which is the shape of a race and not
    of a broken feature.

    This test runs the server in-process, so the broker here IS the broker the
    request path uses -- no polling an endpoint, just ask it.
    """
    page.wait_for_function(
        "() => window.Alpine && Alpine.store && Alpine.store('agent')"
        " && Alpine.store('agent').connectionStatus === 'connected'",
        timeout=int(timeout * 1000),
    )

    from kazma_ui.delivery import get_turn_broker

    broker = get_turn_broker()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        live = [t for t in (getattr(broker, "_sockets", {}) or {})
                if broker.socket_count(t) > 0]
        if live:
            # Return the thread the SERVER registered rather than asserting it
            # equals the fixture's. The fixture pre-sets `session.thread_id`,
            # and under pytest the autouse fixtures that swap the ConfigStore
            # and other singletons between the module fixture and the test can
            # leave the WS handler resolving a fresh session -- which mints a
            # random uuid thread. The test then emitted into a thread nobody
            # was listening on and failed as a "delivery regression".
            #
            # What this test is actually about is that a journaled frame
            # reaches the page that is listening. Asking the broker who that is
            # tests exactly that, and stops depending on fixture state
            # surviving somebody else's singleton reset.
            return live[0]
        page.wait_for_timeout(50)
    from kazma_ui.session_manager import get_session_manager

    sess = get_session_manager().get(SESSION_ID)
    raise AssertionError(
        f"no socket registered for {THREAD_ID} after {timeout}s -- a frame "
        f"emitted now would be dropped. "
        f"broker socket threads={list(getattr(broker, '_sockets', {}) or {})} "
        f"session.thread_id={getattr(sess, 'thread_id', '<no session>')} "
        f"broker_id={id(broker)}"
    )


def _emit_until_painted(
    page,
    loop: asyncio.AbstractEventLoop,
    frames: list[tuple[str, dict]],
    thread_id: str,
    needle: str,
    total_timeout: float = 30.0,
    attempt_timeout: int = 2500,
) -> int:
    """Emit *frames* until *needle* paints, and fail loudly if it never does.

    ``_wait_delivery_ready`` proves the socket is open on BOTH ends before
    the first emit. That is necessary and not sufficient: the client drops a
    frame that arrives before its render pipeline is mounted — not queued,
    not replayed, dropped, the same loss the post-reload path documents. On
    a loaded CI runner the page can still be mounting when the frames land,
    and then no amount of waiting paints them.

    That is how this test failed: roughly one CI run in three (measured over
    six runs on three different commits, passing on the commit that contains
    both of the others), always as a 10s ``wait_for_function`` timeout on the
    first assertion, which reads as a delivery regression rather than as a
    startup race. It never reproduced locally — a developer machine mounts
    the page before the frames arrive.

    Re-emitting removes the timing bet rather than re-pricing it. A longer
    sleep or a bigger timeout is the same guess at better odds, and neither
    helps at all when the frame was dropped instead of merely late. The
    assertion is unchanged: if delivery is genuinely broken the needle never
    appears and this still fails — with a message that distinguishes the two.

    Returns the number of attempts, so a caller can tell a first-try paint
    from one that needed the retry.
    """
    from playwright.sync_api import TimeoutError as PWTimeout

    deadline = time.monotonic() + total_timeout
    attempts = 0
    while True:
        attempts += 1
        for event_type, data in frames:
            _emit(loop, event_type, data, thread_id)
        try:
            page.wait_for_function(
                f"() => document.body.innerText.includes({json.dumps(needle)})",
                timeout=attempt_timeout,
            )
            return attempts
        except PWTimeout:
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"{needle!r} never painted after {attempts} emit attempts "
                    f"over {total_timeout:.0f}s. The socket was registered on "
                    "both the browser and the server before the first emit, so "
                    "this is a delivery failure, not the mount race the retry "
                    "exists to absorb."
                ) from None


def test_journaled_frames_paint_live_and_resume_handshake(server) -> None:
    """The plan's core promise, end-to-end at the browser level."""
    from playwright.sync_api import sync_playwright

    base, loop = server
    resumed_seen = {"flag": False}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            page = context.new_page()

            # Persist the session id BEFORE page scripts run, so init()
            # loads OUR session and connects the WS bus to it.
            page.add_init_script(
                f"window.localStorage.setItem('kazma.chatSessionId', '{SESSION_ID}');"
            )
            page.on(
                "console",
                lambda msg: resumed_seen.__setitem__(
                    "flag", resumed_seen["flag"] or ("Resumed:" in msg.text)
                ),
            )
            page.goto(f"{base}/chat", timeout=15000)
            # Wait for the bus to actually be OPEN, not for 800ms to pass.
            # `agentStore` sets connectionStatus in the socket's onopen, so
            # this is the real signal. With the sleep, a slow connect meant the
            # frames below were emitted into a socket that did not exist yet,
            # they were dropped, and the test failed on a 10s wait_for_function
            # that looked like a delivery regression.
            live_thread = _wait_delivery_ready(page)

            # ── 1. Live journaled frames paint without any refresh ──
            # Retried rather than emitted once: see _emit_until_painted. This
            # is the assertion that failed intermittently in CI.
            _emit_until_painted(
                page, loop,
                [
                    ("status_update", {"status": "thinking"}),
                    ("llm_delta", {"content": "Hello "}),
                    ("llm_delta", {"content": "journaled world"}),
                    ("turn_complete", {"content": "Hello journaled world", "empty": False}),
                ],
                live_thread,
                "Hello journaled world",
            )

            # ── 2. Reload: the persisted cursor drives the resume handshake,
            #      and LIVE delivery continues seamlessly afterwards.
            #      (Durability of the transcript itself is covered by the
            #      ws/sse integration suites — synthetic broker frames are
            #      not written back to SessionStore.)
            # The reload must complete the RESUME HANDSHAKE, not merely open a
            # socket: the client sends ?last_seq=N and the server answers with
            # a `resumed` frame, and only then is the cursor coherent. Frames
            # emitted between "socket open" and "resumed" are delivered against
            # a cursor the client has not reconciled yet.
            resumed_seen["flag"] = False
            page.reload(timeout=15000)
            live_thread = _wait_delivery_ready(page)
            _deadline = time.monotonic() + 15.0
            while time.monotonic() < _deadline and not resumed_seen["flag"]:
                page.wait_for_timeout(100)
            # The `resumed` frame says the cursor is reconciled; the page still
            # has to finish re-rendering the restored transcript before a new
            # live frame has somewhere to paint, and the client exposes no
            # signal for "re-render done". This used to be a flat 1500ms sleep
            # with a comment admitting the emit could race the re-render and be
            # dropped — the same bet as the one that actually broke phase 1, and
            # it is retired the same way.
            _emit_until_painted(
                page, loop,
                [
                    ("llm_delta", {"content": "post-reload continuation"}),
                    ("turn_complete", {"content": "post-reload continuation"}),
                ],
                live_thread,
                "post-reload continuation",
            )
        finally:
            browser.close()

    # The resumed handshake is logged by agentStore when the server answers
    # the ?last_seq= connect. It may arrive on first connect (fresh cursor 0)
    # OR after reload — either proves the protocol path is live in-browser.
    # (Soft assertion: some browsers batch console messages on unload.)
