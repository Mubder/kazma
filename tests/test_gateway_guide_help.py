"""``/help`` in a chat app: the command list, and the Kazma Guide (Phase 1).

Through the real gateway handler (``create_graph_handler``) with a stand-in
graph that records every turn it is asked to run:

* bare ``/help`` keeps the command list first and adds one line pointing to
  the Guide, in the person's language (the install's, or the language the
  linked account chose);
* ``/help <question>`` answers through ``guide.ask`` in the question's own
  language, English and Arabic; ``/help <n>`` opens topic n of the numbered
  menu (``/help topics``); a number off the menu says so;
* check results are a gateway admin's, in a direct chat with the bot: a
  sender who is not gets the answer and who can act -- the admin's same
  message gets the check (the negative control) -- and the admin in a group
  reads what everyone reads, and where the checks are;
* the menu answers, with its reason, when typed questions are not understood;
* nothing is stored: ``/help`` is read the way the command parser reads a
  command and answered before any turn, so the question reaches no history,
  no memory and no running task, and no adapter logs it (the class gate
  over every log call of the gateway, with its planted control);
* a reply that was not delivered is not logged as answered.

The Kazma Guide review of 2026-12-18 (``G:/KazmaAudit/guide-review-astra``)
found each case below the review's marker failing at 2fb0491fa.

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


# ── the Guide review (2026-12-18): what a Help question may never reach ──

#: A Help question and a key in it: never in a log, a store or a reply.
QUESTION = "Where is the private apricot canary?"
TOKEN = "sk-ant-api03-" + "Q" * 40


def _rendered(caplog) -> str:
    """The captured records as Kazma's own log writes them (masked, one line)."""
    import copy

    from kazma_core.logging_config import _one_record

    rows = []
    for original in caplog.records:
        record = copy.copy(original)
        _one_record(record)
        rows.append(record.getMessage() + (record.exc_text or ""))
    return "\n".join(rows)


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack", "slack_poll", "whatsapp"])
@pytest.mark.parametrize("lead", ["", "  "])
async def test_no_adapter_logs_a_help_question(platform, lead, caplog) -> None:
    """H1: every chat app logged the first 80 characters of each message at
    INFO, a Help question too, before the gateway saw it."""
    from unittest.mock import Mock

    from kazma_gateway.adapters import discord, slack, telegram, whatsapp

    caplog.set_level(1)
    queue: asyncio.Queue = asyncio.Queue()
    msg = IncomingMessage(platform.split("_")[0], "test:12", f"{lead}/help {QUESTION} {TOKEN}",
                          context_metadata={"chat_id": 1, "user_id": 12})
    a = SimpleNamespace(
        _receive=Mock(), _queue=queue, _maybe_transcribe_audio=AsyncMock(return_value=msg),
        _prefetch_private_files=AsyncMock(return_value=msg), _voice_was_off=AsyncMock(return_value=False),
        _allowed_channels=[], _link_code=lambda *a: False, sender_refusal=lambda *a: None,
        _sender_refusal=lambda *a: None, _already_seen_message=lambda *a: False,
        _announce_if_added_to_group=AsyncMock(), _read_message=AsyncMock(return_value=msg))
    a._read_media = slack.SlackAdapter._read_media.__get__(a)  # both Slack transports' one media step
    event = {"user": "U", "channel": "C", "text": msg.text, "ts": "1"}
    if platform == "telegram":
        await telegram.TelegramAdapter._process_update(a, {"message": {"text": msg.text}}, queue)
    elif platform == "discord":
        await discord.DiscordAdapter._process_and_enqueue(a, msg, queue)
    elif platform == "slack":
        await slack.SlackAdapter._finalize_event(a, msg, event)
    elif platform == "slack_poll":
        await slack.SlackAdapter._handle_message(a, "C", event)
    else:
        whatsapp.WhatsAppAdapter._enqueue(a, msg, SimpleNamespace(message_id="m", name="sam", from_id="12"))
    # Slack's polling reads the words stripped, as it always did (it handed
    # on the stand-in's own message before its media step was shared).
    whole = msg.text.strip() if platform == "slack_poll" else msg.text
    assert queue.get_nowait().text == whole, "the message is handed on whole"
    shown = _rendered(caplog)
    assert "Enqueued" in shown, "control: the line is there"
    assert QUESTION not in shown and "apricot" not in shown


def test_the_log_line_shows_an_ordinary_message_and_never_help_words() -> None:
    """The one rule the adapters use: the start of an ordinary message
    (negative control), the command alone for any form of /help."""
    from kazma_gateway.receive_log import logged_text

    assert logged_text("hello there") == "hello there", "control: an ordinary message is shown"
    assert logged_text("x" * 200) == "x" * 80
    for help_text in (f"/help {QUESTION}", f"  /HELP {QUESTION}", f"/help@KazmaBot {QUESTION}", f"\n/help {QUESTION}"):
        assert "apricot" not in logged_text(help_text), help_text
    assert logged_text("/helpme please") == "/helpme please", "another word is not Help"


#: Names an inbound message goes by in the gateway's code.
_INBOUND_NAMES = frozenset({"msg", "incoming", "message", "m", "inbound"})
_LOG_CALLS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "log"})


def _inbound_text_logged(source: str) -> list[int]:
    """Lines of *source* whose log call shows an inbound message's ``.text``
    other than through ``logged_text``."""
    import ast

    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in _LOG_CALLS and isinstance(node.func.value, ast.Name)
                and node.func.value.id in ("logger", "log", "_logger", "logging")):
            continue
        for arg in node.args[1:]:
            if isinstance(arg, ast.Call) and getattr(arg.func, "id", "") == "logged_text":
                continue
            if any(isinstance(sub, ast.Attribute) and sub.attr == "text" and isinstance(sub.value, ast.Name)
                   and sub.value.id in _INBOUND_NAMES for sub in ast.walk(arg)):
                found.append(node.lineno)
    return found


def test_the_gateway_logs_no_message_text_but_through_the_one_rule() -> None:
    """The class gate of H1: no log call in kazma_gateway shows what a person
    wrote (``msg.text``, ``incoming.text``) but through
    ``receive_log.logged_text``, which never shows a Help request's words."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "kazma-gateway" / "kazma_gateway"
    found = {str(p.relative_to(root)): lines for p in sorted(root.rglob("*.py"))
             if (lines := _inbound_text_logged(p.read_text(encoding="utf-8")))}
    assert found == {}, found
    # Negative control: the line the adapters had is found.
    planted = 'logger.info("[x] Enqueued from %s: %.80s", who, msg.text)\n'
    assert _inbound_text_logged(planted) == [1]
    assert _inbound_text_logged('logger.info("[x] %s", logged_text(msg.text))\n') == []


async def test_a_help_question_with_a_leading_space_never_reaches_a_running_task(monkeypatch, tmp_path) -> None:
    """H6: " /help ..." skipped the slash intercept the parser and the Guide
    both read it as, and was steered into a running task's inbox."""
    from kazma_core.agent import task_ledger, task_liveness, task_runtime_config
    from kazma_core.spaces import scope

    from kazma_gateway.adapters.whatsapp_parse import _one
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(task_runtime_config, "task_runtime_enabled", lambda: True)
    monkeypatch.setattr(task_liveness, "task_is_driven", lambda tid: True)
    tid = "gw-whatsapp-123456789"
    store = task_ledger.TaskLedgerStore(tmp_path / "ledger.db")
    assert store.save(task_ledger.TaskLedger(thread_id=tid, goal="test", task_id="running", task_state="running"))
    monkeypatch.setattr(task_ledger, "get_ledger_store", lambda: store)
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    handler = create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore())

    async def say(text: str) -> None:
        raw = {"type": "text", "id": "m", "from": "123456789", "text": {"body": text}}
        m = _one(raw, {}, {})
        await handler(IncomingMessage("whatsapp", "whatsapp:" + m.from_id, m.text,
                                      context_metadata={"chat_id": m.from_id, "user_id": m.from_id}))

    for prefix in ("", " ", "\t"):
        await say(f"{prefix}/help {QUESTION} {TOKEN}")
        assert not store.active_for(tid, strict=True).steer_inbox, repr(prefix)
    # Negative control: an ordinary message is steered into the running task.
    await say("also check the logs")
    assert store.active_for(tid, strict=True).steer_inbox


def test_a_command_with_a_leading_space_is_a_command() -> None:
    from kazma_gateway.slash_commands import is_slash_command

    assert is_slash_command(" /status") and is_slash_command("\n/help x")
    assert not is_slash_command("hello /status") and not is_slash_command("/") and not is_slash_command("/1")


async def test_an_undelivered_help_answer_is_not_logged_as_answered(caplog) -> None:
    """M11: the handler said "/help answered" after the send returned False."""
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    caplog.set_level(logging.INFO)
    for delivered in (False, True):
        caplog.clear()
        manager = SimpleNamespace(send=AsyncMock(return_value=delivered), adapters=[])
        handler = create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore())
        await handler(IncomingMessage("discord", "discord:41", "/help", context_metadata={"channel_id": "c",
                                                                                           "user_id": "41"}))
        assert manager.send.await_count == 1
        assert ("/help answered" in caplog.text) is delivered, caplog.text
        assert ("not delivered" in caplog.text) is not delivered


def test_a_long_number_is_never_answered_back(chat) -> None:
    """M6: 1,001 nines came back whole as "There is no topic 999…"."""
    for digits in ("9" * 1001, "9" * 40, "٩" * 40):
        reply = chat.say("/help " + digits)
        assert digits not in reply and digits[:10] not in reply, reply[:120]
    assert chat.say("/help 999") == "There is no topic 999. `/help topics` lists them.", "control: a short number"


def test_no_one_but_the_admin_reads_install_problem_titles(chat, monkeypatch) -> None:
    """H2: problems.whats_wrong ran its check for every reader, and with
    Spaces off its list carries the install's problems."""
    from kazma_core.spaces import scope

    from tests.test_guide_checks import plant_install_problem

    monkeypatch.setattr(scope, "_enforced", False)
    plant_install_problem(monkeypatch)
    n = guide_command._numbered_topics().index("problems.whats_wrong") + 1
    chat.admins.add("discord:7")
    assert "PrivateInstallPackage" in chat.say(f"/help {n}", sender="discord:7"), "control: the admin reads it"
    assert "PrivateInstallPackage" not in chat.say(f"/help {n}")


async def test_an_admins_help_in_a_group_carries_no_install_details(monkeypatch) -> None:
    """H7: the admin's numbered Help in a Telegram supergroup sent the port
    and the install command to the group."""
    from kazma_core import server_port
    from kazma_core.spaces import scope

    from kazma_gateway.adapters.telegram_parse import parse_text_update
    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:7")
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(server_port, "server_port", lambda: 42187)
    num = guide_command._numbered_topics().index("problems.change_port") + 1
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    handler = create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore())
    for uid, kind, cid, shown in [(8, "private", 8, False), (7, "private", 7, True), (7, "supergroup", -101, False),
                                  (7, "group", -102, False)]:
        msg = parse_text_update({"message": {"from": {"id": uid}, "chat": {"type": kind, "id": cid},
                                             "message_id": 11, "text": f"/help {num}"}})
        await handler(msg)
        answer = manager.send.await_args.args[0]
        assert answer.target_id == f"telegram:{cid}"
        assert ("42187" in answer.text) is shown, (kind, answer.text)
        assert ("kazma setup port" in answer.text) is shown, (kind, answer.text)
        assert ("direct chat with the bot" in answer.text) is (uid == 7 and kind != "private"), answer.text


@pytest.mark.parametrize("platform, meta, direct", [
    ("discord", {"channel_id": "c", "guild_id": "g"}, False),
    ("discord", {"channel_id": "c"}, True),
    ("slack", {"channel_id": "C123"}, False),
    ("slack", {"channel_id": "D123"}, True),
    ("whatsapp", {"chat_id": "1"}, True),
])
def test_checks_reach_the_admin_only_in_a_direct_chat_on_every_app(platform, meta, direct) -> None:
    sender = f"{platform}:7"
    msg = IncomingMessage(platform, sender, "/help 1", context_metadata={**meta, "user_id": "7"})
    assert guide_command._is_direct(msg) is direct


def test_every_choice_is_a_numbered_topic() -> None:
    """L4: a choice of the vague complaint was listed with no number while
    the chat asked for a number."""
    from kazma_core.guide import router, topics

    decision = router.decide({"memory.forget": .92, topics.VAGUE: .91, "models.costs": .01}, topics.Thresholds(.1, .05))
    assert decision.kind == "choose" and topics.VAGUE in decision.choices, "control: the router offers it"
    choices = guide.answers.choices_reply(decision.choices, "en")
    numbers = guide_command._numbered_topics()
    assert all(c["id"] in numbers for c in choices.choices), guide_command._render(choices.as_dict())
    assert "• " not in guide_command._render(choices.as_dict())
    for tp in guide.TOPICS:
        assert set(guide.answers.offered_choices([tp.id])) <= set(numbers), tp.id


def test_both_languages_answer_and_nothing_starts_a_turn(chat, monkeypatch) -> None:
    from kazma_core.guide import understanding
    from kazma_ui import i18n

    monkeypatch.setattr(guide, "understand_async", understanding.understand_async)
    monkeypatch.setattr(understanding, "model_state", lambda: ("", "not_released"))
    for lang, q in [("ar", "كيف أبدأ؟"), ("en", QUESTION)]:
        i18n.set_install_language(lang)
        assert "/help" in chat.say("/help")
        assert "1. " in chat.say("/help topics")
        assert chat.say("/help 1") == chat.say("/help ١")
        assert guide.menu(lang, "not_released").lines[0] in chat.say("/help " + q)
        assert TOKEN not in chat.say("/help " + TOKEN)
    i18n.set_install_language("en")
    assert not chat.graph.runs


def test_an_ordinary_help_feeds_no_steer_and_no_graph(chat, monkeypatch) -> None:
    from unittest.mock import Mock

    from kazma_core.agent import task_ledger
    from kazma_core.guide import understanding

    steer = Mock(return_value=True)
    monkeypatch.setattr(task_ledger, "steer_running_task", steer)
    monkeypatch.setattr(guide, "understand_async", understanding.understand_async)
    monkeypatch.setattr(understanding, "model_state", lambda: ("", "not_released"))
    for q in (QUESTION, TOKEN, "كيف أبدأ؟", QUESTION * 50):
        assert q not in chat.say("/help " + q)
    assert not steer.called and not chat.graph.runs


# ── the Guide re-review (2026-12-18, G:/KazmaAudit/guide-rereview-astra) ──
# Each case below failed at 82603adcf.


def _chat_message(platform: str, direct: bool, text: str, *, thread: str = "") -> IncomingMessage:
    """*text* from user 7, parsed by the app's real parser, in a direct chat
    with the bot or in a group (a Telegram supergroup, a Slack channel);
    *thread*: a Telegram forum topic or a Slack thread it was sent in."""
    from kazma_gateway.adapters.slack_parse import parse_message_event
    from kazma_gateway.adapters.telegram_parse import parse_text_update

    if platform == "telegram":
        chat = {"type": "private", "id": 7} if direct else {"type": "supergroup", "id": -101}
        message = {"from": {"id": 7}, "chat": chat, "message_id": 11, "text": text}
        if thread:
            message["message_thread_id"] = int(thread)
        return parse_text_update({"message": message})
    event = {"type": "message", "user": "U7", "channel": "D7" if direct else "C101", "ts": "11.0", "text": text}
    if thread:
        event["thread_ts"] = thread
    return parse_message_event(event)


#: Where each app's reply to user 7 goes: its direct chat, and the group.
_DIRECT_TARGET = {"telegram": "telegram:7", "slack": "slack:D7"}
_GROUP_TARGET = {"telegram": "telegram:-101", "slack": "slack:C101"}
_THREAD_KEY = {"telegram": "message_thread_id", "slack": "thread_ts"}


@pytest.mark.parametrize("platform", ["telegram", "slack"])
@pytest.mark.parametrize("before", ["/status", "hello there"])
@pytest.mark.parametrize("help_direct", [True, False], ids=["group-then-direct", "direct-then-group"])
async def test_help_answers_in_the_chat_it_came_from(monkeypatch, platform, before, help_direct) -> None:
    """N1 (High): the admin used /status in a Telegram supergroup or a Slack
    channel, then asked Help privately by number: the port and the setup
    command went to the group, the session's remembered chat. The reply
    goes to the chat the /help came from, and only there; "direct" is
    decided for that message, by the chat apps' one rule."""
    from kazma_core import server_port
    from kazma_core.spaces import scope

    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:7,slack:U7")
    monkeypatch.setattr(server_port, "server_port", lambda: 42187)
    num = guide_command._numbered_topics().index("problems.change_port") + 1
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    store = _InMemoryStore()
    handler = create_graph_handler(graph=_Graph(), manager=manager, store=store)
    first = _chat_message(platform, not help_direct, before, thread="5" if platform == "telegram" else "5.0")
    await handler(first)
    assert await store.get(first.context_metadata["thread_id"]), "control: the earlier chat is remembered"
    second = _chat_message(platform, help_direct, f"/help {num}", thread="9" if platform == "telegram" else "9.0")
    assert guide_command._is_direct(second) is help_direct and guide_command._is_admin(second)
    manager.send.reset_mock()
    await handler(second)
    assert manager.send.await_count == 1
    answer = manager.send.await_args.args[0]
    expected = (_DIRECT_TARGET if help_direct else _GROUP_TARGET)[platform]
    assert answer.target_id == expected, (answer.target_id, answer.text)
    key = _THREAD_KEY[platform]
    assert str(answer.context_metadata.get(key)) == str(second.context_metadata.get(key)), "its own thread"
    assert ("42187" in answer.text) is help_direct and ("kazma setup port" in answer.text) is help_direct


def _voice_world(monkeypatch) -> SimpleNamespace:
    """Voice on, the sender's "Images and voice" on, a stand-in download
    and speech-to-text that say whether they were reached."""
    from kazma_gateway.adapters import voice_helpers as vh

    world = SimpleNamespace(download=AsyncMock(return_value=b"fake"), transcribe=AsyncMock(return_value="hello"))
    monkeypatch.setattr(vh, "voice_refused", AsyncMock(return_value=None))
    monkeypatch.setattr(vh, "live_voice_settings", lambda: dict(enabled=True, stt_provider="stub", stt_language="en"))
    monkeypatch.setattr(vh, "download_audio_bytes", world.download)
    monkeypatch.setattr(vh, "transcribe_audio", world.transcribe)
    return world


async def _through_the_adapter(platform: str, text: str) -> tuple[IncomingMessage, Any]:
    """*text* with an audio attachment, parsed and enqueued by the app's
    real code (its speech-to-text the shared helper)."""
    from unittest.mock import Mock

    from kazma_gateway.adapters import discord, slack
    from kazma_gateway.adapters.discord_parse import parse_message_create
    from kazma_gateway.adapters.slack_parse import parse_message_event

    queue: asyncio.Queue = asyncio.Queue()
    adapter = SimpleNamespace(_receive=Mock(), _queue=queue, _bot_token="",
                              _voice_was_off=AsyncMock(return_value=False))
    if platform == "discord":
        msg = parse_message_create(dict(channel_id="11", author={"id": "7"}, content=text,
                                        attachments=[dict(content_type="audio/ogg")]))
        adapter._maybe_transcribe_audio = discord.DiscordAdapter._maybe_transcribe_audio.__get__(adapter)
        await discord.DiscordAdapter._process_and_enqueue(adapter, msg, queue)
    else:
        event = dict(type="message", user="U7", channel="D7", text=text, ts="11", files=[dict(mimetype="audio/ogg")])
        msg = parse_message_event(event)
        adapter._maybe_transcribe_audio = slack.SlackAdapter._maybe_transcribe_audio.__get__(adapter)
        adapter._read_media = slack.SlackAdapter._read_media.__get__(adapter)
        adapter._prefetch_private_files = AsyncMock(return_value=msg)
        await slack.SlackAdapter._finalize_event(adapter, msg, event)
    return queue.get_nowait(), adapter


@pytest.mark.parametrize("platform", ["discord", "slack"])
async def test_a_typed_help_with_a_voice_note_stays_help(monkeypatch, caplog, platform) -> None:
    """R1 (H1, H6): a typed "/help <question>" sent with a voice note: the
    transcript was put first and the question became its caption -- logged
    at INFO, no longer Help, and handed to the turn builder. A typed Help
    request is read before any media work: nothing is downloaded or
    transcribed for it, and it reaches the Help answer as typed."""
    from kazma_core.spaces import scope

    from kazma_gateway.agent_handler import graph as gh
    from kazma_gateway.agent_handler.store import _InMemoryStore

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    world = _voice_world(monkeypatch)
    incoming, adapter = await _through_the_adapter(platform, "/help " + QUESTION)
    assert guide_command.is_help(incoming.text) and QUESTION in incoming.text
    assert not world.download.called and not world.transcribe.called, "nothing fetched or transcribed for Help"
    if platform == "slack":
        assert not adapter._prefetch_private_files.called, "no file fetched for Help"
    assert QUESTION not in _rendered(caplog)
    built: list[Any] = []

    async def trap(m, store):
        built.append(m.text)
        raise AssertionError("a Help request reached the turn builder")

    monkeypatch.setattr(gh, "_build_initial_state", trap)
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    await gh.create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore())(incoming)
    assert built == [] and manager.send.await_count == 1
    # Negative control: an ordinary words-and-voice message is transcribed,
    # the transcript first, as before.
    ordinary, _ = await _through_the_adapter(platform, "please listen")
    assert world.transcribe.called and ordinary.text.startswith("hello")


async def test_a_typed_help_caption_on_a_telegram_voice_note_stays_help(monkeypatch) -> None:
    """R1 on Telegram: a voice note captioned "/help <question>" is read as
    the typed Help request; the note is not downloaded or transcribed. A
    forwarded one stays someone else's words (the media path, then fenced)."""
    from unittest.mock import Mock

    from kazma_gateway.adapters import telegram

    def adapter() -> SimpleNamespace:
        a = SimpleNamespace(
            detect_voice_message=lambda m: "voice" in m, _handle_voice_message=AsyncMock(return_value="hello"),
            _detect_media_message=lambda m: False, _handle_media_message=AsyncMock(), _note_drop=Mock())
        a._parse_update = lambda u: telegram.TelegramAdapter._parse_update(a, u)
        return a

    from kazma_gateway.adapters import voice_helpers as vh

    monkeypatch.setattr(vh, "voice_refused", AsyncMock(return_value=None))
    message = {"from": {"id": 7}, "chat": {"type": "private", "id": 7}, "message_id": 3,
               "caption": "/help " + QUESTION, "voice": {"file_id": "v"}}
    a = adapter()
    msg = await telegram.TelegramAdapter._read_message(a, {"update_id": 1, "message": message}, message)
    assert msg.text == "/help " + QUESTION and not a._handle_voice_message.called
    # Controls: an ordinary caption is transcribed with its note; a
    # forwarded Help caption is the media path's (someone else's words).
    a = adapter()
    msg = await telegram.TelegramAdapter._read_message(a, {"update_id": 2, "message": {**message, "caption": "hi"}},
                                                       {**message, "caption": "hi"})
    assert a._handle_voice_message.called and "hello" in msg.text
    a = adapter()
    forwarded = {**message, "forward_origin": {"type": "user", "sender_user": {"id": 9}}}
    await telegram.TelegramAdapter._read_message(a, {"update_id": 3, "message": forwarded}, forwarded)
    assert a._handle_voice_message.called


def test_help_gets_no_tool_hints() -> None:
    """R8: a recognized Help question about installing Kazma was offered
    shell_exec by the gateway's post-turn hints."""
    from kazma_gateway.gateway import _tool_hints

    on = SimpleNamespace(enabled=True)
    for text in (" /help how do I install Kazma?", "/help@KazmaBot install docker", "/HELP " + TOKEN):
        assert _tool_hints(IncomingMessage("slack", "slack:U7", text), on) == [], text
    ordinary = IncomingMessage("slack", "slack:U7", "how do I install Kazma?")
    assert _tool_hints(ordinary, on), "control: a turn gets hints"


@pytest.mark.parametrize("platform", ["telegram", "slack"])
async def test_a_reply_made_before_the_turn_goes_to_the_messages_own_chat(monkeypatch, platform) -> None:
    """N1's sibling: the spent-budget line is sent before the turn stores
    the message's context, and read the thread's stored one -- the person's
    last group."""
    from kazma_core.spaces import scope

    from kazma_gateway.agent_handler.graph import create_graph_handler
    from kazma_gateway.agent_handler.store import _InMemoryStore

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    breaker = SimpleNamespace(record_user_interaction=lambda: None, should_halt=lambda: halted)
    halted = False
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    handler = create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore(), cost_breaker=breaker)
    await handler(_chat_message(platform, False, "hello there"))
    halted = True
    manager.send.reset_mock()
    await handler(_chat_message(platform, True, "and now?"))
    answer = manager.send.await_args.args[0]
    assert "budget" in answer.text and answer.target_id == _DIRECT_TARGET[platform], answer.target_id


# ── the Guide re-review 2 (2026-12-18, G:/KazmaAudit/guide-rereview2-astra) ──
# Each case below failed at a9db56ac4 unless it says it is a control.


@pytest.mark.parametrize("running", [False, True], ids=["no-task", "running-task"])
async def test_a_polled_slack_help_caption_with_a_voice_note_stays_help(monkeypatch, caplog, tmp_path,
                                                                        running) -> None:
    """H1 and H6 (High): Slack's history polling -- the fallback without an
    app token -- had its own media step without Socket Mode's Help branch.
    A voice note's transcript went before a typed "/help <question>"
    caption: the question was logged at INFO, built into a turn, and with a
    task running steered into its inbox (read back from the task database).
    Both transports now share one pre-media step (``SlackAdapter._read_media``).
    Through the real adapter and the real gateway handler, a task running
    or not."""
    from kazma_core.agent import task_ledger, task_liveness, task_runtime_config
    from kazma_core.spaces import scope

    from kazma_gateway.adapters.slack import SlackAdapter
    from kazma_gateway.agent_handler import graph as gh
    from kazma_gateway.agent_handler.store import _InMemoryStore

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    world = _voice_world(monkeypatch)
    a = SlackAdapter(bot_token="xoxb-test", allowed_users=["U7"])
    a._queue = asyncio.Queue()
    fetched: list[Any] = []

    async def prefetch(m):
        fetched.append(m)
        return m

    a._prefetch_private_files = prefetch
    event = dict(user="U7", ts="11", text="/help " + QUESTION, subtype="file_share", files=[dict(mimetype="audio/ogg")])
    assert guide_command.help_as_typed(event["text"])
    tid = "gw-slack-U7"
    path = tmp_path / "ledger.db"
    if running:
        monkeypatch.setattr(task_runtime_config, "task_runtime_enabled", lambda: True)
        monkeypatch.setattr(task_liveness, "task_is_driven", lambda t: True)
        store = task_ledger.TaskLedgerStore(path)
        ledger = task_ledger.TaskLedger(thread_id=tid, goal="test", task_id="running", task_state="running")
        assert await asyncio.to_thread(store.save, ledger)
        monkeypatch.setattr(task_ledger, "get_ledger_store", lambda: store)
    built: list[bool] = []
    real_build = gh._build_initial_state

    async def trap(m, store):
        built.append(QUESTION in m.text)
        if running:  # on to where a running task's message is steered into its inbox
            return await real_build(m, store)
        raise RuntimeError("a Help request reached the turn builder")

    monkeypatch.setattr(gh, "_build_initial_state", trap)
    await a._handle_message("D7", event)
    msg = a._queue.get_nowait()
    manager = SimpleNamespace(send=AsyncMock(return_value=True), adapters=[])
    try:
        await gh.create_graph_handler(graph=_Graph(), manager=manager, store=_InMemoryStore())(msg)
    except RuntimeError:
        pass
    if running:
        def steered() -> list[str]:
            return task_ledger.TaskLedgerStore(path).active_for(tid, strict=True).steer_inbox

        assert not any(QUESTION in text for text in await asyncio.to_thread(steered)), "stored in the task"
    assert built == [], "built into a turn"
    assert manager.send.await_count == 1, "answered as Help"
    assert QUESTION not in _rendered(caplog), "the question reached the log"
    assert fetched == [] and world.transcribe.await_count == 0, "fetched or transcribed for Help"
    assert guide_command.is_help(msg.text) and QUESTION in msg.text
    # Control: an ordinary polled caption with its voice note is transcribed,
    # the transcript first, as before.
    await a._handle_message("D7", {**event, "ts": "12", "text": "please listen"})
    ordinary = a._queue.get_nowait()
    assert world.transcribe.await_count == 1 and ordinary.text.startswith("hello")
