"""The model's thinking text shows in its own "Thinking" block above the
answer, in English and Arabic, and nowhere when the setting is off.

The owner's request of 2026-11-25 (``kazma_core/agent/show_thinking.py``).
The scripted model streams thinking text (``StreamDelta.thinking``, the
shape every provider client now yields) before its answer. Driven through
the real app and the real chat page, reached by the sidebar, in both
languages:

- with ``agent.show_thinking`` on, the block fills live, sits right above
  the answer, holds the thinking text as plain text (an HTML tag in it is
  text, not markup) in its own direction, with the catalog's label; the
  answer holds none of it; a reload draws the same block from the stored
  turn; a click folds it;
- with the setting off (the negative control), no block and the same
  answer.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    HARNESS_MODEL,
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

ANSWER = "The meeting is on Thursday at ten."
THINKING = {
    "en": "The user asks when the meeting is. <b>bold?</b> I will check.",
    "ar": "يسأل المستخدم عن موعد الاجتماع. <b>غامق؟</b> سأتحقق.",
}
class _ThinkingScript(Script):
    def respond(self, messages: list[dict[str, Any]]) -> Any:
        resp = super().respond(messages)
        resp.model = HARNESS_MODEL
        return resp


def _asked(messages: Any) -> str:
    return next((str(m.get("content") or "") for m in reversed(list(messages or []))
                 if isinstance(m, dict) and m.get("role") == "user"), "")


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    from kazma_core.llm_provider import LLMProvider
    from kazma_core.llm_stream import StreamDelta

    script = _ThinkingScript(steps=[], final=ANSWER)

    async def _chat_stream(self: Any, messages: Any, *a: Any, **kw: Any) -> Any:
        resp = script.respond(list(messages or []))
        thought = THINKING["ar" if "عربي" in _asked(messages) else "en"]
        for i in range(0, len(thought), 9):
            yield StreamDelta(thinking=thought[i:i + 9])
        text = str(resp.content or "")
        for i in range(0, len(text), 12):
            yield StreamDelta(content=text[i:i + 12])
        yield StreamDelta(response=resp)

    with unified_turn_server(script) as h, mock.patch.object(LLMProvider, "chat_stream", _chat_stream):
        yield h


def _setting(on: bool) -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set("agent.show_thinking", on, category="agent")


def _open(p, harness: Harness, lang: str):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    # By the sidebar, as a person arrives: a soft navigation re-runs the
    # page's scripts and fetches the page the setting is drawn into.
    page.goto(f"{harness.base}/memory", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("() => !!window.Alpine", timeout=30000)
    page.evaluate("() => document.querySelector('.sidebar .nav-links a[href=\"/chat\"]').click()")
    page.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
    page.locator("#chat-input").wait_for(state="visible", timeout=30000)
    page.wait_for_function("() => !!window.KazmaChat && !!window.KazmaStream", timeout=20000)
    return browser, page


_BLOCK_JS = """() => {
  const all = Array.from(document.querySelectorAll('.message-assistant'));
  const b = all[all.length - 1];
  if (!b) return null;
  const content = b.querySelector('.message-content');
  const kids = Array.from((content || b).children).map((n) => n.className.split(' ')[0]);
  const box = b.querySelector('.turn-flow-think');
  const body = box && box.querySelector('.turn-flow-think-body');
  const text = b.querySelector('.message-text');
  return {
    kids: kids,
    has: !!box,
    label: box ? box.querySelector('.turn-flow-think-title').textContent : '',
    body: body ? body.textContent : '',
    bodyHtml: body ? body.innerHTML : '',
    boldTags: body ? body.querySelectorAll('b').length : 0,
    dir: body ? body.getAttribute('dir') : '',
    shownDir: body ? (body.matches(':dir(rtl)') ? 'rtl' : 'ltr') : '',
    collapsed: box ? (!box.classList.contains('is-open') && !box.classList.contains('is-live')) : null,
    bodyVisible: body ? !body.hidden : false,
    answer: text ? text.textContent : '',
  };
}"""


def _ask(page, text: str) -> dict:
    page.wait_for_function("() => !window.KazmaChat.isGenerating()", timeout=30000)
    before = page.evaluate("() => document.querySelectorAll('.message-assistant').length")
    page.fill("#chat-input", text)
    page.evaluate("() => window.KazmaChat.sendMessage()")
    try:
        page.wait_for_function(
            "(n) => { const b = document.querySelectorAll('.message-assistant');"
            " const last = b[b.length - 1];"
            " return b.length > n && !!last.querySelector('.turn-header.is-completed'); }",
            arg=before, timeout=60000,
        )
    except Exception as exc:  # say what the page showed instead
        raise AssertionError(f"the turn did not finish: {page.evaluate(_BLOCK_JS)}") from exc
    page.wait_for_timeout(800)  # the post-turn resync and its render pass
    return page.evaluate(_BLOCK_JS)


def _reloaded(page) -> dict:
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => !!document.querySelector('.message-assistant .message-text')"
        " && (document.querySelector('.message-assistant .message-text').textContent || '').length > 0",
        timeout=30000,
    )
    page.wait_for_timeout(800)
    return page.evaluate(_BLOCK_JS)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_thinking_block_in_each_language(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _setting(True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            live = _ask(page, "when is it?" if lang == "en" else "متى الاجتماع؟ عربي")
            want = THINKING[lang]
            assert live and live["has"], live
            assert live["body"] == want, live
            # Plain text: the tag in the thinking is text, never markup.
            assert live["boldTags"] == 0 and "&lt;b&gt;" in live["bodyHtml"], live
            assert live["dir"] == "auto" and live["shownDir"] == ("rtl" if lang == "ar" else "ltr"), live
            # In the flow, immediately above the answer, and never inside it.
            # A finished stretch is closed; the last line was visible while
            # it streamed (2026-11-25, re-pointed to the flow 2026-12-09).
            kids = live["kids"]
            assert kids.index("turn-flow-think") < kids.index("message-text"), kids
            assert live["answer"].strip() == ANSWER and "<b>" not in live["answer"], live
            assert want not in live["answer"], live
            assert live["collapsed"] is True and not live["bodyVisible"], live
            page.evaluate("() => Array.from(document.querySelectorAll("
                          "'.message-assistant .turn-flow-think-toggle')).pop().click()")
            opened = page.evaluate(_BLOCK_JS)
            assert opened["bodyVisible"] and opened["body"] == want, opened
            # A reload draws the same block. The closed duration is stored
            # on the thinking part, so the label is the catalog's thought_for.
            again = _reloaded(page)
            closed = "Thought for" if lang == "en" else "فكّر لمدة"
            assert again["has"] and again["body"] == want and again["label"].startswith(closed), again
            assert again["answer"].strip() == ANSWER, again
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_negative_control_the_setting_off_shows_no_block(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _setting(False)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            live = _ask(page, "when is it?" if lang == "en" else "متى الاجتماع؟ عربي")
            assert live and not live["has"], live
            assert "turn-flow-think" not in live["kids"], live
            assert "turn-thinking" not in live["kids"], live
            assert live["answer"].strip() == ANSWER, live
            again = _reloaded(page)
            assert not again["has"] and again["answer"].strip() == ANSWER, again
        finally:
            browser.close()
