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
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            open_pages(page)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'", timeout=15000)
            page.wait_for_function(
                "() => (document.querySelector('#model-picker-btn .model-picker-model') || {}).textContent === 'deepseek-flash'",
                timeout=20000)
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            first = _state(page)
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
            page.locator("#chat-effort").select_option("off")
            page.locator(".composer-dock").first.screenshot(path=str(_SHOTS / f"qwen-off-{lang}.png"))
            page.locator("#model-picker-btn").click()
            page.locator(".model-picker-item[data-ref='openai:gpt-5']").click()
            openai = _state(page)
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
