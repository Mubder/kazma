"""Kazma Gateway — Unified, polling-based message gateway.

Headless architecture: NO public IP, NO HTTPS tunnels, NO webhooks.
All platform adapters poll their respective APIs and enqueue normalized
messages onto a shared asyncio.Queue. The Brain (agent loop) only ever
sees IncomingMessage objects — platform-specific code never leaks.

Architecture:
    ┌─────────────┐     ┌─────────────┐
    │  Telegram    │     │  Discord    │  ... future adapters
    │  (manual     │     │  (future)   │
    │   polling)   │     │             │
    └──────┬───────┘     └──────┬──────┘
           │  listen()          │  listen()
           ▼                    ▼
    ┌──────────────────────────────────┐
    │  asyncio.Queue(maxsize=100)      │  ← Unified Message Bus
    │  (bounded, backpressure-safe)    │
    └──────────────┬───────────────────┘
                   │
                   ▼
    ┌──────────────────────────────────┐
    │  GatewayManager                   │
    │  - consumes queue                 │
    │  - dispatches to handler          │
    │  - asyncio.Event shutdown signal  │
    │  - graceful drain on stop()       │
    └──────────────┬───────────────────┘
                   │
                   ▼
    ┌──────────────────────────────────┐
    │  Agent Handler (Brain)            │
    │  - receives IncomingMessage       │
    │  - replies via send()             │
    └──────────────────────────────────┘
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import random
import sqlite3
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from kazma_core.tools.send_message import SendResult

if TYPE_CHECKING:
    from kazma_gateway.receive_log import ReceiveLog

logger = logging.getLogger(__name__)

#: How long shutdown waits for in-flight message handlers before cancelling them.
_HANDLER_DRAIN_S = 30.0

__all__ = [
    "send_once",
    "Attachment",
    "BaseAdapter",
    "GatewayManager",
    "IncomingMessage",
    "MessageHandler",
    "MessageMetrics",
    "OutboundMessage",
    "RateLimiter",
    "SessionStore",
]


# ══════════════════════════════════════════════════════════════════════════
# Attachment — a media payload carried alongside message text
# ══════════════════════════════════════════════════════════════════════════


@dataclass(slots=True)
class Attachment:
    """A normalized media/file payload, platform-agnostic.

    Exactly one of ``data`` (in-memory bytes) or ``url`` (fetchable
    location) should be populated by the producing adapter. ``meta`` holds
    platform-specific references (e.g. Telegram ``file_id``, Discord
    attachment id) needed to re-fetch or forward the media.

    Attributes:
        kind:     Coarse category — ``"image"``, ``"file"``, ``"audio"``, ``"video"``.
        mime:     MIME type (e.g. ``"image/png"``, ``"application/pdf"``).
        filename: Suggested filename for the payload.
        data:     Raw bytes when already downloaded (small media).
        url:      HTTP/platform URL when not yet downloaded.
        meta:     Opaque per-platform reference dict (file_id, attachment id, ...).
    """

    kind: str
    mime: str
    filename: str = ""
    data: bytes | None = None
    url: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


# ══════════════════════════════════════════════════════════════════════════
# IncomingMessage — the ONLY message type the Brain ever sees
# ══════════════════════════════════════════════════════════════════════════


@dataclass(slots=True)
class IncomingMessage:
    """Normalized inbound message from any platform.

    The Brain never touches platform-specific fields. Raw platform IDs
    (chat_id, channel_id, guild_id, etc.) live inside context_metadata
    so the adapter's send() can use them later.

    Attributes:
        platform:       Source platform ("telegram", "discord", ...).
        sender_id:      Stable sender identifier (e.g. "telegram:12345").
        text:           The message body.
        attachments:    Media/files attached to the message (photos, docs,
                        audio, video). Empty for plain-text messages.
        context_metadata: Opaque dict carrying raw platform IDs and any
                          platform-specific data the adapter needs for
                          routing replies. The Brain passes this back
                          verbatim in send().
        timestamp:      Unix time when the message was received.
        correlation_id: UUID4 tracing ID injected at ingress.
    """

    platform: str
    sender_id: str
    text: str
    attachments: list[Attachment] = field(default_factory=list)
    context_metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    correlation_id: str = field(default_factory=lambda: f"cid-{uuid.uuid4().hex[:12]}")

    def reply_target(self) -> str:
        """Return the reply target: ``sender_id``, which is already
        platform-prefixed (e.g. ``telegram:12345``).
        """
        return self.sender_id


# ══════════════════════════════════════════════════════════════════════════
# OutboundMessage — what send() delivers back to a platform
# ══════════════════════════════════════════════════════════════════════════


@dataclass(slots=True)
class OutboundMessage:
    """A message destined for a specific platform chat/user.

    Attributes:
        target_id:  Platform-prefixed target (e.g. "telegram:12345").
        text:       The message body.
        attachments: Media/files to deliver alongside the text. Each adapter
                     dispatches these to its platform's media-send API
                     (sendPhoto/files.upload/etc.) in list order.
        context_metadata: The same dict from the IncomingMessage — the
                          adapter uses this to extract raw platform IDs.
        durable:    Kept in the chat outbox and tried again until the
                    platform takes it (``chat_outbox.py``). False for a send
                    whose caller reads the answer and keeps its own retries
                    (``make_gateway_send_handler``: scheduled deliveries, the
                    agent's sends): two outboxes would deliver it twice.
    """

    target_id: str
    text: str
    attachments: list[Attachment] = field(default_factory=list)
    context_metadata: dict[str, Any] = field(default_factory=dict)
    durable: bool = True


# ══════════════════════════════════════════════════════════════════════════
# RateLimiter — token-bucket rate limiting for outbound messages
# ══════════════════════════════════════════════════════════════════════════


class RateLimiter:
    """Token-bucket rate limiter for outbound messages.

    Args:
        max_per_second: Maximum messages per second (default 30 for Telegram).
    """

    def __init__(self, max_per_second: int = 30) -> None:
        self._max = max_per_second
        self._tokens = float(max_per_second)
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until a token is available, then consume one."""
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self._last_refill
                self._tokens = min(self._max, self._tokens + elapsed * self._max)
                self._last_refill = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                wait = (1 - self._tokens) / self._max
            # Sleep OUTSIDE the lock: sleeping while holding it stalled every
            # sender platform-wide during a single 429 backoff
            # (deep-audit 2026-08-19, finding #15).
            await asyncio.sleep(wait)


# ══════════════════════════════════════════════════════════════════════════
# MessageMetrics — throughput and error tracking
# ══════════════════════════════════════════════════════════════════════════


class MessageMetrics:
    """Thread-safe message throughput and error counter."""

    def __init__(self) -> None:
        self.inbound_total: int = 0
        self.outbound_total: int = 0
        self.errors_total: int = 0
        self._lock = asyncio.Lock()

    async def record_inbound(self) -> None:
        async with self._lock:
            self.inbound_total += 1

    async def record_outbound(self) -> None:
        async with self._lock:
            self.outbound_total += 1

    async def record_error(self) -> None:
        async with self._lock:
            self.errors_total += 1

    def snapshot(self) -> dict[str, int]:
        """Return current metrics."""
        return {
            "inbound_total": self.inbound_total,
            "outbound_total": self.outbound_total,
            "errors_total": self.errors_total,
        }


# ══════════════════════════════════════════════════════════════════════════
# SessionStore — persistent side-cache for platform context
# ══════════════════════════════════════════════════════════════════════════


class SessionStore(ABC):
    """Abstract store for mapping thread_id → platform context_metadata.

    Replaces the in-memory _session_map dict with a persistent backend.
    Platform IDs (chat_id, user_id, etc.) live here — NEVER in graph state.

    Subclasses MUST implement get(), put(), and delete(). Implementations
    SHOULD override evict_older_than() to provide TTL-based eviction so that
    session entries survive an agent reply (enabling crash-recovery routing)
    instead of being deleted immediately.
    """

    def __init__(self) -> None:
        self._thread_locks: dict[str, asyncio.Lock] = {}
        self._locks_lock = asyncio.Lock()

    async def _get_thread_lock(self, thread_id: str) -> asyncio.Lock:
        async with self._locks_lock:
            lock = self._thread_locks.get(thread_id)
            if lock is None:
                if len(self._thread_locks) > 2000:
                    unheld = [tid for tid, lk in self._thread_locks.items() if not lk.locked()]
                    for tid in unheld:
                        self._thread_locks.pop(tid, None)
                lock = asyncio.Lock()
                self._thread_locks[thread_id] = lock
            return lock

    @abstractmethod
    async def get(self, thread_id: str) -> dict[str, Any]:
        """Retrieve stored context_metadata for a thread_id.

        Returns empty dict if not found.
        """
        ...

    @abstractmethod
    async def put(self, thread_id: str, context: dict[str, Any]) -> None:
        """Store context_metadata for a thread_id (upsert)."""
        ...

    @abstractmethod
    async def delete(self, thread_id: str) -> None:
        """Remove stored context for a thread_id. No-op if not found."""
        ...

    async def update(
        self,
        thread_id: str,
        mutator: Callable[[dict[str, Any]], dict[str, Any] | None | Awaitable[dict[str, Any] | None]],
    ) -> dict[str, Any]:
        """Atomically read, modify, and write back context_metadata for a thread_id.

        Serializes concurrent RMW operations on the same thread_id using a
        per-thread asyncio.Lock.
        """
        import inspect

        lock = await self._get_thread_lock(thread_id)
        async with lock:
            current = await self.get(thread_id)
            ctx = dict(current or {})
            res = mutator(ctx)
            if inspect.isawaitable(res):
                res = await res
            if res is not None:
                await self.put(thread_id, res)
                return res
            return ctx

    async def evict_older_than(self, seconds: float) -> int:
        """Evict session entries older than ``seconds`` since their last update.

        Returns the number of entries evicted. The base implementation is a
        no-op returning 0; backends with a timestamp (e.g. SQLiteSessionStore)
        override this to enable TTL/LRU eviction. This replaces the old
        behavior of deleting the session entry after every agent reply, which
        broke crash-recovery routing.

        Args:
            seconds: TTL in seconds. Entries whose ``updated_at`` is older
                     than ``now - seconds`` are removed.

        Returns:
            Number of entries evicted.
        """
        return 0


# ══════════════════════════════════════════════════════════════════════════
# BaseAdapter — the contract every platform adapter must fulfill
# ══════════════════════════════════════════════════════════════════════════


class BaseAdapter(ABC):
    """Abstract base for all platform adapters.

    Lifecycle (managed by GatewayManager):
        1. GatewayManager calls adapter.start(queue, shutdown_event)
        2. Adapter spawns its listen() coroutine as a background task
        3. On shutdown, the asyncio.Event is set — adapter must exit
        4. GatewayManager awaits the task to confirm clean exit

    Subclasses MUST implement:
        - listen(queue, shutdown_event): poll loop that enqueues IncomingMessage
        - send(outbound): deliver an OutboundMessage to the platform

    Jitter contract:
        Every listen() implementation MUST include a randomized 1-3s delay
        between poll cycles to prevent rate-limiting and API hammering.
        Use ``await self._jitter_sleep(shutdown_event)`` for this.
    """

    name: str = "unknown"
    #: What the connection received (``kazma_gateway.receive_log``); every
    #: platform adapter keeps one. None: running is all that is known.
    _receive: ReceiveLog | None = None

    def __init__(self) -> None:
        # Admitted messages still in adapter work when its stop bound elapsed.
        self.interrupted: list[IncomingMessage] = []
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._start_time: float = 0.0

    async def start(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Launch the adapter's listen loop as a background task."""
        import time as _time

        self._running = True
        self._start_time = _time.time()
        self._task = asyncio.create_task(
            self.listen(queue, shutdown_event),
            name=f"adapter-{self.name}",
        )

        def _on_task_done(task: asyncio.Task[None]) -> None:
            """Reset _running and log if the listen task crashes unexpectedly.

            This catches the case where listen() raises an unhandled exception
            (e.g. a malformed update or network error that escapes the loop's
            own exception handling). Without this callback _running would stay
            True forever and get_status() would report "connected" even though
            polling has stopped.
            """
            if task.cancelled():
                return
            exc = task.exception()
            if exc:
                self._running = False
                logger.error(
                    "[%s] Adapter listen task crashed: %s",
                    self.name,
                    exc,
                )

        self._task.add_done_callback(_on_task_done)
        logger.info("[%s] Adapter started", self.name)

    async def stop(self) -> None:
        """Wait for the adapter task to finish after shutdown signal."""
        if self._task and not self._task.done():
            from kazma_core.bounded_cancel import wait_then_cancel

            await wait_then_cancel(self._task, what=f"{self.name} adapter listener", wait=5.0)
        self._running = False
        logger.info("[%s] Adapter stopped", self.name)

    def note_left_unanswered(self, msg: IncomingMessage, reason: str) -> None:
        """A message this adapter handed on that the gateway then left (its
        flood guard): counted in the adapter's record under the id the adapter
        gave it (``receive_key``), so the Test says what became of it, and
        logged by the record's rule. Until 2026-10-01 such a message vanished
        unrecorded: of eight Slack messages sent in a minute, seven were left,
        five of them without even a "Slow down"."""
        receive = self._receive
        if receive is None:
            return
        meta = msg.context_metadata or {}
        record = receive.drop(
            reason,
            message_id=meta.get("receive_key"),
            author_id=meta.get("user_id") or msg.sender_id,
            channel_id=meta.get("channel_id") or meta.get("chat_id"),
        )
        receive.log_drop(logger, self.name, record, warn=frozenset({reason}))

    async def halt(self) -> None:
        """Stop this adapter now, while the gateway keeps running.

        ``stop`` waits for the listen loop to see the gateway's shutdown event,
        and a replacement never sets it: each stop sat out its full 5 s grace
        before cancelling, three of them in a row on every Refresh. Cancel the
        loop at once (leaving its ``async with`` closes the platform socket),
        then run ``stop`` for the rest of its bookkeeping.
        """
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            # wait() never re-raises the task's ending; the done callback logs
            # a crash, and a cancelled task is the expected end here.
            await asyncio.wait({task}, timeout=5.0)
        await self.stop()

    @property
    def uptime(self) -> float:
        """Seconds since the adapter was started. 0 if not started."""
        if self._start_time and self._running:
            import time as _time

            return _time.time() - self._start_time
        return 0.0

    @property
    def is_running(self) -> bool:
        """Whether the adapter is currently running (public accessor)."""
        return self._running

    def connection_state(self) -> tuple[str, str]:
        """Where the connection stands now: ``(state, why)``.

        ``connected``: the receive record says so. ``connecting``: running,
        not connected yet (*why* is the last problem, when there was one).
        ``down``: the listen task never started or has ended. ``running``:
        no receive record, so running is all that is known. Running used to
        be reported as connected (the Gateway Monitor, the restart card),
        whatever the platform had said (2026-09-29).
        """
        receive = self._receive
        problem = ""
        if receive is not None and receive.last_problem:
            problem = str(receive.last_problem.get("what") or "")
        task = self._task
        if task is None:
            return "down", problem or "not started"
        if task.done() or not self._running:
            return "down", problem or "its connection has stopped"
        if receive is None:
            return "running", ""
        if receive.connected:
            return "connected", ""
        return "connecting", problem

    @staticmethod
    async def jitter_sleep(shutdown_event: asyncio.Event) -> bool:
        """Randomized 1-3 second delay between poll cycles.

        This is MANDATORY in every listen() loop to prevent rate-limiting.
        Returns True if shutdown was signalled during the sleep
        (caller should exit), False otherwise.

        Args:
            shutdown_event: The gateway's shutdown signal.

        Returns:
            True if caller should exit (shutdown signalled).
        """
        delay = random.uniform(1.0, 3.0)
        try:
            # Use wait_for so we wake up immediately on shutdown
            await asyncio.wait_for(
                shutdown_event.wait(),
                timeout=delay,
            )
            return True  # shutdown signalled
        except TimeoutError:
            return False  # normal jitter expiry

    @abstractmethod
    async def listen(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Poll the platform and enqueue IncomingMessage objects.

        MUST check shutdown_event.is_set() and exit cleanly when True.
        MUST call ``await self.jitter_sleep(shutdown_event)`` between
        poll cycles to introduce 1-3s randomized delay.

        Args:
            queue:          The unified message bus.
            shutdown_event: Set by GatewayManager on SIGTERM/CTRL+C.
        """
        ...

    @abstractmethod
    async def send(self, outbound: OutboundMessage) -> bool:
        """Deliver an outbound message to the platform.

        The adapter extracts raw platform IDs from outbound.context_metadata
        (which was carried verbatim from the original IncomingMessage).

        Args:
            outbound: The OutboundMessage to deliver.

        Returns:
            True if delivered successfully.
        """
        ...


# ══════════════════════════════════════════════════════════════════════════
# GatewayManager — the orchestrator
# ══════════════════════════════════════════════════════════════════════════

# Type alias for the handler the Brain registers
MessageHandler = Callable[[IncomingMessage], Awaitable[None]]

#: A platform's name as people write it (the start card).
_PLATFORM_LABELS = {"telegram": "Telegram", "discord": "Discord", "slack": "Slack", "whatsapp": "WhatsApp"}
#: ``BaseAdapter.connection_state`` in the Gateway Monitor's words (it has
#: said "connected" / "offline" since it existed).
_MONITOR_STATUS = {"connected": "connected", "running": "connected", "connecting": "connecting", "down": "offline"}



def _tool_hints(msg: Any, suggester: Any) -> list[str]:
    """The "💡" hints to send after a finished turn, if any.

    Only with the switch on (``gateway.suggestions.enabled``: the hints went
    out whatever it said), and only after a turn that used no tool: the
    agent chooses its tools, and a hint after it acted is noise ("I can read
    and summarize that" under a swarm's summary, "I can read that URL" under
    a browser refusal; live 2026-10-20). The handler records the turn's tools
    in ``context_metadata["turn_tools"]``. Never after Help (``guide_command.is_help``),
    a guard's refusal included: Help is answered and starts no turn, and a
    hint offered a tool for its question (the Guide re-review, R8).
    """
    if suggester is None or not getattr(suggester, "enabled", True) or not getattr(msg, "text", ""):
        return []
    from kazma_gateway.guide_command import is_help

    if is_help(msg.text):
        return []
    turn_tools = (getattr(msg, "context_metadata", None) or {}).get("turn_tools")
    if turn_tools:
        return []
    from kazma_gateway.suggestions import detect_tool_intent

    return detect_tool_intent(msg.text)

def dropped_for_its_person(target_id: str) -> bool:
    """Whether a reply to *target_id* is dropped: once Spaces is enforced, a
    chat whose chat-app account was unlinked, or whose account was deleted,
    disabled or has Chat apps off (S3-07, ``chat_links.address_revoked``:
    memory only). Said at INFO, never its text."""
    from kazma_core.spaces.chat_links import address_revoked

    if not address_revoked(target_id):
        return False
    logger.info("[Gateway] a reply to a %s chat that is no longer linked was dropped",
                str(target_id).split(":", 1)[0])
    return True


#: The key a reply sent inside a person's work carries in its
#: ``context_metadata``: whose work it is, ``[space, account]``. Kept with
#: the reply in the outbox, so a later try asks again.
TURN_OF_KEY = "kazma_turn_of"


def _with_its_person(outbound: OutboundMessage) -> OutboundMessage:
    """*outbound*, stamped with the person whose work it is: the scope bound
    now, once Spaces is enforced. No I/O."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    meta = outbound.context_metadata or {}
    bound = current_scope() if spaces_enforced() else None
    if bound is None or not bound.asker or not bound.space_id or TURN_OF_KEY in meta:
        return outbound
    return dataclasses.replace(outbound, context_metadata={**meta, TURN_OF_KEY: [bound.space_id, bound.asker]})


def _its_person_left(outbound: OutboundMessage) -> bool | None:
    """Whether a reply of a person's work is dropped because they may no
    longer act in its space -- taken out, left, disabled, deleted, or the
    space being erased (``identity.left_here``, 2026-12: a removed member's
    running task still delivered its answer to their linked chat) -- or
    because it goes to a group and their Chat apps is off
    (``chat_apps.group_no_longer_theirs``). None when the identity store
    cannot say (the reply waits). Blocking."""
    from kazma_core.spaces import chat_apps, identity
    from kazma_core.spaces.scope import spaces_enforced

    whose = (outbound.context_metadata or {}).get(TURN_OF_KEY)
    if not spaces_enforced() or not isinstance(whose, (list, tuple)) or len(whose) != 2:
        return False
    try:
        registry = identity.read_registry()
        left = identity.left_here(registry, str(whose[0]), str(whose[1]))
        off = not left and chat_apps.group_no_longer_theirs(registry, str(whose[1]), outbound.target_id)
    except identity.IdentityUnavailable:
        logger.warning("[Gateway] whether a reply's person is still in its space cannot be read; it waits")
        return None
    if left or off:
        logger.info("[Gateway] a %s reply of a person %s was dropped",
                    str(outbound.target_id).split(":", 1)[0],
                    "no longer in its space" if left else "whose Chat apps is off")
    return left or off


async def _person_left(outbound: OutboundMessage) -> bool | None:
    """:func:`_its_person_left`, off the loop; no store read for a reply
    that names no person's work."""
    if TURN_OF_KEY not in (outbound.context_metadata or {}):
        return False
    return await asyncio.to_thread(_its_person_left, outbound)


def _waiting_for(left: bool | None) -> str:
    """What a reply kept in the outbox waits for (its row's error)."""
    return "waiting for the accounts store" if left is None else "waiting for the chat-app links"


def _links_unknown() -> bool:
    """Whether, once Spaces is enforced, the chat-app links were never read
    (memory): a reply then waits in the outbox rather than go to a chat that
    may be unlinked (the stage 3 review, L4: it failed open)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    from kazma_core.spaces.chat_links import links_known

    return not links_known()


#: How often the outbox loop tries again what the platforms did not take.
_OUTBOX_POLL_S = 10.0
#: A reply sent later than this after its first try says it is late.
_LATE_AFTER_S = 60.0


def _earlier_reply_notice(text: str) -> str:
    """*text* opening with the line that an earlier reply may not have
    reached the person in full, in their language (chat_outbox)."""
    from kazma_core.language_lock import in_their_language

    line = in_their_language(
        text,
        "(An earlier message may not have reached you in full.)",
        "(ربما لم تصلك إحدى الرسائل السابقة كاملة.)",
    )
    return f"{line}\n\n{text}" if text else line


def _late_reply_notice(text: str) -> str:
    """*text* opening with the line that it is late, in their language."""
    from kazma_core.language_lock import in_their_language

    line = in_their_language(
        text,
        "(Sent late: Kazma could not reach the chat app earlier.)",
        "(أُرسلت متأخرة: تعذّر على Kazma الوصول إلى تطبيق المحادثة قبل ذلك.)",
    )
    return f"{line}\n\n{text}" if text else line


async def _alert_undeliverable(platform: str, error: str) -> None:
    """One alert for a reply that could not be delivered in two hours (the
    bell and the ops channels; ``ops_alerts`` keeps it to one per platform
    inside its cooldown). Never the reply's text."""
    from kazma_core.observability.ops_alerts import alert

    label = _PLATFORM_LABELS.get(platform, platform)
    logger.warning("[Gateway] a %s reply could not be delivered in two hours: %s", label, error)
    await asyncio.to_thread(
        alert, f"chat.reply_undeliverable.{platform}",
        f"A {label} reply could not be delivered",
        f"Kazma tried for two hours and {label} did not take it ({error or 'no answer'}). "
        "The next reply in that chat says an earlier message may not have arrived.",
        severity="warn",
    )


async def send_once(manager: Any, outbound: OutboundMessage) -> SendResult:
    """A caller that owns retries cannot also enqueue the same message here."""
    outbound = dataclasses.replace(outbound, durable=False)
    if hasattr(type(manager), "send_result"):
        return await manager.send_result(outbound)
    # External managers implementing the original acceptance-only API.
    accepted = await manager.send(outbound)
    if accepted is True:
        return SendResult.sent(outbound.target_id)
    if accepted is False:
        return SendResult.refused(f"{outbound.target_id.partition(':')[0]} did not take the message")
    return SendResult.from_backend(accepted, outbound.target_id, outbound.text)


class GatewayManager:
    """Orchestrates all adapters and the unified message bus.

    Responsibilities:
        - Owns the bounded asyncio.Queue (maxsize=100).
        - Starts/stops all registered adapters.
        - Consumes the queue and dispatches to the registered handler.
        - Signals shutdown via asyncio.Event (no zombie tasks).
        - Drains remaining messages on shutdown before exiting.

    Usage:
        manager = GatewayManager()
        manager.add_adapter(TelegramAdapter(token="..."))
        manager.on_message(my_brain_handler)

        # Option 1: FastAPI lifespan
        app = FastAPI(lifespan=manager.lifespan)

        # Option 2: Manual
        await manager.start()
        ...
        await manager.stop()
    """

    def __init__(self, max_queue_size: int = 100) -> None:
        self.adapters: list[BaseAdapter] = []
        self.queue: asyncio.Queue[IncomingMessage] = asyncio.Queue(
            maxsize=max_queue_size,
        )
        self._shutdown = asyncio.Event()
        self._handler: MessageHandler | None = None
        self._consumer_task: asyncio.Task[None] | None = None
        # Strong refs to per-message handler tasks (concurrent dispatch) so
        # CPython can't GC them mid-turn, and stop() can drain them.
        self._handler_tasks: set[asyncio.Task] = set()
        self._unanswered: dict[asyncio.Task, IncomingMessage] = {}
        self._dispatching: IncomingMessage | None = None
        self._started = False
        # Metrics
        self.metrics = MessageMetrics()
        # Rate feedback (optional, set via set_rate_feedback)
        self._rate_feedback: Any = None
        # Suggestions (optional, set via set_suggester)
        self._suggester: Any = None
        # Persistence references (set by app.py at startup)
        self._session_store: Any = None
        self._checkpointer: Any = None
        self._session_store_path: str = ""
        self._checkpointer_path: str = ""
        # The chat outbox (chat_outbox.py, resilience plan F3): set by the
        # app at startup; without one a reply is tried once, as before.
        self._outbox: Any = None
        self._outbox_task: asyncio.Task[None] | None = None

    def set_outbox(self, outbox: Any) -> None:
        """Keep every durable reply in *outbox* and try it again until the
        platform takes it (``ChatOutbox``)."""
        self._outbox = outbox

    def set_persistence(
        self,
        session_store: Any = None,
        checkpointer: Any = None,
        session_store_path: str = "",
        checkpointer_path: str = "",
    ) -> None:
        """Register persistence backends for status reporting."""
        self._session_store = session_store
        self._checkpointer = checkpointer
        self._session_store_path = session_store_path
        self._checkpointer_path = checkpointer_path

    def add_adapter(self, adapter: BaseAdapter) -> None:
        """Register a platform adapter."""
        self.adapters.append(adapter)
        logger.info("Registered adapter: %s", adapter.name)

    def adapter_named(self, name: str) -> BaseAdapter | None:
        """The running adapter of one platform, or None."""
        for adapter in self.adapters:
            if adapter.name == name:
                return adapter
        return None

    async def replace_adapter(self, name: str, new: BaseAdapter | None) -> None:
        """Put *new* in place of the platform's adapter, or remove it (None).

        The old adapter is halted first -- two connections on one token would
        each take some of the messages -- and the new one keeps the old one's
        place in the list. A gateway that has not started (or is stopping)
        only swaps the list: ``start`` starts what is there.
        """
        old = self.adapter_named(name)
        if old is not None:
            await old.halt()
            index = self.adapters.index(old)
            if new is None:
                del self.adapters[index]
            else:
                self.adapters[index] = new
        elif new is not None:
            self.adapters.append(new)
        if new is not None:
            logger.info("Registered adapter: %s", new.name)
            # Not once shutdown has begun: stop() would never wait for it.
            if self._started and not self._shutdown.is_set():
                await new.start(self.queue, self._shutdown)

    def connection_report(self) -> list[dict[str, str]]:
        """Each adapter's connection now, for the start card:
        ``{"name", "state", "detail"}`` (``BaseAdapter.connection_state``).
        Attribute reads only: the card polls it while the adapters connect."""
        report = []
        for adapter in self.adapters:
            state, why = adapter.connection_state()
            raw = str(adapter.name or "")
            report.append({
                "name": _PLATFORM_LABELS.get(raw, raw.title() or "Adapter"),
                "state": state,
                "detail": why,
            })
        return report

    def messages_in_progress(self, *, exclude: asyncio.Task[Any] | None = None) -> int:
        """Messages taken off the queue whose handling has not finished: a
        turn running, or one waiting for its chat's lock. ``exclude`` leaves
        out the caller's own message (``/status`` is one while it answers)."""
        return sum(1 for task in self._handler_tasks if not task.done() and task is not exclude)

    def set_rate_feedback(self, rate_feedback: Any) -> None:
        """Register a RateFeedbackManager for inbound rate limiting."""
        self._rate_feedback = rate_feedback
        logger.info("Rate feedback manager registered")

    def set_suggester(self, suggester: Any) -> None:
        """Register a PostTaskSuggester for next-step suggestions."""
        self._suggester = suggester
        logger.info("Suggestion manager registered")

    def on_message(self, handler: MessageHandler) -> None:
        """Register the Brain's message handler."""
        self._handler = handler

    async def start(self) -> None:
        """Start all adapters and the consumer loop."""
        if self._started:
            logger.warning("GatewayManager already started")
            return

        self._shutdown.clear()

        logger.info(
            "Starting gateway with %d adapter(s): [%s]",
            len(self.adapters),
            ", ".join(a.name for a in self.adapters),
        )

        # Start each adapter — they get the queue + shutdown signal
        for adapter in self.adapters:
            await adapter.start(self.queue, self._shutdown)

        # The chat outbox: a reply a dead process was sending may have left,
        # so it is never sent again; the rest are tried again in the loop.
        if self._outbox is not None:
            try:
                await asyncio.to_thread(self._outbox.recover)
            except (sqlite3.Error, OSError) as exc:
                logger.warning("[Gateway] the chat outbox could not be read: %s", exc)
            self._outbox_task = asyncio.create_task(self._outbox_loop(), name="gateway-outbox")

        # Start the consumer that dispatches to the Brain (always start,
        # even if no handler is registered — messages are dropped with a
        # warning instead of piling up and being silently lost)
        self._consumer_task = asyncio.create_task(
            self._consume(),
            name="gateway-consumer",
        )

        self._started = True
        logger.info(
            "Gateway started — bus active (maxsize=%d)",
            self.queue.maxsize,
        )

    async def stop(self) -> None:
        """Signal shutdown and wait for all adapters to exit cleanly.

        Shutdown sequence:
            1. Set the asyncio.Event — adapters see this and exit their loops.
            2. Wait for all adapter tasks to finish (with 5s timeout).
            3. Stop the consumer and the outbox.
            4. Account for queued messages and interrupted handlers.
        """
        if not self._started:
            return

        logger.info("Gateway shutting down...")

        # 1. Signal all adapters to stop
        self._shutdown.set()

        # 2. Wait for all adapters to exit -- together: each may take up to its
        # 5 s grace, and one after another they added up on every reload. One
        # adapter's failure must not skip the drain and consumer steps below.
        results = await asyncio.gather(
            *(adapter.stop() for adapter in self.adapters), return_exceptions=True
        )
        for adapter, result in zip(self.adapters, results, strict=True):
            if isinstance(result, Exception):
                logger.warning("[%s] Adapter stop failed: %s", adapter.name, result)

        # The adapters may already have closed their HTTP clients. Queue
        # shutdown notices for the next outbox pass, never replay a request
        # whose handler could have started an effect.
        # 3. Stop the consumer, and the outbox loop (its rows stay for the
        # next start).
        if self._outbox_task and not self._outbox_task.done():
            from kazma_core.bounded_cancel import cancel_and_wait

            await cancel_and_wait(self._outbox_task, what="gateway chat outbox")
        if self._consumer_task and not self._consumer_task.done():
            from kazma_core.bounded_cancel import cancel_and_wait

            await cancel_and_wait(self._consumer_task, what="gateway message consumer")

        interrupted = []
        for adapter in self.adapters:
            if getattr(adapter, "interrupted", None):
                interrupted.extend(adapter.interrupted)
                adapter.interrupted.clear()
        if self._dispatching is not None:
            interrupted.append(self._dispatching)
            self._dispatching = None
        while not self.queue.empty():
            interrupted.append(self.queue.get_nowait())

        # 4. Drain in-flight handler tasks (turns still being processed when
        # shutdown began) so they finish rather than being abandoned -- within
        # a bound: a handler stuck for good (2026-10-23, a typing indicator's
        # absorbed cancel) held this wait until the guard killed the server,
        # and the rest of the shutdown never ran.
        if self._handler_tasks:
            from kazma_core.bounded_cancel import cancel_and_wait

            pending = list(self._handler_tasks)
            _done, still = await asyncio.wait(pending, timeout=_HANDLER_DRAIN_S)
            if still:
                logger.warning(
                    "[Gateway] %d message handler(s) still running %.0f s into shutdown; cancelling",
                    len(still), _HANDLER_DRAIN_S,
                )
            for task in still:
                msg = self._unanswered.get(task)
                await cancel_and_wait(task, what=f"message handler {task.get_name()}")
                if msg is not None and task.cancelled():
                    interrupted.append(msg)
            for task in _done:
                if not task.cancelled() and task.exception() is not None:
                    logger.debug("[Gateway] handler ended with %r", task.exception())
            self._handler_tasks.clear()

        for msg in interrupted:
            await self._shutdown_notice(msg)
        self._started = False
        logger.info("Gateway stopped cleanly")

    async def _shutdown_notice(self, msg: IncomingMessage) -> None:
        """Explain the interruption without promising that no action ran."""
        from kazma_core.language_lock import in_their_language

        text = in_their_language(
            msg.text or "",
            "Kazma stopped before I could confirm a reply. Check the chat before repeating your request.",
            "توقفت كاظمه قبل أن أتمكن من تأكيد الرد. تحقّق من المحادثة قبل تكرار طلبك.",
        )
        context = dict(msg.context_metadata or {})
        from kazma_gateway.adapters.markup import MARKUP_KEYS

        for key in (*MARKUP_KEYS.values(), "native_reply_id", "voice_transcribed"):
            context.pop(key, None)
        notice = OutboundMessage(target_id=msg.reply_target(), text=text, context_metadata=context)
        if self._outbox is not None:
            try:
                if await asyncio.to_thread(self._outbox.begin, notice, pending=True):
                    return
            except (sqlite3.Error, OSError) as exc:
                logger.warning("[Gateway] could not queue shutdown notice (%s)", type(exc).__name__)
                return
        if not await self.send(notice):
            logger.warning("[Gateway] shutdown notice unconfirmed on %s", msg.platform)

    async def send(self, outbound: OutboundMessage) -> bool:
        """Compatibility API for replies whose retry is owned by our outbox."""
        return (await self.send_result(outbound)).outcome == "sent"

    async def send_result(self, outbound: OutboundMessage) -> SendResult:
        """Route one message. Preserve the receipt for the caller that owns retries."""
        if ":" not in outbound.target_id:
            logger.error(
                "target_id must be platform:id format: %s",
                outbound.target_id,
            )
            return SendResult.refused("invalid delivery target")

        platform = outbound.target_id.split(":", 1)[0]
        outbound = _with_its_person(outbound)
        left = await _person_left(outbound)
        if _links_unknown() or left is None:
            # Not yet known whether this chat is still linked, or its person
            # still in the space: kept for the outbox's next pass (a durable
            # reply), never sent on a guess.
            if self._outbox is not None and self._keeps(outbound):
                try:
                    row = await asyncio.to_thread(self._outbox.begin, outbound, pending=True)
                    if row is None:
                        logger.warning("[Gateway] could not keep a reply waiting for its link")
                except (sqlite3.Error, OSError) as exc:
                    logger.warning("[Gateway] the chat outbox could not keep a reply: %s", exc)
            logger.info("[Gateway] a %s reply waits: %s", platform,
                        "its person's place cannot be read" if left is None
                        else "the chat-app links are not read yet")
            return SendResult.refused(_waiting_for(left))
        if left or dropped_for_its_person(outbound.target_id):
            return SendResult.refused("the chat is no longer linked")
        # No chat app shows a markdown table: rows as lines (chat_tables).
        if outbound.text and "|" in outbound.text:
            from kazma_gateway.chat_tables import tables_to_lines

            as_lines = tables_to_lines(outbound.text)
            if as_lines != outbound.text:
                outbound = dataclasses.replace(outbound, text=as_lines)

        adapter = self.adapter_named(platform)
        if adapter is None:
            logger.error("No adapter for platform '%s'", platform)
            await self.metrics.record_error()
            return SendResult.refused(f"no {platform} adapter")

        outbox = self._outbox if self._keeps(outbound) else None
        row_id = None
        if outbox is not None:
            try:
                if await asyncio.to_thread(outbox.take_notice, outbound.target_id):
                    outbound = dataclasses.replace(outbound, text=_earlier_reply_notice(outbound.text))
                row_id = await asyncio.to_thread(outbox.begin, outbound)
            except (sqlite3.Error, OSError) as exc:
                logger.warning("[Gateway] the chat outbox could not keep a reply (sent once): %s", exc)
        result = await self._attempt(adapter, outbound)
        if row_id is not None:
            await self._settle(row_id, result, platform)
        return result

    @staticmethod
    def _keeps(outbound: OutboundMessage) -> bool:
        """Whether the outbox keeps this reply: a durable one with something
        in it, never an interaction's answer (its token expires in minutes)."""
        if not outbound.durable or not (outbound.text or outbound.attachments):
            return False
        return not (outbound.context_metadata or {}).get("native_reply_id")

    async def _attempt(self, adapter: BaseAdapter, outbound: OutboundMessage) -> SendResult:
        """Combine accepted parts and transport evidence before any retry decision."""
        import httpx

        from kazma_gateway import send_report

        with send_report.reporting() as report:
            try:
                ok = await adapter.send(outbound)
            except (TimeoutError, ConnectionError, httpx.TransportError) as exc:
                ok = False
                send_report.part_failed(exc)
                logger.warning("[Gateway] Send raised %s on %s", type(exc).__name__, adapter.name)
        result = report.result(ok, outbound.target_id, outbound.text)
        if result.outcome == "sent":
            await self.metrics.record_outbound()
        else:
            await self.metrics.record_error()
        return result

    async def _settle(self, row_id: str, result: SendResult, platform: str) -> None:
        """Record a try in the outbox, and say a reply that ran out of time."""
        error = "" if result.outcome == "sent" else str(result)
        try:
            state = await asyncio.to_thread(self._outbox.finish, row_id, result, None, error)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("[Gateway] the chat outbox could not record a send: %s", exc)
            return
        if state == "pending":
            logger.info("[Gateway] a %s reply was not taken; it is tried again shortly", platform)
        elif state in ("unknown", "partial"):
            logger.warning("[Gateway] a %s reply may not have arrived in full (%s); not sent again, "
                           "the next reply says so", platform, result.outcome)
        elif state == "undeliverable":
            await _alert_undeliverable(platform, error)

    async def _drain_outbox_once(self) -> int:
        """Try every reply that is due again. Returns how many were tried."""
        outbox = self._outbox
        if outbox is None:
            return 0
        to_send, gave_up = await asyncio.to_thread(outbox.claim_due)
        for row in gave_up:
            await _alert_undeliverable(row["platform"], row["error"])
        for row_id, outbound, first_tried in to_send:
            platform = outbound.target_id.split(":", 1)[0]
            left = await _person_left(outbound)
            if _links_unknown() or left is None:
                await asyncio.to_thread(outbox.finish, row_id, "not_sent", None,
                                        _waiting_for(left))
                continue
            if left or dropped_for_its_person(outbound.target_id):
                # Waiting for a chat whose person was unlinked, deleted or
                # disabled since (S3-07), or whose work's person may no
                # longer act in its space (2026-12): dropped, never sent.
                await asyncio.to_thread(outbox.finish, row_id, "dropped")
                continue
            adapter = self.adapter_named(platform)
            if adapter is None:
                await self._settle(row_id, SendResult.refused(f"no {platform} adapter"), platform)
                continue
            if time.time() - first_tried > _LATE_AFTER_S:
                outbound = dataclasses.replace(outbound, text=_late_reply_notice(outbound.text))
            if not await asyncio.to_thread(outbox.start_attempt, row_id):
                continue
            result = await self._attempt(adapter, outbound)
            await self._settle(row_id, result, platform)
        return len(to_send)

    async def _outbox_loop(self) -> None:
        """Every OUTBOX_POLL_S, try again what the platforms did not take."""
        from kazma_core.shutdown import sleep_or_shutdown

        while not self._shutdown.is_set():
            try:
                await self._drain_outbox_once()
            except (sqlite3.Error, OSError) as exc:
                logger.warning("[Gateway] the chat outbox pass failed: %s", exc)
            if await sleep_or_shutdown(_OUTBOX_POLL_S):
                return

    async def _consume(self) -> None:
        """Dequeue messages and dispatch to the registered handler."""
        logger.info("Message consumer started")
        while not self._shutdown.is_set():
            msg: IncomingMessage | None = None
            try:
                # stop() cancels the consumer. A direct get leaves the item
                # on the queue if cancelled before this task takes ownership.
                msg = await self.queue.get()
                self._dispatching = msg
                if self._shutdown.is_set():
                    return
                await self.metrics.record_inbound()

                # ── Rate feedback check ────────────────────────────
                if self._rate_feedback is not None:
                    if self._rate_feedback.is_limited(msg.sender_id):
                        self._dispatching = None
                        source = self.adapter_named(msg.platform)
                        if source is not None:
                            source.note_left_unanswered(msg, "rate_limited")
                        if self._rate_feedback.should_send_feedback(msg.sender_id):
                            feedback_text = self._rate_feedback.get_feedback_message(msg.sender_id)
                            # should_send_feedback already updates last_feedback timestamp
                            # Send feedback via the appropriate adapter
                            try:
                                feedback_msg = OutboundMessage(
                                    target_id=msg.reply_target(),
                                    text=feedback_text,
                                    # Carry the inbound metadata so
                                    # SlackAdapter resolves the channel
                                    # instead of treating slack:<user_id>
                                    # as a channel name (channel_not_found).
                                    context_metadata=msg.context_metadata,
                                )
                                await self.send(feedback_msg)
                            except Exception:
                                logger.debug("[Gateway] Failed to send rate limit feedback")
                        continue  # Skip dispatching to handler

                if self._handler:
                    # Dispatch each message concurrently so one long turn can't
                    # block every platform, and /steer /abort don't queue
                    # behind the very turn they're meant to interrupt (audit
                    # finding). Same-thread turns remain serialized by the
                    # handler's per-thread lock. The consumer loop only
                    # enqueues; per-message work (handler + post-task hints)
                    # runs in a tracked task, drained on stop().
                    handler = self._handler
                    suggester = self._suggester

                    async def _handle_one(
                        msg: IncomingMessage = msg,
                        handler: Any = handler,
                        suggester: Any = suggester,
                    ) -> None:
                        handler_ok = False
                        try:
                            await handler(msg)
                            handler_ok = True
                        except Exception:
                            logger.exception(
                                "Handler error for message from %s",
                                msg.sender_id,
                            )

                        # ── Post-task suggestions ────────────────────────
                        # Send next-step hints after the handler completes
                        # successfully — hinting after a failed turn is noise.
                        # detect_tool_intent analyzes the user's message for
                        # patterns that suggest a tool could help. Hints are
                        # already "💡 "-prefixed; do not prefix them again.
                        if handler_ok:
                            try:
                                hints = _tool_hints(msg, suggester)
                                if hints:
                                    hint_text = "\n".join(hints[:2])
                                    try:
                                        await self.send(OutboundMessage(
                                            target_id=msg.reply_target(),
                                            text=hint_text,
                                            context_metadata=msg.context_metadata,
                                        ))
                                    except Exception:
                                        logger.debug("[Gateway] Failed to send suggestion hints")
                            except Exception:
                                logger.debug("[Gateway] Suggestion detection failed")

                    from kazma_core.background import spawn_background

                    _t = spawn_background(_handle_one(), name="gateway-handler")
                    self._handler_tasks.add(_t)
                    self._unanswered[_t] = msg
                    _t.add_done_callback(self._handler_tasks.discard)
                    _t.add_done_callback(self._unanswered.pop)
                    self._dispatching = None
                else:
                    self._dispatching = None
                    logger.warning(
                        "[Gateway] Message from %s dropped — no handler registered",
                        msg.sender_id,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                self._dispatching = None
                # One message must not end the consumer: a raise here (a rate
                # limit of 0 divided by zero) killed gateway-consumer and
                # every chat app stopped answering, said only by asyncio's
                # "Task exception was never retrieved" (audit 2026-10-26
                # AUD-033). The message is recorded as left, then the loop
                # goes on.
                logger.exception("[Gateway] Consumer failed on a message; continuing")
                if msg is not None:
                    try:
                        source = self.adapter_named(msg.platform)
                        if source is not None:
                            source.note_left_unanswered(msg, "dispatch_failed")
                    except Exception:
                        logger.warning("[Gateway] Could not record the failed message", exc_info=True)
                continue
        logger.info("Message consumer stopped")

    @asynccontextmanager
    async def lifespan(self, app: Any) -> AsyncIterator[None]:
        """FastAPI lifespan context manager.

        Usage:
            app = FastAPI(lifespan=gateway.lifespan)
        """
        await self.start()
        try:
            yield
        finally:
            # Also when the app ends with an error: the adapters and the
            # consumer stopped only on a clean exit (SonarCloud review).
            await self.stop()

    @property
    def stats(self) -> dict[str, Any]:
        """Gateway statistics for monitoring."""
        return {
            "started": self._started,
            "shutdown_signalled": self._shutdown.is_set(),
            "adapters": [{"name": a.name, "running": a._running} for a in self.adapters],
            "queue_depth": self.queue.qsize(),
            "queue_maxsize": self.queue.maxsize,
            "handler_registered": self._handler is not None,
        }

    async def get_status(self) -> dict[str, Any]:
        """Full status for the Gateway Monitor panel.

        Returns:
            {
                "adapters": [{"platform", "status", "uptime_seconds"}],
                "persistence": {"session_store": {...}, "checkpointer": {...}, "active_threads": N},
                "threads": [{"thread_id", "platform", "display_name", "status", "last_active_seconds"}],
            }
        """
        import time as _time

        now = _time.time()

        # Adapter status: what the connection says, not whether its task
        # runs (a running adapter still connecting, or retrying a refused
        # token, used to read "connected").
        adapter_status = []
        for a in self.adapters:
            state, why = a.connection_state()
            adapter_status.append(
                {
                    "platform": a.name,
                    "status": _MONITOR_STATUS.get(state, state),
                    "detail": why,
                    "uptime_seconds": round(a.uptime, 1),
                }
            )

        # Persistence info. The type used to be hardcoded to sqlite, and an
        # empty path string read as "not configured" even when a Postgres
        # saver was attached. The object is the authority; the path is extra.
        saver = getattr(self._checkpointer, "_saver", self._checkpointer)
        saver_name = type(saver).__name__ if saver is not None else ""
        if self._checkpointer is None:
            cp_type = "sqlite"
            cp_path = self._checkpointer_path or "(not configured)"
        elif "Postgres" in saver_name:
            cp_type = "postgres"
            cp_path = self._checkpointer_path or "(postgres)"
        else:
            cp_type = "sqlite"
            cp_path = self._checkpointer_path or "(configured)"
        persistence: dict[str, Any] = {
            "session_store": {
                "type": "sqlite",
                "path": self._session_store_path or "(not configured)",
            },
            "checkpointer": {
                "type": cp_type,
                "path": cp_path,
            },
            "active_threads": 0,
        }

        # Thread info from session store
        threads: list[dict[str, Any]] = []
        if self._session_store is not None and hasattr(self._session_store, "list_active"):
            try:
                active_sessions = await self._session_store.list_active()
                persistence["active_threads"] = len(active_sessions)
                for session in active_sessions:
                    threads.append(
                        {
                            "thread_id": session.get("thread_id", ""),
                            "platform": session.get("platform", "unknown"),
                            "display_name": session.get("display_name", "unknown"),
                            "status": "active",
                            "last_active_seconds": round(now - session.get("updated_at", now), 1),
                        }
                    )
            except Exception:
                logger.debug("[Gateway] Could not list active sessions")

        return {
            "adapters": adapter_status,
            "persistence": persistence,
            "threads": threads,
            "metrics": self.metrics.snapshot(),
        }
