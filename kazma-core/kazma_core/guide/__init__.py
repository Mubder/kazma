"""The Kazma Guide (دليل كاظمه): reviewed help for installing, understanding and fixing Kazma.

Phase 1 of ``Kazma-Guide-Master-Plan`` v1.2: Help inside the running app.
No generative model. A typed question is routed by Kazma's own memory model
to one topic of a closed, reviewed list, to a choice of two or three, or to
the menu (``router.py``, ``understanding.py``); the topic's reviewed answer
is shown in the question's language (``answers.py``), with what Kazma's own
read-only checks found (``checks.py``, admins only) and links to the page,
form, Test or command that fixes it (``topics.py``). Typed-question
suggestions switch on per model only after a passing held-out look
(``release.py``); the menu, the answers and the checks work without them.

The API the web routes and the chat apps call:

* :func:`ask` -- a typed question to a :class:`~kazma_core.guide.answers.Reply`;
* :func:`open_topic` -- a topic picked from the menu or a choice;
* :func:`menu` -- the topic menu, and :func:`menu_reason` -- why it opens
  without understanding typed questions now;
* ``connector_test_results`` / ``provider_test_result`` /
  ``local_servers_result`` -- an existing Test's answer as result codes.

Nothing here writes: the question is never stored or logged, checks run
inside ``read_only_diagnostic``, and every change happens in an existing
flow after the person's own click.
"""

from __future__ import annotations

import asyncio
import logging

from kazma_core.guide.answers import (
    Reply,
    answer_language,
    choices_reply,
    guard_reply,
    menu_reply,
    offered_choices,
    topic_reply,
)
from kazma_core.guide.checks import (
    CheckContext,
    connector_test_results,
    local_servers_result,
    provider_test_result,
    run_checks,
)
from kazma_core.guide.topics import TOPICS, topic
from kazma_core.guide.understanding import READINESS_DEADLINE_S, Understood, model_state, understand_async

__all__ = [
    "TOPICS",
    "CheckContext",
    "Reply",
    "ask",
    "connector_test_results",
    "local_servers_result",
    "menu",
    "menu_reason",
    "open_topic",
    "provider_test_result",
]

logger = logging.getLogger(__name__)


def _topic_reply_now(topic_id: str, lang: str, *, admin: bool, context: CheckContext | None) -> Reply:
    ctx = context or CheckContext(language=lang)
    return topic_reply(topic_id, lang, admin=admin, results=run_checks(topic(topic_id), ctx, admin=admin))


def _reply_for(understood: Understood, lang: str, *, admin: bool, context: CheckContext | None = None) -> Reply:
    """The reply for what the router understood: a refused question's
    line, a topic with its checks, the choices, or the menu -- always of
    the decision's own kind, so the bench (``scripts/guide_bench.py``)
    scores what a reader is shown. Two choices that are one topic and what
    stands for it (the vague complaint) stay a choice of that topic: shown
    as its answer, with its checks run, they were an abstention scored and
    an answer given (the Guide re-review, N2). Blocking (a topic's checks):
    call it from a thread."""
    if understood.guard:
        return guard_reply(understood.guard, lang, admin=admin)
    decision = understood.decision
    if decision.kind == "answer":
        return _topic_reply_now(decision.topic, lang, admin=admin, context=context)
    if decision.kind == "choose":
        return choices_reply(offered_choices(decision.choices), lang)
    return menu_reply(lang, decision.reason)


async def ask(question: str, *, page_language: str = "en", admin: bool,
              context: CheckContext | None = None) -> Reply:
    """Answer a typed Help question. *admin*: the asker may see install
    check results and actions (the caller's one admin answer, §35).
    *context*: the running chat-app manager and the like, for checks."""
    lang = answer_language(question, page_language)
    understood = await understand_async(question)
    return await asyncio.to_thread(_reply_for, understood, lang, admin=admin, context=context)


async def open_topic(topic_id: str, *, language: str = "en", admin: bool,
                     context: CheckContext | None = None) -> Reply:
    """A topic picked from the menu or a choice: its answer and, for an
    admin, its checks run now. KeyError for a topic not in the catalog."""
    topic(topic_id)
    lang = "ar" if language == "ar" else "en"
    return await asyncio.to_thread(_topic_reply_now, topic_id, lang, admin=admin, context=context)


async def menu_reason() -> str:
    """Why typed questions are not understood now ("" when they are): the
    reason line the Help panel's menu opens with before anything is typed.
    Reads settings and the model cache off the loop, within
    :data:`READINESS_DEADLINE_S` (past it: ``unavailable``, and the menu
    opens: it never waits on what it opens without); loads nothing."""
    try:
        _model, reason = await asyncio.wait_for(asyncio.to_thread(model_state), timeout=READINESS_DEADLINE_S)
    except TimeoutError:
        logger.warning("[guide] whether typed Help questions are understood was not read within %.0f s: the menu "
                       "opens without them", READINESS_DEADLINE_S)
        return "unavailable"
    return reason


def menu(language: str = "en", reason: str = "") -> Reply:
    """The topic menu in *language* (pure: catalog words only)."""
    return menu_reply("ar" if language == "ar" else "en", reason)
