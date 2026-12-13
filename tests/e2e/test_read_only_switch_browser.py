"""The Read-only pill in the capacity bar, in English and in Arabic.

Option D puts Read-only first, immediately before Plan in visual and keyboard
order. Its name and hint still come from the catalog.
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
            order = """() => {
                const groups = [...document.querySelectorAll('#capacity-bar > .capacity-group')];
                const plan = groups.findIndex(g => g.querySelector('[data-cap="/plan on"]'));
                const ro = groups.findIndex(g => g.querySelector('#read-only-switch'));
                return ro === 0 && plan === ro + 1;
            }"""
            assert page.evaluate(order)
            # Plant the former order, then restore the same nodes and listeners.
            swap = "el => el.parentElement.before(el.parentElement.nextElementSibling)"
            pill.evaluate(swap)
            assert not page.evaluate(order)
            page.locator('[data-cap="/plan on"]').evaluate(swap)
            assert page.evaluate(order)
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


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [390, 1280])
def test_capacity_commands_leave_the_draft_alone(harness: Harness, lang: str, width: int) -> None:
    """Every rendered command leaves the next message, selection and uploads intact."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            _hide_wall(page)
            page.set_viewport_size({"width": width, "height": 844})
            draft = "Draft for tomorrow" if lang == "en" else "مسودة للغد"
            field = page.locator("#chat-input")
            sent = []
            uploads = []
            binary = {"id": "sample-id", "filename": "example.bin",
                      "kind": "file", "mime": "application/octet-stream"}

            def stream(route):
                sent.append(route.request.post_data_json)
                route.fulfill(content_type="text/event-stream",
                              body='event: done\ndata: {"content":"OK"}\n\n')

            page.route("**/api/chat/stream", stream)
            page.route("**/api/chat/upload", lambda route: uploads.append(route))
            commands = page.locator("[data-cap]").evaluate_all("els => els.map(el => el.dataset.cap)")
            assert "/plan on" in commands and "/unrestricted off" in commands
            # On desktop the original pressed button is itself the off action.
            # Phones share one chip for aliases such as Long and Mission.
            pairs = page.locator("[data-off-command]").evaluate_all(
                "els => els.map(el => [el.dataset.cap, el.dataset.offCommand])")
            if width <= 820:
                pairs = [(None, value) for value in dict.fromkeys(off for _, off in pairs)]
            off = [value for _, value in pairs]
            snapshot = {"ok": True, "max_iterations": 77}
            page.route("**/api/chat/capacity?*", lambda r: r.fulfill(json=snapshot))
            for index, command in enumerate(commands + off):
                chip = index >= len(commands)
                if chip:
                    snapshot.update(preset="unrestricted" if command == "/unrestricted off" else "long",
                                    long_active=True, plan_active=True, yolo_active=True)
                    page.evaluate("() => KazmaChat.refreshCapacity()")
                    source = pairs[index - len(commands)][0]
                    target = (f'#active-modes [data-cap="{command}"]' if source is None
                              else f'.capacity-pill[data-cap="{source}"][aria-pressed=true]')
                    page.locator(target).wait_for()
                field.fill(draft)
                with page.expect_request("**/api/chat/upload"):
                    page.locator("#file-input").set_input_files([
                        {"name": "sample.txt", "mimeType": "text/plain", "buffer": b"example"},
                        {"name": binary["filename"], "mimeType": binary["mime"], "buffer": b"\x00\x01"},
                    ])
                page.locator('[data-attach-key="text"]').wait_for()
                assert len(uploads) == 1
                if index != 1:
                    uploads.pop().fulfill(json=binary)
                    page.locator('[data-attach-key="up:sample-id"]').wait_for()
                field.evaluate("el => el.setSelectionRange(1, 5, 'backward')")
                chips = page.locator("#chat-attachments")
                before = chips.inner_html()
                assert ("is-uploading" in before) == (index == 1)
                with page.expect_response("**/api/chat/stream", timeout=5000):
                    if width <= 820 and not chip:
                        page.locator("#chat-add").click()
                    page.locator(target if chip else f'[data-cap="{command}"]').click()
                assert len(sent) == 1
                body = sent.pop()
                assert body["message"] == command
                assert not body.get("text_attachment") and not body.get("attachments")
                assert field.input_value() == draft
                assert field.evaluate("el => [el.selectionStart, el.selectionEnd, el.selectionDirection]") == [
                    1, 5, "backward"]
                assert chips.inner_html() == before
                if uploads:
                    uploads.pop().fulfill(json=binary)
                    page.locator('[data-attach-key="up:sample-id"]').wait_for()
                with page.expect_response("**/api/chat/stream"):
                    page.locator("#send-btn").click()
                page.locator("#send-btn:not(.stop-mode)").wait_for()
                assert len(sent) == 1
                body = sent.pop()
                assert body["message"] == draft
                assert body["text_attachment"] == {"name": "sample.txt", "text": "example"}
                assert body["attachments"] == [binary]
                assert not field.input_value() and not chips.is_visible()

            # Hold an ordinary turn open. A mode must not abort or steer it.
            # The POST is intercepted, so its real server status would say idle.
            held = []
            page.route("**/api/chat/sessions/*/status", lambda r: r.fulfill(json={"generating": bool(held)}))
            page.route("**/api/chat/stream", lambda route: held.append(route))
            field.fill(draft)
            with page.expect_request("**/api/chat/stream"):
                page.locator("#send-btn").click()
            page.locator("#send-btn.stop-mode").wait_for()
            field.fill(draft)
            if width <= 820:
                page.locator("#chat-add").click()
            page.locator('[data-cap="/plan on"]').click()
            assert field.input_value() == draft
            assert page.locator("#send-btn.stop-mode").is_visible()
            assert len(held) == 1, [r.request.post_data_json for r in held]
            page.unroute("**/api/chat/sessions/*/status")
            held[0].fulfill(content_type="text/event-stream", body='event: done\ndata: {"content":"OK"}\n\n')
            page.locator("#send-btn:not(.stop-mode)").wait_for()
            assert len(held) == 1 and field.input_value() == draft
        finally:
            browser.close()


_REACHABLE = """el => {
  const box = el.getBoundingClientRect();
  const style = getComputedStyle(el);
  const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
  return style.visibility === 'visible' && style.opacity !== '0' && box.width > 0 && box.height > 0
      && box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight
      && (!el.matches('button') || (box.height >= 44 && box.width >= 44))
      && el.contains(hit);
}"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_phone_capacity_after_closing_add(harness: Harness, lang: str) -> None:
    """12 Dec: only the switches move. Every active mode still has a visible off action."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            _hide_wall(page)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_viewport_size({"width": 320, "height": 568})
            snap = {"ok": True, "preset": "long", "long_active": True, "max_iterations": 77,
                    "plan_active": True, "yolo_active": True}
            page.route("**/api/chat/capacity?*", lambda r: r.fulfill(json=snap))
            page.evaluate("() => KazmaChat.refreshCapacity()")
            page.wait_for_function("() => document.querySelector('#capacity-status').textContent.includes('77')")
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.wait_for_function("() => document.querySelector('.sidebar').getBoundingClientRect().right <= 0 "
                                   "|| document.querySelector('.sidebar').getBoundingClientRect().left >= innerWidth")
            page.screenshot(path=str(_SHOTS / f"phone-{lang}.png"))
            page.locator("#chat-add").click()
            page.locator("#read-only-switch").wait_for()
            page.screenshot(path=str(_SHOTS / f"add-{lang}.png"))
            page.locator("#read-only-switch").click()
            page.locator("#chat-add-sheet").wait_for(state="hidden")
            page.wait_for_function("() => document.activeElement.id === 'chat-add'")
            page.evaluate("""() => {
              Alpine.store('agent').connectionStatus = 'disconnected';
              Alpine.store('notifications').items = [
                {id: 'sample', subsystem: 'llm-fallback:example', severity: 'WARN', title: 'A → B'}];
            }""")
            active = page.locator('#chat-add-sheet .capacity-pill[aria-pressed="true"]')
            labels = active.all_text_contents()
            assert len(labels) == 5
            for label in labels:
                assert label in page.locator("#active-modes").inner_text()
            chips = page.locator("#active-modes button")
            page.screenshot(path=str(_SHOTS / f"modes-{lang}.png"))
            assert chips.count() == 4  # Long and Mission share one off action.
            controls = [*chips.all(), *[page.locator(sel) for sel in (
                "#capacity-status", "#session-cost", "#session-tokens", "#context-size",
                ".chat-offline", ".chat-fallback", "#send-btn", "#chat-add")]]
            for control in controls:
                assert control.evaluate(_REACHABLE), control
                control.evaluate("el => el.style.visibility = 'hidden'")
                assert not control.evaluate(_REACHABLE)
                control.evaluate("el => el.style.removeProperty('visibility')")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator("[data-release-read-only]").click()
            assert _pill(page).get_attribute("aria-pressed") == "false"
            snap.update(preset="unrestricted")
            page.evaluate("() => KazmaChat.refreshCapacity()")
            page.locator('#active-modes [data-cap="/unrestricted off"]').wait_for()
            assert page.locator('#active-modes [data-cap="/unrestricted off"]').evaluate(_REACHABLE)
            assert not errors
        finally:
            browser.close()
