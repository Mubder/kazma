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


def _open(p, harness: Harness, lang: str, *, width: int | None = None):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": width or 1280, "height": 844 if width else 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    page.route("**/api/setup/status", lambda r: r.fulfill(json={"ready": True}))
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
                const groups = [...document.querySelectorAll('#capacity-bar .chat-mode-options > .capacity-group')];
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
        browser, page = _open(p, harness, lang, width=width)
        try:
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
            snapshot = {"ok": True, "max_iterations": 77, "plan_allowed": True, "long_allowed": True,
                        "yolo_allowed": True, "unrestricted_allowed": True}
            page.route("**/api/chat/capacity?*", lambda r: r.fulfill(json=snapshot))
            page.evaluate("() => KazmaChat.refreshCapacity()")
            page.wait_for_function("() => document.querySelector('#capacity-status').textContent.includes('77')")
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
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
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


def _prove_present(page, selector: str) -> None:
    """Plant a missing button for every action, including the phone's off chips."""
    button = page.locator(selector)
    button.wait_for(state="visible")
    from playwright.sync_api import expect

    expect(button).to_be_enabled()
    page.wait_for_function("() => document.getAnimations().every(a => "
                           "!(a instanceof CSSTransition) || a.playState !== 'running')")
    assert button.evaluate(_REACHABLE), (selector, button.bounding_box(), button.evaluate(
        """el => { const b = el.getBoundingClientRect();
        return document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)?.className; }"""))
    mask = page.add_style_tag(content=f"{selector} {{ display: none !important }}")
    assert not button.evaluate(_REACHABLE), selector
    mask.evaluate("node => node.remove()")


def _fake_microphone(page) -> None:
    # The template starts unavailable. Only a current capacity grant can
    # expose these controls, after voice.js publishes its keyboard handlers.
    page.wait_for_function("""() => typeof window.KazmaVoice?.startRecording === 'function' &&
        typeof window.KazmaVoice.stopRecording === 'function' &&
        document.querySelector('#voice-btn:not([data-unavailable])') !== null""")
    # Use the real press and release handlers without opening a device.
    page.evaluate("""() => {
        navigator.mediaDevices.getUserMedia = async () => {
            window.released = false;
            return {getTracks: () => [{stop() { window.released = true; }}]};
        };
        window.MediaRecorder = class {
            static isTypeSupported() { return true; }
            start() {}
            stop() { this.onstop(); }
        };
    }""")


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [390, 1280])
def test_mic_keyboard_hold_during_sheet_open(harness: Harness, lang: str, width: int) -> None:
    """Take focus as soon as Add paints, before its queued initial focus."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, width=width)
        try:
            _fake_microphone(page)
            page.evaluate("""() => {
                const mic = document.querySelector('#voice-btn');
                const observer = new MutationObserver(() => {
                    if (!mic.getClientRects().length) return;
                    observer.disconnect();
                    mic.focus();
                    Alpine.nextTick(() => { window.focusSettled = true; });
                });
                observer.observe(document.querySelector('#chat-add-sheet'),
                    {attributes: true, subtree: true});
            }""")
            page.locator("#chat-add").click()
            page.wait_for_function("() => window.focusSettled")
            mic = page.locator("#voice-btn")
            assert mic.evaluate("el => document.activeElement === el")
            mic.hover()
            page.keyboard.down("Space")
            page.locator("#voice-btn.is-recording").wait_for()
            # A pointer leaving the button as the panel reflows isn't Space up.
            page.mouse.move(0, 0)
            assert mic.evaluate("el => el.classList.contains('is-recording')")
            page.keyboard.up("Space")
            page.wait_for_function("() => window.released && !document.querySelector('#voice-btn.is-recording')")
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("width", [390, 1280])
def test_mode_round_trips_and_grants(harness: Harness, lang: str, width: int, monkeypatch) -> None:
    """Real command responses and reads. No optimistic toggles or stale offers."""
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("KAZMA_ALLOW_YOLO", "1")
    monkeypatch.setenv("KAZMA_PLAN_MODE", "1")
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, width=width)
        try:
            path = "**/api/chat/capacity?*"

            def open_modes():
                if width == 390:
                    page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
                    page.locator("#chat-add").click()
                    page.locator("#chat-add-sheet").wait_for()

            def tap(command, *, hold=False):
                open_modes()
                selector = f'.capacity-pill[data-cap="{command}"]'
                _prove_present(page, selector)
                with page.expect_request(path):
                    page.locator(selector).click()
                page.locator("#send-btn:not(.stop-mode)").wait_for()
                if width == 390:
                    page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
                if not hold:
                    expect(page.locator(selector)).to_be_enabled()

            page.locator("#chat-add").click()
            for selector in ("#attach-btn", "#voice-btn", "#voice-live-btn"):
                _prove_present(page, selector)
            _fake_microphone(page)
            mic = page.locator("#voice-btn")
            mic.focus()
            expect(mic).to_be_focused()
            page.keyboard.down("Space")
            page.locator("#voice-btn.is-recording").wait_for()
            page.keyboard.up("Space")
            page.wait_for_function("() => window.released && !document.querySelector('#voice-btn.is-recording')")
            # A short press gives a dismissible hint over the budget.
            page.locator(".toast").first.wait_for()
            page.keyboard.press("Escape")
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
            # The overlay consumes the first Escape. The second clears the hint.
            page.keyboard.press("Escape")
            page.locator(".toast").first.wait_for(state="hidden")
            page.locator("#chat-add").click()
            with page.expect_file_chooser():
                page.locator("#attach-btn").click()
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
            # Stop while permission is pending. A late grant must release the
            # track without attaching it to this chat (or starting another).
            page.route("**/api/voice/livekit/**", lambda r: r.fulfill(json={"enabled": False}))
            page.evaluate("""() => {
                const Native = window.WebSocket;
                window.WebSocket = class extends Native {
                    constructor(url, ...args) {
                        if (!url.endsWith('/ws/voice')) return new Native(url, ...args);
                        const socket = {readyState: Native.OPEN, send() {},
                            close() { socket.readyState = Native.CLOSED; socket.onclose(); }};
                        queueMicrotask(() => socket.onopen());
                        return socket;
                    }
                };
                navigator.mediaDevices.getUserMedia = () => new Promise(resolve => {
                    window.lateGrant = () => resolve({
                        getTracks: () => [{stop() { window.lateRelease = true; }}]
                    });
                });
                window.AudioContext = class {
                    constructor() { window.micAttached = true; }
                };
            }""")
            page.locator("#chat-add").click()
            page.locator("#voice-live-btn").click()
            page.wait_for_function("() => KazmaVoice.isStreaming() && !!window.lateGrant")
            page.keyboard.press("Escape")
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
            page.keyboard.press("Escape")
            _prove_present(page, "#voice-live-stop")
            page.locator("#voice-live-stop").click()
            page.locator("#voice-live-stop").wait_for(state="hidden")
            page.evaluate("window.lateGrant()")
            assert page.evaluate("() => !!window.lateRelease && !window.micAttached && !KazmaVoice.isStreaming()")
            page.keyboard.press("Escape")
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
            for pressed in ("true", "false"):
                _prove_present(page, "#chat-memory-choice")
                page.locator("#chat-memory-choice").click()
                expect(page.locator("#chat-memory-choice")).to_have_attribute("aria-pressed", pressed)
                page.wait_for_function("() => !KazmaChat.holdsFirstTurn()")

            open_modes()
            _prove_present(page, "#read-only-switch")
            read = page.locator("#read-only-switch")
            read.click()
            expect(read).to_have_attribute("aria-pressed", "true")
            if width == 390:
                page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
                _prove_present(page, "[data-release-read-only]")
                page.locator("[data-release-read-only]").click()
            else:
                read.click()
            expect(read).to_have_attribute("aria-pressed", "false")

            modes = page.locator(".capacity-pill[data-cap]").evaluate_all(
                "buttons => buttons.map(b => [b.dataset.cap, b.dataset.offCommand])")
            assert {cmd for cmd, _ in modes} == {"/long on", "/long mission", "/plan on", "/yolo", "/unrestricted"}
            for command, off in modes:
                button = page.locator(f'.capacity-pill[data-cap="{command}"]')
                page.evaluate("""() => {
                    const fetch = window.fetch;
                    const held = new Promise(resolve => { window.releaseBudget = () => {
                        window.fetch = fetch;
                        resolve();
                    }; });
                    window.fetch = async (...args) => {
                        const response = await fetch(...args);
                        if (String(args[0]).includes('/api/chat/capacity?')) await held;
                        return response;
                    };
                }""")
                tap(command, hold=True)
                # The stream has finished but the GET is still on the wire.
                # Before the fix both Long aliases sent ON a second time.
                expect(button).to_be_disabled()
                page.evaluate("releaseBudget()")
                expect(button).to_have_attribute("aria-pressed", "true")
                expect(button).to_be_enabled()
                _prove_present(page, "#capacity-status")
                page.reload(wait_until="domcontentloaded")
                expect(button).to_have_attribute("aria-pressed", "true")
                with page.expect_request("**/api/chat/stream") as sent:
                    if width == 390:
                        selector = f'#active-modes [data-cap="{off}"]'
                        _prove_present(page, selector)
                        page.locator(selector).click()
                    else:
                        tap(command)
                assert sent.value.post_data_json["message"] == off
                expect(button).to_have_attribute("aria-pressed", "false")
                page.locator("#send-btn:not(.stop-mode)").wait_for()

            tap("/unrestricted")
            unrestricted = page.locator('.capacity-pill[data-cap="/unrestricted"]')
            expect(unrestricted).to_have_attribute("aria-pressed", "true")
            page.evaluate("window.savedRow = KazmaChat.currentSessionId()")
            page.locator(".header-new-chat").click()
            expect(unrestricted).to_have_attribute("aria-pressed", "false")
            expect(page.locator("#capacity-status")).not_to_have_text("—")
            page.wait_for_function("""() => [...document.querySelectorAll('.session-item')].some(
                item => item.dataset.sessionId === window.savedRow)""")
            page.evaluate("""() => [...document.querySelectorAll('.session-item')].find(
                item => item.dataset.sessionId === window.savedRow).click()""")
            expect(unrestricted).to_have_attribute("aria-pressed", "true")
            open_modes()
            _prove_present(page, ".capacity-reset")
            page.locator(".capacity-reset").click()
            expect(page.locator('.capacity-pill[aria-pressed="true"]')).to_have_count(0)
            monkeypatch.setenv("KAZMA_ALLOW_YOLO", "0")
            monkeypatch.setenv("KAZMA_PLAN_MODE", "0")
            from kazma_core.spaces import features

            monkeypatch.setattr(features, "feature_refusal", lambda key: "off" if key == "images_voice" else None)
            with page.expect_response(path):
                page.reload(wait_until="domcontentloaded")
            open_modes()
            page.locator('[data-cap="/long on"]').wait_for()
            if width != 390:
                page.locator("#chat-add").click()
            page.locator("#attach-btn").wait_for()
            for selector in ("#voice-btn", "#voice-live-btn"):
                expect(page.locator(selector)).to_be_hidden()
            for cmd in ("/plan on", "/yolo", "/unrestricted"):
                expect(page.locator(f'.capacity-pill[data-cap="{cmd}"]')).to_be_hidden()
            assert page.evaluate("() => !KAZMA_SLASH_COMMANDS.some(c => "
                                 "['/yolo','/unrestricted','/long yolo','/plan on'].includes(c.cmd))")
        finally:
            browser.close()



@pytest.mark.parametrize("lang", ["en", "ar"])
def test_active_chip_follows_its_current_label(harness: Harness, lang: str) -> None:
    """Both aliases share one off command. Keep the node and refresh both names."""
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang, width=390)
        try:
            first = page.locator('[data-cap="/long on"]')
            second = page.locator('[data-cap="/long mission"]')
            before = first.text_content().strip()
            after = second.text_content().strip()
            assert before and after and before != after
            snap = {"ok": True, "preset": "long", "long_active": True, "long_allowed": True,
                    "max_iterations": 73}
            page.route("**/api/chat/capacity?*", lambda r: r.fulfill(json=snap))
            second.evaluate("el => { window.otherAlias = el; el.remove(); }")
            page.evaluate("KazmaChat.refreshCapacity()")
            chip = page.locator('#active-modes [data-cap="/long off"]')
            expect(chip).to_have_text(before + " ×")
            chip.focus()
            chip.evaluate("el => { window.firstChip = el; }")
            first.evaluate("el => el.replaceWith(window.otherAlias)")
            snap["max_iterations"] = 74
            page.evaluate("KazmaChat.refreshCapacity()")
            expect(page.locator("#capacity-status")).to_contain_text("74")
            assert chip.evaluate("el => el === window.firstChip")
            expect(chip).to_be_focused()
            expect(chip).to_have_text(after + " ×")
            label = page.locator("#active-modes").get_attribute("data-off")
            expect(chip).to_have_accessible_name(label.replace("{mode}", after))
        finally:
            browser.close()
