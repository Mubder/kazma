"""Login, logout, OIDC, and auth-status endpoints.

Extracted from the former ``kazma_ui/routes_direct.py`` god module
(3,862 lines) — audit O5. Handler bodies are unchanged; only their
module changed. Registration order within this group is preserved.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse as _JSONResponse
from kazma_core.errors import safe_error
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json
from kazma_ui.rate_limit import address_key

logger = logging.getLogger(__name__)

__all__ = ["LOGIN_TABLE_MAX", "register_auth_routes"]

#: The most keys a login failure table keeps (2026-11-15: the tables were
#: pruned of stale keys only, so fresh keys -- an IPv6 /64 holds 2**64
#: addresses -- grew them without bound inside the window). How a full
#: table makes room is :func:`_reserve`'s rule.
LOGIN_TABLE_MAX = 4096
_PASSWORD_SLOTS = threading.BoundedSemaphore(4)
#: How long a sign-in waits for a password check to come free, and how many
#: may wait at once; past either it is answered busy.
_PASSWORD_WAIT_S = 5.0
_PASSWORD_WAITERS = 16


def _check_password(username: str, password: str) -> Any:
    from kazma_core.security.platform_rbac import authenticate_local_user

    if not _PASSWORD_SLOTS.acquire(blocking=False):
        return _BUSY
    try:
        return authenticate_local_user(username, password)
    finally:
        _PASSWORD_SLOTS.release()


_BUSY = object()

#: The key a client's login failures are counted under: its IPv4 address,
#: or the /64 network of an IPv6 one. One rule for the login throttle and
#: the rate limits (``kazma_ui.rate_limit.address_key``).
_login_throttle_key = address_key


def _live(table: dict[str, list[float]], key: str, now: float, window: float) -> list[float]:
    """The failures of *key* inside the window. A read: it never adds *key*
    (2026-12: a read that added it let a caller fill the table with names of
    their choosing). Pruned in place, so a list a request holds stays the
    one in the table."""
    held = table.get(key)
    if held is None:
        return []
    held[:] = [t for t in held if now - t < window]
    return held


def _network(key: str) -> str:
    """The network a table key's address is in, for fair room-making: an
    IPv6 key's /48, an IPv4 address's /24 (of the part after the last ``@``
    of a name@address key). A key that holds no address is its own."""
    import ipaddress

    try:
        net = ipaddress.ip_network(key.rsplit("@", 1)[-1], strict=False)
    except ValueError:
        return key
    prefix = 48 if net.version == 6 else 24
    return str(net.supernet(new_prefix=prefix)) if net.prefixlen > prefix else str(net)


def _reserve(table: dict[str, list[float]], key: str, now: float, window: float, *,
             name: str) -> list[float]:
    """*key*'s live failures, the key added when new, for one attempt about
    to be counted. Never refuses: a full table makes room.

    A full table (:data:`LOGIN_TABLE_MAX`) drops the keys with no failure in
    the window first. Then, while it is still full, the network with the
    most keys (:func:`_network`) gives up its key whose last failure is
    oldest; of networks with as many keys, the one whose oldest is oldest.
    A flood of fresh keys so drops its own, and a window of another network
    goes only once no network holds more keys than its own. Until 2026-12 a
    full table of keys near their limit refused every new key instead: a
    stranger with 4,096 IPv6 /64s kept every new sign-in out, the owner's
    with the right secret too. *name* is the table's, for the log.
    """
    if key in table:
        return _live(table, key, now, window)
    if len(table) >= LOGIN_TABLE_MAX:
        for k in list(table):
            if not _live(table, k, now, window):
                del table[k]
    if len(table) >= LOGIN_TABLE_MAX:
        _say_full(name, now)
        networks: dict[str, list[str]] = {}
        for k in table:
            networks.setdefault(_network(k), []).append(k)

        def last(k: str) -> float:
            return max(table[k], default=0.0)

        while len(table) >= LOGIN_TABLE_MAX:
            keys = max(networks.values(), key=lambda ks: (len(ks), -min(map(last, ks))))
            gone = min(keys, key=last)
            keys.remove(gone)
            del table[gone]
            networks = {net: ks for net, ks in networks.items() if ks}
    held: list[float] = []
    table[key] = held
    return held


#: When each login table was last said to be full: one WARNING a window per
#: table (a flood would otherwise write one per request). Fixed keys.
_FULL_SAID: dict[str, float] = {}


def _say_full(table: str, now: float) -> None:
    """Say once a window that the *table* login table is full of live keys
    (a flood of sign-in failures): room is made from the networks that hold
    the most."""
    if now - _FULL_SAID.get(table, 0.0) > 300.0:
        _FULL_SAID[table] = now
        logger.warning("[auth] the %s table of sign-in failures is full: the networks with the most "
                       "keys give up their oldest", table)


def _release(table: dict[str, list[float]], key: str, stamp: float) -> None:
    """Take back one reserved attempt (it did not fail). A key left with
    nothing goes: an attempt that never counted leaves no entry."""
    kept = table.get(key)
    if kept is not None and stamp in kept:
        kept.remove(stamp)
    if kept is not None and not kept:
        del table[key]


#: Spaces S4-02: failures against one account from every address together
#: (only where Spaces is enforced). Above it, sign-ins to that account are
#: refused for the window, but from an address it signed in from before
#: (:data:`KNOWN_ADDRESSES_KEY`), so a guess spread over many addresses
#: cannot lock its person out.
ACCOUNT_MAX_FAILS = 30
ACCOUNT_WINDOW_S = 900.0
#: The addresses each account signed in from (hashed, the newest ten),
#: runtime state.
KNOWN_ADDRESSES_KEY = "system.sign_in.known_addresses"
_KNOWN_PER_ACCOUNT = 10
_KNOWN_ACCOUNTS_MAX = 2000
_KNOWN_FOR_S = 30 * 24 * 3600


def _address_mark(address: str) -> str:
    import hashlib

    return hashlib.sha256(f"kazma-sign-in:{address}".encode()).hexdigest()[:20]


def _known_address(username: str, address: str) -> bool:
    """Whether *username* signed in from *address* in the last 30 days.
    Blocking (a settings read); a store that cannot answer says no."""
    import time as _time

    from kazma_core.config_store import get_config_store

    try:
        held = get_config_store().get(KNOWN_ADDRESSES_KEY) or {}
    except (sqlite3.Error, OSError, RuntimeError):  # unknown is "not known": the limit holds
        logger.warning("[auth] the addresses accounts signed in from cannot be read", exc_info=True)
        return False
    seen = (held.get(username) or {}) if isinstance(held, dict) else {}
    try:
        at = float(seen.get(_address_mark(address)) or 0) if isinstance(seen, dict) else 0.0
    except (TypeError, ValueError):
        return False
    return _time.time() - at < _KNOWN_FOR_S


def _remember_address(username: str, address: str) -> None:
    """Keep *address* as one *username* signs in from. Blocking; a store that
    cannot answer is said and the sign-in goes on."""
    import time as _time

    from kazma_core.config_store import get_config_store

    mark, now = _address_mark(address), _time.time()

    def _update(current: Any) -> dict[str, Any]:
        held = dict(current) if isinstance(current, dict) else {}
        seen = dict(held.get(username) or {}) if isinstance(held.get(username), dict) else {}
        seen[mark] = now
        held[username] = dict(sorted(seen.items(), key=lambda kv: float(kv[1] or 0))[-_KNOWN_PER_ACCOUNT:])
        if len(held) > _KNOWN_ACCOUNTS_MAX:
            newest = sorted(held.items(), key=lambda kv: max((float(v or 0) for v in kv[1].values()),
                                                             default=0.0) if isinstance(kv[1], dict) else 0.0)
            held = dict(newest[-_KNOWN_ACCOUNTS_MAX:])
        return held

    try:
        get_config_store().atomic_update(KNOWN_ADDRESSES_KEY, _update, category="system")
    except (sqlite3.Error, OSError, RuntimeError):  # never refuses a sign-in that succeeded
        logger.warning("[auth] the address a sign-in came from was not kept", exc_info=True)


def _note_paused(username: str) -> None:
    """Tell the person behind *username*, at their next sign-in, that
    sign-ins to their account were paused (the People record). Blocking."""
    from kazma_core.security.platform_rbac import _users_for_sign_in
    from kazma_core.security.second_factor import account_for_sign_in
    from kazma_core.spaces import identity
    from kazma_core.spaces.people import record_event

    try:
        user_id = next((str(u.get("user_id") or "") for u in _users_for_sign_in()
                        if str(u.get("username", "")).lower() == username), "")
        account = account_for_sign_in(user_id) if user_id else ""
        if not account:
            return

        def _change(reg: dict[str, Any]) -> None:
            if account in reg["accounts"]:
                record_event(reg, "sign_in_paused", account, "kazma")

        identity.update_registry(_change)
    except (sqlite3.Error, OSError, RuntimeError, ValueError, LookupError):
        # The pause holds whether or not it is told.
        logger.warning("[auth] a paused sign-in was not recorded for its person", exc_info=True)


def _second_factor_verdict(user_id: str, code: str) -> str | None:
    """None when the sign-in of *user_id* may go on; ``second_factor_required``
    when its account has a second factor and no code came;
    ``wrong_second_factor`` for a wrong one; ``second_factor_paused`` while
    wrong codes paused the account's checks. Its marker, else the vault's
    copy (``second_factor.factor_on``): a vault that cannot be read with the
    marker off never stops an account with no second factor (the review of
    S4-02, item 7), and a marker a restore took away never turns one off. Blocking
    (the identity store, settings, the vault); raises when it cannot say."""
    from kazma_core.security import second_factor

    account = second_factor.account_for_sign_in(user_id)
    if not account or not second_factor.factor_on(account):
        return None
    if not str(code or "").strip():
        return "second_factor_required"
    try:
        return None if second_factor.check(account, code) else "wrong_second_factor"
    except second_factor.SecondFactorPaused:
        return "second_factor_paused"


#: Accounts told that sign-ins to them were paused, and when: one notice per
#: window. Keyed by names a caller chose, so bounded (the review of S4-02,
#: item 8): entries older than the window go first, then the oldest.
_TOLD_MAX = 1000


def _tell_paused_once(told: dict[str, float], key: str, now: float) -> bool:
    """Whether a pause of *key* is to be told now (not told this window),
    noting it when so. *told* never holds more than :data:`_TOLD_MAX`."""
    if now - told.get(key, 0.0) <= ACCOUNT_WINDOW_S:
        return False
    for stale in [k for k, at in told.items() if now - at > ACCOUNT_WINDOW_S]:
        del told[stale]
    while len(told) >= _TOLD_MAX:
        del told[min(told, key=told.__getitem__)]
    told[key] = now
    return True


def _code_answer(verdict: str) -> Response:
    """The answer to a right password whose code is missing, wrong or paused
    (:func:`_second_factor_verdict`)."""
    if verdict == "second_factor_paused":
        return _JSONResponse(
            {"detail": "Too many wrong codes: codes for this account are not checked for a "
                       "while. Try again later.",
             "error": verdict, "second_factor_required": True},
            status_code=429, headers={"Retry-After": "900"})
    return _JSONResponse(
        {"detail": "Enter the code from your authenticator app."
         if verdict == "second_factor_required" else "That code is not right.",
         "error": verdict, "second_factor_required": True},
        status_code=401)


def _pass_refuses(request: Request, principal: dict[str, Any] | None) -> bool:
    """Whether Cloudflare's pass on this request is another person's than
    the session's (``member_gate.pass_refuses``). Blocking."""
    from kazma_core.spaces.identity import IdentityUnavailable

    from kazma_ui import member_gate, space_binding

    # First: with the check off no account is read, and an account store
    # that is away signs nobody out of a page that asks only this.
    if not member_gate.checks_passes():
        return False
    try:
        return member_gate.pass_refuses(space_binding.account_of(principal), request.headers)
    except IdentityUnavailable:
        return True


def register_auth_routes(self: Any) -> None:
    """Register the auth routes onto ``self.app``."""
    @self.app.get("/api/auth/status")
    def _auth_status(request: Request) -> dict[str, Any]:
        """Whether auth is enabled and whether this request is authenticated."""
        from kazma_ui.auth import (
            _is_loopback_client,
            get_kazma_secret,
            get_request_principal,
            is_authenticated,
            proxy_health,
        )

        expected = get_kazma_secret()
        oidc = False
        multi_user = False
        try:
            from kazma_core.security.oidc import oidc_configured
            from kazma_core.security.platform_rbac import multi_user_enabled

            oidc = oidc_configured()
            multi_user = multi_user_enabled()
        except Exception:
            pass
        if not expected:
            return {
                "auth_enabled": False,
                "authenticated": True,
                "mode": "open",
                "oidc": oidc,
                "multi_user": multi_user,
            }
        # Public demo mode: report as open/authenticated so the client skips
        # the login redirect. Matches the middleware bypass in auth.py.
        from kazma_core.security.boot_guard import env_flag

        if env_flag("KAZMA_DEMO_MODE"):
            return {
                "auth_enabled": False,
                "authenticated": True,
                "mode": "demo",
                "oidc": oidc,
                "multi_user": multi_user,
            }
        ok = is_authenticated(request, expected)
        principal = get_request_principal(request) if ok else None
        if ok and _pass_refuses(request, principal):
            ok = False  # as every other route: the session is nobody's here
        if not ok:
            # Before sign-in only what the sign-in page needs (FA-219): the
            # proxy check named the trusted proxies and the peer seen, and the
            # loopback flag and the user mode said more about the install.
            return {
                "auth_enabled": True,
                "authenticated": False,
                "mode": "secret",
                "oidc": oidc,
            }
        return {
            "auth_enabled": True,
            "authenticated": ok,
            "loopback": _is_loopback_client(request),
            "mode": "secret",
            "oidc": oidc,
            "multi_user": multi_user,
            "principal": principal,
            # Makes a mis-set KAZMA_TRUSTED_PROXIES visible without reading
            # logs — the F-01 class otherwise fails silently.
            "proxy": proxy_health(),
        }
    # Login brute-force throttle (audit M3) — in-process sliding windows, one
    # per client address and one per username. The address is the
    # proxy-aware client (audit F-12: the raw TCP peer collapsed every client
    # behind a reverse proxy into one bucket). There is no global lockout
    # (audit 2026-09-30, AUD-020): 200 failures from ANY addresses refused
    # every login for five minutes, the owner's included, and behind a proxy
    # twenty addresses (one IPv6 /64) could renew that forever. Failures
    # against one username never lock another, and a distributed guess at the
    # shared secret gains nothing: a generated secret is 128 bits, and a short
    # one set by hand is flagged at boot (kazma_ui.auth.warn_if_weak_secret).
    # A full table never refuses a sign-in either: it makes room from the
    # networks that hold the most keys (_reserve; 2026-12, the same lockout
    # through 4,096 IPv6 /64s).
    _login_failures: dict[str, list[float]] = {}
    _login_failures_user: dict[str, list[float]] = {}
    # Every address together, per account (Spaces S4-02). Real accounts only
    # (2026-12): a name with no account is counted in the decoy table below,
    # so no flood of made-up names can drop a real account's window.
    _login_failures_account: dict[str, list[float]] = {}
    # Names with no account, by the account rule, so a wrong name is paused
    # exactly as a wrong password is and the answers never say which names
    # exist. They guard nothing: any may be dropped to make room.
    _login_failures_unknown: dict[str, list[float]] = {}
    _paused_told: dict[str, float] = {}
    _LOGIN_WINDOW_S = 300.0
    _LOGIN_MAX_FAILS = 10

    def _account_name(typed: str) -> str:
        """The name of the local account *typed* (a name, or an account's
        email) signs in to, in lower case, or "" for none. Blocking (the
        identity store); a store that cannot answer says none (the decoy
        table counts it)."""
        from kazma_core.security.platform_rbac import get_user

        user = get_user(typed)
        return user.username.lower()[:200] if user is not None else ""

    async def _not_their_pass(user_id: str, pass_: Any) -> bool:
        """Whether a right password is refused for the pass it came with
        (``member_gate.sign_in_refused``). Accounts that cannot be read
        refuse: the next check, of the second factor, could not say either."""
        from kazma_core.spaces.identity import IdentityUnavailable

        from kazma_ui.member_gate import sign_in_refused

        try:
            return await asyncio.to_thread(sign_in_refused, user_id, pass_)
        except IdentityUnavailable:
            logger.warning("[auth] whose pass a sign-in came with cannot be checked", exc_info=True)
            return True

    def _too_many() -> Response:
        return _JSONResponse(
            {"detail": "Too many failed login attempts — try again later"},
            status_code=429,
        )

    waiting = 0

    async def _checked(username: str, password: str) -> Any:
        """The password's check, waiting its turn for a bounded while:
        ``_BUSY`` when none came free. The wait holds no thread, so waiting
        sign-ins never use up the pool every other route reads through."""
        nonlocal waiting
        answer = await asyncio.to_thread(_check_password, username, password)
        if answer is not _BUSY or waiting >= _PASSWORD_WAITERS:
            return answer
        waiting += 1
        try:
            until = time.monotonic() + _PASSWORD_WAIT_S
            while answer is _BUSY and time.monotonic() < until:
                await asyncio.sleep(0.05)
                answer = await asyncio.to_thread(_check_password, username, password)
            return answer
        finally:
            waiting -= 1

    def _busy() -> Response:
        """Every password check is taken: this one never ran. Not a failure."""
        return _JSONResponse(
            {"detail": "Sign-in is busy. Try again in a moment.", "error": "sign_in_busy"},
            status_code=503, headers={"Retry-After": "2"},
        )

    def _language_cookie(request: Request, resp: Response, session_uid: Any) -> None:
        """Set the language cookie of a sign-in (``page_language``). Blocking.

        A cosmetic step: nothing in it fails a sign-in. It runs after the
        session is made, outside that step's error handling, and what it
        can raise is said at WARNING and the page keeps the language it was
        served in (the review of 5 Dec, L7: an error here answered a right
        sign-in with 503 after its session was minted)."""
        from kazma_core.db.pg_helpers import store_errors

        from kazma_ui import page_language, space_binding
        from kazma_ui.auth import _is_https
        from kazma_ui.i18n import current_language

        try:
            account = space_binding.account_of(
                {"source": "session", "actor": "login", "user_id": str(session_uid or "")})
            chosen = page_language.sign_in_language(account, current_language(),
                                                    page_language.pressed_language(request))
            page_language.set_cookie(resp, chosen, secure=_is_https(request))
            resp.delete_cookie(page_language.PRESSED_COOKIE, path="/")
        except (RuntimeError, OSError, ValueError, TypeError, LookupError, AttributeError,
                *store_errors()):
            logger.warning("[auth] the sign-in's language was not set; the page keeps the one "
                           "it was served in", exc_info=True)

    @self.app.post("/api/auth/login")
    async def _auth_login(request: Request) -> Response:
        """Exchange KAZMA_SECRET for an HttpOnly session cookie."""
        import time as _time

        from kazma_ui.auth import (
            SECRET_COOKIE,
            _is_https,
            aget_kazma_secret,
            client_address,
            undeclared_forwarding,
            verify_secret,
        )
        from kazma_ui.member_gate import asked

        if undeclared_forwarding(request):
            return _JSONResponse({"error": "undeclared_proxy"}, status_code=403)
        # Counted per address, an IPv6 address by its /64 (_login_throttle_key).
        client_ip = _login_throttle_key(client_address(request) or "unknown")
        now = _time.time()
        recent = _reserve(_login_failures, client_ip, now, _LOGIN_WINDOW_S, name="address")
        if len(recent) >= _LOGIN_MAX_FAILS:
            logger.warning("[auth] login rate limit hit for %s", client_ip)
            return _too_many()
        # AUD-101: reserve this attempt's slot BEFORE the first await, and
        # count it as a failure unless it proves otherwise. The check ran
        # before the body read and the password hash (both awaited) and the
        # failure was appended after them, so a burst of concurrent attempts
        # all passed the check -- far more than ten guesses per window. The
        # list is appended in place (the table keeps the same list object).
        recent.append(now)

        expected = await aget_kazma_secret()
        if not expected:
            _release(_login_failures, client_ip, now)
            return _JSONResponse(
                {"status": "ok", "message": "Auth disabled (no KAZMA_SECRET)"},
                status_code=200,
            )
        try:
            body = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        if not isinstance(body, dict):
            body = {}
        secret = str(body.get("secret") or "").strip()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "").strip()
        if not secret and not password:
            # Nothing to check: it can never sign in and costs no hash, so
            # it counts nowhere and leaves no entry (2026-12: a flood of
            # names with no password filled the tables for free).
            _release(_login_failures, client_ip, now)
            return _JSONResponse({"detail": "Invalid credentials"}, status_code=401)
        session_user = None
        session_role = "admin"
        session_uid = None
        session_tenant = None
        authenticated = False
        # A name is counted only with a password to check against it: with
        # the secret alone the name signs in nothing.
        named = username.lower()[:200] if username and password else ""
        # The username's window is per address too: keyed by the name alone,
        # ten wrong passwords from anywhere locked the real user out for five
        # minutes, from their own address too (security audit 2026-11-10).
        user_key = f"{named}@{client_ip}" if named else ""
        if user_key:
            user_recent = _reserve(_login_failures_user, user_key, now, _LOGIN_WINDOW_S, name="username")
            if len(user_recent) >= _LOGIN_MAX_FAILS:
                logger.warning("[auth] login rate limit hit for a username (from %s)", client_ip)
                _release(_login_failures, client_ip, now)
                return _too_many()
            # AUD-101: the username's slot too, before the hash is awaited.
            user_recent.append(now)
        # Spaces S4-02: one account, every address together. Only where
        # Spaces is enforced; an address the account signed in from before
        # passes, so a spread guess cannot lock its person out. Only real
        # accounts enter its table, so no flood of names drops one's window;
        # a name with no account is counted alike in a table of its own
        # (2026-12).
        from kazma_core.spaces.scope import spaces_enforced

        # The window is the typed word's, not the account's: an account's name
        # and its email each have one. Counted together, a window filled with
        # a name's failures would pause the one email that is the same
        # person's at once, and so say whose it is.
        account_key = named if named and spaces_enforced() else ""
        account_name = ""  # whose it is, once it is an account's
        account_slot: tuple[dict[str, list[float]], str] | None = None
        if account_key:
            account_name = await asyncio.to_thread(_account_name, account_key)
            table = _login_failures_account if account_name else _login_failures_unknown
            account_recent = _reserve(table, account_key, now, ACCOUNT_WINDOW_S, name="account")
            if len(account_recent) >= ACCOUNT_MAX_FAILS and not await asyncio.to_thread(
                    _known_address, account_name or account_key, client_ip):
                logger.warning("[auth] sign-ins to one account paused after %d failures (from %s)",
                               len(account_recent), client_ip)
                _release(_login_failures, client_ip, now)
                _release(_login_failures_user, user_key, now)
                if _tell_paused_once(_paused_told, account_name or account_key, now):
                    await asyncio.to_thread(_note_paused, account_name or account_key)
                return _too_many()
            account_recent.append(now)
            account_slot = (table, account_key)
            if not account_name:
                account_key = ""  # nothing of a name with no account is kept or released

        # Path A: multi-user local username + password (Phase 4.4). Off the
        # event loop: a user-store read and PBKDF2 at 600,000 iterations
        # (0.2 s) froze every chat stream per attempt (audit AUD-002).
        if username and password:
            try:
                # What Cloudflare's pass says, where the install checks it:
                # read before the password is, so it takes as long whoever
                # signs in. The install's secret (Path B) never asks.
                pass_ = await asyncio.to_thread(asked, request.headers)
                pu = await _checked(username, password)
                if pu is _BUSY:
                    # Nothing was checked, so nothing failed: every slot
                    # reserved above is given back (a right password while
                    # others were being checked counted as a failure).
                    _release(_login_failures, client_ip, now)
                    if user_key:
                        _release(_login_failures_user, user_key, now)
                    if account_slot:
                        _release(*account_slot, now)
                    return _busy()
                if pu is not None:
                    # A member's pass must name them (never asked of the
                    # admin). Refused, this attempt is a wrong password's in
                    # every way: its answer, its count and what the page says.
                    authenticated = not await _not_their_pass(str(pu.user_id or ""), pass_)
                    session_user = pu.username
                    session_role = pu.role
                    session_uid = pu.user_id
                    session_tenant = pu.tenant_id
            except Exception:
                logger.debug("[auth] local user auth failed", exc_info=True)

        # Path B: shared operator secret
        if not authenticated:
            check = secret or password
            if check and verify_secret(check, expected):
                authenticated = True
                session_user = "operator"
                session_role = "admin"
                session_uid = "shared-secret"

        if not authenticated:
            # The slots reserved above stay: this attempt failed.
            # One message for every failure mode (bad secret, unknown user,
            # wrong password) so the response cannot confirm which usernames
            # exist (audit F-12).
            return _JSONResponse(
                {"detail": "Invalid credentials"},
                status_code=401,
            )

        # A second factor (Spaces S4-02): a right password -- or, for the
        # owner, the install's secret -- does not sign in to an account that
        # has one. The slots reserved above stay until a code is right.
        try:
            verdict = await asyncio.to_thread(_second_factor_verdict, str(session_uid or ""),
                                              str(body.get("code") or ""))
        except (RuntimeError, sqlite3.Error, OSError):
            # Cannot say whether one is on (SecondFactorUnavailable and
            # IdentityUnavailable are RuntimeErrors): refused.
            logger.warning("[auth] whether an account has a second factor cannot be read", exc_info=True)
            return _JSONResponse(
                {"detail": "Sign-in cannot be checked right now. Try again.",
                 "error": "second_factor_unavailable"},
                status_code=503, headers={"Retry-After": "5"})
        if verdict is not None:
            return _code_answer(verdict)

        # Success — clear failures for this IP and this username
        _login_failures.pop(client_ip, None)
        if user_key:
            _login_failures_user.pop(user_key, None)
        if account_key:
            # This attempt did not fail; an address it signs in from passes
            # the account's pause (S4-02).
            _release(_login_failures_account, account_key, now)
            await asyncio.to_thread(_remember_address, account_name, client_ip)

        resp = _JSONResponse({
            "status": "ok",
            "authenticated": True,
            "username": session_user,
            "role": session_role,
        })
        # Always mint an opaque session — never put KAZMA_SECRET in a cookie.
        try:
            import asyncio as _asyncio

            from kazma_core.security.session_device import device_of
            from kazma_core.security.web_sessions import SESSION_COOKIE, create_session

            sid = await _asyncio.to_thread(
                create_session,
                actor="login",
                username=session_user,
                role=session_role,
                user_id=session_uid,
                tenant_id=session_tenant,
                device=device_of(request.headers.get("user-agent")),
                # A code that came this far was right: a wrong one, or one
                # missing where one is needed, was answered above.
                second_factor=bool(str(body.get("code") or "").strip()),
            )
            # When the person last signed in, for People (Spaces S2-10).
            from kazma_core.spaces.people import note_sign_in

            await _asyncio.to_thread(note_sign_in, session_uid or "", "login")
            resp.set_cookie(
                key=SESSION_COOKIE,
                value=sid,
                httponly=True,
                samesite="lax",
                path="/",
                secure=_is_https(request),
                max_age=60 * 60 * 24 * 14,
            )
            resp.delete_cookie(SECRET_COOKIE, path="/")
        except Exception:
            logger.warning("[auth] opaque session create failed — refusing raw secret cookie", exc_info=True)
            return _JSONResponse(
                {"error": "session_create_failed", "detail": "Could not mint a login session."},
                status_code=503,
            )
        # The person's own language follows them (5 Dec 2026): set before
        # the first page is drawn (page_language), after the session and
        # outside its error handling -- it never fails a sign-in.
        await asyncio.to_thread(_language_cookie, request, resp, session_uid)
        return resp
    from fastapi import Depends

    from kazma_ui.rate_limit import rate_limit

    # Reached before sign-in, by anyone: each call fetches the IdP's discovery
    # document and writes a pending sign-in, of which 32 are kept -- a loop
    # evicted real ones (security audit 2026-11-10). Per client address.
    @self.app.get(
        "/api/auth/oidc/start",
        dependencies=[Depends(rate_limit("oidc_start", 10, per_address=True))],
    )
    async def _oidc_start(request: Request) -> Response:
        """Redirect browser to configured OIDC IdP (Phase 4.4)."""
        from fastapi.responses import RedirectResponse

        from kazma_ui.auth import _is_https

        try:
            from kazma_core.security.oidc import (
                BINDING_COOKIE_PATH,
                build_authorize_url,
                oidc_configured,
            )

            if not oidc_configured():
                return _JSONResponse(
                    {"error": "OIDC not configured (KAZMA_OIDC_ISSUER + CLIENT_ID)"},
                    status_code=503,
                )
            info = await build_authorize_url()
            resp = RedirectResponse(url=info["url"], status_code=302)
            # Binds the sign-in to this browser (FA-133): the callback takes
            # the state only from the browser holding it. Lax: the identity
            # provider's redirect back is a top-level GET, which carries it.
            resp.set_cookie(
                key=info["binding_cookie"],
                value=info["state"],
                httponly=True,
                samesite="lax",
                path=BINDING_COOKIE_PATH,
                secure=_is_https(request),
                max_age=600,
            )
            return resp
        except Exception as exc:
            logger.exception("[oidc] start failed")
            return _JSONResponse({"error": safe_error(exc)}, status_code=500)
    @self.app.get("/api/auth/oidc/callback")
    async def _oidc_callback(request: Request) -> Response:
        """OIDC callback — mint opaque session from IdP claims."""
        from fastapi.responses import RedirectResponse

        from kazma_ui.auth import SESSION_COOKIE, _is_https

        code = request.query_params.get("code") or ""
        state = request.query_params.get("state") or ""
        if not code or not state:
            return _JSONResponse({"error": "Missing code/state"}, status_code=400)
        from kazma_core.security.oidc import BINDING_COOKIE_PATH, binding_cookie_name

        binding = binding_cookie_name(state)
        try:
            from kazma_core.security.oidc import exchange_code
            from kazma_core.security.session_device import device_of
            from kazma_core.security.web_sessions import create_session, use_opaque_sessions

            result = await exchange_code(
                code, state, bound_state=request.cookies.get(binding, "")
            )
            import asyncio as _asyncio

            if not await _asyncio.to_thread(use_opaque_sessions):
                return _JSONResponse(
                    {"error": "Opaque sessions required for OIDC"},
                    status_code=500,
                )
            sid = await _asyncio.to_thread(
                create_session,
                actor="oidc",
                username=result.get("username"),
                role=result.get("role") or "operator",
                user_id=result.get("user_id"),
                tenant_id=result.get("tenant_id"),
                device=device_of(request.headers.get("user-agent")),
            )
            resp = RedirectResponse(url="/", status_code=302)
            resp.set_cookie(
                key=SESSION_COOKIE,
                value=sid,
                httponly=True,
                samesite="lax",
                path="/",
                secure=_is_https(request),
                max_age=60 * 60 * 24 * 14,
            )
            resp.delete_cookie(binding, path=BINDING_COOKIE_PATH)
            return resp
        except PermissionError:
            denied = _JSONResponse({"error": "oidc_refused"}, status_code=400)
            denied.delete_cookie(binding, path=BINDING_COOKIE_PATH)
            return denied
        except Exception as exc:
            logger.warning("[oidc] callback failed (%s)", type(exc).__name__)
            failed = _JSONResponse({"error": safe_error(exc)}, status_code=400)
            failed.delete_cookie(binding, path=BINDING_COOKIE_PATH)
            return failed
    @self.app.get("/api/auth/me")
    def _auth_me(request: Request) -> Response:
        """Return current principal (role/username) for UI chrome."""
        from kazma_core.security.boot_guard import env_flag

        from kazma_ui.auth import (
            DEMO_VISITOR_ROLE,
            get_kazma_secret,
            get_request_principal,
            is_authenticated,
        )

        # Public demo mode: report as an authenticated demo visitor, with the
        # role the auth gate gives one (not admin: security audit 2026-11-10).
        if env_flag("KAZMA_DEMO_MODE"):
            return _JSONResponse(
                {"authenticated": True, "source": "demo", "role": DEMO_VISITOR_ROLE}
            )
        secret = get_kazma_secret()
        if secret and not is_authenticated(request, secret):
            return _JSONResponse({"authenticated": False}, status_code=401)
        principal = get_request_principal(request) or {}
        from kazma_ui.account_name_api import caller_name

        # The name the account button shows: the person's display name, else
        # their account's name, else the sign-in id (identity.display_name).
        return _JSONResponse({"authenticated": True, **principal, "display_name": caller_name(request)})
    @self.app.post("/api/auth/logout")
    async def _auth_logout(request: Request) -> Response:
        """Clear auth cookies and revoke opaque session."""
        from kazma_ui.auth import SECRET_COOKIE, SESSION_COOKIE

        try:
            from kazma_core.security.web_sessions import revoke_session

            sid = request.cookies.get(SESSION_COOKIE) or ""
            if sid:
                # A settings-store delete: off the event loop (audit AUD-003).
                await asyncio.to_thread(revoke_session, sid)
        except Exception:
            pass
        resp = _JSONResponse({"status": "ok", "authenticated": False})
        resp.delete_cookie(SECRET_COOKIE, path="/")
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp
