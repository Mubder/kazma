"""SSE Chat Router — Bridges LangGraph astream_events to the Alpine frontend.

Provides POST /api/chat/stream which:
  1. Receives a user message + optional session_id.
  2. Feeds it through the compiled Supervisor graph.
  3. Streams LangGraph events as SSE text/event-stream frames.

Event contract -- every frame is ``event: <name>`` and one ``data:`` JSON
object. The turn's frames are journaled first (``kazma_ui.delivery``), so
they carry an ``id:`` line, ``seq`` and ``turn_id``; a request with
``last_event_id`` instead of a message reattaches. When, and every field:
docs/docs/guide/api-and-extension-points.md, "SSE event contract"
(``tests/test_sse_event_contract.py`` holds this list, that table and the
code to one another).

  resumed            from, to, count, gap, running, session_id, thread_id
                     (first frame of a turn's stream; not journaled)
  token              content (a piece of the answer, appended)
  thinking           content, segment (a piece of the model's thinking text,
                     appended; only with agent.show_thinking on)
  task_plan          steps, waiting (the runtime task's plan; only while
                     agent.task_runtime.enabled is on)
  tool_call          tool_name, tool_call_id, inputs
  tool_result        tool_name, tool_call_id, result, state
  memory_explain     query, empty, detail, beliefs, episodes,
                     weekly_summaries, knowledge, summary
  turn_heartbeat     phase, current, detail, step, elapsed_s
  status_update      status ("synthesizing" + active_node, or "resync" + seq)
  status             content, status (joined a turn already running)
  context_compacted  detail, and counts
  approval_required  thread_id, interrupt_id, kind, tool, args, tools, items,
                     message, yolo_allowed, always_ask, approval_deadline,
                     asker, answered_by, answered_by_names (Spaces enforced),
                     view, gate_views (paused for approval; no done follows)
  hitl               state, interrupt_id, tool, thread_id, turn_id, actor,
                     view, gate_views (an approval decided)
  approval_timeout   thread_id, interrupt_id, tool, turn_id, message
  capacity           action, reply, long_active, yolo_active, plan_active
                     (/long, /plan, /yolo)
  error              content (the request or the turn failed), code
                     ("chat_deleted": the chat was deleted or moved)
  done               content, tokens, cost, cost_known, duration_ms, tokens_per_second,
                     interrupted, empty, model, turn_id, session_tokens, session_cost,
                     gate_views (tokens_per_second: null when no call reported
                     output tokens);
                     stopped_for_shutdown, notice (Kazma is restarting: the
                     turn did not end, content is empty)
  turn_complete      the same data, right after done
  snapshot           snapshot_id, iteration, model (Time Travel saved a step)
  user_message       content, turn_id, client_msg_id, session_id, ts, author,
                     author_name (another tab's turn; streams attached to the
                     thread. author is the account that wrote it; author_name
                     only on an install that enforces Spaces)
  thread_rewound     thread_id, session_id, snapshot_id, turn_index,
                     message_count (a Time Travel restore; tabs reload)
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime
from collections.abc import AsyncGenerator, Callable
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from kazma_core.exceptions import sanitize_error

from kazma_ui import reply_sink as _reply_sink
from kazma_ui.rate_limit import rate_limit
from kazma_ui.session_manager import ChatDeleted
from kazma_ui.thread_ownership import refused_chat, resolve_caller_thread
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

logger = logging.getLogger(__name__)


def _not_this_spaces_chat(session_id: str) -> bool:
    """True when a chat id the bound space's store does not hold must be left
    alone: the request runs in a space other than the owner's (so the id may
    be another space's chat), or the id is a thread of another space.
    Blocking: the thread record store."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID
    from kazma_core.spaces.threads import thread_refusal
    from kazma_core.tenant_context import get_current_tenant_id

    if (get_current_tenant_id() or OWNER_SPACE_ID) != OWNER_SPACE_ID:
        return True
    return thread_refusal(session_id) is not None


def _no_chat_yet(session: Any) -> bool:
    """Whether *session* is an empty web shell the page bound for an id it
    opened (no message, no title, not pinned), on an install that enforces
    Spaces: no chat yet. Before Spaces the read answers an empty list, as it
    always has."""
    from kazma_core.spaces.scope import spaces_enforced
    from kazma_ui.session_manager import SessionManager

    return spaces_enforced() and SessionManager._is_empty_web_shell(session)


def chat_gone_text() -> str:
    """What a message to a chat that was deleted (or moved to another space)
    is answered, in the page's language."""
    from kazma_ui.i18n import current_language, t

    return t("chat.chat_gone", current_language())


def _chat_gone_response() -> StreamingResponse:
    """The stream's answer to a message for a deleted chat: nothing was saved
    or run, and the page offers the words again in a new chat (its ``code``)."""
    return StreamingResponse(
        iter([_sse_frame("error", {"content": chat_gone_text(), "code": "chat_deleted"})]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _chat_deleted_answer() -> JSONResponse:
    """The answer to a change of a whole chat that was deleted (or moved):
    its code, and the line the page shows."""
    from kazma_ui.i18n import current_language, t

    return JSONResponse({"status": "error", "error": "chat_deleted",
                         "message": t("chat.chat_was_deleted", current_language())}, status_code=404)


def _not_run_frame(session_id: str, thread_id: str, prepared_at: int) -> str | None:
    """What a turn is answered that is not started: its chat was deleted (or
    moved to another space), or restored, while the turn was prepared from
    the state of rewind generation *prepared_at*. None: it runs. Asked under
    the thread's lock; memory only."""
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.thread_locks import rewind_generation

    if get_session_manager().chat_deleted(session_id, thread_id):
        logger.info("[SSE] thread=%s was deleted while this turn was prepared; not run", thread_id[:12])
        return _sse_frame("error", {"content": chat_gone_text(), "code": "chat_deleted"})
    if rewind_generation(thread_id) == prepared_at:
        return None
    from kazma_ui.i18n import current_language, t

    logger.info("[SSE] thread=%s was restored while this turn was prepared; not run", thread_id[:12])
    return _sse_frame("error", {"content": t("replay.turn_after_restore", current_language())})


async def _card_waits_on_someone_else(thread_id: str, graph: Any) -> str | None:
    """The name of the member *thread_id*'s pending card waits on, when that
    is not the person sending now (``hitl_answerers.waiting_for_someone_else``),
    else None. Reads nothing while the install does not enforce Spaces."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return None
    from kazma_core.safety.commitment.resume import pending_interrupt

    from kazma_ui.hitl_answerers import waiting_for_someone_else

    if graph is None:
        return None
    card, interrupt_id = await pending_interrupt(
        graph, {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    if card is None:
        return None
    return await asyncio.to_thread(waiting_for_someone_else, thread_id, card, interrupt_id)


#: The line refusing an action on another member's turn (Spaces S2-05
#: second review): ``(action, code) -> (English, Arabic)``; ``{name}`` is the
#: person the turn or chat is.
def _turn_line(user_text: str, action: str, code: str, name: str) -> str:
    """A turn refusal's line (``hitl_answerers.turn_lines``, the chat apps'
    wording too): in the language of the person's own words when there are
    some, else the page's."""
    from kazma_ui.hitl_answerers import turn_lines

    english, arabic = turn_lines(action, code, name)
    if user_text and not user_text.startswith("/"):
        from kazma_core.language_lock import in_their_language

        return in_their_language(user_text, english, arabic)
    from kazma_ui.i18n import current_language

    return arabic if current_language() == "ar" else english


async def _turn_control(thread_id: str, graph: Any, action: str, user_text: str = "",
                        *, active: bool | None = None) -> dict[str, str] | None:
    """The refusal of *action* on *thread_id*'s chat by the person sending
    now (``hitl_answerers.turn_control_refusal``): ``{"reason": code,
    "message": line}``, or None when they may. *active* (a turn runs or
    waits) is read here when not given: a running turn, or a card waiting.
    Who it is that cannot be read refuses (``identity_unavailable``). Reads
    nothing while the install does not enforce Spaces."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or not thread_id:
        return None
    import sqlite3

    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_ui.hitl_answerers import turn_control_refusal

    if active is None:
        active = is_turn_running(thread_id)
        if not active and action != "message" and graph is not None:
            from kazma_core.safety.commitment.resume import pending_interrupt

            card, _ = await pending_interrupt(graph, {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
            active = card is not None
    try:
        refusal = await asyncio.to_thread(turn_control_refusal, thread_id, action, active=bool(active))
    except (sqlite3.Error, OSError, IdentityUnavailable):
        logger.warning("[SSE] whose turn thread=%s is cannot be read; %s refused",
                       thread_id[:12], action, exc_info=True)
        refusal = ("identity_unavailable", "")
    if refusal is None:
        return None
    code, name = refusal
    logger.info("[SSE] %s on thread=%s refused: %s", action, thread_id[:12], code)
    return {"reason": code, "message": _turn_line(user_text, action, code, name)}


def _whole_chat_answer(refused: dict[str, str]) -> JSONResponse:
    """The answer to a refused change of a whole chat: 403 with its code and
    line, or 503 with ``Retry-After`` when who it is cannot be read."""
    if refused["reason"] == "identity_unavailable":
        return JSONResponse({"status": "error", "error": refused["reason"], "message": refused["message"]},
                            status_code=503, headers={"Retry-After": "5"})
    return JSONResponse({"status": "error", "error": refused["reason"], "message": refused["message"]},
                        status_code=403)


def _whole_chat_refusal_sync(session_id: str) -> JSONResponse | None:
    """The refusal of a change to a whole chat -- rename, archive, pin -- by
    the person sending now, once Spaces is enforced: the rule ``/reset``,
    ``/replay clear``, restore and fork ask (``turn_control_refusal``,
    action ``reset``: the chat's opener or an owner of the space; the review
    of 3da533662). None when they may, when the bound space's store holds no
    such chat (the route answers it as before) or before Spaces. Blocking:
    the chat store, the thread record, the identity store."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return None
    import sqlite3

    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_ui.hitl_answerers import turn_control_refusal
    from kazma_ui.session_manager import get_session_manager

    session = get_session_manager().get(session_id)
    if session is None:
        return None
    thread_id = str(getattr(session, "thread_id", "") or session_id)
    try:
        refusal = turn_control_refusal(thread_id, "reset", active=False)
    except (sqlite3.Error, OSError, IdentityUnavailable):
        logger.warning("[chat] whose chat %s is cannot be read; the change was refused",
                       thread_id[:12], exc_info=True)
        refusal = ("identity_unavailable", "")
    if refusal is None:
        return None
    code, name = refusal
    logger.info("[chat] a change to chat %s was refused: %s", thread_id[:12], code)
    return _whole_chat_answer({"reason": code, "message": _turn_line("", "reset", code, name)})


async def _steer_chat_task(thread_id: str, text: str, action: str) -> bool | dict[str, Any]:
    """``task_ledger.steer_running_task`` for the person sending now: True
    when the chat's running task took *text*, False when there is none to
    take it, or the refusal (``{"ok": False, "reason", "message"}``) when
    the chat's task, running or waiting, is another person's -- whether or
    not a turn runs in this process (2026-12). *action* (``message`` or
    ``steer``) chooses the line."""
    from kazma_core.agent.task_ledger import SteerNotTaken, TaskOfAnotherPerson, steer_running_task
    from kazma_ui.hitl_answerers import task_refusal

    try:
        return await asyncio.to_thread(steer_running_task, thread_id, text, explicit=action == "steer")
    except SteerNotTaken:
        return {"ok": False, "reason": "no_active_task"}
    except TaskOfAnotherPerson as other:
        code, name = await asyncio.to_thread(task_refusal, other.asker, action)
        logger.info("[SSE] %s on thread=%s refused: the task is another person's", action, thread_id[:12])
        return {"ok": False, "reason": code, "message": _turn_line(text, action, code, name)}


async def _hard_steer_whose(thread_id: str, text: str = "") -> Any:
    """Whose turn a steer goes into (``hitl_answerers.whose_turn``; a hard
    steer's resume binds it), or the route's refusal (a dict with its line)
    when the caller is not the turn's asker or who it is cannot be read.
    Asked before the steer is saved, soft or hard, running or paused (the
    S2-05 second review: a soft steer had no check, and the steer's own row
    made the turn the steerer's). None while the install does not enforce
    Spaces."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return None
    refused = await _turn_control(thread_id, None, "steer", text, active=True)
    if refused is not None:
        return {"ok": False, **refused}
    import sqlite3

    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_ui.hitl_answerers import whose_turn

    try:
        return await asyncio.to_thread(whose_turn, thread_id)
    except (sqlite3.Error, OSError, IdentityUnavailable):
        logger.warning("[SSE] whose turn thread=%s is cannot be read; steer refused",
                       thread_id[:12], exc_info=True)
        return {"ok": False, "reason": "identity_unavailable",
                "message": _turn_line(text, "steer", "identity_unavailable", "")}


def _waiting_text(user_text: str, name: str) -> str:
    """The refusal of a new message while a card waits on *name*."""
    from kazma_core.language_lock import in_their_language

    return in_their_language(
        user_text,
        f"This chat is waiting for {name if name != '?' else 'another member'} to answer an "
        "approval, so your message was not sent. Send it after they answer.",
        f"هذه المحادثة بانتظار أن يجيب {name if name != '?' else 'عضو آخر'} على طلب موافقة، "
        "فلم تُرسل رسالتك. أرسلها بعد أن يجيب.",
    )


def _author_of_row(row: dict[str, Any]) -> dict[str, str]:
    """What a ``user_message`` frame says about who wrote *row*: the account
    (``author``) and, on an install that enforces Spaces, its name
    (``author_name``). The page shows the name unless the author is the
    person looking. Reads the identity store only when Spaces is enforced."""
    author = str(row.get("author") or "")
    if not author:
        return {}
    from kazma_ui.space_binding import other_authors

    out = {"author": author}
    name = other_authors([author], None).get(author)
    if name:
        out["author_name"] = name
    return out

#: The IDE chat's open-file context is a file name and a language; anything
#: longer than this is not what the IDE sends, and is cut.
_IDE_CONTEXT_MAX_CHARS = 2000

# Layers extracted from this module when it was split (audit O5).
from kazma_core.runtime.live_llm import key_is_usable as _key_is_usable

from kazma_ui.sse_chat._helpers import (  # noqa: F401
    _convert_messages_to_dicts,
    _extract_hitl_payload,
    _is_cloud_url,
    _last_assistant_text,
    _message_text,
    _module_graph,
    _module_graph_holder,
    _module_store,
    _parse_sse_frame,
    _record_frame_activity,
    _user_facing_reply,
)
from kazma_ui.sse_chat._persistence import (  # noqa: F401
    _checkpoint_backfill_unanswered,
    _mutate_session,
    _persist_detached_reply,
    _persist_instant_turn,
    _snapshot_paused,
)
from kazma_ui.sse_chat._streaming import (  # noqa: F401
    _drive_graph_to_journal,
    _frame_from_journaled,
    _journal_fast_path,
    _sse_attach_stream,
    _stream_langgraph_events,
    is_thread_paused,
    mark_thread_paused,
    mark_thread_unpaused,
    stamp_hitl_part_state,
)

__all__ = ["create_sse_chat_router", "router"]

router = APIRouter(tags=["chat-sse"])


# ══════════════════════════════════════════════════════════════════════════
# Detached turn registry — keeps graph tasks alive across client disconnects
# ══════════════════════════════════════════════════════════════════════════
# Strong-reference map: thread_id → running graph pump task. Prevents CPython
# from garbage-collecting the task when the SSE generator is cancelled by a
# client disconnect (refresh / tab switch). The task runs to completion;
# the checkpointer + done_callback persist the result so the client finds
# it on reload.
#
# The registry is SHARED with the WebSocket transport (kazma_ui.active_turns)
# so a WS turn is visible to the SSE duplicate-turn guard and to the session
# status endpoint — otherwise a refresh could start a second concurrent
# graph run on the same thread/checkpointer.  ``_active_turns`` stays as a
# back-compat alias to the shared dict.
# Re-exported for backward compatibility: callers still do
# `from kazma_ui.sse_chat import ...` for names that moved into the
# submodules below, or that are now only used by them (audit O5).
from kazma_ui.active_turns import (  # noqa: F401
    DETACHED_TTL_S,
    active_turns,
    cancel_turn,
    get_active_turn,
    is_turn_running,
    mark_turn_orphaned,
    pump_is_stalled,
    reap_stale_turn,
    register_turn,
    unregister_turn,
)
from kazma_ui.delivery import get_turn_broker, is_replayable  # noqa: F401

_active_turns = active_turns  # type: ignore[name-defined]

# T1: strong references to detached-pump watchdog tasks so CPython never
# GCs one while its pump is still running.


# ══════════════════════════════════════════════════════════════════════════
# SSE frame helper (imported from shared utility)
# ══════════════════════════════════════════════════════════════════════════

from kazma_ui.sse_utils import sse_frame as _sse_frame

# Graph accessor for module-level helpers: populated by the router factory
# with its live ``_get_graph`` closure at creation time.
# _module_graph_holder now lives in _helpers (imported below).














# ══════════════════════════════════════════════════════════════════════════
# LangGraph event → SSE mapping
# ══════════════════════════════════════════════════════════════════════════




# ══════════════════════════════════════════════════════════════════════════
# Turn Delivery V2 — SSE cursor attach (replay + live reattach)
# ══════════════════════════════════════════════════════════════════════════

#: Idle tick budget for the attach stream: ~10s per tick, 30 ticks ≈ 5 min
#: of TOTAL silence (no events AND no running turn) before closing.

#: Journal frame types that terminate an attached stream.








# ══════════════════════════════════════════════════════════════════════════
# A chat id from the page
# ══════════════════════════════════════════════════════════════════════════

#: The longest chat id a route takes from the page: the ids Kazma and the
#: page mint are far shorter.
_MAX_CHAT_ID = 200


def _chat_id_malformed(value: str) -> bool:
    """Whether *value* cannot be a chat id at all. One answer for the
    routes that take a chat id from the page (the bind, the capacity bar)."""
    return len(value) > _MAX_CHAT_ID


def _bound_to_no_space() -> bool:
    """Whether this request is bound to no space on an install that
    enforces Spaces, where work with no space reads nothing. ContextVars
    only: no I/O."""
    from kazma_core.spaces.scope import NoSpaceBound, require_space_id

    try:
        require_space_id()
    except NoSpaceBound:
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════
# POST /api/chat/stream
# ══════════════════════════════════════════════════════════════════════════




def create_sse_chat_router(
    graph: Any = None,
    graph_holder: dict[str, Any] | None = None,  # preferred: mutable holder updated after startup recompile with checkpointer + HITL
    graph_getter: Callable[[], Any] | None = None,  # dynamic provider for live checkpointed graph
    checkpointer: Any = None,  # deprecated, kept for API compatibility
    system_prompt: str = "",
    cost_breaker: Any = None,
    authority: Any = None,
    tracer: Any = None,
    provider_profile: dict[str, Any] | None = None,
    llm_provider: Any = None,
    llm_provider_getter: Callable[[], Any] | None = None,
    agent_getter: Callable[[], Any] | None = None,
    registry: Any = None,
) -> APIRouter:
    """Create the SSE chat router wired to the compiled Supervisor graph.

    This factory receives all dependencies at construction time so the
    endpoint itself is a thin, testable coroutine.

    Args:
        graph: Compiled LangGraph app (from build_supervisor_graph).
        checkpointer: AsyncSqliteSaver for thread_id persistence.
        system_prompt: System prompt to prepend on first message.
        cost_breaker: CostCircuitBreaker instance.
        authority: ContextAuthority for 80% compaction.
        tracer: KazmaTracer for observability.
        provider_profile: Active provider config dict with keys:
            - provider: str ("ollama", "lm-studio", "custom", "openai")
            - base_url: str (normalized)
            - model: str (normalized)
            - api_key: str (real or dummy)
        llm_provider: LLMProvider instance snapshot (prefer *llm_provider_getter*).
        llm_provider_getter: Live LLM resolver (``lambda: agent.llm``) so model
            switches never reconfigure an orphaned mount-time client.
        agent_getter: Optional ``lambda: agent`` for model-switch rebind.

    Returns:
        APIRouter with POST /api/chat/stream registered.
    """
    from kazma_ui.session_manager import get_session_manager

    # Shared, process-wide session store (same instance used by chat.py).
    # A session created via the SSE transport is therefore visible to the
    # WebSocket session-list / message-history endpoints and vice versa.
    # See VAL-UX-007 for the contract this satisfies.
    def _get_store():
        return get_session_manager()

    def _get_graph() -> Any:
        """Resolve current graph from mutable holder, dynamic getter, or fallback.
        Ensures /api/chat/stream uses the live, checkpointed, HITL-wired graph.
        """
        if graph_getter:
            try:
                g = graph_getter()
                if g:
                    return g
            except Exception as exc:
                logger.debug("[SSE] graph_getter failed: %s", exc)
        if graph_holder and graph_holder.get("graph"):
            return graph_holder.get("graph")
        return graph

    # Module-level helpers (detached persist / unanswered backfill) share
    # this live resolver (live incident 2026-08-21).
    _module_graph_holder["getter"] = _get_graph

    def _get_llm() -> Any:
        """Resolve the live LLM client (never a stale mount-time snapshot)."""
        if llm_provider_getter is not None:
            try:
                live = llm_provider_getter()
                if live is not None:
                    return live
            except Exception as exc:
                logger.debug("[SSE] llm_provider_getter failed: %s", exc)
        return llm_provider

    def _get_agent() -> Any:
        if agent_getter is not None:
            try:
                return agent_getter()
            except Exception as exc:
                logger.debug("[SSE] agent_getter failed: %s", exc)
        return None

    r = APIRouter(tags=["chat-sse"])

    def _resolve_session(session_id: str, *, durable: bool = True) -> tuple[Any, str]:
        """Return (ChatSession, thread_id) for ``session_id``.

        Creates the ChatSession in the shared store on first use so the
        WebSocket transport can see it immediately.

        Cross-platform continuity: platform sessions use ids like
        ``gw-telegram-…``. Those ids **are** the LangGraph thread_id, so
        Web and Telegram share one checkpointer season.
        """
        store = _get_store()
        session = store.get(session_id)
        if session is None:
            # Only the gateway mirror may introduce a gateway checkpoint.
            # Other tenants may use the same browser session id, but must
            # receive a fresh global graph/journal id, never another tenant's.
            if session_id.startswith("gw-"):
                raise PermissionError("Session unavailable")
        # One id everywhere: Web session_id == LangGraph thread_id, same as
        # gw-* platform seasons. Existing rows keep a previously stored
        # thread_id so we never orphan a checkpointer chain.
        if session is None or not session.thread_id:
            if session_id.startswith("gw-"):
                raise PermissionError("Session unavailable")
            from kazma_core.spaces.threads import new_web_thread_id

            session = store.get_or_create(session_id, durable=durable,
                                          thread_id=new_web_thread_id(session_id))
        if not store.thread_is_exclusive(session.thread_id):
            raise PermissionError("Session unavailable")
        return session, session.thread_id

    @r.post("/api/chat/sessions", dependencies=[Depends(rate_limit("chat-bind", 60))])
    async def bind_chat_session(request: Request) -> JSONResponse:
        """Register an empty browser shell before its telemetry subscription."""
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()
        try:
            sid = body.get("session_id") if isinstance(body, dict) else None
            if not isinstance(sid, str) or not sid.strip() or _chat_id_malformed(sid):
                return JSONResponse({"error": "Invalid session id"}, status_code=400)
            session, thread_id = await asyncio.to_thread(_resolve_session, sid, durable=False)
            return JSONResponse({"session_id": session.session_id, "thread_id": thread_id})
        except (PermissionError, ChatDeleted):
            return JSONResponse({"error": "Session unavailable"}, status_code=404)
        except Exception as exc:
            from kazma_core.errors import safe_error

            return JSONResponse({"error": safe_error(exc)}, status_code=503)

    # ── Provider profile management ───────────────────────────────

    # Mutable provider profile (can be switched at runtime)
    _active_profile: dict[str, Any] = provider_profile or {}

    @r.post("/api/chat/stream", dependencies=[Depends(rate_limit("chat", 30))])
    async def chat_stream(request: Request) -> StreamingResponse:
        """Stream a chat turn as Server-Sent Events.

        Request body (JSON):
            message: str       — user input (required)
            session_id: str    — session ID (optional, auto-generated)

        Returns:
            StreamingResponse with Content-Type text/event-stream.
        """
        # ── Parse request ──────────────────────────────────────────
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()

        user_message = (body.get("message") or "").strip()
        # Application-level prompt cap: uvicorn/ws frame limits bound the
        # transport, but an authenticated client could still hand a giant
        # body to the graph (memory pressure, checkpoint bloat). 512 KB is
        # far beyond any sane prompt and matches the WS side.
        if len(user_message) > 512_000:
            return StreamingResponse(
                iter([
                    _sse_frame("error", {
                        "content": "Message too large (over 512,000 characters). Split it into parts.",
                    })
                ]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        # The sending tab's id for this send, echoed on the user_message
        # frame so that tab can tell its own words from another tab's.
        # Opaque to the server; bounded so it cannot carry anything.
        _client_msg_id = str(body.get("client_msg_id") or "")[:64]
        # Optional attachments uploaded via /api/chat/upload. The upload ID,
        # not a client filesystem path, is the server-side byte reference.
        raw_attachments = body.get("attachments") or []
        # A text file the page read in the browser: its text reaches the
        # model inside a data fence and the chat keeps only its name -- never
        # the user's words (kazma_core/agent/attached_text.py).
        from kazma_core.agent.attached_text import AttachedText, attached_text_from, display_text, model_text

        _text_att: AttachedText | None = attached_text_from(body.get("text_attachment"))
        # Turn Delivery V2: a reconnecting client presents its cursor
        # (``last_event_id``, SSE-spec name; ``last_seq`` accepted as alias).
        # A request carrying one is an ATTACH, not a new prompt — it must
        # pass the empty-message gate and never start a second graph run.
        _attach_seq: int | None = None
        _attach_raw = body.get("last_event_id", body.get("last_seq"))
        if _attach_raw is not None:
            try:
                _attach_seq = int(_attach_raw)
            except Exception:
                _attach_seq = None
        if not user_message and not raw_attachments and _text_att is None and _attach_seq is None:
            return StreamingResponse(
                iter([_sse_frame("error", {"content": "Empty message"})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        session_id = body.get("session_id") or str(uuid.uuid4())
        try:
            session, thread_id = await asyncio.to_thread(_resolve_session, session_id)
        except PermissionError:
            return JSONResponse({"error": "Session unavailable"}, status_code=404)
        except ChatDeleted:
            return _chat_gone_response()
        workspace_id = str(body.get("workspace_id") or "").strip()
        _ws_token = None
        _model_token = None
        # This chat's thinking level for this turn (the effort menu, UI note
        # 3): wins over the install's ``agent.chat_reasoning`` for the turn.
        from kazma_core.agent.chat_reasoning import pin_chat_reasoning

        _reasoning_token = pin_chat_reasoning(body.get("reasoning"))
        if workspace_id:
            try:
                from kazma_core.ide.workspace_scope import pin_workspace

                _ws_token = pin_workspace(workspace_id)
            except Exception:
                logger.debug("[SSE] workspace pin skipped", exc_info=True)

        # ── Optional IDE context (the IDE chat box) ──────────────────
        # The IDE sends the file the user has open. That is context for the
        # model, not the user's words: it reaches the model as this turn's
        # note beside the environment block (below), and the question stays
        # what the user typed -- the chat store, memory, the chat's title,
        # the language lock and every other tab read that. Prepended to the
        # message (until 2026-09-29), memory kept "The user has this file
        # open in the IDE: ..." as the question. Fenced: the field is free
        # text from the client.
        ide_context = str(body.get("context") or "").strip()[:_IDE_CONTEXT_MAX_CHARS]

        # ── Resolve session and thread_id (shared store) ───────────

        # ── Turn Delivery V2: cursor attach (replay + live reattach) ──
        # Serves the missed window of a RUNNING turn (pump survives client
        # disconnects) or replays a finished one — without touching the
        # checkpointer. This is SSE parity with the WS live-socket rebind.
        if _attach_seq is not None:
            return StreamingResponse(
                # A reconnect: what it missed is history; the registry
                # confirms any pending approval in it.
                _sse_attach_stream(
                    thread_id, session_id, _attach_seq, replay_is_history=True,
                ),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",  # nginx passthrough
                    "Connection": "keep-alive",
                },
            )

        try:
            from kazma_core.sessions.directory import stamp_last_platform

            await asyncio.to_thread(stamp_last_platform, thread_id, "web")
        except Exception:
            pass

        # ── Intercept YOLO command ─────────────────────────────────
        raw_msg = (body.get("message") or "").strip()
        from kazma_ui.i18n import current_language
        from kazma_ui.sse_chat._command_discovery import discovery_reply

        # A command of a feature that is off for the person refuses at once
        # (Spaces S2-11): only where Spaces is enforced and a person is bound.
        from kazma_core.spaces.scope import bound_asker, spaces_enforced

        if raw_msg.startswith("/") and spaces_enforced() and bound_asker():
            from kazma_core.spaces.features import command_refusal

            _refused = await asyncio.to_thread(command_refusal, raw_msg, current_language())
            if _refused:
                _refused = "⛔ " + _refused
                await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _refused)

                async def _refused_gen() -> AsyncGenerator[str, None]:
                    yield await _journal_fast_path(thread_id, "token", {"content": _refused, "capacity": True})
                    yield await _journal_fast_path(thread_id, "done", {"content": _refused, "tokens": 0, "cost": 0.0, "duration_ms": 0, "capacity": True})

                return StreamingResponse(_refused_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        _discovery = discovery_reply(raw_msg, current_language())
        if _discovery is not None:
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _discovery)

            async def _discovery_gen() -> AsyncGenerator[str, None]:
                yield await _journal_fast_path(thread_id, "token", {"content": _discovery, "capacity": True})
                yield await _journal_fast_path(thread_id, "done", {"content": _discovery, "tokens": 0, "cost": 0.0, "duration_ms": 0, "capacity": True})

            return StreamingResponse(_discovery_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        try:
            from kazma_core.agent.slash_turns import rewrite_work_slash

            _rw = rewrite_work_slash(raw_msg)
            if _rw:
                raw_msg = _rw
                user_message = _rw
        except Exception:
            logger.debug("[SSE] slash rewrite skipped", exc_info=True)
        # Bare /research with no topic — usage only. Work slashes fall through
        # to the supervisor (same brain as Telegram / TUI).
        if raw_msg.lower().startswith("/research"):
            _usage = (
                "Usage: `/research deep <topic>` — runs through "
                "the same agent as chat (tools + HITL)."
            )
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _usage)

            async def _research_gen() -> AsyncGenerator[str, None]:
                # Persisted as an instant turn: never replayed on reconnect
                # ("capacity"), and the done frame carries the text -- the
                # client closes a turn from it (without, the header said
                # "thinking" until the reconciler's next read).
                yield await _journal_fast_path(thread_id, "token", {"content": _usage, "capacity": True})
                yield await _journal_fast_path(thread_id, "done", {"content": _usage, "tokens": 0, "cost": 0.0, "duration_ms": 0, "capacity": True})

            return StreamingResponse(
                _research_gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # /replay and /fork: this chat's saved steps and the Time Travel
        # link, without the model (it used to search the codebase for what
        # "replay" means, 2026-09-28).
        from kazma_ui.sse_chat._time_travel import is_time_travel_command, time_travel_reply

        if is_time_travel_command(raw_msg):
            import sqlite3

            from kazma_core.time_travel import SnapshotStoreError
            from kazma_ui.i18n import current_language
            from kazma_ui.i18n import t as _t_tt

            _recorder = getattr(_get_agent(), "_snapshot_recorder", None)
            _tt_lang = current_language()
            try:
                _tt = await asyncio.to_thread(time_travel_reply, raw_msg, thread_id, _recorder, _tt_lang)
            except (SnapshotStoreError, sqlite3.Error, OSError, ValueError) as exc:
                logger.warning("[SSE] time-travel command could not read snapshots: %s", exc)
                _tt = _t_tt("replay.chat_store_unreadable", _tt_lang)
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _tt)

            async def _time_travel_gen() -> AsyncGenerator[str, None]:
                # As /research above: not replayed, and done carries the text.
                yield await _journal_fast_path(thread_id, "token", {"content": _tt, "capacity": True})
                yield await _journal_fast_path(thread_id, "done", {"content": _tt, "tokens": 0, "cost": 0.0, "duration_ms": 0, "capacity": True})

            return StreamingResponse(
                _time_travel_gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # /runs: the run supervisor's view, without the model (as /replay).
        from kazma_ui.sse_chat._runs import is_runs_command, runs_reply

        if is_runs_command(raw_msg):
            from kazma_ui.i18n import current_language

            try:
                _rr = await runs_reply(raw_msg, current_language())
            except (OSError, RuntimeError) as exc:
                logger.warning("[SSE] /runs could not read running work: %s", exc)
                from kazma_ui.i18n import t as _t_runs

                _rr = _t_runs("runs.chat_unreadable", current_language())
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _rr)

            async def _runs_gen() -> AsyncGenerator[str, None]:
                yield await _journal_fast_path(thread_id, "token", {"content": _rr, "capacity": True})
                yield await _journal_fast_path(thread_id, "done", {"content": _rr, "tokens": 0, "cost": 0.0,
                                                                   "duration_ms": 0, "capacity": True})

            return StreamingResponse(
                _runs_gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        from kazma_ui.sse_chat._capacity import intercept_capacity_fast_path

        # /long, /plan and /yolo write the chat's settings and its instant
        # row: off the loop (audit 2026-10-26 AUD-111).
        _cap_resp, _cap_rewrite = await asyncio.to_thread(
            intercept_capacity_fast_path,
            session=session,
            thread_id=thread_id,
            session_id=session_id,
            raw_msg=raw_msg,
        )
        if _cap_resp is not None:
            return _cap_resp
        if _cap_rewrite:
            raw_msg = _cap_rewrite
            user_message = _cap_rewrite

        # ── /reset and /compact in a shared chat (Spaces S2-05 second
        # review): only the chat's opener or an owner of the space, and never
        # while another member's turn runs or waits; anyone else is told why.
        if raw_msg.lower() in ("/reset", "/compact"):
            _clear_refused = await _turn_control(thread_id, _get_graph(), "reset", raw_msg)
            if _clear_refused is not None:
                return StreamingResponse(
                    iter([_sse_frame("error", {"content": _clear_refused["message"]})]),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

        # ── Intercept RESET command ────────────────────────────────
        if raw_msg.lower() == "/reset":
            live_graph = _get_graph()
            # What the chat had running or waiting ends before its state goes
            # (chat_runs_end): a turn waiting on an approval would otherwise
            # stay open with nothing running it.
            from kazma_ui.chat_runs_end import end_chat_runs

            await end_chat_runs(thread_id, reason="chat_cleared", title=str(getattr(session, "title", "") or ""))
            if live_graph and hasattr(live_graph, "checkpointer") and live_graph.checkpointer:
                try:
                    # The thread's checkpoint-mutation lock (TT-04).
                    from kazma_ui.thread_locks import thread_mutation

                    async with thread_mutation(thread_id):
                        await live_graph.checkpointer.adelete_thread(thread_id)
                except Exception as exc:
                    logger.debug("[SSE] failed to delete thread checkpoints on /reset: %s", exc)
            
            def _clear(sess: Any) -> None:
                sess.messages = []
                sess.title = ""

            # AUD-052: under the session's transaction, never a put of the
            # copy read before the checkpoint delete's await.
            try:
                await asyncio.to_thread(_mutate_session, session.session_id, _clear, session)
            except Exception:
                logger.exception("[SSE] failed to persist /reset")

            confirmation = "🔄 Conversation cleared. Starting fresh."

            async def _reset_generator() -> AsyncGenerator[str, None]:
                yield _sse_frame("token", {"content": confirmation})
                yield _sse_frame("done", {
                    "content": confirmation,
                    "tokens": 0,
                    "cost": 0.0,
                    "duration_ms": 0,
                })

            return StreamingResponse(
                _reset_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # ── Intercept COMPACT command ──────────────────────────────
        if raw_msg.lower() == "/compact":
            live_graph = _get_graph()
            if live_graph:
                try:
                    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
                    state_obj = await live_graph.aget_state(config)
                    if state_obj and state_obj.values:
                        current_values = dict(state_obj.values)
                        current_values["needs_compaction"] = True
                        
                        from kazma_ui.turn_runtime import invoke_turn as _invoke_compact

                        # Of the state only: the chat's row keeps what was
                        # said. It used to be replaced by the model's own
                        # messages -- the base prompt, "About me", recalled
                        # memory -- without its authors, times and parts.
                        await _invoke_compact(
                            live_graph,
                            current_values,
                            config,
                            session_id=getattr(session, "session_id", "") or "",
                            thread_id=thread_id,
                            persist=False,
                            budget=False,
                        )
                        confirmation = "🗜️ Context compaction completed successfully! Your conversation history has been summarized and compressed."
                    else:
                        confirmation = "🗜️ No conversation history found to compact yet."
                except Exception as exc:
                    logger.error("[SSE] failed to compact context: %s", exc)
                    confirmation = "⚠️ Failed to compact context. (Compaction error)"
            else:
                confirmation = "⚠️ Live graph not loaded."

            # Stored, not only streamed: the page reloads into a chat that
            # says it was compacted.
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, confirmation)

            async def _compact_generator() -> AsyncGenerator[str, None]:
                yield _sse_frame("token", {"content": confirmation})
                yield _sse_frame("done", {
                    "content": confirmation,
                    "tokens": 0,
                    "cost": 0.0,
                    "duration_ms": 0,
                })

            return StreamingResponse(
                _compact_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # Work /swarm and /research are rewritten above and fall through
        # to the supervisor. Bare `/swarm` is usage only.
        if raw_msg.lower().strip() in ("/swarm", "/swarm help"):
            _swarm_usage = (
                "🐝 `/swarm <task>` goes through the same agent as chat "
                "(tools + HITL). Example: `/swarm analyze competitor pricing`\n"
                "`/swarm status` and `/swarm list` still answer instantly."
            )
            await asyncio.to_thread(_persist_instant_turn, session, thread_id, raw_msg, _swarm_usage)

            async def _swarm_usage_gen() -> AsyncGenerator[str, None]:
                yield _sse_frame("token", {"content": _swarm_usage})
                yield _sse_frame("done", {"content": _swarm_usage, "tokens": 0, "cost": 0.0, "duration_ms": 0})

            return StreamingResponse(
                _swarm_usage_gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # ── Per-turn model pin (does NOT mutate the process-wide registry)
        # A client that names no model continues with the model the chat's
        # last turn RAN with (``run_model``), never the one that answered it
        # (``model``, FA-210): after a failover that is the backup, and the
        # name a provider gives its answer need not be one Kazma can call.
        # ``model`` alone on a row stored before the two were told apart.
        requested_model = (body.get("model") or "").strip()
        if not requested_model:
            try:
                for _m in reversed(session.messages or []):
                    if not (isinstance(_m, dict) and _m.get("role") == "assistant"):
                        continue
                    requested_model = str(_m.get("run_model") or _m.get("model") or "").strip()
                    if requested_model:
                        break
            except Exception:
                pass
        # ── A person's models (Spaces S2-03): a model they name that is not
        # one they may use is refused before anything runs; one a stored turn
        # ran with gives way to their choice, and so does no model at all.
        # In memory when Spaces is not enforced or no person is bound.
        from kazma_core.spaces.scope import bound_asker as _bound_asker
        from kazma_core.spaces.scope import spaces_enforced as _spaces_enforced

        if _spaces_enforced() and _bound_asker():
            from kazma_core.spaces import person_models as _person_models

            _named_model = (body.get("model") or "").strip()
            if _named_model and await asyncio.to_thread(_person_models.refusal, _named_model):
                from kazma_ui.i18n import current_language
                from kazma_ui.i18n import t as _t_model

                return StreamingResponse(
                    iter([_sse_frame("error", {
                        "content": _t_model("chat.model_not_allowed", current_language(), model=_named_model),
                    })]),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )
            requested_model = (
                await asyncio.to_thread(_person_models.model_for_work, requested_model or None) or ""
            )
        if requested_model:
            try:
                from kazma_core.runtime.turn_model import pin_turn_model

                _model_token = pin_turn_model(requested_model)
                logger.info("SSE chat: turn-model pin=%s (not process-wide)", requested_model)
            except Exception as exc:
                logger.warning("SSE chat: turn-model pin failed: %s", exc)

        # ── A card waiting on another member (Spaces S2-05 review): a new
        # message would start a new turn and drop it, unanswered by the
        # person it asks. Refused, nothing saved; the same person's new
        # message goes on as before.
        _waiting_on = await _card_waits_on_someone_else(thread_id, _get_graph())
        if _waiting_on is not None:
            return StreamingResponse(
                iter([_sse_frame("error", {"content": _waiting_text(user_message, _waiting_on)})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # ── Another member's turn running (Spaces S2-05 second review): a
        # new message would cancel it (the supersede below). Refused, nothing
        # saved, with a line saying whom the chat is answering; the same
        # person's new message supersedes as before.
        _answering = await _turn_control(thread_id, _get_graph(), "message", user_message)
        if _answering is not None:
            return StreamingResponse(
                iter([_sse_frame("error", {"content": _answering["message"]})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # Live LLM for key validation (getter, not mount snapshot).
        #
        # Resolve through the model registry whether or not this turn pinned a
        # model. `get_client(None)` uses the active profile — the same source
        # Settings > Test reads — so the key it returns is the key the operator
        # saved. `_get_llm()` hands back the agent's provider, which can carry a
        # refreshed base_url with a stale (empty) api_key; the pre-stream check
        # below then reports "No API key configured for <correct url>" for a
        # provider whose key is sitting right there in the registry.
        #
        # This only bit turns that send no `model`, which is why it surfaced
        # after chat.js stopped echoing a stale localStorage pin every turn
        # (abe1099d): the model-pinned path was already correct, the bare path
        # never was.
        llm_provider = _get_llm()
        _mounted_key = (
            getattr(getattr(llm_provider, "config", None), "api_key", "") or ""
        )
        _mounted_url = (
            getattr(getattr(llm_provider, "config", None), "base_url", "") or ""
        )
        # Consult the registry when the turn pinned a model (it names the
        # provider), or when the mounted provider is one the check below would
        # reject anyway — an unusable key against a cloud URL.
        #
        # Both extra conditions are load-bearing. Nothing mounted means there is
        # no stale client to rescue, and reaching for the registry would impose
        # this machine's active profile on a caller that deliberately supplied
        # none. And "not-needed" is the correct, working key for a *local*
        # provider (Ollama, LM Studio) — treating that as broken and swapping in
        # the active cloud profile breaks local chat outright.
        # `key_is_usable` is the one definition of "safe to send to a cloud
        # endpoint" (runtime/live_llm). It catches what a hand-rolled
        # `in ("", "not-needed")` misses: a masked "***", a `vault://` pointer,
        # the string "None", and keys carrying a BOM or wrapping quotes. Two
        # definitions of usable, three lines apart, is how the last divergence
        # started.
        #
        # The URL test stays `_is_cloud_url`: it and `url_is_cloud` genuinely
        # disagree (scheme-less hosts, LiteLLM :4000, LM Studio :1234), and the
        # local-service port list here is the more careful one for this gate.
        _needs_registry = bool(requested_model) or (
            llm_provider is not None
            and not _key_is_usable(_mounted_key)
            and _is_cloud_url(_mounted_url)
        )
        if _needs_registry:
            try:
                from kazma_core.model_registry import get_model_registry

                # Off the loop: the registry reads its stores, and the
                # person's models (Spaces S2-03).
                _client = await asyncio.to_thread(get_model_registry().get_client, requested_model or None)
                if _client is not None:
                    llm_provider = _client
            except Exception as exc:
                logger.debug("[SSE] registry client resolve failed: %s", exc)

        # ── Pre-stream API key validation (Bug 4 fix) ───────────────
        # If the provider is a real cloud API but the API key is the
        # placeholder "not-needed" (meaning the user never configured a
        # real key), return an immediate, helpful error frame instead of
        # silently failing with a 401 deep in the graph.
        _cur_key = (
            getattr(llm_provider, "config", None) and getattr(llm_provider.config, "api_key", "")
        ) or _active_profile.get("api_key", "")
        _cur_url = (
            getattr(llm_provider, "config", None) and getattr(llm_provider.config, "base_url", "")
        ) or _active_profile.get("base_url", "")
        # Same one definition as the fallback trigger above. A masked "***" or
        # a `vault://` pointer reaching a cloud endpoint is a 401 with a worse
        # message than this one; refuse it here instead.
        if not _key_is_usable(_cur_key) and _is_cloud_url(_cur_url):
            _help_msg = (
                "⚠️ No API key configured for "
                f"{_cur_url}. "
                "Please go to Settings > Models, enter your API key, "
                "and click Save before chatting."
            )
            return StreamingResponse(
                iter([_sse_frame("error", {"content": _help_msg})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # ── Cost breaker gate ──────────────────────────────────────
        # Record the interaction FIRST — record_user_interaction() un-halts
        # a tripped breaker and refreshes the budget by design. With the gate
        # first, a tripped breaker rejected every message before the reset
        # could run — a permanent lockout until process restart (audit
        # 2026-08-26; same fix as the gateway handler).
        if cost_breaker:
            cost_breaker.record_user_interaction()
        if cost_breaker and cost_breaker.should_halt():
            return StreamingResponse(
                iter([_sse_frame("error", {"content": "Session budget exceeded. Please restart."})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # ── In-flight turn: a NEW user message supersedes; it does not wait.
        # Cursor attach (`last_event_id`) returned earlier so a refresh can
        # rejoin the running pump. A follow-up prompt is the user moving on —
        # the old "still being processed" reject locked the composer until
        # they pressed Stop. Cancel + await the old pump so two graphs never
        # interleave on the same checkpointer (same sequential rule as T2 reap).
        _detached_turn = get_active_turn(thread_id)
        if _detached_turn is not None and not _detached_turn.done():
            _stale = reap_stale_turn(thread_id)
            if _stale is not None and _stale is _detached_turn:
                logger.info(
                    "[SSE] Reaping stale detached turn for thread=%s",
                    thread_id[:12],
                )
                from kazma_core.bounded_cancel import cancel_and_wait

                await cancel_and_wait(_stale, what=f"stale turn of {thread_id[:12]}")
        from kazma_core.agent.task_ledger import steered_ack_text

        # Only the task's own person steers it, with or without a turn in
        # this process (2026-12): another member is told whose task it is,
        # nothing saved, and starts no turn that would answer or continue it.
        _steered = await _steer_chat_task(thread_id, user_message, "message")
        if isinstance(_steered, dict):
            return StreamingResponse(
                iter([_sse_frame("error", {"content": _steered["message"]})]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        if _steered:
            logger.info(
                "[SSE] Steered running task for thread=%s (mid-task user message)",
                thread_id[:12],
            )
            _steered_msg = steered_ack_text(user_message)

            import json as _json

            async def _steered_stream():
                yield f"data: {_json.dumps({'type': 'steered', 'message': _steered_msg}, ensure_ascii=False)}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'steered': True}, ensure_ascii=False)}\n\n"

            return StreamingResponse(_steered_stream(), media_type="text/event-stream")
        if is_turn_running(thread_id):
            logger.info(
                "[SSE] Superseding in-flight turn for thread=%s (new user message)",
                thread_id[:12],
            )
            _old = cancel_turn(thread_id)
            if _old is not None:
                from kazma_core.bounded_cancel import cancel_and_wait

                await cancel_and_wait(_old, what=f"superseded turn of {thread_id[:12]}", timeout=15.0)

        # ── Persist UI projection (display only) ───────────────────
        _ts = datetime.now(UTC).isoformat()
        # The turn's id: its stored row, its message in the graph and
        # its reply row all carry it, and so does every memory it leaves.
        from kazma_core.agent.turn_identity import new_turn_uid, stamp as _stamp_turn

        _turn_uid = new_turn_uid()
        _user_row = _reply_sink.authored(_stamp_turn({
            "role": "user", "content": display_text(user_message, _text_att) if _text_att else user_message,
            "ts": _ts,
        }, _turn_uid))
        # CRITICAL: persist immediately so restarts keep the sidebar transcript.
        # AUD-052: appended under the session's transaction, so a reply the
        # previous turn persisted meanwhile is not overwritten by this
        # request's copy (read before the supersede awaits above).
        try:
            _stored = await asyncio.to_thread(
                _mutate_session,
                session.session_id,
                lambda sess: sess.messages.append(_user_row),
                session,
            )
            if _stored is None:  # deleted while this message was on its way
                return _chat_gone_response()
            session = _stored
        except Exception:
            logger.exception("[SSE] failed to persist user message for session=%s", session_id)

        # ── LangGraph config with thread_id for checkpointing ──────
        try:
            from kazma_core.agent.long_task import resolve_turn_budgets

            _sse_recursion = int(
                (await asyncio.to_thread(resolve_turn_budgets, thread_id))["recursion_limit"]
            )
        except Exception:
            _sse_recursion = 100
        graph_config = {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": "",
            },
            "recursion_limit": _sse_recursion,
        }

        # ── Build agent messages from CHECKPOINTER (source of truth) ─
        # SessionManager is UI-only. Feeding text-only session history into
        # ainvoke was overwriting checkpoint tool chains (no add_messages
        # reducer) → post-HITL / multi-turn amnesia. Mirror the gateway path.
        system_msgs: list[dict[str, Any]] = []
        if system_prompt:
            system_msgs.append({"role": "system", "content": system_prompt})

        # The self-improvement lessons are the supervisor's, fenced, once per
        # turn (S1-10 review: this transport added a second copy).

        # The Knowledge Library block is the supervisor's, once per turn
        # (Knowledge audit KB-S08: this transport injected the same chunks a
        # second time).

        try:
            from kazma_core.ide.env_context import build_env_context

            # Async facade — offloads blocking git probes off the event loop.
            env_block = await build_env_context()
            if env_block:
                system_msgs.append({"role": "system", "content": env_block})
        except Exception:
            logger.debug("[sse_chat] per-turn env_context refresh skipped", exc_info=True)

        if ide_context:
            from kazma_core.safety.prompt_fence import format_untrusted_block

            system_msgs.append({
                "role": "system",
                "content": format_untrusted_block(ide_context, source="ide_context"),
            })

        try:
            from kazma_core.language_lock import language_lock_message

            lock = language_lock_message(user_message)
            if lock:
                system_msgs.append({"role": "system", "content": lock})
        except Exception:
            logger.debug("[sse_chat] language lock skipped", exc_info=True)

        from kazma_core.agent.hitl_supersede import cancel_pending_hitl
        from kazma_core.agent.turn_input import build_turn_messages

        current_graph = _get_graph()
        # If user sent a new message while HITL is waiting, auto-deny so
        # tool chains close cleanly (no silent supersede / amnesia).
        try:
            # A new stream is a new turn. Preserve the interrupt only when
            # a live unanswered gate is still pending (the client should
            # have steered). After /abort the gate is settled and the
            # leftover checkpoint interrupt must be denied so the prompt
            # is not swallowed as /steer.
            _hitl_now = "idle"
            try:
                from kazma_ui.hitl_status import hitl_thread_status as _hitl_status

                _hitl_now = await _hitl_status(thread_id, graph=current_graph)
            except Exception:
                _hitl_now = "idle"
            cancelled = await cancel_pending_hitl(
                current_graph,
                graph_config,
                reason="superseded by new user message",
                auto_deny=_hitl_now != "pending",
            )
            if cancelled:
                logger.info(
                    "[SSE] cancelled pending HITL before new turn thread=%s",
                    thread_id[:16],
                )
        except Exception:
            logger.debug("[SSE] HITL supersede cancel skipped", exc_info=True)

        # The rewinds of this thread so far: a restore that lands after the
        # checkpoint is read below must not be overwritten by this turn's
        # older messages (TT-04). Compared under the thread's lock right
        # before the graph starts.
        from kazma_ui.thread_locks import rewind_generation

        _rewind_gen = rewind_generation(thread_id)
        _model_user = model_text(user_message, _text_att) if _text_att else user_message
        messages = await build_turn_messages(
            current_graph,
            graph_config,
            user_text=_model_user,
            system_messages=system_msgs,
            fallback_history=session.messages[:-1],  # exclude the user line we just added
            turn_uid=_turn_uid,
        )

        # If attachments were uploaded, replace the last user message's text
        # content with the multimodal version (inline images / persisted docs).
        # This mirrors the gateway path (agent_handler/attachments.py) so both
        # transports produce identical OpenAI-compatible content.
        if raw_attachments and messages:
            try:
                from kazma_gateway.agent_handler.attachments import build_user_content

                from kazma_ui.chat_attachments import attachments_from_client_payload

                atts = attachments_from_client_payload(raw_attachments)
                # to_thread: build_user_content persists + parses documents
                # synchronously — keep that disk work off the event loop.
                multimodal_content = await asyncio.to_thread(
                    build_user_content, _model_user or "", atts
                )
                # Replace the trailing user message content.
                for i in range(len(messages) - 1, -1, -1):
                    if isinstance(messages[i], dict) and messages[i].get("role") == "user":
                        messages[i]["content"] = multimodal_content
                        break
            except Exception:  # noqa: BLE001 — never block a turn on media
                logger.debug("[SSE] attachment content build failed", exc_info=True)

        # ── Build SupervisorState for the graph ────────────────────
        from kazma_core.agent.state import initial_supervisor_state
        from kazma_core.memory.config import resolve_tenant_id

        # SaaS: bind memory tenant to authenticated principal when present
        _auth_uid = ""
        try:
            from kazma_core.tenant_context import get_current_tenant_id

            _ctx = (get_current_tenant_id() or "").strip()
            if _ctx and _ctx != "default":
                # principal tenant already set by middleware — resolve_tenant_id
                # will prefer ContextVar in per_user mode
                pass
            # Optional user claim for per_user platform:user keys
            principal = getattr(request.state, "principal", None) or getattr(
                request.state, "user", None
            )
            if isinstance(principal, dict):
                _auth_uid = str(
                    principal.get("user_id")
                    or principal.get("sub")
                    or principal.get("id")
                    or ""
                )
        except Exception:
            pass

        # The initial state and the tenant rule read settings (audit 2026-10-26 AUD-111).
        input_state = await asyncio.to_thread(
            lambda: initial_supervisor_state(
                thread_id=thread_id,
                tenant_id=resolve_tenant_id(
                    "web", "", session_id, auth_user_id=_auth_uid
                ),
            )
        )
        input_state["messages"] = messages
        # Web has no inbound telegram chat_id. Stamp operator Telegram on
        # `_gateway` so schedule_task captures a deliverable target (the
        # gateway path already writes this block; SSE used not to).
        try:
            from kazma_core.tools.send_message import web_gateway_block

            input_state["_gateway"] = await asyncio.to_thread(web_gateway_block, thread_id)
        except Exception:
            logger.debug("[SSE] web gateway stamp skipped", exc_info=True)
        # Transport-level working-memory pin (before supervisor loop)
        try:
            from kazma_core.agent.turn_input import build_turn_working_memory

            _wm = build_turn_working_memory(
                _user_row["content"],  # names an attached text file
                messages=messages,
                client_attachments=list(raw_attachments or []),
            )
            input_state.update(_wm)
            if _wm.get("hard_constraints"):
                logger.info(
                    "[SSE] Pinned working memory constraints=%s attachments=%d",
                    _wm.get("hard_constraints"),
                    len(_wm.get("active_attachments") or []),
                )
        except Exception:
            logger.debug("[SSE] working-memory pin skipped", exc_info=True)
        # The Read-only switch sets the lock with no question.
        if body.get("read_only") is True:
            from kazma_core.agent.turn_input import pin_read_only

            pin_read_only(input_state)

        # ── Trace the request ──────────────────────────────────────
        if tracer:
            tracer.trace_state_transition(
                from_state="idle",
                to_state="streaming",
                checkpoint_id=thread_id[:12],
            )

        logger.info(
            "SSE chat: session=%s thread=%s msg_len=%d",
            session_id,
            thread_id[:12],
            len(user_message),
        )

        # ── Reply identity for this turn ───────────────────────────
        # One id owns the reply row from here until the turn produces its
        # final answer — across a HITL pause and its separate approve
        # request. Every writer for this turn upserts on it.
        from kazma_ui.reply_sink import open_reply_turn as _open_reply_turn
        from kazma_ui.turn_runtime import persist_reply as _persist_reply

        _reply_turn = _open_reply_turn(thread_id, _turn_uid)

        # ── Stream the response ────────────────────────────────────
        async def _event_generator() -> AsyncGenerator[str, None]:
            content_acc = ""
            # Stamp active model on the assistant bubble for reload / meta.
            _turn_model = requested_model
            if not _turn_model:
                try:
                    from kazma_core.runtime.turn_model import current_turn_model

                    _turn_model = current_turn_model() or ""
                except Exception:
                    _turn_model = ""
            if not _turn_model:
                try:
                    from kazma_core.model_registry import get_model_registry

                    _turn_model = str(
                        get_model_registry().get_active_profile().get("model") or ""
                    )
                except Exception:
                    _turn_model = ""
            # Temporary message dict for incremental persistence. Carries
            # ``ts`` from creation so every append path (incremental, final,
            # detached) produces the same row shape — mixed shapes surfaced
            # as ts-less duplicate rows after restarts (2026-08-26).
            from datetime import UTC as _UTC_C
            from datetime import datetime as _dtc

            temp_assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": "",
                "ts": _dtc.now(_UTC_C).isoformat(),
            }
            if _turn_model:
                temp_assistant_msg["model"] = _turn_model
            # CoT / activity log for this turn (tools + status), persisted with
            # the assistant message so reloads / session switches restore the
            # workbench panel instead of showing a blank transcript.
            activity_log: list[dict[str, Any]] = []

            def _persist_now(*, final: str | None = None, open_turn: bool = True) -> None:
                """Flush in-progress text into this turn's reply row.

                Turn-keyed upsert: repeated calls update the same row, so it
                no longer matters whether this ran before the detached
                callback did. The old version appended on first call and
                overwrote ``messages[-1]`` after — and since it only fired
                on ``len(content_acc) % 50 == 0``, a single 125-char
                backfilled chunk skipped it entirely and let two other
                writers each append their own row (2026-08-28 duplicates).
                """
                if _paused_here:
                    return  # its runs save the text (see _paused_here)
                from kazma_ui.turn_document import activity_of, parts_from_stream, text_of

                streamed = str(content_acc or "")
                hop = final if final is not None else ""
                parts = parts_from_stream(
                    streamed=streamed,
                    final=hop or streamed,
                    activity=activity_log or None,
                )
                body = text_of(parts) or hop or streamed
                _persist_reply(
                    session_id,
                    _reply_turn,
                    body,
                    interrupted=open_turn,
                    pending=not str(body or "").strip(),
                    activity=activity_of(parts) or activity_log or None,
                    parts=parts,
                    streamed_text=streamed,
                    model=turn_usage.get("model") or _turn_model or None,
                    run_model=_turn_model or None,
                    thread_id=thread_id,
                )

            # Per-turn usage captured from the done/turn_complete frame so the
            # final persist can stamp it on the assistant message (reload stats).
            turn_usage: dict[str, Any] = {}
            # Chars already flushed to the store by _persist_now.
            _flushed_at = [0]
            _terminal_received = False
            # The turn waited for an approval while this request read it. Its
            # runs save their own text, each stretch in its place
            # (DurablePresentation); this buffer is all of them run together,
            # and writing it put the answer where the words before the
            # question were (live 2026-12-16). From then on this request only
            # stamps the turn's usage.
            _paused_here = False

            try:
                # CQRS: the graph runs in a shielded background task that
                # journals only. This HTTP body is a journal subscriber —
                # a 70s MCP call or a dropped TCP cannot kill the turn.
                #
                # A NEW prompt subscribes at the CURRENT journal head, not 0:
                # the journal is per-THREAD and retains the previous turn's
                # frames, so replaying from 0 re-delivered the old reply's
                # token frames into the fresh turn — the two replies crossed
                # bubbles in chat ("my answer appeared above the previous
                # reply", 2026-09-02). Frames the drive emits after this
                # capture carry seq > head and arrive via resume(head) ∪ the
                # live queue, deduplicated by seq inside _sse_attach_stream.
                #
                # Before the head is captured, tell the thread's OTHER tabs
                # that a turn started and what was asked. They had no user
                # row for a turn another tab sent, so the reply's frames
                # found the previous turn's block as "the open turn" and
                # painted into it: three turns, one block, three approval
                # cards (2026-09-26). This request's own stream starts after
                # this frame; the sender's WebSocket drops it by
                # client_msg_id. Live only: REPLAY_SKIP_TYPES keeps it out of
                # replays, and a reload reads the user row from the store.
                # emit() raises only for an empty thread id, which this
                # path cannot have; socket failures are isolated inside it.
                # Who wrote it, for the other members' tabs (a name only
                # where Spaces is enforced: an identity-store read, in a thread).
                _author = await asyncio.to_thread(_author_of_row, _user_row)
                await get_turn_broker().emit(
                    thread_id,
                    {
                        "type": "user_message",
                        "data": {
                            "content": _user_row["content"],
                            "turn_id": _reply_turn,
                            "client_msg_id": _client_msg_id,
                            "session_id": session_id,
                            "ts": _ts,
                            **_author,
                        },
                    },
                )
                _journal_head = get_turn_broker().head_seq(thread_id)
                # Start the graph under the thread's checkpoint-mutation lock
                # (TT-04): a restore either finished before (and this turn,
                # built from the older state, does not run) or sees this
                # turn registered and refuses.
                from kazma_ui.thread_locks import thread_mutation

                async with thread_mutation(thread_id):
                    # Restored, deleted or moved to another space meanwhile.
                    _not_run = _not_run_frame(session_id, thread_id, _rewind_gen)
                    if _not_run is None:
                        _drive = asyncio.create_task(
                            _drive_graph_to_journal(
                                current_graph,
                                input_state,
                                graph_config,
                                thread_id=thread_id,
                                session_id=session_id,
                                reply_turn_id=_reply_turn,
                            )
                        )
                        register_turn(thread_id, _drive)
                if _not_run is not None:
                    # The reply opened for it is over: left open, the run
                    # list showed an abandoned turn.
                    await asyncio.to_thread(_reply_sink.close_reply_turn, thread_id, turn_id=_reply_turn)
                    yield _not_run
                    return

                def _on_drive_done(t: asyncio.Task, tid: str = thread_id) -> None:
                    unregister_turn(tid, t)

                _drive.add_done_callback(_on_drive_done)

                # Everything after _journal_head is the turn this request just
                # started: live to this tab, including a pending approval.
                async for frame in _sse_attach_stream(
                    thread_id, session_id, _journal_head, replay_is_history=False,
                ):
                    parsed = _parse_sse_frame(frame)
                    if parsed is None:
                        yield frame
                        continue
                    ev_type, data = parsed
                    if ev_type in ("status_update", "status") and str(
                        data.get("status") or ""
                    ) == "resync":
                        yield frame
                        return

                    # Accumulate content + record CoT activity
                    if ev_type == "token":
                        token_text = str(data.get("content", "") or "")
                        content_acc += token_text
                        temp_assistant_msg["content"] += token_text

                        # Flush every ~50 chars of GROWTH. The old
                        # ``len(content_acc) % 50 == 0`` test only fired when
                        # the running length landed exactly on a multiple of
                        # 50, so a reply delivered as one backfilled chunk
                        # (125 chars → 125 % 50 == 25) never flushed at all.
                        if len(content_acc) - _flushed_at[0] >= 50:
                            _flushed_at[0] = len(content_acc)
                            await asyncio.to_thread(_persist_now)
                    elif ev_type in ("tool_call", "tool_result", "status_update"):
                        _record_frame_activity(activity_log, ev_type, data)
                    elif ev_type in ("approval_required", "hitl"):
                        if isinstance(data, dict):
                            _paused_here = True
                            if str(data.get("state") or "pending") == "pending":
                                turn_usage["interrupted"] = True
                    elif ev_type in ("done", "turn_complete"):
                        if data.get("tokens") is not None:
                            turn_usage["tokens"] = data.get("tokens")
                        if data.get("cost") is not None:
                            turn_usage["cost"] = data.get("cost")
                        if isinstance(data.get("cost_known"), bool):
                            turn_usage["cost_known"] = data["cost_known"]
                        if data.get("tokens_per_second") is not None:
                            turn_usage["tokens_per_second"] = data["tokens_per_second"]
                        # The model that answered (FA-210). This save comes
                        # after the pump's and replaced its model with the one
                        # requested: live said "harness", reload "harness-model".
                        if data.get("model"):
                            turn_usage["model"] = str(data.get("model"))
                        # A turn that paused for approval is NOT finished —
                        # its row must stay open so the approve request can
                        # find it after a restart.
                        if data.get("interrupted"):
                            turn_usage["interrupted"] = True
                        # Terminal frame is SoT for the *text* part. Keep the
                        # token buffer as streamed working notes so a shorter
                        # final hop cannot erase them.
                        done_text = str(data.get("content") or "")
                        if done_text.strip():
                            temp_assistant_msg["content"] = done_text.strip()
                        if not data.get("interrupted"):
                            _terminal_received = True
                            # An approval answered while this stream read on:
                            # the turn is over, whatever it waited for before.
                            turn_usage["interrupted"] = False
                            # A subscriber's final token flush can race the
                            # pump's terminal write. Reassert terminal text
                            # before yielding done; clients may close here.
                            await asyncio.to_thread(
                                _persist_now, final=done_text, open_turn=False,
                            )

                    yield frame

                # The streamer already wrote the reply before emitting `done`.
                # This upsert stamps parts + CoT activity + usage onto the
                # SAME row. Streamed notes stay in ``reasoning``; the hop
                # in ``text``.
                done_body = str(temp_assistant_msg.get("content") or "") or content_acc
                if done_body or activity_log or _paused_here:
                    from kazma_ui.turn_document import activity_of, parts_from_stream, text_of

                    parts = [] if _paused_here else parts_from_stream(
                        streamed=content_acc,
                        final=done_body,
                        activity=activity_log or None,
                    )
                    await asyncio.to_thread(
                        _persist_reply,
                        session_id,
                        _reply_turn,
                        "" if _paused_here else text_of(parts) or done_body,
                        interrupted=bool(turn_usage.get("interrupted")),
                        activity=activity_of(parts) or activity_log or None,
                        parts=parts,
                        streamed_text=content_acc,
                        model=turn_usage.get("model") or _turn_model or None,
                        run_model=_turn_model or None,
                        tokens=turn_usage.get("tokens"),
                        cost=turn_usage.get("cost"),
                        cost_known=turn_usage.get("cost_known"),
                        tokens_per_second=turn_usage.get("tokens_per_second"),
                        thread_id=thread_id,
                    )

            except asyncio.CancelledError:
                # The client went away: a reload, a tab switch, or the approval
                # flow reopening the stream. Normal traffic, not a warning --
                # it logged WARNING on every approval (live, 2026-09-26).
                logger.info(
                    "SSE client left session=%s; the turn keeps running detached", session_id
                )
                # Flush whatever partial content we have so the user's question
                # isn't left without an answer on reload. The turn stays OPEN:
                # the pump is detached and still running, and its callback
                # writes the real final answer into this same row.
                #
                # The previous version walked backwards for "the last
                # assistant message anywhere" and overwrote it — on a turn
                # that had not yet written a row of its own, that target was
                # the PREVIOUS turn's answer, silently replacing good history
                # with a fragment.
                # Once done was observed, the stream buffer is superseded.
                # A late disconnect flush must not replace the final reply
                # with narration or two copies emitted by a model recheck.
                if not _terminal_received:
                    await asyncio.to_thread(_persist_now, open_turn=True)
                raise

            except Exception as exc:
                logger.error("SSE generator error: %s", exc, exc_info=True)
                await asyncio.to_thread(_persist_now, open_turn=False)
                yield _sse_frame("error", {"content": sanitize_error(exc)})

        async def _guarded_events() -> AsyncGenerator[str, None]:
            try:
                async for frame in _event_generator():
                    yield frame
            finally:
                if _ws_token is not None:
                    try:
                        from kazma_core.ide.workspace_scope import reset_workspace

                        reset_workspace(_ws_token)
                    except Exception:
                        pass
                if _model_token is not None:
                    try:
                        from kazma_core.runtime.turn_model import reset_turn_model

                        reset_turn_model(_model_token)
                    except Exception:
                        pass
                if _reasoning_token is not None:
                    from kazma_core.agent.chat_reasoning import reset_chat_reasoning

                    reset_chat_reasoning(_reasoning_token)

        return StreamingResponse(
            _guarded_events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @r.get("/api/chat/sessions")
    def list_sessions() -> list[dict[str, Any]]:
        """List all active chat sessions (shared store)."""
        try:
            from kazma_core.sessions.directory import enrich_summary

            return [enrich_summary(s.to_summary()) for s in _get_store().list_all()]
        except Exception:
            return [s.to_summary() for s in _get_store().list_all()]

    @r.get("/api/chat/sessions/{session_id}/status")
    async def get_session_status(session_id: str) -> Any:
        """Return whether a background turn is running for this session.

        Used by the frontend on page load / tab focus to detect that the
        agent is still generating a response after a refresh or tab switch.
        Once Spaces is enforced, a chat that is not the caller's is answered
        as one that does not exist: 404 in the page's language
        (``thread_ownership.refused_chat``, 2026-12).
        """
        if (refused := await asyncio.to_thread(refused_chat, session_id)) is not None:
            return refused
        session = await asyncio.to_thread(_get_store().get, session_id)
        thread_id = ""
        if session:
            thread_id = session.thread_id or session_id

        # Check if a detached turn is running for this thread (SSE or WS)
        is_running = thread_id and is_turn_running(thread_id)
        paused = bool(thread_id) and is_thread_paused(thread_id)
        # HITL_VIEW_MODEL F: singular ``hitl`` is off the wire. Checkpoint
        # pending still feeds ``paused`` so a restart without in-memory
        # ``_paused_threads`` does not look idle.
        checkpoint_pending = False
        if thread_id:
            try:
                from kazma_ui.hitl_status import hitl_thread_status

                gate = await hitl_thread_status(thread_id, graph=_get_graph())
                checkpoint_pending = str(gate or "") == "pending"
            except Exception:
                checkpoint_pending = False

        # ── Gate registry (P2): the live-gates list rides along so the
        # client renders decision truth (one entry per gate — a second
        # pending question is naturally visible next to the claimed first).
        # ``gates_authoritative`` tells the client the registry answered:
        # only then may it treat the LIST (including an empty list) as
        # truth. A read failure must not look like "no live gates".
        gates_authoritative = False
        live_row_objs: list[Any] = []
        if thread_id:
            try:
                from kazma_ui.hitl_gate_bridge import registry_on

                if registry_on():
                    from kazma_core.safety.hitl_gates import live_gates_async

                    live_row_objs = list(await live_gates_async(thread_id))
                    gates_authoritative = True
            except Exception:
                live_row_objs = []
                gates_authoritative = False

        # HITL_VIEW_MODEL A1: ``gate_views`` is the wire. ``gates`` is gone.
        gate_views: list[dict[str, Any]] = []
        try:
            from kazma_ui.gate_view import resolve_gate_views

            parts_for_view: list[Any] = []
            if session:
                for m in reversed(list(getattr(session, "messages", None) or [])):
                    if not isinstance(m, dict):
                        continue
                    if str(m.get("role") or "").lower() != "assistant":
                        continue
                    raw_parts = m.get("parts")
                    parts_for_view = raw_parts if isinstance(raw_parts, list) else []
                    break
            gate_views = list(
                resolve_gate_views(
                    parts_for_view,
                    live_row_objs,
                    authoritative=gates_authoritative,
                )
            )
        except Exception:
            logger.debug("[SSE] gate_views stamp skipped", exc_info=True)
            gate_views = []

        # In-memory `_paused_threads` dies on restart. A durable pending
        # gate (or hitl_thread_status=pending) is still a live question.
        if not paused:
            if any(str(getattr(g, "state", "") or "") == "pending" for g in live_row_objs):
                paused = True
            elif any(bool(v.get("interactive")) for v in gate_views if isinstance(v, dict)):
                paused = True
            elif checkpoint_pending:
                paused = True

        return {
            "session_id": session_id,
            "thread_id": thread_id,
            "generating": bool(is_running),
            "paused": bool(paused),
            "gates_authoritative": gates_authoritative,
            "gate_views": gate_views,
        }

    @r.delete("/api/chat/sessions/{session_id}")
    async def delete_session(session_id: str) -> Any:
        """Delete a chat session and its associated checkpoint data."""
        try:
            store = _get_store()
            # Once Spaces is enforced a chat that is not the caller's is
            # answered as one that does not exist, as rename, pin and archive
            # answer it (2026-12): it answered "ok" and touched nothing.
            if (refused := await asyncio.to_thread(refused_chat, session_id)) is not None:
                return refused
            # Store reads and writes: off the event loop.
            session = await asyncio.to_thread(store.get, session_id)
            thread_id = session.thread_id if session else ""
            if session is None and await asyncio.to_thread(_not_this_spaces_chat, session_id):
                # The chat store is kept by space: an id this space does not
                # hold is another space's chat, or none. Its saved steps are
                # kept by id alone, so nothing more is deleted under it.
                return {"status": "ok"}
            if session is not None:
                # The chat's opener or an owner of the space deletes it, and
                # never while another member's turn runs or waits: the rule
                # /reset asks (the review of 3da533662: any member deleted
                # another member's whole chat, its steps and its record).
                refused = await _turn_control(thread_id or session_id, _get_graph(), "reset")
                if refused is not None:
                    return _whole_chat_answer(refused)
            from kazma_ui import dashboard as _dash
            from kazma_ui.chat_delete import delete_chat

            await delete_chat(session_id, thread_id, _dash._checkpoint_manager)
            return {"status": "ok"}
        except Exception as exc:
            logger.error("delete_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.patch("/api/chat/sessions/{session_id}")
    def rename_session(session_id: str, body: dict[str, Any]) -> Any:
        """Rename a chat session (set a custom title)."""
        try:
            # The caller's own chat, asked first (2026-12-10): another
            # space's id is answered as one that does not exist.
            if (refused := refused_chat(session_id)) is not None:
                return refused
            title = str(body.get("title") or "").strip()
            if not title:
                return {"status": "error", "error": "Title cannot be empty"}
            if (refused := _whole_chat_refusal_sync(session_id)) is not None:
                return refused
            session = _get_store().rename(session_id, title)
            if session is None:
                return {"status": "error", "error": "Session not found"}
            return {"status": "ok", "title": session.title}
        except ChatDeleted:
            return _chat_deleted_answer()
        except Exception as exc:
            logger.error("rename_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.post("/api/chat/sessions/{session_id}/archive")
    async def archive_session(session_id: str) -> Any:
        """Archive a chat session (hide from sidebar without deleting).

        What the chat has waiting ends (``chat_runs_end``, waiting only): a
        card nobody will see in an archived chat held its turn open, and it
        was paged stuck. A turn still running finishes and saves its answer
        in the archived chat, as before. A thread another chat shows goes on
        there."""
        try:
            if (refused := await asyncio.to_thread(refused_chat, session_id)) is not None:
                return refused
            if (refused := await asyncio.to_thread(_whole_chat_refusal_sync, session_id)) is not None:
                return refused
            session = await asyncio.to_thread(_get_store().set_archived, session_id, True)
            if session is None:
                return {"status": "error", "error": "Session not found"}
            thread_id = str(session.thread_id or session_id)
            if not await asyncio.to_thread(_get_store().another_chat_on, thread_id, session_id, showing=True):
                from kazma_ui.chat_runs_end import end_chat_runs

                await end_chat_runs(thread_id, reason="chat_archived", session_id=session_id,
                                    title=str(session.title or ""), graph=_get_graph(), waiting_only=True)
            return {"status": "ok", "archived": True}
        except ChatDeleted:
            return _chat_deleted_answer()
        except Exception as exc:
            logger.error("archive_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.post("/api/chat/sessions/{session_id}/unarchive")
    def unarchive_session(session_id: str) -> Any:
        """Restore an archived chat session back to the sidebar."""
        try:
            if (refused := refused_chat(session_id)) is not None:
                return refused
            if (refused := _whole_chat_refusal_sync(session_id)) is not None:
                return refused
            session = _get_store().set_archived(session_id, False)
            if session is None:
                return {"status": "error", "error": "Session not found"}
            return {"status": "ok", "archived": False}
        except ChatDeleted:
            return _chat_deleted_answer()
        except Exception as exc:
            logger.error("unarchive_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.post("/api/chat/sessions/{session_id}/pin")
    def pin_session(session_id: str) -> Any:
        """Pin a chat session (stays at the top of the sidebar)."""
        try:
            if (refused := refused_chat(session_id)) is not None:
                return refused
            if (refused := _whole_chat_refusal_sync(session_id)) is not None:
                return refused
            session = _get_store().set_pinned(session_id, True)
            if session is None:
                return {"status": "error", "error": "Session not found"}
            return {"status": "ok", "pinned": True}
        except ChatDeleted:
            return _chat_deleted_answer()
        except Exception as exc:
            logger.error("pin_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.post("/api/chat/sessions/{session_id}/unpin")
    def unpin_session(session_id: str) -> Any:
        """Unpin a chat session (back to normal updated_at ordering)."""
        try:
            if (refused := refused_chat(session_id)) is not None:
                return refused
            if (refused := _whole_chat_refusal_sync(session_id)) is not None:
                return refused
            session = _get_store().set_pinned(session_id, False)
            if session is None:
                return {"status": "error", "error": "Session not found"}
            return {"status": "ok", "pinned": False}
        except ChatDeleted:
            return _chat_deleted_answer()
        except Exception as exc:
            logger.error("unpin_session failed: %s", exc)
            return {"status": "error", "error": "Internal error"}

    @r.get("/api/chat/sessions/archived")
    def list_archived_sessions() -> list[dict[str, Any]]:
        """List archived chat sessions (for the archive view)."""
        try:
            from kazma_core.sessions.directory import enrich_summary

            return [
                enrich_summary(s.to_summary())
                for s in _get_store().list_all(include_archived=True)
                if s.archived
            ]
        except Exception:
            return [
                s.to_summary()
                for s in _get_store().list_all(include_archived=True)
                if s.archived
            ]

    @r.get("/api/chat/sessions/{session_id}/messages")
    async def get_session_messages(
        session_id: str, stats: bool = False
    ) -> Any:
        """Return the current tenant's message history for a chat session.

        Default response is the legacy bare ``list[message]`` (old clients +
        tests depend on it). Pass ``?stats=1`` to get an envelope
        ``{"session_id", "messages", "total_tokens", "total_cost"}`` — the
        cumulative usage totals power the header cost/token badges after a
        page refresh (``ChatSession.total_*`` are incremented per turn via
        ``SessionManager.add_usage``).
        """
        from kazma_ui import reply_sink as _reply_sink

        # Once Spaces is enforced, a chat that is not the caller's is
        # answered as one that does not exist: 404 in the page's language,
        # never 200 with an empty list (2026-12: a member who opened the
        # owner's chat by its id was shown an empty chat).
        if (refused := await asyncio.to_thread(refused_chat, session_id)) is not None:
            return refused
        # Store reads and writes in this route go through to_thread: on
        # Postgres each is a round trip, and this is the chat page's load.
        store = _get_store()
        if session_id.startswith("gw-"):
            await asyncio.to_thread(store._refresh_from_db, session_id)

        session = await asyncio.to_thread(store.get, session_id)
        if not session:
            return []

        # Unanswered-turn backfill (live incident 2026-08-21): if the last
        # message is the user's, the detached-pump persist may have failed
        # after the graph completed — the checkpoint still holds the reply.
        messages = await _checkpoint_backfill_unanswered(session)
        # Hydrate from checkpointer when:
        # 1. messages is completely empty (original behavior), OR
        # 2. there are messages but NO assistant replies (partial sync from
        #    gateway — the end-of-turn sync didn't reach this process's
        #    in-memory cache). The checkpointer is the source of truth for
        #    gw-* platform sessions.
        has_assistant = any(
            (m.get("role") or "").lower() == "assistant"
            and str(m.get("content") or "").strip()
            for m in messages
            if isinstance(m, dict)
        )
        if not messages or (not has_assistant and session_id.startswith("gw-")):
            # Hydrate from checkpointer (source of truth for agent seasons)
            try:
                live = _get_graph()
                tid = session.thread_id or (
                    session_id if session_id.startswith("gw-") else ""
                )
                # Twin sidebar rows (take-over) must not copy this thread's
                # transcript onto a different session_id.
                if tid:
                    owner = await asyncio.to_thread(
                        lambda: store.get(tid) or store.get_by_thread_id(tid)
                    )
                    if owner is not None and owner.session_id != session.session_id:
                        tid = ""
                if live and tid and getattr(live, "checkpointer", None):
                    from kazma_core.agent.turn_input import load_checkpoint_messages

                    prior = await load_checkpoint_messages(
                        live,
                        {"configurable": {"thread_id": tid, "checkpoint_ns": ""}},
                    )
                    def _ui_ok(m: dict) -> bool:
                        if not isinstance(m, dict):
                            return False
                        role = (m.get("role") or "").lower()
                        if role not in ("user", "assistant"):
                            return False
                        c = str(m.get("content") or "").strip()
                        if not c:
                            return False
                        # Drop prompt injects if they were ever mis-tagged as user
                        if "<kazma:data" in c and "untrusted" in c:
                            return False
                        if "[SelfImprovement]" in c and "BEGIN OBSERVATION" in c:
                            return False
                        return True

                    def _hydrate(sess: Any) -> bool:
                        # AUD-052: merged against the session as it is NOW,
                        # under its transaction: a reply persisted since this
                        # route read it is kept, never overwritten.
                        messages = list(sess.messages or [])
                        _extras: dict[str, dict[str, Any]] = {}
                        for m in messages:
                            if not isinstance(m, dict) or (m.get("role") or "").lower() != "assistant":
                                continue
                            key = str(m.get("content") or "").strip()
                            extra = {
                                k: m[k]
                                for k in (
                                    "parts", "activity", "open", "pending",
                                    *_reply_sink.CLIENT_ROW_FIELDS,
                                )
                                if m.get(k) is not None
                            }
                            if key and extra:
                                _extras[key] = extra
                        from kazma_core.agent.turn_identity import carry as _carry_turn

                        ui = []
                        for m in prior:
                            if not _ui_ok(m):
                                continue
                            # A question keeps its turn's id.
                            item: dict[str, Any] = _carry_turn(m, {
                                "role": m.get("role"),
                                "content": str(m.get("content") or "").strip(),
                            })
                            extra = _extras.get(item["content"])
                            if extra:
                                item.update(extra)
                            ui.append(item)
                        # The checkpoint names no author: each question keeps
                        # the one it had in the row.
                        _reply_sink.carry_authors(messages, ui)
                        if ui:
                            # An in-flight turn's row lives only here — the
                            # checkpoint has no reply for it yet — and carries the
                            # turn_id its resume needs. Hydrating over it would
                            # drop the narration and split the answer in two.
                            _in_flight = [
                                m
                                for m in messages
                                if isinstance(m, dict)
                                and m.get("role") == "assistant"
                                and (m.get("open") or m.get("pending"))
                            ]
                            # The checkpointer is the source of truth for gw-*
                            # sessions. Replace if the checkpoint has more content
                            # (e.g. it has assistant replies the cached row lacks),
                            # or if the cache was empty.
                            if len(ui) >= len(messages):
                                sess.messages = ui + _in_flight
                            else:
                                # Merge: add any checkpoint messages missing from
                                # cache. Keyed on FULL text — an 80-char prefix
                                # collapsed distinct replies sharing an opening.
                                existing_keys = {
                                    (m.get("role"), str(m.get("content") or ""))
                                    for m in messages if isinstance(m, dict)
                                }
                                for m in ui:
                                    key = (m.get("role"), str(m.get("content") or ""))
                                    if key not in existing_keys:
                                        messages.append(m)
                                sess.messages = messages
                            if session_id.startswith("gw-"):
                                sess.thread_id = session_id
                            return True
                        return False

                    # Only a checkpoint with something to show writes (the
                    # transaction always stores what it yields).
                    _healed = (
                        await asyncio.to_thread(
                            _mutate_session, session.session_id, _hydrate, session
                        )
                        if any(_ui_ok(m) for m in prior)
                        else None
                    )
                    if _healed is not None:
                        session = _healed
                        messages = list(session.messages or [])
            except Exception:
                logger.debug(
                    "[SSE] checkpointer hydrate failed for %s",
                    session_id,
                    exc_info=True,
                )

        def _visible(msg: dict) -> bool:
            role = (msg.get("role") or "").lower()
            if role not in ("user", "assistant"):
                return False
            c = str(msg.get("content") or "")
            if "<kazma:data" in c and "untrusted" in c:
                return False
            if "[SelfImprovement]" in c and "BEGIN OBSERVATION" in c:
                return False
            return True

        def _coalesce_assistant_runs(
            rows: list[dict[str, Any]],
        ) -> list[dict[str, Any]]:
            """Collapse related consecutive assistant snapshots to one row.

            A single user turn should project as one assistant row. If a
            delivery drift left a chain of consecutive assistant snapshots
            whose content is a growing prefix, return only the newest/richest
            snapshot so clients do not render a fake "many answers" ladder.
            Distinct assistant replies (no prefix relation) are preserved.
            """
            out: list[dict[str, Any]] = []
            for row in rows:
                role = str((row or {}).get("role") or "").lower()
                if role != "assistant":
                    out.append(row)
                    continue
                if not out or str((out[-1] or {}).get("role") or "").lower() != "assistant":
                    out.append(row)
                    continue

                prev = out[-1]
                p = str(prev.get("content") or "").strip()
                c = str(row.get("content") or "").strip()
                same_turn = bool(
                    prev.get("turn_id")
                    and row.get("turn_id")
                    and str(prev.get("turn_id")) == str(row.get("turn_id"))
                )
                related = (
                    same_turn
                    or not p
                    or not c
                    or c.startswith(p)
                    or p.startswith(c)
                )
                if not related:
                    out.append(row)
                    continue

                merged = dict(prev)
                merged.update(row)
                if not c and p:
                    merged["content"] = prev.get("content", "")
                prev_parts = prev.get("parts") if isinstance(prev.get("parts"), list) else []
                cur_parts = row.get("parts") if isinstance(row.get("parts"), list) else []
                if len(prev_parts) > len(cur_parts):
                    merged["parts"] = prev_parts
                prev_act = (
                    prev.get("activity") if isinstance(prev.get("activity"), list) else []
                )
                cur_act = (
                    row.get("activity") if isinstance(row.get("activity"), list) else []
                )
                if len(prev_act) > len(cur_act):
                    merged["activity"] = prev_act
                if not row.get("turn_id") and prev.get("turn_id"):
                    merged["turn_id"] = prev.get("turn_id")
                # Coalescing two rows must not hand back the older
                # revision: a client would then refuse the newer state it
                # is holding as "stale".
                try:
                    merged["rev"] = max(
                        int(prev.get("rev") or 0), int(row.get("rev") or 0)
                    )
                except (TypeError, ValueError):
                    merged["rev"] = row.get("rev") or prev.get("rev") or 0
                out[-1] = merged
            return out

        live_rows_for_view: list[Any] = []
        views_authoritative = False
        thread_id = str((session.thread_id if session else "") or session_id or "")
        if thread_id:
            try:
                from kazma_ui.gate_view import live_snapshot_async

                live_rows_for_view, views_authoritative = await live_snapshot_async(
                    thread_id
                )
            except Exception:
                logger.debug("[SSE] gate-view snapshot skipped", exc_info=True)
                live_rows_for_view, views_authoritative = [], False

        # Another member's message is shown with their name (Spaces S1-08).
        from kazma_core.spaces.scope import bound_asker
        from kazma_ui.space_binding import other_authors

        _author_names = await asyncio.to_thread(
            other_authors,
            [m.get("author") for m in messages if isinstance(m, dict)],
            bound_asker(),
        )
        payload: list[dict[str, Any]] = []
        for msg in messages:
            if not _visible(msg):
                continue
            item: dict[str, Any] = {
                "role": msg.get("role", "user"),
                "content": msg.get("content", ""),
            }
            if msg.get("author") in _author_names:
                item["author_name"] = _author_names[msg["author"]]
            if msg.get("pending"):
                item["pending"] = True
            if msg.get("open"):
                item["open"] = True
            # This serializer is a WHITELIST: a stored field is invisible to
            # the client until it is named. The names live with the writer
            # (reply_sink.CLIENT_ROW_FIELDS), and a gate holds every field
            # it stores to that list (tests/test_history_row_fields.py).
            for _field in _reply_sink.CLIENT_ROW_FIELDS:
                _value = msg.get(_field)
                if _value is not None and _value != "":
                    item[_field] = _value
            parts = msg.get("parts") if isinstance(msg.get("parts"), list) else None
            if parts:
                item["parts"] = parts
            activity = msg.get("activity")
            if not (isinstance(activity, list) and activity) and parts:
                from kazma_ui.turn_document import activity_of

                activity = activity_of(parts)
            if isinstance(activity, list) and activity:
                item["activity"] = activity
            if (item.get("role") or "").lower() == "assistant":
                from kazma_ui.turn_document import hydrate_message

                item = hydrate_message(item)
            stamped_parts = item.get("parts") if isinstance(item.get("parts"), list) else None
            if stamped_parts:
                try:
                    from kazma_ui.gate_view import stamp_parts_for_read

                    stamped = stamp_parts_for_read(
                        stamped_parts,
                        live_rows_for_view,
                        authoritative=views_authoritative,
                    )
                    if stamped is not None:
                        item["parts"] = stamped
                except Exception:
                    logger.debug("[SSE] hitl view stamp skipped", exc_info=True)
            payload.append(item)
        payload = _coalesce_assistant_runs(payload)
        if not payload and _no_chat_yet(session):
            # The page binds an empty shell for whatever id it opens, at the
            # same time as it reads it: another space's chat id then read as
            # an empty chat of the caller's. A chat with nothing in it is no
            # chat yet, and answers as one that does not exist.
            from kazma_ui.thread_ownership import not_callers_chat

            return not_callers_chat()
        if stats:
            return {
                "session_id": session.session_id or session_id,
                "messages": payload,
                "total_tokens": int(session.total_tokens or 0),
                "total_cost": round(float(session.total_cost or 0.0), 6),
            }
        return payload

    # ── Provider profile management (continued) ───────────────────

    @r.get("/api/provider/active")
    def get_active_provider() -> dict[str, Any]:
        """Return the currently active provider profile.

        Returns:
            {"provider": "ollama", "base_url": "...", "model": "...", "api_key": "..."}
        """
        if registry is not None:
            return registry.get_active_profile()

        # No registry was passed at mount. Resolve the PROCESS registry live
        # before considering the snapshot below.
        #
        # This applies the rule this factory already states a few lines up for
        # llm_provider — "never freeze at mount time (model switch replaces the
        # client instance; mount snapshots become orphans)" — to the registry,
        # which was still frozen. It matters because `_active_profile` is
        # assigned exactly once, from the constructor argument, and never
        # written again: `/api/provider/switch` routes entirely through
        # `switch_active_provider(..., registry=registry)` and touches it not
        # at all. So the fallback served the BOOT-TIME profile forever, and was
        # guaranteed wrong after the first switch — a read that disagrees with
        # its own write, reported with the confidence of a live value.
        try:
            from kazma_core.model_registry import get_model_registry

            live = get_model_registry()
            if live is not None:
                return live.get_active_profile()
        except Exception:  # noqa: BLE001 — fall through to the snapshot
            logger.debug("[provider] live registry lookup failed", exc_info=True)

        # Boot-time snapshot, last resort. Marked, because a stale profile that
        # looks live is worse than an obviously empty one.
        if not _active_profile:
            return {"provider": "none", "base_url": "", "model": "", "api_key": ""}
        # Don't expose real API keys — always mask
        safe = {**_active_profile}
        if safe.get("api_key"):
            safe["api_key"] = "***"
        safe["stale"] = True
        return safe

    # NOTE: there is intentionally NO `GET /api/providers` here — the
    # providers router (providers.py, mounted before this one) owns that
    # path with the full masked-config shape the sidebar consumes. The
    # preset-list variant that used to live here was shadowed dead weight
    # (deep-audit 2026-08-19, finding #16). `/api/provider/active` below
    # remains unique to this router.

    @r.post("/api/provider/switch")
    async def switch_provider(request: Request) -> dict[str, Any]:
        """Switch the active provider profile at runtime.

        Request body:
            {"provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-..."}
            {"provider": "lm-studio", "base_url": "http://localhost:1234/v1", "model": "local-model"}
            {"provider": "custom", "base_url": "http://my-server:8080/v1", "model": "gpt-4o", "api_key": "sk-..."}

        Returns:
            The normalized provider profile.
        """
        try:
            body = await read_json(request)
        except InvalidJsonBody:
            return invalid_json_response()

        # SSRF validation on user-supplied base_url: a server on this computer
        # or the owner's network (Ollama, LM Studio), else a public address,
        # never cloud metadata (security.ssrf.check_model_server_url).
        _raw_url = body.get("base_url", "")
        if _raw_url:
            try:
                from kazma_core.security.ssrf import check_model_server_url
                from kazma_core.url_utils import normalize_provider_url

                await asyncio.to_thread(
                    check_model_server_url, normalize_provider_url(_raw_url), block_unresolved=False)
            except Exception as exc:
                # AUD-102: the caller's own URL was refused (validation):
                # its message, redacted, never the raw exception text.
                from kazma_core.errors import validation_error

                return {"error": f"URL validation failed: {validation_error(exc)}"}

        # Single switch pipeline: registry + agent.sync + graph recompile.
        # Never feed a masked "***" api_key into reconfigure (SwitchResult /
        # get_active_profile mask keys for display only).
        raw_key = body.get("api_key", "") or ""
        if str(raw_key).strip() in ("***", "••••", "****"):
            raw_key = ""

        try:
            from kazma_core.runtime.model_switch import switch_active_provider

            # Off the loop: settings and vault writes, then the agent rebinds
            # and the graph is compiled again.
            sw = await asyncio.to_thread(
                switch_active_provider,
                provider=body.get("provider", ""),
                base_url=body.get("base_url", "") or "",
                model=body.get("model", "") or "",
                api_key=raw_key,
                agent=_get_agent(),
                registry=registry,
            )
            out = sw.to_dict()
            # Surface unmasked profile fields for the settings UI (key still
            # masked in get_active_profile-style responses).
            if registry is not None and sw.ok:
                try:
                    prof = await asyncio.to_thread(registry.get_active_profile)
                    out["base_url"] = prof.get("base_url", "")
                    out["api_key"] = "***" if prof.get("api_key") else ""
                except Exception:
                    pass
            return out
        except Exception as exc:
            # AUD-102: a server fault answers with a code and reference;
            # the exception (endpoint, key fragments) is logged under it.
            from kazma_core.errors import safe_error

            return {"error": safe_error(exc), "status": "error", "ok": False}

    # ── Stop: cancel the running turn (Stop button) ──────────────────
    @r.post("/api/chat/stop")
    async def stop_chat_turn(request: Request) -> dict[str, Any]:
        """Cancel the in-flight turn for a session (user pressed Stop).

        Body: ``{"session_id": ...}`` (or ``{"thread_id": ...}``). Resolves
        the LangGraph thread from the session, atomically unregisters and
        cancels the pump task. The pump's done_callback persists whatever
        the checkpointer already wrote — a Stop never corrupts the
        transcript. Returns ``{"cancelled": bool}``, whether a run was
        cancelled, and for a turn that was open its ``turn_id`` and
        ``stopped``: whether its reply now says so. A turn waiting for an
        approval has no run: its cards are released instead.
        """
        try:
            payload = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        session_id = str(payload.get("session_id") or "")
        # Only a thread the caller owns (audit 2026-09-22): these used to act
        # on any thread id in the body, and abort wrote into its graph state.
        thread_id = await resolve_caller_thread(
            session_id, str(payload.get("thread_id") or ""), store=_get_store()
        )
        # Only the turn's asker or an owner of the space stops it (Spaces
        # S2-05 second review); anyone else is told whose turn it is.
        _stop_refused = await _turn_control(thread_id, _get_graph(), "stop")
        if _stop_refused is not None:
            return {"cancelled": False, "refused": True, **_stop_refused}
        from kazma_ui.reply_sink import (
            current_reply_turn,
            mark_reply_stopped,
            resolve_reply_turn,
            thread_has_live_gate,
        )

        _stopped_turn = current_reply_turn(thread_id)  # before its end clears it
        task = cancel_turn(thread_id) if thread_id else None
        answer: dict[str, Any] = {"cancelled": task is not None}
        if thread_id:
            from kazma_core.agent.steer import clear_all_steers
            from kazma_core.agent.task_stop import stop_task_and_children
            from kazma_core.bounded_cancel import cancel_and_wait
            from kazma_ui.turn_abort import mark_turn_abandoned

            clear_all_steers(thread_id)
            if isinstance(task, asyncio.Future) and task.get_loop() is asyncio.get_running_loop():
                await cancel_and_wait(task, what="stopped chat turn")
            await stop_task_and_children(thread_id, reason="cancelled")
            # A router serving chat without a graph has no checkpoint to mark.
            graph_inst = _get_graph()
            recorded = graph_inst is None or await mark_turn_abandoned(thread_id, graph_inst, stop=True)
            # A card of a stopped turn asks about nothing any more; left
            # pending, the page drew it again and its turn as waiting. Before
            # the mark, while the row is still the open turn's.
            from kazma_ui.turn_runtime import resolve_session_id

            session_id = session_id or await asyncio.to_thread(resolve_session_id, thread_id)
            waiting = await asyncio.to_thread(thread_has_live_gate, thread_id)
            if waiting and not _stopped_turn:  # a restart since it asked: its row names it
                _stopped_turn = await asyncio.to_thread(resolve_reply_turn, thread_id, session_id)
            if task is not None or _stopped_turn:
                from kazma_ui.hitl_gate_bridge import abort_thread_hitl

                await abort_thread_hitl(thread_id, session_id=session_id)  # never raises
                answer["turn_id"] = _stopped_turn
                answer["stopped"] = await asyncio.to_thread(
                    mark_reply_stopped, session_id, thread_id, _stopped_turn)
            if not recorded:
                return {**answer, "warning": "stop_not_recorded"}
        logger.info(
            "[SSE] Stop requested for thread=%s -> %s",
            thread_id[:12] if thread_id else "?", "cancelled" if task else "no active turn",
        )
        return answer

    @r.get("/api/chat/capacity")
    async def chat_capacity(session_id: str = "", thread_id: str = "") -> dict[str, Any]:
        """Live budget + YOLO snapshot for the composer capacity bar.

        A chat of the caller's answers its own snapshot, ``draft: false``.
        Any other id -- a new chat before its first message, another
        person's or another space's chat, an id that exists nowhere -- is
        answered alike, byte for byte: the snapshot every new chat starts
        with, ``draft: true``, which reads no chat's records. So ``draft``
        means only "nothing is saved here that the caller can see"; it never
        says a chat is new, and nothing decides memory, access or identity
        by it. ``ok: false`` is a request that cannot be answered: no id or
        an id no chat can have, a request bound to no space once Spaces is
        enforced (read nothing), or a store that cannot be read.
        """
        sid = (session_id or "").strip()
        asked_thread = (thread_id or "").strip()
        if not sid and not asked_thread:
            return {"ok": False, "reason": "missing_session"}
        if _chat_id_malformed(sid) or _chat_id_malformed(asked_thread):
            return {"ok": False, "reason": "invalid_session"}
        if _bound_to_no_space():
            return {"ok": False, "reason": "no_space"}
        import sqlite3

        from kazma_core.agent.capacity_commands import draft_capacity, snapshot_capacity
        from kazma_core.config_availability import ConfigStoreUnavailableError
        from kazma_core.errors import described_error

        from kazma_ui.thread_ownership import OwnershipUnknown

        try:
            # strict: an outage is never read as "not the caller's chat",
            # which would answer a draft.
            tid = await resolve_caller_thread(sid, asked_thread, store=_get_store(), strict=True)
            # Long-task and YOLO settings reads: off the loop.
            if tid:
                snap = await asyncio.to_thread(snapshot_capacity, tid)
            else:
                snap = await asyncio.to_thread(draft_capacity)
        except (OwnershipUnknown, ConfigStoreUnavailableError, sqlite3.Error, OSError) as exc:
            # The chat store (whose chat it is), or the settings (Postgres
            # away, or the SQLite file), could not be read.
            info = described_error("The capacity bar could not be read", exc, level=logging.WARNING)
            return {"ok": False, "reason": "unavailable", "ref": info.ref}
        snap["ok"] = True
        snap["session_id"] = sid
        return snap

    # ── Steer: inject info into a RUNNING turn (/steer, /steer!) ──────
    @r.post("/api/chat/steer")
    async def steer_chat_turn(request: Request) -> Any:
        """Soft/hard-steer an in-progress turn without cancelling it.

        Body: ``{"session_id": ..., "thread_id"?: ..., "text": "...",
        "mode": "soft"|"hard"}``.

        * **soft** (default): buffer the note; the supervisor drains it on the
          next iteration and folds it into the LLM call. Returns ``{ok: true}``.
        * **hard**: pause the running turn at the next supervisor entry via a
          LangGraph ``interrupt()``, inject the note as a first-class message,
          and resume. Returns JSON immediately (same contract as
          ``POST /api/approve``); tokens arrive on the journal attach. If the
          turn is finalizing and the pause isn't reached within ~12s, demotes
          to soft.

        Requires an active turn on the thread; otherwise returns
        ``{ok: false, reason: "no_active_task"}``.
        """
        try:
            payload = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        session_id = str(payload.get("session_id") or "")
        # Only a thread the caller owns (audit 2026-09-22): these used to act
        # on any thread id in the body, and abort wrote into its graph state.
        thread_id = await resolve_caller_thread(
            session_id, str(payload.get("thread_id") or ""), store=_get_store()
        )
        text = str(payload.get("text") or "").strip()
        mode = str(payload.get("mode") or "soft").strip().lower()
        if mode not in ("soft", "hard"):
            mode = "soft"
        if not thread_id or not text:
            return {"ok": False, "reason": "missing_session_or_text"}

        graph_inst = _get_graph()
        _paused = False
        if not is_turn_running(thread_id):
            # HITL / hard-steer interrupt: the prompt stream has finished but
            # the task is still the user's — allow steer instead of "no task".
            try:
                from kazma_core.agent.long_task import resolve_turn_budgets

                _rec = int((await asyncio.to_thread(resolve_turn_budgets, thread_id))["recursion_limit"])
                _cfg = {
                    "configurable": {"thread_id": thread_id, "checkpoint_ns": ""},
                    "recursion_limit": _rec,
                }
                _snap = await graph_inst.aget_state(_cfg)
                _paused = bool(getattr(_snap, "next", None))
            except Exception:
                _paused = False
            if not _paused:
                return {"ok": False, "reason": "no_active_task"}

        from kazma_core.agent.steer import (
            has_hard_steer,
            is_hard_steer_interrupt,
            withdraw_hard_steer,
            push_hard_steer,
            push_soft_steer,
        )

        # Only the turn's own asker steers it, soft or hard, running or paused
        # (Spaces S2-05 second review): refused before anything is saved or
        # queued, with a line saying whose turn it is. A hard steer's resume
        # below runs the turn on as this asker.
        _steer_whose = await _hard_steer_whose(thread_id, text)
        if isinstance(_steer_whose, dict):
            return _steer_whose

        async def record_steer() -> None:
            # Durable transcript so the user can see / edit the steer after refresh.
            # Marked a steer: it never opens a turn (whose turn it is reads the
            # row that did, ``hitl_answerers._turn_author``).
            try:
                if session_id:
                    _label = "/steer! " if mode == "hard" else "/steer "
                    # With its time, as every row: what was said here is told by it
                    # in a chat moved from another space (S2-12).
                    _steer_row = _reply_sink.authored({"role": "user", "content": _label + text, "steer": True,
                                                       "ts": datetime.now(UTC).isoformat()})
                    # AUD-052: read, append and write under the session's
                    # transaction (and off the loop: the read was on it).
                    await asyncio.to_thread(
                        _mutate_session,
                        session_id,
                        lambda sess: sess.messages.append(_steer_row),
                    )
            except Exception:
                logger.debug("[SSE] persist steer transcript failed", exc_info=True)

        async def queue_for_next_step() -> dict[str, Any]:
            _taken = await _steer_chat_task(thread_id, text, "steer")
            if isinstance(_taken, dict):
                return _taken
            if not _taken:
                if not _paused and not is_turn_running(thread_id):
                    return {"ok": False, "reason": "no_active_task"}
                push_soft_steer(thread_id, text)
            await record_steer()
            logger.info(
                "[SSE] soft steer queued thread=%s paused=%s demoted=%s",
                thread_id[:12], _paused, mode == "hard",
            )
            return {
                "ok": True,
                "mode": "soft",
                "demoted": mode == "hard",
            }

        if mode == "soft" or (_paused and not is_turn_running(thread_id)):
            return await queue_for_next_step()
        if has_hard_steer(thread_id):
            return {"ok": False, "reason": "steer_pending"}

        # ── hard steer: queue, wait for the interrupt, then resume ──
        # The turn goes on as its asker (checked above, before the save).
        item = push_hard_steer(thread_id, text)
        if item is None:
            return {"ok": False, "reason": "missing_session_or_text"}
        graph_inst = _get_graph()
        try:
            from kazma_core.agent.long_task import resolve_turn_budgets

            _rec = int((await asyncio.to_thread(resolve_turn_budgets, thread_id))["recursion_limit"])
        except Exception:
            _rec = 100
        config = {
            "configurable": {"thread_id": thread_id, "checkpoint_ns": ""},
            "recursion_limit": _rec,
        }
        # Poll up to ~12s for the supervisor to reach the hard_steer interrupt.
        # The running turn's pump exhausts when interrupt() fires, so
        # is_turn_running flips to False; the authoritative signal is the
        # hard_steer payload on aget_state().
        paused_text: str | None = None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            try:
                snap = await graph_inst.aget_state(config)
            except Exception as exc:  # noqa: BLE001 — poll must not crash
                logger.debug("[SSE] steer poll aget_state failed: %s", exc)
                break
            paused_text = is_hard_steer_interrupt(snap)
            if paused_text is not None:
                break
            # Turn finished without pausing (ran to END) → give up cleanly.
            if not getattr(snap, "next", None):
                break
            await asyncio.sleep(0.2)

        if paused_text is None:
            # Never reached the pause (finalizing / long tool) — demote to
            # soft so the note isn't lost, and tell the client honestly.
            if not withdraw_hard_steer(thread_id, item):
                return {"ok": False, "reason": "no_active_task"}
            return await queue_for_next_step()
        if paused_text != item.text or item.settled.is_set():
            withdraw_hard_steer(thread_id, item)
            return {"ok": False, "reason": "steer_pending"}

        # Resume into the journal — same JSON command as /api/approve.
        # A second graph SSE here is the dual-tail class (client never
        # consumed the steer body; cancelling it raced the shielded invoke).
        logger.info("[SSE] hard steer resuming thread=%s", thread_id[:12])
        from kazma_core.safety.commitment.resume import build_resume_command

        from kazma_ui.active_turns import register_turn
        from kazma_ui.reply_sink import resolve_reply_turn as _resolve_steer_turn
        from kazma_ui.sse_chat._streaming import (
            _drive_graph_to_journal,
        )

        resume_input = build_resume_command(action="apply")
        _steer_turn = await asyncio.to_thread(_resolve_steer_turn, thread_id, session_id)
        from kazma_ui.hitl_answerers import as_the_asker

        with as_the_asker(_steer_whose):
            _steer_task = asyncio.create_task(
                _drive_graph_to_journal(
                    graph_inst,
                    resume_input,
                    config,
                    thread_id=thread_id,
                    session_id=session_id,
                    reply_turn_id=_steer_turn,
                )
            )
        register_turn(thread_id, _steer_task)
        mark_thread_unpaused(thread_id)
        # Starting a journal reader does not prove delivery. The resumed
        # supervisor signals the pop. A failed drive wakes us too.
        _steer_task.add_done_callback(lambda _: item.settled.set())
        try:
            async with asyncio.timeout(max(0.0, deadline - time.monotonic())):
                await item.settled.wait()
        except TimeoutError:
            logger.warning("[SSE] hard steer delivery could not be confirmed")
        if not item.taken:
            withdraw_hard_steer(thread_id, item)
            return {"ok": False, "reason": "steer_not_delivered"}
        await record_steer()
        return {
            "ok": True,
            "mode": "hard",
            "thread_id": thread_id,
            "turn_id": _steer_turn,
            "running": True,
        }

    # ── Abort: cancel + abandon the running task (/abort) ────────────
    @r.post("/api/chat/abort")
    async def abort_chat_turn(request: Request) -> dict[str, Any]:
        """Cancel the in-flight turn AND mark it abandoned.

        Both controls prevent automatic restart. Abort also rewinds memory
        and scrubs the task record, while Stop keeps the plan and its progress.

        Body: ``{"session_id": ...}`` (or ``{"thread_id": ...}``).
        """
        try:
            payload = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        session_id = str(payload.get("session_id") or "")
        # Only a thread the caller owns (audit 2026-09-22): these used to act
        # on any thread id in the body, and abort wrote into its graph state.
        thread_id = await resolve_caller_thread(
            session_id, str(payload.get("thread_id") or ""), store=_get_store()
        )
        if not thread_id:
            return {"ok": False, "reason": "missing_session"}

        # Only the turn's asker or an owner of the space (Spaces S2-05 second
        # review); anyone else is told whose turn it is.
        _abort_refused = await _turn_control(thread_id, _get_graph(), "stop")
        if _abort_refused is not None:
            return {"ok": False, **_abort_refused}
        from kazma_ui.turn_abort import abort_turn

        return await abort_turn(thread_id, _get_graph(), session_id=session_id)

    return r
