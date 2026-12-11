"""One way to write down a gate decision: registry, transcript, journal.

A HITL gate is decided by a person (the web card, a Telegram/Discord/Slack
button), by the approval-timeout watchdog, or by the WS debug path. Each of
them used to record the decision its own way, and each missed something:

* the watchdog claimed the registry row but never stamped the transcript
  part, so the chat kept the card ``pending`` forever -- a turn that renders
  with a dead Approve row and no answer, ``text-missing`` on every reload
  (live 2026-09-26, turn 9bdd89fd93cb);
* the platform buttons claimed the registry row but neither stamped the
  transcript nor told the journal, so a browser watching that thread never
  saw the decision.

:func:`record_gate_decision` is the one writer. Execution paths require the
durable registry CAS and resuming intent BEFORE painting the transcript or
journal. Failure keeps the graph paused. The remaining projections are
best-effort: their failure cannot erase the recorded decision. Legacy
projection-only callers retain their stamp/CAS/frame ordering.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["DECISIONS", "GateAskerLeft", "GateDecisionUnavailable", "GateNotYours", "KAZMA_DECISIONS",
           "record_gate_decision", "resolve_decision_turn"]


class GateDecisionUnavailable(RuntimeError):
    """Execution stays paused because the decision could not be persisted."""


class GateNotYours(PermissionError):
    """A person decided a card that is not theirs to answer (Spaces S2-05):
    nothing was recorded and the gate stays pending."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"this approval is not yours to answer ({code})")


class GateAskerLeft(GateNotYours):
    """A person answered a card whose asker may no longer act in its space
    (2026-12, ``spaces.approvals.resume_refusal``): carried out, the answer
    would resume the turn as them. Nothing was recorded; Kazma closes the
    card as denied (``kazma_ui.departed_cards``). *whose* is the card's
    ``hitl_answerers.GateWhose``."""

    def __init__(self, whose: Any = None) -> None:
        super().__init__("asker_left")
        self.whose = whose


#: decision -> (transcript/journal state, registry decision)
DECISIONS: dict[str, tuple[str, str]] = {
    "approved": ("approved", "approve"),
    "denied": ("denied", "deny"),
    "timeout": ("timeout", "deny"),
    # Kazma closing the card of a person who may no longer act in its space
    # (2026-12): a denial nobody pressed, never approved.
    "departed": ("denied", "deny"),
}
#: The decisions that are nobody's answer: no person's rule is asked.
KAZMA_DECISIONS = frozenset({"timeout", "departed"})


def _resolve_turn(thread_id: str, session_id: str, turn_id: str) -> tuple[str, str]:
    """The session and EXISTING turn the decision belongs to, or blanks.

    ``resolve_reply_turn`` mints a fresh id when no turn is open; stamping
    under that would add an empty bubble holding nothing but the card (a
    platform button on a thread no browser has a turn for). So a resolved id
    counts only when the session already has an assistant row under it.
    """
    if session_id and turn_id:
        return session_id, turn_id
    try:
        from kazma_ui.reply_sink import resolve_reply_turn
        from kazma_ui.session_manager import get_session_manager

        owner = get_session_manager().get_by_thread_id(thread_id)
        if owner is None:
            return session_id, turn_id
        session_id = session_id or str(getattr(owner, "session_id", "") or "")
        if session_id and not turn_id:
            candidate = str(resolve_reply_turn(thread_id, session_id) or "")
            rows = getattr(owner, "messages", None) or []
            if candidate and any(
                isinstance(m, dict)
                and str(m.get("role") or "") == "assistant"
                and str(m.get("turn_id") or "") == candidate
                for m in rows
            ):
                turn_id = candidate
    except Exception:  # noqa: BLE001 -- no turn found is "do not stamp", never an error
        logger.warning("[gate-decision] turn lookup failed", exc_info=True)
    return session_id, turn_id


def resolve_decision_turn(thread_id: str, session_id: str = "", turn_id: str = "") -> tuple[str, str]:
    """The session and existing turn a decision's card is stamped in, as
    :func:`record_gate_decision` finds them (blanks when there is none):
    for a card stamped again after it (``chat_runs_end.settle_refused_card``).
    Blocking."""
    return _resolve_turn(thread_id, session_id, turn_id)


def _open_gate_id(thread_id: str) -> str:
    """The id of the gate this thread is waiting on, as the card knows it.

    The watchdog reads the pending interrupt from the checkpoint, and that
    raw payload carries no ``interrupt_id``: the id is assigned when the
    approval frame is built. Recorded without it, the timeout became a
    SECOND part next to the card -- "Approval timed out" beside "No longer
    pending" for one gate, and an orphaned-gate render invariant (live,
    2026-09-26). The transcript's pending part is what the card is keyed by;
    the registry's oldest pending row is the fallback. "" when neither has
    one.
    """
    try:
        from kazma_ui.hitl_status import persisted_hitl_for_thread

        part = persisted_hitl_for_thread(thread_id) or {}
        if str(part.get("state") or "pending") == "pending":
            payload = part.get("payload") if isinstance(part.get("payload"), dict) else {}
            iid = str(part.get("interrupt_id") or payload.get("interrupt_id") or "")
            if iid:
                return iid
        from kazma_core.safety.hitl_gates import live_gates

        for row in live_gates(thread_id):
            if row.state == "pending":
                return str(row.gate_id or "")
    except (sqlite3.Error, OSError):
        logger.warning("[gate-decision] open gate lookup failed", exc_info=True)
    return ""


async def _step(label: str, run: Callable[[], Awaitable[None]]) -> None:
    """Run one recording step; a failure is logged and the next step runs.

    One handler for all three steps: recording must never stop the resume
    that follows it, and a writer that failed is worth a warning -- a gate
    whose transcript and registry disagree is the ghost-card class.
    """
    try:
        await run()
    except Exception:  # noqa: BLE001 -- see the docstring
        logger.warning("[gate-decision] %s failed", label, exc_info=True)


async def record_gate_decision(
    thread_id: str,
    *,
    decision: str,
    actor: str,
    tool: str = "",
    payload: dict[str, Any] | None = None,
    interrupt_id: str = "",
    session_id: str = "",
    turn_id: str = "",
    require_durable: bool = False,
) -> str:
    """Write one gate decision everywhere it is read; returns the gate id used.

    Projection failures are logged. With ``require_durable``, a failed claim
    stops the caller before execution. An unknown decision raises ValueError.
    """
    if decision not in DECISIONS:
        raise ValueError(f"unknown gate decision {decision!r}")
    if not thread_id:
        return ""
    state, registry_decision = DECISIONS[decision]
    body = dict(payload) if isinstance(payload, dict) else {}
    iid = str(interrupt_id or body.get("interrupt_id") or "")
    if not iid:
        iid = await asyncio.to_thread(_open_gate_id, thread_id)
    if iid:
        body["interrupt_id"] = iid
    tool = str(tool or body.get("tool") or "")
    if decision not in KAZMA_DECISIONS:
        # A person's answer, from any surface -- the web card, a chat app's
        # button or command: only the people the card goes to decide it
        # (Spaces S2-05), and nobody's answer resumes the turn of an asker
        # who may no longer act in its space (2026-12). The watchdog's
        # timeout and Kazma's close of a departed person's card are nobody's
        # answer.
        from kazma_ui.hitl_answerers import refusal_for_card

        refused, _whose = await asyncio.to_thread(refusal_for_card, thread_id, iid, body)
        if refused:
            logger.warning("[gate-decision] %s refused for thread=%s: %s", decision,
                           str(thread_id)[:12], refused)
            raise GateNotYours(refused)
        if _whose is not None:
            from kazma_core.spaces.approvals import ASKER_LEFT, resume_refusal

            stopped = await asyncio.to_thread(resume_refusal, _whose.space_id, _whose.asker)
            if stopped:
                logger.warning("[gate-decision] %s refused for thread=%s: %s", decision,
                               str(thread_id)[:12], stopped)
                raise GateAskerLeft(_whose) if stopped == ASKER_LEFT else GateNotYours(stopped)

    session_id, turn_id = await asyncio.to_thread(_resolve_turn, thread_id, session_id, turn_id)

    async def _stamp() -> None:
        # 1. The transcript: what every reload paints.
        # Without a gate id the stamp would be a new id-less part: a stray
        # row beside the real card. The registry claim still happens.
        if not (session_id and turn_id and iid):
            return
        from kazma_ui.sse_chat._streaming import stamp_hitl_part_state

        await asyncio.to_thread(
            stamp_hitl_part_state,
            session_id,
            turn_id,
            state=state,
            thread_id=thread_id,
            tool=tool,
            payload=body,
            interrupt_id=iid,
        )

    async def _claim() -> None:
        nonlocal iid
        # 2. The registry: decision truth (AGENTS.md §30).
        from kazma_ui.hitl_gate_bridge import (
            gate_claimed,
            gate_claimed_for_thread,
            gate_resuming,
        )

        if iid:
            if require_durable:
                await gate_claimed(thread_id, iid, registry_decision, actor,
                                   tool=tool, payload=body or None, strict=True)
                await gate_resuming(iid, strict=True)
            else:
                await gate_claimed(thread_id, iid, registry_decision, actor,
                                   tool=tool, payload=body or None)
                await gate_resuming(iid)
        else:
            # Platform cards carry no interrupt id: the oldest pending gate
            # on the thread is the one they asked about.
            if require_durable:
                iid = await gate_claimed_for_thread(thread_id, registry_decision, actor,
                                                   tool=tool, payload=body or None, strict=True)
                body["interrupt_id"] = iid
                await gate_resuming(iid, strict=True)
            else:
                await gate_claimed_for_thread(thread_id, registry_decision, actor,
                                              tool=tool, payload=body or None)

    async def _tell() -> None:
        # 3. The journal: every open tab, whichever tab (or platform) decided.
        if not iid:
            return  # an id-less frame would paint a stray row in every tab
        from kazma_ui.delivery import get_turn_broker

        await get_turn_broker().emit(thread_id, {
            "type": "hitl",
            "data": {
                "state": state,
                "interrupt_id": iid,
                "tool": tool,
                "thread_id": thread_id,
                "turn_id": turn_id,
                "actor": actor,
            },
        })

    if require_durable:
        from kazma_core.safety.hitl_gates import TransitionConflict

        try:
            await _claim()
        except TransitionConflict:
            raise
        except Exception as exc:
            raise GateDecisionUnavailable("Approval remains paused: durable decision recording is unavailable") from exc
        await _step("transcript stamp", _stamp)
    else:
        await _step("transcript stamp", _stamp)
        await _step("registry claim", _claim)
    await _step("journal frame", _tell)
    logger.info("[gate-decision] %s thread=%s gate=%s by %s",
                state, thread_id[:12], iid[:12] or "?", actor)
    return iid
