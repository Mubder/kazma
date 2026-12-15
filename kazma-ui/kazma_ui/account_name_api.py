"""``PUT /api/account/name``: the name a person is shown by (My account).

``{"display_name": "..."}``: trimmed, at most
``identity.MAX_DISPLAY_NAME_CHARS`` characters, any letters (Arabic, English,
mixed), kept as text (``identity.set_display_name``). Empty takes it away and
the sign-in name shows again; the sign-in name itself never changes here.
The answer carries the name now shown (``identity.display_name``), the same
one ``GET /api/auth/me`` reads for the account button.

An ``account`` route (``route_scopes``): it acts for the caller's own account
only, with Spaces on or off; an install with no sign-in acts as the owner.
The write is the person's own, as on the photo routes: a token below admin
acting for the owner is refused (403 ``own_sign_in_only``), and a sign-in
with no account (an OIDC session) is refused (403 ``no_account``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from kazma_core.spaces import identity
from kazma_core.spaces.identity import IdentityError, IdentityUnavailable

from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json
from kazma_ui.person_photo_api import _caller, _refused

__all__ = ["create_account_name_router"]

logger = logging.getLogger(__name__)


def _shown_name(account: str | None, username: str) -> str:
    """The name the account button shows for *account*, signed in as
    *username* (``identity.display_name``, the sign-in id last). Raises
    ``IdentityUnavailable``. Blocking."""
    if not account:
        return username
    return identity.display_name(identity.read_registry()["accounts"].get(account), username)


def caller_name(request: Request) -> str:
    """:func:`_shown_name` of the caller (``GET /api/auth/me``). An identity
    store that cannot answer shows the sign-in id, and says so. Blocking."""
    from kazma_ui import auth

    username = str((auth.get_request_principal(request) or {}).get("username") or "")
    try:
        return _shown_name(_caller(request, writing=False), username)
    except IdentityUnavailable:
        logger.warning("[account] the display name could not be read; the sign-in id shows", exc_info=True)
        return username


def _save(request: Request, wanted: Any) -> JSONResponse:
    account = _caller(request, writing=True)
    refused = _refused(account)
    if refused is not None:
        return refused
    try:
        kept = identity.set_display_name(account, wanted)
        shown = caller_name(request)
    except IdentityError as exc:
        status = {"no_such_account": 404, "display_name_taken": 409}.get(exc.code, 400)
        return JSONResponse({"ok": False, "error": exc.code}, status_code=status)
    except IdentityUnavailable:
        logger.warning("[account] a display name could not be saved", exc_info=True)
        return JSONResponse({"ok": False, "error": "identity_unavailable"},
                            status_code=503, headers={"Retry-After": "5"})
    return JSONResponse({"ok": True, "kept": kept, "display_name": shown})


def create_account_name_router() -> APIRouter:
    """The router of the name the caller is shown by."""
    router = APIRouter(prefix="/api/account", tags=["account"])

    @router.put("/name")
    async def save_name(request: Request) -> JSONResponse:
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict) or not isinstance(body.get("display_name", ""), str):
            return invalid_json_response()
        return await asyncio.to_thread(_save, request, body.get("display_name", ""))

    return router
