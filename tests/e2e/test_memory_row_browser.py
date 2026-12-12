"""The "Memory used" row under a chat answer, in the real page.

Owner, 10 Dec (reproduced on live: all six on one page dead): "Show more"
under "Memory used" did nothing. The toggle was a per-list click listener
(``_wireStepToggles``) on ``.agent-progress-steps`` lists only, and since the
turn view the memory row is painted on its own (``div.turn-memory``), so no
listener ever saw the click. Now one delegated listener on the chat messages
answers every ``.step-show-more`` (gate: ``tests/test_step_show_more_gate.py``).

Held, in English and Arabic, on a chat reached by the sidebar (soft
navigation re-runs the page's scripts): Show more expands the memory lines,
Show less folds them, and each click toggles once (two listeners would
cancel out).

Its lines (owner, 9 Dec): each keeps the PAGE's direction and starts with a
kind tag, so the tags line up at the page's start edge; the memory text sits
in its own ``<bdi>`` with its own direction (an English memory stays
left-to-right in the Arabic page, an Arabic one right-to-left in the English).

Its face (owner, 11 Dec): the lines are prose, so they are in Kazma's text
face, not the code stack, which had no Kazma font at all; and code is in
Kazma's faces too: Latin in IBM Plex Mono, Arabic in Kazma's Arabic face,
both shipped with every install (gate: ``tests/test_ui_font_stacks.py``).
"""

from __future__ import annotations

import copy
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

_FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "unified_turn" / "messages" / "memory_used.json"
)
_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "memory-row"
_WORDS = {
    "en": {"more": "Show more ▾", "less": "Show less ▴"},
    "ar": {"more": "عرض المزيد ▾", "less": "عرض أقل ▴"},
}


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _plant() -> str:
    from kazma_ui.session_manager import get_session_manager

    fixture = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    answer = copy.deepcopy(fixture["message"])
    sid = "e2e-mem-" + uuid.uuid4().hex[:12]
    answer["turn_id"] = "utb-" + sid
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Memory row"
    sess.messages = [
        {"role": "user", "content": "Where do I live?", "ts": "2026-12-10T09:00:00+00:00"},
        answer,
    ]
    sm.put(sess)
    return sid


def _open_by_sidebar(p, harness: Harness, lang: str, sid: str, viewport=None):
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport=viewport or {"width": 1280, "height": 900})
    context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
    open_pages(page)
    page.locator("a.nav-link[href='/chat']").first.click()
    page.wait_for_function("location.pathname === '/chat'", timeout=15000)
    page.locator(".turn-memory .step-show-more").first.wait_for(state="visible", timeout=20000)
    page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
    return browser, page, errors


def _state(page) -> dict:
    return page.evaluate(
        """() => {
          const row = document.querySelector('.turn-memory');
          const det = row.querySelector('.step-detail');
          const btn = row.querySelector('.step-show-more');
          return {open: det.classList.contains('is-expanded'),
                  clamped: det.classList.contains('is-clamped'),
                  label: btn.textContent, data: btn.getAttribute('data-open')};
        }"""
    )


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_show_more_under_memory_used_opens_and_folds(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open_by_sidebar(p, harness, lang, sid)
        try:
            before = _state(page)
            stray = page.evaluate(
                "() => [...document.querySelectorAll('.step-show-more')]"
                ".filter((b) => !b.closest('#chat-messages')).length"
            )
            page.locator(".turn-memory .step-show-more").first.click()
            opened = _state(page)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".turn-memory").first.screenshot(path=str(_SHOTS / f"memory-open-{lang}.png"))
            page.locator(".turn-memory .step-show-more").first.click()
            folded = _state(page)
        finally:
            browser.close()
    assert errors == []
    assert stray == 0  # every Show more sits under the one delegated listener
    assert before == {"open": False, "clamped": True, "label": _WORDS[lang]["more"], "data": "0"}
    assert opened == {"open": True, "clamped": False, "label": _WORDS[lang]["less"], "data": "1"}
    assert folded == before


_LINES = """() => [...document.querySelectorAll('.turn-memory .memory-line')].map((l) => {
  const tag = l.querySelector('.memory-kind-tag').getBoundingClientRect();
  const text = l.querySelector('.memory-text');
  return {lineDir: getComputedStyle(l).direction, textDir: getComputedStyle(text).direction,
          tagLeft: Math.round(tag.left), tagRight: Math.round(tag.right),
          text: text.textContent.slice(0, 12)};
})"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_memory_lines_keep_the_page_direction(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open_by_sidebar(p, harness, lang, sid)
        try:
            page.locator(".turn-memory .step-show-more").first.click()
            lines = page.evaluate(_LINES)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".turn-memory").first.screenshot(path=str(_SHOTS / f"memory-lines-{lang}.png"))
        finally:
            browser.close()
    assert errors == []
    page_dir = "rtl" if lang == "ar" else "ltr"
    assert len(lines) == 4, lines
    assert {line["lineDir"] for line in lines} == {page_dir}, lines
    by_text = {line["text"]: line["textDir"] for line in lines}
    assert by_text["user lives_i"] == "ltr", by_text
    assert by_text["المستخدم يفض"] == "rtl", by_text
    # Every kind tag starts at the same (the page's start) edge.
    edge = "tagRight" if lang == "ar" else "tagLeft"
    assert len({line[edge] for line in lines}) == 1, lines


_FACES = """async () => {
  const text = document.querySelector('.turn-memory .memory-text');
  const code = document.createElement('code');
  code.textContent = 'x';
  document.getElementById('chat-messages').appendChild(code);
  // Not the `font` shorthand: it reads '' when a longhand (the English
  // page's tabular numerals) has no shorthand form.
  const cs = getComputedStyle(code);
  const codeFont = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const arabic = (await document.fonts.load(codeFont, '\u0628\u064a\u062a')).map((f) => f.family);
  const latin = (await document.fonts.load(codeFont, 'abc 123')).map((f) => f.family);
  code.remove();
  return {memoryFamily: getComputedStyle(text).fontFamily, arabicInCode: arabic, latinInCode: latin};
}"""


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_memory_lines_and_arabic_code_are_in_kazmas_face(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open_by_sidebar(p, harness, lang, sid)
        try:
            page.locator(".turn-memory .step-show-more").first.click()
            faces = page.evaluate(_FACES)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            page.locator(".turn-memory").first.screenshot(path=str(_SHOTS / f"memory-face-{lang}.png"))
        finally:
            browser.close()
    assert errors == []
    family = faces["memoryFamily"]
    assert "IBM Plex Sans" in family, family  # Kazma's face, not the code stack
    assert "monospace" not in family and "Mono" not in family, family
    # Code is in the shipped faces: Arabic in Kazma's Arabic face, Latin in
    # IBM Plex Mono (load() rejects, failing the test, if a file is missing).
    arabic = [f.strip("\"'") for f in faces["arabicInCode"]]
    latin = [f.strip("\"'") for f in faces["latinInCode"]]
    assert "Kazma Arabic" in arabic, faces
    assert latin == ["IBM Plex Mono"], faces



@pytest.mark.parametrize("lang", ["en", "ar"])
def test_inspection_follows_the_selected_header(harness: Harness, lang: str) -> None:
    """A later streaming answer offers itself without taking over the panel."""
    from playwright.sync_api import sync_playwright

    sid = _plant()
    with sync_playwright() as p:
        browser, page, errors = _open_by_sidebar(p, harness, lang, sid)
        try:
            page.set_default_timeout(7000)
            panel = page.locator("#task-details")
            content = page.locator("#details-body")
            first = page.locator(".inspect-turn").first
            panel.wait_for(state="hidden")
            assert not content.text_content()
            assert page.locator(".turn-memory").first.evaluate(
                "el => !!el.parentElement.querySelector('.message-text ~ .turn-memory')")
            excerpt = page.locator(".turn-memory .memory-text").first
            excerpt.wait_for(state="hidden")
            first.click()
            panel.wait_for()
            assert excerpt.text_content() in content.inner_text()
            page.locator("#details-latest").wait_for(state="hidden")
            assert first.get_attribute("aria-pressed") == "true"
            handle = page.locator('[data-col="chat-details"]')
            width = panel.bounding_box()["width"]
            handle.press("ArrowLeft" if lang == "en" else "ArrowRight")
            assert panel.bounding_box()["width"] > width
            page.evaluate("""() => {
                KazmaChat.beginObservedTurn({turn_id: 'later', content: '2 + 2'});
                KazmaChat.applyTurnEvent({type: 'token', turn_id: 'later', content: '4'});
            }""")
            assert page.locator(".inspect-turn").count() == 2
            page.locator("#details-latest").wait_for()
            assert first.get_attribute("aria-pressed") == "true"
            assert excerpt.text_content() in content.inner_text()
            page.locator("#details-latest").click()
            assert first.get_attribute("aria-pressed") == "false", (errors, page.evaluate(
                "[...document.querySelectorAll('.turn-header')].map(h => [h.dataset.turnId, "
                "h.querySelector('.inspect-turn')?.getAttribute('aria-pressed')])"))
            assert page.locator(".inspect-turn").last.get_attribute("aria-pressed") == "true"
            assert excerpt.text_content() not in content.inner_text()
            page.evaluate("() => KazmaChat.newSession()")
            assert not content.text_content()
            assert page.locator("#details-empty").is_visible()
            page.locator("#details-close").click()
            panel.wait_for(state="hidden")
            assert errors == []
        finally:
            browser.close()
