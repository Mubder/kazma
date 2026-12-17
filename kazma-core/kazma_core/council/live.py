"""The bell a council's page listens for: rung after every committed write
to a council (``council.store``), from whatever thread wrote it.

A stream subscribes before it reads, clears its bell, reads the rows with a
higher ``rev``, and waits; a write in between rings it, so no change is
missed. The bell rings only in the process that wrote: a stream reads
again at every heartbeat too, so a write from elsewhere reaches it within
one (``kazma_ui.council_api``).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

__all__ = ["changed", "subscribe"]

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_bells: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}


def changed(council_id: str) -> None:
    """Ring every bell of *council_id*. Safe from any thread."""
    with _lock:
        bells = list(_bells.get(council_id, ()))
    for loop, bell in bells:
        try:
            loop.call_soon_threadsafe(bell.set)
        except RuntimeError:  # the stream's loop has closed: nothing to ring
            continue


@contextmanager
def subscribe(council_id: str) -> Iterator[asyncio.Event]:
    """A bell for *council_id*, rung on every change while held. Call from
    the event loop that waits on it."""
    entry = (asyncio.get_running_loop(), asyncio.Event())
    with _lock:
        _bells.setdefault(council_id, set()).add(entry)
    try:
        yield entry[1]
    finally:
        with _lock:
            held = _bells.get(council_id)
            if held is not None:
                held.discard(entry)
                if not held:
                    _bells.pop(council_id, None)
