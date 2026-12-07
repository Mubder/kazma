"""Token-streaming adapter for the supervisor LLM path.

Kazma's LLM clients are custom httpx classes, not LangChain ``BaseChatModel``,
so LangGraph ``astream_events`` never emits ``on_chat_model_stream``. This
module is the industry-standard bridge:

1. Providers implement ``chat_stream()`` (async generator of ``StreamDelta``).
2. ``invoke_llm_chat()`` consumes that stream and injects synthetic
   ``on_chat_model_stream`` events into a per-thread queue.
3. SSE / WS already map that event to ``token`` / ``llm_delta`` frames.

LiteLLM egress: optional proxy for the generic ``LLMProvider`` only
(``kazma_core.llm_gateway``). Point ``KAZMA_LITELLM_URL`` at a proxy.
Local Ollama/LM Studio stay direct unless ``KAZMA_LITELLM_LOCAL=1``.
Native 4-branch providers stay direct (AGENTS.md §1). Kill-switch
``KAZMA_LITELLM=0``.

Kill-switch: ``KAZMA_LLM_STREAM=0`` falls back to blocking ``chat()``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "MIN_CHUNKS",
    "MIN_WINDOW_MS",
    "tool_delta_size",
    "GenerationClock",
    "StreamDelta",
    "answer_deltas",
    "bridged_event_stream",
    "emit_token_delta",
    "emit_tool_activity",
    "invoke_llm_chat",
    "register_delta_queue",
    "stream_enabled",
    "unregister_delta_queue",
]

logger = logging.getLogger(__name__)

_SENTINEL = object()


def _now() -> float:
    """The clock :class:`GenerationClock` reads (a test steps it)."""
    return time.monotonic()


#: The shortest window a rate is read from: below it a timer's grain and a
#: proxy's batching are most of what is measured (two chunks 1 ms apart
#: carrying 50 tokens read as 50,000 tokens per second).
MIN_WINDOW_MS = 250.0
#: The fewest output chunks a window spans: the first opens it, so at least
#: three more carry the tokens it is read from.
MIN_CHUNKS = 4


def tool_delta_size(tool_calls: Any) -> int:
    """The output a streamed tool-call delta carries: its name and argument
    characters (an OpenAI-shaped ``delta.tool_calls`` list)."""
    size = 0
    for call in tool_calls if isinstance(tool_calls, list) else []:
        function = (call or {}).get("function") if isinstance(call, dict) else None
        if isinstance(function, dict):
            size += len(str(function.get("name") or "")) + len(str(function.get("arguments") or ""))
    return size


class GenerationClock:
    """How fast a streamed call produced its output: the reply's tokens per
    second (``llm_ledger.turn_generation``).

    A provider's stream loop calls :meth:`tick` on every chunk that carries
    output -- answer text, streamed reasoning (its tokens are output tokens
    too), a tool call's arguments -- with the characters it carries, and
    never on one that carries none (the role, the finish reason, the usage).
    The time before the first is the provider reading the prompt; it is not
    generation.

    One measure (the review of 63a8a72e8): the window runs from the first
    output chunk to the last, and only the tokens of the chunks after the
    first are in it (the first chunk's tokens arrived with no time of their
    own), by their share of the output's characters. Reasoning a provider
    counts in its output tokens but never streams (OpenAI's o-series and
    gpt-5 on chat completions, Gemini's hidden thinking) is taken out, or
    the window would credit it with time it was not given. A window under
    :data:`MIN_WINDOW_MS` or :data:`MIN_CHUNKS` is no measure: the call is
    in no rate (never timed by its duration, which holds the time to the
    first token).
    """

    __slots__ = ("_first", "_first_size", "_last", "_reasoning", "_size", "_ticks")

    def __init__(self) -> None:
        self._first = 0.0
        self._last = 0.0
        self._ticks = 0
        self._first_size = 0
        self._size = 0
        self._reasoning = False

    def tick(self, size: int = 1, *, reasoning: bool = False) -> None:
        """A chunk carrying *size* characters of output arrived now;
        *reasoning*: some of it is streamed reasoning."""
        now = _now()
        size = max(0, int(size))
        if not self._ticks:
            self._first = now
            self._first_size = size
        self._last = now
        self._ticks += 1
        self._size += size
        self._reasoning = self._reasoning or reasoning

    @property
    def generation_ms(self) -> float | None:
        """First to last output chunk, in milliseconds; None when the
        window is too short or spans too few chunks to be a measure."""
        window = (self._last - self._first) * 1000.0
        if self._ticks < MIN_CHUNKS or window < MIN_WINDOW_MS:
            return None
        return window

    @property
    def reasoning_streamed(self) -> bool:
        """Whether any chunk carried reasoning."""
        return self._reasoning

    def window_share(self) -> float:
        """The share of the output inside the window (every chunk but the
        first), by characters; by chunks when no size was given."""
        if self._size > 0:
            return max(0.0, (self._size - self._first_size) / self._size)
        return (self._ticks - 1) / self._ticks if self._ticks else 0.0

    def timing(self, usage: Any) -> tuple[float | None, float | None]:
        """``(generation_ms, generation_tokens)`` of the call whose *usage*
        the provider reported: the window and the output tokens produced in
        it; ``(None, None)`` when there is no measure (a short window, no
        output tokens reported, or none left once hidden reasoning is out)."""
        window = self.generation_ms
        if window is None:
            return None, None
        from kazma_core.token_usage import token_counts

        output = token_counts(usage).completion
        if not self._reasoning:
            output -= _hidden_reasoning_tokens(usage)
        tokens = output * self.window_share()
        if tokens <= 0:
            return None, None
        return window, tokens


def _hidden_reasoning_tokens(usage: Any) -> int:
    """The reasoning tokens *usage* reports (``completion_tokens_details.
    reasoning_tokens``, ``output_tokens_details.reasoning_tokens``): output
    tokens of a call whose reasoning was not streamed. 0 when none named."""
    if not isinstance(usage, Mapping):
        return 0
    for key in ("completion_tokens_details", "output_tokens_details"):
        details = usage.get(key)
        if isinstance(details, Mapping):
            value = details.get("reasoning_tokens")
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
    return 0


@dataclass
class StreamDelta:
    """One chunk from a streaming LLM completion.

    Token text is in ``content``. The generator MUST yield a final delta
    with ``response`` set (the assembled ``LLMResponse``) so callers can
    keep the existing ``chat()`` contract.
    """

    content: str = ""
    #: The model's thinking text, as it streams: never the answer, never in
    #: ``content`` or the final response's ``content``. The web chat shows it
    #: apart when the owner asks for it (``agent/show_thinking.py``).
    thinking: str = ""
    #: Text this call streamed that was thinking after all (a model that
    #: thinks with no opening tag): no longer the turn's words.
    retract: str = ""
    response: Any = None
    finish_reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


def answer_deltas(shown: str = "", thinking: str = "") -> list[StreamDelta]:
    """The deltas a provider's stream loop yields for one step: the thinking
    text first, then the answer text it may show; none for empty text. One
    place, so every client sends the two apart, in the same order."""
    out: list[StreamDelta] = []
    if thinking:
        out.append(StreamDelta(thinking=thinking))
    if shown:
        out.append(StreamDelta(content=shown))
    return out


# thread_id → asyncio.Queue that SSE/WS already consume as astream_events.
_delta_queues: dict[str, asyncio.Queue[Any]] = {}

#: Seconds between two thinking frames of one call: a provider streams its
#: thinking in a chunk per few characters, and a frame per chunk filled the
#: thread's 2,000-frame journal on a long think. Pieces in between are sent
#: together; a token, and the call's end, send what is held first.
THINKING_FRAME_S = 0.2

#: Threads told once that a thinking piece was dropped (a full queue).
_thinking_drop_said: set[str] = set()

#: The threads whose consumer asked for the model's thinking text
#: (``register_delta_queue(..., thinking=True)``: the web chat with
#: ``agent.show_thinking`` on). Every other thread is sent none.
_thinking_threads: set[str] = set()

#: Places of a bounded delta queue that tokens leave free: a token is dropped
#: before the queue is full, so a retraction (and a tool row) still finds
#: room. A retraction lost to a full queue left the thinking in the turn's
#: narration (the review of d3ae5b2c8, N6).
_CONTROL_ROOM = 16


def _token_room(queue: asyncio.Queue[Any]) -> bool:
    """Whether a token may still go on *queue*."""
    return queue.maxsize <= 0 or queue.qsize() < max(1, queue.maxsize - _CONTROL_ROOM)


def _queued_tail(pieces: list[tuple[str, bool]], length: int) -> str:
    """The part of the last *length* characters of *pieces* (each a token and
    whether it was queued) that reached the consumer, in order; the pieces it
    covers are taken off *pieces*. A token dropped from a full queue was never
    painted, so it is not taken back: what is taken back is exactly the end
    of what the consumer holds."""
    out: list[str] = []
    left = length
    while pieces and left > 0:
        text, queued = pieces[-1]
        part = text[-left:] if left < len(text) else text
        left -= len(part)
        if queued:
            out.append(part)
        if len(part) == len(text):
            pieces.pop()
        else:
            pieces[-1] = (text[: len(text) - len(part)], queued)
    return "".join(reversed(out))


def stream_enabled() -> bool:
    """True unless the operator killed streaming (``KAZMA_LLM_STREAM=0``)."""
    raw = (os.environ.get("KAZMA_LLM_STREAM") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def register_delta_queue(
    thread_id: str, queue: asyncio.Queue[Any], *, thinking: bool = False
) -> str:
    """Bind *queue* as the token sink for *thread_id*. Returns the id.
    *thinking*: the consumer shows the model's thinking text, so it is sent
    (``on_chat_model_thinking``); without it none is."""
    tid = (thread_id or "").strip()
    if tid:
        _delta_queues[tid] = queue
        if thinking:
            _thinking_threads.add(tid)
        else:
            _thinking_threads.discard(tid)
    return tid


def _wake_delta_queues() -> None:
    """At shutdown, wake every stream waiting on its token queue (FA-261)."""
    from kazma_core.shutdown import SHUTDOWN_WAKE

    for queue in list(_delta_queues.values()):
        try:
            queue.put_nowait(SHUTDOWN_WAKE)
        except asyncio.QueueFull:
            continue  # a full queue wakes its reader anyway


def _install_waker() -> None:
    from kazma_core.shutdown import add_shutdown_waker

    add_shutdown_waker(_wake_delta_queues)


_install_waker()


def unregister_delta_queue(thread_id: str) -> None:
    """Drop the token sink for *thread_id* (idempotent)."""
    tid = (thread_id or "").strip()
    if tid:
        _delta_queues.pop(tid, None)
        _thinking_threads.discard(tid)
        _thinking_drop_said.discard(tid)


def _resolve_stream_thread(thread_id: str | None) -> str:
    """The delivery thread for an injected event, or ``""``."""
    tid = (thread_id or "").strip()
    if tid:
        return tid
    try:
        from kazma_core.safety.hitl import get_current_thread_id

        return (get_current_thread_id() or "").strip()
    except Exception:
        return ""


def emit_tool_activity(
    phase: str,
    tool_name: str,
    *,
    call_id: str = "",
    inputs: Any = None,
    result: Any = None,
    error: str = "",
    thread_id: str | None = None,
) -> None:
    """Inject a synthetic ``on_tool_start`` / ``on_tool_end`` for the turn.

    Kazma's tool worker calls ``tool_registry.execute()`` directly rather
    than invoking a LangChain tool runnable, so ``astream_events`` emits no
    ``on_tool_*`` events for it — measured: a turn that really writes a file
    produces only ``on_chain_*``. Both transports derive their tool activity
    from those events (``sse_chat/_streaming.py`` on_tool_start/end and
    ``tracing/events.py`` -> ``tool_lifecycle``), so the workbench's tool
    rows had no producer at all: a finished turn's stored activity carried
    gate rows and nothing else, and "thoughts remain available after the
    final answer" (``docs/plans/UNIFIED_TURN_BLOCK.md`` requirement 3) had
    nothing behind it for tools.

    This injects into the SAME per-thread queue :func:`emit_token_delta`
    uses, in the SAME vocabulary the consumers already implement, so both
    mouths light up without a new frame type, a new mapping or a second
    broker (plan §9: no new broker is justified by this work). The model's
    own ``tool_call_id`` rides along as ``run_id`` — the stable identity the
    projector keys the activity row by.

    Never raises: activity is observability, and losing a row must never
    fail the tool that produced it.
    """
    tid = _resolve_stream_thread(thread_id)
    if not tid:
        return
    queue = _delta_queues.get(tid)
    if queue is None:
        return
    name = str(tool_name or "tool")
    if phase == "start":
        event: dict[str, Any] = {
            "event": "on_tool_start",
            "name": name,
            "run_id": str(call_id or ""),
            "data": {"input": inputs if isinstance(inputs, dict) else {"args": str(inputs or "")}},
        }
    else:
        # A failed call still ends. The SSE pump maps on_tool_start and
        # on_tool_end and nothing else, so emitting on_tool_error would
        # leave a row stuck at "running" forever on the primary transport
        # — the error text goes in the output instead, where every
        # consumer already reads it.
        event = {
            "event": "on_tool_end",
            "name": name,
            "run_id": str(call_id or ""),
            "data": {"output": str(error) if error else result},
        }
        if error:
            event["data"]["error"] = str(error)
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:
        logger.debug("[llm_stream] delta queue full — dropping tool activity thread=%s", tid[:12])
    except Exception:
        logger.debug("[llm_stream] tool activity emit failed thread=%s", tid[:12], exc_info=True)


def emit_token_delta(content: str, *, thread_id: str | None = None) -> bool:
    """Inject a synthetic ``on_chat_model_stream`` event for SSE/WS.

    Looks up the queue by ``thread_id`` or the HITL ``get_current_thread_id()``
    ContextVar (set on every chat transport). Never raises. True when the
    token was queued.
    """
    text = content if isinstance(content, str) else str(content or "")
    if not text:
        return False
    tid = (thread_id or "").strip()
    if not tid:
        try:
            from kazma_core.safety.hitl import get_current_thread_id

            tid = (get_current_thread_id() or "").strip()
        except Exception:
            tid = ""
    if not tid:
        return False
    queue = _delta_queues.get(tid)
    if queue is None:
        return False
    event = {
        "event": "on_chat_model_stream",
        "name": "llm",
        "data": {"chunk": {"content": text}},
    }
    if not _token_room(queue):
        # Bounded SSE queue: drop tokens rather than block the LLM read, and
        # before it is full (_CONTROL_ROOM). Post-stream backfill still
        # paints the final answer.
        logger.debug("[llm_stream] delta queue full — dropping token thread=%s", tid[:12])
        return False
    try:
        queue.put_nowait(event)
        return True
    except asyncio.QueueFull:
        logger.debug("[llm_stream] delta queue full — dropping token thread=%s", tid[:12])
    except Exception:
        logger.debug("[llm_stream] emit failed thread=%s", tid[:12], exc_info=True)
    return False


def _emit_thinking_delta(text: str, *, thread_id: str | None = None) -> bool:
    """Inject the model's thinking text as ``on_chat_model_thinking`` for a
    consumer that asked for it (``register_delta_queue(..., thinking=True)``).
    Never raises; True when it was queued. It is not a token: no consumer
    adds it to the answer. Like a token it leaves ``_CONTROL_ROOM`` free."""
    piece = text if isinstance(text, str) else str(text or "")
    if not piece:
        return False
    tid = _resolve_stream_thread(thread_id)
    if not tid or tid not in _thinking_threads:
        return False
    queue = _delta_queues.get(tid)
    if queue is None:
        return False
    if _token_room(queue):
        try:
            queue.put_nowait({"event": "on_chat_model_thinking", "name": "llm", "data": {"text": piece}})
            return True
        except asyncio.QueueFull:
            pass
    # Said once per thread: the page's block then lacks this piece (the
    # answer is not affected; its tokens leave room the same way).
    if tid not in _thinking_drop_said:
        _thinking_drop_said.add(tid)
        logger.warning("[llm_stream] the page reads slower than the model thinks: thinking text "
                       "was dropped (thread=%s)", tid[:12])
    return False


class _ThinkingBatch:
    """A call's thinking pieces, sent at most every :data:`THINKING_FRAME_S`
    seconds (and before a token, and at the call's end): one frame per
    provider chunk filled the journal on a long think."""

    __slots__ = ("_at", "_held", "said")

    def __init__(self) -> None:
        self._held: list[str] = []
        self._at = 0.0  # when the last frame went
        self.said = False  # any thinking at all

    def add(self, piece: str) -> None:
        self._held.append(piece)
        self.said = True
        if _now() - self._at >= THINKING_FRAME_S:
            self.flush()

    def flush(self) -> None:
        if self._held:
            _emit_thinking_delta("".join(self._held))
            self._held = []
            self._at = _now()


def emit_retraction(text: str, *, thread_id: str | None = None) -> None:
    """Tell the stream's consumer that *text*, the end of what it was sent as
    tokens, was thinking after all (``on_chat_model_retract``). Never raises.
    Tokens leave room for it (``_CONTROL_ROOM``); it is lost only when that
    room is taken by other control events (tool rows) too."""
    tid = _resolve_stream_thread(thread_id)
    queue = _delta_queues.get(tid) if tid and text else None
    if queue is None:
        return
    try:
        queue.put_nowait({"event": "on_chat_model_retract", "name": "llm", "data": {"text": str(text)}})
    except asyncio.QueueFull:
        logger.debug("[llm_stream] delta queue full, a retraction dropped (thread=%s)", tid[:12])


def _has_chat_stream(client: Any) -> bool:
    """True when *client*'s class implements an async-generator ``chat_stream``.

    ``MagicMock`` instances auto-create ``chat_stream`` on the instance; we
    inspect the **class** so supervisor tests that stub ``.chat`` keep working.
    """
    attr = getattr(type(client), "chat_stream", None)
    if attr is None:
        return False
    fn = inspect.unwrap(attr)
    return inspect.isasyncgenfunction(fn)


async def invoke_llm_chat(
    client: Any,
    *args: Any,
    emit_deltas: bool = True,
    thread_id: str | None = None,
    **kwargs: Any,
) -> Any:
    """Call ``chat_stream`` when available, else ``chat()``.

    Token deltas are pushed onto the per-thread queue (if any). Used by the
    supervisor, nudge recovery, respond-node synthesis, and failover so every
    user-visible LLM call can stream.

    ``emit_deltas=False`` (S3-2) is for RECOVERY attempts after an earlier
    attempt of the same user-visible call already streamed partial deltas:
    the consumer appends, so re-streaming from token 0 paints the incident's
    duplicated prefix. A quiet attempt delivers its text via the final
    response + turn_complete backfill (replace semantics).

    The model's thinking text goes to the consumer apart from the tokens
    (:func:`_emit_thinking_delta`): as it streams, or the answer's
    ``thinking`` once when the call did not stream any. It never reaches
    the response's ``content``.
    """
    from kazma_core.agent.supervisor_watchdog import heartbeat_ticker

    async with heartbeat_ticker(
        _resolve_stream_thread(thread_id),
        "model",
        provider_bounded=True,
    ):
        if stream_enabled() and _has_chat_stream(client):
            response: Any = None
            # What this call streamed, and whether each token reached the queue:
            # a retraction takes back only what the consumer was given.
            pieces: list[tuple[str, bool]] = []
            thought = _ThinkingBatch()  # thinking text streamed, sent in frames
            try:
                async for delta in client.chat_stream(*args, **kwargs):
                    if getattr(delta, "thinking", None) and emit_deltas:
                        thought.add(str(delta.thinking))
                    if getattr(delta, "content", None) and emit_deltas:
                        thought.flush()  # what was thought before the words
                        pieces.append((str(delta.content), emit_token_delta(delta.content)))
                    if getattr(delta, "retract", None) and emit_deltas:
                        emit_retraction(_queued_tail(pieces, len(str(delta.retract))))
                    if getattr(delta, "response", None) is not None:
                        response = delta.response
            except TypeError:
                # Subclass chat_stream signature mismatch — fall back.
                logger.debug("[llm_stream] chat_stream TypeError — falling back to chat()")
                return _with_thinking_said(await client.chat(*args, **kwargs), emit_deltas)
            finally:
                thought.flush()
            if response is None:
                from kazma_core.llm_provider import LLMError

                raise LLMError(
                    "LLM stream ended without a final response",
                    transient=True,
                )
            return response if thought.said else _with_thinking_said(response, emit_deltas)
        return _with_thinking_said(await client.chat(*args, **kwargs), emit_deltas)


def _with_thinking_said(response: Any, emit: bool) -> Any:
    """*response*, its thinking text sent to the consumer once (a call that
    did not stream it: the blocking path, a stream's one-chunk fallback)."""
    text = getattr(response, "thinking", "")
    if emit and isinstance(text, str) and text:
        _emit_thinking_delta(text)
    return response


async def bridged_event_stream(
    thread_id: str,
    source: AsyncIterator[dict[str, Any]],
) -> AsyncIterator[dict[str, Any]]:
    """Merge LangGraph ``astream_events`` with injected token deltas.

    Token emits from ``invoke_llm_chat`` land on the same queue the
    consumer reads, so EventBridge / SSE see ``on_chat_model_stream``.
    """
    # Bounded: a slow consumer (SSE backpressure) used to grow this queue
    # without bound. The terminal frame has replace semantics, so dropping
    # the oldest buffered event on overflow loses at most a transient
    # token delta, never the final text.
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=1000)
    register_delta_queue(thread_id, queue)

    def _drop_oldest(item: Any) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()  # drop the oldest buffered event
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                logger.warning(
                    "[llm_stream] bridged queue overflow (thread=%s) — event dropped",
                    thread_id,
                )

    async def _pump() -> None:
        try:
            async for ev in source:
                _drop_oldest(ev)
        except Exception as exc:  # noqa: BLE001 — forwarded to consumer
            _drop_oldest(exc)
        finally:
            _drop_oldest(_SENTINEL)

    pump = asyncio.create_task(_pump())
    try:
        while True:
            item = await queue.get()
            if item is _SENTINEL:
                break
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        unregister_delta_queue(thread_id)
        if not pump.done():
            from kazma_core.bounded_cancel import cancel_and_wait

            await cancel_and_wait(pump, what=f"event pump of {thread_id}")
