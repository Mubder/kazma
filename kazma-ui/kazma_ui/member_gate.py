"""What a member's sign-in needs besides their session, asked on every request.

A session says who signed in. Where Spaces is enforced, a member's request
needs more before a page, a route or a socket answers it, and :func:`admit`
is the one place that says so. Both doors ask it: the tenant middleware
(every HTTP request) and ``space_binding.space_for_socket`` (every socket's
handshake). In order:

* **Cloudflare's signed pass, where the install checks it**
  (``security.cloudflare_access``, off by default): the request carries one,
  it is real, and it names the email of the account the session is. A pass
  that names another person, or no pass, is refused, whoever holds the
  cookie. It signs nobody in. The sign-in and the join ask the same question
  (:func:`sign_in_refused`, :func:`asked`) before there is a session.
* **A second factor, when their account must have one** (it was made by an
  email invitation, ``people.SECOND_FACTOR_REQUIRED``): until it is on,
  nothing but setting it up answers them (:data:`SETUP_ROUTES`) -- at the
  join, and again after the admin reset it or they turned it off for a new
  phone. A page sends them to ``/second-factor``.

Who is never asked, each by what it already proves and never by a header
that is not there:

* the admin: the owner's session, the install's secret and every token are
  the owner's account. How the owner signs in is the sign-in's own decision,
  so they sign in on this computer with Cloudflare away, and what runs here
  with the install's secret (the command line, the guard, a deploy) goes on;
* a route that is open before sign-in (``route_scopes`` ``open``), which
  answers no one's data: the health probes, and the chat apps' webhooks,
  each of which checks the platform's own signature or secret. A member's
  session is nobody there when its pass is refused.

Blocking (the identity store, settings, the vault, and Cloudflare's keys
when they are due): call it off the loop.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from kazma_core.spaces import identity
from kazma_core.spaces.scope import spaces_enforced

__all__ = ["SECOND_FACTOR_PAGE", "SETUP_ROUTES", "Asked", "GateRefused", "admit", "asked",
           "checks_passes", "pass_refuses", "sign_in_refused"]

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

#: Kazma's sentence for each refusal of the pass (the pages word the code).
_PASS_WORDS = {
    "pass_missing": "This request did not come through Cloudflare's sign-in.",
    "pass_invalid": "Cloudflare's pass on this request is not valid here.",
    "pass_unavailable": "Cloudflare's pass cannot be checked right now. Try again.",
    "pass_no_email": "This account has no email to check Cloudflare's pass with. Ask the admin to set it.",
    "pass_other_person": "Cloudflare's pass is for another email than this account's.",
}


class GateRefused(Exception):
    """A member's request is not answered: a stable code, the answer's
    status and Kazma's sentence (the pages word the code)."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


# ── Cloudflare's pass ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Asked:
    """What one request's pass says, before it is compared with anybody:
    whether the install checks it (*on*), whose it is (*email*) and until
    when, or why there is none (*code*)."""

    on: bool
    email: str = ""
    until: float = 0.0
    code: str = ""


def asked(headers: Any, *, wait: bool = False) -> Asked:
    """Read and check the pass *headers* carry. With the check off nothing
    is read but the setting, and not that while Spaces is off. A setting that
    cannot be read is a pass that cannot be checked, never the check off.
    *wait* (a member's own request only): for Cloudflare's keys while they
    are being read. A stranger, and the owner, is answered at once."""
    if not spaces_enforced():
        return Asked(on=False)
    from kazma_core.security import cloudflare_access

    try:
        cfg = cloudflare_access.config()
        if cfg is None:
            return Asked(on=False)
        passed = cloudflare_access.passed_as(headers, cfg, wait=wait)
    except cloudflare_access.PassRefused as refused:
        return Asked(on=True, code=refused.code)
    except cloudflare_access.KeysUnavailable:
        return Asked(on=True, code="pass_unavailable")  # said by the read that failed, and to the admin once
    except (RuntimeError, OSError, sqlite3.Error):  # the settings store away
        logger.warning("[access] whether Cloudflare's pass is checked could not be read", exc_info=True)
        return Asked(on=True, code="pass_unavailable")
    return Asked(on=True, email=passed.email, until=passed.until)


def _refused_by(pass_: Asked, account: dict[str, Any] | None) -> str:
    """Why *pass_* is not *account*'s, or "": the one comparison."""
    from kazma_core.spaces.emails import same_email

    if not pass_.on:
        return ""
    if pass_.code:
        return pass_.code
    email = (account or {}).get("email")
    if not email:
        return "pass_no_email"
    return "" if same_email(email, pass_.email) else "pass_other_person"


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


def sign_in_refused(user_id: str, pass_: Asked) -> bool:
    """Whether the sign-in of *user_id*, whose password was right, is refused
    for its pass. Never the admin's. The answer is the same as a wrong
    password's, so a pass that is not theirs learns nothing of a password it
    guessed; the log says why."""
    if not pass_.on:
        return False
    from kazma_core.security.second_factor import account_for_sign_in

    account = _member(account_for_sign_in(user_id))
    code = _refused_by(pass_, account) if account is not None else ""
    if code:
        logger.warning("[access] a sign-in to account %s was refused: %s", (account or {}).get("id"), code)
    return bool(code)


def pass_refuses(account_id: str | None, headers: Any) -> bool:
    """Whether the pass on this request is not *account_id*'s: on an open
    route their session is then nobody. Who it is comes first: the admin's
    pass is not looked at, so they never wait for what it is checked with."""
    account = _member(account_id)
    return account is not None and bool(_refused_by(asked(headers, wait=True), account))


def checks_passes() -> bool:
    """Whether a pass is asked of anybody: Spaces is enforced and the check
    is on. Asked before an account is, where nothing was read before the
    check existed. A setting that cannot be read counts as on. Blocking
    (settings)."""
    if not spaces_enforced():
        return False
    from kazma_core.security import cloudflare_access

    try:
        return cloudflare_access.config() is not None
    except (RuntimeError, OSError, sqlite3.Error):
        return True


#: When this process last noted each account's pass, and the email in it.
_NOTED: dict[str, tuple[str, float]] = {}
_NOTE_EVERY_S = 3600.0


def _note_pass(account: dict[str, Any], email: str) -> None:
    """Keep that *account* came through Cloudflare as *email*, for People, at
    most hourly, and that the email is proved theirs. A store that cannot
    keep it is said, and the request goes on."""
    from kazma_core.spaces import people

    account_id = str(account.get("id") or "")
    now = time.monotonic()
    noted, at = _NOTED.get(account_id, ("", float("-inf")))
    if not account_id or (noted == email and now - at < _NOTE_EVERY_S):
        return
    _NOTED[account_id] = (email, now)
    try:
        people.note_came_through(account_id, email)
    except (RuntimeError, ValueError, OSError, sqlite3.Error):
        logger.warning("[access] that %s came through Cloudflare was not kept", account_id, exc_info=True)


# ── The second factor ───────────────────────────────────────────────────


def _must_set_up_second_factor(account: dict[str, Any]) -> bool:
    """Whether *account* must have a second factor and has none yet. Raises
    ``SecondFactorUnavailable`` when that cannot be read."""
    from kazma_core.security.second_factor import factor_on
    from kazma_core.spaces.people import SECOND_FACTOR_REQUIRED

    if account.get(SECOND_FACTOR_REQUIRED) is not True:
        return False
    return not factor_on(str(account.get("id") or ""))


# ── The door ────────────────────────────────────────────────────────────


def admit(account_id: str | None, method: str, path: str, headers: Any) -> float:
    """Let ``method path`` (``WEBSOCKET`` for a handshake) answer
    *account_id*, or raise :class:`GateRefused`. Returns until when the pass
    it came with is good (a wall-clock time; 0.0: no pass was asked for), so
    what stays open can end with it (``live_connections``). Raises
    ``IdentityUnavailable``."""
    account = _member(account_id)
    if account is None:
        return 0.0
    pass_ = asked(headers, wait=True)
    code = _refused_by(pass_, account)
    if code:
        logger.info("[access] a request of account %s was refused: %s", account_id, code)
        raise GateRefused(code, 503 if code == "pass_unavailable" else 403, _PASS_WORDS[code])
    if pass_.on:
        _note_pass(account, pass_.email)
    if (method.upper(), path.rstrip("/") or "/") in SETUP_ROUTES:
        return pass_.until
    from kazma_core.security.second_factor import SecondFactorUnavailable

    try:
        due = _must_set_up_second_factor(account)
    except SecondFactorUnavailable:
        logger.warning("[auth] whether a member set up their second factor cannot be read", exc_info=True)
        raise GateRefused("second_factor_unavailable", 503,
                          "Sign-in cannot be checked right now. Try again.") from None
    if due:
        raise GateRefused("second_factor_setup", 403, "Set up your second factor first.")
    return pass_.until
