"""The plan outline: long-task steps, option B (owner, approved 10 Dec).

Each tool folds under the plan step that was running when it was called
(the turn document records it: ``tests/test_tool_plan_step.py``); a finished
step folds to one line with its tool count; the running step is open; the
tool rows are thin (22 px); the outline is the plan card, so the folded
tools are no longer rows of their own in the flow. A tool called before any
plan stays a row in the flow.

Held in English and Arabic on a stored long task, reached by the sidebar:
the folds, the counts, the row height, the flow, and that the reader's click
opens a finished step.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "plan-outline"
_COUNT = {"en": "2 tools", "ar": "أداتان"}


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _plant() -> str:
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-outline-" + uuid.uuid4().hex[:12]
    parts = [
        {"type": "tool", "name": "web_search", "call_id": "c0", "state": "done", "result": "3 results"},
        # The task waits for the person mid-step: a finished turn shows a
        # running step only then (TD.planAtTurnEnd, 2026-12-15).
        {"type": "plan", "waiting": True, "steps": [
            {"n": 1, "id": "s1", "title": "Read the sources", "status": "done"},
            {"n": 2, "id": "s2", "title": "اكتب الملخص", "status": "running"},
            {"n": 3, "id": "s3", "title": "Check the dates", "status": "pending"},
        ]},
        {"type": "tool", "name": "read_url", "call_id": "c1", "state": "done", "step": "s1",
         "summary": "https://example.com/a", "result": "page a"},
        {"type": "tool", "name": "read_url", "call_id": "c2", "state": "done", "step": "s1",
         "summary": "https://example.com/b", "result": "page b"},
        {"type": "tool", "name": "file_write", "call_id": "c3", "state": "done", "step": "s2",
         "summary": "summary.md", "result": "written"},
        {"type": "text", "text": "Working on the summary."},
    ]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Long task"
    sess.messages = [
        {"role": "user", "content": "Summarise the sources.", "ts": "2026-12-10T09:00:00+00:00"},
        {"role": "assistant", "turn_id": "utb-" + sid, "content": "Working on the summary.", "parts": parts},
    ]
    sm.put(sess)
    return sid


_READ = """() => {
  const card = document.querySelector('.task-plan-card');
  const folds = [...card.querySelectorAll('details.task-plan-fold')].map((d) => ({
    step: d.getAttribute('data-step'), open: d.open,
    count: (d.querySelector('.task-plan-tool-count') || {}).textContent || '',
    tools: d.querySelectorAll('.task-plan-tool').length}));
  const row = card.querySelector('details[open] .task-plan-tool');
  return {folds, rowHeight: row ? row.getBoundingClientRect().height : 0,
          flowTools: [...document.querySelectorAll('.turn-tool .turn-tool-label')].map((e) => e.textContent)};
}"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_tools_fold_under_their_plan_step(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
            page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            open_pages(page)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'", timeout=15000)
            page.locator(".task-plan-card details.task-plan-fold").first.wait_for(state="attached", timeout=20000)
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            got = page.evaluate(_READ)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".task-plan-card").first.screenshot(path=str(_SHOTS / f"outline-{lang}.png"))
            page.locator("details[data-step='s1'] > summary").click()
            opened = page.evaluate("() => document.querySelector(\"details[data-step='s1']\").open")
        finally:
            browser.close()
    assert errors == []
    folds = {f["step"]: f for f in got["folds"]}
    assert folds["s1"]["open"] is False and folds["s1"]["tools"] == 2, folds
    assert folds["s1"]["count"] == _COUNT[lang], folds
    assert folds["s2"]["open"] is True and folds["s2"]["tools"] == 1, folds
    assert "s3" not in folds  # no tools: a plain line
    assert got["rowHeight"] == 22, got
    # Folded tools are not rows of their own; the one called before the plan is.
    assert len(got["flowTools"]) == 1, got
    assert opened is True
