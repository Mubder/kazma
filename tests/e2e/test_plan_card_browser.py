"""The plan card on the chat page, in English and in Arabic.

A scripted turn records a two-step plan. The card shows each step's status
from the catalog and each title in its own direction. The scripted model
answers without closing the steps, so the check stops the task and the
person is told how to continue. With the runtime switch off, the page has
no card. Reached by the sidebar.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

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

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "plan-card"

_TITLE = {"en": "Check the date", "ar": "تحقق من التاريخ"}
_SECOND = {"en": "Check the time", "ar": "تحقق من الوقت"}
_FINAL = {"en": "It is Tuesday.", "ar": "اليوم الثلاثاء."}
_CONTINUE = {
    "en": "Reply with how you want to continue.",
    "ar": "للمتابعة، أرسل رسالة توضّح ما تريد استكماله.",
}
_STATUS = {"en": "Running", "ar": "جارٍ"}
_TONE = {
    "done": "tone-success",
    "running": "tone-accent",
    "pending": "tone-muted",
    "blocked": "tone-danger",
    "failed": "tone-danger",
}
_THEMES = ("dark", "light")


class _PlanScript(Script):
    def respond(self, messages: list[dict[str, Any]]) -> Any:
        from kazma_core.llm_provider import LLMResponse

        asked = " ".join(
            str(m.get("content") or "") for m in messages or [] if isinstance(m, dict)
        )
        lang = "ar" if "عربي" in asked else "en"
        done = sum(
            1 for m in messages or []
            if isinstance(m, dict) and str(m.get("role") or "") == "tool"
        )
        if done >= 1:
            return LLMResponse(content=_FINAL[lang], finish_reason="stop", model="harness")
        resp = super().respond(messages)
        if getattr(resp, "tool_calls", None):
            resp.tool_calls[0].arguments = {
                "action": "create",
                "steps": [
                    {"title": _TITLE[lang], "kind": "read"},
                    {"title": _SECOND[lang], "kind": "read"},
                ],
            }
        return resp


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    script = _PlanScript(steps=[
        Step(tool="task_plan", args={"action": "create", "steps": [
            {"title": "Check the date", "kind": "read"},
        ]}),
    ])
    with unified_turn_server(script) as h:
        yield h


def _runtime(on: bool) -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set("agent.task_runtime.enabled", on, category="agent")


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
    page.wait_for_function("() => !!window.KazmaChat", timeout=20000)
    return browser, page


def _send(page, text: str) -> None:
    page.fill("#chat-input", text)
    page.evaluate("() => window.KazmaChat.sendMessage()")


def _theme(page, theme: str) -> None:
    page.evaluate("(t) => document.documentElement.setAttribute('data-theme', t)", theme)


def _contrast(page) -> list[dict]:
    """Contrast of each status label and the waiting line against the card."""
    return page.evaluate(
        """() => {
          function lin(c) {
            c = c / 255;
            return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
          }
          function L(rgb) {
            return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
          }
          function parse(s) {
            return String(s).match(/[\\d.]+/g).slice(0, 3).map(Number);
          }
          function ratio(el) {
            const card = el.closest('.task-plan-card');
            const fg = parse(getComputedStyle(el).color);
            const bg = parse(getComputedStyle(card).backgroundColor);
            const a = L(fg), b = L(bg);
            return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
          }
          const out = [];
          document.querySelectorAll(
            '.task-plan-card .task-plan-status, .task-plan-card .task-plan-wait'
          ).forEach((el) => {
            out.push({ text: (el.textContent || '').trim(), ratio: ratio(el) });
          });
          return out;
        }"""
    )


def _assert_contrast(page) -> None:
    for item in _contrast(page):
        assert item["ratio"] >= 4.5, item


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_plan_card_shows_each_step(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _runtime(True)
    _SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            prompt = "what day is it?" if lang == "en" else "ما اليوم؟ عربي"
            _send(page, prompt)
            page.wait_for_function(
                """(title) => {
                  const card = document.querySelector('.task-plan-card');
                  return !!card && (card.textContent || '').indexOf(title) >= 0;
                }""",
                arg=_TITLE[lang],
                timeout=60000,
            )
            assert page.locator(".task-plan-mark").count() >= 1
            running = page.locator(".task-plan-step[data-status='running'] .task-plan-status")
            if running.count():
                assert (running.first.text_content() or "") == _STATUS[lang]
                assert "tone-accent" in (running.first.get_attribute("class") or "")
            assert page.locator(".task-plan-card bdi").count() >= 1
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            for theme in _THEMES:
                _theme(page, theme)
                page.locator(".message-assistant").last.screenshot(
                    path=str(_SHOTS / f"{lang}-mid-{theme}.png")
                )
            page.wait_for_function(
                "() => { const b = document.querySelectorAll('.message-assistant');"
                " const last = b[b.length - 1];"
                " return !!last && !!last.querySelector('.turn-header.is-completed'); }",
                timeout=60000,
            )
            done = page.locator(".message-assistant").last.inner_text()
            assert _TITLE[lang] in done
            assert _SECOND[lang] in done
            assert _CONTINUE[lang] in done
            assert page.locator(".task-plan-card").count() == 1
        finally:
            browser.close()


def test_runtime_off_shows_no_card(harness: Harness) -> None:
    """Negative control: the switch off leaves the page without a plan card."""
    from playwright.sync_api import sync_playwright

    _runtime(False)
    with sync_playwright() as p:
        browser, page = _open(p, harness, "en")
        try:
            _send(page, "what day is it?")
            page.wait_for_function(
                "() => { const b = document.querySelectorAll('.message-assistant');"
                " const last = b[b.length - 1];"
                " return !!last && !!last.querySelector('.turn-header.is-completed'); }",
                timeout=60000,
            )
            assert page.locator(".task-plan-card").count() == 0
        finally:
            _runtime(True)
            browser.close()


_FIVE = {
    "en": [
        ("Find the date", "done", "Done", "done"),
        ("Find the time", "running", "Running", "running"),
        ("Read the zone", "pending", "Pending", "pending"),
        ("Ask before sending", "blocked", "Blocked", "blocked"),
        ("Write the note", "failed", "Failed", "failed"),
    ],
    "ar": [
        ("تحقق من التاريخ", "done", "تم", "done"),
        ("تحقق من الوقت", "running", "جارٍ", "running"),
        ("اقرأ المنطقة", "pending", "بانتظار", "pending"),
        ("اسأل قبل الإرسال", "blocked", "موقوف", "blocked"),
        ("اكتب الملاحظة", "failed", "فشل", "failed"),
    ],
}
_DONE4 = {
    "en": [
        "Find today's date",
        "Find the time in Kuwait",
        "Compare the two",
        "Say which day it is",
    ],
    "ar": [
        "جد تاريخ اليوم",
        "جد الوقت في الكويت",
        "قارن بينهما",
        "قل أي يوم هو",
    ],
}


def _plant(lang: str, steps: list[dict], *, waiting: bool, final: str) -> str:
    import uuid

    from kazma_ui.reply_sink import open_reply_turn
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.turn_runtime import persist_reply

    sid = "e2e-plan-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Plan card"
    sess.messages = [{"role": "user", "content": "what day is it?"}]
    sm.put(sess)
    turn = open_reply_turn(sid)
    persist_reply(
        sid, turn, final, thread_id=sid,
        parts=[
            {"type": "plan", "steps": steps, "waiting": waiting},
            {"type": "text", "text": final, "stretch": 0},
        ],
    )
    return sid


def _open_session(page, harness: Harness, lang: str, sid: str) -> None:
    page.context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
    page.goto(f"{harness.base}/chat", wait_until="domcontentloaded", timeout=30000)
    page.evaluate("sid => localStorage.setItem('kazma.chatSessionId', sid)", sid)
    page.reload(wait_until="domcontentloaded")
    page.locator(".task-plan-card").first.wait_for(state="attached", timeout=20000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_plan_card_marks_every_status_and_survives_reload(harness: Harness, lang: str) -> None:
    """Each status is an icon plus a coloured label, in both languages and both themes, after reload."""
    from playwright.sync_api import sync_playwright

    rows = _FIVE[lang]
    steps = [
        {"n": i + 1, "id": f"s{i + 1}", "title": title, "status": status}
        for i, (title, status, _word, _mark) in enumerate(rows)
    ]
    sid = _plant(lang, steps, waiting=True, final="It is Tuesday." if lang == "en" else "اليوم الثلاثاء.")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            _open_session(page, harness, lang, sid)
            for theme in _THEMES:
                _theme(page, theme)
                _assert_marks(page, lang, rows)
                _assert_contrast(page)
            if lang == "ar":
                ends = page.evaluate(
                    """() => {
                      const row = document.querySelector('.task-plan-step');
                      const mark = row.querySelector('.task-plan-mark');
                      const line = row.querySelector('.task-plan-line');
                      const label = row.querySelector('.task-plan-status');
                      const markBox = mark.getBoundingClientRect();
                      const lineBox = line.getBoundingClientRect();
                      const labelBox = label.getBoundingClientRect();
                      return {
                        iconOnTheRight: markBox.left > lineBox.left,
                        labelOnTheLeft: labelBox.right <= lineBox.left + 2,
                      };
                    }"""
                )
                assert ends["iconOnTheRight"], "the icon is not at the start of the Arabic row"
                assert ends["labelOnTheLeft"], "the label is not at the end of the Arabic row"
                assert page.locator("html").get_attribute("dir") == "rtl"
            page.reload(wait_until="domcontentloaded")
            page.locator(".task-plan-card").first.wait_for(state="attached", timeout=20000)
            for theme in _THEMES:
                _theme(page, theme)
                _assert_marks(page, lang, rows)
                _assert_contrast(page)
            wait = "Waiting" if lang == "en" else "بانتظارك"
            assert wait in (page.locator(".task-plan-wait").first.text_content() or "")
            assert "tone-warning" in (page.locator(".task-plan-wait").first.get_attribute("class") or "")
        finally:
            browser.close()


def _assert_marks(page, lang: str, rows: list[tuple[str, str, str, str]]) -> None:
    card = page.locator(".task-plan-card").first
    heading = card.locator(".task-plan-title").text_content() or ""
    if lang == "en":
        assert heading.startswith("Plan · "), heading
    else:
        assert heading.startswith("الخطة · "), heading
    assert "5" in heading or "٥" in heading, heading
    for title, status, word, mark in rows:
        row = card.locator(f'.task-plan-step[data-status="{status}"]').filter(has_text=title)
        assert row.count() == 1, (status, title)
        label = row.locator(".task-plan-status")
        assert (label.text_content() or "") == word
        assert _TONE[status] in (label.get_attribute("class") or "")
        assert row.locator(".sr-only").count() == 0
        icon = row.locator(".task-plan-mark")
        assert icon.get_attribute("data-mark") == mark
        if mark == "running":
            assert row.locator(".task-plan-spin").count() == 1
        elif mark == "pending":
            assert (icon.text_content() or "") == ""
        elif mark == "done":
            assert "✓" in (icon.text_content() or "")
        elif mark == "failed":
            assert "✕" in (icon.text_content() or "")
        else:
            assert "!" in (icon.text_content() or "")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_finished_plan_of_four_steps(harness: Harness, lang: str) -> None:
    """The finished card: four done steps, each with its check."""
    from playwright.sync_api import sync_playwright

    titles = _DONE4[lang]
    steps = [
        {"n": i + 1, "id": f"d{i + 1}", "title": title, "status": "done"}
        for i, title in enumerate(titles)
    ]
    final = "It is Tuesday." if lang == "en" else "اليوم الثلاثاء."
    sid = _plant(lang, steps, waiting=False, final=final)
    _SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            _open_session(page, harness, lang, sid)
            page.evaluate(
                "() => { const w = document.getElementById('setup-wall');"
                " if (w) w.style.display = 'none'; }"
            )
            assert page.locator(".task-plan-step[data-status='done']").count() == 4
            assert page.locator(".task-plan-mark[data-mark='done']").count() == 4
            assert page.locator(".task-plan-status.tone-success").count() == 4
            fold = page.locator(".plan-progress")
            assert fold.is_visible() and not fold.evaluate("el => el.open")
            fold.locator(".task-plan-step").first.wait_for(state="hidden")
            fold.locator("summary").first.click()
            assert fold.locator(".task-plan-step:visible").count() == 4
            page.locator(".inspect-turn").first.click()
            assert titles[0] in page.locator("#details-body").inner_text()
            page.screenshot(path=str(_SHOTS / f"details-{lang}.png"))
            page.locator("#details-close").click()
            for theme in _THEMES:
                _theme(page, theme)
                page.locator(".message-assistant").last.screenshot(
                    path=str(_SHOTS / f"{lang}-done-{theme}.png")
                )
        finally:
            browser.close()
