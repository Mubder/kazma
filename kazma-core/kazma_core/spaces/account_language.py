"""The interface language a person chose, kept on their account (5 Dec 2026).

The owner's install speaks Arabic (``agent.language = "ar"``) and the owner
reads it in English. The in-app switch wrote only the browser's
``kazma-lang`` cookie, so every sign-in in another browser, a private window
or after clearing cookies landed in Arabic. The choice is now the
account's: the ``language`` field of the account in the identity registry
(``""``: none chosen), written by :func:`set_language` -- the switch saves
it besides the cookie -- and read by the sign-in (which sets the cookie
from it) and by the page's language middleware for a signed-in browser that
has no cookie (``kazma_ui.page_language``).

Not a Spaces feature: with Spaces off the owner's account keeps it too.

Reads are kept for a few seconds per account (:data:`_TTL_S`), so a
browser's first requests without a cookie do not each read the registry;
a write clears the copy at once. Blocking: call off the event loop.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

__all__ = ["LANGUAGES", "check_languages", "language_of", "set_language"]

logger = logging.getLogger(__name__)

#: The languages an account may keep; "" is no choice.
LANGUAGES: tuple[str, ...] = ("ar", "en")

_FIELD = "language"
_TTL_S = 30.0
_lock = threading.Lock()
_cache: dict[str, tuple[float, str]] = {}


def check_languages(reg: dict[str, Any]) -> None:
    """The registry's rule (``identity._check``): an account's language is
    one of :data:`LANGUAGES`, or none."""
    from kazma_core.spaces.identity import IdentityError

    for account_id, account_ in reg["accounts"].items():
        value = account_.get(_FIELD, "") if isinstance(account_, dict) else ""
        if value not in ("", None, *LANGUAGES):
            raise IdentityError("bad_language", f"not a language: {str(value)[:8]!r} ({account_id})")


def _forget_cached() -> None:
    """Drop every kept read (tests, and after a restore)."""
    with _lock:
        _cache.clear()


def language_of(account_id: str | None) -> str:
    """The language *account_id* chose, or "" (none chosen, no such
    account, or no account). Raises ``IdentityUnavailable`` when the
    registry cannot be read: the caller says what unknown means."""
    if not account_id:
        return ""
    now = time.monotonic()
    with _lock:
        kept = _cache.get(account_id)
        if kept and now - kept[0] < _TTL_S:
            return kept[1]
    from kazma_core.spaces import identity

    account_ = identity.read_registry()["accounts"].get(account_id) or {}
    value = str(account_.get(_FIELD) or "")
    value = value if value in LANGUAGES else ""
    with _lock:
        _cache[account_id] = (now, value)
    return value


def set_language(account_id: str, language: str) -> str:
    """Keep *language* as *account_id*'s interface language, as one registry
    step. Refused (``IdentityError``): a language not of :data:`LANGUAGES`
    (``bad_language``), an account that does not exist. Returns it."""
    from kazma_core.spaces import identity

    wanted = str(language or "").strip().lower()
    if wanted not in LANGUAGES:
        raise identity.IdentityError("bad_language", f"not a language: {wanted[:8]!r}")

    def _change(reg: dict[str, Any]) -> None:
        account_ = reg["accounts"].get(account_id)
        if account_ is None:
            raise identity.IdentityError("no_such_account", f"no account {account_id!r}")
        account_[_FIELD] = wanted

    try:
        identity.update_registry(_change)
    finally:
        with _lock:
            _cache.pop(account_id, None)
    logger.info("[account] interface language saved account=%s language=%s", account_id, wanted)
    return wanted
