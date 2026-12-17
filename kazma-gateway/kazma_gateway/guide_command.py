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

The question is never stored, logged or given to a model: the command is
answered before the chat's turn starts, so nothing of it reaches the chat's
history or memory (``tests/test_gateway_guide_help.py``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["TOPIC_WORDS", "guide_reply", "numbered_topics", "person_language", "render", "try_help_command"]

#: What ``/help`` takes to list the topics (any other words are a question).
TOPIC_WORDS = frozenset({"topics", "topic", "menu", "list", "مواضيع", "المواضيع", "الموضوعات", "قائمة", "القائمة"})

#: A result's status, shown before its line (no words: the line says it).
_STATUS_MARKS = {"ok": "✅", "problem": "⚠️", "info": "ℹ️", "inconclusive": "❔", "not_run": "⏸️"}


def _t(key: str, lang: str, **values: Any) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **values)


def numbered_topics() -> list[str]:
    """The menu's topic ids in menu order: ``/help <n>`` opens the n-th. Pure."""
    from kazma_core.guide import menu

    return [topic["id"] for area in menu("en").menu for topic in area.get("topics") or []]


def person_language(msg: Any = None) -> str:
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


def render(reply: Mapping[str, Any], numbers: Mapping[str, int] | None = None) -> str:
    """A Guide reply (``Reply.as_dict()``) as one chat message, in its own
    language. Topics carry their menu number, so ``/help <n>`` opens one."""
    lang = "ar" if reply.get("language") == "ar" else "en"
    numbers = numbers if numbers is not None else {tid: n for n, tid in enumerate(numbered_topics(), 1)}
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


async def guide_reply(rest: str, *, language: str, admin: bool, gateway: Any = None) -> str:
    """What ``/help <rest>`` answers (*rest* not empty): the numbered topics,
    one topic, or the answer to a question. *language*: the person's."""
    from kazma_core import guide

    lang = "ar" if language == "ar" else "en"
    numbers = {tid: n for n, tid in enumerate(numbered_topics(), 1)}
    word = rest.strip().lower()
    if word in TOPIC_WORDS:
        reply = guide.menu(lang, await guide.menu_reason())
        return render(reply.as_dict(), numbers)
    context = guide.CheckContext(language=lang, gateway=gateway)
    if word.isdecimal():
        number = int(word)  # Arabic-Indic digits read as their number too
        ids = list(numbers)
        if not 1 <= number <= len(ids):
            return _t("guide.chat.no_such_number", lang, number=number)
        reply = await guide.open_topic(ids[number - 1], language=lang, admin=admin, context=context)
        return render(reply.as_dict(), numbers)
    reply = await guide.ask(rest, page_language=lang, admin=admin, context=context)
    return render(reply.as_dict(), numbers)


def _is_admin(msg: Any) -> bool:
    from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

    return _sender_is_gateway_admin(msg)


async def try_help_command(msg: Any, send: Callable[[str], Awaitable[None]], *, gateway: Any = None) -> bool:
    """Answer ``/help`` and its Guide forms; *send(text)* replies in the
    chat. True when handled (the turn does not start)."""
    from kazma_gateway.slash_commands import help_text

    text = (getattr(msg, "text", "") or "").strip()
    parts = text.split(maxsplit=1)
    head = parts[0].lower().split("@", 1)[0] if parts else ""
    if head != "/help":
        return False
    rest = parts[1].strip() if len(parts) > 1 else ""
    language = await asyncio.to_thread(person_language, msg)
    if not rest:
        await send(help_text(language))
        return True
    admin = await asyncio.to_thread(_is_admin, msg)  # a settings read (AUD-111)
    await send(await guide_reply(rest, language=language, admin=admin, gateway=gateway))
    return True
