"""Turn Delivery V2 — per-thread event journal + multi-socket broker.

The delivery half of ``docs/plans/TURN_DELIVERY_V2_CURSOR_RESUME_PLAN.md``.

Every chat turn event (token, tool, status, approval, terminal) from BOTH
transports (WS ``ws_chat.py`` / SSE ``sse_chat.py``) flows through exactly
one choke point — :meth:`TurnBroker.emit` — which:

1. Appends the frame to a bounded per-thread :class:`TurnJournal`, assigning
   a **monotonic per-thread sequence number** (``seq``) stamped on the frame.
2. Fans the stamped frame out to every socket bound to that thread and to
   every live subscriber queue. A dead/slow recipient is skipped — fan-out
   never raises for one bad socket and never blocks the emitting turn.

Reconnecting clients present their cursor (``last_seq``); the server replays
journal entries strictly after it. This is the Discord-gateway /
SSE-``Last-Event-ID`` pattern already proven in-repo by the swarm SSE bus
(``swarm_sse.SSEEventBus``). Correctness never depends on replay depth: when
a cursor predates retention, callers get ``gap=True`` and fall back to an
unconditional snapshot resync (status + messages) on the client.

Design invariants:

- **seq is canonical order.** Assigned under a lock at append; replay returns
  frames byte-identical to what was broadcast live.
- **Multi-slot sockets.** N tabs may bind the same thread concurrently
  (fixes the single-slot ``bind_live_socket`` silent-loser defect).
- **Process-local memory only.** The journal bridges a disconnected *user*,
  not a server restart; durable truth remains SessionStore + checkpointer.
  Bounded by per-thread cap, thread TTL, and a global thread ceiling.
- **One loop ordering.** Production runs a single event loop; per-thread
  asyncio locks serialize emit so live frames reach sockets in seq order.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
import uuid
from collections import deque
from typing import Any
from kazma_core.background import spawn_background

logger = logging.getLogger(__name__)

__all__ = [
    "TurnJournal",
    "TurnBroker",
    "get_turn_broker",
    "reset_turn_broker",
    "REPLAY_SKIP_TYPES",
    "is_replayable",
]

# ── Retention defaults ────────────────────────────────────────────────────

#: Max journal entries retained per thread (tokens dominate volume; a long
#: multi-tool turn produces a few hundred events).
DEFAULT_MAX_EVENTS_PER_THREAD = 2000

#: Threads idle longer than this are pruned lazily on the next append.
DEFAULT_TTL_SECONDS = 3600.0

#: Global thread ceiling — LRU eviction by last activity beyond this.
DEFAULT_MAX_THREADS = 500

#: Per-subscriber live queue bound (SSE path). Full ⇒ drop + warn; the
#: client's cursor/resync recovers, mirroring the swarm bus semantics.
SUBSCRIBER_QUEUE_MAX = 1000


#: Frame types excluded from RESUME REPLAY (both transports). Command
#: confirmations (/yolo, /long, /reset, /compact, steer acks) are persisted
#: in the session transcript and re-shown by loadSession; replaying them
#: into a reconnecting client's open turn was the 2026-08-16 duplicated-
#: MISSION-ON incident class. LIVE fan-out is unaffected — journaling them
#: is exactly what gives second tabs real-time parity.
#: ``error`` frames are transient turn-local diagnostics: replaying them
#: re-triggered the client's onError → attach → replayed-error loop (the
#: 2026-08-26 retry storm). The ``done`` that follows an error carries the
#: durable outcome a reconnecting client needs.
#: ``user_message`` tells the thread's other tabs that a turn started; a
#: reconnecting or reloading client already has that row from the store, and
#: replaying it would add the question a second time.
#: ``thread_rewound`` (a Time Travel restore) makes open tabs reload the chat;
#: a client that attaches later loads the restored chat from the store.
REPLAY_SKIP_TYPES = frozenset({"capacity", "steer", "error", "user_message", "thread_rewound"})

#: Frames that end a turn. Once one is journaled, the turn's record is its
#: stored reply (``/messages``), not its frames (``TurnBroker.catch_up``).
_TURN_END_TYPES = frozenset({"done", "turn_complete"})


def _frame_turn_id(frame: dict[str, Any]) -> str:
    """The turn a journaled frame names (``data.turn_id``, else its own), or ''."""
    data = frame.get("data") if isinstance(frame, dict) else None
    named = data.get("turn_id") if isinstance(data, dict) else None
    return str(named or (frame.get("turn_id") if isinstance(frame, dict) else "") or "")


def _with_turn_id(thread_id: str, frame: dict[str, Any]) -> dict[str, Any]:
    """*frame* with ``data.turn_id`` set: every journaled frame names its turn.

    Only done, turn_complete and hitl frames used to (three of sixty in one
    replay), so every client filed the rest under "the current turn" and
    correctness hung on knowing where one turn ended -- a guess that went
    wrong twice on 2026-09-26 (KNOWN_GAPS "Most chat frames do not say which
    turn they belong to"). The id comes from the emitting task's bound turn,
    so a superseded turn's late frames keep their own; else the thread's open
    reply turn. A frame that already names one keeps it, and a frame emitted
    between turns stays unnamed. ``data`` is where both mouths read it (SSE
    sends only the data object).
    """
    data = frame.get("data")
    if not isinstance(data, dict) or data.get("turn_id") or frame.get("turn_id"):
        return frame
    from kazma_core.observability.correlation import current_turn_id

    turn_id = current_turn_id()
    if not turn_id:
        from kazma_ui.reply_sink import current_reply_turn

        turn_id = current_reply_turn(thread_id)
    if not turn_id:
        return frame
    return {**frame, "data": {**data, "turn_id": turn_id}}


def _stamp_gate_view(frame: dict[str, Any], ftype: str, thread_id: str) -> dict[str, Any]:
    """The frame with its gate views (a copy; the input is never changed).

    Runs in a thread: the gate registry and the chat store are read.
    Never raises -- an unstamped frame is the stamp's failure path.
    """
    try:
        from kazma_ui.gate_view import (
            attach_gate_views_to_done_frame,
            attach_view_to_hitl_frame,
            is_hitl_frame_type,
        )

        if is_hitl_frame_type(ftype):
            return attach_view_to_hitl_frame(frame, thread_id)
        if ftype in ("done", "turn_complete"):
            return attach_gate_views_to_done_frame(frame, thread_id)
    except Exception:
        logger.debug("[Delivery] gate view stamp skipped", exc_info=True)
    return frame


def is_replayable(frame: dict[str, Any]) -> bool:
    """False for frames that must never be served on cursor replay."""
    if frame.get("type") in REPLAY_SKIP_TYPES:
        return False
    data = frame.get("data") or {}
    return not (isinstance(data, dict) and data.get("capacity"))


class TurnJournal:
    """Bounded per-thread event log assigning monotonic sequence numbers."""

    def __init__(
        self,
        *,
        max_events_per_thread: int = DEFAULT_MAX_EVENTS_PER_THREAD,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_threads: int = DEFAULT_MAX_THREADS,
    ) -> None:
        self._max_events = max(1, int(max_events_per_thread))
        self._ttl_seconds = float(ttl_seconds)
        self._max_threads = max(1, int(max_threads))
        # thread_id → deque[(seq, frame)]; frames carry their own "seq" key.
        self._events: dict[str, deque[dict[str, Any]]] = {}
        # thread_id → last assigned sequence (0 means nothing yet).
        self._next_seq: dict[str, int] = {}
        # Live cursors fit in JavaScript safe integers. A fresh thread after
        # restart or eviction starts a different contiguous sequence.
        self._origins: dict[str, int] = {}
        # thread_id → monotonic time of last append (TTL/LRU clock).
        self._last_activity: dict[str, float] = {}
        # Registry integrity across loops/threadpools (mirrors active_turns).
        self._lock = threading.RLock()

    # ── Write path ────────────────────────────────────────────────

    @staticmethod
    def _new_origin() -> int:
        return secrets.randbits(51)

    def append(self, thread_id: str, frame: dict[str, Any]) -> dict[str, Any]:
        """Assign the next seq for *thread_id*, stamp it on a copy of *frame*,
        store, and return the stamped frame (``frame["seq"]`` is canonical).
        The input dict is never mutated — the returned copy is exactly what
        was stored, and what gets broadcast live but for an approval card's
        notes (:meth:`TurnBroker.emit` keeps their references)."""
        if not thread_id:
            raise ValueError("thread_id is required")
        with self._lock:
            self._prune_locked()
            now = time.monotonic()
            if thread_id not in self._next_seq:
                self._origins[thread_id] = self._new_origin()
            seq = self._next_seq.get(thread_id, self._origins[thread_id]) + 1
            self._next_seq[thread_id] = seq
            stamped = dict(frame)
            stamped["seq"] = seq
            bucket = self._events.get(thread_id)
            if bucket is None:
                bucket = deque()
                self._events[thread_id] = bucket
                # Global ceiling: evict the least-recently-active other thread.
                while len(self._events) > self._max_threads:
                    victim = min(
                        (tid for tid in self._events if tid != thread_id),
                        key=lambda tid: self._last_activity.get(tid, 0.0),
                        default=None,
                    )
                    if victim is None:
                        break
                    self._drop_thread_locked(victim)
            bucket.append(stamped)
            while len(bucket) > self._max_events:
                bucket.popleft()
            self._last_activity[thread_id] = now
            return stamped

    def head_seq(self, thread_id: str) -> int:
        """Highest assigned seq (0 when nothing was ever journaled)."""
        with self._lock:
            return self._next_seq.get(thread_id or "", 0)

    # ── Read path ─────────────────────────────────────────────────

    def replay(self, thread_id: str, after_seq: int) -> tuple[list[dict[str, Any]], bool]:
        """Return ``(frames, gap)`` for a client whose cursor is *after_seq*.

        ``frames`` are the retained entries strictly after ``after_seq``, in
        seq order. ``gap=True`` means the cursor predates retention (or the
        journal started mid-stream relative to it): the slice would be
        incomplete, so the caller must snapshot-resync instead of replaying.
        Unknown/empty threads yield ``([], False)`` — nothing was missed here.
        """
        with self._lock:
            after = int(after_seq or 0)
            bucket = self._events.get(thread_id or "")
            if not bucket:
                # Cursor into a vanished journal (process restart) — the
                # client must snapshot-resync from SessionStore, not assume
                # it is caught up on an empty in-memory log.
                return [], after > 0
            head = bucket[-1]["seq"]
            first = bucket[0]["seq"]
            if after > head:
                # Seq numbers restarted (new process) or the client is
                # holding a cursor from another generation.
                return [], True
            if after == head:
                return [], False
            if not after and first == self._origins.get(thread_id, 0) + 1:
                return list(bucket), False
            if after < first - 1:
                return [], True
            return [frame for frame in bucket if frame["seq"] > after], False

    def already_announced(self, thread_id: str, frame: dict[str, Any]) -> bool:
        """The two terminal frames describe one answer. Called under the emit lock."""
        turn = _frame_turn_id(frame)
        with self._lock:
            events = self._events.get(thread_id or "") or ()
            if not turn:
                # Legacy producers without turn ids emit the pair consecutively.
                return bool(events and frame.get("type") == "turn_complete"
                            and events[-1].get("type") == "done"
                            and events[-1].get("data") == frame.get("data"))
            return any(
                old.get("type") in _TURN_END_TYPES and _frame_turn_id(old) == turn
                and (old.get("data") or {}).get("content") and not old["data"].get("capacity")
                for old in reversed(events)
            )

    def ended_turns(self, thread_id: str) -> frozenset[str]:
        """The turns of *thread_id* whose end (``_TURN_END_TYPES``) is journaled."""
        with self._lock:
            bucket = self._events.get(thread_id or "") or ()
            ended = {_frame_turn_id(f) for f in bucket if f.get("type") in _TURN_END_TYPES}
        ended.discard("")
        return frozenset(ended)

    def clear(self, thread_id: str) -> int:
        """Drop *thread_id*'s events, keeping its sequence: its chat moved to
        another space (Spaces S2-12) and is a deleted chat here, and what its
        turns showed -- the memory they used -- goes with it. A client with a
        cursor from before gets a gap. Returns how many went."""
        with self._lock:
            return len(self._events.pop(thread_id or "", ()))

    def stats(self) -> dict[str, Any]:
        """Occupancy snapshot (tests / metrics / ops dashboards)."""
        with self._lock:
            return {
                "threads": len(self._events),
                "total_events": sum(len(b) for b in self._events.values()),
                "max_events_per_thread": self._max_events,
                "ttl_seconds": self._ttl_seconds,
                "max_threads": self._max_threads,
            }

    # ── Pruning ───────────────────────────────────────────────────

    def _prune_locked(self) -> None:
        if not self._ttl_seconds or self._ttl_seconds <= 0:
            return
        now = time.monotonic()
        stale = [
            tid
            for tid, last in self._last_activity.items()
            if now - last > self._ttl_seconds
        ]
        for tid in stale:
            self._drop_thread_locked(tid)

    def _drop_thread_locked(self, thread_id: str) -> None:
        self._events.pop(thread_id, None)
        self._next_seq.pop(thread_id, None)
        self._origins.pop(thread_id, None)
        self._last_activity.pop(thread_id, None)


#: How long one frame may take to reach every watching socket. A healthy
#: send returns once the frame is in the transport's buffer; one past this is
#: a socket whose reader stopped (FA-136).
_SOCKET_SEND_BOUND_S = 0.75


def _retrieve_quietly(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def _close_quietly(socket: Any) -> None:
    """Close a dropped socket, bounded: its close can be as stuck as its send."""
    from kazma_core.bounded_cancel import wait_for_bounded

    try:
        await wait_for_bounded(socket.close(code=1011), 2.0, what="closing a stuck socket")
    except Exception:  # already closed, or stuck: it is out of the registry either way
        logger.debug("[Delivery] dropped socket did not close cleanly", exc_info=True)


class TurnBroker:
    """Journal + fan-out choke point for all chat turn events.

    Sockets are duck-typed (any object with an async ``send_json(dict)`` —
    Starlette WebSocket or test fakes). Subscriber queues serve future SSE
    attachment (plan P2). Fan-out failures are isolated per recipient.
    """

    def __init__(self, journal: TurnJournal | None = None) -> None:
        self._journal = journal or TurnJournal()
        # thread_id → {conn_id: socket}
        self._sockets: dict[str, dict[str, Any]] = {}
        # thread_id → [asyncio.Queue]
        self._overflow: set[asyncio.Queue[dict[str, Any]]] = set()
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        # Per-thread emit serialization (live frames reach sockets in seq
        # order even if two coroutines race; production emits sequentially
        # per pump anyway — this is defense, not the primary mechanism).
        self._emit_locks: dict[str, asyncio.Lock] = {}
        self._emit_locks_activity: dict[str, float] = {}
        self._max_emit_locks: int = 512
        self._lock = threading.RLock()

    # ── Socket registry ───────────────────────────────────────────

    def register_socket(self, thread_id: str, socket: Any) -> str:
        """Bind *socket* for live delivery on *thread_id*. Returns conn_id."""
        if not thread_id or socket is None:
            raise ValueError("thread_id and socket are required")
        conn_id = uuid.uuid4().hex
        with self._lock:
            self._sockets.setdefault(thread_id, {})[conn_id] = socket
        return conn_id

    def unregister_socket(self, thread_id: str, conn_id: str) -> None:
        with self._lock:
            conns = self._sockets.get(thread_id)
            if conns is not None:
                conns.pop(conn_id, None)
                if not conns:
                    self._sockets.pop(thread_id, None)

    def socket_count(self, thread_id: str) -> int:
        with self._lock:
            return len(self._sockets.get(thread_id or "", {}))

    # ── Emit ──────────────────────────────────────────────────────

    async def emit(self, thread_id: str, event: Any) -> dict[str, Any]:
        """Journal then fan-out one turn event. Returns the STAMPED frame
        (``frame["seq"]`` is its canonical sequence number): the dict stored
        in the journal, but for an approval card's notes, which the journal
        keeps as references (``card_notes.cards_for_storage``, section 15 I)
        and the live frame carries whole -- a card shows its notes now,
        never only after a second request (section 7; the recheck of
        6431a0629).

        Accepts a wire dict or anything exposing ``to_dict()`` (e.g.
        ``TelemetryEvent``). Raises only on programmer errors (empty thread
        id); recipient failures are swallowed per-socket.
        """
        if not thread_id:
            raise ValueError("thread_id is required")
        frame = _with_turn_id(
            thread_id, event.to_dict() if hasattr(event, "to_dict") else dict(event)
        )
        ftype = str(frame.get("type") or "")
        from kazma_ui.gate_view import is_hitl_frame_type

        needs_view = is_hitl_frame_type(ftype) or ftype in ("done", "turn_complete")
        cancelled = False
        lock = self._emit_lock_for(thread_id)
        async with lock:
            if needs_view:
                # The gate view reads the gate registry (SQLite) and the chat
                # store (Postgres when not cached): off the loop, but INSIDE
                # the thread's emit lock, so frames still journal in the
                # order emit() was called -- nothing before the lock awaits
                # (audit 2026-10-26 AUD-111). A cancel landing in the read
                # journals the frame unstamped (the stamp's own failure
                # path; readers take the views from the registry), then
                # honours the cancel.
                try:
                    frame = await asyncio.to_thread(_stamp_gate_view, frame, ftype, thread_id)
                except asyncio.CancelledError:
                    cancelled = True
            push_end = ftype in _TURN_END_TYPES and not self._journal.already_announced(thread_id, frame)
            if needs_view:
                # The journal keeps a card's notes as references, made after
                # the gate view's stamp: its view and every view carry the
                # card's payload too. A replay draws them from the pending
                # list; the live frame carries them whole.
                from kazma_core.safety.card_notes import cards_for_storage

                stored = self._journal.append(thread_id, cards_for_storage(frame))
                stamped = {**frame, "seq": stored["seq"]}
            else:
                stamped = self._journal.append(thread_id, frame)
            with self._lock:
                sockets = list(self._sockets.get(thread_id, {}).items())
                queues = list(self._subscribers.get(thread_id, []))
            # The SSE queues first, then the sockets, each send bounded
            # (FA-136): one tab whose socket stopped reading held this lock in
            # an unbounded send, ahead of the SSE queue -- every frame of the
            # thread, for every viewer, waited on it.
            dropped = 0
            for queue in queues:
                try:
                    queue.put_nowait(stamped)
                except asyncio.QueueFull:
                    with self._lock:
                        self._overflow.add(queue)
                    dropped += 1
            delivered = await self._fan_out_sockets(thread_id, sockets, stamped)
            if dropped:
                logger.warning(
                    "[Delivery] subscriber queue full for thread=%s — %d event(s) dropped",
                    thread_id[:12],
                    dropped,
                )
        try:
            from kazma_core.metrics import record_delivery_event

            record_delivery_event(events=1, replayed=0, dropped=dropped + (len(sockets) - delivered))
        except Exception:  # pragma: no cover — metrics must never break turns
            logger.debug("[Delivery] metric recording failed", exc_info=True)

        # Turn Delivery V2 P5: Web Push on terminal — the ONE choke point
        # both transports flow through, so WS and SSE turns both notify.
        # Fire-and-forget: never raises into the turn, never blocks it.
        # ``capacity`` done frames are slash-command acks (/yolo, /long,
        # /unrestricted): their content is the confirmation the sending
        # tab already painted — pushing it to every device is noise.
        if push_end:
            data = stamped.get("data") or {}
            summary = str(data.get("content") or "").strip()
            if summary and not (isinstance(data, dict) and data.get("capacity")):
                spawn_background(self._push_terminal(summary, thread_id), name="delivery-push-terminal")

        # Spaces S2-05: a card waiting for an answer reaches the devices of
        # the people it asks, and only theirs. The card names them
        # (``answered_by``) only on an install that enforces Spaces; nothing
        # is pushed for a pause elsewhere, as before.
        if stamped.get("type") == "approval_required":
            card = stamped.get("data") if isinstance(stamped.get("data"), dict) else stamped
            if isinstance(card, dict) and card.get("answered_by"):
                spawn_background(self._push_approval(card), name="delivery-push-approval")

        if cancelled:
            raise asyncio.CancelledError
        return stamped

    async def _push_approval(self, card: dict[str, Any]) -> None:
        from kazma_ui.push import notify_push_approval

        # Never raises: what it cannot read or send, it logs.
        await notify_push_approval(card)

    async def _push_terminal(self, summary: str, thread_id: str) -> None:
        try:
            from kazma_ui.push import notify_push_turn_complete

            # The thread decides whose devices hear of it (Spaces: its
            # opener's only, kazma_ui.push._recipient).
            await notify_push_turn_complete(summary, thread_id=thread_id)
        except Exception:
            logger.debug("[Delivery] push notification failed", exc_info=True)

    async def _fan_out_sockets(
        self, thread_id: str, sockets: list[tuple[str, Any]], frame: dict[str, Any],
    ) -> int:
        """Send *frame* to every socket at once, waiting at most
        ``_SOCKET_SEND_BOUND_S`` in all; isolate failures. A socket that has
        not taken the frame by then is dropped and closed: its tab reconnects
        and resumes from its cursor (the journal holds the frame). Returns the
        delivered count."""
        if not sockets:
            return 0
        sends = {asyncio.ensure_future(socket.send_json(frame)): (conn_id, socket)
                 for conn_id, socket in sockets}
        done, slow = await asyncio.wait(sends, timeout=_SOCKET_SEND_BOUND_S)
        delivered = 0
        for task in done:
            if task.cancelled() or task.exception() is not None:
                logger.debug("[Delivery] socket send failed — skipping", exc_info=task.exception()
                             if not task.cancelled() else None)
            else:
                delivered += 1
        for task in slow:
            conn_id, socket = sends[task]
            logger.warning("[Delivery] a socket on thread=%s took no frame in %.2f s; dropped (it "
                           "resumes from its cursor when it reconnects)", thread_id[:12], _SOCKET_SEND_BOUND_S)
            self.unregister_socket(thread_id, conn_id)
            task.cancel()
            task.add_done_callback(_retrieve_quietly)
            spawn_background(_close_quietly(socket), name="delivery-drop-socket")
        return delivered

    def _emit_lock_for(self, thread_id: str) -> asyncio.Lock:
        with self._lock:
            now = time.monotonic()
            lock = self._emit_locks.get(thread_id)
            if lock is None:
                if len(self._emit_locks) >= self._max_emit_locks:
                    candidates = [
                        tid for tid, lk in self._emit_locks.items()
                        if not lk.locked() and tid != thread_id
                    ]
                    if candidates:
                        victim = min(
                            candidates,
                            key=lambda tid: self._emit_locks_activity.get(tid, 0.0),
                        )
                        self._emit_locks.pop(victim, None)
                        self._emit_locks_activity.pop(victim, None)
                lock = asyncio.Lock()
                self._emit_locks[thread_id] = lock
            self._emit_locks_activity[thread_id] = now
            return lock

    # ── Resume / replay ───────────────────────────────────────────

    def head_seq(self, thread_id: str) -> int:
        """Highest journaled seq for *thread_id* (0 when nothing was ever
        journaled). Used by the NEW-prompt stream to subscribe at the current
        head instead of replaying the previous turn's backlog."""
        return self._journal.head_seq(thread_id)

    def clear(self, thread_id: str) -> int:
        """Drop what is journaled of *thread_id* (:meth:`TurnJournal.clear`)."""
        return self._journal.clear(thread_id)

    def resume(
        self, thread_id: str, last_seq: int
    ) -> tuple[list[dict[str, Any]], bool, int]:
        """Resolve a client cursor → ``(frames, gap, head_seq)``.

        ``gap=True`` ⇒ the client must snapshot-resync; ``frames`` is empty.
        Metrics-counted because this is THE recovery signal the plan tracks.
        """
        frames, gap = self._journal.replay(thread_id, last_seq)
        head = self._journal.head_seq(thread_id)
        try:
            from kazma_core.metrics import record_delivery_replay

            record_delivery_replay(replayed=len(frames), gap=gap)
        except Exception:  # pragma: no cover
            logger.debug("[Delivery] metric recording failed", exc_info=True)
        return frames, gap, head

    def catch_up(
        self, thread_id: str, last_seq: int
    ) -> tuple[list[dict[str, Any]], bool, int, int]:
        """The socket's resume: ``(frames, gap, head, ended)``.

        As :meth:`resume`, without the frames of a turn whose end is
        journaled; *ended* counts the frames left out. A page reads an ended
        turn from ``/messages``. Its frames, replayed after a reload whose
        saved cursor lagged, re-ran that turn over the drawn reply: it showed
        as still working, or as ended with no answer (CI, 2026-12-13).
        A frame that names no turn is kept, as before.
        """
        frames, gap, head = self.resume(thread_id, last_seq)
        if not frames:
            return frames, gap, head, 0
        ended = self._journal.ended_turns(thread_id)
        kept = [frame for frame in frames if _frame_turn_id(frame) not in ended]
        return kept, gap, head, len(frames) - len(kept)

    # ── Live subscriber queues (SSE attach, plan P2) ─────────────

    def subscribe(self, thread_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Subscribe to live frames for *thread_id* (replay via :meth:`resume`)."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX)
        with self._lock:
            self._subscribers.setdefault(thread_id or "", []).append(queue)
        return queue

    def overflowed(self, queue: asyncio.Queue[dict[str, Any]]) -> bool:
        """A lost frame requires a snapshot even if both terminal frames were lost."""
        with self._lock:
            return queue in self._overflow

    def unsubscribe(self, thread_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._overflow.discard(queue)
            subs = self._subscribers.get(thread_id or "")
            if subs and queue in subs:
                subs.remove(queue)
            if subs is not None and not subs:
                self._subscribers.pop(thread_id or "", None)

    # ── Introspection ─────────────────────────────────────────────

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "journal": self._journal.stats(),
                "threads_with_sockets": len(self._sockets),
                "open_sockets": sum(len(c) for c in self._sockets.values()),
                "subscriber_queues": sum(len(s) for s in self._subscribers.values()),
            }


# ── Process-wide singleton (mirrors active_turns module-level registry) ──

_broker: TurnBroker | None = None
_broker_lock = threading.Lock()


def _wake_attached_streams() -> None:
    """At shutdown, wake every stream attached to a thread (FA-261): one
    left open for a pending approval waited its 10 s idle tick, and uvicorn
    then spent its graceful window on it and cancelled it with a traceback."""
    from kazma_core.shutdown import SHUTDOWN_WAKE

    broker = _broker
    if broker is None:
        return
    with broker._lock:
        queues = [q for qs in broker._subscribers.values() for q in qs]
    for queue in queues:
        try:
            queue.put_nowait(SHUTDOWN_WAKE)
        except asyncio.QueueFull:
            continue  # a full queue wakes its reader anyway


def _install_waker() -> None:
    from kazma_core.shutdown import add_shutdown_waker

    add_shutdown_waker(_wake_attached_streams)


_install_waker()


def get_turn_broker() -> TurnBroker:
    """Return the process-wide broker, creating it on first use."""
    global _broker
    if _broker is None:
        with _broker_lock:
            if _broker is None:
                _broker = TurnBroker()
    return _broker


def reset_turn_broker() -> None:
    """Drop the singleton (tests only)."""
    global _broker
    with _broker_lock:
        _broker = None
