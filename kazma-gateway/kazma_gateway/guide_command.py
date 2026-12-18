"""``/help`` in a chat app: the command list, and the Kazma Guide (Phase 1).

    /help              the command list, then one line pointing to the Guide
    /help topics       the Guide's topics, numbered (also ``menu``, ``مواضيع``)
    /help <number>     opens that topic of the numbered list
    /help <question>   answers it through ``kazma_core.guide.ask``

Every sentence is the catalog's reviewed one (the ``guide`` slice), in the
person's language: a question's own (``guide.answer_language``), else the
language the linked account chose (``spaces.account_language``), else the
install's. Check results and install actions are a gateway admin's
(``agent_handler.graph._sender_is_gateway_admin``, the chat apps' one admin
answer, §46); anyone else reads the topic's answer and who can act. A Test
button is the web page's: a chat app names the page instead.

The question is never stored, logged or given to a model: :func:`is_help`
is the one test of a Help request, read the way the command parser reads a
command, and the handler answers it before anything of the chat's turn --
no state, no steer, no history, no memory; no adapter logs its words
(``receive_log.logged_text``; ``tests/test_gateway_guide_help.py``).

Check results and install actions reach a gateway admin only in a direct
chat with the bot (``spaces.chat_apps.is_direct_chat``): in a group the
admin reads what everyone reads, and a line saying where the checks are.

The answer goes to the chat the ``/help`` came from, and only there: its
place is the message's own context (chat, thread, the message it answers),
read once (:func:`help_place`); "direct" is decided of that place and the
reply is sent to it. Never a remembered destination: Telegram and Slack
keep one session per person across chats, and a private Help answer went
to the group the person had last written in (the Guide re-review, N1).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["TOPIC_WORDS", "drops_words", "help_as_typed", "help_place", "is_help", "kept_text",
           "try_help_command"]

#: What ``/help`` takes to list the topics (any other words are a question).
TOPIC_WORDS = frozenset({"topics", "topic", "menu", "list", "مواضيع", "المواضيع", "الموضوعات", "قائمة", "القائمة"})

#: The longest number ``/help <number>`` reads as a menu pick; anything
#: longer is not a topic number and is never answered back.
_MENU_PICK_DIGITS = 3


def _command_parts(text: Any) -> tuple[str, str]:
    """``(head, rest)`` of a chat message as the command parser reads it:
    split on whitespace, leading whitespace skipped, a bot's ``@name`` after
    the command dropped (``command_catalog.command_name``)."""
    from kazma_core.agent.command_catalog import command_name

    words = str(text or "").split(maxsplit=1)
    if not words:
        return "", ""
    head = command_name(words[0].split("@", 1)[0]) or ""
    return head, (words[1].strip() if len(words) > 1 else "")


def is_help(text: Any) -> bool:
    """Whether *text* is ``/help`` or one of its Guide forms. The one test:
    the gateway handler answers it before a turn starts, and an adapter's
    log line never shows its words. Pure."""
    return _command_parts(text)[0] == "help"


def help_as_typed(text: Any, *, forwarded: bool = False) -> bool:
    """Whether a message whose typed words are *text* is a Help request to
    hand on as typed: :func:`is_help`, and the person's own words (a
    forwarded message is someone else's, read as data). Every receive path
    of every adapter asks it before any media work
    (``tests/test_gateway_receive_paths.py`` finds each path and drives it);
    when it holds, the message goes on with its words alone -- no file
    fetched, no voice note transcribed. A transcript put before a typed
    ``/help`` made it an ordinary turn: logged at INFO and built into a turn
    (the Guide re-review, R1), and on Slack's polling, which had its own
    media step, steered into a running task (re-review 2, H1 and H6). Pure."""
    return not forwarded and is_help(text)


def kept_text(text: Any) -> str:
    """What a store that keeps messages to hand on later may keep of
    *text*: a Help request is the command alone (its question is never
    stored, §73), anything else whole. The read-only start's chat inbox
    kept a Help question on disk for the whole outage (the Guide re-review
    2, H6's sibling). Pure."""
    return "/help" if is_help(text) else str(text or "")


def drops_words(text: Any) -> bool:
    """Whether :func:`kept_text` keeps less of *text* than was sent: a Help
    request with words after the command (a question, ``topics``, a topic's
    number). Its sender is told they were not kept and to send them again:
    the read-only start's notice promised every message an answer while
    only ``/help`` came back (the Guide re-review 3, F2). Pure."""
    return is_help(text) and bool(_command_parts(text)[1])


#: A result's status, shown before its line (no words: the line says it).
_STATUS_MARKS = {"ok": "✅", "problem": "⚠️", "info": "ℹ️", "inconclusive": "❔", "not_run": "⏸️"}


def _t(key: str, lang: str, **values: Any) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **values)


def _numbered_topics() -> list[str]:
    """The menu's topic ids in menu order: ``/help <n>`` opens the n-th. Pure."""
    from kazma_core.guide import menu

    return [topic["id"] for area in menu("en").menu for topic in area.get("topics") or []]


def _person_language(msg: Any = None) -> str:
    """``ar`` or ``en``: the language the linked account chose, else the
    install's. Blocking (the identity registry)."""
    from kazma_core.spaces.scope import bound_asker
    from kazma_ui.i18n import install_language

    asker = bound_asker()
    if asker:
        from kazma_core.spaces.account_language import language_of
        from kazma_core.spaces.identity import IdentityUnavailable

        try:
            chosen = language_of(asker)
        except IdentityUnavailable:
            logger.warning("[guide] the identity registry could not be read: /help answers in the install's language")
            chosen = ""
        if chosen in ("ar", "en"):
            return chosen
    return "ar" if install_language() == "ar" else "en"


def _code(text: str) -> str:
    """*text* as inline code a backtick inside cannot end."""
    return "`" + str(text).replace("`", "'") + "`"


def _render(reply: Mapping[str, Any], numbers: Mapping[str, int] | None = None) -> str:
    """A Guide reply (``Reply.as_dict()``) as one chat message, in its own
    language. Topics carry their menu number, so ``/help <n>`` opens one."""
    lang = "ar" if reply.get("language") == "ar" else "en"
    numbers = numbers if numbers is not None else {tid: n for n, tid in enumerate(_numbered_topics(), 1)}
    out: list[str] = []
    if reply.get("title"):
        out.append(f"*{reply['title']}*")
    out.extend(str(line) for line in reply.get("lines") or [])
    for choice in reply.get("choices") or []:
        number = numbers.get(str(choice.get("id")))
        out.append(f"{number}. {choice.get('title')}" if number else f"• {choice.get('title')}")
    if reply.get("kind") == "menu":
        first = set(reply.get("first") or ())
        for area in reply.get("menu") or []:
            topics = area.get("topics") or []
            if not topics:
                continue
            out.append("")
            out.append(f"*{area.get('title')}*")
            for topic in topics:
                mark = "👉 " if topic.get("id") in first else ""
                out.append(f"{mark}{numbers.get(str(topic.get('id')), '•')}. {topic.get('title')}")
    if reply.get("kind") in ("menu", "choose"):
        out.append("")
        out.append(_t("guide.chat.open_number", lang))
    results = reply.get("results") or []
    if results:
        out.append("")
        out.append(f"*{_t('guide.panel.found', lang)}*")
        for row in results:
            out.append(f"{_STATUS_MARKS.get(str(row.get('status')), '•')} {row.get('text')}")
            if row.get("detail"):
                out.append(f"   {_t('guide.detail_label', lang)} {_code(row['detail'])}")
    steps = _steps(reply.get("actions") or [], lang)
    if steps:
        out.append("")
        out.append(f"*{_t('guide.panel.next', lang)}*")
        out.extend(steps)
    if reply.get("kind") in ("answer", "guard"):
        out.append("")
        out.append(f"{_t('guide.not_this', lang)}: {_code('/help topics')}")
    return "\n".join(out).strip()


def _steps(actions: list[Mapping[str, Any]], lang: str) -> list[str]:
    """The reply's actions as a chat app can offer them: a page of the web
    app named by its path, a fixed command, ``/report``, the topics. A Test
    is a button of the page listed beside it."""
    steps = []
    for action in actions:
        kind, label, target = action.get("kind"), str(action.get("label") or ""), str(action.get("target") or "")
        if kind in ("open_page", "open_secure_form") and target.startswith("/"):
            steps.append(f"• {label} — {_t('guide.chat.web_page', lang, page=_code(target))}")
        elif kind == "show_command":
            steps.append(f"• {label}: {_code(target)}")
        elif kind == "open_report":
            steps.append(f"• {label}: {_t('guide.chat.report_command', lang)}")
        elif kind == "show_topics":
            steps.append(f"• {label}: {_code('/help topics')}")
    return steps


async def _guide_reply(rest: str, *, language: str, admin: bool, gateway: Any = None,
                       admin_elsewhere: bool = False) -> str:
    """What ``/help <rest>`` answers (*rest* not empty): the numbered topics,
    one topic, or the answer to a question. *language*: the person's.
    *admin_elsewhere*: the reader is the admin, asking where others read
    (a group): they read everyone's answer, and where the checks are."""
    from kazma_core import guide

    lang = "ar" if language == "ar" else "en"
    numbers = {tid: n for n, tid in enumerate(_numbered_topics(), 1)}
    word = rest.strip().lower()
    if word in TOPIC_WORDS:
        reply = guide.menu(lang, await guide.menu_reason())
        return _render(reply.as_dict(), numbers)
    context = guide.CheckContext(language=lang, gateway=gateway)
    if word.isdecimal() and len(word) <= _MENU_PICK_DIGITS:
        # A menu pick (Arabic-Indic digits read as their number too). A
        # longer run of digits is no topic number: it is read as a question
        # below, and never answered back.
        number = int(word)
        ids = list(numbers)
        if not 1 <= number <= len(ids):
            return _t("guide.chat.no_such_number", lang, number=number)
        reply = await guide.open_topic(ids[number - 1], language=lang, admin=admin, context=context)
    else:
        reply = await guide.ask(rest, page_language=lang, admin=admin, context=context)
    shown = reply.as_dict()
    text = _render(shown, numbers)
    if admin_elsewhere and shown.get("kind") == "answer":
        text += "\n\n" + _t("guide.chat.admin_in_private", str(shown.get("language") or lang))
    return text


def _is_admin(msg: Any) -> bool:
    from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

    return _sender_is_gateway_admin(msg)


def help_place(msg: Any) -> dict[str, Any]:
    """Where a Help answer to *msg* goes: a copy of the message's own
    context (its chat, thread and the message it answers), never a session's
    remembered one. Read once per request: the direct-chat decision and the
    send both use it. Pure."""
    return dict(getattr(msg, "context_metadata", None) or {})


def _is_direct(msg: Any, place: Mapping[str, Any] | None = None) -> bool:
    """Whether *msg* came in a direct chat with the bot, by the chat apps'
    one answer (``spaces.chat_apps.is_direct_chat``), asked of *place*
    (:func:`help_place` of *msg* when not given)."""
    from kazma_core.spaces.chat_apps import is_direct_chat

    return is_direct_chat(str(getattr(msg, "platform", "") or ""), dict(help_place(msg) if place is None else place))


async def try_help_command(msg: Any, send: Callable[[str, dict[str, Any]], Awaitable[Any]], *,
                           gateway: Any = None) -> bool | None:
    """Answer ``/help`` and its Guide forms; *send(text, place)* replies in
    *place* -- the chat the request came from (:func:`help_place`), the one
    "direct" was decided of -- and says whether the reply was delivered.
    None when *msg* is not a Help request (:func:`is_help`); else whether
    the answer was delivered (the turn does not start either way)."""
    from kazma_gateway.slash_commands import help_text

    if not is_help(getattr(msg, "text", "")):
        return None
    place = help_place(msg)
    _head, rest = _command_parts(getattr(msg, "text", ""))
    language = await asyncio.to_thread(_person_language, msg)
    if not rest:
        return bool(await send(help_text(language), place))
    admin = await asyncio.to_thread(_is_admin, msg)  # a settings read (AUD-111)
    direct = _is_direct(msg, place)
    text = await _guide_reply(rest, language=language, admin=admin and direct, gateway=gateway,
                              admin_elsewhere=admin and not direct)
    return bool(await send(text, place))
