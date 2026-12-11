"""The open approval cards of a person who may no longer act in a space are
closed at once, as denied (2026-12).

A person taken out of a shared space, disabled, deleted, or whose space is
being erased (``identity.left_here``, the one rule) may still have cards
waiting on a decision. Their departure ended their running turns and set
their pending chat cards ``not_needed``, but the approval watchdog took no
notice of who a card was for until its timeout, and a long task's card was
parked for up to a day (``agent.task_runtime.approval_wait_hours``); the
admin, who answers such a card (``spaces.approvals``), could Approve it, and
the turn resumed as the departed person -- every tool refused, every model
call made.

Now nobody's answer resumes such a card (``spaces.approvals.resume_refusal``,
asked by the one decision writer, ``hitl_decision.record_gate_decision``,
and by every route that decides a card itself). Kazma closes it, as a
denial nobody pressed (:data:`DEPARTED_ACTOR`, decision ``departed``):

* a chat card (the graph's interrupt, a semantic question): the denial is
  recorded through the one decision writer -- the registry row ``deny``, the
  card in the transcript ``denied``, the turn journal's ``hitl`` frame --
  then its gate is ended keeping that denial, with ``ended_reason``
  ``asker_left`` and the catalog's words for it (``chat_runs_end.
  end_thread_gates``); whatever ran the turn is ended by the departure
  (``spaces.departure_ends``) or by the watchdog, which also ends the turn
  with a line saying why (``hitl_timeout``);
* a ``kazma mcp`` bridge question: claimed ``deny`` and ended the same way;
* a swarm request: decided ``denied`` (``shared_approvals.resolve``), so the
  worker waiting on it reads the denial.

:func:`close_cards_of` closes every open card of one person in one space,
from the departure itself; the watchdog closes each one it finds on its
next pass after a restart, or for a departure another process wrote.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Any

__all__ = [
    "DEPARTED_ACTOR",
    "REASON",
    "asker_name",
    "close_cards_of",
    "close_chat_card",
    "close_other_card",
    "departed_cards",
    "whose_row",
]

logger = logging.getLogger(__name__)

#: Who decided a card Kazma closed for its departed asker: nobody pressed it.
DEPARTED_ACTOR = "kazma:asker_left"
#: Why its gate ended (``ended_reason``; ``runs.ended.asker_left`` in words).
REASON = "asker_left"


def asker_name(account: str) -> str:
    """The name a refusal calls *account* by: their account's name, else the
    id itself (a deleted account, or a store that cannot be read). Blocking."""
    from kazma_core.spaces.identity import IdentityUnavailable, read_registry

    try:
        held = (read_registry().get("accounts") or {}).get(account) or {}
    except IdentityUnavailable:
        return account
    return str(held.get("name") or "").strip() or account


def whose_row(row: Any) -> Any:
    """Whose card the gate *row* is (``hitl_answerers.GateWhose``): a swarm
    request's space and asker are its own row's (its thread is the task's,
    no chat's); every other card's, ``hitl_answerers.whose_card``.
    Blocking (the thread record, the gate registry)."""
    from kazma_core.spaces.scope import space_of_record

    from kazma_ui.hitl_answerers import GateWhose, whose_card

    payload = row.payload() if hasattr(row, "payload") else {}
    if str(getattr(row, "mechanism", "") or "") == "swarm_bus":
        return GateWhose(space_id=space_of_record(getattr(row, "tenant_id", "")),
                         asker=str(getattr(row, "asker", "") or (payload or {}).get("asker") or ""),
                         tools=(str(getattr(row, "tool", "") or ""),))
    return whose_card(str(row.thread_id or ""), str(row.gate_id or ""), payload, row=row)


def departed_cards(rows: list[Any]) -> list[tuple[Any, Any]]:
    """``(row, whose)`` for each of *rows* (pending gate rows, or the
    watchdog's pending items with ``thread_id``, ``gate_id`` and
    ``mechanism``) whose asker may no longer act in its space
    (``identity.left_here``, or a space that is no space of this install).
    One read of the identity store for all of them. Empty while Spaces is not
    enforced. Blocking; raises ``IdentityUnavailable`` when the store cannot
    be read (nothing is closed on a guess)."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or not rows:
        return []
    registry = identity.read_registry()
    spaces = registry.get("spaces") or {}
    out: list[tuple[Any, Any]] = []
    for row in rows:
        whose = whose_row(row if hasattr(row, "payload") else _ItemRow(row))
        if not whose.asker:
            continue  # work no person asked for: its own rules
        if whose.space_id not in spaces or identity.left_here(registry, whose.space_id, whose.asker):
            out.append((row, whose))
    return out


class _ItemRow:
    """A watchdog pending item (``hitl_gate_bridge.gate_row_to_pending_item``)
    read as a gate row, for :func:`whose_row`."""

    def __init__(self, item: dict[str, Any]) -> None:
        self._item = item
        self.thread_id = str(item.get("thread_id") or "")
        self.gate_id = str(item.get("gate_id") or item.get("interrupt_id") or "")
        self.mechanism = str(item.get("mechanism") or "graph")
        self.tenant_id = str(item.get("tenant_id") or "")
        self.asker = str(item.get("asker") or "")
        self.tool = str(item.get("tool_name") or item.get("tool") or "")

    def payload(self) -> dict[str, Any]:
        return dict(self._item)


async def close_chat_card(thread_id: str, *, gate_id: str, payload: dict[str, Any] | None = None,
                          tool: str = "", session_id: str = "", turn_id: str = "") -> list[str]:
    """Close one chat card of a departed asker: Kazma's denial recorded
    through the one decision writer (decision ``departed``, actor
    :data:`DEPARTED_ACTOR`: the registry, the transcript, the journal), then
    the thread's chat gates ended keeping it (``ended_reason`` ``asker_left``).
    The fates of the gates ended. Raises ``TransitionConflict`` when the card
    was answered meanwhile, ``GateDecisionUnavailable`` when the denial could
    not be recorded (the card stays as it is)."""
    from kazma_ui.chat_runs_end import end_thread_gates
    from kazma_ui.hitl_decision import record_gate_decision

    body = dict(payload or {})
    await record_gate_decision(
        thread_id, decision="departed", actor=DEPARTED_ACTOR,
        tool=str(tool or body.get("tool") or body.get("tool_name") or ""), payload=body,
        interrupt_id=gate_id, session_id=session_id, turn_id=turn_id, require_durable=True,
    )
    return await asyncio.to_thread(end_thread_gates, thread_id, reason=REASON)


def _deny_gate_row(gate_id: str) -> None:
    """A gate row no chat turn waits on -- a ``kazma mcp`` bridge question, a
    swarm request whose worker is gone: claimed ``deny`` by nobody, then
    ended with the reason (the bridge reads the row's decision). Raises
    ``TransitionConflict`` when it was answered meanwhile. Blocking."""
    from kazma_core.safety.hitl_gates import claim_gate, end_gate

    from kazma_ui.chat_runs_end import fate_words

    claim_gate(gate_id, "deny", DEPARTED_ACTOR, allow_reclaim=False)
    end_gate(gate_id, "claimed", reason=REASON, words=fate_words())


def _deny_swarm_request(gate_id: str) -> bool:
    """A swarm request: decided ``denied`` (its worker reads it and records
    the gate). One whose request is gone -- its worker ended with a restart --
    leaves only its gate row, which is closed here the same way (left
    pending, it would never be closed: the watchdog takes a departed
    person's card out of its orphan sweep). Blocking."""
    from kazma_core.safety.hitl_gates import gate_for
    from kazma_core.swarm import shared_approvals

    if shared_approvals.resolve(gate_id, False, actor=DEPARTED_ACTOR, platform="kazma"):
        return True
    row = gate_for(gate_id)
    if shared_approvals.get(gate_id) is not None or row is None or row.state != "pending":
        return False  # decided meanwhile: what was decided stands
    _deny_gate_row(gate_id)
    return True


async def close_other_card(mechanism: str, gate_id: str) -> bool:
    """Close a departed asker's card that is no chat's: a bridge question
    (claimed ``deny`` and ended) or a swarm request (decided ``denied``).
    False for a mechanism closed with its own work (a pipeline checkpoint,
    ended with its task) or a request decided meanwhile. Raises
    ``TransitionConflict`` when the bridge question was answered meanwhile."""
    if mechanism == "bus_bridge":
        await asyncio.to_thread(_deny_gate_row, gate_id)
        return True
    if mechanism == "swarm_bus":
        return await asyncio.to_thread(_deny_swarm_request, gate_id)
    return False


def _open_cards_of(account: str, space: str) -> list[Any]:
    """The pending gate rows whose card is *account*'s in *space*. Blocking."""
    from kazma_core.safety.hitl_gates import gate_registry_enabled, pending_gates

    if not gate_registry_enabled():
        return []
    return [row for row in pending_gates(limit=5000)
            if (whose := whose_row(row)).asker == account and whose.space_id == space]


async def close_cards_of(account: str, space: str) -> int:
    """Close every open card *account* is asked in *space*, at once, as
    denied: they may no longer act there (``spaces.departure_ends``, before
    their turns are ended). A card answered meanwhile keeps that answer; a
    card that cannot be closed is said at WARNING and left to the watchdog.
    Returns how many were closed."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.safety.hitl_gates import TransitionConflict

    from kazma_ui.chat_runs_end import CHAT_MECHANISMS
    from kazma_ui.hitl_decision import GateDecisionUnavailable

    closed = 0
    for row in await asyncio.to_thread(_open_cards_of, account, space):
        mechanism = str(row.mechanism or "graph")
        try:
            if mechanism in CHAT_MECHANISMS:
                await close_chat_card(row.thread_id, gate_id=row.gate_id, payload=row.payload(), tool=row.tool)
            elif not await close_other_card(mechanism, row.gate_id):
                # A pipeline checkpoint is its task's own work, ended with
                # the task (``departure_ends`` cancels their swarm tasks).
                continue
        except TransitionConflict:
            logger.info("[departed-cards] card %s was answered meanwhile; that answer stands", row.gate_id[:16])
            continue
        except (GateDecisionUnavailable, *store_errors(), sqlite3.Error, OSError, RuntimeError, ValueError,
                LookupError):
            logger.warning("[departed-cards] the card %s of a person who left could not be closed; the "
                           "approval watchdog closes it", row.gate_id[:16], exc_info=True)
            continue
        closed += 1
    if closed:
        logger.info("[departed-cards] %s may no longer act in %s: %d open card(s) closed as denied",
                    account, space, closed)
    return closed
