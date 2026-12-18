"""How long a background model call may take, and how hard it thinks.

One table, keyed by the work a call is for (the recall fixes plan's B1 and
B1b, ``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``).

Every client the model registry builds bounded every call at 60 seconds
(``LLMConfig.timeout``): httpx's read bound, the longest wait for the next
bytes. A turn's answer is streamed, so there it limits a silence between
chunks. Memory's own calls (the deep pass, the weekly summaries and
roll-ups, the lesson refiner, the V1 backfill) are not streamed, so for
them 60 seconds covered all of a thinking model's thinking: W9 lost 250 of
MemoryAgentBench's 1,461 chunks' deep passes and GroupMemBench crawled at
about 230 messages an hour on 2,814 timeouts. The turns that were cut were
the ones with the most in them.

Nobody waits on background work, so its bound covers a call that reaches
its output limit (16,384 tokens, ``LLMConfig.max_tokens``) at a slow but
healthy provider speed: :data:`BACKGROUND_S` is that many tokens at 55 a
second, about two-fifths of the speed W9's provider reached on its longest
answered call. A call a person waits on keeps the client's own 60 seconds.

How a bound reaches the wire: ``llm_ledger.ledgered_chat`` (the one door
memory's calls go through) opens :func:`bound_call` for its ``work``, and
every client style the registry builds applies the call's bound to each
request it sends (:func:`bound_request`, an httpx request hook; Bedrock
builds an SDK client per bound, with the bound as its read timeout). The bound travels in the call's context rather
than as a ``chat()`` argument, so a failover chain, a reply cache or a
person's own-key twin between the caller and the transport carries it
without knowing of it. A ``work`` the table does not hold is refused
(:class:`UnknownWork`): no caller can forget its bound.

The reasoning level (B1b) rides with the bound: ``default`` is the model's
own thinking (nothing is sent); anything else is a level ``chat(reasoning=)``
takes, sent where the endpoint has a switch (:func:`call_reasoning`). A
caller's own level always wins.
"""

from __future__ import annotations

import contextlib
import contextvars
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "BACKGROUND_S", "BOUNDS", "CEILING_S", "CONNECT_S", "LEVELS", "PERSON_WAITS_S",
    "CallBound", "UnknownWork", "bound_call", "bound_for", "bound_request", "call_reasoning",
    "current_bound", "request_timeout", "sends_once",
]

#: A call a person waits on: the client's own bound (``LLMConfig.timeout``).
#: A turn's stream keeps it, and so does every call made outside a bound.
PERSON_WAITS_S = 60.0
#: Background work: 16,384 output tokens at 55 tokens a second.
BACKGROUND_S = 300.0
#: No work is bounded past this without the main session's word (B1 item 4).
CEILING_S = 600.0
#: How long the connection itself may take, as every client style has it.
CONNECT_S = 10.0
#: ``default`` sends nothing (the model's own thinking); the rest are the
#: levels ``LLMProvider.chat(reasoning=...)`` takes.
LEVELS = ("default", "off", "low", "high", "max")


@dataclass(frozen=True)
class CallBound:
    """The bound one kind of work's model calls get. ``timeout_s`` None is
    the client's own bound: something waits on the call (a swarm task's
    result), so it is not background work."""

    work: str
    timeout_s: float | None
    reasoning: str = "default"
    #: The client sends the call's request once: never a second time inside
    #: one ``chat()`` after a send that may have reached the provider (a
    #: cut-off answer asked again at twice the limit, a direct send after
    #: the LiteLLM gateway timed out). For work that reserved one send's
    #: worst case before sending: a council's seat takes the cut answer as
    #: its turn, and its engine's own next attempt reserves again.
    send_once: bool = False


#: The work each ``ledgered_chat`` caller names, and its bound. A new kind of
#: background call is one line here (``tests/test_background_call_bounds.py``
#: reads every ``ledgered_chat(`` from the source and refuses a ``work`` this
#: table does not hold).
BOUNDS: dict[str, CallBound] = {
    # The deep pass (``belief_extractor._llm_extract``).
    "deep_pass": CallBound("deep_pass", BACKGROUND_S),
    # The weekly summaries and their roll-ups (``topic_summaries``).
    "summaries": CallBound("summaries", BACKGROUND_S),
    # The lesson refiner after a chat turn (``skills/self_improvement``,
    # ``analyze_and_apply_chat_turn``): nobody waits on it.
    "lessons": CallBound("lessons", BACKGROUND_S),
    # A swarm task's lesson step (``SelfImprovement.analyze``): the swarm
    # runs it inline, before the task's result returns and inside its
    # watchdog's budget, so it keeps the client's own bound, as before B1
    # (the review of B1: 300 s a worker could reap a finished task).
    "swarm_lessons": CallBound("swarm_lessons", None),
    # The V1 backfill (``memory/backfill_v2``).
    "backfill": CallBound("backfill", BACKGROUND_S),
    # The memory tidy-up's proposals (``memory/tidy_propose``): a run the
    # person started and does not wait on call by call.
    "memory_tidy": CallBound("memory_tidy", BACKGROUND_S),
    # A council seat's turn and its final view (``council/seat``): the
    # person reads the page, not each call, and a thinking model's turn
    # passes the client's own 60 s.
    "council_seat": CallBound("council_seat", BACKGROUND_S, send_once=True),
    "council_close": CallBound("council_close", BACKGROUND_S, send_once=True),
}


class UnknownWork(LookupError):
    """A model call named a ``work`` the bound table does not hold."""


def bound_for(work: str) -> CallBound:
    """*work*'s bound; :class:`UnknownWork` when the table holds none."""
    found = BOUNDS.get(str(work or ""))
    if found is None:
        raise UnknownWork(f"no call bound for work {work!r}: add it to kazma_core.call_bounds.BOUNDS")
    return found


_CURRENT: contextvars.ContextVar[CallBound | None] = contextvars.ContextVar("kazma_call_bound", default=None)


@contextlib.contextmanager
def bound_call(work: str) -> Iterator[CallBound]:
    """The model call made inside this block is *work*'s: every request its
    client sends carries *work*'s bound and reasoning level."""
    bound = bound_for(work)
    token = _CURRENT.set(bound)
    try:
        yield bound
    finally:
        _CURRENT.reset(token)


def current_bound() -> CallBound | None:
    """The bound of the call being made here, or None (a person's call)."""
    return _CURRENT.get()


def sends_once() -> bool:
    """Whether the call being made here is sent once (``CallBound.send_once``)."""
    bound = _CURRENT.get()
    return bound is not None and bound.send_once


def request_timeout() -> dict[str, float | None] | None:
    """httpx's per-request timeout for the call being made, as a request's
    ``extensions["timeout"]`` holds it; None outside a bound."""
    bound = _CURRENT.get()
    if bound is None or bound.timeout_s is None:
        return None
    import httpx

    return httpx.Timeout(bound.timeout_s, connect=CONNECT_S).as_dict()


async def bound_request(request: Any) -> None:
    """httpx request hook: give *request* the call's bound. Every client
    style builds its ``httpx.AsyncClient`` with it
    (``event_hooks={"request": [bound_request]}``); a request sent outside a
    bound keeps the client's own timeout. The bound only ever lengthens a
    wait: a client configured longer than it (``llm.timeout``) keeps its own,
    and a wait with no limit (None) keeps none (the review of B1)."""
    timeout = request_timeout()
    if timeout is None:
        return
    held = request.extensions.get("timeout") or {}
    merged = {}
    for key, bound in timeout.items():
        own = held.get(key, bound) if isinstance(held, dict) else bound
        merged[key] = None if own is None or bound is None else max(float(own), float(bound))
    if isinstance(held, dict) and "connect" in held:
        merged["connect"] = held["connect"]
    request.extensions["timeout"] = merged


def call_reasoning(asked: str | None) -> str | None:
    """The reasoning level a call sends: the caller's own when it named one,
    else its work's when that is not the model's default, else None."""
    if asked is not None:
        return asked
    bound = _CURRENT.get()
    if bound is None or bound.reasoning == "default":
        return None
    return bound.reasoning
