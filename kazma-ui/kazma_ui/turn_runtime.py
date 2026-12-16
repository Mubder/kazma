"""TurnRunner + TurnCloser — one invoke, one session write.

Headless graph finishers (HITL watchdog auto-deny, approve resume, steer,
gateway HITL resume) used to call ``graph.ainvoke`` and never write the
SessionStore. The 2026-08-31 silent turn (checkpoint had the report,
chat still showed the HITL stub) is that class.

Production UI/gateway code must not call ``graph.ainvoke`` directly.
``invoke_turn`` is the invoke; ``close_turn`` always projects the
checkpoint into ``reply_sink`` afterwards (including when the client is
gone). Transports remain pipes.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
from collections import OrderedDict
from typing import Any

__all__ = [
    "astream_events",
    "close_turn",
    "ensure_session_for_thread",
    "invoke_turn",
    "persist_reply",
    "resolve_session_id",
]

logger = logging.getLogger(__name__)


def _thread_id_of(config: dict[str, Any] | None, thread_id: str = "") -> str:
    if thread_id:
        return thread_id
    try:
        return str((config or {}).get("configurable", {}).get("thread_id") or "")
    except Exception:
        return ""


def resolve_session_id(thread_id: str, session_id: str = "") -> str:
    """Return *session_id* or the SessionStore row for *thread_id*."""
    if session_id:
        return session_id
    if not thread_id:
        return ""
    try:
        from kazma_ui.session_manager import get_session_manager

        sess = get_session_manager().get_by_thread_id(thread_id)
        return str(getattr(sess, "session_id", "") or "") if sess is not None else ""
    except Exception:
        logger.debug(
            "[turn_runtime] session lookup failed thread=%s",
            thread_id[:12],
            exc_info=True,
        )
        return ""


def _chat_deleted(session_id: str, thread_id: str) -> bool:
    """Whether the chat was deleted in this process: a late write to it is
    no lost reply. Memory only."""
    from kazma_ui.session_manager import get_session_manager

    return get_session_manager().chat_deleted(session_id, thread_id)


def ensure_session_for_thread(thread_id: str) -> str:
    """Mint or bind a web session for *thread_id*. Never raises; a chat that
    was deleted is not minted again.

    Used by HITL approve-resume when no sidebar row exists yet (Telegram
    pause, watchdog auto-deny, a thread the web UI has never opened).
    ``canonical_web_session`` prefers a named season; otherwise
    ``get_or_create`` mints one and we bind ``thread_id`` so later
    ``get_by_thread_id`` / ``persist_reply`` resolve.
    """
    if not thread_id:
        return ""
    try:
        from kazma_core.sessions.directory import canonical_web_session
        from kazma_ui.session_manager import get_session_manager

        store = get_session_manager()
        session = canonical_web_session(thread_id) or store.get_or_create(thread_id)
        if session is None:
            return ""
        if str(getattr(session, "thread_id", "") or "") != thread_id:
            session.thread_id = thread_id
            store.put(session)
        return str(getattr(session, "session_id", "") or "")
    except Exception:
        logger.debug(
            "[turn_runtime] session mint failed thread=%s",
            thread_id[:12],
            exc_info=True,
        )
        return ""


def _snapshot_paused(snap: Any) -> bool:
    try:
        if snap is None:
            return False
        for task in getattr(snap, "tasks", None) or []:
            if getattr(task, "interrupts", None):
                return True
        return bool(getattr(snap, "next", None))
    except Exception:
        return False


async def close_aborted_turn(thread_id: str, turn_id: str = "") -> bool:
    """Close the reply turn /abort cancelled. Never raises. *turn_id* is the
    turn that was open before the cancel, whose run may have closed it since.

    The cancelled run saves its row open (interrupted) and nothing closed it:
    the turn-liveness watchdog reported it stuck ten minutes later and a page
    would show it still running (live 2026-10-20). The row keeps a partial
    answer that is longer; an empty one gets the cancellation note."""
    from kazma_core.agent.steer import ABORTED_ANSWER
    from kazma_ui.reply_sink import current_reply_turn

    turn_id = turn_id or current_reply_turn(thread_id)
    if not thread_id or not turn_id:
        return False
    return await asyncio.to_thread(_close_aborted, thread_id, turn_id, ABORTED_ANSWER)


def _close_aborted(thread_id: str, turn_id: str, note: str) -> bool:
    """Never raises: both callees never do. A content-only write (no parts)
    never shrinks the row, so a longer partial answer stays."""
    session_id = resolve_session_id(thread_id)
    if not session_id:
        return False
    saved = persist_reply(session_id, turn_id, note, interrupted=False,
                          thread_id=thread_id, parts=[], allow_shrink=False)
    from kazma_ui.reply_sink import mark_reply_stopped

    stopped = mark_reply_stopped(session_id, thread_id, turn_id)
    return saved or stopped  # either write closed the row


def persist_reply(
    session_id: str,
    reply_turn_id: str,
    content: str,
    *,
    interrupted: bool = False,
    pending: bool = False,
    open_turn: bool | None = None,
    thread_id: str = "",
    model: str = "",
    run_model: str = "",
    tokens: int | None = None,
    cost: float | None = None,
    cost_known: bool | None = None,
    duration_ms: float | None = None,
    tokens_per_second: float | None = None,
    activity: list[dict[str, Any]] | None = None,
    parts: list[dict[str, Any]] | None = None,
    streamed_text: str = "",
    allow_shrink: bool | None = None,
) -> bool:
    """Write this turn's reply through the sink. Never raises.

    ``model`` is the model that answered (shown on the reply); ``run_model``
    the one the turn ran with (a client naming none continues with it).
    """
    if not session_id or not reply_turn_id:
        return False
    if open_turn is None:
        open_turn = interrupted
    if allow_shrink is None:
        # Content-only writes must not clobber a longer hop. When *parts*
        # carries a text part, upsert derives content from that part.
        allow_shrink = False
    try:
        from kazma_ui.reply_sink import close_reply_turn, upsert_reply
        from kazma_ui.turn_document import activity_of, parts_from_stream

        if parts is None:
            parts = parts_from_stream(
                streamed=streamed_text,
                final=content,
                activity=activity,
            )
        derived_act = activity_of(parts) or activity

        ok = upsert_reply(
            session_id,
            reply_turn_id,
            content,
            open_turn=open_turn,
            pending=pending,
            activity=derived_act,
            parts=parts,
            model=model or None,
            run_model=run_model or None,
            tokens=tokens,
            cost=cost,
            cost_known=cost_known,
            duration_ms=duration_ms,
            tokens_per_second=tokens_per_second,
            allow_shrink=allow_shrink,
        )
        if not open_turn:
            if ok:
                # This turn, never a newer one the thread has opened since.
                close_reply_turn(thread_id, turn_id=reply_turn_id)
            else:
                close_reply_turn(thread_id, session_id, reply_turn_id)
        # Say what the store answered (FA-108): "persisted" was logged for a
        # write the store refused, so the log read as saved over a reply only
        # the checkpoint held.
        if ok and open_turn:
            # A save while the reply streams: routine (750 lines a day, plan G1).
            logger.debug(
                "[turn] Reply persisted thread=%s turn=%s chars=%d interrupted=%s",
                (thread_id or "")[:12],
                reply_turn_id[:12],
                len(str(content or "")),
                interrupted,
            )
        elif ok:
            logger.info(
                "[turn] Reply persisted thread=%s turn=%s chars=%d interrupted=%s",
                (thread_id or "")[:12],
                reply_turn_id[:12],
                len(str(content or "")),
                interrupted,
            )
        elif _chat_deleted(session_id, thread_id):
            logger.info("[turn] Reply not saved: its chat was deleted thread=%s turn=%s",
                        (thread_id or "")[:12], reply_turn_id[:12])
        elif not str(content or "").strip() and not pending:
            logger.debug(
                "[turn] Nothing to persist thread=%s turn=%s (no text yet)",
                (thread_id or "")[:12],
                reply_turn_id[:12],
            )
        else:
            logger.warning(
                "[turn] Reply NOT persisted thread=%s turn=%s chars=%d: the "
                "transcript store refused it (the reply is still in the checkpoint)",
                (thread_id or "")[:12],
                reply_turn_id[:12],
                len(str(content or "")),
            )
        return ok
    except Exception:
        logger.warning(
            "[turn] Reply persist FAILED thread=%s turn=%s (the reply is still "
            "in the checkpoint; the session was NOT updated)",
            (thread_id or "")[:12],
            reply_turn_id[:12],
            exc_info=True,
        )
        try:
            from kazma_core.observability.ops_alerts import alert

            alert(
                "reply.persist_failed",
                "A reply was produced but NOT saved to the transcript.",
                # Same wording as reply_sink: the old "still in the
                # checkpoint" read as safe to restart, and it is not.
                f"session={str(session_id)[:12]} turn={str(reply_turn_id)[:12]} "
                f"chars={len(str(content or ''))}. It may exist only in "
                f"memory: do not restart Kazma until this is fixed. The "
                f"checkpoint copy is recovered only while this is the chat's "
                f"last turn.",
                severity="error",
            )
        except Exception:
            pass
        return False


def _remember_finished_turn(snap: Any, thread_id: str) -> None:
    """Hand a finished turn to long-term memory -- the one call site
    (``consolidator.remember_turn``; AGENTS §15G). Every transport closes its
    turns here, so every conversation is remembered: until 2026-09-26 only
    the gateway handler did it, and no web chat turn reached memory from
    2026-08-08. A memory problem never stops the reply from being saved."""
    try:
        from kazma_core.memory.consolidator import remember_turn

        remember_turn(getattr(snap, "values", None) or {}, thread_id=thread_id)
    except (TypeError, ValueError, KeyError, AttributeError, RuntimeError, ImportError):
        logger.warning(
            "[turn] finished turn not handed to memory thread=%s",
            (thread_id or "")[:12],
            exc_info=True,
        )


def _learn_from_finished_turn(snap: Any, thread_id: str) -> None:
    """Hand a finished turn to self-improvement -- the one call site
    (``self_improvement.learn_from_finished_turn``, FA-212): it reads the
    terminal state, so a failed turn or one kept out of memory teaches
    nothing. A lesson problem never stops the reply from being saved."""
    try:
        from kazma_core.skills.self_improvement import learn_from_finished_turn

        learn_from_finished_turn(getattr(snap, "values", None) or {}, thread_id=thread_id)
    except (TypeError, ValueError, KeyError, AttributeError, RuntimeError, ImportError):
        logger.warning(
            "[turn] finished turn not handed to self-improvement thread=%s",
            (thread_id or "")[:12],
            exc_info=True,
        )


#: Finished turns already logged by this process: close_turn runs after every
#: settlement of a turn (the stream's end, a disconnect, a late settle).
_finished_logged: OrderedDict[str, None] = OrderedDict()
_finished_lock = threading.Lock()
_FINISHED_LOGGED_MAX = 4096


def _note_finished_turn(snap: Any, thread_id: str) -> None:
    """Log one line per finished turn, whatever transport ran it.

    The daily digest counted "SSE turn complete", which only the web stream
    writes, and read only the current log file: on 2026-10-03 it reported
    "Turns completed: 0" over a day with three web turns and a Telegram one.
    The key names the turn the way memory does (thread, turn number,
    question) without putting either in the log; the digest counts distinct
    keys, so a close after a restart is not a second turn.
    """
    try:
        from kazma_core.memory.consolidator import extract_turn_texts, user_turn_index

        values = getattr(snap, "values", None) or {}
        messages = list(values.get("messages") or [])
        question, _answer = extract_turn_texts(messages)
        ident = f"{thread_id}\x00{user_turn_index(messages)}\x00{question[:512]}"
        key = hashlib.sha256(ident.encode("utf-8", "replace")).hexdigest()[:16]
        with _finished_lock:
            if key in _finished_logged:
                return
            _finished_logged[key] = None
            while len(_finished_logged) > _FINISHED_LOGGED_MAX:
                _finished_logged.popitem(last=False)
        gateway = values.get("_gateway")
        platform = str(gateway.get("platform") or "") if isinstance(gateway, dict) else ""
        if not platform and str(thread_id).startswith("gw-"):
            platform = str(thread_id).split("-", 2)[1]
        # The daily digest reads this line (observability.daily_digest). It
        # names the person the turn ran for by account id, never their words:
        # once Spaces is enforced the digest counts turns per person
        # (Spaces S1-24); ``-`` when the turn bound no person.
        from kazma_core.spaces.scope import bound_asker

        logger.info(
            "[turn] Turn finished: platform=%s key=%s failed=%s asker=%s",
            platform or "other",
            key,
            "yes" if values.get("turn_failed") else "no",
            bound_asker() or "-",
        )
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, ImportError):
        logger.warning(
            "[turn] finished turn not counted thread=%s",
            (thread_id or "")[:12],
            exc_info=True,
        )


async def close_turn(
    graph: Any = None,
    config: dict[str, Any] | None = None,
    *,
    session_id: str = "",
    thread_id: str = "",
    turn_id: str = "",
    streamed_text: str = "",
    activity: list[dict[str, Any]] | None = None,
    interrupted: bool | None = None,
    cut: bool = False,
) -> bool:
    """Project checkpoint + streamed text into SessionStore. Never raises.

    Called after every graph settlement (complete, HITL pause, auto-deny
    resume, disconnect). Same ``turn_id`` converges on one row.

    *cut*: somebody ended the run (Stop, an abort, a newer message, its chat
    going away). With no word said there is nothing to save and nothing
    failed: the turn is closed, and whoever ended it says why.
    """
    try:
        thread_id = _thread_id_of(config, thread_id)
        if not session_id:
            # A chat-store read (Postgres when the session is not cached).
            session_id = await asyncio.to_thread(resolve_session_id, thread_id)
        snap = None
        asst = ""
        if graph is not None and config is not None:
            try:
                snap = await graph.aget_state(config)
                if snap and getattr(snap, "values", None):
                    from kazma_ui.sse_chat._helpers import _this_turn_assistant_text

                    asst = _this_turn_assistant_text(snap.values.get("messages") or [])
            except Exception:
                logger.debug("[turn] close_turn aget_state failed", exc_info=True)
        paused = _snapshot_paused(snap)
        running = False
        claimed = False
        if thread_id:
            try:
                from kazma_ui.active_turns import is_turn_running

                running = is_turn_running(thread_id)
            except Exception:
                running = False
            try:
                from kazma_ui.hitl_status import is_resume_claimed

                claimed = is_resume_claimed(thread_id)
            except Exception:
                claimed = running
        leftover_claimed = False
        new_gate = False
        registry_answered = False
        # Gate registry (P6): decision truth for open/closed.
        # Pending row + paused ⇒ stay OPEN (silence rule).
        # Paused + no covering row ⇒ backfill from snapshot and stay OPEN
        # (unregistered pending gate — never "no question").
        # Pending row + not paused + not running ⇒ orphan-settle in seconds.
        if thread_id:
            try:
                from kazma_ui.hitl_gate_bridge import (
                    ensure_paused_gate,
                    registry_on,
                )

                if registry_on():
                    import asyncio as _aio

                    from kazma_core.safety.hitl_gates import (
                        live_gates,
                        settle_gate,
                    )

                    _rows = await _aio.to_thread(live_gates, thread_id)
                    _pending = [g for g in _rows if g.state == "pending"]
                    if _pending and paused:
                        new_gate = True
                    elif paused:
                        if await ensure_paused_gate(
                            thread_id,
                            snap,
                            session_id=session_id or "",
                            turn_id=turn_id or "",
                        ):
                            new_gate = True
                    elif _pending and not paused and not running:
                        from kazma_core.metrics import (
                            record_hitl_gate_reconciled,
                        )

                        for g in _pending:
                            try:
                                await _aio.to_thread(
                                    settle_gate, g.gate_id, "orphaned"
                                )
                                record_hitl_gate_reconciled("orphaned")
                            except Exception:
                                pass
                    registry_answered = True
            except Exception:
                logger.debug("[turn] gate registry check skipped", exc_info=True)
        if paused and thread_id and not new_gate and not registry_answered:
            # Thin execution fallback (kill-switch / registry outage): ask
            # the ONE status helper instead of re-deriving. A live
            # unanswered interrupt — including a NEW second gate raised
            # after Approve — classifies "pending" and must keep the turn
            # open, or the write→delete fake wrap-up returns in degraded
            # mode (2026-09-01 incident class).
            try:
                from kazma_ui.hitl_status import hitl_thread_status

                if await hitl_thread_status(thread_id, snapshot=snap) == "pending":
                    new_gate = True
            except Exception:
                logger.debug("[turn] thin fallback status skipped", exc_info=True)
        if paused and thread_id and not new_gate:
            leftover_claimed = bool(claimed or running)
        # A leftover checkpoint interrupt after Approve must not re-open
        # the row as pending. A live resume (running/claimed) is the same —
        # unless the pause is a NEW gate (see above), which always wins.
        stale_pause = (
            paused and not new_gate and (running or claimed or leftover_claimed)
        )
        if interrupted is None:
            interrupted = bool(paused) and not stale_pause
        else:
            interrupted = bool(interrupted) or (bool(paused) and not stale_pause)

        if snap is not None and not paused and not interrupted:
            _remember_finished_turn(snap, thread_id)
            _learn_from_finished_turn(snap, thread_id)
            _note_finished_turn(snap, thread_id)

        from kazma_ui.reply_sink import resolve_reply_text, resolve_reply_turn

        if not turn_id:
            turn_id = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id)
        # An interrupted/cancelled turn's checkpoint often still holds the
        # PREVIOUS assistant message. Streamed narration is this turn's row.
        if interrupted and str(streamed_text or "").strip():
            text = str(streamed_text).strip()
        else:
            # Terminal authority: a COMPLETED turn's respond-node synthesis
            # is the answer even when the streamed narration is longer —
            # longer-wins stays only for cancelled turns (2026-08-27).
            text = resolve_reply_text(asst, streamed_text, terminal=not interrupted)
        if cut and not text:
            from kazma_ui.reply_sink import close_reply_turn

            await asyncio.to_thread(close_reply_turn, thread_id, session_id, turn_id)
            return False
        if not text and not interrupted:
            text = (
                "⚠️ Your previous turn finished without producing a reply "
                "(the model may have failed silently). Please try again."
            )
        if not session_id:
            logger.warning(
                "[turn] close_turn has no session for thread=%s — checkpoint "
                "holds the reply; the chat transcript was NOT updated",
                (thread_id or "")[:12],
            )
            return False
        from kazma_ui.turn_document import parts_from_stream

        # The visible row is always ``text``. Distinct streamed notes that
        # lost the resolve (a short final hop) become ``reasoning``.
        parts = parts_from_stream(
            streamed=streamed_text,
            final=text,
            activity=activity,
        )
        # The chat-store write (the session's lock, then Postgres): off the
        # loop, which every other stream is waiting on.
        return await asyncio.to_thread(
            persist_reply,
            session_id,
            turn_id,
            text,
            interrupted=bool(interrupted),
            thread_id=thread_id,
            activity=activity,
            parts=parts,
            streamed_text=streamed_text,
        )
    except Exception:
        logger.warning(
            "[turn] close_turn FAILED thread=%s session=%s",
            (thread_id or "")[:12],
            (session_id or "")[:12],
            exc_info=True,
        )
        return False


async def invoke_turn(
    graph: Any,
    input_state: Any,
    config: dict[str, Any],
    *,
    session_id: str = "",
    thread_id: str = "",
    turn_id: str = "",
    streamed_text: str = "",
    activity: list[dict[str, Any]] | None = None,
    persist: bool = True,
    register: bool = True,
    budget: bool = True,
) -> Any:
    """``graph.ainvoke`` plus mandatory closer. The only UI/gateway invoke.

    ``persist=False`` is for ``/compact``, which rewrites history itself
    rather than producing a chat reply.

    The run is one segment of a turn -- an approval's resume, a hard steer,
    an auto-deny, on the web and in the chat apps alike -- and has the turn's
    wall-clock budget (``turn_budget.resolve_turn_budget``, the one rule
    every surface asks). Cut by it, this returns the state ending with the
    honest reply (``timed_out_reply`` reads it). ``budget=False`` is for
    ``/compact`` only (maintenance, not a turn).
    """
    thread_id = _thread_id_of(config, thread_id)
    if not session_id:
        session_id = await asyncio.to_thread(resolve_session_id, thread_id)
    if not turn_id and persist:
        try:
            from kazma_ui.reply_sink import resolve_reply_turn

            turn_id = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id)
        except Exception:
            turn_id = ""

    task = None
    if register and thread_id:
        try:
            from kazma_ui.active_turns import register_turn

            task = asyncio.current_task()
            register_turn(thread_id, task)
        except Exception:
            task = None

    try:
        from kazma_core.agent.turn_budget import turn_segment_budget
        from kazma_core.agent.turn_workspace import turn_workspace

        async with turn_segment_budget(
            graph, config, thread_id=thread_id, input_state=input_state, enforce=budget,
        ) as segment:
            # A turn refused for its space's or person's share of turns runs
            # no graph (Spaces S4-04).
            if not segment.refused:
                from kazma_core.agent.task_driver import SurfaceProfile, drive_turn

                async with turn_workspace(graph, input_state, config) as prepared:
                    outcome = await drive_turn(
                        graph=graph,
                        thread_id=thread_id,
                        graph_input=prepared,
                        config=config,
                        surface=SurfaceProfile(name="web_invoke", streams=False),
                        enforce_budget=False,
                        wrap_workspace=False,
                    )
                    return outcome.raw if outcome.raw is not None else outcome.state
        # Only when the budget cut the run, or the turn was refused before
        # it started: the checkpoint ends with the honest reply, which
        # close_turn below projects.
        return segment.state
    finally:
        try:
            if persist:
                await close_turn(
                    graph,
                    config,
                    session_id=session_id,
                    thread_id=thread_id,
                    turn_id=turn_id,
                    streamed_text=streamed_text,
                    activity=activity,
                )
        except Exception:
            logger.warning(
                "[turn] invoke_turn closer failed thread=%s",
                (thread_id or "")[:12],
                exc_info=True,
            )
        if register and thread_id:
            try:
                from kazma_ui.active_turns import unregister_turn

                unregister_turn(thread_id, task)
            except Exception:
                pass


async def astream_events(
    graph: Any,
    input_state: Any,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    """Pass-through so live SSE still streams; invoke stays in this module.

    The live pump already persists via ``close_turn`` (detached callback).
    This wrapper exists so ``graph.astream_events`` is not a second
    untracked entry in UI code.

    The turn's wall-clock budget is its consumer's: the SSE pump reads this
    inside ``turn_segment_budget`` in the one task that iterates it (a
    timeout scope must not span a generator's yields to another task).
    ``tests/test_turn_budget.py`` holds every consumer to it.
    """
    kwargs.setdefault("version", "v2")
    from kazma_core.agent.task_driver import stream_graph
    from kazma_core.agent.turn_workspace import turn_workspace

    async with turn_workspace(graph, input_state, config) as prepared:
        async for ev in stream_graph(graph, prepared, config, enforce_budget=False, **kwargs):
            yield ev
