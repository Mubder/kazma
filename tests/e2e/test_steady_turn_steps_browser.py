"""A stepped turn keeps each narration in one place.

The owner's "Thoughts" blink (7 Dec): narration streamed into the answer,
then a tool call folded it into the progress panel, then the next narration
did the same. From the first tool call the narration is the live last row
of the panel and stays there. A reply with no tool still streams in the
answer. A planted remount of the Thinking block fails the mount count.

English and Arabic. Reached by the sidebar.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    Step,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "steady-turn"

_NARR = {
    "en": ("First I check the date.", "Now I check the time again."),
    "ar": ("أولاً أتحقق من التاريخ.", "الآن أتحقق من الوقت مرة أخرى."),
}
_FINAL = {"en": "It is Tuesday.", "ar": "اليوم الثلاثاء."}
_THINK = {
    "en": ("Thinking about step one.", "Thinking about step two.", "Thinking about the answer."),
    "ar": ("أفكر في الخطوة الأولى.", "أفكر في الخطوة الثانية.", "أفكر في الجواب."),
}


class _SteadyScript(Script):
    """Two tool steps, unless the person asked for a plain reply."""

    def respond(self, messages: list[dict[str, Any]]) -> Any:
        from kazma_core.llm_provider import LLMResponse

        asked = _asked(messages)
        lang = "ar" if "عربي" in asked else "en"
        if "PLAIN" in asked:
            self.calls.append("plain")
            return LLMResponse(content=_FINAL[lang], finish_reason="stop", model="harness")
        return super().respond(messages)


def _asked(messages: Any) -> str:
    return next(
        (str(m.get("content") or "") for m in reversed(list(messages or []))
         if isinstance(m, dict) and str(m.get("role") or "") == "user"),
        "",
    )


def _lang_of(messages: Any) -> str:
    return "ar" if "عربي" in _asked(messages) else "en"


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    from kazma_core.llm_provider import LLMProvider
    from kazma_core.llm_stream import StreamDelta

    script = _SteadyScript(
        steps=[
            Step(tool="current_datetime", args={}, narration=_NARR["en"][0]),
            Step(tool="current_datetime", args={}, narration=_NARR["en"][1]),
        ],
        final=_FINAL["en"],
    )

    async def _chat_stream(self: Any, messages: Any, *a: Any, **kw: Any) -> Any:
        import asyncio

        resp = script.respond(list(messages or []))
        # The script's stored narration is English. Speak the language asked.
        lang = _lang_of(messages)
        if "PLAIN" not in _asked(messages):
            done = sum(
                1 for m in messages or []
                if isinstance(m, dict) and str(m.get("role") or "") == "tool"
            )
            if done < 2:
                resp.content = _NARR[lang][done]
            else:
                resp.content = _FINAL[lang]
        else:
            resp.content = _FINAL[lang]
        thought = _THINK[lang][min(
            sum(1 for m in messages or []
                if isinstance(m, dict) and str(m.get("role") or "") == "tool"),
            2,
        )]
        for i in range(0, len(thought), 6):
            await asyncio.sleep(0.05)
            yield StreamDelta(thinking=thought[i:i + 6])
        text = str(resp.content or "")
        for i in range(0, len(text), 6):
            await asyncio.sleep(0.05)
            yield StreamDelta(content=text[i:i + 6])
        yield StreamDelta(response=resp)

    with unified_turn_server(script) as h, mock.patch.object(
        LLMProvider, "chat_stream", _chat_stream
    ):
        yield h


def _setting_on() -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set("agent.show_thinking", True, category="agent")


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
        "() => !!window.KazmaChat && !!window.KazmaStream", timeout=20000
    )
    return browser, page


def _record(first: str) -> str:
    # The first narration names the moment the panel should be holding it.
    # A thinking node keeps the id the recorder gave it; a new node is a
    # new mount.
    return """() => {
  window.__states = [];
  window.__mid = false;
  let last = '';
  const first = %s;
  const snap = () => {
    const all = Array.from(document.querySelectorAll('.message-assistant'));
    const b = all[all.length - 1];
    if (b) {
      const thinks = Array.from(b.querySelectorAll('.turn-flow-think'));
      thinks.forEach((n) => { if (!n.__id) n.__id = Math.random().toString(36).slice(2, 8); });
      const think = {__id: thinks.map((n) => n.__id).join(',') || '-'};
      const text = b.querySelector('.message-text');
      const narrs = b.querySelectorAll('.turn-narration');
      const answer = text ? (text.textContent || '').trim() : '';
      const panelText = Array.from(narrs).map((n) => n.textContent || '').join('\\n');
      const tools = b.querySelectorAll('.turn-tool').length;
      const done = !!b.querySelector('.turn-header.is-completed');
      const s = JSON.stringify({
        think: think ? think.__id : '-',
        answer: answer.slice(0, 80),
        panel: panelText.slice(0, 240),
        tools: tools,
        done: done,
      });
      if (s !== last) { window.__states.push(s); last = s; }
      if (!window.__mid && tools >= 1 && panelText.indexOf(first) >= 0 && !done) {
        window.__mid = true;
      }
    }
    requestAnimationFrame(snap);
  };
  requestAnimationFrame(snap);
}""" % repr(first)


def _states(page) -> list[dict]:
    import json

    raw = page.evaluate("() => window.__states || []")
    return [json.loads(s) for s in raw]


def _snap(page) -> dict:
    return page.evaluate(
        """() => {
      const all = Array.from(document.querySelectorAll('.message-assistant'));
      const b = all[all.length - 1];
      if (!b) return null;
      const text = b.querySelector('.message-text');
      const narrs = b.querySelectorAll('.turn-narration');
      const think = b.querySelector('.turn-flow-think, .turn-thinking');
      return {
        answer: text ? (text.textContent || '').trim() : '',
        panel: Array.from(narrs).map((n) => n.textContent || '').join('\\n'),
        collapsed: b.querySelector('.agent-progress') ? true : false,
        think: think ? 1 : 0,
      };
    }"""
    )


def _finish(page) -> None:
    page.wait_for_function(
        "() => { const b = document.querySelectorAll('.message-assistant');"
        " const last = b[b.length - 1];"
        " return !!last && !!last.querySelector('.turn-header.is-completed'); }",
        timeout=60000,
    )
    page.wait_for_timeout(800)


def _send(page, text: str) -> None:
    page.fill("#chat-input", text)
    page.evaluate("() => window.KazmaChat.sendMessage()")


def _reveal_panel(page) -> None:
    page.evaluate(
        """() => {
      let s = document.getElementById('kz-shot');
      if (!s) {
        s = document.createElement('style');
        s.id = 'kz-shot';
        document.head.appendChild(s);
      }
      s.textContent = '.agent-progress.is-collapsed .agent-progress-body{display:block!important}';
    }"""
    )


def _hide_reveal(page) -> None:
    page.evaluate("() => { const s = document.getElementById('kz-shot'); if (s) s.remove(); }")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_two_step_narration_stays_in_the_panel(harness: Harness, lang: str) -> None:
    """(a) From the first tool call, the answer never holds narration."""
    from playwright.sync_api import sync_playwright

    _setting_on()
    first, second = _NARR[lang]
    final = _FINAL[lang]
    _SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            page.evaluate(_record(first))
            prompt = "what day is it?" if lang == "en" else "ما اليوم؟ عربي"
            _send(page, prompt)
            page.wait_for_function("() => window.__mid === true", timeout=60000)
            page.screenshot(path=str(_SHOTS / f"{lang}-mid.png"))
            _finish(page)
            page.screenshot(path=str(_SHOTS / f"{lang}-done.png"))
            states = _states(page)
            assert states, "the recorder saw no frames"
            stepped = [s for s in states if s["tools"] >= 1]
            assert stepped, states[-3:]
            for s in stepped:
                assert first not in s["answer"], s
                assert second not in s["answer"], s
            # Each narration, once in the panel, stays through the last frame.
            for narr in (first, second):
                seen = [i for i, s in enumerate(states) if narr in s["panel"]]
                assert seen, f"{narr!r} never appeared in the panel"
                for s in states[seen[0]:]:
                    assert narr in s["panel"], s
            seen_ids = []
            for s in states:
                if s["think"] and s["think"] != "-":
                    seen_ids.extend(s["think"].split(","))
            last_ids = set((states[-1]["think"] or "").split(",")) - {""}
            assert set(seen_ids) <= last_ids, (seen_ids, last_ids)
            last = states[-1]
            assert final in last["answer"], last
            assert final not in last["panel"], last
            # A reload draws the same panel and the same answer.
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(
                "() => { const t = document.querySelector('.message-assistant .message-text');"
                " return !!t && (t.textContent || '').trim().length > 0; }",
                timeout=30000,
            )
            page.wait_for_timeout(800)
            again = _snap(page)
            assert again and final in again["answer"], again
            assert first in again["panel"] and second in again["panel"], again
            assert first in again["panel"] and second in again["panel"], again
            assert final not in again["panel"], again
            assert again["collapsed"] is False, again
            thought = page.locator(
                ".message-assistant .turn-flow-think-title"
            ).first.text_content() or ""
            expect = "Thought for" if lang == "en" else "فكّر لمدة"
            assert expect in thought, thought
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_plain_reply_streams_in_the_answer(harness: Harness, lang: str) -> None:
    """(b) No tool: the reply streams in the answer region."""
    from playwright.sync_api import sync_playwright

    _setting_on()
    final = _FINAL[lang]
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            page.evaluate(_record("PLAIN-NEVER"))
            prompt = "PLAIN what day is it?" if lang == "en" else "PLAIN ما اليوم؟ عربي"
            _send(page, prompt)
            _finish(page)
            states = _states(page)
            growing = [
                s for s in states
                if not s["done"] and s["answer"] and final.startswith(s["answer"])
            ]
            assert growing, states[-5:]
            assert final in states[-1]["answer"], states[-1]
            assert all(final not in s["panel"] for s in states), states[-1]
        finally:
            browser.close()


def test_planted_remount_fails_the_mount_count(harness: Harness) -> None:
    """(c) Re-rendering the Thinking block under a new node is not one mount."""
    from playwright.sync_api import sync_playwright

    _setting_on()
    with sync_playwright() as p:
        browser, page = _open(p, harness, "en")
        try:
            page.evaluate(_record("PLAIN-NEVER"))
            _send(page, "PLAIN what day is it?")
            _finish(page)
            mounts = {s["think"] for s in _states(page) if s["think"] != "-"}
            assert len(mounts) == 1, mounts
            planted = page.evaluate(
                """() => {
              const b = document.querySelector('.message-assistant .turn-flow-think');
              if (!b) return null;
              const old = b.__id || '';
              const neu = b.cloneNode(true);
              b.replaceWith(neu);
              neu.__id = 'planted';
              return { old: old, now: neu.__id };
            }"""
            )
            assert planted and planted["now"] == "planted", planted
            assert planted["now"] != planted["old"]
            page.wait_for_function(
                """() => (window.__states || []).some((s) => s.indexOf('planted') >= 0)""",
                timeout=5000,
            )
            states = _states(page)
            seen_ids = []
            for s in states:
                if s["think"] and s["think"] != "-":
                    seen_ids.extend(s["think"].split(","))
            last_ids = set((states[-1]["think"] or "").split(",")) - {""}
            # The check the live turn uses. A remount puts an id in the
            # history that the last frame no longer shows.
            assert "planted" in last_ids, states[-3:]
            assert not (set(seen_ids) <= last_ids), (seen_ids, last_ids)
        finally:
            browser.close()


# ── A later turn's own words (2026-12-16) ────────────────────────────

from tests.e2e._later_turn_browser_cases import LaterTurnCases  # noqa: E402


class TestLaterTurn(LaterTurnCases):
    """A second turn that pauses, is approved or is stopped."""
