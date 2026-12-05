"""``PUT /api/account/language``: keep the person's interface language (5 Dec 2026).

``{"language": "ar" | "en"}``. The page's language switch
(``modules/components.js``) calls it besides writing the ``kazma-lang``
cookie, so the choice follows the person to another browser: the next
sign-in sets the cookie from it (``page_language``). The answer sets the
cookie too.

An ``account`` route (``route_scopes``): it acts for the signed-in person's
own account, with Spaces on or off (the owner's account keeps it too). A
sign-in with no account (an OIDC session) is refused (403 ``no_account``)
and the page keeps its cookie. Once Spaces is enforced, a token below
admin acts for the owner and is refused by the middleware, as on every
account route.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from kazma_core.spaces import account_language
from kazma_core.spaces.identity import IdentityError, IdentityUnavailable

from kazma_ui import auth, page_language, space_binding
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

__all__ = ["create_account_language_router"]

logger = logging.getLogger(__name__)


def _account(request: Request) -> str | None:
    """The account the request acts for: the owner's on an install with no
    sign-in. Blocking (a session read)."""
    if not auth.get_kazma_secret():
        from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

        return OWNER_ACCOUNT_ID
    return space_binding.account_of(auth.get_request_principal(request))


def _save(request: Request, language: Any) -> JSONResponse:
    account = _account(request)
    if not account:
        return JSONResponse({"ok": False, "error": "no_account"}, status_code=403)
    try:
        kept = account_language.set_language(account, str(language or ""))
    except IdentityError as exc:
        status = 404 if exc.code == "no_such_account" else 400
        return JSONResponse({"ok": False, "error": exc.code}, status_code=status)
    except IdentityUnavailable:
        logger.warning("[language] the account's language could not be saved", exc_info=True)
        return JSONResponse({"ok": False, "error": "identity_unavailable"},
                            status_code=503, headers={"Retry-After": "5"})
    response = JSONResponse({"ok": True, "language": kept})
    page_language.set_cookie(response, kept, secure=auth._is_https(request))
    return response


def create_account_language_router() -> APIRouter:
    """The router of the caller's own interface language."""
    router = APIRouter(prefix="/api/account", tags=["account"])

    @router.put("/language")
    async def save_language(request: Request) -> JSONResponse:
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict):
            return invalid_json_response()
        return await asyncio.to_thread(_save, request, body.get("language"))

    return router
