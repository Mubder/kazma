"""Help: the Kazma Guide's panel in a browser, in English and Arabic (Phase 1).
Run from ``tests/e2e/test_header_menus_on_top.py`` (Help opens from the
account menu, a header menu), which the browser CI job names.

The real app under uvicorn (``unified_turn_server``), reached by the
sidebar: the account menu's Help opens the panel; a question typed in the
page's language is understood (a stub of ``guide.understand_async``: no
model is loaded) and its topic's reviewed answer is shown in its own
language and direction; "Not this? All topics" goes back to the menu, and a
topic picked there opens. While typed questions are not understood the menu
is the whole panel, opening with why.

Set ``KAZMA_TEST_SHOTS`` to a folder to keep screenshots (light and dark).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

QUESTIONS = {"en": "How do I make Kazma forget something?", "ar": "كيف أجعل كاظمه تنسى شيئًا؟"}


def _title(topic: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(f"guide.{topic}.title", lang)


@pytest.fixture
def stubbed(monkeypatch):
    from kazma_core import guide
    from kazma_core.guide.router import Decision
    from kazma_core.guide.understanding import Understood

    asked: list[str] = []

    async def understood(question: str, **_kw) -> Understood:
        asked.append(question)
        topic = "memory.forget" if question in QUESTIONS.values() else ""
        return Understood(Decision("answer", topic=topic) if topic else Decision("menu", reason="not_sure"))

    monkeypatch.setattr(guide, "understand_async", understood)
    monkeypatch.setattr(guide, "model_state", lambda: ("stub-model", ""))
    return asked


def _shot(page, name: str) -> None:
    folder = os.environ.get("KAZMA_TEST_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(400)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def _theme(page, mode: str) -> None:
    page.locator(".user-menu-btn").click()
    page.locator(f'#account-menu [data-theme-choice="{mode}"]').click()
    page.wait_for_function(f"document.documentElement.getAttribute('data-theme') === '{mode}'")
    page.keyboard.press("Escape")


def _open_help(page) -> None:
    page.locator(".user-menu-btn").click()
    page.locator("#account-menu #open-guide").click()
    page.locator("#guide-panel").wait_for(state="visible")
    page.wait_for_function("() => { const s = window.Alpine && Alpine.store('guide'); return s && s.menu; }")


def _arrive(page, base: str) -> None:
    """Home, then Memory by the sidebar (a soft navigation)."""
    page.goto(base + "/", wait_until="domcontentloaded")
    open_pages(page)
    page.locator("a.nav-link[href='/memory']").first.click()
    page.wait_for_function("location.pathname === '/memory'", timeout=20000)


def _walk(page, lang: str, theme: str, asked: list[str]) -> None:
    page_dir = "rtl" if lang == "ar" else "ltr"
    assert page.evaluate("document.documentElement.dir") == page_dir
    _theme(page, theme)
    _open_help(page)
    panel = page.locator("#guide-panel")
    assert page.evaluate("Alpine.store('guide').reply") is None, "each opening starts at the menu"
    assert panel.get_by_role("dialog").get_attribute("aria-labelledby") == "guide-title"
    assert panel.locator("#guide-title").inner_text() == ("دليل كاظمه" if lang == "ar" else "Kazma Guide")
    question = panel.locator("#guide-question")
    assert question.is_visible() and question.get_attribute("maxlength") == "1000"
    assert panel.locator("label[for='guide-question']").is_visible()
    _shot(page, f"guide-menu-{lang}-{theme}")

    question.fill(QUESTIONS[lang])
    panel.locator("#guide-ask").click()
    page.wait_for_function(
        "() => Alpine.store('guide').reply && Alpine.store('guide').reply.topic === 'memory.forget'")
    heading = panel.locator("#guide-answer-title")
    heading.wait_for(state="visible")
    assert heading.inner_text() == _title("memory.forget", lang)
    reply = panel.locator(".guide-reply")
    assert reply.get_attribute("lang") == lang and reply.get_attribute("dir") == page_dir
    assert reply.get_attribute("translate") == "no"
    assert asked[-1] == QUESTIONS[lang], "the question went to the Guide as typed"
    assert question.input_value() == "", "an answered question leaves the box (the Guide review, L3)"
    assert panel.locator(".guide-actions a[href='/memory']").count() == 1
    _shot(page, f"guide-answer-{lang}-{theme}")

    panel.locator("#guide-not-this").click()
    topic = panel.locator(".guide-menu button.guide-topic[data-topic='problems.whats_wrong']")
    topic.wait_for(state="visible")
    topic.click()
    page.wait_for_function(
        "() => Alpine.store('guide').reply && Alpine.store('guide').reply.topic === 'problems.whats_wrong'")
    assert heading.inner_text() == _title("problems.whats_wrong", lang)
    # The admin (sign-in is off here) reads what Kazma's own check found, and checks again.
    rows = panel.locator(".guide-results .guide-result")
    rows.first.wait_for(state="visible")
    assert rows.first.get_attribute("data-code") in ("NONE_OPEN", "OPEN_PROBLEMS", "DIAGNOSIS_INCONCLUSIVE")
    assert panel.locator(".guide-results").get_attribute("dir") == page_dir
    again = panel.locator("#guide-check-again")
    again.click()
    page.wait_for_function("() => !Alpine.store('guide').checking")
    assert rows.count() >= 1
    _shot(page, f"guide-topic-{lang}-{theme}")
    # The answered question has left the box: Escape closes without asking.
    page.keyboard.press("Escape")
    panel.wait_for(state="detached")


def test_help_answers_a_question_and_opens_a_topic(stubbed) -> None:
    from playwright.sync_api import sync_playwright

    errors: list[str] = []
    with unified_turn_server() as h:
        host = h.base.split("//", 1)[1].split(":", 1)[0]
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for lang in ("en", "ar"):
                    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                    ctx.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
                    page = ctx.new_page()
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    _arrive(page, h.base)
                    for theme in ("light", "dark"):
                        _walk(page, lang, theme, stubbed)
                    ctx.close()
            finally:
                browser.close()
    assert errors == [], errors


def test_the_menu_is_the_whole_panel_while_questions_are_not_understood(stubbed, monkeypatch) -> None:
    from kazma_core import guide
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(guide, "model_state", lambda: ("", "memory_off"))
    with unified_turn_server() as h, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            _arrive(page, h.base)
            _open_help(page)
            panel = page.locator("#guide-panel")
            # No question box: waited for, as the panel draws the topics' reply.
            panel.locator("#guide-question").wait_for(state="hidden", timeout=10000)
            assert "memory is off" in panel.locator(".guide-reply").inner_text()
            panel.locator(".guide-menu button.guide-topic[data-topic='memory.forget']").click()
            panel.locator("#guide-answer-title").wait_for(state="visible")
            assert stubbed == [], "nothing typed was asked"
            # Once typed questions are understood again, opening Help again
            # offers the box, without a page reload (the Guide re-review, N7).
            page.keyboard.press("Escape")
            panel.wait_for(state="detached")
            monkeypatch.setattr(guide, "model_state", lambda: ("stub-model", ""))
            _open_help(page)
            page.locator("#guide-panel #guide-question").wait_for(state="visible", timeout=10000)
        finally:
            browser.close()
