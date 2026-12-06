"""A reply given without the model closes its turn at once (2026-09-28).

``/replay`` typed in the live web chat painted its answer, and the turn's
header kept saying "Kazma is thinking..." for about ten seconds, until the
reconciler read the server: the instant replies' ``done`` frame carried no
``content``, and the client closes a turn from it. The static gate is
``tests/test_instant_reply_frames.py``; this is the behaviour in a browser.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

#: How long the test waits for the turn to close. Not the measure: a 3 s
#: window flaked on a loaded CI runner (``/research``, 2026-12-06). What is
#: measured is the cause -- no read of the server's state (the reconciler's
#: and the idle watchdog's ``/status`` and ``/messages``) started between
#: the answer and the close, so the done frame closed it.
CLOSE_WAIT_MS = 20000

#: The reads that close a turn from the server's state, not from its frames.
_RESYNC_READS = (
    "() => performance.getEntriesByType('resource').filter(e =>"
    r" /\/api\/chat\/sessions\/[^/]+\/(status|messages)(\?|$)/.test(e.name))"
    ".map(e => e.startTime)"
)

_LAST_HEADER = (
    "() => { const hs = document.querySelectorAll('.turn-header');"
    " return hs.length ? hs[hs.length - 1].innerText : ''; }"
)


@pytest.fixture
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


@pytest.mark.parametrize("command", ["/replay", "/research"])
def test_an_instant_reply_closes_its_turn_promptly(harness: Harness, command: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        try:
            pg = context.new_page()
            pg.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
            pg.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            box = pg.locator("#chat-input, textarea").first
            box.fill(command)
            box.press("Enter")
            # The answer arrives...
            pg.wait_for_function(
                "() => /saved|Usage/.test((document.querySelector('#chat-messages, .chat-messages')"
                " || document.body).innerText) && (window.__answerAt = performance.now())",
                timeout=15000,
            )
            # ...and its turn is closed by its own done frame, not by the
            # reconciler: no read of the server's state began in between.
            pg.wait_for_function(
                f"() => !/thinking/i.test(({_LAST_HEADER})())"
                f" && /completed/i.test(({_LAST_HEADER})())"
                " && (window.__closedAt = performance.now())",
                timeout=CLOSE_WAIT_MS,
            )
            answered, closed = pg.evaluate("() => [window.__answerAt, window.__closedAt]")
            between = [t for t in pg.evaluate(_RESYNC_READS) if answered <= t <= closed]
            assert not between, (
                f"the turn closed {closed - answered:.0f} ms after the answer, after the server's state "
                f"was read at {[round(t - answered) for t in between]} ms: the reconciler closed it")
        finally:
            context.close()
            browser.close()
