"""Opaque web session tokens (audit H1 / Phase 4).

Browser cookies hold a random session id — never the shared KAZMA_SECRET.
Server stores SHA-256(session_id) → expiry in ConfigStore.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

__all__ = [
    "OWNER_SESSION_ACTORS",
    "OWNER_USER_ID",
    "SESSION_COOKIE",
    "SESSION_KEY_PREFIX",
    "create_session",
    "list_sessions",
    "revoke_session",
    "revoke_user_sessions",
    "end_one_session",
    "end_peer_trust_sessions",
    "sessions_of_account",
    "session_label",
    "validate_session",
    "use_opaque_sessions",
    "purge_expired_sessions",
    "keep_last_seen_at_stop",
]

#: ConfigStore key prefix for session records.
SESSION_KEY_PREFIX = "web_session."
#: ConfigStore key holding when each live session was last used, by its
#: record's key (Settings -> My account orders and dates the list by it).
#: A key of its own, never written into a session's record: a write there
#: racing a sign-out could bring the session back.
LAST_SEEN_KEY = "web_session_seen"
#: A session's use is kept again only when it moved by more than this.
_SEEN_STEP_S = 60.0
#: The user id a sign-in with the install's shared secret is given (the
#: owner's), and the sessions of the owner's that carry none: the auto-login
#: on this machine (or its local network) and a browser that sent the
#: secret's header (``kazma_ui.auth._mint_auth_cookie``). A list of the
#: owner's sessions names both (Spaces S4-02).
OWNER_USER_ID = "shared-secret"
OWNER_SESSION_ACTORS: tuple[str, ...] = ("auto-cookie",)

logger = logging.getLogger(__name__)

SESSION_COOKIE = "kazma-session"
_DEFAULT_TTL = 14 * 24 * 3600  # 14 days

# Read-through cache of session payloads (and misses), keyed by the stored
# key. Every authenticated request resolves its session, and it did so with a
# ConfigStore read -- a Postgres round trip on the event loop -- per request:
# five loop-stall dumps caught it there. A revoke in this process evicts at
# once, expiry is re-checked on every hit, and a revoke made by ANOTHER
# process is seen within _CACHE_TTL_S.
_CACHE_TTL_S = 30.0
_CACHE_MAX = 2048
_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_revoked: dict[str, float] = {}  # key -> until: no reader may re-seed it
_cache_lock = threading.Lock()
# When each session was last presented in this process (time.time()), by
# its record's key: noted on every resolve, no I/O; kept in the store by
# _keep_last_seen (the session sweep, and keep_last_seen_at_stop at the
# server's stop) and read with it by list_sessions.
_seen: dict[str, float] = {}


def _cache_get(key: str) -> tuple[bool, dict[str, Any] | None]:
    with _cache_lock:
        hit = _cache.get(key)
    if hit is None or hit[0] < time.monotonic():
        return False, None
    return True, hit[1]


def _cache_put(key: str, payload: dict[str, Any] | None) -> None:
    with _cache_lock:
        if payload is not None and _revoked.get(key, 0.0) > time.monotonic():
            return  # read before the revoke landed; do not resurrect it
        if len(_cache) >= _CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic() + _CACHE_TTL_S, payload)


_SESSION_KEY: contextvars.ContextVar[str] = contextvars.ContextVar("session_record", default="")
_WATCHING: dict[str, dict[threading.Event, Callable[[], None] | None]] = {}


@contextlib.contextmanager
def session_lifetime(cookie: str | None):
    """Streaming responses inherit only the hashed record key."""
    token = _SESSION_KEY.set(SESSION_KEY_PREFIX + _hash(cookie.strip()) if cookie else "")
    try:
        yield
    finally:
        _SESSION_KEY.reset(token)


@contextlib.contextmanager
def watch_session(wake: Callable[[], None] | None = None):
    """Hold a registration only while this stream has a subscriber."""
    key = _SESSION_KEY.get()
    if not key:
        yield None
        return
    ended = threading.Event()
    with _cache_lock:
        if _revoked.get(key, 0) > time.monotonic():
            ended.set()
        _WATCHING.setdefault(key, {})[ended] = wake
    try:
        yield ended
    finally:
        with _cache_lock:
            del _WATCHING[key][ended]
            if not _WATCHING[key]:
                del _WATCHING[key]


def _cache_evict(key: str, *, revoked: bool = False) -> None:
    wakes = []
    with _cache_lock:
        _cache.pop(key, None)
        if revoked:
            now = time.monotonic()
            for k in [k for k, until in _revoked.items() if until < now]:
                del _revoked[k]
            _revoked[key] = now + _CACHE_TTL_S
            for ended, wake in _WATCHING.get(key, {}).items():
                ended.set()
                if wake is not None:
                    wakes.append(wake)
    for wake in wakes:
        wake()


def use_opaque_sessions() -> bool:
    """Opaque sessions are default-on; set KAZMA_OPAQUE_SESSIONS=0 to disable.

    Multi-user mode always forces opaque sessions (cannot fall back to
    raw ``kazma-secret`` cookie as the session identity).
    """
    try:
        from kazma_core.security.platform_rbac import multi_user_enabled

        if multi_user_enabled():
            return True
    except Exception:
        pass
    raw = (os.environ.get("KAZMA_OPAQUE_SESSIONS") or "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def _hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


def session_label(session_id: str) -> str:
    """A session's name in logs and audit rows: the start of its hash, the
    ``id`` Settings lists (``list_sessions``). Never any part of the session
    id itself, which is the bearer credential: four actor labels kept its
    first eight characters in kazma.log and the audit tables (2026-11-14,
    CodeQL py/clear-text-logging-sensitive-data). Gate:
    tests/test_session_label_never_the_cookie.py."""
    return _hash(str(session_id).strip())[:12]


def _ttl() -> int:
    raw = (os.environ.get("KAZMA_SESSION_TTL_SECONDS") or "").strip()
    if raw.isdigit():
        return max(300, int(raw))
    return _DEFAULT_TTL


def create_session(
    *,
    role: str,
    actor: str = "web",
    username: str | None = None,
    user_id: str | None = None,
    tenant_id: str | None = None,
    via: str | None = None,
    device: dict[str, str] | None = None,
    second_factor: bool = False,
) -> str:
    """Mint a new opaque session id and persist its hash. Returns raw id for cookie.

    *via* says how an auto-login session came (``this_computer``,
    ``local_network``, ``secret_header``): the owner's session list shows it.
    *device* is the browser and system it signed in from
    (``session_device.device_of`` of the request's ``User-Agent``): two
    codes from a fixed list, never the header's text.
    *second_factor*: a code of the account's second factor came with the
    sign-in (:func:`note_second_factor` says it of the session one was turned
    on in).

    ``role`` is REQUIRED and has no default.

    It used to be ``role: str | None = None`` stored as ``role or "admin"`` —
    a caller that did not think about authority silently minted a full admin
    session. That was defensible while the payload described one operator,
    but it already carries ``user_id`` and ``tenant_id``: the moment sessions
    are per-user, "forgot to pass a role" becomes "issued an admin session",
    and it fails open, quietly, at the one place that is supposed to decide
    authority.

    Every existing caller kept exactly the authority it already had — this
    changes no behaviour today. What it removes is the inheritance: the next
    caller has to say what it means, and a caller that says nothing does not
    compile (TypeSafe audit follow-up, 2026-09-19).
    """
    from kazma_core.config_store import get_config_store

    sid = secrets.token_urlsafe(32)
    now = time.time()
    ttl = _ttl()
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    # A sign-in that names no tenant is the install's own (the owner's). Once
    # Spaces is enforced a session is no space's: the page names its space on
    # every call and membership is checked then (Spaces S1-06).
    tenant = (tenant_id or "").strip() or OWNER_SPACE_ID
    payload: dict[str, Any] = {
        "created_at": now,
        "expires_at": now + ttl,
        "actor": actor,
        "username": username,
        "role": role,
        "user_id": user_id,
        "tenant_id": tenant,
    }
    if second_factor:
        payload["second_factor"] = True
    if via:
        payload["via"] = str(via)
    if device:
        from kazma_core.security.session_device import BROWSERS, SYSTEMS

        browser, system = str(device.get("browser") or ""), str(device.get("os") or "")
        if browser in {code for code, _ in BROWSERS}:
            payload["browser"] = browser
        if system in {code for code, _ in SYSTEMS}:
            payload["os"] = system
    key = f"web_session.{_hash(sid)}"
    get_config_store().set(key, payload, category="auth")
    _cache_put(key, dict(payload))
    logger.info(
        "[web_sessions] created session actor=%s user=%s role=%s ttl=%ss",
        actor,
        username or "-",
        payload["role"],
        ttl,
    )
    return sid


def get_session_payload(session_id: str | None) -> dict[str, Any] | None:
    """Return session payload dict if live; else None."""
    if not session_id or not str(session_id).strip():
        return None
    from kazma_core.config_store import get_config_store

    key = f"web_session.{_hash(str(session_id).strip())}"
    cached, raw = _cache_get(key)
    if not cached:
        raw = get_config_store().get(key)
        raw = raw if isinstance(raw, dict) else None
        _cache_put(key, raw)
    if raw is None:
        return None
    exp = raw.get("expires_at")
    try:
        if exp is not None and time.time() > float(exp):
            _cache_evict(key)
            get_config_store().delete(key)
            return None
    except (TypeError, ValueError):
        return None
    _note_seen(key)
    return dict(raw)


def _note_seen(key: str, when: float | None = None) -> None:
    """Note that the session stored under *key* was just used. Memory only,
    no I/O: every authenticated request resolves its session."""
    with _cache_lock:
        _seen.pop(key, None)
        if len(_seen) >= _CACHE_MAX:
            _seen.pop(next(iter(_seen)))
        _seen[key] = time.time() if when is None else float(when)


def _stored_last_seen() -> dict[str, float]:
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(LAST_SEEN_KEY)
    out: dict[str, float] = {}
    if isinstance(raw, dict):
        for key, when in raw.items():
            try:
                out[str(key)] = float(when)
            except (TypeError, ValueError):
                continue
    return out


def _last_seen(stored: dict[str, float]) -> dict[str, float]:
    """The newer of the stored and this process's noted use, by key."""
    with _cache_lock:
        noted = dict(_seen)
    merged = dict(stored)
    for key, when in noted.items():
        if when > merged.get(key, 0.0):
            merged[key] = when
    return merged


def _keep_last_seen(step_s: float = _SEEN_STEP_S) -> int:
    """Keep this process's noted uses in the store (:data:`LAST_SEEN_KEY`),
    so a restart still knows when each session was last used, and drop the
    entries of sessions that are gone. Runs with the session sweep and at
    the server's stop (:func:`keep_last_seen_at_stop`); a use is kept when
    it moved by more than *step_s*. Returns how many entries changed.
    Blocking (the settings store)."""
    from kazma_core.config_store import get_config_store

    live = {key for key, _payload in _live_records()}
    with _cache_lock:
        noted = {key: when for key, when in _seen.items() if key in live}
    changed = 0

    def _update(current: Any) -> dict[str, float]:
        nonlocal changed
        changed = 0
        base: dict[str, float] = {}
        if isinstance(current, dict):
            for key, when in current.items():
                try:
                    base[str(key)] = float(when)
                except (TypeError, ValueError):
                    changed += 1
        out = {key: when for key, when in base.items() if key in live}
        changed += len(base) - len(out)
        for key, when in noted.items():
            if when - out.get(key, 0.0) > step_s:
                out[key] = when
                changed += 1
        return out

    _update(get_config_store().get(LAST_SEEN_KEY))
    if not changed:
        return 0  # nothing new: no write
    get_config_store().atomic_update(LAST_SEEN_KEY, _update, category="auth")
    return changed


def keep_last_seen_at_stop() -> int:
    """Keep every use this process noted, at the server's stop.

    The sweep keeps them only every six hours, so a reload put the session
    list back up to six hours: the device used a moment before sat below one
    idle all day. Every newer use is kept here (no step). Blocking (the
    settings store): the stop calls it off the loop, bounded. A failure is
    logged and the stop goes on: no sign-in is affected."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        return _keep_last_seen(step_s=0.0)
    except (*store_errors(), KeyError, AttributeError):
        logger.warning("[web_sessions] could not keep when each session was last used at the stop", exc_info=True)
        return 0


def validate_session(session_id: str | None) -> bool:
    """Return True if *session_id* is a live opaque session."""
    return get_session_payload(session_id) is not None


def purge_expired_sessions() -> int:
    """Delete every expired ``web_session.*`` record. Returns the count removed.

    Audit F-11: expiry was only ever enforced lazily, inside
    :func:`get_session_payload`, and only for the specific session being
    presented. A session never presented again was never removed, so the auth
    category of the ConfigStore grew without bound — one row per issued
    session, forever, and into every backup snapshot.

    Safe to call repeatedly; runs at startup and on the memory-ops cadence.
    """
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    now = time.time()
    removed = 0
    try:
        records = store.get_category("auth")
    except Exception:
        logger.warning("[web_sessions] purge skipped — cannot read auth category", exc_info=True)
        return 0

    for key, payload in list(records.items()):
        if not str(key).startswith(SESSION_KEY_PREFIX):
            continue
        expired = True
        if isinstance(payload, dict):
            try:
                expired = float(payload.get("expires_at") or 0) <= now
            except (TypeError, ValueError):
                expired = True  # unparseable expiry — treat as stale
        if not expired:
            continue
        try:
            store.delete(key)
            _cache_evict(str(key))
            removed += 1
        except Exception:
            logger.debug("[web_sessions] could not delete %s", key, exc_info=True)

    if removed:
        logger.info("[web_sessions] purged %d expired session(s)", removed)
    try:
        _keep_last_seen()
    except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError):
        # The list then dates a session by the use this process noted, or
        # its start: no sign-in is affected.
        logger.warning("[web_sessions] could not keep when each session was last used", exc_info=True)
    return removed


def revoke_session(session_id: str | None) -> None:
    """Invalidate an opaque session."""
    if not session_id:
        return
    from kazma_core.config_store import get_config_store

    key = f"web_session.{_hash(str(session_id).strip())}"
    _cache_evict(key, revoked=True)  # tombstone first: no racing reader re-seeds it
    get_config_store().delete(key)
    logger.info("[web_sessions] revoked session")


def _live_records() -> list[tuple[str, dict[str, Any]]]:
    """Every unexpired ``web_session.*`` record: ``(key, payload)``."""
    from kazma_core.config_store import get_config_store

    now = time.time()
    out: list[tuple[str, dict[str, Any]]] = []
    for key, payload in get_config_store().get_category("auth").items():
        if not str(key).startswith(SESSION_KEY_PREFIX) or not isinstance(payload, dict):
            continue
        try:
            if float(payload.get("expires_at") or 0) <= now:
                continue
        except (TypeError, ValueError):
            continue
        out.append((str(key), payload))
    return out


def _belongs_to(payload: dict[str, Any], *, user_id: str, username: str,
               actors: tuple[str, ...] = ()) -> bool:
    if actors and str(payload.get("actor") or "") in actors:
        return True
    if user_id:
        return str(payload.get("user_id") or "") == user_id
    return bool(username) and str(payload.get("username") or "") == username


def sessions_of_account(account_id: str) -> dict[str, Any]:
    """How the sessions of one account are found: ``user_id``, ``username``
    and ``actors`` for :func:`list_sessions`, :func:`end_one_session` and
    :func:`revoke_user_sessions`. The owner's are every kind it has -- a
    sign-in with the secret, the auto-login, a browser that sent the
    secret's header (Spaces S4-02); a person's are their sign-ins. Raises
    ``LookupError`` for an account the identity store does not hold.
    Blocking (the identity store)."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    if account_id == OWNER_ACCOUNT_ID:
        return {"user_id": OWNER_USER_ID, "username": "", "actors": OWNER_SESSION_ACTORS}
    account = identity.read_registry()["accounts"].get(account_id)
    if not account:
        raise LookupError("no account has that id")
    return {"user_id": str(account.get("legacy_user_id") or account_id),
            "username": str(account.get("name") or ""), "actors": ()}


def list_sessions(*, user_id: str = "", username: str = "", current: str | None = None,
                  actors: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """The live web sessions of one signed-in person: the *current* one (the
    raw cookie value) first, then the most recently used. Each says when it
    began, was last used (``last_active_at``; its start when no use is
    known) and ends, and the browser and system it signed in from
    (``browser``, ``os``: codes, empty when unknown).

    Settings -> Account listed ``account.sessions``, a key nothing wrote, so
    it always said "no active sessions" (2026-11 functional audit). Never the
    session id itself: ``id`` is the start of its hash."""
    mine = f"{SESSION_KEY_PREFIX}{_hash(str(current).strip())}" if current else ""
    seen = _last_seen(_stored_last_seen())
    rows = []
    for key, payload in _live_records():
        if not _belongs_to(payload, user_id=user_id, username=username, actors=actors):
            continue
        started = float(payload.get("created_at") or 0)
        rows.append({
            "id": key[len(SESSION_KEY_PREFIX):][:12],
            "platform": str(payload.get("actor") or "web"),
            "via": str(payload.get("via") or ""),
            "browser": str(payload.get("browser") or ""),
            "os": str(payload.get("os") or ""),
            "started_at": started,
            "last_active_at": max(started, seen.get(key, 0.0)),
            "expires_at": float(payload.get("expires_at") or 0),
            "current": key == mine,
        })
    return sorted(rows, key=lambda r: (not r["current"], -r["last_active_at"], -r["started_at"]))


def session_starts() -> list[dict[str, Any]]:
    """Every live web session: whose (``user_id``, ``actor``: who minted it)
    and when it began. Never a session id or its hash: for the People page,
    which counts each person's sessions and their newest (Spaces S2-10)."""
    return [{"user_id": str(payload.get("user_id") or ""), "actor": str(payload.get("actor") or ""),
             "started_at": float(payload.get("created_at") or 0)} for _key, payload in _live_records()]


def revoke_user_sessions(*, user_id: str = "", username: str = "", keep: str | None = None,
                         actors: tuple[str, ...] = ()) -> int:
    """End every live session of one person but *keep* (the raw cookie value
    of the session asking): after a password change the old one must not
    stay signed in elsewhere. Returns how many were ended."""
    from kazma_core.config_store import get_config_store

    kept = f"{SESSION_KEY_PREFIX}{_hash(str(keep).strip())}" if keep else ""
    ended: list[dict[str, Any]] = []
    for key, payload in _live_records():
        if key == kept or not _belongs_to(payload, user_id=user_id, username=username, actors=actors):
            continue
        _cache_evict(key, revoked=True)
        get_config_store().delete(key)
        ended.append(payload)
    if ended:
        logger.info("[web_sessions] ended %d other session(s) of one user", len(ended))
    _tell_signed_out(ended, kept=bool(kept))
    return len(ended)


def end_account_sessions(account_id: str, *, keep: str | None = None) -> int:
    """End every session of *account_id* but *keep* (a raw cookie value),
    and everything the account holds open: a socket, a stream. The one step
    for what must leave nobody signed in as they were (a second factor taken
    off). Returns how many sessions were ended. Raises what a store that
    cannot answer does. Blocking."""
    try:
        whose = sessions_of_account(account_id)
    except LookupError:  # no such account any more: by the id its sign-ins had
        whose = {"user_id": account_id, "username": "", "actors": ()}
    ended = revoke_user_sessions(**whose, keep=keep)
    from kazma_core.spaces import departures

    # Also with no session left to end: a connection may outlive its record.
    departures.signed_out([account_id], kept=bool(keep))
    return ended


def note_second_factor(session_id: str | None) -> None:
    """The person turned a second factor on in this session, with a code from
    it: the session passed it (``create_session``'s *second_factor*)."""
    if not get_session_payload(session_id):
        return
    from kazma_core.config_store import get_config_store

    key = f"{SESSION_KEY_PREFIX}{_hash(str(session_id).strip())}"

    def _passed(current: Any) -> Any:
        # Ended meanwhile, it stays ended: never written back.
        return {**current, "second_factor": True} if isinstance(current, dict) else current

    kept = get_config_store().atomic_update(key, _passed, category="auth")
    if isinstance(kept, dict):
        _cache_put(key, kept)
    else:
        get_config_store().delete(key)


def sign_in_of(session_id: str | None) -> dict[str, Any] | None:
    """How a live session began: ``key`` (its hash, never the id), ``at``
    (when) and ``actor`` (``login`` for a person's own sign-in), or None for
    a session that is not live."""
    payload = get_session_payload(session_id)
    if not payload:
        return None
    return {"key": _hash(str(session_id).strip()), "at": float(payload.get("created_at") or 0),
            "actor": str(payload.get("actor") or "")}


def _tell_signed_out(ended: list[dict[str, Any]], *, kept: bool) -> None:
    """Tell ``spaces.departures`` whose sessions *ended* were: what those
    sessions hold open -- a socket, a stream -- goes with them (2026-12: the
    records went, and an open socket or stream went on working). *kept*: a
    session of theirs stays. Whose a session is, is :func:`sessions_of_account`'s
    answer, asked for each account. Only once Spaces is enforced: only then
    is a socket or stream watched by its person. Blocking (the identity
    store)."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, spaces_enforced

    if not ended or not spaces_enforced():
        return
    from kazma_core.spaces import departures, identity

    try:
        accounts = [OWNER_ACCOUNT_ID, *identity.read_registry()["accounts"]]
    except identity.IdentityUnavailable:
        logger.warning("[web_sessions] sessions were ended, but whose cannot be read: their open "
                       "connections stay until they close or their person leaves")
        return
    whose: set[str] = set()
    for account in dict.fromkeys(accounts):
        try:
            found = sessions_of_account(account)
        except (LookupError, identity.IdentityUnavailable):
            continue
        if any(_belongs_to(payload, **found) for payload in ended):
            whose.add(account)
    departures.signed_out(whose, kept=kept)


#: How the owner's auto-login sessions came by the peer address alone (the
#: session's ``via``): ended once a second person has an account
#: (:func:`end_peer_trust_sessions`).
PEER_TRUST_VIAS: tuple[str, ...] = ("this_computer", "local_network")


def end_peer_trust_sessions() -> int:
    """End every session the peer address made for nothing -- the auto-login
    on this computer or the local network, and an auto-login session from
    before its ``via`` was kept -- once everyone signs in (Spaces S4-02's
    re-check): a second person got an account, or Spaces was switched on
    with one. Such a session lasted its 14 days from any address after the
    peer trust that made it was gone. A session a browser made with the
    install's secret stays (it holds the key). Returns how many ended."""
    from kazma_core.config_store import get_config_store

    ended: list[dict[str, Any]] = []
    for key, payload in _live_records():
        if str(payload.get("actor") or "") not in OWNER_SESSION_ACTORS:
            continue
        if str(payload.get("via") or "") not in ("", *PEER_TRUST_VIAS):
            continue
        _cache_evict(key, revoked=True)
        get_config_store().delete(key)
        ended.append(payload)
    if ended:
        logger.warning("[web_sessions] ended %d auto-login session(s): everyone signs in now", len(ended))
    # The owner's sign-in with the secret may stand: their sockets connect
    # again with it, and their streams go on.
    _tell_signed_out(ended, kept=True)
    return len(ended)


def end_one_session(session_label_: str, *, user_id: str = "", username: str = "",
                    actors: tuple[str, ...] = ()) -> bool:
    """End one live session of one person, named by the ``id``
    :func:`list_sessions` gives it (the start of its hash): Spaces S4-02's
    list of each person's sessions. False when that person has no such
    session. Never another person's."""
    from kazma_core.config_store import get_config_store

    wanted = str(session_label_ or "").strip().lower()
    if len(wanted) < 8:
        return False
    for key, payload in _live_records():
        if not key[len(SESSION_KEY_PREFIX):].startswith(wanted):
            continue
        if not _belongs_to(payload, user_id=user_id, username=username, actors=actors):
            continue
        _cache_evict(key, revoked=True)
        get_config_store().delete(key)
        logger.info("[web_sessions] ended one session of one user")
        # Their other sessions may stand: their sockets connect again with
        # those, and their streams go on.
        _tell_signed_out([payload], kept=True)
        return True
    return False
