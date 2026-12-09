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
            card = page.locator(".task-plan-card").inner_text()
            assert _STATUS[lang] in card
            assert page.locator(".task-plan-card bdi").count() >= 1
            page.screenshot(path=str(_SHOTS / f"{lang}-mid.png"))
            page.wait_for_function(
                "() => { const b = document.querySelectorAll('.message-assistant');"
                " const last = b[b.length - 1];"
                " return !!last && !!last.querySelector('.turn-header.is-completed'); }",
                timeout=60000,
            )
            page.screenshot(path=str(_SHOTS / f"{lang}-done.png"))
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
