"""The settle card of a chat's unknown outcomes (the review-7 finding R7-2).

Something a chat sent outside Kazma whose outcome is unknown, and that no
card has settled, keeps the chat where its receipts are: a move or a fork is
refused (``chat_move``, ``thread_rewind``; the review-6 finding L6). The
refusal offers this card, on the chat page and the Time Travel page alike:
each such outcome -- its tool and when, never what it sent -- answered "It
went out" (it stands as done) or "Skip" (seen and decided: the guard is
cleared, and a later call of its tool still asks first). Bound to exactly the
receipts the card showed; answered by the person whose call it was or the
space's owners (``effect_journal.settle_unknown``, through
``spaces.approvals.answer_refusal``).

* ``GET /api/chat/threads/{thread_id}/unknown-outcomes`` -- the card:
  ``items`` (``receipt``, ``tool``, ``when``, ``at``, ``may_answer``,
  ``answered_by_names``) and ``answers``.
* ``POST /api/chat/threads/{thread_id}/unknown-outcomes`` --
  ``{"receipts": [...], "answer": "went_out" | "skip"}``: ``{"ok": true,
  "settled": n}``, or a refusal the pages word: ``not_an_answer`` (400),
  ``not_yours`` (403), ``gone`` (409: settled or forgotten meanwhile),
  ``unread`` and ``identity_unavailable`` (503).

Both ask whose the thread is first (``thread_ownership``): another space's
thread is answered as one that does not exist.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from kazma_core.db.pg_helpers import store_errors

from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json
from kazma_ui.rate_limit import rate_limit
from kazma_ui.thread_ownership import require_thread_owned

logger = logging.getLogger(__name__)

__all__ = ["create_settle_card_router"]

#: The HTTP status of each reason an answer was not taken.
_REFUSED = {"not_an_answer": 400, "not_yours": 403, "gone": 409, "identity_unavailable": 503}


def _card(thread_id: str) -> dict[str, Any]:
    from kazma_core.agent.effect_journal import settle_card
    from kazma_core.spaces.scope import bound_asker, require_space_id

    return settle_card(thread_id, space=require_space_id(), by=str(bound_asker() or ""))


def _settle(thread_id: str, receipts: Any, answer: str) -> Any:
    from kazma_core.agent.effect_journal import settle_unknown
    from kazma_core.spaces.scope import bound_asker, require_space_id

    return settle_unknown(thread_id, space=require_space_id(), receipts=receipts, answer=answer,
                          by=str(bound_asker() or ""))


def _unread() -> JSONResponse:
    return JSONResponse({"ok": False, "error": "unread"}, status_code=503, headers={"Retry-After": "5"})


def create_settle_card_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/chat/threads/{thread_id}/unknown-outcomes")
    async def unknown_outcomes(thread_id: str) -> JSONResponse:
        if (denied := await require_thread_owned(thread_id)) is not None:
            return denied
        try:
            card = await asyncio.to_thread(_card, thread_id)
        except (*store_errors(), LookupError):
            logger.warning("[settle] the unknown outcomes of %s could not be read", thread_id[:12], exc_info=True)
            return _unread()
        return JSONResponse({"ok": True, **card})

    @router.post("/api/chat/threads/{thread_id}/unknown-outcomes",
                 dependencies=[Depends(rate_limit("settle_card", 12))])
    async def settle_route(thread_id: str, request: Request) -> JSONResponse:
        from kazma_core.agent.effect_journal import RepeatUnread

        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict):
            return invalid_json_response()
        if (denied := await require_thread_owned(thread_id)) is not None:
            return denied
        try:
            taken = await asyncio.to_thread(_settle, thread_id, body.get("receipts"), str(body.get("answer") or ""))
        except RepeatUnread:
            return _unread()
        if not taken:
            why = taken.why or "gone"
            return JSONResponse({"ok": False, "error": why}, status_code=_REFUSED.get(why, 409))
        return JSONResponse({"ok": True, "settled": taken.kept})

    return router
