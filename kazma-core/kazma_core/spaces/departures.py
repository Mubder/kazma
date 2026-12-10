"""Who has just left a space, for what is still open on their behalf (the
S2-12 review, finding 7).

Membership is checked on every request (S1-06), but a WebSocket stays open
and a stream keeps sending after its person left the space. The identity
store, the one writer of memberships, tells this module every change it
writes (:func:`note`), over the pairs that may act
(``identity._acts_in``): a pair that went -- the person left, was taken
out, disabled or deleted, or the space was closed for erasing -- is a
departure, one that came back clears it (2026-12: a disable changed no
membership, so nothing heard of it). The web app listens
(``kazma_ui.live_connections``) and closes that person's sockets and
streams in that space; a stream asks :func:`departed` each time it wakes.
``spaces.departure_ends`` listens on the server's loop and ends what the
person still runs there.

A person whose sign-in sessions were ended (``web_sessions``: the admin
ended them, reset their password; they changed it, or signed out
everywhere) is told here too (:func:`signed_out`, 2026-12: the sessions'
records went, and a socket or stream they had opened went on working). The
web app closes that person's sockets in every space -- a page whose session
still stands connects again -- and ends their streams when no session of
theirs was kept (:func:`signed_out_since`).

In this process only, and in memory: a restart closes every connection
anyway, and every new request is checked against the store.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable

__all__ = ["departed", "note", "on_departure", "on_signed_out", "signed_out", "signed_out_since"]

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_DEPARTED: set[tuple[str, str]] = set()
_LISTENERS: list[Callable[[str, str], None]] = []
#: account -> when its streams were last ended with its sessions (monotonic).
_SIGNED_OUT: dict[str, float] = {}
#: Who hears of a sign-out: ``listener(account, kept)``.
_SIGN_OUT_LISTENERS: list[Callable[[str, bool], None]] = []
#: Departures kept at most (a leave is rare; a store of every one is not needed).
_MAX = 10_000


def note(before: Iterable[tuple[str, str]], after: Iterable[tuple[str, str]]) -> None:
    """The memberships ``(account, space)`` before and after a change the
    identity store wrote. Tells every listener of each departure."""
    before_set, after_set = set(before), set(after)
    gone = before_set - after_set
    back = after_set - before_set
    with _LOCK:
        _DEPARTED.difference_update(back)
        if gone:
            if len(_DEPARTED) + len(gone) > _MAX:
                _DEPARTED.clear()
            _DEPARTED.update(gone)
        listeners = list(_LISTENERS)
    for account, space in sorted(gone):
        for listener in listeners:
            try:
                listener(account, space)
            except (RuntimeError, OSError, ValueError):  # a listener's fault never undoes the change
                logger.warning("[spaces] a departure listener failed for %s in %s", account, space,
                               exc_info=True)


def departed(account: str | None, space: str | None) -> bool:
    """Whether *account* left *space* since this process started (and has
    not come back). No I/O."""
    if not account or not space:
        return False
    with _LOCK:
        return (str(account), str(space)) in _DEPARTED


def on_departure(listener: Callable[[str, str], None]) -> Callable[[], None]:
    """Call *listener(account, space)* for every departure from now on, in
    the thread that wrote the change. Returns what stops it."""
    with _LOCK:
        _LISTENERS.append(listener)

    def stop() -> None:
        with _LOCK:
            if listener in _LISTENERS:
                _LISTENERS.remove(listener)

    return stop


def signed_out(accounts: Iterable[str], *, kept: bool = False) -> None:
    """Sessions of each of *accounts* were ended. *kept*: a session of theirs
    stays (the page that asked): their sockets are still closed, and connect
    again with it, but their streams go on. Tells every listener, in the
    caller's thread. No I/O."""
    named = sorted({str(a) for a in accounts if a})
    if not named:
        return
    now = time.monotonic()
    with _LOCK:
        if not kept:
            if len(_SIGNED_OUT) + len(named) > _MAX:
                _SIGNED_OUT.clear()
            _SIGNED_OUT.update(dict.fromkeys(named, now))
        listeners = list(_SIGN_OUT_LISTENERS)
    for account in named:
        for listener in listeners:
            try:
                listener(account, kept)
            except (RuntimeError, OSError, ValueError):  # a listener's fault never undoes the sign-out
                logger.warning("[spaces] a sign-out listener failed for %s", account, exc_info=True)


def signed_out_since(account: str | None, since: float) -> bool:
    """Whether every session of *account* was ended at or after *since*
    (``time.monotonic()``): a stream opened before it ends. No I/O."""
    if not account:
        return False
    with _LOCK:
        at = _SIGNED_OUT.get(str(account))
    return at is not None and at >= since


def on_signed_out(listener: Callable[[str, bool], None]) -> Callable[[], None]:
    """Call *listener(account, kept)* for every sign-out from now on
    (:func:`signed_out`). Returns what stops it."""
    with _LOCK:
        _SIGN_OUT_LISTENERS.append(listener)

    def stop() -> None:
        with _LOCK:
            if listener in _SIGN_OUT_LISTENERS:
                _SIGN_OUT_LISTENERS.remove(listener)

    return stop
