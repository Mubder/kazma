"""Invitation links that expire (Spaces S4-02), by email or by hand.

The admin invites a person from People: :func:`create` makes a link
(``/invite#<token>``) that works once, for :data:`DEFAULT_HOURS` hours or as
many as the admin chose (:data:`HOURS` at most); Kazma keeps only the token's
SHA-256 digest (:data:`INVITATIONS_KEY`, keyed by the digest, never the
token). The person opens the link, chooses a name and a password, and
:func:`accept` makes their account and personal space through
``people.create_person`` -- the same path the admin's "Add a person" takes,
so S1-33's preconditions are asked there too -- and spends the link in the
same step. A link that ran out, was used or revoked does nothing. Every
change is an event of the People record (``invitation_made``,
``invitation_mailed``, ``invitation_used``, ``invitation_revoked``,
``invitation_expired``), with the invitation's id and never an address.

**An invitation by email** keeps the invited address (``spaces.emails``: one
spelling, one account per address, one open invitation per address) and the
language it is written in. Its account keeps the address and signs in with it
or with the name, and needs a second factor before anything else answers it.

* The admin's press sends it: ``kazma_ui.invitation_mail`` writes and sends
  the mail between :func:`begin_mail` and :func:`end_mail`. The mailed link
  has a token of its own, which no page is ever shown, so an account made
  through it showed the mailbox is theirs (``email_proved_at``); the link the
  page shows is for the admin to pass on by hand and proves nothing.
* Where Kazma checks Cloudflare's pass, a sign-in comes between the click
  and the page and drops the token from the address. The pass then opens the
  one open invitation for the email it names, with no token: it proves the
  mailbox better than the token does. Every other rule stays.
* A mail whose end is not known -- the server's answer never came, or Kazma
  stopped in between -- is ``unknown`` and is never sent again by itself:
  only the admin's Resend (:func:`begin_mail` with ``again``) sends another,
  with new links, and the earlier ones stop working.
* The address leaves the invitation when it is used (the account has it) or
  revoked, and with its account (:func:`forget_person`). A closed invitation
  goes after :data:`KEPT_DAYS` days (:func:`sweep`), which also tells the
  admin, once, of one that ran out unused.

Only where Spaces is enforced (the People routes refuse otherwise).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from typing import Any

from kazma_core.security.secret_compare import same_secret
from kazma_core.spaces import identity
from kazma_core.spaces.emails import EmailRefused, checked_email, masked_email, same_email
from kazma_core.spaces.people import PeopleRefused, create_person, email_is_taken, record_event

__all__ = ["DEFAULT_HOURS", "HOURS", "INVITATIONS_KEY", "accept", "begin_mail", "create", "end_mail",
           "forget_person", "list_invitations", "lookup", "revoke", "say_sent", "sweep"]

logger = logging.getLogger(__name__)

#: The live invitations: ``{digest: entry}``. Credential state: a restore
#: never brings back a used or revoked one.
INVITATIONS_KEY = "identity.invitations"
#: How long a link works, at most.
HOURS = 72
#: How long one works when the admin chose nothing.
DEFAULT_HOURS = 24
#: How many invitations are kept (used, revoked and run-out ones go first).
_MAX_KEPT = 200
#: How long a closed invitation is kept (one that ran out can be sent again).
KEPT_DAYS = 30
#: How long an acceptance holds its link (a process that died half way
#: leaves it open again after this).
_CLAIM_S = 300.0
#: How long a mail may be on its way. Past it, nobody knows how it ended.
_SENDING_S = 180.0
#: How a mail ended, as :func:`end_mail` takes it.
MAIL_ENDS = ("sent", "not_sent", "unknown")
_LANGUAGES = ("ar", "en")
#: What a chosen name never holds: the at sign, and its look-alikes.
_AT_SIGNS = "@\uff20\ufe6b"
_lock = threading.Lock()


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def _digest(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def _record(kind: str, account: str, by: str, *, detail: str = "") -> None:
    def _change(reg: dict[str, Any]) -> None:
        record_event(reg, kind, account, by, detail=detail)

    identity.update_registry(_change)


def _mail_of(entry: dict[str, Any], now: float) -> dict[str, Any]:
    """How the invitation's mail went: ``state`` (``none``, ``sending``,
    ``sent``, ``not_sent``, ``unknown``), when, and the code of why not."""
    mail = entry.get("mail") if isinstance(entry.get("mail"), dict) else {}
    state = str(mail.get("state") or "none")
    at = float(mail.get("at") or 0)
    if state == "sending" and now - at >= _SENDING_S:
        state = "unknown"
    return {"state": state, "at": at, "reason": str(mail.get("reason") or "")}


def _public(digest: str, entry: dict[str, Any], now: float) -> dict[str, Any]:
    """What People shows of an invitation: never its digest or token, and
    its email masked."""
    if entry.get("used_at"):
        status = "used"
    elif entry.get("revoked_at"):
        status = "revoked"
    elif float(entry.get("expires_at") or 0) <= now:
        status = "expired"
    elif now - float(entry.get("claimed_at") or 0) < _CLAIM_S:
        # Being used right now (:func:`accept`): not open to a second use.
        status = "claimed"
    else:
        status = "open"
    return {
        "id": str(entry.get("id") or ""),
        "name": str(entry.get("name") or ""),
        "by": str(entry.get("by") or ""),
        "created_at": float(entry.get("created_at") or 0),
        "expires_at": float(entry.get("expires_at") or 0),
        "status": status,
        "used_by": str(entry.get("used_by") or ""),
        "email": masked_email(entry.get("email")) or str(entry.get("email_masked") or ""),
        "language": str(entry.get("language") or ""),
        "mail": _mail_of(entry, now),
        "can_resend": bool(entry.get("email")) and status in ("open", "expired"),
    }


def _pruned(held: dict[str, Any], now: float) -> dict[str, Any]:
    """At most :data:`_MAX_KEPT`, the open ones kept first."""
    if len(held) <= _MAX_KEPT:
        return held

    def _order(item: tuple[str, Any]) -> tuple[int, float]:
        entry = item[1] if isinstance(item[1], dict) else {}
        is_open = not entry.get("used_at") and not entry.get("revoked_at") \
            and float(entry.get("expires_at") or 0) > now
        return (1 if is_open else 0, float(entry.get("created_at") or 0))

    return dict(sorted(held.items(), key=_order)[-_MAX_KEPT:])


def _without_email(entry: dict[str, Any]) -> dict[str, Any]:
    """*entry* without its address: what People goes on showing is masked."""
    kept = {key: value for key, value in entry.items() if key not in ("email", "mail_digest")}
    if entry.get("email"):
        kept["email_masked"] = masked_email(entry["email"])
    return kept


def _open_for(held: dict[str, Any], email: str, now: float, *, but: str = "") -> bool:
    """Whether another open invitation is for *email*."""
    return any(isinstance(e, dict) and str(e.get("id") or "") != but and same_email(e.get("email"), email)
               and _public(d, e, now)["status"] in ("open", "claimed") for d, e in held.items())


def _checked_email(email: object) -> str:
    """The address an invitation is for, "" for none. Refused: what is no
    address, and one an account has already."""
    if not str(email or "").strip():
        return ""
    try:
        kept = checked_email(email)
    except EmailRefused:
        raise PeopleRefused("bad_email", 400, "That is not an email address.") from None
    if email_is_taken(kept):
        raise PeopleRefused("email_taken", 409, "An account on this Kazma has that email already.")
    return kept


def create(*, by: str, name: str = "", hours: Any = DEFAULT_HOURS, email: str = "",
           language: str = "") -> dict[str, Any]:
    """A new invitation: ``{"token", ...}``. The token is answered once and
    never kept. *name* is a suggestion the invited person may change;
    *email* who it is for (then :func:`begin_mail` sends it), in *language*.
    Refused besides: an address an account has, or an open invitation is for
    (``already_invited``: send that one again)."""
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        raise PeopleRefused("bad_hours", 400, f"An invitation lasts 1 to {HOURS} hours.") from None
    if not 1 <= hours <= HOURS:
        raise PeopleRefused("bad_hours", 400, f"An invitation lasts 1 to {HOURS} hours.")
    kept_email = _checked_email(email)
    if language not in ("", *_LANGUAGES):
        raise PeopleRefused("bad_language", 400, "An invitation is written in Arabic or English.")
    suggested = " ".join(str(name or "").split())[:64]
    token = secrets.token_urlsafe(32)
    now = time.time()
    entry = {"id": secrets.token_hex(6), "name": suggested, "by": by, "hours": hours,
             "created_at": now, "expires_at": now + hours * 3600}
    if kept_email:
        entry.update({"email": kept_email, "language": language or "en"})
    refused = {"already": False}

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        refused["already"] = bool(kept_email) and _open_for(held, kept_email, now)
        if refused["already"]:
            return held
        held[_digest(token)] = entry
        return _pruned(held, now)

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    if refused["already"]:
        raise PeopleRefused("already_invited", 409, "An open invitation is for that email already. Send it again.")
    _record("invitation_made", "", by, detail=entry["id"])
    logger.info("[people] an invitation was made by %s, for %d hours%s", by, hours,
                ", by email" if kept_email else "")
    return {"token": token, **_public(_digest(token), entry, now)}


def list_invitations() -> list[dict[str, Any]]:
    """Every invitation kept, newest first: never a token, a digest or a
    whole address."""
    now = time.time()
    held = _store().get(INVITATIONS_KEY) or {}
    rows = [_public(d, e, now) for d, e in held.items() if isinstance(e, dict)] if isinstance(held, dict) else []
    return sorted(rows, key=lambda r: r["created_at"], reverse=True)


# ── Its mail ────────────────────────────────────────────────────────────


def begin_mail(invitation_id: str, *, by: str, again: bool = False) -> dict[str, Any]:
    """Start sending the invitation's mail: ``{"to", "language", "hours",
    "token"}``, the mailed link's own token (kept as its digest). Its mail is
    ``sending`` until :func:`end_mail` says how it ended.

    *again* is the admin's Resend: new links, as long a life as the first
    from now on, and every link sent before stops working; one that ran out
    opens again. ``"shown"`` is then the new link for the page to show.

    Refused: none open by that id, one with no address, one already mailed
    (without *again*), one on its way now (``mail_in_progress``: the second
    press of two), and an address an account has meanwhile."""
    now = time.time()
    mail_token, shown = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    begun: dict[str, Any] = {}
    refused: list[PeopleRefused] = []
    taken = any(email_is_taken(str(e["email"])) for e in _entries()
                if e.get("email") and str(e.get("id") or "") == invitation_id)

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        begun.clear()
        refused.clear()
        for key, entry in list(held.items()):
            if not (isinstance(entry, dict) and str(entry.get("id") or "") == invitation_id):
                continue
            status = _public(key, entry, now)["status"]
            if status != "open" and not (again and status == "expired"):
                break
            email = str(entry.get("email") or "")
            mail = _mail_of(entry, now)
            if not email:
                refused.append(PeopleRefused("no_email", 409, "This invitation has no email."))
            elif mail["state"] == "sending":
                refused.append(PeopleRefused("mail_in_progress", 409, "Its email is being sent now."))
            elif mail["state"] != "none" and not again:
                refused.append(PeopleRefused("mailed_already", 409, "Its email was sent or tried already."))
            elif taken:
                refused.append(PeopleRefused("email_taken", 409, "An account on this Kazma has that email already."))
            elif _open_for(held, email, now, but=invitation_id):
                refused.append(PeopleRefused("already_invited", 409, "Another open invitation is for that email."))
            if refused:
                return held
            hours = int(entry.get("hours") or DEFAULT_HOURS)
            fresh = {**entry, "mail": {"state": "sending", "at": now}, "mail_digest": _digest(mail_token)}
            if again:
                fresh["expires_at"] = now + hours * 3600
                fresh.pop("expired_told", None)
                del held[key]
                held[_digest(shown)] = fresh
            else:
                held[key] = fresh
            begun.update({"to": email, "language": str(entry.get("language") or "en"), "hours": hours,
                          "token": mail_token, **({"shown": shown} if again else {})})
            return held
        refused.append(PeopleRefused("no_such_invitation", 404, "No open invitation has that id."))
        return held

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    if refused:
        raise refused[0]
    _record("invitation_mailed", "", by, detail=invitation_id)
    return dict(begun)


def end_mail(invitation_id: str, token: str, state: str, reason: str = "") -> bool:
    """Keep how the mail begun with *token* ended: one of :data:`MAIL_ENDS`,
    with the code of why when it was not sent. False when that mail is no
    longer the invitation's (sent again, revoked, used meanwhile). A mailed
    link that was surely not sent stops being a link."""
    if state not in MAIL_ENDS:
        raise ValueError(f"not how a mail ends: {state!r}")
    now = time.time()
    digest = _digest(token)
    kept = {"done": False}

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        kept["done"] = False
        for key, entry in held.items():
            if isinstance(entry, dict) and str(entry.get("id") or "") == invitation_id \
                    and same_secret(str(entry.get("mail_digest") or ""), digest):
                fresh = {**entry, "mail": {"state": state, "at": now, **({"reason": reason} if reason else {})}}
                if state == "not_sent":
                    fresh.pop("mail_digest", None)
                held[key] = fresh
                kept["done"] = True
        return held

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    return kept["done"]


# ── Using it ────────────────────────────────────────────────────────────


def _entries() -> list[dict[str, Any]]:
    held = _store().get(INVITATIONS_KEY) or {}
    return [e for e in held.values() if isinstance(e, dict)] if isinstance(held, dict) else []


def _opened_by(key: str, entry: dict[str, Any], digest: str) -> str:
    """Which of the invitation's links the token of *digest* is: ``shown``
    (the one its page gave the admin), ``mailed``, or "" for neither."""
    if same_secret(str(key), digest):
        return "shown"
    return "mailed" if entry.get("mail_digest") and same_secret(str(entry["mail_digest"]), digest) else ""


def _live(token: str, now: float, passed_as: str | None = None) -> tuple[str, dict[str, Any]] | None:
    """The open invitation *token* opens; with no token, the only open one
    for *passed_as* (the email Cloudflare's checked pass names)."""
    held = _store().get(INVITATIONS_KEY) or {}
    if not isinstance(held, dict):
        return None
    digest = _digest(token) if token else ""
    found = [(key, entry) for key, entry in held.items() if isinstance(entry, dict)
             and (_opened_by(key, entry, digest) if digest else same_email(entry.get("email"), passed_as))
             and _public(key, entry, now)["status"] == "open"]
    return found[0] if len(found) == 1 else None


def _not_open(token: str) -> PeopleRefused:
    """Why nothing opened: a token that was read and is no open invitation's,
    or none at all (``open_link_again``: it was lost on the way)."""
    if token:
        return PeopleRefused("invitation_closed", 410, "This invitation does not work any more.")
    return PeopleRefused("open_link_again", 400, "Open the link in your email once more.")


def lookup(token: str, *, passed_as: str | None = None) -> dict[str, Any] | None:
    """The invitation *token* opens while it is open, or with no token the
    one for *passed_as* (its suggested name, when it runs out, whom it is for
    -- masked -- and its language), else None."""
    found = _live(token, time.time(), passed_as)
    if found is None:
        return None
    entry = found[1]
    return {"name": str(entry.get("name") or ""), "expires_at": float(entry.get("expires_at") or 0),
            "email": masked_email(entry.get("email")), "language": str(entry.get("language") or "")}


def is_for(token: str, email: str) -> bool:
    """Whether the open invitation of *token* may be used by the person
    Cloudflare's pass names (*email*): it is for that address, or for none."""
    found = _live(token, time.time())
    return found is not None and (not found[1].get("email") or same_email(found[1]["email"], email))


def accept(token: str, name: str, password: str, *, passed_as: str | None = None) -> dict[str, Any]:
    """Make the invited person's account and spend the link. The link is
    claimed first (one compare-and-set: a second use at the same moment
    finds it taken), the account made, then the link marked used; an account
    that could not be made gives the claim back. Refused: a link that is not
    open (``invitation_closed``, one answer for one that never was, ran out,
    was used, revoked or is being used; ``open_link_again`` with no token and
    no invitation for the pass), an ``@`` in the name (``name_is_email``: a
    name that is an address would be shown to others, say which addresses
    have accounts and keep one from being invited), and every refusal of
    ``people.create_person`` (a name taken, a short password, the
    preconditions).

    *passed_as*: the email Cloudflare's signed pass names, where Kazma checks
    it (``security.cloudflare_access``), else None. An invitation for one
    address is refused to a pass that names another (``pass_other_person``),
    before anything is changed; one with no address makes an account with the
    pass's. It proves the address; it signs nobody in.

    A token that opens no invitation is refused on a plain read, before the
    claim: anyone may post one before sign-in, and each did one settings
    write (2026-12). The claim still checks again inside its update."""
    now = time.time()
    found = _live(token, now, passed_as)
    if found is None:
        raise _not_open(token)
    invited = str(found[1].get("email") or "")
    if passed_as is not None and invited and not same_email(invited, passed_as):
        raise PeopleRefused("pass_other_person", 403, "This invitation is for another email.")
    if any(at in str(name or "") for at in _AT_SIGNS):
        raise PeopleRefused("name_is_email", 400, "Choose a name, not an email.")
    digest = _digest(token)
    the_one = str(found[1].get("id") or "")
    claimed: dict[str, Any] = {}
    held_as: list[str] = []

    def _claim(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        claimed.clear()
        held_as.clear()
        for key, entry in held.items():
            if isinstance(entry, dict) and str(entry.get("id") or "") == the_one \
                    and (not token or _opened_by(key, entry, digest)) \
                    and _public(key, entry, now)["status"] == "open":
                held[key] = {**entry, "claimed_at": now}
                claimed.update(held[key])
                held_as[:] = [key]
        return held

    def _settle(made_id: str) -> Any:
        def _update(current: Any) -> dict[str, Any]:
            held = dict(current) if isinstance(current, dict) else {}
            kept = dict(held.get(held_as[0]) or claimed)
            kept.pop("claimed_at", None)
            if made_id:
                kept = {**_without_email(kept), "used_at": now, "used_by": made_id}
            held[held_as[0]] = kept
            return held

        return _update

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _claim, category="auth")
        if not claimed:
            raise _not_open(token)
        by_mail = _opened_by(held_as[0], claimed, digest) == "mailed"
        made: dict[str, Any] = {}
        try:
            made = create_person(name, password, by=str(claimed.get("by") or ""),
                                 email=str(claimed.get("email") or "") or (passed_as or ""),
                                 email_proved=by_mail or passed_as is not None,
                                 second_factor_required=bool(claimed.get("email")))
        finally:
            # Spent once the account is made; else the claim is given back
            # (a refused name or password, a store away, a stop).
            _store().atomic_update(INVITATIONS_KEY, _settle(str(made.get("id") or "")), category="auth")
        made_id = str(made.get("id") or "")
    _record("invitation_used", made_id, made_id, detail=str(claimed.get("id") or ""))
    logger.info("[people] an invitation was used: account %s made", made_id)
    _say(f"spaces.person_joined.{made_id}", "Someone joined Kazma",
         f"{made.get('name') or made_id} joined with the invitation you made"
         + (f" for {masked_email(claimed['email'])}." if claimed.get("email") else "."))
    return made


def revoke(invitation_id: str, *, by: str) -> None:
    """Close an open invitation now; its address goes. Refused: none open by
    that id."""
    now = time.time()
    closed = {"done": False}

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        for key, entry in held.items():
            if isinstance(entry, dict) and str(entry.get("id") or "") == invitation_id \
                    and _public(key, entry, now)["status"] == "open":
                held[key] = {**_without_email(entry), "revoked_at": now}
                closed["done"] = True
        return held

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    if not closed["done"]:
        raise PeopleRefused("no_such_invitation", 404, "No open invitation has that id.")
    _record("invitation_revoked", "", by, detail=invitation_id)


# ── What is told, and what goes ─────────────────────────────────────────


def _say(key: str, title: str, detail: str) -> None:
    """Tell the admin (the alert catalog). An address in it is masked."""
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert(key, title, detail, severity="info")


def say_sent(invitation_id: str, email: str) -> None:
    """Tell the admin an invitation's mail was sent."""
    _say(f"spaces.invitation_sent.{invitation_id}", "An invitation was sent",
         f"Kazma sent an invitation to {masked_email(email)} from your mail account.")


def forget_person(account_id: str) -> int:
    """Take the invitations *account_id* joined by out of the store: the
    person was deleted. Returns how many."""
    if not account_id:
        return 0
    gone = {"n": 0}

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        kept = {d: e for d, e in held.items()
                if not (isinstance(e, dict) and str(e.get("used_by") or "") == account_id)}
        gone["n"] = len(held) - len(kept)
        return kept

    with _lock:
        if any(str(e.get("used_by") or "") == account_id for e in _entries()):
            _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    return gone["n"]


def _closed_at(entry: dict[str, Any]) -> float:
    return float(entry.get("used_at") or entry.get("revoked_at") or entry.get("expires_at") or 0)


def sweep() -> int:
    """The maintenance pass: an invitation that ran out unused is told to the
    admin, once, and one closed for :data:`KEPT_DAYS` days goes. Returns how
    many were told. Nothing is written when there is nothing to do."""
    now = time.time()
    old = now - KEPT_DAYS * 86400

    def _untold(entry: dict[str, Any]) -> bool:
        return _public("", entry, now)["status"] == "expired" and not entry.get("expired_told")

    if not any(_untold(e) or _closed_at(e) < old for e in _entries()):
        return 0
    told: list[dict[str, Any]] = []

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        told.clear()
        kept: dict[str, Any] = {}
        for key, entry in held.items():
            if not isinstance(entry, dict):
                continue
            if _untold(entry):
                told.append(entry)
                entry = {**entry, "expired_told": True}
            if _closed_at(entry) >= old:
                kept[key] = entry
        return kept

    with _lock:
        _store().atomic_update(INVITATIONS_KEY, _update, category="auth")
    for entry in told:
        _record("invitation_expired", "", "kazma", detail=str(entry.get("id") or ""))
        who = masked_email(entry.get("email")) or str(entry.get("name") or "")
        _say(f"spaces.invitation_expired.{entry.get('id')}", "An invitation ran out unused",
             f"Nobody used the invitation{f' for {who}' if who else ''}. "
             "Send it again or make a new one in Settings, People.")
    return len(told)
