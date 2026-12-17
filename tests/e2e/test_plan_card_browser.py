"""The plan card on the chat page, in English and in Arabic.

A scripted turn records a two-step plan. The card shows each step's status
from the catalog and each title in its own direction. The scripted model
answers without closing the steps, so the check stops the task and the
person is told how to continue; its answers, kept as narration, read as
Markdown. With the runtime switch off, the page has no card. Reached by the
sidebar.

A plan whose tool the person declines on its card (live 2026-12-15): the
model answers by hand, the answer reads as Markdown with the stop note after
it once, and the card shows no step running under the finished turn.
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
_FINAL = {"en": "It is **Tuesday**.", "ar": "اليوم **الثلاثاء**."}
_BOLD = {"en": "Tuesday", "ar": "الثلاثاء"}

# The declined plan. The prompt names it (_DECLINED_MARK); the model plans
# three steps, asks for python_exec, and answers by hand once it is declined.
_DECLINED_MARK = ("add 17 and 25", "اجمع 17 و25")
_DECLINED_PROMPT = {
    "en": "Plan this first, then do the steps in order: 1) add 17 and 25, "
          "2) multiply the result by 3, 3) write the final number in Arabic words.",
    "ar": "خطط أولًا ثم نفّذ الخطوات بالترتيب: اجمع 17 و25، ثم اضرب الناتج في 3، "
          "ثم اكتب الرقم النهائي بالكلمات. عربي",
}
_DECLINED_STEPS = {
    "en": ["Add 17 and 25", "Multiply the result by 3", "Write the final number in Arabic words"],
    "ar": ["اجمع 17 و25", "اضرب الناتج في 3", "اكتب الرقم النهائي بالكلمات"],
}
_BY_HAND = {
    "en": "Python was declined, so I did the steps by hand:\n\n"
          "1. **Add 17 and 25:** 42\n2. **Multiply by 3:** 126\n3. **In Arabic words:** مئة وستة وعشرون",
    "ar": "رُفض تشغيل بايثون، فنفّذت الخطوات يدويًا:\n\n"
          "1. **جمع 17 و25:** 42\n2. **الضرب في 3:** 126\n3. **بالكلمات:** مئة وستة وعشرون",
}
_BY_HAND_HEAD = {"en": "Python was declined, so I did the steps by hand:", "ar": "رُفض تشغيل بايثون، فنفّذت الخطوات يدويًا:"}
_BY_HAND_BOLD = {"en": "Add 17 and 25:", "ar": "جمع 17 و25:"}
_DECLINED_NOTE = {"en": "you declined the tool python_exec", "ar": "رُفض تشغيل الأداة python_exec"}
_WORD = {
    "en": {"blocked": "Blocked", "unfinished": "Not done"},
    "ar": {"blocked": "موقوف", "unfinished": "لم تُنجز"},
}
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
        if any(mark in asked for mark in _DECLINED_MARK):
            return _declined_plan(lang, done)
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


def _declined_plan(lang: str, done: int) -> Any:
    """The declined plan, from the tool results so far: plan, ask, answer."""
    from kazma_core.llm_provider import LLMResponse, ToolCall

    if done == 0:
        steps = [{"title": title, "kind": "synthesis" if i == 2 else "read"}
                 for i, title in enumerate(_DECLINED_STEPS[lang])]
        call = ToolCall(id="call_plan_declined", name="task_plan", arguments={"action": "create", "steps": steps})
    elif done == 1:
        call = ToolCall(id="call_python_declined", name="python_exec", arguments={"code": "print((17 + 25) * 3)"})
    else:
        return LLMResponse(content=_BY_HAND[lang], finish_reason="stop", model="harness")
    return LLMResponse(content="", tool_calls=[call], finish_reason="tool_calls", model="harness")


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
    # A late setup answer must not cover the plan in this model-free harness.
    page.route("**/api/setup/status", lambda route: route.fulfill(json={"ready": True}))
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
            # The model's answers, kept as narration beside the stop summary,
            # read as Markdown: they showed their asterisks (live 2026-12-15).
            assert "**" not in done, done
            bold = page.locator(".message-assistant").last.locator(".turn-narration strong")
            assert bold.count() >= 1, done
            assert _BOLD[lang] in (bold.first.text_content() or "")
            # Nothing runs under the finished turn.
            assert page.locator(".task-plan-step[data-status='running']").count() == 0
            # The header counts only the tools on screen: the turn's one tool
            # call is task_plan, drawn as this card and never as a row, so the
            # header names no tools ("5 tools" over 2 rows, live 9 Dec).
            seen = _header_tools(page)
            assert seen["shown"] == 0, seen
            assert seen["header"] and not any(word in seen["meta"] for word in _TOOL_WORDS[lang]), seen
        finally:
            browser.close()


#: The tool count's words in the header (the catalog's chat.count_tools forms).
_TOOL_WORDS = {"en": ("tool",), "ar": ("أداة", "أداتان", "أدوات")}


def _header_tools(page) -> dict[str, Any]:
    """The last turn's tools on screen (rows, and tools folded under a plan
    step) and its header's counts line."""
    return page.evaluate(
        """() => {
          const b = document.querySelectorAll('.message-assistant');
          const last = b[b.length - 1];
          const meta = last.querySelector('.turn-header-meta');
          return {
            shown: last.querySelectorAll('.turn-tool, .task-plan-tool').length,
            header: !!meta,
            meta: ((meta || {}).textContent || '').trim(),
          };
        }"""
    )


def _declined_turn(page, lang: str) -> dict[str, Any]:
    """What the last turn shows: its card's rows, its text and the answer's bold."""
    return page.evaluate(
        """() => {
          const b = document.querySelectorAll('.message-assistant');
          const last = b[b.length - 1];
          const rows = Array.from(last.querySelectorAll('.task-plan-step')).map((r) => ({
            status: r.getAttribute('data-status') || '',
            word: ((r.querySelector('.task-plan-status') || {}).textContent || '').trim(),
          }));
          const answer = last.querySelector('.message-text');
          return {
            rows: rows,
            text: last.innerText || '',
            bold: Array.from((answer || last).querySelectorAll('strong')).map((s) => s.textContent || ''),
            narration: last.querySelectorAll('.turn-narration').length,
            completed: !!last.querySelector('.turn-header.is-completed'),
          };
        }"""
    )


def _assert_declined_turn(page, lang: str, when: str) -> None:
    seen = _declined_turn(page, lang)
    assert seen["completed"], (when, seen)
    # The card: the step whose tool was declined is blocked, the rest are
    # not done; none runs under the finished turn.
    assert [r["status"] for r in seen["rows"]] == ["blocked", "unfinished", "unfinished"], (when, seen["rows"])
    assert [r["word"] for r in seen["rows"]] == [
        _WORD[lang]["blocked"], _WORD[lang]["unfinished"], _WORD[lang]["unfinished"]], (when, seen["rows"])
    text = seen["text"]
    # The answer reads as Markdown, once, with the stop note after it, once.
    assert "**" not in text, (when, text)
    assert _BY_HAND_BOLD[lang] in seen["bold"], (when, seen["bold"])
    assert text.count(_BY_HAND_HEAD[lang]) == 1, (when, text)
    assert text.count(_DECLINED_NOTE[lang]) == 1, (when, text)
    assert text.index(_BY_HAND_HEAD[lang]) < text.index(_DECLINED_NOTE[lang]), (when, text)
    assert text.count(_CONTINUE[lang]) == 1, (when, text)
    assert seen["narration"] == 0, (when, text)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_declined_tool_ends_the_plan_with_its_answer(harness: Harness, lang: str) -> None:
    """The person declines python_exec on its card; the model answers by hand."""
    from playwright.sync_api import sync_playwright

    _runtime(True)
    with sync_playwright() as p:
        browser, page = _open(p, harness, lang)
        try:
            _send(page, _DECLINED_PROMPT[lang])
            deny = ".turn-approvals-rows .hitl-approval-card .hitl-deny:not([disabled])"
            page.locator(deny).first.wait_for(state="visible", timeout=60000)
            page.locator(deny).first.click()
            page.wait_for_function(
                "() => { const b = document.querySelectorAll('.message-assistant');"
                " const last = b[b.length - 1];"
                " return !!last && !!last.querySelector('.turn-header.is-completed'); }",
                timeout=60000,
            )
            _assert_declined_turn(page, lang, "live")
            page.reload(wait_until="domcontentloaded")
            page.locator(".task-plan-card").first.wait_for(state="attached", timeout=20000)
            _assert_declined_turn(page, lang, "reloaded")
            for theme in _THEMES:
                _theme(page, theme)
                _assert_contrast(page)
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
    page.route("**/api/setup/status", lambda route: route.fulfill(json={"ready": True}))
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
