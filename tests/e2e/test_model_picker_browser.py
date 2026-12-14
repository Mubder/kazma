"""The chat's model picker and this chat's thinking level (owner, UI note 3).

A button names the provider and the model; its menu lists the models
grouped by provider. Beside it, an effort menu for THIS chat only, shown for
the models whose levels Kazma knows: DeepSeek (Default, Off, Low, High, Max)
and Qwen (Default, Off); none for another provider. The chosen level goes
with the chat's next turn as ``reasoning`` (the server's half:
``tests/test_chat_effort_per_chat.py``).

The model list is the page's own read of ``/api/models/options``, answered
here with two providers so no provider is called. English and Arabic,
reached by the sidebar.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "model-picker"
_ALL = ["default", "off", "low", "high", "max"]
_OPTIONS = {
    "default": "deepseek:deepseek-flash",
    "options": [
        {"ref": "deepseek:deepseek-flash", "provider": "deepseek", "provider_label": "DeepSeek",
         "model": "deepseek-flash", "served": True, "efforts": _ALL},
        {"ref": "deepseek:deepseek-pro", "provider": "deepseek", "provider_label": "DeepSeek",
         "model": "deepseek-pro", "served": True, "efforts": _ALL},
        {"ref": "qwen:qwen3.7-plus", "provider": "qwen", "provider_label": "Qwen",
         "model": "qwen3.7-plus", "served": True, "efforts": ["default", "off"]},
        {"ref": "openai:gpt-5", "provider": "openai", "provider_label": "OpenAI",
         "model": "gpt-5", "served": True, "efforts": []},
    ],
}
_WORDS = {
    "en": ["Thinking: default", "Thinking: off"],
    "ar": ["التفكير: الافتراضي", "التفكير: إيقاف"],
}


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _state(page) -> dict:
    return page.evaluate(
        """() => {
          const btn = document.getElementById('model-picker-btn');
          const eff = document.getElementById('chat-effort');
          return {provider: btn.querySelector('.model-picker-provider').textContent,
                  model: btn.querySelector('.model-picker-model').textContent,
                  effortShown: !eff.hidden,
                  efforts: [...eff.options].map((o) => o.value),
                  words: [...eff.options].map((o) => o.textContent),
                  value: document.getElementById('model-selector').value};
        }"""
    )


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_picker_and_this_chats_effort(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sent: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
        page = context.new_page()
        page.route("**/api/setup/status", lambda route: route.fulfill(json={"ready": True}))
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/models/options", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps(_OPTIONS)))
        page.route("**/api/models/saved", lambda r: r.fulfill(
            status=200, content_type="application/json", body="[]"))

        def _capture(route):
            try:
                sent.append(json.loads(route.request.post_data or "{}"))
            except ValueError:
                sent.append({})
            route.abort()

        page.route("**/api/chat/stream", _capture)
        try:
            page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
            page.evaluate("(s) => localStorage.setItem('kazma.chatSessionId', s)", "e2e-pick-" + uuid.uuid4().hex[:8])
            open_pages(page)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'", timeout=15000)
            page.wait_for_function(
                "() => (document.querySelector('#model-picker-btn .model-picker-model') || {}).textContent === 'deepseek-flash'",
                timeout=20000)
            prompt = "Message Kazma…" if lang == "en" else "راسل كاظمه…"
            field = page.locator("#chat-input")
            first = _state(page)
            assert field.get_attribute("placeholder") == prompt
            page.locator("#model-picker-btn").click()
            menu = page.locator("#model-picker-menu")
            menu.wait_for(state="visible", timeout=5000)
            groups = page.evaluate(
                "() => [...document.querySelectorAll('#model-picker-menu .model-picker-group')]"
                ".map((g) => [g.getAttribute('aria-label'), g.querySelectorAll('.model-picker-item').length])"
            )
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(_SHOTS / f"menu-{lang}.png"))
            page.locator(".model-picker-item[data-ref='qwen:qwen3.7-plus']").click()
            qwen = _state(page)
            assert field.get_attribute("placeholder") == prompt
            # The thinking selector now lives in the picker at every width.
            page.locator("#model-picker-btn").click()
            page.locator("#chat-effort").select_option("off")
            page.go_back()
            page.wait_for_function("() => document.activeElement.id === 'model-picker-btn'")
            page.locator(".composer-dock").first.screenshot(path=str(_SHOTS / f"qwen-off-{lang}.png"))
            page.locator("#model-picker-btn").click()
            page.locator(".model-picker-item[data-ref='openai:gpt-5']").click()
            openai = _state(page)
            assert field.get_attribute("placeholder") == prompt
            page.locator("#model-picker-btn").click()
            page.locator(".model-picker-item[data-ref='qwen:qwen3.7-plus']").click()
            back = _state(page)
            page.locator("#chat-input").fill("hello")
            page.locator("#send-btn").click()
            page.wait_for_timeout(800)
        finally:
            browser.close()
    assert errors == [] or all("abort" in e.lower() or "fetch" in e.lower() for e in errors), errors
    assert first["provider"] == "DeepSeek" and first["effortShown"] and first["efforts"] == _ALL, first
    assert groups == [["DeepSeek", 2], ["Qwen", 1], ["OpenAI", 1]], groups
    assert qwen["provider"] == "Qwen" and qwen["value"] == "qwen:qwen3.7-plus", qwen
    assert qwen["efforts"] == ["default", "off"] and qwen["words"] == _WORDS[lang], qwen
    assert openai["effortShown"] is False, openai
    # The chat's own pick is kept, and goes with its next turn.
    assert back["efforts"] == ["default", "off"], back
    assert sent and sent[-1].get("reasoning") == "off" and sent[-1].get("model") == "qwen:qwen3.7-plus", sent


def _open_memory(page, base):
    # The first render can compile the templates and initialize stores. Pay
    # that cost before timing browser navigation, including in a cold shard.
    url = base + "/memory"
    warm = page.context.request.get(url)
    assert warm.ok and warm.url == url and "page-header" in warm.text()
    warm.dispose()
    page.goto(url, wait_until="domcontentloaded")


def test_matrix_cold_start(harness: Harness) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(8000)
            # Observe both requests, including the context API request.
            from unittest.mock import patch

            request = page.context.request
            order = []
            with patch.object(request, "get", wraps=request.get) as get:
                page.on("request", lambda req: order.append(get.call_count) if req.is_navigation_request() else None)
                _open_memory(page, harness.base)
                get.assert_called_once_with(harness.base + "/memory")
            assert order == [1]
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_composer_matrix(harness: Harness, lang: str, theme: str) -> None:
    """One picker per visit across the boundary, including keyboard-sized viewports."""
    from playwright.sync_api import sync_playwright

    from tests.e2e.test_mobile_tour import FITS, SIZES

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
            context.add_init_script("localStorage.setItem('kazma.col.chat-details','480')")
            page = context.new_page()
            page.route("**/api/setup/status", lambda route: route.fulfill(json={"ready": True}))
            page.set_default_timeout(8000)
            errors = []
            reads = []
            page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            page.route("**/api/account/second-factor?*", lambda route: route.fulfill(json={"ok": True, "on": False}))
            page.route("**/api/models/saved", lambda route: route.fulfill(json=[]))

            def options(route):
                reads.append(route.request.url)
                route.fulfill(json=_OPTIONS)

            page.route("**/api/models/options", options)
            _open_memory(page, harness.base)
            page.wait_for_function("() => !!document.querySelector('.sidebar')._x_dataStack")
            open_pages(page)
            assert not reads, "the shell must not fetch a second model list"
            # Cross the breakpoint after the body swap, while the new page
            # still needs Alpine to bind the picker inside that body.
            def resize_during_swap(route):
                page.set_viewport_size({"width": 390, "height": 844})
                page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
                route.continue_()

            page.route("**/static/js/chat.js?*", resize_during_swap, times=1)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'")
            assert page.viewport_size["width"] == 390
            assert page.locator("#model-picker-btn").evaluate("el => !!el._x_dataStack")
            _SHOTS.mkdir(parents=True, exist_ok=True)
            for width, height in SIZES:
                phone = width <= 820
                page.set_viewport_size({"width": width, "height": height})
                host = "#chat-drop-zone"
                page.wait_for_function("h => document.querySelector(h + ' .model-picker-model')"
                                       "?.textContent === 'deepseek-flash'", arg=host)
                page.evaluate("t => window.syncDocumentColorScheme(t)", theme)
                page.wait_for_function("p => document.querySelector('#chat-add-sheet').classList.contains('chat-sheet') === p",
                                       arg=phone)
                assert page.locator('#chat-add-sheet #read-only-switch').count() == 1
                assert page.locator("#model-selector").count() == 1
                assert page.locator("#model-picker-btn").count() == 1
                assert page.locator(host + " #model-picker-btn").is_visible()
                add = page.locator("#chat-add")
                assert add.locator(".ki").count() == 1
                assert add.locator('[data-icon="paperclip"]').is_visible()
                assert add.bounding_box()["width"] == 44
                field = page.locator("#chat-input")
                assert field.get_attribute("placeholder") == ("Message Kazma…" if lang == "en" else "راسل كاظمه…")
                choice = page.locator("#chat-memory-choice")
                choice.wait_for()
                fits_memory = """(btn, expected) => {
                    const tag = getComputedStyle(btn, '::before');
                    const r = btn.getBoundingClientRect();
                    const height = r.height - parseFloat(tag.top) - parseFloat(tag.bottom);
                    const label = btn.querySelector('[data-memory-label]');
                    const original = label.textContent;
                    try {
                        return r.height >= 44 && r.width >= 44 && height === expected &&
                            [btn.dataset.on, btn.dataset.off, btn.dataset.saving, btn.dataset.failed].every(text => {
                                label.textContent = text;
                                const next = btn.getBoundingClientRect();
                                return next.width === r.width && next.height === r.height &&
                                    btn.scrollWidth <= btn.clientWidth + 1;
                            });
                    } finally { label.textContent = original; }
                }"""
                face = 26 if phone else 28
                assert choice.evaluate(fits_memory, face), (lang, width)
                if width in (390, 1280):
                    thick = page.add_style_tag(content="#chat-memory-choice::before { inset-block: 0 !important }")
                    assert not choice.evaluate(fits_memory, face)
                    thick.evaluate("el => el.remove()")
                if not phone:
                    compact = """btn => {
                        const tag = getComputedStyle(btn, '::before');
                        const r = btn.getBoundingClientRect();
                        const height = r.height - parseFloat(tag.top) - parseFloat(tag.bottom);
                        return r.height >= 44 && height > 0 && height <= 28;
                    }"""
                    for pill in page.locator("#capacity-bar .chat-mode-options > .capacity-group .capacity-pill").all():
                        assert pill.evaluate(compact), (lang, width, pill.inner_text())
                    thick = page.add_style_tag(content=".capacity-pill::before { inset-block: 0 !important }")
                    assert not page.locator("#read-only-switch").evaluate(compact)
                    thick.evaluate("el => el.remove()")
                for selector in ("#chat-memory-choice", "#capacity-status"):
                    assert page.locator(selector).count() == 1
                # Option D keeps one live grid and memory choice across the breakpoint.
                assert page.locator("#capacity-bar > #chat-memory-choice").count() == 1
                assert page.locator(".session-metrics #capacity-status").count() == 1
                assert page.locator(".usage-cell .usage-key").count() == 4
                for metric in page.locator(".usage-cell").all():
                    assert metric.is_visible()
                    assert metric.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                if width == 1280:
                    reset = page.locator(".capacity-reset").bounding_box()
                    meters = page.locator(".session-metrics").bounding_box()
                    assert abs((reset["y"] + reset["height"] / 2)
                               - (meters["y"] + meters["height"] / 2)) <= 1
                assert page.locator("#read-only-switch").is_visible() == (not phone)
                if width in (390, 1280):
                    # Only the published choice can turn on the indicator. The button
                    # can be visible, hidden after a first turn, or absent altogether.
                    indicator = page.locator(".memory-off-indicator")
                    indicator.wait_for(state="hidden", timeout=5000)
                    page.wait_for_function("() => !!window.KazmaChat?.memoryChoiceState?.().chat")
                    seen = page.evaluate("""() => {
                        const choice = document.querySelector('#chat-memory-choice');
                        const composer = document.querySelector('#chat-input-area');
                        const badge = composer.querySelector('.memory-off-indicator');
                        const current = window.KazmaChat.memoryChoiceState();
                        const hidden = choice.hidden;
                        const marker = document.createComment('memory choice');
                        const show = detail => {
                            document.dispatchEvent(new CustomEvent('kazma:memory-choice', {detail}));
                            return [composer.dataset.chatMemoryState, composer.hasAttribute('data-memory-held'),
                                    !!badge.getClientRects().length];
                        };
                        const off = {...current, state: 'confirmed-off', held: false};
                        try {
                            choice.hidden = false;
                            const visible = show(off);
                            choice.hidden = true;
                            const after = show(off);
                            choice.replaceWith(marker);
                            return [visible, after, show(off),
                                    show({...current, state: 'pending', held: true}),
                                    show({...current, state: 'unknown', held: true}),
                                    show({...current, state: 'unknown', held: false}),
                                    show({...current, state: 'confirmed-on', held: false}),
                                    show({...off, chat: 'another-chat'})];
                        } finally {
                            marker.replaceWith(choice);
                            choice.hidden = hidden;
                            show(current);
                        }
                    }""")
                    assert seen == [["confirmed-off", False, False], ["confirmed-off", False, True],
                                    ["confirmed-off", False, True], ["pending", True, False],
                                    ["unknown", True, False], ["unknown", False, False],
                                    ["confirmed-on", False, False], ["confirmed-on", False, False]], seen
                    indicator.wait_for(state="hidden", timeout=5000)
                assert page.evaluate(FITS), width
                button = page.locator("#model-picker-btn")
                if width == 821:
                    page.screenshot(path=str(_SHOTS / f"edge-{lang}.png"))
                assert button.is_visible() and button.bounding_box()["width"] >= 44, width
                assert button.bounding_box()["height"] >= 44
                assert button.count() == 1
                button.click()
                page.locator("#chat-model-sheet").wait_for()
                assert page.locator(".model-picker-group").count() == 3
                assert page.locator("#chat-effort").is_visible()
                if width in (320, 1280):
                    page.screenshot(path=str(_SHOTS / f"sheet-{width}-{lang}-{theme}.png"))
                page.go_back()
                page.wait_for_function("() => document.activeElement.id === 'model-picker-btn'")
                idle_width = field.bounding_box()["width"]
                # Single-line drafts and a longer budget must not displace the controls.
                dock = page.locator(".composer-dock")
                positions = """dock => [dock, ...dock.querySelectorAll(
                    '#chat-add, #send-btn, #read-only-switch, [data-cap]'
                )].filter(el => el.getClientRects().length).map(el => {
                    const r = el.getBoundingClientRect();
                    return [Math.round(r.x), Math.round(r.y), Math.round(r.height)];
                })"""
                before = dock.evaluate(positions)
                if width in (390, 1280):
                    # The empty prompt follows the UI, then typed words set their own direction.
                    for sample, direction in (("مثال", "rtl"), ("Example", "ltr")):
                        field.fill(sample)
                        assert field.evaluate("el => getComputedStyle(el).direction") == direction
                    field.fill("")
                    expected = "rtl" if lang == "ar" else "ltr"
                    assert field.evaluate("el => getComputedStyle(el, '::placeholder').direction") == expected
                field.fill("١٢٣ Test")
                if not phone:
                    assert field.bounding_box()["width"] == idle_width
                    assert button.is_visible()
                    assert dock.evaluate(positions) == before, (lang, width, "draft")
                    status = page.locator("#capacity-status")
                    original = status.text_content()
                    status.evaluate("el => el.textContent = 'Plan · Long · 10/120'")
                    assert dock.evaluate(positions) == before, (lang, width, "budget")
                    # The row itself can fit while a shrinking key disappears behind a value.
                    readable = """cell => {
                        const key = cell.querySelector('.usage-key');
                        const a = key.getBoundingClientRect();
                        const b = cell.lastElementChild.getBoundingClientRect();
                        return key.scrollWidth <= key.clientWidth + 1 &&
                            (a.right <= b.left || b.right <= a.left);
                    }"""
                    for cell in page.locator(".usage-cell").all():
                        assert cell.evaluate(readable), (lang, width, cell.inner_text())
                    planted = page.add_style_tag(content=".usage-key { width: 1px !important }")
                    assert not page.locator(".usage-budget").evaluate(readable)
                    planted.evaluate("el => el.remove()")
                    status.evaluate("(el, s) => el.textContent = s", original)
                    read_only = page.locator("#read-only-switch")
                    read_only.click()
                    assert dock.evaluate(positions) == before, (lang, width, "read only")
                    read_only.click()
                    field.focus()
                    if width == 1280:
                        gap = page.add_style_tag(content="#capacity-bar { padding-block: 12px !important }")
                        assert dock.evaluate(positions) != before
                        gap.evaluate("el => el.remove()")
                    field.press("Tab")
                    page.wait_for_function("() => document.activeElement.id === 'model-picker-btn'")
                    assert field.input_value() == "١٢٣ Test"
                    assert button.bounding_box()["width"] >= 44
                    field.focus()
                if phone:
                    page.set_viewport_size({"width": width, "height": max(340, height - 280)})
                    page.wait_for_function("() => document.querySelector('#send-btn').getBoundingClientRect()"
                                           ".bottom <= innerHeight")
                assert page.evaluate(FITS), width
                field.fill("")
                field.blur()
                page.set_viewport_size({"width": width, "height": height})
                if width == 390:
                    page.locator("#chat-modes").click()
                    page.locator("#chat-add-sheet.modes-only .capacity-pill").first.wait_for()
                    page.locator("#attach-btn").wait_for(state="hidden", timeout=5000)
                    assert page.locator(".chat-mode-options [data-cap]").count() > 0
                    page.go_back()
                    page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
                    page.wait_for_function("() => document.activeElement.id === 'chat-modes'")
                    page.locator("#chat-add").click()
                    page.locator("#attach-btn").wait_for()
                    page.go_back()
                    page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden")
                    page.wait_for_function("() => document.activeElement.id === 'chat-add'")
                if width in (320, 1280):
                    page.evaluate("document.documentElement.style.fontSize = '200%'")
                    assert page.evaluate(FITS)
                    page.evaluate("document.documentElement.style.removeProperty('font-size')")
                    page.screenshot(path=str(_SHOTS / f"composer-{width}-{lang}-{theme}.png"))
            assert len(reads) == 1
            reads.clear()
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("h => document.querySelector(h + ' .model-picker-model')"
                                   "?.textContent === 'deepseek-flash'", arg=host)
            assert len(reads) == 1
            assert not errors
        finally:
            browser.close()


def _capacity_page(browser, base: str, lang: str):
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": base}])
    page = context.new_page()
    page.route("**/api/setup/status", lambda route: route.fulfill(json={"ready": True}))
    page.set_default_timeout(6000)
    page.route("**/api/models/options", lambda r: r.fulfill(json=_OPTIONS))
    page.route("**/api/models/saved", lambda r: r.fulfill(json=[]))
    page.route("**/api/voice/voices**", lambda r: r.fulfill(json=[]))
    page.route("**/api/account/second-factor?*", lambda r: r.fulfill(json={"ok": True, "on": False}))
    return page


def _visit_capacity_page(page, path: str) -> None:
    open_pages(page)
    page.locator(f'.nav-links a[href="{path}"]').click()
    page.wait_for_function("p => location.pathname === p", arg=path)
    if path == "/chat":
        page.wait_for_function("() => !!window.KazmaChat?.refreshCapacity && !!document.querySelector('#chat-add')")
    else:
        page.wait_for_function("() => document.querySelector('#settings-root')?._x_dataStack?.[0]?.loading === false")


def _refresh_with(page, payload: dict) -> None:
    """Resolve one real refresh with a controlled reply and await its paint."""
    page.evaluate("""async payload => {
        const get = window.kazmaGetJson;
        let calls = 0;
        window.kazmaGetJson = url => { calls++; return Promise.resolve(payload); };
        try { window.KazmaChat.refreshCapacity(); }
        finally { window.kazmaGetJson = get; }
        if (calls !== 1) throw Error('Expected one capacity read');
        await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())));
    }""", payload)


_METRICS_FIT = """() => {
  const cells = [...document.querySelectorAll('.session-metrics .usage-cell')];
  return cells.length === 4 && cells.every(cell => {
    const box = cell.getBoundingClientRect();
    const label = cell.querySelector('.usage-key').getBoundingClientRect();
    const value = cell.lastElementChild;
    const v = value.getBoundingClientRect();
    return box.width && v.width && v.height && value.scrollWidth <= value.clientWidth + 1
        && value.scrollHeight <= value.clientHeight + 1 && cell.scrollWidth <= cell.clientWidth + 1
        && v.left >= box.left - 1 && v.right <= box.right + 1
        && v.top >= box.top - 1 && v.bottom <= box.bottom + 1
        && (v.right <= label.left + 1 || v.left >= label.right - 1);
  });
}"""
_ONE_PICKER = """() => document.querySelectorAll('#model-picker-btn').length === 1"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_desktop_usage_grid(harness: Harness, lang: str) -> None:
    """Both pairs share tracks with equal space on either side of the rule."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _capacity_page(browser, harness.base, lang)
            page.goto(harness.base + "/settings", wait_until="domcontentloaded")
            _visit_capacity_page(page, "/chat")
            page.locator("#chat-memory-choice").wait_for()
            page.evaluate("document.fonts.ready")
            _refresh_with(page, {"ok": True, "plan_active": True, "preset": "long"})
            metrics = page.locator(".session-metrics")
            one_line = """grid => [...grid.querySelectorAll('.usage-cell > :last-child')].every(el => {
                const s = getComputedStyle(el);
                return el.offsetHeight <= Math.ceil(parseFloat(s.lineHeight)
                    + parseFloat(s.paddingTop) + parseFloat(s.paddingBottom));
            })"""
            for width in (1280, 1600, 821):
                page.set_viewport_size({"width": width, "height": 900})
                metrics.evaluate("""grid => {
                    const values = ['Chat · 100', '~128.4k ctx', '$12.3456', '1.2M tokens'];
                    grid.querySelectorAll('.usage-cell').forEach((cell, i) => {
                        cell.lastElementChild.textContent = values[i];
                    });
                }""")
                assert metrics.evaluate(one_line), (lang, width)
                assert page.evaluate(_METRICS_FIT)
                assert metrics.evaluate("""grid => {
                    const rect = el => el.getBoundingClientRect();
                    const bar = rect(grid.parentElement);
                    const box = rect(grid);
                    const rule = rect(grid.querySelector('.usage-divider'));
                    const [budget, context, cost, tokens] = grid.querySelectorAll('.usage-cell');
                    const rtl = getComputedStyle(grid).direction === 'rtl';
                    const [left, right] = (rtl ? [context, budget] : [budget, context]).map(rect);
                    const a = rule.left - left.right, b = right.left - rule.right;
                    const aligned = (x, y) => ['firstElementChild', 'lastElementChild'].every(k => {
                        const edge = (k === 'firstElementChild') !== rtl ? 'left' : 'right';
                        return Math.abs(rect(x[k])[edge] - rect(y[k])[edge]) <= 1;
                    });
                    return rule.width > 0 && rule.height >= left.height + rect(cost).height &&
                        a > 0 && b > 0 && Math.abs(a - b) <= 1 &&
                        aligned(budget, cost) && aligned(context, tokens) &&
                        box.left >= bar.left - 1 && box.right <= bar.right + 1 &&
                        grid.scrollWidth <= grid.clientWidth + 1 &&
                        [...grid.parentElement.querySelectorAll('button')].every(btn => {
                            const r = rect(btn);
                            return !r.width || r.right <= box.left || r.left >= box.right ||
                                r.bottom <= box.top || r.top >= box.bottom;
                        });
                }"""), (lang, width)
                if width >= 1280:
                    old = page.add_style_tag(content="""
                        #capacity-bar > .session-metrics {
                            flex: 0 0 332px; grid-template-columns: minmax(0,1.75fr) minmax(0,1fr);
                        }
                        #capacity-bar .usage-divider { display: none }
                        #capacity-bar .usage-cell { display: flex; grid-column: auto }
                        #capacity-bar .usage-cell :is(.capacity-stat, #capacity-status) {
                            white-space: normal; overflow-wrap: anywhere;
                        }
                    """)
                    assert not metrics.evaluate(one_line), "the old tracks must wrap a long figure"
                    old.evaluate("el => el.remove()")
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_budget_failure_stays_out_of_the_other_metrics(harness: Harness, lang: str) -> None:
    """Exercise both sides of the container query, independent of sidebar width."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _capacity_page(browser, harness.base, lang)
            page.goto(harness.base + "/settings", wait_until="domcontentloaded")
            _visit_capacity_page(page, "/chat")
            page.locator("#chat-memory-choice").wait_for()
            page.evaluate("document.fonts.ready")
            budget = page.locator("#capacity-status")
            from kazma_ui.i18n import t

            reason = t("chat.capacity_unavailable", lang)
            assert reason
            dock = page.locator(".composer-chrome")
            for target in (979, 980):
                width = page.viewport_size["width"] + target - round(dock.bounding_box()["width"])
                page.set_viewport_size({"width": width, "height": 900})
                page.wait_for_function("n => document.querySelector('.composer-chrome').clientWidth === n", arg=target)
                _refresh_with(page, {"ok": True, "plan_active": True, "long_active": True,
                                     "preset": "long", "iteration": 10, "max_iterations": 120})
                reset = page.locator(".capacity-reset").bounding_box()
                metrics = page.locator(".session-metrics").bounding_box()
                if target == 979:
                    assert metrics["y"] >= reset["y"] + reset["height"] - 1
                else:
                    assert abs(reset["y"] + reset["height"] / 2 - metrics["y"] - metrics["height"] / 2) <= 1
                # Force the original long value even after the normal error path moves it out.
                budget.evaluate("(el, text) => el.textContent = text", reason)
                assert page.evaluate(_METRICS_FIT), (lang, target)
            bad = page.add_style_tag(content=".usage-cell > :last-child { position: relative; inset-inline-start: 2000px }")
            assert not page.evaluate(_METRICS_FIT)
            bad.evaluate("el => el.remove()")
            assert page.evaluate(_METRICS_FIT)
            picker = page.locator("#model-picker-btn")
            picker.evaluate("btn => btn.after(btn.cloneNode(true))")
            assert not page.evaluate(_ONE_PICKER)
            picker.last.evaluate("btn => btn.remove()")
            for width in (390, 820, 821, 1206, 1280):
                page.set_viewport_size({"width": width, "height": 900})
                host = "#chat-drop-zone"
                page.locator(host + " #model-picker-btn").wait_for(state="attached")
                assert page.evaluate(_ONE_PICKER)
                # Do not compare different frames of the sidebar's width transition.
                page.wait_for_function("""() => [...document.getAnimations()].every(a =>
                    a.effect.getTiming().iterations === Infinity || a.playState !== 'running')""")
                _refresh_with(page, {"ok": True, "max_iterations": 15})
                send = page.locator("#send-btn")
                before = send.bounding_box()
                _refresh_with(page, {"ok": False, "reason": "unavailable"})
                notice = page.locator("#capacity-notice")
                assert notice.is_visible() and notice.inner_text() == reason
                assert budget.inner_text() == {"en": "Unavailable", "ar": "غير متاح"}[lang]
                assert page.evaluate(_METRICS_FIT), (lang, width)
                after = send.bounding_box()
                assert all(abs(before[k] - after[k]) <= 1 for k in ("x", "y")), (lang, width)
                _refresh_with(page, {"ok": True, "max_iterations": 15})
                notice.wait_for(state="hidden", timeout=5000)
        finally:
            browser.close()

_DRAFT_CAPACITY = {
    "ok": True, "draft": True, "preset": "standard", "mode": "budget",
    "max_iterations": 15, "recursion_limit": 100, "mission_hard_rounds": 0,
    "long_active": False, "plan_active": False, "yolo_active": False,
    "remaining_turns": None, "remaining_seconds": None, "yolo_remaining_seconds": None,
}


def _draft_painted(page, label: str) -> bool:
    return page.evaluate("""label => {
        const bar = document.querySelector('#capacity-bar');
        return document.querySelector('#capacity-status').textContent === label
            && document.querySelector('#capacity-notice').hidden
            && !bar.querySelector('[data-cap][aria-pressed=true]')
            && !document.querySelector('#chat-add-sheet [data-cap][aria-pressed=true]')
            && !bar.querySelector('.active-mode');
    }""", label)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_empty_chat_capacity_round_trip(harness: Harness, lang: str) -> None:
    """The server supplies the budget. The UI must never infer it from a saved ID."""
    from playwright.sync_api import sync_playwright

    from kazma_ui.i18n import t

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _capacity_page(browser, harness.base, lang)
            page.route("**/api/chat/capacity?*", lambda r: r.fulfill(json=_DRAFT_CAPACITY))
            page.route("**/api/chat/sessions/*/messages?*", lambda r: r.fulfill(json=[]))
            label = t("chat.mode_chat", lang) + " · 15"
            for opening in ("fresh", "return"):
                if opening == "return":
                    _visit_capacity_page(page, "/settings")
                with page.expect_response("**/api/chat/capacity?*"):
                    if opening == "fresh":
                        page.goto(harness.base + "/chat", wait_until="domcontentloaded")
                    else:
                        _visit_capacity_page(page, "/chat")
                page.wait_for_function("s => document.querySelector('#capacity-status')?.textContent === s", arg=label)
                assert _draft_painted(page, label)
                # Even a locally minted ID cannot turn a failed read into a normal budget.
                _refresh_with(page, {"ok": False, "reason": "missing_session"})
                assert page.locator("#capacity-notice").is_visible(), (lang, opening)
                _refresh_with(page, _DRAFT_CAPACITY)
                assert _draft_painted(page, label)

            # Hold a read, complete the next one, then release the stale response.
            stale = {"ok": True, "max_iterations": 77, "plan_active": True}
            for late in (stale, {"ok": False}):
                page.evaluate("""async ([late, fresh]) => {
                    const get = window.kazmaGetJson;
                    let release;
                    try {
                        window.kazmaGetJson = () => new Promise(resolve => { release = resolve; });
                        window.KazmaChat.refreshCapacity();
                        window.kazmaGetJson = () => Promise.resolve(fresh);
                        window.KazmaChat.refreshCapacity();
                        await Promise.resolve();
                        release(late);
                        await Promise.resolve();
                    } finally { window.kazmaGetJson = get; }
                }""", [late, _DRAFT_CAPACITY])
                assert _draft_painted(page, label)
            # Plant the stale paint through the same renderer. The oracle must reject it.
            _refresh_with(page, stale)
            assert not _draft_painted(page, label)
        finally:
            browser.close()


@pytest.fixture
def composer(harness, lang):
    """Use the real sidebar and stub provider choices before Chat mounts."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = _capacity_page(browser, harness.base, lang)
            page.goto(harness.base + "/settings", wait_until="domcontentloaded")
            _visit_capacity_page(page, "/chat")
            page.locator("#chat-memory-choice").wait_for()
            yield page
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_live_microphone_can_be_stopped_after_closing_add(composer, lang):
    from kazma_ui.i18n import t
    from playwright.sync_api import expect

    page = composer
    # No microphone, external socket or audio content. Exercise voice.js itself.
    page.evaluate("""() => {
        const Native = window.WebSocket;
        window.WebSocket = class extends Native {
            constructor(url, ...args) {
                if (!url.endsWith('/ws/voice')) return new Native(url, ...args);
                const socket = {readyState: Native.OPEN, send() {},
                    close() { socket.readyState = Native.CLOSED; socket.onclose(); }};
                window.endVoice = () => socket.close();
                queueMicrotask(() => socket.onopen());
                return socket;
            }
        };
        navigator.mediaDevices.getUserMedia = async () => {
            window.trackStopped = false;
            return {getTracks: () => [{stop() { window.trackStopped = true; }}]};
        };
        const node = () => ({connect() {}, disconnect() {}, gain: {}});
        window.AudioContext = class {
            createMediaStreamSource() { return node(); }
            createScriptProcessor() { return node(); }
            createGain() { return node(); }
            close() {}
        };
    }""")
    page.route("**/api/voice/livekit**", lambda route: route.fulfill(json={"enabled": False}))
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 844})
        for remote in (False, True):
            page.locator("#chat-add").click()
            page.locator("#voice-live-btn").click()
            page.wait_for_function("() => KazmaVoice.isStreaming() && window.trackStopped === false")
            page.keyboard.press("Escape")
            page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet").wait_for(state="hidden", timeout=4000)
            stop = page.locator("#voice-live-stop")
            expect(stop).to_be_visible()
            expect(stop).to_have_accessible_name(t("voice.ui.live_stop_title", lang))
            expect(page.locator("#voice-live-state")).to_have_text(t("common.mic_live", lang))
            assert stop.bounding_box()["height"] >= 44
            if remote:
                page.evaluate("window.endVoice()")
            else:
                stop.click()
            page.wait_for_function("() => !KazmaVoice.isStreaming() && window.trackStopped")
            stop.wait_for(state="hidden", timeout=4000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_modes_keep_focus_and_express_state_without_colour(composer, lang):
    from playwright.sync_api import expect

    page = composer
    bar = page.locator("#capacity-bar")
    read = page.locator("#read-only-switch")
    read.click()
    for preset in ("long", "unrestricted"):
        _refresh_with(page, dict(ok=True, plan_active=True, preset=preset, yolo_active=True))
        active = bar.locator('.capacity-pill[aria-pressed="true"]')
        assert active.count() >= 4
        for pill in active.all():
            expect(pill.locator('[data-icon="x"] svg')).to_be_visible()
            pill.locator('.ki').first.wait_for(state="hidden", timeout=2500)
    page.set_viewport_size({"width": 390, "height": 844})
    plan = page.locator('#active-modes [data-cap="/plan off"]')
    plan.focus()
    _refresh_with(page, dict(ok=True, plan_active=True))
    expect(plan).to_be_focused()
    page.locator("#active-modes [data-release-read-only]").press("Enter")
    expect(plan).to_be_focused()
    _refresh_with(page, dict(ok=True))
    expect(page.locator("#chat-modes")).to_be_focused()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_sheet_names_match_the_actions(composer, lang):
    from kazma_ui.i18n import t
    from playwright.sync_api import expect

    page = composer
    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 844})
        add = page.locator("#chat-add")
        add.click()
        sheet = page.locator("#chat-add-sheet.chat-sheet, #chat-add-sheet > .chat-add-panel.chat-sheet")
        sheet.wait_for()
        label = "Add files or use voice" if lang == "en" else "إضافة ملفات أو استخدام الصوت"
        expect(add).to_have_accessible_name(label)
        expect(sheet).to_have_accessible_name(label)
        page.keyboard.press("Escape")
        sheet.wait_for(state="hidden", timeout=4000)
    page.locator("#chat-modes").click()
    reset = sheet.locator(".capacity-reset")
    expect(reset).to_have_accessible_name(t("chat.cap_reset", lang))
    expect(reset).to_have_text(t("chat.cap_reset", lang))
    assert reset.inner_text().strip() == t("chat.cap_reset", lang)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_inspection_content_and_reset(harness, lang):
    from playwright.sync_api import sync_playwright
    from tests.e2e.test_memory_row_browser import _open_by_sidebar, _plant

    with sync_playwright() as p:
        browser, page, _ = _open_by_sidebar(p, harness, lang, _plant())
        try:
            page.set_default_timeout(6000)
            page.locator(".turn-header").first.evaluate("""header => {
                header._turnRecord.model = 'API هذه جملة عربية طويلة';
            }""")
            page.locator(".inspect-turn").first.click()
            panel = page.locator("#task-details")
            panel.wait_for()
            model = page.locator("#details-body bdi").first
            assert model.get_attribute("dir") == "rtl"
            assert model.get_attribute("translate") == "no"
            assert page.locator("#details-body p").evaluate_all("""lines =>
                lines.some(el => el.translate === false && el.dir === KazmaBidi.blockDir(el.textContent))""")
            page.locator("#chat-input").fill("/reset")
            page.locator("#send-btn").click()
            panel.wait_for(state="hidden", timeout=4000)
            assert not page.locator("#details-body").text_content()
            page.locator("#details-latest").wait_for(state="hidden", timeout=4000)
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_open_chat_name_survives_archived_list_and_list_failure(harness, lang):
    from playwright.sync_api import expect, sync_playwright
    from tests.e2e.test_memory_row_browser import _open_by_sidebar, _plant

    with sync_playwright() as p:
        browser, page, _ = _open_by_sidebar(p, harness, lang, _plant())
        try:
            page.set_viewport_size({"width": 390, "height": 844})
            heading = page.locator(".mobile-thread-name")
            expect(heading).to_have_text("Memory row")
            page.evaluate("() => KazmaChat.toggleArchivedView()")
            expect(heading).to_have_text("Memory row")
            page.route("**/api/chat/sessions", lambda r: r.fulfill(status=503) if r.request.method == "GET"
                       else r.continue_())
            page.reload(wait_until="domcontentloaded")
            page.locator(".turn-memory").first.wait_for(timeout=9000)
            expect(heading).not_to_have_text(heading.get_attribute("data-new"))
            assert heading.inner_text().strip()
        finally:
            browser.close()
