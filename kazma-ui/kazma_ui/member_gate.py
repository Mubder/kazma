"""What a member's sign-in needs besides their session, asked on every request.

A session says who signed in. Where Spaces is enforced, a member's request
needs more before a page, a route or a socket answers it, and :func:`admit`
is the one place that says so. Both doors ask it: the tenant middleware
(every HTTP request) and ``space_binding.space_for_socket`` (every socket's
handshake).

* **A second factor, when their account must have one** (it was made by an
  email invitation, ``people.SECOND_FACTOR_REQUIRED``): until it is on,
  nothing but setting it up answers them (:data:`SETUP_ROUTES`) -- at the
  join, and again after the admin reset it or they turned it off for a new
  phone. A page sends them to ``/second-factor``.

The admin is never asked here: the owner's session, the install's secret and
every token are the owner's account, and how the owner signs in is the
sign-in's own decision (``routes_direct/auth.py``). Nor is a route that is
open before sign-in (``route_scopes`` ``open``), which answers no one's data.

Blocking (the identity store, settings, the vault): call it off the loop.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.spaces import identity
from kazma_core.spaces.scope import spaces_enforced

__all__ = ["SECOND_FACTOR_PAGE", "SETUP_ROUTES", "GateRefused", "admit"]

logger = logging.getLogger(__name__)

#: Where a member who must set up a second factor does it.
SECOND_FACTOR_PAGE = "/second-factor"

#: What answers a member who has yet to set it up: the page and its three
#: calls. Signing out is open to everyone.
SETUP_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("GET", SECOND_FACTOR_PAGE),
    ("HEAD", SECOND_FACTOR_PAGE),
    ("GET", "/api/account/second-factor"),
    ("POST", "/api/account/second-factor/begin"),
    ("POST", "/api/account/second-factor/confirm"),
})


class GateRefused(Exception):
    """A member's request is not answered: a stable code, the answer's
    status and Kazma's sentence (the pages word the code)."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def _member(account_id: str | None) -> dict[str, Any] | None:
    """*account_id*'s record when it is a member's, None for the admin, for
    no account and while Spaces is not enforced. Raises
    ``IdentityUnavailable``."""
    if not account_id or not spaces_enforced():
        return None
    registry = identity.read_registry()
    if account_id in identity.admin_accounts(registry):
        return None
    return registry["accounts"].get(account_id) or {"id": account_id}


def _must_set_up_second_factor(account: dict[str, Any]) -> bool:
    """Whether *account* must have a second factor and has none yet. Raises
    ``SecondFactorUnavailable`` when that cannot be read."""
    from kazma_core.security.second_factor import factor_on
    from kazma_core.spaces.people import SECOND_FACTOR_REQUIRED

    if account.get(SECOND_FACTOR_REQUIRED) is not True:
        return False
    return not factor_on(str(account.get("id") or ""))


def admit(account_id: str | None, method: str, path: str) -> None:
    """Let ``method path`` (``WEBSOCKET`` for a handshake) answer
    *account_id*, or raise :class:`GateRefused`. Raises
    ``IdentityUnavailable``."""
    account = _member(account_id)
    if account is None or (method.upper(), path.rstrip("/") or "/") in SETUP_ROUTES:
        return
    from kazma_core.security.second_factor import SecondFactorUnavailable

    try:
        due = _must_set_up_second_factor(account)
    except SecondFactorUnavailable:
        logger.warning("[auth] whether a member set up their second factor cannot be read", exc_info=True)
        raise GateRefused("second_factor_unavailable", 503,
                          "Sign-in cannot be checked right now. Try again.") from None
    if due:
        raise GateRefused("second_factor_setup", 403, "Set up your second factor first.")
