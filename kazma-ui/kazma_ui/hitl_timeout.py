"""HITL approval-timeout watchdog.

The graph-level HITL gate (``tool_worker_node`` → ``interrupt()``) parks the
graph until someone resumes it via ``POST /api/approve/{thread_id}`` (or the
WS ``approve_tool`` message). Unlike the swarm bus gate
(``swarm/safety.py``, 60s), the graph gate previously had **no timeout** —
a missed/dismissed approval deadlocked the turn forever (audit §2.3).

This watchdog closes that gap: it periodically scans for threads paused on a
``hitl_approval`` interrupt, tracks when each was first seen, and — once
``safety.hitl.approval_timeout_seconds`` elapses — auto-resumes the graph
with ``{"approved": False, "reason": "approval timeout"}`` when
``safety.hitl.auto_deny_on_timeout`` is enabled (the default, fail-closed).
When auto-deny is disabled the watchdog only logs, preserving the manual
"wait forever" behaviour for operators who want it.

Design notes:
  * The short approval timeout (``approval_timeout_seconds``) is tracked
    in-memory (first-seen monotonic). On process restart that short timer
    starts again.
  * A runtime task's ``approval_wait_hours`` is not that timer. It is the
    wall time stored on the ledger when the task was parked
    (``waiting_on['parked_at']``), or, for a row parked before that stamp,
    the gate's ``created_at``. A restart does not start those hours again.
    With neither time, the task stays parked: the in-memory clock is not
    used.
  * Config is re-read live via ``get_hitl_config()`` so Settings changes take
    effect without a restart (mirrors get_proxy_provider).
  * The watchdog never raises; a scan failure is logged and retried next tick.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any, Callable

from kazma_core.shutdown import is_shutting_down
from kazma_core.spaces.row_work import install_statements

__all__ = ["register_chat_app_resumer", "start_hitl_timeout_watchdog", "stop_hitl_timeout_watchdog"]

logger = logging.getLogger(__name__)

_SCAN_INTERVAL_SECONDS = 15.0

_watchdog_task: asyncio.Task | None = None
# thread_id → monotonic timestamp when the pending approval was first seen
_first_seen: dict[str, float] = {}
# Strong refs so auto-deny graph tasks are not GC'd mid-resume.
_deny_tasks: set[asyncio.Task] = set()

# The chat apps' resume (kazma_gateway.agent_handler.hitl.make_timeout_resumer),
# registered by the gateway handler: platforms it serves, and the coroutine.
_chat_app_resumer: tuple[frozenset[str], Callable[..., Any]] | None = None


def register_chat_app_resumer(platforms: frozenset[str], resumer: Callable[..., Any]) -> None:
    """Let the gateway finish an expired approval of a chat app's thread.

    The watchdog's own resume drives the turn into the web journal, which
    only a browser reads: live 2026-10-18 a Telegram turn's next approval
    card and its answer never reached the chat after a timeout.
    """
    global _chat_app_resumer
    _chat_app_resumer = (frozenset(platforms), resumer)


async def _chat_app_route(graph: Any, config: dict[str, Any]) -> tuple[str, str] | None:
    """(platform, target id) when the paused turn belongs to a chat app.

    Read from the turn's own routing block in the checkpoint, never the
    session store (its rows expire in five minutes; the card outlives them).
    """
    if _chat_app_resumer is None:
        return None
    # The checkpoint was read a moment ago for the interrupt; a failure here
    # is the caller's (its handler logs it and resumes nothing).
    snapshot = await graph.aget_state(config)
    routing = (getattr(snapshot, "values", None) or {}).get("_gateway") or {}
    platform = str(routing.get("platform") or "").strip().lower()
    target = str(routing.get("delivery_target") or "").strip()
    if platform not in _chat_app_resumer[0]:
        return None
    if not target.startswith(f"{platform}:") or target.endswith(":unknown"):
        logger.warning(
            "[HITL-WD] %s thread has no delivery address; its timeout resumes in the web journal only",
            platform,
        )
        return None
    return platform, target


async def _time_out(graph: Any, thread_id: str, timeout_s: float, task_action: str | None) -> None:
    """End an approval that waited too long. A runtime task whose wait expired
    stops (``approval_expired``: ``stop_gen`` bumped, child runs cancelled,
    gates settled) and gets NO deny resume: the deny resume gave the model one
    more turn, with tools, after the task was marked stopped (3a-3f review).
    Anything else is denied as before."""
    if task_action == "expired":
        from kazma_core.agent.task_stop import stop_task_and_children

        await stop_task_and_children(thread_id, reason="approval_expired")
        return
    await _auto_deny(graph, thread_id, timeout_s)


async def _auto_deny(graph: Any, thread_id: str, timeout_s: float) -> None:
    """Resume an expired interrupt with a deny decision."""

    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    # Phase 3: check if the pending interrupt is semantic (clarify/confirm) —
    # those need {tcid: "cancel"}, not {approved: false}.
    from kazma_core.safety.commitment.resume import build_resume_command, pending_interrupt

    _intr_payload, _intr_id = await pending_interrupt(graph, config)
    _resume_cmd = build_resume_command(
        _intr_payload, approved=False, scope="once",
        reason=(
            f"HITL approval timed out after {int(timeout_s)}s. The operator "
            "did not answer and is probably away from the device. "
            "This is NOT a refusal of this approach. "
            "Retrying the same action with different arguments, a different "
            "tool, or a different path only sends another approval request "
            "to someone who is not there. "
            "Stop now, do not attempt a workaround, and reply saying what "
            "you were about to do and what you need approved."
        ),
        extra={"timed_out": True} if not (_intr_payload and _intr_payload.get("kind") in ("semantic_clarify", "semantic_confirm")) else None,
        # The interrupt that expired, and no other (TT-02).
        interrupt_id=_intr_id,
    )
    if _resume_cmd is None:
        # Nothing pending (already resolved) — nothing to auto-deny.
        return
    logger.warning(
        "[HITL-WD] Approval for thread=%s expired after %.0fs — auto-denying",
        thread_id,
        timeout_s,
    )
    # Don't auto-deny if a manual resume (SSE/WS approve) is already in
    # flight for this thread — the watchdog's ainvoke(deny) would race
    # the just-clicked approve and could clobber it. The SSE/WS paths
    # register their resume via register_turn/is_turn_running (audit).
    # ``is_resume_claimed`` never raises (each of its reads is guarded), so
    # the silent catch-all that was wrapped round it is gone (2026-12).
    from kazma_ui.hitl_status import is_resume_claimed

    if is_resume_claimed(thread_id):
        logger.info(
            "[HITL-WD] thread=%s has a turn in flight — skipping auto-deny "
            "(manual resume racing)", thread_id,
        )
        return
    _iid = str((_intr_payload or {}).get("interrupt_id") or "")
    from kazma_core.spaces.scope import spaces_enforced

    # Once Spaces is enforced, what the timeout acts on is read BEFORE
    # anything is recorded (S2-05): whose card it is, from the live
    # interrupt, and the chat app it goes back to. A read that fails leaves
    # the card pending and the next pass tries again -- three times; then the
    # timeout is recorded and the turn closed with a line, resumed as nobody
    # (a card never stays pending for good). An install that does not
    # enforce Spaces records first and reads the route after, as before.
    enforced = spaces_enforced()
    card = (thread_id, _intr_id or _iid)
    recorded = False
    try:
        whose, route = None, None
        if enforced:
            if _read_failures.get(card, 0) >= _READS_BEFORE_GIVING_UP:
                recorded = True
                await _close_turn_unread(graph, config, thread_id, _intr_payload, _intr_id or _iid)
                _read_failures.pop(card, None)
                return
            whose, departed = await _whose_and_departed(thread_id, _intr_id or _iid, _intr_payload)
            route = None if departed else await _chat_app_route(graph, config)
            _read_failures.pop(card, None)
            if departed:
                recorded = True
                await _close_turn_of_departed(graph, config, thread_id, whose, _intr_payload, _intr_id or _iid)
                return
        from kazma_ui.active_turns import register_turn
        from kazma_ui.reply_sink import resolve_reply_turn
        from kazma_ui.sse_chat._streaming import (
            _drive_graph_to_journal,
            mark_thread_unpaused,
        )
        from kazma_ui.turn_runtime import ensure_session_for_thread, resolve_session_id

        # Chat-store reads and a write: off the loop (Postgres when the
        # session is not cached). resolve_session_id never raises.
        session_id = await asyncio.to_thread(resolve_session_id, thread_id)
        if not session_id:
            session_id = await asyncio.to_thread(ensure_session_for_thread, thread_id)
        turn_id = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id)

        # The decision, written down everywhere it is read -- the registry
        # (the row stayed `pending` forever after an auto-deny until
        # 2026-09-01) AND the transcript part, which stayed `pending` until
        # 2026-09-26: the turn reloaded with a dead Approve row and its
        # answer missing (turn 9bdd89fd93cb).
        from kazma_core.safety.hitl_gates import TIMEOUT_ACTOR

        from kazma_ui.chat_runs_end import drive_clock
        from kazma_ui.hitl_decision import record_gate_decision

        # The id the card is keyed by: the checkpoint payload has none, and a
        # timeout recorded without it became a second, stray row.
        recorded = True
        decided_at = drive_clock()
        _iid = await record_gate_decision(
            thread_id,
            decision="timeout",
            actor=TIMEOUT_ACTOR,
            tool=str((_intr_payload or {}).get("tool") or ""),
            payload=dict(_intr_payload or {}),
            interrupt_id=_iid,
            session_id=session_id,
            turn_id=turn_id,
            require_durable=True,
        )

        try:
            from kazma_ui.delivery import get_turn_broker

            await get_turn_broker().emit(thread_id, {
                "type": "approval_timeout",
                "data": {
                    "thread_id": thread_id,
                    "interrupt_id": _iid,
                    "tool": str((_intr_payload or {}).get("tool") or ""),
                    "turn_id": turn_id,
                    "message": (
                        "Approval timed out after "
                        f"{int(timeout_s)}s — continuing without this tool."
                    ),
                },
            })
        except Exception:
            logger.debug("[HITL-WD] timeout frame skipped", exc_info=True)

        # A chat app's turn goes back to its chat (its answer and its next
        # card); any other is resumed into the journal -- not awaited on the
        # watchdog tick. invoke_turn still runs inside the streamer so
        # SessionStore gets the continuation (2026-08-31 silent turn
        # b1cb7994e22a). Once Spaces is enforced the route was read before
        # the timeout was recorded.
        if not enforced:
            route = await _chat_app_route(graph, config)
        # The turn goes on as its asker (Spaces S2-05): the card's own, read
        # from the live interrupt before anything was recorded, not the
        # chat's opener whom a resume with nothing bound would run as -- a
        # chat app's resume too (the second review: it ran unbound). Nothing
        # is bound on an install that does not enforce Spaces.
        # Carried out only while its chat is there, in the same step as the
        # drive is started and registered (chat_runs_end.begin_drive): a chat
        # that went away since took the gate (expired, not run), and nothing
        # continues; its card is stamped settled.
        from kazma_ui.chat_runs_end import begin_drive, real_gate_id, refused_drive
        from kazma_ui.hitl_answerers import as_the_asker

        drive_gate = await asyncio.to_thread(real_gate_id, _iid or _intr_id)
        if not begin_drive(thread_id, drive_gate, since=decided_at):
            logger.info("[HITL-WD] thread=%s: its chat went away before the expiry was carried out; "
                        "nothing continues", str(thread_id)[:12])
            await asyncio.to_thread(refused_drive, thread_id, drive_gate, session_id, turn_id)
            return
        if route is not None and _chat_app_resumer is not None:
            with as_the_asker(whose):
                task = asyncio.create_task(
                    _chat_app_resumer[1](
                        thread_id=thread_id,
                        resume_cmd=_resume_cmd,
                        resume_config=config,
                        platform=route[0],
                        target_id=route[1],
                        tool=str((_intr_payload or {}).get("tool") or ""),
                        timeout_s=timeout_s,
                        # The expiry is said in the card's language.
                        lang=str((_intr_payload or {}).get("card_lang") or ""),
                    )
                )
        else:
            with as_the_asker(whose):
                task = asyncio.create_task(
                    _drive_graph_to_journal(
                        graph,
                        _resume_cmd,
                        config,
                        thread_id=thread_id,
                        session_id=session_id,
                        reply_turn_id=turn_id,
                    )
                )
        _deny_tasks.add(task)
        task.add_done_callback(_deny_tasks.discard)
        register_turn(thread_id, task)
        mark_thread_unpaused(thread_id)
    except Exception:
        if enforced and not recorded:
            # Nothing recorded yet: the card stays pending, claimed by
            # nobody, and the next pass tries again (at most three passes).
            if len(_read_failures) >= _READ_FAILURES_KEPT:
                _read_failures.pop(next(iter(_read_failures)))
            _read_failures[card] = _read_failures.get(card, 0) + 1
            logger.warning("[HITL-WD] thread=%s: the expired card could not be read (pass %d of %d)",
                           str(thread_id)[:12], _read_failures[card], _READS_BEFORE_GIVING_UP, exc_info=True)
        else:
            logger.exception("[HITL-WD] auto-deny resume failed for thread=%s", thread_id)


#: Passes the watchdog reads an expired card that cannot be read before it
#: records the timeout anyway and closes the turn (Spaces S2-05).
_READS_BEFORE_GIVING_UP = 3
_READ_FAILURES_KEPT = 500
_read_failures: dict[tuple[str, str], int] = {}


async def _whose_and_departed(thread_id: str, interrupt_id: str,
                              payload: dict[str, Any] | None) -> tuple[Any, bool]:
    """Whose the expired card is (``hitl_answerers.whose_card``, from the
    live interrupt's id and payload), and whether its asker has left the
    card's space since (``identity.asker_left``). ``(None, False)`` while the
    install does not enforce Spaces. Raises when either cannot be read."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return None, False

    def _read() -> tuple[Any, bool]:
        from kazma_core.spaces.identity import asker_left
        from kazma_ui.hitl_answerers import whose_card

        whose = whose_card(thread_id, interrupt_id, dict(payload or {}))
        return whose, asker_left(whose.space_id, whose.asker)

    return await asyncio.to_thread(_read)


#: The line a turn ends with when the card it waited on belongs to someone
#: who may no longer act in its space (Spaces S2-05; 2026-12: disabled, or
#: the space being erased, too): it is not resumed as anyone.
_DEPARTED_EN = ("⚠️ This turn was stopped: {name} can no longer act in this space, so the approval "
                "was closed as denied and the turn they started does not go on.")
_DEPARTED_AR = ("⚠️ توقف هذا الدور: لم يعد {name} قادرًا على العمل في هذه المساحة، فأُغلق طلب الموافقة "
                "مرفوضًا ولا يستمر الدور الذي بدأه.")


def _asked(values: dict[str, Any]) -> str:
    """The turn's question, for the language of a line about it."""
    for message in reversed(list(values.get("messages") or [])):
        if isinstance(message, dict) and message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _departed_text(asker: str, values: dict[str, Any]) -> str:
    """The departed line in the language of the turn's question. Blocking
    (the identity store, for the person's name)."""
    from kazma_core.language_lock import in_their_language

    from kazma_core.spaces.identity import IdentityUnavailable, read_registry

    name = ""
    try:
        account = (read_registry().get("accounts") or {}).get(asker) or {}
        name = str(account.get("name") or "").strip()
    except IdentityUnavailable:
        # The line still says why, without the name.
        logger.debug("[HITL-WD] the departed person's name could not be read", exc_info=True)
    return in_their_language(_asked(values),
                             _DEPARTED_EN.format(name=name or "the person who asked"),
                             _DEPARTED_AR.format(name=name or "صاحب الطلب"))


_UNREAD_EN = ("⚠️ This turn was stopped: its approval expired, and Kazma could not tell whose it was, "
              "so it does not go on as anyone.")
_UNREAD_AR = "⚠️ توقف هذا الدور: انتهت مهلة الموافقة، ولم يتبيّن Kazma صاحبها، فلا يستمر باسم أحد."


def _unread_text(values: dict[str, Any]) -> str:
    from kazma_core.language_lock import in_their_language

    return in_their_language(_asked(values), _UNREAD_EN, _UNREAD_AR)


async def _close_turn_unread(graph: Any, config: dict[str, Any], thread_id: str,
                             payload: dict[str, Any] | None, interrupt_id: str) -> None:
    """End a turn whose expired card could not be read for three passes:
    the timeout is recorded, the turn ends with a line saying why, and
    nothing is resumed as anyone. Kazma's own work for the chat's space
    (its thread record), bound to the account its own work acts for -- or,
    while the identity store cannot say who that is, to the admin's: closing
    the turn writes its line and records the timeout, and runs no model and
    no tool as anyone."""
    from kazma_core.spaces.identity import IdentityUnavailable, acting_account
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope
    from kazma_core.spaces.threads import thread_home

    space = await asyncio.to_thread(thread_home, thread_id)
    try:
        acting = await asyncio.to_thread(acting_account, space)
    except IdentityUnavailable:
        logger.warning("[HITL-WD] thread=%s: the identity store is away; the turn is closed with its line",
                       str(thread_id)[:12])
        acting = OWNER_ACCOUNT_ID
    with bind_scope(space, acting):
        await _close_the_turn(graph, config, thread_id, None, payload, interrupt_id)


async def _close_turn_of_departed(graph: Any, config: dict[str, Any], thread_id: str, whose: Any,
                                  payload: dict[str, Any] | None, interrupt_id: str, *,
                                  mechanism: str = "graph") -> None:
    """End a turn whose card belongs to someone who may no longer act in the
    card's space -- at once, whatever its age (2026-12: it waited for the
    timeout, and a long task's card was parked for up to a day): the card is
    closed as denied by nobody (``departed_cards``: the registry, the
    transcript and the journal say ``denied``, the gate ends with
    ``asker_left``), the turn ends with a line saying why
    (``turn_budget.write_turn_end``), its long task is stopped
    ``asker_left`` with its children, and nothing is resumed -- not as the
    asker, who is gone, and not as anyone else. A step that fails raises to
    the watchdog's handler, which logs it; the next pass sees what is left.
    Kazma's own work for the card's space: it runs bound to that space and
    the account its own work acts for (the chat store is each space's; the
    person who left is not bound). A card that is no chat's (a bridge
    question, a swarm request: *mechanism*) is closed as denied by
    ``departed_cards.close_other_card``."""
    from kazma_core.spaces.identity import acting_account
    from kazma_core.spaces.scope import bind_scope
    from kazma_ui.chat_runs_end import CHAT_MECHANISMS

    space = str(getattr(whose, "space_id", "") or "")
    with bind_scope(space, await asyncio.to_thread(acting_account, space)):
        if mechanism not in CHAT_MECHANISMS:
            from kazma_ui.departed_cards import close_other_card

            await close_other_card(mechanism, interrupt_id)
            return
        await _close_departed_card(graph, config, thread_id, whose, payload, interrupt_id)


async def close_departed_card_now(graph: Any, thread_id: str, whose: Any, payload: dict[str, Any] | None,
                                  interrupt_id: str, *, mechanism: str = "graph") -> None:
    """:func:`_close_turn_of_departed` for a decision route that found the
    card's asker may no longer act (``routes_direct.misc``, a chat app's
    button; *mechanism* for a card that is no chat's, such as a bridge
    question): closed at once, in the background, never as whoever pressed.
    Never raises: the background task's failure is said under its name
    (``background._on_done``), and the watchdog's next pass closes it."""
    from kazma_core.background import spawn_background
    from kazma_ui.chat_runs_end import CHAT_MECHANISMS

    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    async def _close() -> None:
        card, card_id = payload, interrupt_id
        if card is None and mechanism in CHAT_MECHANISMS:
            from kazma_core.safety.commitment.resume import pending_interrupt

            card, live_id = await pending_interrupt(graph, config)
            card_id = card_id or live_id
        await _close_turn_of_departed(graph, config, thread_id, whose, card, card_id, mechanism=mechanism)

    spawn_background(_close(), name=f"hitl:departed:{str(thread_id)[:12]}")


async def _close_departed_card(graph: Any, config: dict[str, Any], thread_id: str, whose: Any,
                               payload: dict[str, Any] | None, interrupt_id: str) -> None:
    """:func:`_close_turn_of_departed`'s steps, in the space's scope."""
    from kazma_core.agent.task_stop import stop_task_and_children
    from kazma_core.agent.turn_budget import write_turn_end
    from kazma_ui.delivery import get_turn_broker
    from kazma_ui.departed_cards import REASON, close_chat_card
    from kazma_ui.reply_sink import resolve_reply_turn
    from kazma_ui.sse_chat._streaming import mark_thread_unpaused
    from kazma_ui.turn_runtime import close_turn, ensure_session_for_thread, resolve_session_id

    if payload is None:
        # A card on record with no turn paused on it (a ghost): closed as
        # denied all the same; there is no turn to end.
        await close_chat_card(thread_id, gate_id=interrupt_id, payload={})
        await stop_task_and_children(thread_id, reason=REASON, settle_gates=False)
        mark_thread_unpaused(thread_id)
        logger.info("[HITL-WD] thread=%s: the card of a person who may no longer act here was closed as denied",
                    str(thread_id)[:12])
        return
    session_id = await asyncio.to_thread(resolve_session_id, thread_id)
    if not session_id:
        session_id = await asyncio.to_thread(ensure_session_for_thread, thread_id)
    snapshot = await graph.aget_state(config)
    values = dict(getattr(snapshot, "values", None) or {})
    turn_id = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id, str(values.get("turn_uid") or ""))
    text = await asyncio.to_thread(_departed_text, str(getattr(whose, "asker", "") or ""), values)
    await close_chat_card(thread_id, gate_id=interrupt_id, payload=dict(payload or {}),
                          session_id=session_id, turn_id=turn_id)
    await write_turn_end(graph, config, thread_id, text)
    await stop_task_and_children(thread_id, reason=REASON, settle_gates=False)
    mark_thread_unpaused(thread_id)
    await close_turn(graph, config, session_id=session_id, thread_id=thread_id, turn_id=turn_id)
    logger.info("[HITL-WD] thread=%s: the card's asker may no longer act in its space; the card was closed "
                "as denied and the turn ended, not resumed", str(thread_id)[:12])
    # The page's frame last: the turn is closed whether or not it is heard.
    await get_turn_broker().emit(thread_id, {
        "type": "approval_timeout",
        "data": {
            "thread_id": thread_id,
            "interrupt_id": interrupt_id,
            "tool": str((payload or {}).get("tool") or ""),
            "turn_id": turn_id,
            "message": text,
        },
    })


async def _close_the_turn(graph: Any, config: dict[str, Any], thread_id: str, whose: Any,
                          payload: dict[str, Any] | None, interrupt_id: str) -> None:
    """:func:`_close_turn_of_departed`'s steps, in the space's scope."""
    from kazma_core.agent.turn_budget import write_turn_end
    from kazma_core.safety.hitl_gates import TIMEOUT_ACTOR
    from kazma_ui.delivery import get_turn_broker
    from kazma_ui.hitl_decision import record_gate_decision
    from kazma_ui.hitl_gate_bridge import settle_thread_gates
    from kazma_ui.reply_sink import resolve_reply_turn
    from kazma_ui.sse_chat._streaming import mark_thread_unpaused
    from kazma_ui.turn_runtime import close_turn, ensure_session_for_thread, resolve_session_id

    session_id = await asyncio.to_thread(resolve_session_id, thread_id)
    if not session_id:
        session_id = await asyncio.to_thread(ensure_session_for_thread, thread_id)
    snapshot = await graph.aget_state(config)
    values = dict(getattr(snapshot, "values", None) or {})
    turn_id = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id, str(values.get("turn_uid") or ""))
    text = (await asyncio.to_thread(_departed_text, str(getattr(whose, "asker", "") or ""), values)
            if whose is not None else _unread_text(values))
    await record_gate_decision(
        thread_id, decision="timeout", actor=TIMEOUT_ACTOR,
        tool=str((payload or {}).get("tool") or ""), payload=dict(payload or {}),
        interrupt_id=interrupt_id, session_id=session_id, turn_id=turn_id, require_durable=True,
    )
    await write_turn_end(graph, config, thread_id, text)
    await settle_thread_gates(thread_id, outcome="asker_left" if whose is not None else "unreadable")
    mark_thread_unpaused(thread_id)
    await close_turn(graph, config, session_id=session_id, thread_id=thread_id, turn_id=turn_id)
    logger.info("[HITL-WD] thread=%s: %s; the turn was closed, not resumed", str(thread_id)[:12],
                "the card's asker left its space" if whose is not None else "the expired card could not be read")
    # The page's frame last: the turn is closed whether or not it is heard.
    await get_turn_broker().emit(thread_id, {
        "type": "approval_timeout",
        "data": {
            "thread_id": thread_id,
            "interrupt_id": interrupt_id,
            "tool": str((payload or {}).get("tool") or ""),
            "turn_id": turn_id,
            "message": text,
        },
    })


def _finite_stamp(value: object) -> float | None:
    """A positive wall-clock time, or None when *value* is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return None
    if stamp != stamp or stamp <= 0:
        return None
    return stamp


async def _gate_created_at(gate_id: str) -> float | None:
    """The gate row's ``created_at``, off the loop. None when it cannot be read."""

    def _read() -> float | None:
        from kazma_core.safety.hitl_gates import gate_for

        row = gate_for(gate_id)
        return None if row is None else _finite_stamp(getattr(row, "created_at", None))

    try:
        return await asyncio.to_thread(_read)
    except (OSError, sqlite3.Error, RuntimeError, LookupError):
        logger.warning("[HITL-WD] could not read the gate clock for %s", gate_id, exc_info=True)
        return None


async def _approval_age_s(ledger: Any, item: dict[str, Any]) -> float | None:
    """Seconds since the task was parked, from a stored wall time.

    The ledger's ``parked_at`` wins. A row parked before that stamp uses the
    item's ``created_at`` or the gate row's own. None when no wall time exists:
    the watchdog's in-memory age is not a substitute.
    """
    from kazma_core.agent.task_parking import remember_parked_at

    waiting = ledger.waiting_on if isinstance(getattr(ledger, "waiting_on", None), dict) else {}
    stamp = _finite_stamp(waiting.get("parked_at"))
    if stamp is None:
        stamp = _finite_stamp(item.get("created_at"))
    if stamp is None:
        gate_id = str(item.get("gate_id") or item.get("interrupt_id") or "").strip()
        if gate_id:
            stamp = await _gate_created_at(gate_id)
    if stamp is None:
        return None
    if _finite_stamp(waiting.get("parked_at")) is None:
        await asyncio.to_thread(remember_parked_at, str(getattr(ledger, "thread_id", "") or ""), stamp)
    return max(0.0, time.time() - stamp)


async def _handle_task_approval_window(
    thread_id: str,
    item: dict[str, Any],
    *,
    age_s: float,
) -> str:
    """Decide whether *thread_id*'s approval timeout should park, expire, or fall through.

    Returns:
    - ``"legacy"``: runtime off or not an active runtime task (use today's auto-deny).
    - ``"parked"``: active runtime task still inside ``approval_wait_hours`` (do NOT deny).
    - ``"expired"``: active runtime task exceeded ``approval_wait_hours`` (auto-deny + stop).

    *age_s* is the watchdog's in-memory age since this process first saw the
    card. A restart clears it, so it does not decide ``approval_wait_hours``.
    """
    from kazma_core.agent.task_runtime_config import approval_wait_hours, task_runtime_enabled

    if not await asyncio.to_thread(task_runtime_enabled):
        return "legacy"
    wait_hours = await asyncio.to_thread(approval_wait_hours)
    task_ttl_s = float(wait_hours) * 3600.0
    gate_id = str(item.get("gate_id") or item.get("interrupt_id") or "")

    from kazma_core.agent.task_parking import notify_approval_parked, park_task_for_approval

    is_task, ledger, newly_parked = await asyncio.to_thread(
        park_task_for_approval, thread_id, gate_id
    )
    if not is_task or ledger is None:
        return "legacy"
    age = await _approval_age_s(ledger, item)
    if age is None or age < task_ttl_s:
        if newly_parked:
            await notify_approval_parked(ledger)
        return "parked"
    return "expired"


async def _close_departed_cards(graph: Any, pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close at once, whatever its age, each waiting card whose asker may no
    longer act in its space (``departed_cards.departed_cards``: taken out,
    left, disabled, deleted, the space being erased) -- before any timeout,
    and before a long task's card is parked (2026-12: such a card waited for
    the timeout, and a long task's for up to ``approval_wait_hours``). Each is
    closed as denied by nobody and its turn ended with a line saying why
    (:func:`_close_turn_of_departed`). Returns the cards left for the
    timeout. Nothing is read while Spaces is not enforced; when whose cards
    they are cannot be read, nothing is closed this pass (the timeout still
    asks, as before)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or not pending:
        return pending
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_ui.departed_cards import departed_cards

    try:
        found = await asyncio.to_thread(departed_cards, pending)
    except (IdentityUnavailable, sqlite3.Error, OSError):
        logger.warning("[HITL-WD] whose waiting cards these are cannot be read; looked at again next pass",
                       exc_info=True)
        return pending
    if not found:
        return pending
    from kazma_core.safety.commitment.resume import pending_interrupt
    from kazma_ui.chat_runs_end import CHAT_MECHANISMS

    taken: set[int] = set()
    for item, whose in found:
        taken.add(id(item))
        tid = str(item.get("thread_id") or "")
        _first_seen.pop(tid, None)
        mechanism = str(item.get("mechanism") or "graph")
        config = {"configurable": {"thread_id": tid, "checkpoint_ns": ""}}
        card = str(item.get("gate_id") or item.get("interrupt_id") or tid)
        try:
            payload, live_id = (await pending_interrupt(graph, config)
                                if mechanism in CHAT_MECHANISMS and tid else (None, ""))
            await _close_turn_of_departed(
                graph, config, tid, whose, payload,
                live_id or str(item.get("gate_id") or item.get("interrupt_id") or ""), mechanism=mechanism)
            _close_failed.discard(card)
        except Exception:  # noqa: BLE001 -- said once a card; the next pass closes what is left
            first = card not in _close_failed
            if first:
                if len(_close_failed) >= _READ_FAILURES_KEPT:
                    _close_failed.clear()
                _close_failed.add(card)
            logger.log(logging.WARNING if first else logging.DEBUG,
                       "[HITL-WD] the card of a person who may no longer act on thread=%s could not be closed; "
                       "the next pass tries again", tid[:12], exc_info=True)
    return [item for item in pending if id(item) not in taken]


#: The departed people's cards that could not be closed: said once each.
_close_failed: set[str] = set()


async def _watchdog_loop(
    graph_getter: Callable[[], Any],
    checkpointer_getter: Callable[[], Any],
) -> None:
    from kazma_core.safety.hitl import get_hitl_config

    from kazma_ui.hitl_approval import _get_pending_approvals

    logger.info("[HITL-WD] Approval-timeout watchdog started")
    while not is_shutting_down():
        try:
            await asyncio.sleep(_SCAN_INTERVAL_SECONDS)
            if is_shutting_down():
                break
            from kazma_core.db import availability

            # An auto-deny resumes the turn from its checkpoint, which is the
            # database's: during an outage it only fails. A card nobody
            # answered is denied once the database answers again.
            if await availability.wait_while_away():
                break

            # Off the loop: a ConfigStore read (a Postgres round trip) plus a
            # YAML merge. This tick was the most frequent loop-stall site in
            # the live install's dumps (14 of 70, 2026-08-30 .. 09-23).
            cfg = await asyncio.to_thread(get_hitl_config)
            if not cfg.get("enabled"):
                continue

            # Tell processes with no bus that a human is reachable here.
            # `kazma mcp` runs as a child of an MCP client and cannot see the
            # in-process approval bus; it queues into the gate registry
            # instead, but only while this beat is fresh. Written from the
            # loop that reads pending gates on purpose -- it is evidence of
            # the behaviour being relied on, not a claim beside it.
            try:
                from kazma_core.safety.bus_bridge import record_watcher

                await asyncio.to_thread(
                    record_watcher, kind="ui", detail="hitl-timeout-watchdog"
                )  # a SQLite write to hitl_gates.db
            except Exception:
                logger.debug("[HITL-WD] watcher heartbeat skipped", exc_info=True)
            timeout_s = float(cfg.get("approval_timeout_seconds", 300) or 0)
            auto_deny = bool(cfg.get("auto_deny_on_timeout", True))
            from kazma_core.spaces.scope import spaces_enforced

            if timeout_s <= 0 and not spaces_enforced():
                continue  # timeout disabled, and no departed person's card to close

            graph = graph_getter()
            checkpointer = checkpointer_getter()
            if graph is None or checkpointer is None:
                continue

            from kazma_ui.hitl_gate_bridge import pending_items_from_registry

            registry_items = await pending_items_from_registry()
            if registry_items is not None:
                pending = registry_items
            else:
                # Every space's, with nothing bound (a page's listing keeps its
                # own space: S4-01, H6).
                with install_statements("every space's waiting approvals, for their timeout"):
                    pending = await _get_pending_approvals(graph, checkpointer)
            now = time.monotonic()
            current_ids = {str(p.get("thread_id")) for p in pending if p.get("thread_id")}

            # Drop threads that resolved (approved/denied/expired) since last tick
            for tid in list(_first_seen):
                if tid not in current_ids:
                    _first_seen.pop(tid, None)

            # A card of someone who may no longer act in its space is closed
            # now, before any timeout or parking (2026-12) -- also with the
            # timeout off: it is no timeout.
            pending = await _close_departed_cards(graph, pending)
            if timeout_s <= 0:
                continue  # timeout disabled

            for item in pending:
                tid = str(item.get("thread_id") or "")
                if not tid:
                    continue
                first = _first_seen.setdefault(tid, now)
                age = now - first
                if age < timeout_s:
                    continue
                # Spec §6: for an active runtime task, passing approval_timeout_seconds
                # parks the task (gate stays pending, one notice to origin chat) rather
                # than auto-denying, until agent.task_runtime.approval_wait_hours elapses.
                _task_action = await _handle_task_approval_window(tid, item, age_s=age)
                if _task_action == "parked":
                    continue
                # Expired
                _first_seen.pop(tid, None)
                if auto_deny:
                    # Registry = which is pending; checkpoint = how.
                    # A stale row must not resume a graph that is not paused.
                    from kazma_core.safety.commitment.resume import (
                        read_pending_interrupt,
                    )

                    graph_cfg = {
                        "configurable": {
                            "thread_id": tid,
                            "checkpoint_ns": "",
                        }
                    }
                    live = await read_pending_interrupt(graph, graph_cfg)
                    if live is None:
                        logger.info(
                            "[HITL-WD] skip auto-deny thread=%s — "
                            "no live checkpoint interrupt",
                            tid,
                        )
                        # Registry says pending but the checkpoint holds no
                        # live interrupt and no turn is running — a ghost row
                        # (crash between resume and settle, or a pre-dual-write
                        # auto-deny). Orphan-settle it here or the card sits
                        # in chat/dashboard forever and re-scans every window.
                        try:
                            from kazma_ui.active_turns import is_turn_running

                            if not is_turn_running(tid):
                                from kazma_core.metrics import (
                                    record_hitl_gate_reconciled,
                                )
                                from kazma_core.safety.hitl_gates import (
                                    live_gates_async,
                                    settle_gate_async,
                                )

                                for row in await live_gates_async(tid):
                                    if row.state == "pending":
                                        try:
                                            await settle_gate_async(
                                                row.gate_id, "orphaned"
                                            )
                                            record_hitl_gate_reconciled(
                                                "orphaned"
                                            )
                                            logger.info(
                                                "[HITL-WD] orphan-settled ghost "
                                                "gate=%s thread=%s",
                                                row.gate_id,
                                                tid,
                                            )
                                        except Exception:
                                            pass
                        except Exception:
                            logger.debug(
                                "[HITL-WD] orphan sweep skipped", exc_info=True
                            )
                        continue
                    await _time_out(graph, tid, timeout_s, _task_action)
                else:
                    logger.warning(
                        "[HITL-WD] Approval for thread=%s is %.0fs past the %.0fs "
                        "timeout (auto_deny_on_timeout=false — waiting for a human)",
                        tid,
                        age,
                        timeout_s,
                    )
                    # Re-track so we log at most once per window
                    _first_seen[tid] = now
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[HITL-WD] scan failed — retrying next tick")


def start_hitl_timeout_watchdog(
    graph_getter: Callable[[], Any],
    checkpointer_getter: Callable[[], Any],
) -> asyncio.Task | None:
    """Start the approval-timeout watchdog (idempotent).

    Args:
        graph_getter: callable returning the live compiled graph (or None).
        checkpointer_getter: callable returning the live checkpointer (or None).

    Returns the created task, or the existing one if already running.
    """
    global _watchdog_task
    if _watchdog_task is not None and not _watchdog_task.done():
        return _watchdog_task
    _first_seen.clear()
    _watchdog_task = asyncio.create_task(
        _watchdog_loop(graph_getter, checkpointer_getter),
        name="hitl-timeout-watchdog",
    )
    return _watchdog_task


async def stop_hitl_timeout_watchdog() -> None:
    """Cancel the watchdog task (called during app shutdown)."""
    global _watchdog_task
    task = _watchdog_task
    _watchdog_task = None
    if task is not None and not task.done():
        from kazma_core.bounded_cancel import cancel_and_wait

        await cancel_and_wait(task, what="approval timeout watchdog")
    _first_seen.clear()
