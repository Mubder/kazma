"""The Read-only switch under the message box, in English and in Arabic.

Its accessible name is its visible label. Checked, the send carries
``read_only``. Unchecked, it does not. Reached by the sidebar.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "read-only-switch"
_LABEL = {"en": "Read-only", "ar": "للقراءة فقط"}


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _open(p, harness: Harness, lang: str):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    page.goto(f"{harness.base}/memory", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("() => !!window.Alpine", timeout=30000)
    page.evaluate(
        "() => document.querySelector('.sidebar .nav-links a[href=\"/chat\"]').click()"
    )
    page.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
    page.locator("#chat-input").wait_for(state="visible", timeout=30000)
    return browser, page


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_switch_name_matches_its_label(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _SHOTS.mkdir(parents=True, exist_ok=True)
    label = _LABEL[lang]
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            box = page.get_by_role("checkbox", name=label)
            assert box.count() == 1
            visible = page.locator("label.read-only-switch").inner_text().strip()
            assert visible == label
            # The harness has no model, so the setup wall covers the composer.
            # Hide it for the shot and the check; the name was read first.
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            page.locator(".composer-chrome").screenshot(path=str(_SHOTS / f"{lang}.png"))
            seen: dict[str, str] = {}

            # The page's request is what these tests read. It is answered
            # here, so no turn runs on the server: a turn left running past
            # the test recalled with the real embedder after the test's
            # stubs were gone (CI, 2026-12-09).
            def _grab(route) -> None:
                seen["body"] = route.request.post_data or ""
                route.fulfill(status=200, content_type="text/event-stream", body="")

            page.route("**/api/chat/stream", _grab)
            box.check()
            page.fill("#chat-input", "what day is it?" if lang == "en" else "ما اليوم؟")
            page.evaluate("() => window.KazmaChat.sendMessage()")
            for _ in range(200):
                if seen.get("body"):
                    break
                page.wait_for_timeout(100)
            assert seen.get("body"), "the send did not leave the page"
            body = json.loads(seen["body"])
            assert body.get("read_only") is True
        finally:
            browser.close()


def test_an_unchecked_send_does_not_pin_read_only(harness: Harness) -> None:
    """Negative control: the switch off leaves the request without the lock."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, "en")
        try:
            seen: dict[str, str] = {}

            # The page's request is what these tests read. It is answered
            # here, so no turn runs on the server: a turn left running past
            # the test recalled with the real embedder after the test's
            # stubs were gone (CI, 2026-12-09).
            def _grab(route) -> None:
                seen["body"] = route.request.post_data or ""
                route.fulfill(status=200, content_type="text/event-stream", body="")

            page.route("**/api/chat/stream", _grab)
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            page.fill("#chat-input", "what day is it?")
            page.evaluate("() => window.KazmaChat.sendMessage()")
            for _ in range(200):
                if seen.get("body"):
                    break
                page.wait_for_timeout(100)
            assert seen.get("body")
            body = json.loads(seen["body"])
            assert body.get("read_only") is not True
        finally:
            browser.close()
