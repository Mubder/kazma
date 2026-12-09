"""``PUT /api/nav-menu``: the signed-in person keeps their own side menu.

Body ``{"layout": {...}}`` keeps that arrangement (``kazma_ui.nav_menu``
says its shape); ``{"layout": null}`` brings the default menu back. The
route is the person's own (``route_scopes`` ``account``): it changes the
menu of the account the request is for (``nav_menu.menu_account``), never
another's, and an API token below admin is refused by the middleware once
Spaces is enforced (``auth.token_acts_for_the_owner``). Answers ``{"ok":
true, "layout": ...}``; 400 for a layout the menu cannot hold, 403 with no
account, 413 past ``nav_menu.MAX_LAYOUT_BYTES``, 503 when the settings store
cannot be written.

With Spaces off every caller is the owner's (``menu_account``), so any role
from viewer up -- a viewer's API token too (``platform_rbac``'s
``_OWN_ARRANGEMENT``) -- rearranges the owner's menu. Only the menu: the
route reaches no other setting, and a single-operator install has one menu.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from kazma_ui import nav_menu
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

logger = logging.getLogger(__name__)

__all__ = ["create_nav_menu_router"]


def _save(account: str, layout: Any) -> JSONResponse:
    """Keep *layout* as *account*'s menu. Blocking."""
    from kazma_core.config_availability import ConfigStoreUnavailableError
    from kazma_core.config_store import ForeignVaultPointer
    from kazma_core.errors import described_error, refusal_message

    try:
        kept = nav_menu.save_layout(account, layout)
    except (nav_menu.LayoutRejected, ForeignVaultPointer) as exc:
        return JSONResponse({"ok": False, "error": refusal_message(exc), "code": "bad_layout"},
                            status_code=400)
    except (ConfigStoreUnavailableError, sqlite3.Error, OSError, RuntimeError) as exc:
        # The store's failures (an outage, a locked or missing file, the
        # pool's wrapper): said, never their text. Anything else is a bug and
        # reaches the app's error answer.
        error = described_error("Your menu was not saved.", exc, level=logging.WARNING)
        return JSONResponse({"ok": False, "error": error, "code": "not_saved"}, status_code=503)
    return JSONResponse({"ok": True, "layout": kept})


def create_nav_menu_router() -> APIRouter:
    router = APIRouter()

    @router.put("/api/nav-menu")
    async def put_nav_menu(request: Request) -> JSONResponse:
        """Keep the signed-in person's side menu, or (``layout: null``)
        bring the default back."""
        account = nav_menu.menu_account()
        if account is None:
            return JSONResponse({"ok": False, "error": "Sign in to keep your own menu.",
                                 "code": "no_account"}, status_code=403)
        if len(await request.body()) > nav_menu.MAX_LAYOUT_BYTES:
            return JSONResponse({"ok": False, "error": "A side menu's layout is smaller than that.",
                                 "code": "too_large"}, status_code=413)
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict) or set(body) != {"layout"}:
            return JSONResponse({"ok": False, "error": "The body is {\"layout\": ...}.",
                                 "code": "bad_layout"}, status_code=400)
        return await asyncio.to_thread(_save, account, body["layout"])

    return router
