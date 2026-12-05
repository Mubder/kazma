"""A person's own colour, from My account (Spaces, 5 Dec 2026).

* ``GET /api/account/colour`` -- the caller's colour and the palette: each
  colour is the caller's, free, or taken; a taken one names who holds it
  only when the caller shares a space with them, or is the admin
  (``spaces.colours.palette_for``).
* ``PUT /api/account/colour`` -- ``{"colour"}``: take a free colour. Atomic:
  two people claiming one colour at once, one wins and the other is told
  ``colour_taken`` (409).

They answer for the caller only (an ``account`` route, ``route_scopes``),
and only on an install that enforces Spaces: any other lists nothing and
changes nothing (409 ``spaces_off``), so an install of one operator looks
and behaves exactly as before. As with the person's chat apps
(``chat_links_api``), only a person's own sign-in, the shared secret or an
admin token reaches them; a token below admin acts for the owner and is
refused (403 ``own_sign_in_only``), by the middleware and here.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from kazma_core.spaces import colours
from kazma_core.spaces.identity import IdentityError, IdentityUnavailable
from kazma_core.spaces.scope import spaces_enforced

from kazma_ui import auth, space_binding
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

__all__ = ["create_person_colours_router"]

logger = logging.getLogger(__name__)

#: What :func:`_caller` answers for a token that is no person's own sign-in.
_NOT_OWN_SIGN_IN = object()


def _caller(request: Request) -> Any:
    """The account the routes act for, None for a sign-in with no account,
    or :data:`_NOT_OWN_SIGN_IN`. Blocking (a session read)."""
    principal = auth.get_request_principal(request)
    if principal and auth.token_acts_for_the_owner(principal, request.url.path, request.method):
        return _NOT_OWN_SIGN_IN
    return space_binding.account_of(principal)


def _refused(account: Any) -> JSONResponse | None:
    """The answer to a caller the routes do not serve, or None."""
    if not spaces_enforced():
        return JSONResponse({"ok": False, "error": "spaces_off"}, status_code=409)
    if account is _NOT_OWN_SIGN_IN:
        return JSONResponse({"ok": False, "error": "own_sign_in_only"}, status_code=403)
    if account is None:
        return JSONResponse({"ok": False, "error": "no_account"}, status_code=403)
    return None


def _unavailable() -> JSONResponse:
    return JSONResponse({"ok": False, "error": "identity_unavailable"},
                        status_code=503, headers={"Retry-After": "5"})


def _palette(request: Request) -> JSONResponse:
    account = _caller(request)
    refused = _refused(account)
    if refused is not None:
        return refused
    try:
        view = colours.palette_for(account, admin=auth.admin_decision(request) == "ok")
    except IdentityUnavailable:
        logger.warning("[colours] the palette could not be read", exc_info=True)
        return _unavailable()
    return JSONResponse({"ok": True, **view})


def _choose(request: Request, colour: Any) -> JSONResponse:
    account = _caller(request)
    refused = _refused(account)
    if refused is not None:
        return refused
    try:
        kept = colours.set_colour(account, str(colour or ""))
    except IdentityError as exc:
        status = 409 if exc.code == "colour_taken" else (404 if exc.code == "no_such_account" else 400)
        return JSONResponse({"ok": False, "error": exc.code}, status_code=status)
    except IdentityUnavailable:
        logger.warning("[colours] a colour could not be saved", exc_info=True)
        return _unavailable()
    return JSONResponse({"ok": True, "colour": kept})


def create_person_colours_router() -> APIRouter:
    """The router of the caller's own colour."""
    router = APIRouter(prefix="/api/account", tags=["account"])

    @router.get("/colour")
    def my_colour(request: Request) -> JSONResponse:
        # A plain def: the identity store is read in a worker thread.
        return _palette(request)

    @router.put("/colour")
    async def choose_colour(request: Request) -> JSONResponse:
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict):
            return invalid_json_response()
        return await asyncio.to_thread(_choose, request, body.get("colour"))

    return router
