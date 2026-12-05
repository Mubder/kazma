"""Which language a page is served in (the owner's request of 5 Dec 2026).

The one decision, made on the server before the first byte of a page, so a
page never renders in one language and then changes to another:

1. **Right after sign-in, the account's choice.** The sign-in response
   sets the ``kazma-lang`` cookie from the account's saved language
   (``spaces.account_language``); with none saved, from the language the
   sign-in page itself was served in, so signing in never changes the
   language under the person (:func:`sign_in_language`).
2. **Then the cookie.** The in-app switch writes the cookie and saves the
   account's choice; every request with the cookie is served in it.
3. **A signed-in browser with no cookie** (cleared, another browser that
   kept a session) is served in the account's saved language, and the
   response sets the cookie, so the next request agrees
   (:func:`language_for`). With no saved choice: the install's language.
4. **Before anyone is signed in** (the sign-in and invitation pages, with
   no cookie): the browser's ``Accept-Language`` when it prefers Arabic or
   English, else the install's language (:func:`_accept_language`).

A request that carries an API token or the install's secret (not a
browser) is served in the install's language when it names no cookie, as
before. Not a Spaces feature: with Spaces off the owner's account is the
one that keeps the choice.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from kazma_core.spaces.account_language import LANGUAGES, language_of
from kazma_core.spaces.identity import IdentityUnavailable

__all__ = ["COOKIE", "cookie_value", "language_for", "set_cookie", "sign_in_language"]

logger = logging.getLogger(__name__)

#: The cookie the page, the switch and the middleware share.
COOKIE = "kazma-lang"
_YEAR_S = 60 * 60 * 24 * 365

#: One range of an Accept-Language header: a tag and its quality.
_RANGE = re.compile(r"^\s*([A-Za-z]{1,8})(?:-[A-Za-z0-9]{1,8})*\s*(?:;\s*q\s*=\s*([01](?:\.\d{0,3})?))?\s*$")


def _store_errors() -> tuple[type[BaseException], ...]:
    """What a session or registry read can raise (``db.pg_helpers``)."""
    from kazma_core.db.pg_helpers import store_errors

    return store_errors()


def cookie_value(request: Any) -> str:
    """The reader's own choice on this browser, or "": the one read of the
    cookie (``tests/test_text_follows_its_language.py``)."""
    value = request.cookies.get("kazma-lang")
    return value if value in LANGUAGES else ""


def _accept_language(header: str | None, fallback: str) -> str:
    """The language the browser prefers among Arabic and English (by its
    quality values, ties in the header's order), else *fallback*. Linear:
    the header is split on commas and each range matched whole."""
    best, best_q = "", 0.0
    for part in str(header or "")[:512].split(","):
        m = _RANGE.match(part)
        if not m:
            continue
        tag = m.group(1).lower()
        q = float(m.group(2)) if m.group(2) is not None else 1.0
        if tag in LANGUAGES and q > best_q:
            best, best_q = tag, q
    return best or fallback


def _account_of_request(request: Any) -> tuple[bool, str | None]:
    """(whether the request signs in at all, the account behind it). A
    request with a credential that is no browser session is "signed in"
    with no account for this purpose: it keeps the install's language."""
    from kazma_ui import auth, space_binding

    if not auth.extract_provided_credential(request):
        if not auth.get_kazma_secret():
            # No sign-in on this install: every page is the owner's.
            from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

            return True, OWNER_ACCOUNT_ID
        return False, None
    if not request.cookies.get("kazma-session"):
        return True, None
    return True, space_binding.account_of(auth.get_request_principal(request))


def language_for(request: Any, install: str) -> tuple[str, str]:
    """(the language to serve a request with no cookie in, the language to
    set the cookie to or ""). A signed-in browser's cookie is set to what it
    was served in (the account's choice, else the install's), so its next
    request asks nothing; a visitor's is left to the sign-in. Blocking (a
    session and a registry read): the middleware calls it off the loop, and
    only with no cookie."""
    try:
        signed_in, account = _account_of_request(request)
    except (RuntimeError, OSError, *_store_errors()):
        logger.warning("[language] the request's sign-in could not be read", exc_info=True)
        return install, ""
    if not signed_in:
        return _accept_language(request.headers.get("accept-language"), install), ""
    try:
        saved = language_of(account)
    except IdentityUnavailable:
        logger.warning("[language] the account's language could not be read; the install's is used",
                       exc_info=True)
        return install, ""
    served = saved or install
    return served, (served if account else "")


def sign_in_language(account: str | None, served: str) -> str:
    """The language a sign-in sets the cookie to: the account's saved one,
    else *served*, the language the sign-in itself was served in (the
    browser's cookie, its Accept-Language, or the install's), so signing in
    never changes the language under the person. Blocking."""
    try:
        saved = language_of(account)
    except IdentityUnavailable:
        logger.warning("[language] the account's language could not be read at sign-in", exc_info=True)
        saved = ""
    return saved or served


def set_cookie(response: Any, language: str, *, secure: bool) -> None:
    """Set the language cookie the page's switch writes (read by scripts,
    so not HttpOnly)."""
    if language in LANGUAGES:
        response.set_cookie(key=COOKIE, value=language, max_age=_YEAR_S, path="/",
                            samesite="lax", secure=secure, httponly=False)
