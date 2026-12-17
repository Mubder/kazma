"""Stronger sign-in (Spaces S4-02): a second factor, each person's
sessions, and invitation links that expire.

My account (the person's own, ``account`` routes):

* ``GET /api/account/second-factor`` -- whether the caller has one, since
  when, how many recovery codes are left;
* ``POST /api/account/second-factor/begin`` -- ``{"password"}``: a new
  secret (shown once, as text and an ``otpauth://`` link), pending until
  confirmed. The account's password is asked again (:func:`_not_their_password`):
  a session alone would let whoever holds a signed-in device put an
  authenticator of their own on the account;
* ``POST /api/account/second-factor/confirm`` -- ``{"code"}``: turn it on;
  answers ten recovery codes, shown once; every other session of the
  account ends (this one stays);
* ``POST /api/account/second-factor/off`` -- ``{"code"}`` (a code from the
  app, or a recovery code): turn it off;
* ``POST /api/account/sessions/{session_id}/end`` -- end one of the caller's
  own sessions (``session_id`` is the ``id`` the session list gives). The
  owner's are every kind it has: a sign-in with the secret, the auto-login,
  a browser that sent the secret's header (``web_sessions.sessions_of_account``).

Only a person's own sign-in -- a browser session -- or the shared secret
reach them: every API token is the owner's account
(``space_binding.account_of``), and no token, whatever its role, turns a
second factor on or off (403 ``own_sign_in_only``), in every mode.

People (the admin's, once Spaces is enforced: 409 ``spaces_off`` before):

* ``GET /api/people/{account_id}/sessions`` -- a person's live sessions;
* ``POST /api/people/{account_id}/sessions/{session_id}/end`` -- end one;
  recorded, and they are told;
* ``POST /api/people/{account_id}/second-factor/reset`` -- take a person's
  second factor off (they lost the phone and the codes); recorded, told.
  Only from a signed-in admin's session, never with the install's secret or
  a token (``session_only``), and never the admin's own
  (``own_in_my_account``: that needs their code, in My account);
* ``GET /api/people/invitations``, ``POST /api/people/invitations``
  (``{"name", "hours", "email", "language"}``: the link is answered once;
  with an email Kazma sends it, ``kazma_ui.invitation_mail``, and the answer
  says how that went), ``POST /api/people/invitations/{invitation_id}/resend``
  (new links, mailed again) and ``POST
  /api/people/invitations/{invitation_id}/revoke``;
* ``PUT /api/people/{account_id}/email`` (``{"email"}``): a person's email,
  which signs them in as their name does; recorded, and they are told.

What Kazma does in the owner's name there -- an invitation mailed or sent
again, an email set, a second factor reset, the check of Cloudflare's pass --
is refused to the install's secret and every token (``session_only``): those
are keys a program holds. A session alone is not yet a person either: the
secret makes one, and so does this computer's auto-login. So once the owner
has a second factor the session must have passed it (``code_session_only``,
:func:`_not_the_owner`). Until then a program with the secret can do these,
and the page and the guide say so.

* ``GET /api/people/access-check``, ``POST /api/people/access-check``
  (``{"on", "team", "audience"}``): whether Kazma checks Cloudflare Access's
  signed pass (``security.cloudflare_access``). Saved only from a signed-in
  admin's session, and turned on only once the team's keys were read.

Open (before sign-in): ``POST /api/invitations/lookup`` -- ``{"token"}``:
whether the link is open, the name it suggests and whom it is for (masked).
Without a token (a sign-in on the way dropped it), the pass Cloudflare signed
opens the one open invitation for its email, else ``open_link_again``;
``POST /api/invitations/accept`` -- ``{"token", "name", "password"}``: the
invited person's account and personal space (``spaces.invitations.accept``);
``"second_factor"`` in its answer says the account sets one up before
anything else answers it (``kazma_ui.member_gate``). Where the install checks
Cloudflare's pass, both refuse one that names another email than the
invitation's, before anything is changed. Both rate limited. The link is ``/invite#<token>``: the token rides after the
``#``, which a browser never sends, so no server or access log sees it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from kazma_core.security import second_factor
from kazma_core.spaces import invitations, people
from kazma_core.spaces.identity import IdentityUnavailable
from kazma_core.spaces.scope import spaces_enforced

from kazma_ui import auth, member_gate, space_binding
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json
from kazma_ui.rate_limit import rate_limit

__all__ = ["create_sign_in_router"]

logger = logging.getLogger(__name__)

_NOT_OWN = object()


def _own_account(request: Request) -> Any:
    """The account the caller's own routes act for, None for a sign-in with
    no account, or :data:`_NOT_OWN` for an API token (in every mode: a token
    never turns the owner's second factor on or off). Blocking."""
    principal = auth.get_request_principal(request) or {}
    if principal.get("source") == "api_token":
        return _NOT_OWN
    return space_binding.account_of(principal)


def _own_refused(account: Any) -> JSONResponse | None:
    if account is _NOT_OWN:
        return JSONResponse({"ok": False, "error": "own_sign_in_only",
                             "message": "A second factor is set from a person's own sign-in, never "
                                        "with a token."}, status_code=403)
    if not account:
        return JSONResponse({"ok": False, "error": "no_account"}, status_code=403)
    return None


def _refused(exc: second_factor.SecondFactorRefused | people.PeopleRefused) -> JSONResponse:
    """A refusal as its code; the pages word it (sign_in_settings.js,
    invite.html)."""
    return JSONResponse({"ok": False, "error": exc.code}, status_code=int(exc.status or 400))


def _unavailable() -> JSONResponse:
    return JSONResponse({"ok": False, "error": "unavailable",
                         "message": "Sign-in settings cannot be read right now. Try again."},
                        status_code=503, headers={"Retry-After": "5"})


def _admin_refused(request: Request) -> JSONResponse | None:
    decision = auth.admin_decision(request)
    if decision == "unauthorized":
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    if decision != "ok":
        return JSONResponse({"ok": False, "error": "admin_required"}, status_code=403)
    if not spaces_enforced():
        return JSONResponse({"ok": False, "error": "spaces_off"}, status_code=409)
    return None


def _not_the_owner(request: Request) -> JSONResponse | None:
    """Why the admin's caller may not act in the owner's name, or None: a
    mail from their account, an email set, a second factor reset, the check
    of Cloudflare's pass. The install's secret and every token are keys a
    program holds, and the secret also makes a session; once the owner has a
    second factor, the session must have passed it. Blocking."""
    principal = auth.get_request_principal(request) or {}
    if principal.get("source") != "session":
        return JSONResponse({"ok": False, "error": "session_only"}, status_code=403)
    if principal.get("second_factor"):
        return None
    try:
        on = second_factor.factor_on(space_binding.account_of(principal) or "")
    except (second_factor.SecondFactorUnavailable, IdentityUnavailable):
        return _unavailable()
    return JSONResponse({"ok": False, "error": "code_session_only"}, status_code=403) if on else None


def _password_kind(account_id: str) -> str:
    """What turning a second factor on asks of *account_id*: ``secret`` (the
    owner: the install's secret is their password), ``password`` (a person
    with one of their own), or ``none``."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    if account_id == OWNER_ACCOUNT_ID:
        return "secret"
    account = identity.read_registry()["accounts"].get(account_id) or {}
    sign_in = account.get("sign_in") or {}
    has = sign_in.get("kind") == "local" and bool(sign_in.get("password_hash"))
    return "password" if has else "none"


def _not_their_password(request: Request, account_id: str, typed: str) -> JSONResponse | None:
    """Why the password typed to turn a second factor on is not the
    account's, or None. The install's secret sent with the request is that
    password already (a program's call, with no session). A person with no password of their
    own cannot be asked, and is refused with why. Each wrong one is said like
    a refused sign-in. Blocking (a full password check)."""
    if not _session_of(request):
        # No session: the install's secret came with the request (a token
        # was refused already, ``_own_refused``).
        return None
    kind = _password_kind(account_id)
    if kind == "none":
        return JSONResponse({"ok": False, "error": "no_password",
                             "message": "Your account has no password of its own, so Kazma cannot ask for it. "
                                        "Ask the admin to set one (People, Reset password)."}, status_code=409)
    if kind == "secret":
        right = bool(typed) and auth.verify_secret(typed, auth.get_kazma_secret())
    else:
        from kazma_core.security.platform_rbac import authenticate_local_user
        from kazma_core.spaces import identity

        account = identity.read_registry()["accounts"].get(account_id) or {}
        user = authenticate_local_user(str(account.get("name") or ""), typed) if typed else None
        right = user is not None and user.user_id == str(account.get("legacy_user_id") or account_id)
    if right:
        return None
    logger.warning("[auth] a wrong password was typed to turn on the second factor of account %s", account_id)
    return JSONResponse({"ok": False, "error": "wrong_password"}, status_code=403)


def _reset_refusal(request: Request, account_id: str, by: str) -> JSONResponse | None:
    """Why People may not reset this second factor, or None: it is done in
    the owner's name (:func:`_not_the_owner`), and never the admin's own,
    which needs their code, in My account."""
    if (refused := _not_the_owner(request)) is not None:
        return refused
    if account_id == by:
        return JSONResponse({"ok": False, "error": "own_in_my_account"}, status_code=409)
    return None


def _session_of(request: Request) -> str:
    """The session id this request signed in with, or "" for the install's
    secret, a token or nobody."""
    provided = auth.extract_provided_credential(request)
    return provided.removeprefix("session:") if provided.startswith("session:") else ""


def _old_sign_in(request: Request, account_id: str) -> JSONResponse | None:
    """Why this sign-in may not set up *account_id*'s second factor, or None:
    one was taken off since it began (``second_factor.sign_in_sets_it_up``),
    and only a fresh sign-in sets up the next. The install's secret, sent
    with the request itself, is no old sign-in."""
    session = _session_of(request)
    if not session or second_factor.sign_in_sets_it_up(account_id, session):
        return None
    return JSONResponse({"ok": False, "error": "fresh_sign_in",
                         "message": "Sign in again with your password first."}, status_code=403)


def _label_of(account_id: str) -> str:
    """The name an authenticator app shows: the person's name on Kazma."""
    from kazma_core.spaces import identity

    account = (identity.read_registry()["accounts"].get(account_id) or {})
    return f"{account.get('name') or account_id}"


def _kept_of(account_id: str, request: Request) -> dict[str, Any]:
    """What My account says of the caller's sign-in besides the factor: their
    email, masked, whether their account must have a second factor (it was
    made by an email invitation), and whom Cloudflare's pass on this request
    names, masked, where the install checks it."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.emails import masked_email

    account = identity.read_registry()["accounts"].get(account_id) or {}
    return {"email": masked_email(account.get("email")),
            "required": account.get(people.SECOND_FACTOR_REQUIRED) is True,
            "came_through": masked_email(member_gate.asked(request.headers).email)}


def _access_check() -> dict[str, Any]:
    """The check of Cloudflare's pass as People shows it, with how many
    members have no email to be checked with (they are refused while it is
    on)."""
    from kazma_core.security import cloudflare_access
    from kazma_core.spaces import identity

    registry = identity.read_registry()
    admins = identity.admin_accounts(registry)
    return {**cloudflare_access.state(), "without_email": sum(
        1 for account_id, account in registry["accounts"].items()
        if account_id not in admins and not account.get("email"))}


def _save_access_check(body: dict[str, Any]) -> str:
    """Save the check: "" when it was, else the code of why not. Turned on,
    the team's keys are read first: a wrong address would refuse every
    member. What members have open is closed, so the check is asked of it."""
    from kazma_core.security import cloudflare_access
    from kazma_core.spaces import departures, identity

    on = body.get("on") is True
    team, audience = body.get("team"), body.get("audience")
    try:
        if on:
            problem = cloudflare_access.read_keys_now(
                cloudflare_access.checked_setting({"team": team, "audience": audience}))
            if problem:
                return "keys_unreadable"
        cloudflare_access.save(on, team, audience)
    except cloudflare_access.BadAccessSetting as exc:
        return exc.code
    if on:
        registry = identity.read_registry()
        departures.signed_out(set(registry["accounts"]) - identity.admin_accounts(registry))
    return ""


def _person_sign_in(account_id: str) -> dict[str, Any]:
    """How a person's sessions are found (``web_sessions.sessions_of_account``)."""
    from kazma_core.security.web_sessions import sessions_of_account

    try:
        return sessions_of_account(account_id)
    except LookupError:
        raise people.PeopleRefused("no_such_account", 404, "No account has that id.") from None


def _caller_sessions(request: Request) -> dict[str, Any] | None:
    """How the caller's own sessions are found, or None for a caller with
    none of its own (an API token). Blocking."""
    from kazma_core.security.web_sessions import sessions_of_account

    principal = auth.get_request_principal(request) or {}
    if principal.get("source") not in ("session", "secret"):
        return None
    account = space_binding.account_of(principal)
    if account:
        try:
            return sessions_of_account(account)
        except LookupError:
            return None
    if principal.get("source") != "session":
        return None
    return {"user_id": str(principal.get("user_id") or ""),
            "username": str(principal.get("username") or ""), "actors": ()}


async def _body(request: Request) -> dict[str, Any] | None:
    try:
        body = await read_json(request, allow_empty=True)
    except InvalidJsonBody:
        return None
    return body if isinstance(body, dict) else {}


def create_sign_in_router() -> APIRouter:
    router = APIRouter()

    # ── My account: the second factor ────────────────────────────────────

    @router.get("/api/account/second-factor")
    def my_second_factor(request: Request) -> JSONResponse:
        account = _own_account(request)
        if (refused := _own_refused(account)) is not None:
            return refused
        try:
            held = second_factor.state(account)
            from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

            # Where Kazma signs the owner in by itself (this computer, the
            # auto-login: before Spaces, or with one account), no code is
            # asked there; and the install's secret is a key for programs the
            # second factor does not cover. My account says both.
            owner = account == OWNER_ACCOUNT_ID
            held["auto_login_here"] = owner and not auth.everyone_signs_in()
            held["install_secret"] = owner
            held.update(_kept_of(account, request))
            held["password_kind"] = _password_kind(account)
        except (second_factor.SecondFactorUnavailable, IdentityUnavailable):
            return _unavailable()
        return JSONResponse({"ok": True, **held})

    def _begin(request: Request, body: dict[str, Any]) -> JSONResponse:
        account = _own_account(request)
        if (refused := _own_refused(account)) is not None:
            return refused
        try:
            if (refused := _old_sign_in(request, account)
                    or _not_their_password(request, account, str(body.get("password") or ""))) is not None:
                return refused
            made = second_factor.begin(account, _label_of(account))
        except second_factor.SecondFactorRefused as exc:
            return _refused(exc)
        except (second_factor.SecondFactorUnavailable, IdentityUnavailable):
            return _unavailable()
        return JSONResponse({"ok": True, **made})

    @router.post("/api/account/second-factor/begin",
                 dependencies=[Depends(rate_limit("second_factor", 10))])
    async def begin_second_factor(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_begin, request, body)

    def _confirm(request: Request, body: dict[str, Any]) -> JSONResponse:
        account = _own_account(request)
        if (refused := _own_refused(account)) is not None:
            return refused
        try:
            if (refused := _old_sign_in(request, account)) is not None:
                return refused
            codes = second_factor.confirm(account, str(body.get("code") or ""))
        except second_factor.SecondFactorRefused as exc:
            return _refused(exc)
        except (second_factor.SecondFactorUnavailable, IdentityUnavailable):
            return _unavailable()
        # Every other session of the account ends: one opened before the
        # second factor (by a password alone) must not stay signed in. This
        # one stays.
        from kazma_core.security.web_sessions import SESSION_COOKIE, note_second_factor, revoke_user_sessions

        ended = 0
        sessions = _caller_sessions(request)
        if sessions is not None:
            ended = revoke_user_sessions(**sessions, keep=request.cookies.get(SESSION_COOKIE))
        note_second_factor(_session_of(request))
        return JSONResponse({"ok": True, "recovery_codes": codes, "other_sessions_ended": ended})

    @router.post("/api/account/second-factor/confirm",
                 dependencies=[Depends(rate_limit("second_factor", 10))])
    async def confirm_second_factor(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_confirm, request, body)

    def _off(request: Request, body: dict[str, Any]) -> JSONResponse:
        account = _own_account(request)
        if (refused := _own_refused(account)) is not None:
            return refused
        try:
            second_factor.turn_off(account, str(body.get("code") or ""), session=_session_of(request))
        except second_factor.SecondFactorRefused as exc:
            return _refused(exc)
        except (second_factor.SecondFactorUnavailable, IdentityUnavailable):
            return _unavailable()
        return JSONResponse({"ok": True})

    @router.post("/api/account/second-factor/off",
                 dependencies=[Depends(rate_limit("second_factor", 10))])
    async def second_factor_off(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_off, request, body)

    # ── My account: one of my sessions ───────────────────────────────────

    @router.post("/api/account/sessions/{session_id}/end")
    def end_my_session(session_id: str, request: Request) -> JSONResponse:
        """End one of the caller's own sessions (from the list Settings ->
        My account shows)."""
        from kazma_core.security.web_sessions import end_one_session

        sessions = _caller_sessions(request)
        if sessions is None:
            return JSONResponse({"ok": False, "error": "own_sign_in_only"}, status_code=403)
        ended = end_one_session(session_id, **sessions)
        if not ended:
            return JSONResponse({"ok": False, "error": "no_such_session"}, status_code=404)
        return JSONResponse({"ok": True})

    # ── People: a person's sessions and second factor ────────────────────

    @router.get("/api/people/{account_id}/sessions")
    def person_sessions(account_id: str, request: Request) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        from kazma_core.security.web_sessions import list_sessions

        try:
            sessions = _person_sign_in(account_id)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        return JSONResponse({"ok": True, "sessions": list_sessions(**sessions)})

    @router.post("/api/people/{account_id}/sessions/{session_id}/end")
    def end_person_session(account_id: str, session_id: str, request: Request) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        from kazma_core.security.web_sessions import end_one_session
        from kazma_core.spaces import identity

        try:
            sessions = _person_sign_in(account_id)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        if not end_one_session(session_id, **sessions):
            return JSONResponse({"ok": False, "error": "no_such_session"}, status_code=404)
        by = space_binding.account_of(auth.get_request_principal(request)) or ""

        def _change(reg: dict[str, Any]) -> None:
            if account_id in reg["accounts"]:
                people.record_event(reg, "session_ended", account_id, by)

        try:
            identity.update_registry(_change)
        except IdentityUnavailable:
            logger.warning("[people] a session ended was not recorded", exc_info=True)
        return JSONResponse({"ok": True})

    def _reset(request: Request, account_id: str, body: dict[str, Any]) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        by = space_binding.account_of(auth.get_request_principal(request)) or ""
        if (refused := _reset_refusal(request, account_id, by)) is not None:
            return refused
        try:
            if body.get("chat_apps") is True and second_factor.factor_on(account_id):
                # First, so a chat app on the lost phone is stopped before
                # anything else changes.
                people.pause_chat_apps(account_id, by=by)
            second_factor.reset(account_id, by=by)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except second_factor.SecondFactorRefused as exc:
            return _refused(exc)
        except (RuntimeError, OSError):
            # A store away (both are RuntimeErrors): their sessions could not
            # be ended, so nothing was taken off.
            logger.warning("[auth] a second factor was not reset", exc_info=True)
            return _unavailable()
        return JSONResponse({"ok": True})

    @router.post("/api/people/{account_id}/second-factor/reset")
    async def reset_second_factor(account_id: str, request: Request) -> JSONResponse:
        """``{"chat_apps": true}`` also switches their Chat apps off."""
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_reset, request, account_id, body)

    # ── People: invitations ──────────────────────────────────────────────

    @router.get("/api/people/invitations")
    def list_invitations(request: Request) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        return JSONResponse({"ok": True, "invitations": invitations.list_invitations(),
                             "hours": invitations.HOURS, "default_hours": invitations.DEFAULT_HOURS,
                             "owner_second_factor": auth._owner_second_factor_on()})

    def _invite(request: Request, body: dict[str, Any]) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        by = space_binding.account_of(auth.get_request_principal(request)) or ""
        email = str(body.get("email") or "").strip()
        if email and (refused := _not_the_owner(request)) is not None:
            return refused
        try:
            made = invitations.create(by=by, name=str(body.get("name") or ""),
                                      hours=body.get("hours") or invitations.DEFAULT_HOURS,
                                      email=email, language=str(body.get("language") or ""))
            # The invitation is there whatever becomes of its mail.
            mail = _mailed(made["id"], by) if email else None
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        # After the '#': a browser never sends it, so no log holds the token
        # (the review of S4-02, item 6).
        return JSONResponse({"ok": True, "invitation": made, "path": f"/invite#{made['token']}",
                             **({"mail": mail} if mail else {})})

    def _mailed(invitation_id: str, by: str) -> dict[str, Any]:
        from kazma_ui.invitation_mail import deliver

        return deliver(invitation_id, by=by)

    @router.post("/api/people/invitations",
                 dependencies=[Depends(rate_limit("invitation_made", 20))])
    async def make_invitation(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_invite, request, body)

    @router.post("/api/people/invitations/{invitation_id}/resend",
                 dependencies=[Depends(rate_limit("invitation_made", 20))])
    def resend_invitation(invitation_id: str, request: Request) -> JSONResponse:
        """Mail an invitation again, with new links: the admin's own press,
        the only way a second mail is ever sent."""
        if (refused := _admin_refused(request)) is not None:
            return refused
        if (refused := _not_the_owner(request)) is not None:
            return refused
        by = space_binding.account_of(auth.get_request_principal(request)) or ""
        from kazma_ui.invitation_mail import deliver

        try:
            mail = deliver(invitation_id, by=by, again=True)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        return JSONResponse({"ok": True, "path": f"/invite#{mail.pop('shown')}", "mail": mail})

    def _set_email(request: Request, account_id: str, body: dict[str, Any]) -> JSONResponse:
        if (refused := _admin_refused(request) or _not_the_owner(request)) is not None:
            return refused
        by = space_binding.account_of(auth.get_request_principal(request)) or ""
        try:
            kept = people.set_email(account_id, body.get("email"), by=by)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        return JSONResponse({"ok": True, "email": kept})

    @router.put("/api/people/{account_id}/email")
    async def set_person_email(account_id: str, request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_set_email, request, account_id, body)

    @router.post("/api/people/invitations/{invitation_id}/revoke")
    def revoke_invitation(invitation_id: str, request: Request) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        by = space_binding.account_of(auth.get_request_principal(request)) or ""
        try:
            invitations.revoke(invitation_id, by=by)
        except people.PeopleRefused as exc:
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        return JSONResponse({"ok": True})

    # ── People: the check of Cloudflare's pass ───────────────────────────

    @router.get("/api/people/access-check")
    def access_check(request: Request) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        try:
            return JSONResponse({"ok": True, **_access_check()})
        except IdentityUnavailable:
            return _unavailable()

    def _set_access_check(request: Request, body: dict[str, Any]) -> JSONResponse:
        if (refused := _admin_refused(request)) is not None:
            return refused
        if (refused := _not_the_owner(request)) is not None:
            return refused
        try:
            problem = _save_access_check(body)
            if problem:
                return JSONResponse({"ok": False, "error": problem},
                                    status_code=409 if problem == "keys_unreadable" else 400)
            return JSONResponse({"ok": True, **_access_check()})
        except (RuntimeError, OSError):  # the settings or identity store away: nothing was turned on
            logger.warning("[access] the check of Cloudflare's pass was not saved", exc_info=True)
            return _unavailable()

    @router.post("/api/people/access-check", dependencies=[Depends(rate_limit("access_check", 10))])
    async def set_access_check(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_set_access_check, request, body)

    # ── Open: an invitation's page asks, then accepts ────────────────────

    def _open_again() -> JSONResponse:
        """No token came, and no pass opened an invitation instead: the link
        may well be good, so nothing is said of any invitation."""
        return JSONResponse({"ok": False, "error": "open_link_again"}, status_code=400)

    def _wrong_pass(code: str, pass_: member_gate.Asked) -> JSONResponse:
        """An invitation answered to a request whose pass will not do: the
        code, and the reader's own pass, masked."""
        from kazma_core.spaces.emails import masked_email

        return JSONResponse({"ok": False, "error": code, "came_through": masked_email(pass_.email)},
                            status_code=503 if code == "pass_unavailable" else 403)

    def _lookup(headers: Any, body: dict[str, Any]) -> JSONResponse:
        closed = JSONResponse({"ok": False, "error": "invitation_closed"}, status_code=410)
        token = str(body.get("token") or "")
        if not spaces_enforced():
            return closed if token else _open_again()
        pass_ = member_gate.asked(headers)
        try:
            found = invitations.lookup(token, passed_as=pass_.email)
        except (IdentityUnavailable, RuntimeError, OSError):
            # The store away (``ConfigStoreUnavailableError`` is a RuntimeError).
            logger.warning("[invite] an invitation could not be read", exc_info=True)
            return _unavailable()
        if not found:
            if token:
                return closed
            return _wrong_pass(pass_.code, pass_) if pass_.code == "pass_unavailable" else _open_again()
        wrong = pass_.code or ("pass_other_person" if token and pass_.on and not invitations.is_for(
            token, pass_.email) else "")
        if wrong:
            return _wrong_pass(wrong, pass_)
        return JSONResponse({"ok": True, "name": str(found.get("name") or ""),
                             "email": str(found.get("email") or ""),
                             "language": str(found.get("language") or "")})

    @router.post("/api/invitations/lookup",
                 dependencies=[Depends(rate_limit("invitation", 10, per_address=True))])
    async def lookup_invitation(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_lookup, request.headers, body)

    def _accept(headers: Any, body: dict[str, Any]) -> JSONResponse:
        token = str(body.get("token") or "")
        if not spaces_enforced():
            return JSONResponse({"ok": False, "error": "invitation_closed"}, status_code=410)
        pass_ = member_gate.asked(headers)
        if pass_.code and (token or pass_.code == "pass_unavailable"):
            return _wrong_pass(pass_.code, pass_)
        try:
            made = invitations.accept(token, str(body.get("name") or ""),
                                      str(body.get("password") or ""),
                                      passed_as=pass_.email if pass_.on and not pass_.code else None)
        except people.PeopleRefused as exc:
            if exc.code == "pass_other_person":
                return _wrong_pass(exc.code, pass_)
            return _refused(exc)
        except IdentityUnavailable:
            return _unavailable()
        # The language the person read the invitation in is their account's
        # (page_language): their first sign-in, anywhere, is in it.
        from kazma_core.spaces.account_language import set_language
        from kazma_core.spaces.identity import IdentityError

        from kazma_ui.i18n import current_language

        try:
            set_language(str(made.get("id") or ""), current_language())
        except (IdentityError, IdentityUnavailable):
            logger.warning("[invitations] the new account's language was not kept", exc_info=True)
        return JSONResponse({"ok": True, "name": str(made.get("name") or ""),
                             "second_factor": bool(made.get("second_factor_required"))})

    @router.post("/api/invitations/accept",
                 dependencies=[Depends(rate_limit("invitation", 10, per_address=True))])
    async def accept_invitation(request: Request) -> JSONResponse:
        body = await _body(request)
        if body is None:
            return invalid_json_response()
        return await asyncio.to_thread(_accept, request.headers, body)

    return router
