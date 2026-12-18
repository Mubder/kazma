"""``/api/guide/*``: the Kazma Guide's Help on the web (Phase 1 of the Guide plan).

``GET /api/guide/topics``
    The topic menu in the page's language. Its ``reason`` says why typed
    questions are not understood now (``guide.menu_reason``); while it is not
    empty the menu is the whole of Help, opening with that line.
``POST /api/guide/ask``
    A typed ``question`` (at most :data:`QUESTION_MAX_CHARS` characters, held
    by the request model) or a ``topic`` picked from the menu or the choices:
    the reply (``guide.ask`` / ``guide.open_topic``). An admin's reply carries
    the topic's check results, run now; a member's carries the answer and who
    can act.
``POST /api/guide/check/{topic_id}``
    The admin's (``platform_rbac._ADMIN_PREFIXES``, and the handler asks the
    one admin answer, ``auth.admin_decision``): the topic's checks run again,
    or what an existing Test button answered (``test``) read as the Guide's
    result codes (``guide.connector_test_results`` and its kin). The Test
    itself runs in its own route after the person's click; this route runs
    no network probe.

Nothing is kept: the question is never stored or logged (``guide/understanding``),
nor answered back in a refusal (``NoEchoRoute``), and the checks run inside
``read_only_diagnostic``. The topic list and ask
routes are for every signed-in person, a viewer too
(``platform_rbac._HELP_FOR_EVERY_ROLE``; ``auth.MEMBER_INSTALL_ROUTES`` says
why); every call of the three is counted under the ``guide`` rate limit.
The page reaches them from the Help panel (``static/js/modules/guide.js``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from kazma_core.guide.understanding import QUESTION_MAX_CHARS
from kazma_ui.no_echo_route import NoEchoRoute
from kazma_ui.rate_limit import rate_limit

logger = logging.getLogger(__name__)

__all__ = ["GUIDE_RATE_PER_MINUTE", "TESTS", "create_guide_router"]

#: Help calls a person may make a minute (``api.rate_limit.guide_per_minute``
#: changes it): asking embeds the question, a check reads the machine.
GUIDE_RATE_PER_MINUTE = 30

#: The existing Test buttons a topic may name (``guide.topics``' ``run_test``
#: actions): which reader turns its answer into result codes, and how the
#: page calls it. ``{name}`` is a chat app's or a provider's name.
TESTS: dict[str, tuple[str, str]] = {
    "/api/connectors/{name}/test": ("connector", "POST"),
    "/api/providers/{name}/test": ("provider", "POST"),
    "/api/setup/local": ("local_servers", "GET"),
}


class _AskBody(BaseModel):
    # The person's words: read once, never stored or logged.
    question: str = Field("", max_length=QUESTION_MAX_CHARS)
    # A topic picked from the menu or the choices (a catalog id).
    topic: str = Field("", max_length=100)

    @model_validator(mode="after")
    def _one_of_them(self) -> _AskBody:
        # A question beside a topic went unread past the guard that screens
        # a question (the Guide review, L2): one or the other. The refusal
        # names neither value (NoEchoRoute).
        if self.question and self.topic:
            raise ValueError("ask a question or open a topic, not both")
        return self


class _TestAnswer(BaseModel):
    kind: Literal["connector", "provider", "local_servers"]
    # What the Test route answered, as the page received it.
    answer: dict[str, Any] = Field(default_factory=dict)


class _CheckBody(BaseModel):
    test: _TestAnswer | None = None


def _readers() -> dict[str, Callable[[Mapping[str, Any]], list[Any]]]:
    from kazma_core.guide import connector_test_results, local_servers_result, provider_test_result

    return {
        "connector": connector_test_results,
        "provider": lambda answer: [provider_test_result(answer)],
        "local_servers": lambda answer: [local_servers_result(answer)],
    }


def _running_gateway() -> Any:
    """The running chat-app manager (``GatewayManager``), or None: resolved
    per request from the service container, as the connectors' Test is."""
    from kazma_core.service_container import get_container
    from kazma_gateway.gateway import GatewayManager

    container = get_container()
    return container.get(GatewayManager) if container.has(GatewayManager) else None


def _is_admin(request: Request) -> bool:
    """The one admin answer (``auth.admin_decision``). Blocking: the sign-in
    settings."""
    from kazma_ui.auth import admin_decision

    return admin_decision(request) == "ok"


def _language() -> str:
    from kazma_ui.i18n import current_language

    return "ar" if current_language() == "ar" else "en"


def _test_names(kind: str, gateway: Any) -> list[str]:
    """The names an existing Test runs for: each chat app the gateway runs,
    the provider chat uses now, or none (the local model servers' search).
    Blocking (the provider is a settings read)."""
    if kind == "connector":
        return [str(a.name) for a in getattr(gateway, "adapters", None) or [] if getattr(a, "name", "")]
    if kind == "provider":
        from kazma_ui.setup_api import compute_setup_status

        name = str(compute_setup_status().get("active_provider") or "")
        return [name] if name else []
    return [""]


def _runnable(reply: dict[str, Any], gateway: Any) -> dict[str, Any]:
    """*reply* with each Test it offers made concrete: one button per name,
    with the route and method the page calls. A Test with nothing to run for
    (no chat app running) is left out. Blocking."""
    actions = []
    for action in reply.get("actions") or []:
        if action.get("kind") != "run_test":
            actions.append(action)
            continue
        kind, method = TESTS.get(str(action.get("target") or ""), ("", ""))
        if not kind:
            logger.warning("[guide] a topic names a Test the Help panel cannot run: %s", action.get("target"))
            continue
        for name in _test_names(kind, gateway):
            actions.append({**action, "target": str(action["target"]).replace("{name}", quote(name, safe="")),
                            "method": method, "test": kind, "name": name})
    return {**reply, "actions": actions}


def _offered_tests(topic_id: str) -> set[str]:
    from kazma_core.guide import topics

    return {TESTS[a.target][0] for a in topics.topic(topic_id).actions
            if a.kind == "run_test" and a.target in TESTS}


def _context(lang: str, gateway: Any) -> Any:
    from kazma_core.guide import CheckContext

    return CheckContext(language=lang, gateway=gateway)


def create_guide_router() -> APIRouter:
    # A refused body is never answered back: it holds the question, which
    # may be a pasted key (NoEchoRoute).
    router = APIRouter(prefix="/api/guide", tags=["guide"], route_class=NoEchoRoute)

    @router.get("/topics", dependencies=[Depends(rate_limit("guide", GUIDE_RATE_PER_MINUTE))])
    async def guide_topics() -> dict[str, Any]:
        """The topic menu, opening with why typed questions are not
        understood now ("" when they are)."""
        from kazma_core import guide

        lang = _language()
        reason = await guide.menu_reason()
        return guide.menu(lang, reason).as_dict()

    @router.post("/ask", dependencies=[Depends(rate_limit("guide", GUIDE_RATE_PER_MINUTE))])
    async def guide_ask(body: _AskBody, request: Request) -> Any:
        """A typed question, or a topic picked from the menu: its reply."""
        from kazma_core import guide

        lang = _language()
        admin = await asyncio.to_thread(_is_admin, request)
        gateway = _running_gateway()
        context = _context(lang, gateway)
        if body.topic:
            try:
                reply = await guide.open_topic(body.topic, language=lang, admin=admin, context=context)
            except KeyError:
                return JSONResponse({"error": "unknown_topic", "code": "unknown_topic"}, status_code=404)
        else:
            reply = await guide.ask(body.question, page_language=lang, admin=admin, context=context)
        shown = reply.as_dict()
        return await asyncio.to_thread(_runnable, shown, gateway) if admin else shown

    @router.post("/check/{topic_id}", dependencies=[Depends(rate_limit("guide", GUIDE_RATE_PER_MINUTE))])
    async def guide_check(topic_id: str, request: Request, body: _CheckBody | None = None) -> Any:
        """The admin's: the topic's checks run again, or a Test's answer read
        as result codes."""
        from kazma_core import guide
        from kazma_core.guide.answers import topic_reply
        from kazma_ui.auth import require_admin

        refused = await asyncio.to_thread(require_admin, request)
        if refused is not None:
            return refused
        if topic_id not in {t.id for t in guide.TOPICS}:
            return JSONResponse({"error": "unknown_topic", "code": "unknown_topic"}, status_code=404)
        lang = _language()
        gateway = _running_gateway()
        test = body.test if body is not None else None
        if test is not None:
            if test.kind not in _offered_tests(topic_id):
                return JSONResponse({"error": "no_such_test", "code": "no_such_test"}, status_code=400)
            results = _readers()[test.kind](test.answer)
            reply = await asyncio.to_thread(topic_reply, topic_id, lang, admin=True, results=results)
        else:
            reply = await guide.open_topic(topic_id, language=lang, admin=True, context=_context(lang, gateway))
        return await asyncio.to_thread(_runnable, reply.as_dict(), gateway)

    return router
