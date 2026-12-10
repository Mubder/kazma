"""Per-principal sliding-window rate limiting for expensive API endpoints.

Protects paid LLM / crawl / fan-out endpoints against a single leaked
session cookie or API token looping them unbounded (audit M14).

Behaviour:
- Keyed per principal: session cookie value (hashed) > Authorization
  header (hashed) > client IP.
- Active ONLY when authentication is enabled (KAZMA_SECRET set) and not in
  demo mode — open local/dev instances and the test suite skip it
  entirely; the threat model is a leaked credential on an authenticated
  deployment, which is where unbounded paid API spend actually hurts.
- In-process sliding window (per replica — each replica limits
  independently). ConfigStore key ``api.rate_limit.<bucket>_per_minute``
  overrides the default live; env ``KAZMA_RATE_LIMIT_ENABLED=0`` is a
  global kill switch.
- Once Spaces is enforced (S4-04, ``kazma_core.spaces.fairness``): keyed by
  the PERSON the tenant middleware bound (``kazma_asker``), so a person's
  two browsers and an API token share one window, and every request also
  counts in its SPACE's window (``kazma_space``), which holds
  ``SPACE_WINDOW_FACTOR`` people's worth: a shared space's members together
  cannot take more than that of a bucket, and one space never crowds out the
  paid endpoints another uses. Both windows admit the request, or neither
  counts it.
- Before sign-in (2026-12): a route open to anyone keys by the client
  address alone (``per_address=True``; a gate reads every open route of the
  built app), never by a cookie the caller sends. An address is grouped by
  :func:`address_key` (an IPv6 one by its /64), the one rule the login
  throttle uses too. The windows of people and spaces live in their own map,
  which callers before sign-in cannot reach: an anonymous flood of 10,000
  keys used to evict every person's window, and a member could lift their
  own limit on paid calls that way.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Any

from fastapi import HTTPException, Request, status

__all__ = ["address_key", "clear", "rate_limit"]

_WINDOW_SECONDS = 60.0
# Bound the tracking dict (one deque per bucket+caller). Evicted
# least-recently-touched first (audit F-13): this used to `.clear()` the whole
# map at the cap, so anyone able to mint 10k distinct keys could reset every
# other principal's window — including their own.
_MAX_TRACKED_KEYS = 10_000

#: Callers known by an address or a credential's hash: keys a caller can
#: mint, so least-recently-touched go first at :data:`_MAX_TRACKED_KEYS`.
_windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
#: The windows of people and spaces (``person:<id>`` / ``space:<id>``): only
#: ids the tenant middleware bound from a signed-in caller, so bounded by the
#: people and spaces that exist. A live one is never evicted (2026-12); past
#: :data:`_MAX_TRACKED_KEYS` only windows with nothing in the last minute go.
_people_windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
_lock = threading.Lock()


def clear() -> None:
    """Forget every window (both maps). For tests and a restart of the
    limiter; nothing in the product calls it on a request."""
    with _lock:
        _windows.clear()
        _people_windows.clear()


def address_key(address: str) -> str:
    """The key one client's requests are counted under: its IPv4 address,
    or the /64 network of an IPv6 one (2026-11-15; shared by the rate limits
    and the login throttle since 2026-12).

    One subscriber is handed a whole /64, so keyed by the full address every
    request from one network could come from an address of its own and none
    reached a limit. An IPv4-mapped IPv6 address counts as its IPv4
    address; anything that is not an address is its own key.
    """
    import ipaddress

    text = str(address or "").strip()
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return text or "unknown"
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _enabled() -> bool:
    if os.environ.get("KAZMA_RATE_LIMIT_ENABLED", "").lower() in ("0", "false", "no"):
        return False
    from kazma_core.security.boot_guard import env_flag

    if env_flag("KAZMA_DEMO_MODE"):
        return False
    try:
        from kazma_ui.auth import get_kazma_secret

        return bool(get_kazma_secret())
    except Exception:
        return False


def _per_minute(bucket: str, default: int) -> int:
    try:
        from kazma_core.config_store import get_config_store

        v = get_config_store().get(f"api.rate_limit.{bucket}_per_minute")
        if isinstance(v, (int, float)) and int(v) > 0:
            return int(v)
    except Exception:
        pass
    return default


def _principal(request: Request) -> str:
    """Stable identity for one caller.

    Cookie/token identity is combined with the client address rather than used
    alone (audit F-13): keying on the raw cookie string let a caller claim a
    fresh bucket per request just by varying the value. Pairing it with the
    address caps how far that gets them, and the address is proxy-aware (audit
    F-01/F-12) so a reverse proxy no longer collapses every caller into one
    shared bucket.

    Deliberately does NOT validate the session here — this runs as a FastAPI
    dependency on the event loop, and a ConfigStore lookup per request would
    reintroduce the blocking-I/O problem fixed in F-06. Bucket *isolation* is
    what matters here, not authenticity; the auth middleware has already
    decided whether the caller may reach the endpoint at all.
    """
    addr = _address(request)[len("ip:"):]

    try:
        from kazma_ui.auth import SECRET_COOKIE, SESSION_COOKIE

        cookies = (SESSION_COOKIE, SECRET_COOKIE)
    except Exception:
        cookies = ("kazma-session", "kazma-secret")
    for name in cookies:
        v = request.cookies.get(name)
        if v:
            return f"cookie:{hashlib.sha256(v.encode()).hexdigest()[:16]}@{addr}"
    authz = request.headers.get("authorization")
    if authz:
        return f"token:{hashlib.sha256(authz.encode()).hexdigest()[:16]}@{addr}"
    return "ip:" + addr


def _allow(key: tuple[str, str], limit: int) -> tuple[bool, float]:
    allowed, retry_after, _full = _allow_all([(key, limit)])
    return allowed, retry_after


def _is_people_key(key: tuple[str, str]) -> bool:
    return key[1].startswith(("person:", "space:"))


def _window(key: tuple[str, str], now: float) -> deque[float]:
    """*key*'s window, pruned to the last minute (under ``_lock``). A person's
    or a space's is in its own map (:data:`_people_windows`)."""
    table = _people_windows if _is_people_key(key) else _windows
    win = table.get(key)
    if win is None:
        win = table[key] = deque()
    table.move_to_end(key)  # most-recently touched last
    while win and now - win[0] >= _WINDOW_SECONDS:
        win.popleft()
    if len(table) > _MAX_TRACKED_KEYS:
        if table is _people_windows:
            _drop_idle_people(now, keep=key)
        else:
            # Evict the least-recently-touched callers only (audit F-13).
            while len(_windows) > _MAX_TRACKED_KEYS:
                stale_key, _ = _windows.popitem(last=False)
                if stale_key == key:  # pathological cap of 0/1; keep our own
                    _windows[key] = win
                    break
    return win


def _drop_idle_people(now: float, *, keep: tuple[str, str]) -> None:
    """Past the cap, the people and spaces with nothing counted in the last
    minute go (oldest touched first). A live window is never dropped: the map
    holds only ids of people and spaces that exist (under ``_lock``)."""
    for key in list(_people_windows):
        if len(_people_windows) <= _MAX_TRACKED_KEYS:
            return
        win = _people_windows[key]
        if key != keep and not any(now - t < _WINDOW_SECONDS for t in win):
            del _people_windows[key]


def _allow_all(pairs: list[tuple[tuple[str, str], int]]) -> tuple[bool, float, tuple[str, str] | None]:
    """Every ``(key, limit)`` window admits one more request, and each counts
    it; or none does: ``(False, the wait until it admits one, the full
    window's key)``."""
    now = time.monotonic()
    with _lock:
        wins: list[deque[float]] = []
        for key, limit in pairs:
            # Defensive: a limit <= 0 would IndexError on win[0] below (latent,
            # found while hardening tests — _per_minute rejects <1).
            if limit <= 0:
                continue
            win = _window(key, now)
            if len(win) >= limit:
                return False, max(0.0, _WINDOW_SECONDS - (now - win[0])), key
            wins.append(win)
        for win in wins:
            win.append(now)
        return True, 0.0, None


def _person_and_space(request: Request) -> tuple[str, str]:
    """``(person, space)`` the tenant middleware bound for this request, once
    Spaces is enforced (S4-04); ``("", "")`` otherwise. In memory."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return "", ""
    return str(request.scope.get("kazma_asker") or ""), str(request.scope.get("kazma_space") or "")


def _address(request: Request) -> str:
    """The proxy-aware client address alone, grouped by :func:`address_key`,
    for a route with no caller identity to key by: a varied cookie would
    otherwise buy a fresh bucket."""
    try:
        from kazma_ui.auth import client_address

        address = client_address(request) or "unknown"
    except Exception:
        address = request.client.host if request.client else "unknown"
    return "ip:" + address_key(address)


def rate_limit(bucket: str, default_per_minute: int, *, per_address: bool = False) -> Any:
    """FastAPI dependency factory — 429 with Retry-After when exhausted.

    ``per_address`` keys the window by the client address only: for a route
    reached before sign-in, where a cookie is whatever the caller sends.
    Every route open before sign-in must set it
    (``tests/test_open_routes_rate_limit_per_address.py`` reads the built app).
    """

    async def _check(request: Request) -> None:
        # The secret's lookup is a settings read when none is cached (open
        # mode): off the loop too (audit 2026-10-26 AUD-111).
        if not await asyncio.to_thread(_enabled):
            return
        marker = (bucket, default_per_minute)
        checked = getattr(request.state, "_kazma_rate_limit_checks", None)
        if checked is not None and marker in checked:
            return
        # A settings read: off the loop (AUD-007; the docstring of _principal
        # says why a store lookup here must not block).
        limit = await asyncio.to_thread(_per_minute, bucket, default_per_minute)
        person, space = ("", "") if per_address else _person_and_space(request)
        if person:
            # A person's window, wherever they sign in from, and their space's
            # (Spaces S4-04): both admit it, or neither counts it.
            from kazma_core.spaces.fairness import SPACE_WINDOW_FACTOR

            pairs = [((bucket, f"person:{person}"), limit)]
            if space:
                pairs.append(((bucket, f"space:{space}"), limit * SPACE_WINDOW_FACTOR))
            allowed, retry_after, full = _allow_all(pairs)
            if not allowed and full is not None and full[1].startswith("space:"):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(f"This space reached its rate limit for {bucket} "
                            f"({limit * SPACE_WINDOW_FACTOR}/min, its people together). Please retry shortly."),
                    headers={"Retry-After": str(max(1, int(retry_after) + 1))},
                )
        else:
            caller = _address(request) if per_address else _principal(request)
            allowed, retry_after = _allow((bucket, caller), limit)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit reached for {bucket} ({limit}/min). "
                    "Please retry shortly."
                ),
                headers={"Retry-After": str(max(1, int(retry_after) + 1))},
            )
        if checked is None:
            checked = request.state._kazma_rate_limit_checks = set()
        checked.add(marker)

    setattr(_check, "_kazma_rate_limit", True)
    setattr(_check, "_kazma_rate_limit_per_address", per_address)
    return _check
