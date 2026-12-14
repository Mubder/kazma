"""A reply's footer shows its tokens per second, in English and Arabic.

The owner asked for the rate beside the time, tokens, cost and model
(2026-12-02): "42.3 t/s" and its Arabic twin. The scripted model reports 234
output tokens per call, each produced in 2 s, so every turn's rate is 117.0
whatever the number of calls. A turn whose model reports no output tokens
shows no rate. Driven through the real app and the real chat page, by the
sidebar's chat, in both languages, live and after a reload; the rate's place
in the line is read from the boxes the browser drew, left to right in
English and right to left in Arabic.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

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

_LABEL = {"en": "117.0 t/s", "ar": "117.0 رمز/ث"}


class _RatedScript(Script):
    """Usage the way a real provider reports it, and the call's generation
    time the way a streamed call measures it. A question with "quiet" in it
    is answered by a model that reports no output tokens."""

    def respond(self, messages: list[dict[str, Any]]) -> Any:
        resp = super().respond(messages)
        asked = next((str(m.get("content") or "") for m in reversed(messages or [])
                      if isinstance(m, dict) and m.get("role") == "user"), "")
        if "quiet" in asked:
            resp.usage = {"prompt_tokens": 1000}
            resp.generation_tokens = None
        else:
            resp.usage = {"prompt_tokens": 1000, "completion_tokens": 234}
            resp.generation_tokens = 234.0
        resp.generation_ms = 2000.0
        resp.cost_usd = 0.0042
        # Answered as the model the harness configures: the page's next send
        # names the model that answered, and "harness" is no provider's (the
        # chat route then refuses the second turn for a missing key).
        resp.model = HARNESS_MODEL
        return resp


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server(_RatedScript(steps=[], final="Hello there.")) as h:
        yield h


#: An answer's footer (the last one, or the one at index ``i``): its text,
#: its rate, and the boxes of the time, the rate and the model, as drawn.
_FOOTER_JS = """(i) => {
  const all = Array.from(document.querySelectorAll('.message-assistant'));
  const b = (i === undefined || i === null) ? all.pop() : all[i];
  const meta = b && b.querySelector('.message-meta');
  if (!meta) return null;
  const time = meta.querySelector('time');
  const rate = meta.querySelector('.message-rate');
  const model = meta.querySelector('span[translate="no"]');
  const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return {left: r.left, right: r.right}; };
  return {
    text: meta.textContent || '',
    stamp: time && time.dateTime,
    shown: time && time.textContent,
    rest: Array.from(meta.childNodes).filter(node => node !== time).map(node => node.textContent).join(''),
    rate: rate ? rate.textContent : '',
    rateTag: rate ? rate.tagName : '',
    rateTitle: rate ? (rate.getAttribute('title') || '') : '',
    rtl: meta.matches(':dir(rtl)'),
    time: box(time), rateBox: box(rate), model: box(model),
  };
}"""


def _open(p, harness: Harness, lang: str):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    # By the sidebar, as a person arrives: a soft navigation re-runs the
    # page's scripts (a direct load hid a chat that drew nothing, 2026-10-03).
    page.goto(f"{harness.base}/memory", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("() => !!window.Alpine", timeout=30000)
    page.evaluate("() => document.querySelector('.sidebar .nav-links a[href=\"/chat\"]').click()")
    page.wait_for_function("() => location.pathname === '/chat'", timeout=20000)
    page.locator("#chat-input").wait_for(state="visible", timeout=30000)
    page.wait_for_function("() => !!window.KazmaChat && !!window.KazmaStream", timeout=20000)
    return browser, page


def _ask(page, text: str) -> dict:
    # The page takes a new message once the last turn has let go of it.
    page.wait_for_function("() => !window.KazmaChat.isGenerating()", timeout=30000)
    before = page.evaluate("() => document.querySelectorAll('.message-assistant').length")
    page.fill("#chat-input", text)
    page.evaluate("() => window.KazmaChat.sendMessage()")
    try:
        page.wait_for_function(
            "(n) => { const b = document.querySelectorAll('.message-assistant');"
            " const last = b[b.length - 1];"
            " return b.length > n && !!last.querySelector('.turn-header.is-completed')"
            " && ((last.querySelector('.message-meta') || {}).textContent || '').indexOf('$') >= 0; }",
            arg=before, timeout=60000,
        )
    except Exception as exc:  # say what the page showed instead
        state = page.evaluate(
            "() => Array.from(document.querySelectorAll('.message-assistant')).map((b) => ({"
            " header: ((b.querySelector('.turn-header') || {}).className || ''),"
            " meta: ((b.querySelector('.message-meta') || {}).textContent || ''),"
            " text: ((b.querySelector('.message-text') || {}).textContent || '').slice(0, 80)}))")
        raise AssertionError(f"the turn did not finish with its footer: {before} bubbles before; {state}") from exc
    page.wait_for_function("() => !window.KazmaChat.isGenerating()", timeout=30000)
    return page.evaluate(_FOOTER_JS)


def _check_midnight(page, live: dict) -> None:
    # The live DOM timestamps the paint, the saved row timestamps the
    # answer. These can straddle a minute or a day. Compare the complete
    # non-time content from live onwards, and the exact stored instant
    # across both sides of midnight, with the real formatter in each locale.
    stored = _reloaded(page)
    assert live["shown"] and live["stamp"] and stored["stamp"]
    before, midnight = page.evaluate("""stamp => {
      const d = new Date(stamp);
      d.setHours(24, 0, 0, 0);
      return [new Date(d.valueOf() - 1).toISOString(), d.toISOString()];
    }""", stored["stamp"])
    page.clock.set_fixed_time(before)
    today = _reloaded(page)
    page.clock.set_fixed_time(midnight)
    yesterday = _reloaded(page)
    assert today["shown"] and yesterday["shown"] and today["shown"] != yesterday["shown"]
    for row in (stored, today, yesterday):
        assert row["stamp"] == stored["stamp"]
        assert row["rate"] == live["rate"] and row["rest"] == live["rest"]


def _reloaded(page) -> dict:
    """The page reloaded: the answer read back from the stored row."""
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => { const m = document.querySelector('.message-assistant .message-meta');"
        " return !!m && (m.textContent || '').indexOf('$') >= 0; }",
        timeout=30000,
    )
    return page.evaluate(_FOOTER_JS)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_footer_shows_the_rate_in_each_language(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            live = _ask(page, "say hello")
            assert live and live["rate"] == _LABEL[lang], live
            assert live["rateTag"] == "BDI" and live["rateTitle"], live
            # Beside the time and the model, in the reading order of the line.
            assert live["rtl"] is (lang == "ar"), live
            time, rate, model = live["time"], live["rateBox"], live["model"]
            if lang == "ar":
                assert time["right"] > rate["right"] > model["right"], live
            else:
                assert time["left"] < rate["left"] < model["left"], live
            # A reload reads the stored row: the same line.
            _check_midnight(page, live)
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_no_output_tokens_no_rate(harness: Harness, lang: str) -> None:
    """The model reported no output tokens: the line keeps the rest and
    shows no rate, live and reloaded. A fresh page is a new chat already
    (``newSession()`` would pin the harness's model by name, which the chat
    route's key check refuses in this harness)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            quiet = _ask(page, "a quiet one")
            assert quiet and quiet["rate"] == "" and "$" in quiet["text"], quiet
            _check_midnight(page, quiet)
        finally:
            browser.close()
