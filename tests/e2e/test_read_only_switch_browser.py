"""The Read-only pill in the capacity bar, in English and in Arabic.

It is a capacity pill after Plan, named and tipped from the catalog.
Keyboard reaches it and toggles ``aria-pressed``. Pressed, the send
carries ``read_only``. Released, it does not. Reached by the sidebar.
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
_HINT = {
    "en": "This turn only reads. It does not write or change anything.",
    "ar": "هذه الجولة تقرأ فقط. لا تكتب ولا تغيّر شيئًا.",
}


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
    page.wait_for_function(
        "() => !!window.KazmaChat"
        " && document.getElementById('capacity-bar')?.getAttribute('data-bound') === '1'",
        timeout=20000,
    )
    return browser, page


def _hide_wall(page) -> None:
    # The harness has no model, so the setup wall covers the composer.
    page.evaluate(
        "() => { const w = document.getElementById('setup-wall');"
        " if (w) w.style.display = 'none'; }"
    )


def _answer_stream(page, seen: dict[str, str]) -> None:
    # The page's request is what these tests read. It is answered
    # here, so no turn runs on the server: a turn left running past
    # the test recalled with the real embedder after the test's
    # stubs were gone (CI, 2026-12-09).
    def _grab(route) -> None:
        seen["body"] = route.request.post_data or ""
        route.fulfill(status=200, content_type="text/event-stream", body="")

    page.route("**/api/chat/stream", _grab)


def _send_and_body(page, text: str) -> dict:
    seen: dict[str, str] = {}
    _answer_stream(page, seen)
    page.fill("#chat-input", text)
    page.evaluate("() => window.KazmaChat.sendMessage()")
    for _ in range(200):
        if seen.get("body"):
            break
        page.wait_for_timeout(100)
    assert seen.get("body"), "the send did not leave the page"
    return json.loads(seen["body"])


def _focus_pill(page) -> None:
    page.locator("#chat-input").focus()
    for _ in range(15):
        page.keyboard.press("Tab")
        focused = page.evaluate("() => document.activeElement && document.activeElement.id")
        if focused == "read-only-switch":
            return
    raise AssertionError("Tab did not reach #read-only-switch")


def _pill(page):
    return page.locator("#read-only-switch")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_pill_toggles_and_a_pressed_send_is_read_only(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _SHOTS.mkdir(parents=True, exist_ok=True)
    label = _LABEL[lang]
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            pill = _pill(page)
            assert pill.count() == 1
            assert page.get_by_role("button", name=label, exact=True).count() == 1
            assert page.locator("input#read-only-switch, label.read-only-switch").count() == 0
            assert pill.inner_text().strip() == label
            assert pill.get_attribute("title") == _HINT[lang]
            assert "capacity-pill" in (pill.get_attribute("class") or "")
            assert pill.get_attribute("aria-pressed") == "false"
            assert page.evaluate(
                """() => {
                  const groups = [...document.querySelectorAll('#capacity-bar > .capacity-group')];
                  const plan = groups.findIndex(g => g.querySelector('[data-cap="/plan on"]'));
                  const ro = groups.findIndex(g => g.querySelector('#read-only-switch'));
                  return plan >= 0 && ro === plan + 1;
                }"""
            )
            _hide_wall(page)
            _focus_pill(page)
            page.keyboard.press("Space")
            assert pill.get_attribute("aria-pressed") == "true"
            assert "is-on" in (pill.get_attribute("class") or "")
            page.keyboard.press("Space")
            assert pill.get_attribute("aria-pressed") == "false"
            assert "is-on" not in (pill.get_attribute("class") or "")
            page.keyboard.press("Enter")
            assert pill.get_attribute("aria-pressed") == "true"
            page.locator("#capacity-bar").screenshot(path=str(_SHOTS / f"{lang}.png"))
            prompt = "what day is it?" if lang == "en" else "ما اليوم؟"
            body = _send_and_body(page, prompt)
            assert body.get("read_only") is True
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_released_send_does_not_pin_read_only(harness: Harness, lang: str) -> None:
    """Negative control: the pill off leaves the request without the lock."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            _hide_wall(page)
            pill = _pill(page)
            assert pill.get_attribute("aria-pressed") == "false"
            prompt = "what day is it?" if lang == "en" else "ما اليوم؟"
            body = _send_and_body(page, prompt)
            assert body.get("read_only") is not True
        finally:
            browser.close()
