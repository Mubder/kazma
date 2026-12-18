"""The Council page and its API (``/council``, ``/api/council/*``).

A council is several models discussing one subject for the person who
started it, who joins as the tenth seat. Every route reads and writes only
the bound person's councils in the bound space (``kazma_core.council``):
another space's council, or another person's, answers exactly as an
unknown one. The page's feature switch, Council, is the tenant
middleware's (``spaces.features``); the work's own admission is asked again
when it starts and every round (``council.engine._admit``).

The live stream sends the rows whose ``rev`` is above the one the page
has, so a reload, a reconnect and a restart read the same way.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates

from kazma_ui.json_body import read_json
from kazma_ui.rate_limit import rate_limit
from kazma_ui.sse_utils import sse_frame

__all__ = ["create_council_router"]

logger = logging.getLogger(__name__)

#: The answer's HTTP status for each refusal the engine gives.
_STATUS = {"not_found": 404, "busy": 409, "ended": 409, "limit": 429, "feature_off": 403,
           "daily_limit": 429, "unavailable": 503, "unlimited_admin": 403}
#: How long the stream waits for a change before it says it is still there.
_HEARTBEAT_S = 15.0


def _refused(exc: Any) -> JSONResponse:
    """A refusal in the envelope (``error_envelope``): its ``code``, and the
    facts the page words it with from the catalog under ``info`` -- never
    ``detail``, FastAPI's key for a sentence or a validation list, which a
    page shows only through ``kazmaErrorText``."""
    code = str(getattr(exc, "code", "") or "refused")
    info = {k: v for k, v in (getattr(exc, "detail", {}) or {}).items()
              if k in ("seat", "provider", "model", "why", "need_usd", "need_tokens")}
    message = str(exc) if code in ("limit", "feature_off") else ""
    return JSONResponse({"ok": False, "code": code, "error": message, "info": info},
                        status_code=_STATUS.get(code, 400))


def _not_found() -> JSONResponse:
    return JSONResponse({"ok": False, "code": "not_found", "error": "", "info": {}}, status_code=404)


async def _body(request: Request) -> dict[str, Any] | None:
    try:
        body = await read_json(request)
    except ValueError:  # InvalidJsonBody is one
        return None
    return body if isinstance(body, dict) else None


def _bad() -> JSONResponse:
    return JSONResponse({"ok": False, "code": "bad_request", "error": "", "info": {}}, status_code=400)


def _account(request: Request) -> str | None:
    from kazma_ui import auth, space_binding

    return space_binding.account_of(auth.get_request_principal(request))


def create_council_router(templates: Jinja2Templates) -> APIRouter:
    """Build the ``/council`` page and the ``/api/council/*`` routes."""
    from kazma_core.council import engine
    from kazma_core.council.engine import CouncilRefused

    router = APIRouter(tags=["council"])
    mutating = [Depends(rate_limit("council", 20))]

    async def allow_unlimited(request: Request, body: dict[str, Any]) -> bool:
        from kazma_ui.auth import admin_decision

        return body.get("cap_usd") == engine.UNLIMITED and await asyncio.to_thread(admin_decision, request) == "ok"

    @router.get("/council", response_class=HTMLResponse)
    def council_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "council.html", {"active_page": "council"})

    @router.get("/api/council")
    async def list_councils(request: Request) -> JSONResponse:
        from kazma_core.council import choice

        rows = await engine.listing()
        account = await asyncio.to_thread(_account, request)
        offered = await asyncio.to_thread(choice.options, account)
        from kazma_core.council import spend

        return JSONResponse({
            "ok": True, "councils": rows, **offered,
            "limits": {"min_seats": engine.MIN_SEATS, "max_seats": engine.MAX_SEATS,
                       "cap_usd": spend.DEFAULT_CAP_USD, "cap_tokens": spend.DEFAULT_CAP_TOKENS,
                       "max_cap_usd": spend.MAX_CAP_USD, "max_cap_tokens": spend.MAX_CAP_TOKENS,
                       "rounds": list(engine.ROUND_CHOICES)},
        })

    @router.post("/api/council/estimate", dependencies=mutating)
    async def estimate(request: Request) -> JSONResponse:
        from kazma_core.council import choice

        body = await _body(request)
        if body is None:
            return _bad()
        refs = [str(r) for r in (body.get("seats") or []) if isinstance(r, str)][: engine.MAX_SEATS]
        every = [str(r) for r in (body.get("options") or []) if isinstance(r, str)][:200]
        subject = str(body.get("subject") or "")[: engine.SUBJECT_MAX]
        try:
            result = await asyncio.to_thread(choice.estimate_choice, refs, every, subject=subject)
        except choice.ChoiceRefused as exc:
            # A model the person may not use is never priced for them.
            return JSONResponse({"ok": False, "code": "seat_refused", "error": "",
                                 "info": {"why": "not_allowed", "refs": exc.refs}}, status_code=400)
        return JSONResponse({"ok": True, **result})

    @router.post("/api/council", dependencies=mutating)
    async def start_council(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return _bad()
        try:
            council_id = await engine.start(
                subject=str(body.get("subject") or ""), seats=list(body.get("seats") or []),
                max_rounds=body.get("max_rounds") or 0, cap_usd=body.get("cap_usd"),
                allow_unlimited=await allow_unlimited(request, body),
                cap_tokens=body.get("cap_tokens"), sealed_view=str(body.get("sealed_view") or ""))
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True, "id": council_id})

    @router.get("/api/council/{council_id}")
    async def read_council(council_id: str) -> JSONResponse:
        state = await engine.read(council_id)
        if state is None:
            return _not_found()
        return JSONResponse({"ok": True, **state})

    @router.delete("/api/council/{council_id}", dependencies=mutating)
    async def delete_council(council_id: str) -> JSONResponse:
        try:
            await engine.delete(council_id)
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True})

    @router.get("/api/council/{council_id}/stream", response_model=None)
    async def stream_council(council_id: str, request: Request, after: int = 0) -> Response:
        from kazma_core.council import live

        # This read only answers "no such council"; the stream's first state
        # is read after it subscribes (``council.live``).
        if await engine.read(council_id, after=max(0, int(after))) is None:
            return _not_found()

        async def frames() -> AsyncGenerator[str, None]:
            rev = max(0, int(after))
            with live.subscribe(council_id) as bell:
                # Subscribed before it reads: a change after this read rings
                # the bell, and one before it is in what it reads.
                state = await engine.read(council_id, after=rev)
                while True:
                    if state is None:
                        yield sse_frame("gone", {"id": council_id})
                        return
                    if int(state["rev"]) > rev or rev == 0:
                        rev = int(state["rev"])
                        yield sse_frame("state", state, id=rev)
                    if state["council"]["status"] in ("done", "cancelled", "failed"):
                        # Nothing more will change but a delete: the page stops listening.
                        yield sse_frame("ended", {"id": council_id, "rev": rev})
                        return
                    if await request.is_disconnected():
                        return
                    try:
                        await asyncio.wait_for(bell.wait(), timeout=_HEARTBEAT_S)
                    except asyncio.TimeoutError:
                        # Read again on every heartbeat: a change whose bell
                        # never rang here (another process wrote it) is sent
                        # within one heartbeat.
                        yield sse_frame("heartbeat", {"rev": rev})
                    bell.clear()
                    state = await engine.read(council_id, after=rev)

        from kazma_ui.live_connections import ends_with_access

        return StreamingResponse(
            ends_with_access(frames(), what="council"),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    @router.post("/api/council/{council_id}/say", dependencies=mutating)
    async def say(council_id: str, request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return _bad()
        try:
            saved = await engine.say(council_id, str(body.get("text") or ""), str(body.get("to") or "all"))
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True, "message": saved})

    @router.post("/api/council/{council_id}/stop", dependencies=mutating)
    async def stop(council_id: str) -> JSONResponse:
        try:
            await engine.stop(council_id)
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True})

    @router.post("/api/council/{council_id}/continue", dependencies=mutating)
    async def continue_council(council_id: str, request: Request) -> JSONResponse:
        body = await _body(request) or {}
        try:
            await engine.continue_council(council_id, cap_usd=body.get("cap_usd"),
                                          cap_tokens=body.get("cap_tokens"),
                                          allow_unlimited=await allow_unlimited(request, body))
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True})

    @router.post("/api/council/{council_id}/close", dependencies=mutating)
    async def close(council_id: str, request: Request) -> JSONResponse:
        body = await _body(request) or {}
        try:
            await engine.close(council_id, final_views=bool(body.get("final_views", True)))
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True})

    @router.patch("/api/council/{council_id}/seats/{letter}", dependencies=mutating)
    async def seat(council_id: str, letter: str, request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None or not isinstance(body.get("resting"), bool):
            return _bad()
        try:
            await engine.rest(council_id, letter[:1].upper(), body["resting"])
        except CouncilRefused as exc:
            return _refused(exc)
        return JSONResponse({"ok": True})

    return router
