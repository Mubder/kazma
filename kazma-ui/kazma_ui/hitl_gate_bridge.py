"""Write + read bridge: web HITL sites ↔ the gate registry.

The registry (`kazma_core.safety.hitl_gates`) is the DECISION-TRUTH store
(P6). Web readers (`hitl_thread_status`, pending-approvals, ``close_turn``,
chat via ``gate_views`` + ``gates_authoritative``) treat a registry row as the
answer. Kill-switch off or a registry outage degrades to a **thin
execution fallback**: a live checkpoint interrupt is pending (live card),
never an inferred Approved stamp. ``created_missing`` / ``orphaned``
counters remain the residual drift signal.

Rendering and lifecycle writes remain best-effort. Execution entry points
claim and mark resuming with ``strict=True``: registry failures propagate,
and an unavailable or disabled registry keeps execution paused. All entry
points are async (`asyncio.to_thread` under the hood — §23).

Alias convergence (two-id rule): both this bridge and any pre-pause
registration compute the SAME deterministic alias via
:func:`hitl_gates.make_gate_id`, so a graph-side provisional row and the
post-stream row with the real LangGraph id merge into one row — one pause
can never mint two cards.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "abort_thread_hitl",
    "gate_pending_from_payload",
    "gate_claimed",
    "gate_claimed_for_thread",
    "gate_is_pending",
    "gate_names_interrupt",
    "gate_not_pending",
    "gate_resuming",
    "settle_thread_gates",
    "stamp_waiting_card",
    "registry_on",
    "gate_row_to_pending_item",
    "pending_items_from_registry",
    "ensure_paused_gate",
]


async def _gate_row(gate_id: str) -> Any | None:
    """The registry's row for *gate_id*, or None: off, unreadable, or unknown.

    Fail-open on plumbing, never on a recorded decision: a registry that
    cannot be read must not block a human who is waiting.
    """
    try:
        from kazma_core.safety.hitl_gates import (
            gate_for_async,
            gate_registry_enabled,
        )

        if not gate_registry_enabled():
            return None
        return await gate_for_async(gate_id)
    except Exception:
        logger.debug("[HITL] gate-state probe failed", exc_info=True)
        return None


async def gate_not_pending(thread_id: str, gate_id: str) -> str:
    """The gate's state when the registry says it is NOT awaiting an answer.

    Returns ``""`` to mean "no objection": the registry is off, has never
    heard of this id, or still has it ``pending``. Only a definite,
    on-the-record "this gate already has its decision" refuses a resume,
    because the dashboard, the TUI and the gateway all reach the approve
    routes with ids the registry may not carry, and none of them should
    start failing over a lookup miss.

    ``LIVE_STATES`` is ``("pending", "claimed", "resuming")``: a claimed or
    resuming gate has already been answered by someone. Only ``pending`` is
    an open question.

    **This lives here, and not in a route module, because there is more than
    one mouth.** It was written inside ``routes_direct/misc.py`` for the HTTP
    approve route, which left the WebSocket ``approve_tool`` path resuming
    whatever interrupt happened to be live — the identical defect, one
    transport over, closed on one side only. Establishing that a THREAD is
    paused is not the same question as "is the gate the human answered still
    open": after a resume the graph pauses again, so a retry or a double
    click arriving late finds a pause and decides the NEXT ask. A gate
    identity check that only one caller performs is not a check.
    """
    if not gate_id:
        return ""
    row = await _gate_row(gate_id)
    if row is None:
        return ""
    if str(getattr(row, "thread_id", "") or "") not in ("", thread_id):
        # Someone else's gate id on this thread. Refusing by state would
        # be an accident; refuse by ownership and say so.
        return "foreign"
    state = str(getattr(row, "state", "") or "")
    return "" if state == "pending" else (state or "")


async def gate_is_pending(thread_id: str, gate_id: str) -> bool:
    """True only when the registry holds *gate_id*, on this thread, ``pending``.

    The positive question :func:`gate_not_pending` deliberately does not
    answer: "no objection" there includes a registry that is off or has
    never heard of the id. A caller that will wait on the strength of the
    answer needs the gate on the record as an open question.
    """
    if not gate_id:
        return False
    row = await _gate_row(gate_id)
    if row is None:
        return False
    if str(getattr(row, "thread_id", "") or "") not in ("", thread_id):
        return False
    return str(getattr(row, "state", "") or "") == "pending"


async def gate_names_interrupt(
    thread_id: str, gate_id: str, live_iid: str, live_payload: dict[str, Any] | None,
) -> bool:
    """Whether the card *gate_id* is the interrupt the checkpoint is paused at.

    True when it is that interrupt's LangGraph id or its deterministic alias,
    or when the registry's row for it names either; True too for an id the
    registry has never heard of (legacy clients, a registry that is off).
    False only on a definite answer: the registry holds *gate_id* and it is
    another gate. After a Time Travel restore, gate A's still-live card
    decided whatever the graph would run next (TT-02).
    """
    if not gate_id:
        return True
    live = {i for i in (live_iid,) if i}
    if isinstance(live_payload, dict):
        live.add(_alias_for(thread_id, str(live_payload.get("tool") or ""),
                            live_payload.get("args") or {}))
    if gate_id in live:
        return True
    row = await _gate_row(gate_id)
    if row is None:
        return True
    names = {str(getattr(row, "gate_id", "") or ""), str(getattr(row, "alias_id", "") or "")} - {""}
    return bool(names & live)


def registry_on() -> bool:
    try:
        from kazma_core.safety.hitl_gates import gate_registry_enabled

        return gate_registry_enabled()
    except Exception:
        return False


def _alias_for(thread_id: str, tool: str, args: Any) -> str:
    from kazma_core.safety.hitl_gates import make_gate_id

    return make_gate_id(thread_id, tool, args)


async def gate_pending_from_payload(
    payload: dict[str, Any],
    *,
    session_id: str = "",
    turn_id: str = "",
    tenant_id: str = "",
    mechanism: str = "graph",
) -> None:
    """Register a pending gate row from a saved HITL payload.

    Called from the post-stream interrupt scan — the primary register site
    (the pause is observed and ``interrupt_id`` is the real id when LangGraph
    provided one). Idempotent on both ids; safe to call on every scan.
    """
    if not registry_on():
        return
    try:
        from kazma_core.safety.hitl_gates import GateRow, register_gate_async

        thread_id = str(payload.get("thread_id") or "")
        tool = str(payload.get("tool") or "")
        gate_id = str(payload.get("interrupt_id") or "").strip()
        args = payload.get("args") or {}
        alias = _alias_for(thread_id, tool, args)
        if not gate_id:
            gate_id = alias
        row = GateRow(
            gate_id=gate_id,
            alias_id=alias if alias != gate_id else "",
            thread_id=thread_id,
            tenant_id=tenant_id,
            session_id=session_id,
            turn_id=turn_id,
            mechanism=mechanism,
            kind=str(payload.get("kind") or "security"),
            tool=tool,
            # Whose card it is: the turn's asker, which the graph names on
            # the card once Spaces is enforced (S2-05) -- never whoever this
            # registration happens to run for.
            asker=str(payload.get("asker") or ""),
            # Whole and real: register_gate keeps them as a card shows them
            # and their digest, and bounds what it keeps (a JSON text cut
            # before it is masked no longer parses, and its secrets stay).
            args_json=json.dumps(args, default=str),
            message=str(payload.get("message") or ""),
            payload_json=json.dumps(payload, default=str),
        )
        # A new pause means prior claimed/resuming gates on this thread
        # finished their tool. Settle them so live_gates (and the view
        # stamped on this frame) is only the new ask — not inflight leftovers.
        if thread_id:
            await settle_thread_gates(thread_id)
        # The transition counter is recorded by the registry itself
        # (GateEvents.publish), once per real transition (FA-257).
        await register_gate_async(row)
    except Exception:
        logger.warning("[GateBridge] register failed (user action unaffected)", exc_info=True)
        _mismatch("register")


async def gate_claimed(
    thread_id: str,
    interrupt_id: str,
    decision: str,
    actor: str,
    *,
    tool: str = "",
    payload: dict[str, Any] | None = None,
    strict: bool = False,
) -> str:
    """Record the human decision. Missing row ⇒ create-then-claim (the
    crash-between-interrupt-and-write case — checkpoint said it existed,
    the approve endpoint verified it, so the registry must reflect it)."""
    if not registry_on():
        if strict:
            raise RuntimeError("Durable approval recording is disabled")
        return ""
    try:
        from kazma_core.metrics import record_hitl_gate_reconciled
        from kazma_core.safety.hitl_gates import (
            GateRow,
            TransitionConflict,
            claim_gate_async,
            gate_for_async,
            register_gate_async,
        )

        gid = str(interrupt_id or "").strip()
        row = await gate_for_async(gid) if gid else None
        if row is None:
            # Reconcile-on-approve: legacy verified a real pending interrupt.
            src = dict(payload or {})
            create = GateRow(
                gate_id=gid or _alias_for(thread_id, tool, src.get("args") or {}),
                thread_id=thread_id,
                # The card's own asker (S2-05), never the person answering.
                asker=str(src.get("asker") or ""),
                tool=tool or str(src.get("tool") or ""),
                kind=str(src.get("kind") or "security"),
                message=str(src.get("message") or ""),
                payload_json=json.dumps(src, default=str),
            )
            row = await register_gate_async(create)
            record_hitl_gate_reconciled("created_missing")
        try:
            if strict:
                if row.thread_id != thread_id:
                    raise ValueError("Approval belongs to a different thread")
                claimed = await claim_gate_async(row.gate_id, decision, actor, allow_reclaim=False)
            else:
                claimed = await claim_gate_async(row.gate_id, decision, actor)
            return claimed.gate_id
        except TransitionConflict as tc:
            # The endpoint verified a real pending interrupt but the
            # registry disagrees — exactly the drift the parity counter
            # exists for. The claim proceeds (the checkpoint interrupt is
            # execution truth); the mismatch is recorded, not hidden.
            logger.warning(
                "[GateBridge] claim conflict gate=%s expected=pending actual=%s "
                "(parity mismatch recorded)", row.gate_id, tc.actual,
            )
            _mismatch("claim")
            if strict:
                raise
    except Exception:
        logger.warning("[GateBridge] claim failed (user action unaffected)", exc_info=True)
        _mismatch("claim")
        if strict:
            raise
    return ""


async def gate_resuming(interrupt_id: str, *, strict: bool = False) -> None:
    """CAS claimed→resuming when the resume drive is spawned."""
    if not registry_on() or not interrupt_id:
        if strict:
            raise RuntimeError("Durable approval recording is unavailable")
        return
    try:
        from kazma_core.safety.hitl_gates import (
            TransitionConflict,
            gate_for_async,
            mark_resuming_async,
        )

        row = await gate_for_async(str(interrupt_id))
        if row is None:
            _mismatch("resuming")
            if strict:
                raise RuntimeError("Approval claim was not persisted")
            return
        try:
            await mark_resuming_async(row.gate_id)
        except TransitionConflict:
            _mismatch("resuming")
            if strict:
                raise
    except Exception:
        logger.warning("[GateBridge] mark_resuming failed", exc_info=True)
        if strict:
            raise


def stamp_waiting_card(thread_id: str, session_id: str, turn_id: str, state: str) -> bool:
    """The chat's waiting approval card stamped *state* in its transcript
    (turn *turn_id* of chat *session_id*), so a reload never shows it live
    again: a chat that goes away and stays (archived) stamps it ``settled``
    (``chat_runs_end``); an abort, :func:`_deny_waiting_cards`. Blocking (the
    chat store); False when nothing was written."""
    if not (thread_id and session_id and turn_id):
        return False
    from kazma_ui.hitl_status import persisted_hitl_for_thread
    from kazma_ui.turn_runtime import persist_reply

    part = persisted_hitl_for_thread(thread_id) or {}
    if not isinstance(part, dict) or not part:
        return False
    raw_payload = part.get("payload")
    payload = raw_payload if isinstance(raw_payload, dict) else {}
    iid = str(part.get("interrupt_id") or payload.get("interrupt_id") or "")
    return persist_reply(
        session_id,
        turn_id,
        "",
        interrupted=False,
        thread_id=thread_id,
        parts=[{
            "type": "hitl",
            "tool": str(part.get("tool") or payload.get("tool") or ""),
            "state": state,
            "interrupt_id": iid,
            "payload": payload,
        }],
    )


def _deny_waiting_cards(thread_id: str, session_id: str) -> None:
    """Stamp ``denied`` on each card of the chat's last turn that still asks,
    and close that turn. A card that was answered keeps its answer: stamping
    the last one whatever it said told a person who pressed Stop after an
    approved write that the write had been denied. Blocking (the chat store)."""
    from kazma_ui.hitl_status import last_reply_row
    from kazma_ui.reply_sink import close_reply_turn
    from kazma_ui.turn_document import hitl_parts_of
    from kazma_ui.turn_runtime import persist_reply

    row = last_reply_row(thread_id) or {}
    turn_id = str(row.get("turn_id") or "")
    if not turn_id:
        return
    asking = [p for p in hitl_parts_of(row.get("parts")) if str(p.get("state") or "pending") == "pending"]
    if not asking:
        close_reply_turn(thread_id, session_id, turn_id)
    elif not persist_reply(session_id, turn_id, "", interrupted=False, thread_id=thread_id,
                           parts=[{**p, "state": "denied"} for p in asking]):
        logger.warning("[GateBridge] the waiting card of a stopped turn was not stamped thread=%s", thread_id[:12])


async def abort_thread_hitl(thread_id: str, *, session_id: str = "") -> None:
    """Release a paused HITL turn after ``/abort`` or Stop. Never raises.

    ``/abort`` used to write ``task_status=abandoned`` and leave the live
    gate + persisted pending HITL part in place. After a restart the client
    hydrated that part into a live card, locked the composer, and rewrote
    the next prompt as ``/steer …`` — which then 200'd as ``no_active_task``
    and never started a turn (2026-09-02).

    Abort is terminal: settle every live gate (including pending), stamp
    the HITL part denied so refresh cannot revive the card, clear the
    in-memory paused flag, and drop pending commitments on the thread.
    """
    if not thread_id:
        return
    try:
        from kazma_ui.sse_chat._streaming import mark_thread_unpaused

        mark_thread_unpaused(thread_id)
    except Exception:
        logger.debug("[GateBridge] unpause on abort skipped", exc_info=True)
    if registry_on():
        try:
            from kazma_core.safety.hitl_gates import (
                TransitionConflict,
                live_gates_async,
                settle_gate_async,
            )

            for row in await live_gates_async(thread_id):
                try:
                    await settle_gate_async(row.gate_id, "aborted")
                except TransitionConflict:
                    _mismatch("abort_settle")
        except Exception:
            logger.warning("[GateBridge] abort settle failed", exc_info=True)
    if session_id:
        try:
            await asyncio.to_thread(_deny_waiting_cards, thread_id, session_id)
        except Exception:
            logger.debug("[GateBridge] abort HITL stamp skipped", exc_info=True)
    try:
        from kazma_core.safety.commitment.store import async_abort_pending_for_thread

        await async_abort_pending_for_thread(thread_id, reason="user_abort")
    except Exception:
        logger.debug("[GateBridge] abort commitments skipped", exc_info=True)


async def settle_thread_gates(thread_id: str, *, outcome: str = "") -> None:
    """Settle every claimed/resuming gate on a thread (turn reached terminal).

    Deliberately leaves ``pending`` rows alone — a second gate that paused
    the drive again is a live question, not a leftover (the silence rule).
    """
    if not registry_on() or not thread_id:
        return
    try:
        from kazma_core.safety.hitl_gates import (
            TransitionConflict,
            live_gates_async,
            settle_gate_async,
        )

        for row in await live_gates_async(thread_id):
            if row.state in ("claimed", "resuming"):
                try:
                    await settle_gate_async(row.gate_id, outcome)
                except TransitionConflict:
                    _mismatch("settle")
    except Exception:
        logger.warning("[GateBridge] settle failed", exc_info=True)


async def gate_claimed_for_thread(
    thread_id: str,
    decision: str,
    actor: str,
    *,
    tool: str = "",
    payload: dict[str, Any] | None = None,
    strict: bool = False,
) -> str:
    """Claim the OLDEST pending gate on a thread (gateway/platform path —
    platform cards are per-thread, they carry no interrupt id)."""
    if not registry_on() or not thread_id:
        if strict:
            raise RuntimeError("Durable approval recording is unavailable")
        return ""
    try:
        from kazma_core.safety.hitl_gates import live_gates_async

        target = ""
        for row in await live_gates_async(thread_id):
            if row.state == "pending":
                target = row.gate_id
                break
        if target:
            return await gate_claimed(
                thread_id, target, decision, actor, tool=tool, payload=payload, strict=strict
            )
        else:
            # Legacy verified a real pending interrupt the registry missed.
            return await gate_claimed(
                thread_id, "", decision, actor, tool=tool, payload=payload, strict=strict
            )
    except Exception:
        logger.warning("[GateBridge] thread claim failed", exc_info=True)
        if strict:
            raise
    return ""


def gate_row_to_pending_item(row: Any) -> dict[str, Any]:
    """Dashboard / timeout card shape from a pending registry row."""
    from kazma_core.safety.card_notes import card_fields

    payload = row.payload() if hasattr(row, "payload") else {}
    if not isinstance(payload, dict):
        payload = {}
    args = row.args() if hasattr(row, "args") else {}
    if not isinstance(args, dict):
        args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
        if not args and isinstance(payload.get("arguments"), dict):
            args = payload["arguments"]
    item = {
        "thread_id": str(getattr(row, "thread_id", "") or ""),
        "tool_name": str(getattr(row, "tool", "") or payload.get("tool") or ""),
        "arguments": args,
        "message": str(getattr(row, "message", "") or payload.get("message") or ""),
        "yolo_allowed": payload.get("yolo_allowed", True),
        # One-time approval only (X writes): the panel offers no "Allow tool".
        "always_ask": bool(payload.get("always_ask", False)),
        "gate_id": str(getattr(row, "gate_id", "") or ""),
        "alias_id": str(getattr(row, "alias_id", "") or ""),
        "interrupt_id": str(getattr(row, "gate_id", "") or ""),
        "kind": str(getattr(row, "kind", "") or "security"),
        "items": payload.get("items"),
        # Carried so the dashboard can admit a gate with no chat session
        # behind it -- `kazma mcp` queues through the registry from a separate
        # process and has only its tenant to be recognised by.
        "mechanism": str(getattr(row, "mechanism", "") or "graph"),
        "tenant_id": str(getattr(row, "tenant_id", "") or ""),
        # Whose card it is and the tools it asks about: who may answer it
        # is decided from them (Spaces S2-05, kazma_ui.hitl_answerers).
        "asker": str(getattr(row, "asker", "") or payload.get("asker") or ""),
        "tools": [t for t in payload.get("tools") or () if isinstance(t, (dict, str))],
        # The card's notes: a forget by text's forms, whose examples the
        # pending list renders live (routes_direct.misc, forget_by_text).
        "card_notes": [],
        "card_lang": "",
        **card_fields(payload),
        # No forget fingerprint: a client could copy it and approve forms it
        # never saw. The pending list issues a receipt where it delivers them
        # (kazma_ui.forget_receipt; the high review's M1).
    }
    if isinstance(payload.get("answered_by"), list):
        item["answered_by"] = list(payload["answered_by"])
        item["answered_by_names"] = list(payload.get("answered_by_names") or [])
    # Countdown surface: an unattended card auto-denies at the watchdog
    # deadline — show it counting down instead of dropping silently.
    try:
        if str(getattr(row, "state", "") or "") == "pending":
            from kazma_core.safety.hitl import approval_deadline_from

            dl = approval_deadline_from(getattr(row, "created_at", None))
            if dl:
                item["approval_deadline"] = dl
    except Exception:
        pass
    return item


async def pending_items_from_registry() -> list[dict[str, Any]] | None:
    """Pending dashboard items from the registry.

    Returns ``None`` when the registry is off or unreadable so the caller
    can degrade to a checkpoint scan. An empty list means "nothing pending"
    and is authoritative.
    """
    if not registry_on():
        return None
    try:
        from kazma_core.safety.hitl_gates import pending_gates_async

        rows = await pending_gates_async()
        aliases = {str(getattr(r, "alias_id", "") or "") for r in rows}
        aliases.discard("")
        # A native-id row carries the hash as alias_id. The hash-id ghost
        # of the same pause must not become a second dashboard card.
        collapsed = [r for r in rows if str(getattr(r, "gate_id", "") or "") not in aliases]
        # Each item's deadline reads the HITL settings (audit 2026-10-26 AUD-111).
        return await asyncio.to_thread(lambda: [gate_row_to_pending_item(r) for r in collapsed])
    except Exception:
        logger.warning("[GateBridge] pending_gates read failed", exc_info=True)
        _mismatch("pending_read")
        return None


def _live_row_covers_snapshot(rows: list[Any], snapshot: Any) -> bool:
    """True when a claimed/resuming row is the leftover of this snapshot pause."""
    try:
        from kazma_ui.hitl_status import snapshot_interrupt_id, snapshot_interrupt_payload
    except Exception:
        return False
    iid = snapshot_interrupt_id(snapshot)
    payload = snapshot_interrupt_payload(snapshot) or {}
    tool = str(payload.get("tool") or payload.get("tool_name") or "").strip().lower()
    for row in rows:
        st = str(getattr(row, "state", "") or "")
        if st not in ("claimed", "resuming"):
            continue
        gid = str(getattr(row, "gate_id", "") or "")
        alias = str(getattr(row, "alias_id", "") or "")
        if iid and iid in (gid, alias):
            return True
        rtool = str(getattr(row, "tool", "") or "").strip().lower()
        if tool and rtool and tool == rtool and not iid:
            return True
    return False


async def ensure_paused_gate(
    thread_id: str,
    snapshot: Any,
    *,
    session_id: str = "",
    turn_id: str = "",
) -> bool:
    """Paused + no covering pending row ⇒ register from the snapshot.

    Absence of a row for a paused thread is an unregistered pending gate,
    never "no question" (P6 amendment). Returns True when a pending
    question exists after this call (existing or just backfilled).

    A claimed/resuming row that matches this snapshot is a leftover of
    Approve — do not mint a ghost pending card for it.
    """
    if not thread_id or not registry_on():
        return False
    try:
        from kazma_core.metrics import record_hitl_gate_reconciled
        from kazma_core.safety.hitl_gates import live_gates_async
        from kazma_ui.hitl_status import snapshot_interrupt_payload

        rows = await live_gates_async(thread_id)
        if any(r.state == "pending" for r in rows):
            return True
        if _live_row_covers_snapshot(rows, snapshot):
            return False
        payload = snapshot_interrupt_payload(snapshot)
        if not payload:
            return False
        try:
            from kazma_ui.hitl_status import snapshot_interrupt_id

            iid = snapshot_interrupt_id(snapshot)
            if iid and not payload.get("interrupt_id"):
                payload = dict(payload)
                payload["interrupt_id"] = iid
        except Exception:
            pass
        # Leftover checkpoint interrupt of a gate already persisted as
        # approved is not a new question — do not mint a ghost pending row.
        try:
            from kazma_ui.hitl_status import (
                is_new_gate,
                persisted_hitl_for_thread,
            )

            part = await asyncio.to_thread(persisted_hitl_for_thread, thread_id)
            st = str((part or {}).get("state") or "").lower()
            if st in ("approved", "denied", "inflight", "settled") and not is_new_gate(
                part, snapshot
            ):
                return False
        except Exception:
            pass
        if not payload.get("thread_id"):
            payload = dict(payload)
            payload["thread_id"] = thread_id
        await gate_pending_from_payload(
            payload, session_id=session_id, turn_id=turn_id
        )
        record_hitl_gate_reconciled("created_missing")
        return True
    except Exception:
        logger.debug("[GateBridge] ensure_paused_gate skipped", exc_info=True)
        return False


def _mismatch(site: str) -> None:
    try:
        from kazma_core.metrics import record_hitl_gate_parity_mismatch

        record_hitl_gate_parity_mismatch(site)
    except Exception:
        pass
