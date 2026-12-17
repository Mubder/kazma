"""``/help`` in a chat app: the command list, and the Kazma Guide (Phase 1).

Through the real gateway handler (``create_graph_handler``) with a stand-in
graph that records every turn it is asked to run:

* bare ``/help`` keeps the command list first and adds one line pointing to
  the Guide, in the person's language (the install's, or the language the
  linked account chose);
* ``/help <question>`` answers through ``guide.ask`` in the question's own
  language, English and Arabic; ``/help <n>`` opens topic n of the numbered
  menu (``/help topics``); a number off the menu says so;
* check results are a gateway admin's: a sender who is not gets the answer
  and who can act -- the admin's same message gets the check (the negative
  control);
* the menu answers, with its reason, when typed questions are not understood;
* nothing is stored: no turn starts, so the question reaches no history and
  no memory, and it is not logged.

No model is loaded: understanding is a stub of ``guide.understand_async``
and the install's checks are stubs in ``guide.checks.CHECKS``.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from kazma_core import guide
from kazma_core.guide import checks
from kazma_core.guide.checks import CheckResult, _CheckSpec
from kazma_core.guide.router import Decision
from kazma_core.guide.understanding import Understood

from kazma_gateway import guide_command
from kazma_gateway.gateway import IncomingMessage

UNDERSTOOD = {
    "how do i finish setting up kazma?": "setup.finish_first_setup",
    "كيف أكمل إعداد كاظمه؟": "setup.finish_first_setup",
}


class _Graph:
    """Records each turn it is asked to run (none should start)."""

    def __init__(self) -> None:
        self.runs: list[Any] = []

    async def aget_state(self, config):
        return SimpleNamespace(values={}, next=(), tasks=())

    async def ainvoke(self, state, config):
        self.runs.append(state)
        return {**state, "messages": [*state.get("messages", []), {"role": "assistant", "content": "ok"}]}


@pytest.fixture
def chat(monkeypatch):
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    monkeypatch.setattr(guide, "model_state", lambda: ("stub-model", ""))

    async def understood(question: str, **_kw) -> Understood:
        topic = UNDERSTOOD.get(question.strip().lower())
        return Understood(Decision("answer", topic=topic) if topic else Decision("menu", reason="not_sure"))

    monkeypatch.setattr(guide, "understand_async", understood)
    monkeypatch.setitem(checks.CHECKS, "setup_status", _CheckSpec(
        lambda name, ctx: CheckResult(name, "SETUP_NEEDED", "problem", {"provider": "", "model": ""}),
        ("SETUP_READY", "SETUP_NEEDED")))
    admins: set[str] = set()
    monkeypatch.setattr(guide_command, "_is_admin", lambda msg: str(msg.sender_id) in admins)
    graph = _Graph()
    sent: list[str] = []

    async def send(out):
        sent.append(out.text)
        return True

    manager = SimpleNamespace(send=AsyncMock(side_effect=send), adapters=[], connection_report=lambda: [])
    handler = create_graph_handler(graph=graph, manager=manager, store=_InMemoryStore())

    def say(text: str, sender: str = "discord:41") -> str:
        sent.clear()
        meta = {"channel_id": "c1", "user_id": sender.split(":")[1], "username": "sam"}
        asyncio.run(handler(IncomingMessage("discord", sender, text, context_metadata=meta)))
        assert len(sent) == 1, sent
        return sent[0]

    return SimpleNamespace(say=say, graph=graph, admins=admins)


def test_bare_help_keeps_the_command_list_and_adds_the_guide(chat) -> None:
    from kazma_gateway.slash_commands import _cmd_help

    text = chat.say("/help")
    assert text.startswith("*Available commands:*")
    assert text.endswith("📘 Kazma Guide: `/help <your question>` answers it, `/help topics` lists the topics, and "
                         "`/help <number>` opens one.")
    assert text == _cmd_help("en")
    assert chat.graph.runs == []


def test_bare_help_in_the_persons_language(chat, monkeypatch) -> None:
    from kazma_ui import i18n

    i18n.set_install_language("ar")
    assert chat.say("/help").endswith("يفتح أحدها."), "the install's language"
    i18n.set_install_language("en")
    from kazma_core.spaces import account_language, scope

    monkeypatch.setattr(scope, "bound_asker", lambda: "acct-ar")
    monkeypatch.setattr(account_language, "language_of", lambda account: "ar" if account == "acct-ar" else "")
    assert guide_command._person_language() == "ar", "the linked account's choice wins"
    monkeypatch.setattr(account_language, "language_of", lambda account: "")
    assert guide_command._person_language() == "en", "no choice: the install's"


@pytest.mark.parametrize("question, lang, title", [
    ("How do I finish setting up Kazma?", "en", "*Finish setting up Kazma*"),
    ("كيف أكمل إعداد كاظمه؟", "ar", "*إكمال إعداد كاظمه*"),
])
def test_a_question_is_answered_in_its_own_language(chat, question, lang, title, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    text = chat.say(f"/help {question}")
    assert text.startswith(title), text[:120]
    assert "`/help topics`" in text
    assert chat.graph.runs == [], "no turn: the question reaches no history or memory"
    assert question not in caplog.text, "the question is never logged"
    if lang == "ar":
        assert "Finish" not in text


def test_checks_are_the_gateway_admins(chat) -> None:
    member = chat.say("/help How do I finish setting up Kazma?", sender="discord:41")
    assert "⚠️" not in member and "admin of this Kazma" in member, member
    chat.admins.add("discord:7")
    admin = chat.say("/help How do I finish setting up Kazma?", sender="discord:7")
    assert "*What Kazma's checks found*" in admin and "⚠️" in admin, "control: the admin's check ran"
    assert "admin of this Kazma" not in admin


def test_the_numbered_menu_and_a_topic_by_number(chat) -> None:
    numbers = guide_command._numbered_topics()
    menu = chat.say("/help topics")
    assert "1. " in menu and f"{len(numbers)}. " in menu and "Reply `/help <number>`" in menu
    assert chat.say("/help مواضيع") == menu, "the Arabic word lists them too"
    forget = numbers.index("memory.forget") + 1
    assert chat.say(f"/help {forget}").startswith("*Make Kazma forget something*")
    arabic_digits = str(forget).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
    assert chat.say(f"/help {arabic_digits}").startswith("*Make Kazma forget something*")
    assert chat.say("/help 999") == "There is no topic 999. `/help topics` lists them."
    assert chat.graph.runs == []


def test_every_menu_topic_opens_in_both_languages() -> None:
    numbers = {tid: n for n, tid in enumerate(guide_command._numbered_topics(), 1)}
    assert len(numbers) == len([t for t in guide.TOPICS if t.in_menu])
    for lang in ("en", "ar"):
        for tid, n in numbers.items():
            text = asyncio.run(guide_command._guide_reply(str(n), language=lang, admin=False))
            assert not text.startswith("guide.") and "{" not in text.split("\n", 1)[0], (tid, lang, text[:80])


def test_the_menu_with_its_reason_when_questions_are_not_understood(chat, monkeypatch) -> None:
    from kazma_core.guide import understanding

    monkeypatch.setattr(guide, "understand_async", understanding.understand_async)
    monkeypatch.setattr(understanding, "model_state", lambda: ("", "memory_off"))
    text = chat.say("/help why is kazma not answering")
    assert "memory is off" in text and "1. " in text, text[:300]
    assert chat.graph.runs == []


def test_render_marks_outside_words_and_never_offers_a_web_button() -> None:
    reply = {"kind": "answer", "language": "en", "title": "T", "lines": ["L"],
             "results": [{"status": "problem", "text": "R", "detail": "a `tick` here"}],
             "actions": [{"kind": "run_test", "target": "/api/connectors/telegram/test", "label": "Test"},
                         {"kind": "open_page", "target": "/settings?tab=memory", "label": "Memory"},
                         {"kind": "show_command", "target": "kazma update", "label": "Run this command"}]}
    text = guide_command._render(reply, {})
    assert "In the check's own words: `a 'tick' here`" in text
    assert "/api/connectors" not in text, "a Test is the web page's button"
    assert "• Memory — on Kazma's web page `/settings?tab=memory`" in text
    assert "• Run this command: `kazma update`" in text
