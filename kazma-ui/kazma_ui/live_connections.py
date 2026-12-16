"""A person's sockets and streams in a space, closed when they leave it (the
S2-12 review, finding 7).

Each WebSocket a space binding opened (chat, voice, the dashboard feed) and
each attached chat stream is registered here for the life of the
connection, under its person and space. When the identity store writes a
departure (``kazma_core.spaces.departures``), that person's sockets in that
space are closed (4403, ``not_a_member``) and their streams woken, which
end once they see the departure. Their next request is refused by the
membership check every request passes.

A person whose sign-in sessions end (``departures.signed_out``, 2026-12) has
every socket closed (4401, ``signed_out``), in every space: a page whose
session still stands connects again, one whose session ended is refused at
the handshake. Their streams end too, unless a session of theirs was kept
(the page that changed the password).

A chat that is deleted, or moved into another space (Spaces S2-12; a deleted
chat in the space it left), has every socket and stream of it closed or ended
(:func:`chat_gone`, told ``deleted`` or ``moved``): the page does not connect
to it again, and says so at its next message.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

__all__ = ["chat_gone", "is_gone", "socket_watched", "stream_watched"]

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_SOCKETS: dict[int, tuple[str, str, Any, asyncio.AbstractEventLoop, str]] = {}
_STREAMS: dict[int, tuple[str, str, Any, Any, asyncio.AbstractEventLoop, str]] = {}
_TOKENS = itertools.count(1)
_INSTALLED: list[Any] = []

#: The close code a socket gets when its person left the space.
CLOSE_CODE = 4403
#: The close code a socket gets when its person's sessions were ended.
SIGNED_OUT_CODE = 4401


def _install() -> None:
    with _LOCK:
        if _INSTALLED:
            return
        from kazma_core.spaces.departures import on_departure, on_signed_out

        _INSTALLED.append(on_departure(_on_departure))
        _INSTALLED.append(on_signed_out(_on_signed_out))


@contextmanager
def socket_watched(asker: str | None, space: str | None, websocket: Any, *,
                   chat: str = "") -> Iterator[None]:
    """Register *websocket* as *asker*'s in *space* while the block runs;
    *chat* is the chat it shows (a session or thread id), when it shows one."""
    if not asker or not space:
        yield
        return
    _install()
    token = next(_TOKENS)
    with _LOCK:
        _SOCKETS[token] = (str(asker), str(space), websocket, asyncio.get_running_loop(), str(chat or ""))
    try:
        yield
    finally:
        with _LOCK:
            _SOCKETS.pop(token, None)


@contextmanager
def stream_watched(asker: str | None, space: str | None, queue: Any, wake: Any, *,
                   chat: str = "") -> Iterator[threading.Event | None]:
    """Watch this session even if Spaces is off. A full queue already wakes the reader."""
    from kazma_core.security.web_sessions import watch_session

    loop = asyncio.get_running_loop()

    def signal() -> None:
        if not queue.full():
            queue.put_nowait(wake)

    with watch_session(lambda: _on_loop(loop, signal)) as ended:
        if not asker or not space:
            yield ended
            return
        _install()
        token = next(_TOKENS)
        with _LOCK:
            _STREAMS[token] = (str(asker), str(space), queue, wake, loop, str(chat or ""))
        try:
            yield ended
        finally:
            with _LOCK:
                _STREAMS.pop(token, None)


def _on_departure(account: str, space: str) -> None:
    """Close *account*'s sockets in *space* and wake their streams; called
    in the thread that wrote the change."""
    with _LOCK:
        sockets = [(ws, loop) for a, s, ws, loop, _c in _SOCKETS.values() if (a, s) == (account, space)]
        streams = [(q, wake, loop) for a, s, q, wake, loop, _c in _STREAMS.values() if (a, s) == (account, space)]
    for websocket, loop in sockets:
        _on_loop(loop, _close, websocket)
    for queue, wake, loop in streams:
        _on_loop(loop, queue.put_nowait, wake)
    if sockets or streams:
        logger.info("[spaces] %s left %s: %d socket(s) closed, %d stream(s) ended",
                    account, space, len(sockets), len(streams))


def _on_signed_out(account: str, kept: bool) -> None:
    """Close *account*'s sockets in every space and, unless a session of
    theirs was *kept*, wake their streams (which end once they see it,
    ``departures.signed_out_since``); called in the thread that ended the
    sessions."""
    with _LOCK:
        sockets = [(ws, loop) for a, _s, ws, loop, _c in _SOCKETS.values() if a == account]
        streams = [] if kept else [(q, wake, loop) for a, _s, q, wake, loop, _c in _STREAMS.values()
                                   if a == account]
    for websocket, loop in sockets:
        _on_loop(loop, _close, websocket, "signed_out", SIGNED_OUT_CODE)
    for queue, wake, loop in streams:
        _on_loop(loop, queue.put_nowait, wake)
    if sockets or streams:
        logger.info("[spaces] the sessions of %s ended: %d socket(s) closed, %d stream(s) ended",
                    account, len(sockets), len(streams))


def is_gone(thread_id: str) -> bool:
    """Whether the chat of *thread_id* was deleted, or moved away."""
    from kazma_core.spaces.threads import thread_ended

    return thread_ended(thread_id)


def chat_gone(*, session_id: str, thread_id: str, space: str, reason: str = "moved") -> int:
    """The chat left *space* (*reason*: ``moved`` to another, or ``deleted``):
    close its sockets there and wake its streams, which end once they see it
    (:func:`is_gone`). Returns how many. Called from any thread."""
    chats = {str(c) for c in (session_id, thread_id) if c}
    with _LOCK:
        sockets = [(ws, loop) for _a, s, ws, loop, c in _SOCKETS.values() if c in chats and s == space]
        streams = [(q, wake, loop) for _a, s, q, wake, loop, c in _STREAMS.values() if c in chats and s == space]
    for websocket, loop in sockets:
        _on_loop(loop, _close, websocket, reason)
    for queue, wake, loop in streams:
        _on_loop(loop, queue.put_nowait, wake)
    if sockets or streams:
        logger.info("[spaces] a chat left %s (%s): %d socket(s) closed, %d stream(s) ended",
                    space, reason, len(sockets), len(streams))
    return len(sockets) + len(streams)


def _on_loop(loop: asyncio.AbstractEventLoop, fn: Any, *args: Any) -> None:
    try:
        loop.call_soon_threadsafe(fn, *args)
    except RuntimeError:  # the loop is closed: the connection went with it
        pass


def _close(websocket: Any, reason: str = "not_a_member", code: int = CLOSE_CODE) -> None:
    from kazma_core.background import spawn_background

    async def close() -> None:
        try:
            await websocket.close(code=code, reason=reason)
        except (RuntimeError, OSError):  # already closed
            pass

    spawn_background(close(), name="spaces:close-departed-socket")
