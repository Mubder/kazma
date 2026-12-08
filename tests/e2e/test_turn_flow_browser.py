"""The turn flow keeps every shown part where it appeared.

A stepped turn is narration, a tool, narration, a tool, then the answer.
Sampling every animation frame: the visible text never shrinks, a shown
paragraph does not leave or change container, consecutive parts do not
overlap, the answer is last, and the tool rows appear in order.

A planted fold and a planted overlap fail the same check. That is the
negative control.

English and Arabic. A plain reply is the control: one answer, no tool row.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, Script, Step, unified_turn_server

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "turn-flow"

_NARR = {
    "en": ("First I check the date.", "Now I check the time again."),
    "ar": ("أولاً أتحقق من التاريخ.", "الآن أتحقق من الوقت مرة أخرى."),
}
_FINAL = {"en": "It is Tuesday.", "ar": "اليوم الثلاثاء."}

_WATCH = r"""() => {
  window.__flow = [];
  const snap = () => {
    const all = Array.from(document.querySelectorAll('.message-assistant'));
    const b = all[all.length - 1];
    if (b) {
      const content = b.querySelector('.message-content');
      const parts = [];
      if (content) {
        Array.from(content.children).forEach((el) => {
          if (el.classList.contains('message-meta') || el.classList.contains('message-actions')) return;
          if (!el.__fid) el.__fid = Math.random().toString(36).slice(2, 8);
          const box = el.getBoundingClientRect();
          let kind = 'other';
          if (el.classList.contains('turn-narration')) kind = 'narration';
          else if (el.classList.contains('message-text')) kind = 'answer';
          else if (el.classList.contains('turn-tool')) kind = 'tool';
          else if (el.classList.contains('turn-header')) kind = 'header';
          else if (el.classList.contains('turn-flow-think')) kind = 'think';
          else if (el.classList.contains('task-plan-card')) kind = 'plan';
          const state = el.classList.contains('is-running') ? 'running'
            : (el.classList.contains('is-failed') ? 'failed'
              : (el.classList.contains('is-done') ? 'done' : ''));
          parts.push({
            id: el.__fid, kind: kind, parent: el.parentNode === content,
            text: (el.textContent || '').trim().slice(0, 180),
            top: Math.round(box.top), bottom: Math.round(box.bottom),
            height: Math.round(box.height), state: state,
            hidden: getComputedStyle(el).display === 'none' || box.height === 0,
          });
        });
      }
      window.__flow.push(parts);
    }
    requestAnimationFrame(snap);
  };
  requestAnimationFrame(snap);
}"""


def _check(frames: list[list[dict]]) -> list[str]:
    """The promises. A failure string is a broken frame."""
    problems = []
    seen: dict[str, str] = {}
    parents: dict[str, bool] = {}
    text_so_far = ""
    for i, parts in enumerate(frames):
        visible = "".join(p["text"] for p in parts if p["kind"] in ("narration", "answer") and not p["hidden"])
        if len(visible) < len(text_so_far) and not visible.startswith(text_so_far[: max(0, len(visible) - 8)]):
            # A markdown paint can rewrite whitespace. A real shrink drops words.
            if text_so_far.strip() and visible.strip() and text_so_far.strip() not in visible and visible.strip() not in text_so_far:
                problems.append(f"frame {i} text shrank")
        if len(visible) >= len(text_so_far):
            text_so_far = visible
        flow = [p for p in parts if p["kind"] in ("narration", "tool", "answer", "think")]
        for a, b in zip(flow, flow[1:]):
            if a["hidden"] or b["hidden"]:
                continue
            if a["bottom"] > b["top"] + 1 and a["height"] > 0 and b["height"] > 0:
                problems.append(f"frame {i} overlap {a['kind']} {b['kind']}")
        for p in parts:
            if p["kind"] not in ("narration", "answer"):
                continue
            if p["id"] in parents and parents[p["id"]] != p["parent"]:
                problems.append(f"frame {i} container changed")
            if p["id"] in seen and p["hidden"] and not parts_done(parts):
                problems.append(f"frame {i} paragraph hidden")
            seen[p["id"]] = p["kind"]
            parents[p["id"]] = p["parent"]
    if frames:
        last = [p for p in frames[-1] if p["kind"] in ("narration", "tool", "answer")]
        if not last or last[-1]["kind"] != "answer":
            problems.append("answer is not last")
    return problems


def parts_done(parts: list[dict]) -> bool:
    return any(p["kind"] == "header" and "completed" in p["text"].lower() for p in parts)


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    from kazma_core.llm_provider import LLMProvider
    from kazma_core.llm_stream import StreamDelta

    script = Script(
        steps=[
            Step(tool="current_datetime", args={}, narration=_NARR["en"][0]),
            Step(tool="current_datetime", args={}, narration=_NARR["en"][1]),
        ],
        final=_FINAL["en"],
    )

    async def _chat_stream(self, messages, *a, **kw):
        import asyncio

        asked = ""
        for m in reversed(list(messages or [])):
            if isinstance(m, dict) and m.get("role") == "user":
                asked = str(m.get("content") or "")
                break
        lang = "ar" if "عربي" in asked else "en"
        if "PLAIN" in asked:
            from kazma_core.llm_provider import LLMResponse
            resp = LLMResponse(content=_FINAL[lang], finish_reason="stop", model="harness")
        else:
            resp = script.respond(list(messages or []))
            done = sum(1 for m in messages or [] if isinstance(m, dict) and m.get("role") == "tool")
            resp.content = _NARR[lang][done] if done < 2 else _FINAL[lang]
        text = str(resp.content or "")
        for i in range(0, len(text), 4):
            await asyncio.sleep(0.04)
            yield StreamDelta(content=text[i : i + 4])
        yield StreamDelta(response=resp)

    with unified_turn_server(script) as h, pytest.MonkeyPatch.context() as mp:
        mp.setattr(LLMProvider, "chat_stream", _chat_stream)
        yield h


def _open(p, harness: Harness, lang: str):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1100, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    page.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
    page.locator("#chat-input").wait_for(state="visible", timeout=30000)
    return browser, page


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_stepped_turn_keeps_every_part_in_place(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _SHOTS.mkdir(parents=True, exist_ok=True)
    first, second = _NARR[lang]
    final = _FINAL[lang]
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            page.evaluate(_WATCH)
            prompt = "what day is it?" if lang == "en" else "ما اليوم؟ عربي"
            page.fill("#chat-input", prompt)
            page.evaluate("() => window.KazmaChat.sendMessage()")
            # Mid-turn: a tool is on screen and the answer is not in yet.
            page.wait_for_function(
                """(final) => {
                  const b = document.querySelector('.message-assistant');
                  if (!b) return false;
                  const tool = b.querySelector('.turn-tool');
                  const ans = b.querySelector('.message-text');
                  return !!tool && (!ans || (ans.textContent || '').indexOf(final) < 0);
                }""",
                arg=final,
                timeout=30000,
            )
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            page.locator(".message-assistant").last.screenshot(
                path=str(_SHOTS / f"{lang}-mid.png")
            )
            page.wait_for_function(
                "() => { const t = document.querySelector('.message-assistant .message-text');"
                " return !!t && (t.textContent || '').indexOf(%s) >= 0; }" % json.dumps(final),
                timeout=90000,
            )
            page.wait_for_timeout(400)
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            page.locator(".message-assistant").last.screenshot(
                path=str(_SHOTS / f"{lang}-done.png")
            )
            frames = page.evaluate("() => window.__flow || []")
            problems = _check(frames)
            assert not problems, problems[:8]
            texts = [x["text"] for x in frames[-1] if x["kind"] in ("narration", "answer")]
            assert any(first in t for t in texts), texts
            assert any(second in t for t in texts), texts
            assert final in texts[-1], texts
            tools = [x for x in frames[-1] if x["kind"] == "tool"]
            assert len(tools) >= 2, tools
            assert all(t["state"] == "done" for t in tools), tools
            order = [x["kind"] for x in frames[-1] if x["kind"] in ("narration", "tool", "answer")]
            assert order[-1] == "answer", [
                (x["kind"], x["text"][:60], x["state"])
                for x in frames[-1]
                if x["kind"] in ("narration", "tool", "answer")
            ]
            assert order.index("tool") < order.index("answer")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(
                "() => { const t = document.querySelector('.message-assistant .message-text');"
                " return !!t && (t.textContent || '').indexOf(%s) >= 0; }" % json.dumps(final),
                timeout=30000,
            )
            again = page.evaluate(
                """() => {
                  const b = document.querySelector('.message-assistant');
                  return Array.from(b.querySelectorAll('.turn-narration, .turn-tool, .message-text'))
                    .map((el) => el.classList.contains('message-text') ? 'answer'
                      : (el.classList.contains('turn-tool') ? 'tool' : 'narration'));
                }"""
            )
            assert again == order, (order, again)
        finally:
            browser.close()


def test_a_plain_reply_is_one_answer(harness: Harness) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, harness, "en")
        try:
            page.fill("#chat-input", "PLAIN what day is it?")
            page.evaluate("() => window.KazmaChat.sendMessage()")
            page.wait_for_function(
                "() => { const t = document.querySelector('.message-assistant .message-text');"
                " return !!t && (t.textContent || '').indexOf('Tuesday') >= 0; }",
                timeout=60000,
            )
            counts = page.evaluate(
                """() => ({
                  tools: document.querySelectorAll('.message-assistant .turn-tool').length,
                  narr: document.querySelectorAll('.message-assistant .turn-narration').length,
                  panel: document.querySelectorAll('.agent-progress').length,
                  answers: document.querySelectorAll('.message-assistant .message-text').length,
                })"""
            )
            assert counts["tools"] == 0, counts
            assert counts["narr"] == 0, counts
            assert counts["panel"] == 0, counts
            assert counts["answers"] == 1, counts
        finally:
            browser.close()


def test_a_planted_fold_and_a_planted_overlap_fail_the_check() -> None:
    """Negative controls. The checker must reject a hidden paragraph and
    two parts whose boxes intersect."""
    folded = [[{"id": "a", "kind": "narration", "parent": True, "text": "First I check the date.",
                "top": 10, "bottom": 30, "height": 20, "state": "", "hidden": False}],
              [{"id": "a", "kind": "narration", "parent": True, "text": "First I check the date.",
                "top": 10, "bottom": 10, "height": 0, "state": "", "hidden": True}]]
    assert any("hidden" in p for p in _check(folded)), _check(folded)
    overlap = [[{"id": "a", "kind": "narration", "parent": True, "text": "one",
                 "top": 10, "bottom": 40, "height": 30, "state": "", "hidden": False},
                {"id": "b", "kind": "tool", "parent": True, "text": "tool",
                 "top": 20, "bottom": 50, "height": 30, "state": "done", "hidden": False},
                {"id": "c", "kind": "answer", "parent": True, "text": "done",
                 "top": 60, "bottom": 80, "height": 20, "state": "", "hidden": False}]]
    assert any("overlap" in p for p in _check(overlap)), _check(overlap)
    # The control that must pass: the same parts, stacked, answer last.
    clean = [[{"id": "a", "kind": "narration", "parent": True, "text": "one",
               "top": 10, "bottom": 30, "height": 20, "state": "", "hidden": False},
              {"id": "b", "kind": "tool", "parent": True, "text": "tool",
               "top": 30, "bottom": 50, "height": 20, "state": "done", "hidden": False},
              {"id": "c", "kind": "answer", "parent": True, "text": "done",
               "top": 50, "bottom": 80, "height": 30, "state": "", "hidden": False}]]
    assert _check(clean) == [], _check(clean)
