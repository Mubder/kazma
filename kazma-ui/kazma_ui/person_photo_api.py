"""A person's profile photo, from My account (the owner's UI note 7, 10 Dec).

* ``GET /api/account/photo`` -- whether the caller has a photo, and its
  version (the page's address changes with it).
* ``POST /api/account/photo`` -- a form with ``file``: JPEG, PNG or WebP, at
  most 5 MB (``spaces.photos``); kept re-encoded as a small square.
* ``DELETE /api/account/photo`` -- remove it; the initial shows again.
* ``GET /api/account/photos/{account}`` -- a person's photo, only to someone
  who may see that person (``photos.may_see``: themself, the admin, the
  people who share a space with them). Anyone else, and a person with no
  photo, is told 404 alike: whether a stranger has a photo is not said.

``account`` routes (``route_scopes``). The writes are the person's own: a
token below admin acting for the owner is refused (403
``own_sign_in_only``), as on the colour routes. The upload has its own body
limit (``body_limits``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.formparsers import MultiPartException
from kazma_core.spaces import photos
from kazma_core.spaces.identity import IdentityUnavailable

from kazma_ui import auth, space_binding
from kazma_ui.rate_limit import rate_limit

__all__ = ["create_person_photo_router"]

logger = logging.getLogger(__name__)

_NOT_OWN_SIGN_IN = object()


def _no_sign_in() -> bool:
    """Whether the install has no sign-in (no secret): every request is then
    the owner's, as on ``account_language_api``."""
    return not auth.get_kazma_secret()


def _caller(request: Request, *, writing: bool) -> Any:
    """The account the request acts for, None for none, or
    :data:`_NOT_OWN_SIGN_IN` for a write by a token acting for the owner.
    Blocking (a session read). An install with no sign-in acts as the owner
    (as ``account_language_api`` does)."""
    if _no_sign_in():
        from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

        return OWNER_ACCOUNT_ID
    principal = auth.get_request_principal(request)
    if writing and principal and auth.token_acts_for_the_owner(principal, request.url.path, request.method):
        return _NOT_OWN_SIGN_IN
    return space_binding.account_of(principal)


def _refused(account: Any) -> JSONResponse | None:
    if account is _NOT_OWN_SIGN_IN:
        return JSONResponse({"ok": False, "error": "own_sign_in_only"}, status_code=403)
    if account is None:
        return JSONResponse({"ok": False, "error": "no_account"}, status_code=403)
    return None


def _mine(request: Request) -> JSONResponse:
    account = _caller(request, writing=False)
    refused = _refused(account)
    if refused is not None:
        return refused
    version = photos.photo_version(account)
    return JSONResponse({"ok": True, "account": account, "photo": bool(version), "version": version})


def _save(request: Request, raw: bytes) -> JSONResponse:
    account = _caller(request, writing=True)
    refused = _refused(account)
    if refused is not None:
        return refused
    try:
        version = photos.save_photo(account, raw)
    except photos.PhotoRefused as exc:
        status = 503 if exc.code in {"photo_busy", "photo_unavailable"} else (413 if exc.code == "photo_too_large" else 400)
        return JSONResponse({"ok": False, "error": exc.code}, status_code=status)
    except OSError:
        logger.warning("[photos] a photo could not be saved", exc_info=True)
        return JSONResponse({"ok": False, "error": "photo_not_saved"}, status_code=500)
    return JSONResponse({"ok": True, "photo": True, "version": version})


def _remove(request: Request) -> JSONResponse:
    account = _caller(request, writing=True)
    refused = _refused(account)
    if refused is not None:
        return refused
    try:
        photos.remove_photo(account)
    except OSError:
        logger.warning("[photos] a photo could not be removed", exc_info=True)
        return JSONResponse({"ok": False, "error": "photo_not_removed"}, status_code=500)
    return JSONResponse({"ok": True, "photo": False, "version": ""})


def _theirs(request: Request, account_id: str) -> Response:
    viewer = _caller(request, writing=False)
    if viewer is _NOT_OWN_SIGN_IN or viewer is None:
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    try:
        allowed = photos.may_see(viewer, account_id, admin=auth.admin_decision(request) == "ok")
    except IdentityUnavailable:
        logger.warning("[photos] who may see a photo could not be read", exc_info=True)
        return JSONResponse({"ok": False, "error": "identity_unavailable"},
                            status_code=503, headers={"Retry-After": "5"})
    path = photos.photo_path(account_id)
    if not allowed or not path.is_file():
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    try:
        body = path.read_bytes()
    except OSError:
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    return Response(body, media_type="image/webp", headers={
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    })


def create_person_photo_router() -> APIRouter:
    """The router of a person's profile photo."""
    router = APIRouter(prefix="/api/account", tags=["account"])

    @router.get("/photo")
    def my_photo(request: Request) -> JSONResponse:
        return _mine(request)

    @router.post("/photo", dependencies=[Depends(rate_limit("photo", 10))])
    async def upload_photo(request: Request) -> JSONResponse:
        try:
            form = await request.form(max_files=1, max_fields=2)
        except (MultiPartException, ValueError, KeyError):  # a body that is not a form
            return JSONResponse({"ok": False, "error": "photo_unreadable"}, status_code=400)
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            return JSONResponse({"ok": False, "error": "photo_empty"}, status_code=400)
        raw = await upload.read(photos.MAX_BYTES + 1)
        await upload.close()
        return await asyncio.to_thread(_save, request, raw)

    @router.delete("/photo")
    def remove_photo(request: Request) -> JSONResponse:
        return _remove(request)

    @router.get("/photos/{account_id}")
    def person_photo(request: Request, account_id: str) -> Response:
        return _theirs(request, account_id)

    return router
