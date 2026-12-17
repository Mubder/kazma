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

Where the install checks Cloudflare's pass (``kazma_ui.member_gate``), a
member's socket and streams also end when the pass they were opened with
runs out (:func:`access_until`): the page connects again, with the pass it
has then, or is refused. Taking someone off Cloudflare's list so ends what
they had open too.

Every other stream that stays open goes through :func:`ends_with_access`,
which ends it at the same moments: the Research and Swarm progress streams
asked who was reading only when they opened, and went on sending that
space's results to a person who had left it or signed out
(``tests/test_streams_end_with_access.py`` holds every stream to it).
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

__all__ = ["access_until", "chat_gone", "ends_with_access", "is_gone", "socket_watched", "stream_watched"]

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


#: Until when (wall clock) the pass of the request being answered is good;
#: 0.0 when none was asked for. A streaming response keeps the value it was
#: opened with, as it keeps its session (``web_sessions.session_lifetime``).
_UNTIL: ContextVar[float] = ContextVar("kazma_access_until", default=0.0)


@contextmanager
def access_until(until: float) -> Iterator[None]:
    """What opens in the block is open until *until* at most (a wall-clock
    time; 0.0: no such end)."""
    token = _UNTIL.set(float(until or 0.0))
    try:
        yield
    finally:
        _UNTIL.reset(token)


@contextmanager
def _at(until: float, loop: asyncio.AbstractEventLoop, fn: Any, *args: Any) -> Iterator[None]:
    """Call *fn* at the wall-clock time *until*, unless the block ends first."""
    timer = loop.call_later(max(0.0, until - time.time()), fn, *args) if until else None
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()


def _install() -> None:
    with _LOCK:
        if _INSTALLED:
            return
        from kazma_core.spaces.departures import on_departure, on_signed_out

        _INSTALLED.append(on_departure(_on_departure))
        _INSTALLED.append(on_signed_out(_on_signed_out))


@contextmanager
def socket_watched(asker: str | None, space: str | None, websocket: Any, *,
                   chat: str = "", until: float = 0.0) -> Iterator[None]:
    """Register *websocket* as *asker*'s in *space* while the block runs;
    *chat* is the chat it shows (a session or thread id), when it shows one;
    *until* when its pass runs out (``space_binding.Binding.until``)."""
    if not asker or not space:
        yield
        return
    _install()
    token = next(_TOKENS)
    loop = asyncio.get_running_loop()
    with _LOCK:
        _SOCKETS[token] = (str(asker), str(space), websocket, loop, str(chat or ""))
    try:
        with _at(until, loop, _close, websocket, "pass_ended", SIGNED_OUT_CODE):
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

    until = _UNTIL.get()
    with watch_session(lambda: _on_loop(loop, signal)) as session_ended:
        # What says the stream is over: its session's end, or its pass's.
        ended = session_ended or (threading.Event() if until else None)

        def run_out() -> None:
            if ended is not None:
                ended.set()
                signal()

        with _at(until, loop, run_out):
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


async def ends_with_access(frames: AsyncGenerator[str, None], *, what: str) -> AsyncGenerator[str, None]:
    """Pass *frames* on until the person reading them may not read them.

    The stream ends at once, with nothing more sent, when its reader leaves
    the space it was opened in, when that sign-in session ends, or when all
    of their sessions do. The reader is the request's own scope and session,
    so this is called from the route's response and not from a task. *what*
    names the stream in the log.
    """
    from kazma_core.background import spawn_background
    from kazma_core.bounded_cancel import cancel_and_wait
    from kazma_core.spaces import departures
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    whose = current_scope() if spaces_enforced() else None
    asker, space = (whose.asker, whose.space_id) if whose is not None else (None, None)
    opened = time.monotonic()
    wake, finished = object(), object()
    queue: asyncio.Queue[Any] = asyncio.Queue()
    one_ahead = asyncio.Semaphore(1)

    async def read() -> None:
        # One task for the whole stream, so the generator keeps one context,
        # and at most one frame waits for a slow reader.
        try:
            async for frame in frames:
                await one_ahead.acquire()
                queue.put_nowait(frame)
        finally:
            await frames.aclose()

    with stream_watched(asker, space, queue, wake) as ended:
        def over() -> bool:
            return bool((ended and ended.is_set()) or departures.departed(asker, space)
                        or departures.signed_out_since(asker, opened))

        if over():
            return
        reader = spawn_background(read(), name=f"stream:{what}", never_completes=True)
        reader.add_done_callback(lambda _task: queue.put_nowait(finished))
        try:
            while True:
                frame = await queue.get()
                if over():
                    logger.info("[spaces] a %s stream ended: its reader left or signed out", what)
                    return
                if frame is finished:
                    reader.result()  # the generator's own failure, as without this
                    return
                if frame is not wake:
                    one_ahead.release()
                    yield frame
        finally:
            await cancel_and_wait(reader, what=f"the {what} stream's reader")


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
