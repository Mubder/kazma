"""SSE streaming endpoint for swarm task progress.

Provides GET /api/swarm/tasks/{id}/stream which emits Server-Sent Events as a
task progresses through its lifecycle.  The event bus collects per-task event
history so late subscribers receive catch-up events on reconnect.

Event contract:
  event: task_started    data: {"task_id": "...", "workers": [...]}
  event: worker_started  data: {"worker": "...", "step": N}
  event: worker_progress data: {"worker": "...", "tokens": N}
  event: worker_completed data: {"worker": "...", "status": "...", "output_preview": "..."}
  event: checkpoint      data: {"step": N, "needs_approval": true, "output_preview": "..."}
  event: handoff         data: {"from": "...", "to": "..."}
  event: task_completed  data: {"task_id": "...", "result": {...}}

Every event carries an ``id:`` -- the task's own sequence number -- and a
reconnect with ``Last-Event-ID`` (or ``?last_event_id=``) gets only what it
missed; a quiet stream sends a ``: keepalive`` comment at least every 15 s;
a stream lives at most 30 minutes (the client reconnects from its last id);
and open streams are capped per client and in total (Swarm audit SW-S09:
every reconnect replayed the whole history, nothing kept a quiet stream
alive through a proxy, and nothing bounded them).

A finished task's stream always ENDS with ``task_completed`` (2026-10-02).
The page's client reconnects whenever a stream closes, and the bus's history
is in memory: after a restart, or once the bus has cleaned up a finished
task, a stream that only replayed history closed with nothing in it, and the
card kept its timer running through ten reconnects. When the stream ends
without its terminal event it is rebuilt from the stored task
(:func:`_final_event`).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from kazma_core.swarm.engine import get_swarm_engine
from kazma_core.swarm.task import TaskResult, is_terminal

logger = logging.getLogger(__name__)

__all__ = ["SSEEventBus", "create_sse_router", "wire_engine_events"]


# ══════════════════════════════════════════════════════════════════════════
# SSE frame helper (imported from shared utility)
# ══════════════════════════════════════════════════════════════════════════

from kazma_ui.sse_utils import sse_frame as _sse_frame


# ══════════════════════════════════════════════════════════════════════════
# SSE Event Bus — per-task event pub/sub with history
# ══════════════════════════════════════════════════════════════════════════

#: A quiet stream sends a keepalive comment this often (proxies cut idle ones).
HEARTBEAT_S = 15.0
#: A stream ends after this long; the client reconnects from its last id.
MAX_STREAM_S = 1800.0
#: Open streams per client (proxy-aware address) and in total.
MAX_STREAMS_PER_CLIENT = 16
MAX_STREAMS_TOTAL = 128
_open_streams: dict[str, int] = {}

#: The events that end a task's stream.
_TERMINAL_EVENTS = frozenset({"task_completed", "task_failed"})


class SSEEventBus:
    """Per-task event pub/sub bus with history for catch-up replays.

    The bus stores emitted events in a per-task history list so that late
    subscribers (reconnecting clients) can replay missed events. History
    for terminal tasks is pruned periodically to avoid unbounded growth.
    """

    def __init__(self, max_history_per_task: int = 1000) -> None:
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._max_history_per_task = max_history_per_task
        self._last_cleanup_time = 0.0
        self._last_update_time: dict[str, float] = {}
        #: Per-task sequence numbers: an event's ``id:`` (never reused).
        self._seq: dict[str, int] = {}
        # No lock needed: all methods are sync and run in asyncio's
        # single-threaded event loop, so there are no interleaving points.

    def emit(self, task_id: str, event: str, data: dict[str, Any]) -> None:
        """Emit an event for a task.

        Stores the event in history and delivers it to all active
        subscribers for the given task_id.
        """
        seq = self._seq.get(task_id, 0) + 1
        self._seq[task_id] = seq
        entry: dict[str, Any] = {"event": event, "data": data, "id": seq}
        self._last_update_time[task_id] = time.time()

        # Store in history with bounded size to avoid memory growth.
        if task_id not in self._history:
            self._history[task_id] = []
        history = self._history[task_id]
        history.append(entry)
        if len(history) > self._max_history_per_task:
            self._history[task_id] = history[-self._max_history_per_task :]

        # Deliver to active subscribers.
        for queue in self._subscribers.get(task_id, []):
            try:
                queue.put_nowait(entry)
            except asyncio.QueueFull:
                logger.warning(
                    "[SSE] subscriber queue full for task '%s', dropping event '%s'",
                    task_id,
                    event,
                )

        # Periodic cleanup of old terminal history (roughly every 60s).
        try:
            loop = asyncio.get_running_loop()
            if loop.is_running():
                now = loop.time()
                if now - self._last_cleanup_time > 60:
                    self._cleanup_terminal_history()
                    self._last_cleanup_time = now
        except RuntimeError as exc:
            logger.debug("SSE event loop cleanup skipped: %s", exc)

    def _cleanup_terminal_history(self) -> None:
        """Remove history for terminal tasks that have no subscribers, or older than TTL."""
        terminal_events = _TERMINAL_EVENTS
        tasks_to_remove: list[str] = []
        now = time.time()
        ttl_seconds = 3600.0  # 1 hour TTL limit to prevent unbounded memory growth

        for task_id, history in list(self._history.items()):
            # Unconditional TTL check
            last_update = self._last_update_time.get(task_id, 0.0)
            if last_update > 0.0 and (now - last_update > ttl_seconds):
                tasks_to_remove.append(task_id)
                continue

            # Existing subscribers guard
            if self._subscribers.get(task_id):
                continue

            if not history:
                tasks_to_remove.append(task_id)
                continue

            last_event = history[-1].get("event")
            if last_event in terminal_events:
                tasks_to_remove.append(task_id)

        for task_id in tasks_to_remove:
            self._history.pop(task_id, None)
            self._last_update_time.pop(task_id, None)
            self._seq.pop(task_id, None)

    def subscribe(self, task_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Subscribe to live events for a task.

        Returns an asyncio.Queue that receives event dicts as they are
        emitted.  Use ``get_history`` to replay past events first.
        """
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        if task_id not in self._subscribers:
            self._subscribers[task_id] = []
        self._subscribers[task_id].append(queue)
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove a subscriber queue."""
        subs = self._subscribers.get(task_id, [])
        if queue in subs:
            subs.remove(queue)
        if not subs:
            self._subscribers.pop(task_id, None)

    def get_history(self, task_id: str) -> list[dict[str, Any]]:
        """Return historical events for a task (for catch-up replays)."""
        return list(self._history.get(task_id, []))


# ══════════════════════════════════════════════════════════════════════════
# SSE streaming endpoint
# ══════════════════════════════════════════════════════════════════════════


def create_sse_router(*, event_bus: SSEEventBus | None = None) -> APIRouter:
    """Create the SSE streaming router.

    Args:
        event_bus: The SSEEventBus instance.  Created internally if not
            provided.

    Returns:
        APIRouter with GET /api/swarm/tasks/{id}/stream registered.
    """
    bus = event_bus or SSEEventBus()
    from kazma_ui.swarm_panel.route_roles import RoleCheckedRoute

    router = APIRouter(tags=["swarm-sse"], route_class=RoleCheckedRoute)

    @router.get("/api/swarm/tasks/{task_id}/stream")
    async def stream_task_events(task_id: str, request: Request) -> StreamingResponse:
        """Stream SSE events for a swarm task.

        For terminal tasks (completed/failed/timeout), replays the full
        event history and closes the stream.  For active tasks, replays
        history then streams live events until a terminal event arrives.
        """
        engine = get_swarm_engine()
        if engine is None:
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {"status": "error", "message": "Swarm engine not available"},
                status_code=404,
            )  # type: ignore[return-value]

        task = await _current_task(engine, task_id)
        from kazma_core.swarm.single_operator import task_of_this_space

        if task is None or not task_of_this_space(task):  # another space's: as an unknown one (S1-15)
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {"status": "error", "message": f"Task '{task_id}' not found"},
                status_code=404,
            )  # type: ignore[return-value]

        from fastapi.responses import JSONResponse

        from kazma_ui.auth import client_address

        client = client_address(request)
        if (_open_streams.get(client, 0) >= MAX_STREAMS_PER_CLIENT
                or sum(_open_streams.values()) >= MAX_STREAMS_TOTAL):
            return JSONResponse(  # type: ignore[return-value]
                {"status": "error", "code": "too_many_streams",
                 "message": "Too many open task streams; close a Swarm tab and try again."},
                status_code=429,
                headers={"Retry-After": "15"},
            )
        raw_last = request.headers.get("last-event-id") or request.query_params.get("last_event_id") or ""
        last_event_id = int(raw_last) if raw_last.strip().isdigit() else None

        async def _counted() -> AsyncGenerator[str, None]:
            _open_streams[client] = _open_streams.get(client, 0) + 1
            try:
                async for frame in _stream_events(task_id, bus, task, last_event_id=last_event_id):
                    yield frame
            finally:
                left = _open_streams.get(client, 1) - 1
                if left > 0:
                    _open_streams[client] = left
                else:
                    _open_streams.pop(client, None)

        from kazma_ui.live_connections import ends_with_access

        return StreamingResponse(
            ends_with_access(_counted(), what="swarm"),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    return router


async def _current_task(engine: Any, task_id: str) -> Any | None:
    """The task as stored (a database read: in a thread), else in memory."""
    task = None
    store = getattr(engine, "task_store", None)
    if store is not None:
        task = await asyncio.to_thread(store.get_task, task_id)
    if task is None:
        task = engine.get_task(task_id)
    return task


def _final_event(task_id: str, task: Any) -> dict[str, Any] | None:
    """The ``task_completed`` event of a finished task, rebuilt from the task.

    The engine sends ``{"task_id", "result": TaskResult.to_dict()}`` when a
    task ends, and the store keeps that result. A task with none (an older
    row) gets its status, ``success`` for a completed one -- the word the
    engine's results use.
    """
    result = getattr(task, "result", None)
    if isinstance(result, TaskResult):
        return {"event": "task_completed", "data": {"task_id": task_id, "result": result.to_dict()}}
    status = getattr(task, "status", "")
    status = str(getattr(status, "value", status) or "")
    return {
        "event": "task_completed",
        "data": {
            "task_id": task_id,
            "result": {"task_id": task_id, "status": "success" if status == "completed" else status},
        },
    }


async def _stream_events(
    task_id: str,
    bus: SSEEventBus,
    task: Any,
    *,
    last_event_id: int | None = None,
    heartbeat_s: float = HEARTBEAT_S,
    max_stream_s: float = MAX_STREAM_S,
) -> AsyncGenerator[str, None]:
    """Generate SSE frames for a task.

    Replays the history after *last_event_id* (all of it on a first
    connect), then streams live events for an active task until its
    terminal event. A quiet stream sends ``: keepalive`` every
    *heartbeat_s*; a stream ends after *max_stream_s* (the client resumes
    from its last id). A stream never ends for a finished task without its
    terminal event (module docstring).
    """
    sent_terminal = False
    started = time.monotonic()
    last_sent = started

    def _frame(entry: dict[str, Any]) -> str:
        return _sse_frame(entry["event"], entry["data"], id=entry.get("id"))

    def _closing(finished: Any) -> list[str]:
        final = None if sent_terminal else _final_event(task_id, finished)
        return [_sse_frame(final["event"], final["data"])] if final else []

    # Subscribe FIRST to avoid missing events between history replay
    # and live subscription.
    queue = bus.subscribe(task_id)
    try:
        # Replay what the client has not seen (catch-up for reconnects).
        for entry in bus.get_history(task_id):
            if last_event_id is not None and int(entry.get("id") or 0) <= last_event_id:
                sent_terminal = sent_terminal or entry["event"] in _TERMINAL_EVENTS
                continue
            sent_terminal = sent_terminal or entry["event"] in _TERMINAL_EVENTS
            yield _frame(entry)
            last_sent = time.monotonic()

        if is_terminal(getattr(task, "status", None)):
            for frame in _closing(task):
                yield frame
            return

        # Stream live events until task_completed, disconnect or lifetime.
        while True:
            if time.monotonic() - started >= max_stream_s:
                return  # the client reconnects with its last id
            try:
                entry = await asyncio.wait_for(queue.get(), timeout=1.0)
            except TimeoutError:
                # No event in the last second -- check if task has become
                # terminal (events already delivered via the queue). Once a
                # second per open stream: the store read is in a thread.
                engine = get_swarm_engine()
                current = await _current_task(engine, task_id) if engine is not None else None
                if current is not None and is_terminal(getattr(current, "status", None)):
                    # Drain any remaining events from the queue.
                    while not queue.empty():
                        remaining = queue.get_nowait()
                        sent_terminal = sent_terminal or remaining["event"] in _TERMINAL_EVENTS
                        yield _frame(remaining)
                    for frame in _closing(current):
                        yield frame
                    return
                if time.monotonic() - last_sent >= heartbeat_s:
                    yield ": keepalive\n\n"
                    last_sent = time.monotonic()
                continue
            # A cancel goes on to the response (the finally unsubscribes):
            # returning turned it into a normal end (SonarCloud review).

            if last_event_id is not None and int(entry.get("id") or 0) <= last_event_id:
                continue  # already delivered before the reconnect
            yield _frame(entry)
            last_sent = time.monotonic()

            # Close the stream after any terminal event.
            if entry["event"] in _TERMINAL_EVENTS:
                return
    finally:
        bus.unsubscribe(task_id, queue)


# ══════════════════════════════════════════════════════════════════════════
# Engine integration — wire event emission into SwarmEngine
# ══════════════════════════════════════════════════════════════════════════


def wire_engine_events(engine: Any, bus: SSEEventBus) -> None:
    """Wire a SwarmEngine to emit SSE events via the provided bus.

    Uses the engine's public set_sse_bus API (no more monkey-patching of
    private methods like _finalize_task or _dispatch_worker).

    Safe to call multiple times; subsequent calls are no-ops if already
    wired with the same bus.
    """
    if getattr(engine, "_sse_wired", False) and getattr(engine, "_sse_bus", None) is bus:
        return

    if hasattr(engine, "set_sse_bus"):
        engine.set_sse_bus(bus)
    else:
        # Fallback for older engines (should not happen after refactor)
        engine._sse_bus = bus

    engine._sse_wired = True
    engine._sse_bus = bus  # keep for compatibility checks
