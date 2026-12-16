"""Kazma Dashboard — FastAPI route for observability dashboard.

Provides a local web UI at /dashboard showing real-time traces, costs,
metrics, and circuit breaker status with auto-refresh.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from kazma_ui.auth import require_admin

if TYPE_CHECKING:
    from kazma_core.cost_breaker import CostCircuitBreaker
    from kazma_core.tracing import KazmaTracer
    from kazma_gateway.gateway import SessionStore
    from kazma_gateway.stores.checkpoint import CheckpointManager

logger = logging.getLogger(__name__)

__all__ = [
    "clear_all_sessions",
    "dashboard",
    "dashboard_status",
    "delete_session",
    "list_sessions",
    "router",
    "set_dashboard_context",
    "set_templates",
]

router = APIRouter(tags=["dashboard"])

# Start with a fallback templates instance (gets English defaults from the
# i18n Jinja2 patch).  ``create_app()`` will replace this with the shared
# app-level instance via ``set_templates()`` so the dashboard uses the
# correct per-request language globals.
_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))


def set_templates(tmpl: Jinja2Templates) -> None:
    """Replace the module-level templates instance with the app's shared one.

    Called by ``create_app()`` after building the main Jinja2Templates so
    that the dashboard route renders with the correct per-request i18n
    globals (t, lang, dir) instead of its own isolated instance.
    """
    global templates
    templates = tmpl

_tracer: KazmaTracer | None = None
_cost_breaker: CostCircuitBreaker | None = None
_checkpoint_manager: CheckpointManager | None = None
_session_store: SessionStore | None = None

# Sentinel so callers can update a subset of globals without clobbering the
# others (e.g. _on_startup sets only checkpoint_manager). Using None for both
# "not provided" and "clear to None" would wipe tracer/session_store on the
# second partial call — which is exactly the bug that left Session Management
# always empty.
_UNSET: Any = object()


def set_dashboard_context(
    tracer: Any = _UNSET,
    cost_breaker: Any = _UNSET,
    checkpoint_manager: Any = _UNSET,
    session_store: Any = _UNSET,
) -> None:
    """Set the tracer, cost breaker, checkpoint manager, and session store for the dashboard.

    Only arguments explicitly passed are updated; omitted arguments preserve
    their existing value. Pass ``None`` explicitly to clear one.
    """
    global _tracer, _cost_breaker, _checkpoint_manager, _session_store
    if tracer is not _UNSET:
        _tracer = tracer
    if cost_breaker is not _UNSET:
        _cost_breaker = cost_breaker
    if checkpoint_manager is not _UNSET:
        _checkpoint_manager = checkpoint_manager
    if session_store is not _UNSET:
        _session_store = session_store


def get_dashboard_context() -> dict[str, Any]:
    """What :func:`set_dashboard_context` last set, as its keyword arguments.

    The test suite restores it after every test: an app built by one test
    left its gateway session store here, and the next test that deleted a
    session opened that store's aiosqlite connection -- whose thread kept the
    process from ever exiting (2026-09-27).
    """
    return {
        "tracer": _tracer,
        "cost_breaker": _cost_breaker,
        "checkpoint_manager": _checkpoint_manager,
        "session_store": _session_store,
    }


def _get_trace_data() -> list[dict[str, Any]]:
    """Get recent traces from the in-memory store, formatted for the template."""
    from kazma_core.tracing import get_trace_store, shown_space, view

    traces = []
    # The bound space's traces once Spaces is enforced (S1-22).
    for entry in reversed(view(get_trace_store(), 50, shown_space())[0]):  # newest first
        t = time.strftime("%H:%M:%S", time.localtime(entry.timestamp))
        # A status is a status badge (dashboard.js prependTraceRow keeps the
        # same map): an error was the sky-blue "premium" tier badge.
        badge_class = {
            "success": "badge-success",
            "error": "badge-danger",
            "warning": "badge-warning",
        }.get(entry.status, "badge-neutral")

        traces.append(
            {
                "time": t,
                "trace_type": entry.trace_type,
                "label": entry.label,
                "status": entry.status,
                "badge_class": badge_class,
                "duration_ms": f"{entry.duration_ms:.0f}",
                "tokens": entry.tokens,
                "cost": f"${entry.cost:.4f}",
                "details": entry.details,
            }
        )
    return traces


def _format_uptime(uptime_seconds: float) -> str:
    """Human-readable process uptime for the dashboard card."""
    secs = max(0, int(uptime_seconds))
    if secs < 60:
        return f"{secs}s"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m"
    hours = mins // 60
    rem_m = mins % 60
    if hours < 48:
        return f"{hours}h {rem_m}m"
    days = hours // 24
    rem_h = hours % 24
    return f"{days}d {rem_h}h"


def _cost_text(cost: float, unpriced: int) -> str:
    """The Total cost card's text: "—" when every call's price is unknown,
    "≥ $x" when some are, else "$x". It showed $0.0000 over calls of a model
    with no known price (live 2026-11-15), the one card AGENTS.md §60 says
    never does; static/js/dashboard.js ``costText`` is the same rule."""
    if unpriced and not cost:
        return "—"
    return ("≥ " if unpriced else "") + f"${cost:.4f}"


def _budget(total_cost: float) -> dict[str, Any] | None:
    """The install's cost budget against what was spent: ``{"current", "max",
    "headroom", "is_halted", "silence_remaining"}``, None with no breaker. It
    is the admin's to see: the caller asks. ``current`` is what the Total cost
    card shows, so the headroom beside it is that card's own: the Uptime card
    showed the breaker's, and the two disagreed."""
    if not _cost_breaker:
        return None
    status = _cost_breaker.status()
    # The breaker may not have counted yet what the trace store holds.
    current = max(float(status.get("current_cost") or 0.0), total_cost)
    top = float(status.get("max_cost") or 0.0)
    return {
        "current": current,
        "max": top,
        "headroom": max(0.0, top - current),
        "is_halted": bool(status.get("is_halted")),
        "seconds_since_user": status.get("seconds_since_user", 0.0),
        "silence_remaining": _safe_silence(status.get("silence_remaining")),
    }


def _budget_line(budget: dict[str, Any] | None, translate: Any) -> str:
    """The line under Total cost: what is left of the budget, or that it is
    over or halted; "" with no budget. ``static/js/dashboard.js``
    ``budgetLine`` is the same rule."""
    if budget is None:
        return ""
    if budget["is_halted"]:
        return str(translate("dashboard.halted_spent", amount=f"{budget['current']:.4f}"))
    if budget["silence_remaining"] is not None:  # over: the halt is counted down
        return str(translate("dashboard.over_budget", seconds=f"{budget['silence_remaining']:.0f}"))
    return str(translate("dashboard.headroom_remaining", amount=f"{budget['headroom']:.4f}"))


def _get_metrics() -> dict[str, Any]:
    """Get aggregate metrics from the in-memory TraceStore.

    Returns **numeric** totals for cost/tokens/calls so the dashboard JS can
    format them (legacy string forms like ``"$0.12"`` / ``"1,234"`` broke
    ``Number()`` and painted NaN/0 on refresh).
    """
    from kazma_core.tracing import get_trace_store, shown_space

    store, shown = get_trace_store(), shown_space()
    # The bound space's totals once Spaces is enforced (S1-22).
    stats = store.stats() if shown is None else store.stats(shown)
    uptime_s = float(stats.get("uptime_seconds") or 0)
    return {
        "total_cost": float(stats.get("total_cost") or 0.0),
        "total_tokens": int(stats.get("total_tokens") or 0),
        "total_llm_calls": int(stats.get("total_llm_calls") or 0),
        "unpriced_llm_calls": int(stats.get("unpriced_llm_calls") or 0),
        "total_tool_calls": int(stats.get("total_tool_calls") or 0),
        "total_traces": int(stats.get("total_traces") or 0),
        "uptime_seconds": uptime_s,
        "uptime": _format_uptime(uptime_s),
    }


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    """Render observability dashboard with traces, costs, and metrics."""
    from kazma_ui.i18n import current_language, make_translator

    _ = make_translator(current_language())

    breaker_status = _("dashboard.breaker_ok")
    breaker_color = "text-success"

    raw_metrics = _get_metrics()
    budget = _budget(raw_metrics["total_cost"]) if require_admin(request) is None else None
    cost_current = budget["current"] if budget else raw_metrics["total_cost"]
    if budget and budget["is_halted"]:
        breaker_status = _("dashboard.breaker_halted")
        breaker_color = "text-error"
    elif budget and budget["headroom"] <= 0:
        breaker_status = _("dashboard.breaker_warning")
        breaker_color = "text-warning"

    tracing_backend = "console"
    if _tracer:
        tracing_backend = _tracer.backend.value

    # Template expects display strings for some fields (legacy SSR)
    metrics_ssr = {
        **raw_metrics,
        "total_cost": f"${raw_metrics['total_cost']:.4f}",
        "total_tokens": f"{raw_metrics['total_tokens']:,}",
    }

    active_model = ""
    active_provider = ""
    try:
        from kazma_core.model_registry import get_model_registry

        prof = get_model_registry().get_active_profile() or {}
        active_model = str(prof.get("model") or "")
        active_provider = str(prof.get("provider") or "")
    except Exception:
        pass

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "cost_text": _cost_text(cost_current, raw_metrics["unpriced_llm_calls"]),
            "budget_line": _budget_line(budget, _),
            "breaker_status": breaker_status,
            "breaker_color": breaker_color,
            "tracing_backend": tracing_backend,
            "traces": _get_trace_data(),
            "metrics": metrics_ssr,
            "active_model": active_model,
            "active_provider": active_provider,
            "active_page": "dashboard",
            # A bell or chat link to one incident (/dashboard?incident=inc_...):
            # the Runs card scrolls to it. Only an incident id shape passes.
            "focus_incident": _incident_param(request.query_params.get("incident", "")),
        },
    )


def _incident_param(value: str) -> str:
    """*value* when it is an incident id (``inc_`` and 12 hex digits), else ""."""
    import re

    return value if re.fullmatch(r"inc_[0-9a-f]{12}", value or "") else ""


def _safe_silence(sr: Any) -> float | None:
    """Convert float('inf') to None for JSON safety."""
    if sr is None:
        return None
    if isinstance(sr, float) and (sr == float("inf") or sr == float("-inf")):
        return None
    return round(float(sr), 2)


@router.get("/api/dashboard/status")
def dashboard_status(request: Request) -> JSONResponse:
    """JSON endpoint for dashboard status (for AJAX refresh)."""
    status: dict[str, Any] = {
        "tracing_backend": "console",
    }

    if _tracer:
        status["tracing_backend"] = _tracer.backend.value

    status["metrics"] = _get_metrics()
    budget = _budget(status["metrics"]["total_cost"]) if require_admin(request) is None else None
    # No budget to show: what was spent, and nothing made up beside it.
    status["cost"] = ({key: budget[key] for key in ("current", "max", "headroom")} if budget
                      else {"current": status["metrics"]["total_cost"]})
    status["circuit_breaker"] = ({key: budget[key] for key in ("is_halted", "seconds_since_user", "silence_remaining")}
                                 if budget else {})

    status["traces"] = _get_trace_data()

    # Active LLM profile chip (reliability sprint 2)
    try:
        from kazma_core.model_registry import get_model_registry

        prof = get_model_registry().get_active_profile() or {}
        status["active_model"] = str(prof.get("model") or "")
        status["active_provider"] = str(prof.get("provider") or "")
    except Exception:
        status["active_model"] = ""
        status["active_provider"] = ""

    return JSONResponse(status)


# ══════════════════════════════════════════════════════════════════════════
@router.get("/api/dashboard/answer-quality")
def answer_quality_status(request: Request) -> JSONResponse:
    """Admin-only structural signals, never answer text or human grades."""
    if (denied := require_admin(request)) is not None:
        return denied
    from kazma_core.observability.answer_quality import snapshot

    from kazma_ui.turn_runtime import resolve_session_id

    result = snapshot()
    for row in result["recent"]:
        row["session_id"] = resolve_session_id(row["thread_id"])
        # No chat holds the thread any more: the page says so (plan I: five
        # of thirteen live rows had no link and no word why).
        row["chat_deleted"] = not row["session_id"]
    return JSONResponse(result)


#: A range's span and its bucket, in seconds: 12 five-minute bars for the
#: hour, 24 hourly bars for the day, 28 six-hour bars for the week.
_USAGE_RANGES: dict[str, tuple[int, int]] = {
    "hour": (3600, 300),
    "day": (86400, 3600),
    "week": (7 * 86400, 6 * 3600),
}


@router.get("/api/dashboard/usage")
def usage_over_time(request: Request, range: str = "hour") -> JSONResponse:  # noqa: A002
    """Tokens and cost per bucket from the per-call LLM ledger.

    The charts drew the process's running totals sampled by the open page
    (2026-10-22); this is what was actually spent, when, across restarts.
    """
    if (denied := require_admin(request)) is not None:
        return denied
    from datetime import UTC, datetime

    from kazma_core.observability.llm_ledger import usage_series

    span, step = _USAGE_RANGES.get(range, _USAGE_RANGES["hour"])
    now = datetime.now(UTC).timestamp()
    end = (int(now) // step + 1) * step  # the current bucket included
    until = datetime.fromtimestamp(end, UTC)
    since = datetime.fromtimestamp(end - span, UTC)
    buckets = usage_series(since, until, step)
    if buckets is None:
        return JSONResponse({"available": False})
    return JSONResponse({
        "available": True,
        "range": range if range in _USAGE_RANGES else "hour",
        "bucket_seconds": step,
        "buckets": buckets,
        "totals": {
            "tokens": sum(b["tokens"] for b in buckets),
            "cost": sum(b["cost"] for b in buckets),
            "calls": sum(b["calls"] for b in buckets),
            # Calls with no known price: not in "cost" (kazma_core.model_prices).
            "unpriced": sum(b.get("unpriced", 0) for b in buckets),
        },
    })


@router.get("/api/dashboard/spend-by-person")
def spend_by_person_today(request: Request) -> JSONResponse:
    """What each person's model calls cost today, for the admin (Spaces
    S1-22, N11: spend and counts per person, never a title or a text).

    "Today" is the daily limit's day (midnight in the operator's zone). An
    entry names the person (``name``, from the identity store) or, for the
    calls that name nobody, ``kazma`` (Kazma's own work, and calls recorded
    before calls named their person). ``available`` False when the ledger
    cannot be read."""
    if (denied := require_admin(request)) is not None:
        return denied
    from kazma_core.agent.turn_token_budget import _local_midnight
    from kazma_core.cron.scheduler import resolve_cron_zone
    from kazma_core.observability.llm_ledger import spend_by_person

    zone, _zone_name = resolve_cron_zone()
    rows = spend_by_person(_local_midnight(zone))
    if rows is None:
        return JSONResponse({"available": False})
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, spaces_enforced

    names = _account_names()
    return JSONResponse({"available": True, "enforced": spaces_enforced(), "people": [
        {**{k: row[k] for k in ("calls", "tokens", "cost", "unpriced", "spaces")},
         "kazma": not row["asker"], "owner": row["asker"] == OWNER_ACCOUNT_ID,
         "name": names.get(row["asker"], row["asker"])}
        for row in rows
    ]})


def _account_names() -> dict[str, str]:
    """``account id -> the name the admin knows them by``. Blocking."""
    from kazma_core.spaces import identity

    try:
        accounts = identity.list_accounts()
    except identity.IdentityUnavailable:
        return {}
    return {str(a.get("id") or ""): str(a.get("name") or a.get("username") or a.get("id") or "")
            for a in accounts}


@router.get("/api/dashboard/spend-today")
def spend_today(request: Request) -> JSONResponse:
    """What today's model calls cost, against the daily limit (plan E1).

    "Today" starts at midnight in the operator's zone, the day the daily
    cost limit counts. ``available`` is False when the per-call ledger is
    off or cannot be read: the card then says so, never "$0".
    """
    if (denied := require_admin(request)) is not None:
        return denied
    from kazma_core.agent.turn_token_budget import (
        daily_cost_limit_setting,
        daily_spend,
        turn_token_budget_setting,
    )

    spend = daily_spend()
    limit = daily_cost_limit_setting()
    budget = turn_token_budget_setting()
    return JSONResponse({
        "available": bool(spend.get("measured")),
        "reason": spend.get("reason"),
        "cost": spend.get("cost", 0.0),
        "tokens": spend.get("tokens", 0),
        "calls": spend.get("calls", 0),
        "unpriced": spend.get("unpriced", 0),
        "date": spend.get("date"),
        "zone": spend.get("zone"),
        "limit_usd": limit["usd"],
        "turn_token_budget": budget["tokens"],
    })


# ══════════════════════════════════════════════════════════════════════════
# Session Management API
# ══════════════════════════════════════════════════════════════════════════


def _chats_by_thread() -> dict[str, dict[str, Any]]:
    """Every chat of the caller's tenant, archived and empty ones included,
    keyed by its thread. Blocking store reads: callers run it in a thread."""
    from kazma_ui.thread_ownership import chats_by_thread

    return chats_by_thread()


def _delete_chats_of_thread(thread_id: str) -> list[str]:
    """Delete every chat whose thread or id is *thread_id*. Blocking.

    Returns the ids it deleted under (the thread id among them): the keys the
    chat's Time Travel steps are stored under.
    """
    from kazma_ui.session_manager import get_session_manager

    sm = get_session_manager()
    doomed = {thread_id} | {
        s.session_id
        for s in sm.list_all(include_archived=True, include_empty=True, prune_empty=False)
        if thread_id in (s.thread_id, s.session_id)
    }
    for session_id in doomed:
        sm.delete(session_id)
    # One the list does not hold (it reads the newest): its thread is this one.
    while (left := sm.get_by_thread_id(thread_id)) is not None and left.session_id not in doomed:
        doomed.add(left.session_id)
        sm.delete(left.session_id)
    return sorted(doomed)


@router.get("/api/sessions")
async def list_sessions(request: Request, limit: int = 50) -> JSONResponse:
    """The checkpointed threads, newest activity first, each with its chat.

    A thread's title, platform and message count come from the chat it
    belongs to (``kazma_chat_sessions``): the rows used to be enriched from
    the gateway's five-minute session cache and the checkpoint's own blob,
    so on the live install every row read "unknown / anonymous / 0 / -"
    (2026-09-28). A thread no chat owns (a deleted chat's leftovers, a
    worker's run) has an empty ``session_id`` and no title.

    Returns ``{"sessions": [...], "count": n}``; each row has ``thread_id``,
    ``checkpoint_id``, ``steps`` (checkpoints kept), ``last_activity``,
    ``session_id``, ``title``, ``platform``, ``message_count`` (``None``
    when unknown) and ``archived``.
    """
    # Every thread, every tenant: this is the instance's checkpoint store, so
    # it is an admin view. It used to be open to any role — a viewer could list
    # every thread and an operator could delete one or clear them all (audit
    # 2026-09-22). platform_rbac lists /api/sessions as admin-only as well.
    if (denied := await asyncio.to_thread(require_admin, request)) is not None:
        return denied
    if not _checkpoint_manager:
        return JSONResponse({"sessions": [], "error": "CheckpointManager not initialized"})

    try:
        checkpoints = await _checkpoint_manager.list_checkpoints(limit=limit)
        try:
            chats = await asyncio.to_thread(_chats_by_thread)
        except Exception:
            logger.warning("[Dashboard] chat list unavailable for the session table", exc_info=True)
            chats = {}

        sessions = []
        for cp in checkpoints:
            thread_id = str(cp.get("thread_id") or "")
            chat = chats.get(thread_id) or {}
            count = chat.get("message_count") if chat else cp.get("message_count")
            sessions.append({
                "thread_id": thread_id,
                "checkpoint_id": str(cp.get("checkpoint_id") or ""),
                "steps": int(cp.get("steps") or 0),
                "last_activity": str(cp.get("last_activity") or ""),
                "session_id": str(chat.get("session_id") or ""),
                "title": str(chat.get("title") or ""),
                "platform": str(chat.get("platform") or ""),
                "message_count": count,
                "archived": bool(chat.get("archived")),
            })

        return JSONResponse({"sessions": sessions, "count": len(sessions)})
    except Exception:
        logger.exception("Failed to list sessions")
        return JSONResponse({"sessions": [], "error": "Internal error"}, status_code=500)


@router.delete("/api/sessions/{thread_id}")
async def delete_session(request: Request, thread_id: str) -> JSONResponse:
    """Delete all checkpoints for a specific thread.
    
    Args:
        thread_id: The thread ID to delete.
    
    Returns:
        JSONResponse with deletion result:
        {"deleted": bool, "thread_id": str, "message": str}
    """
    # Every thread, every tenant: this is the instance's checkpoint store, so
    # it is an admin view. It used to be open to any role — a viewer could list
    # every thread and an operator could delete one or clear them all (audit
    # 2026-09-22). platform_rbac lists /api/sessions as admin-only as well.
    if (denied := await asyncio.to_thread(require_admin, request)) is not None:
        return denied
    if not _checkpoint_manager:
        return JSONResponse({"deleted": False, "error": "CheckpointManager not initialized"}, status_code=500)
    
    # A thread of another space is not this space's to delete (Spaces S1-08):
    # it reads as a thread that is not there.
    from kazma_core.spaces import threads as _threads

    if await asyncio.to_thread(_threads.thread_refusal, thread_id):
        return JSONResponse(
            {"deleted": False, "thread_id": thread_id, "error": "not_found"}, status_code=404
        )
    # The chat's opener or an owner of the space deletes it, never while
    # another member's turn runs or waits: the rule the chat page's delete
    # asks (the review of 3da533662). Once Spaces is enforced; an admin who is
    # only a member of a shared space is not its owner.
    from kazma_ui.sse_chat import _turn_control

    refused = await _turn_control(thread_id, None, "reset",
                                  active=await asyncio.to_thread(_turn_runs_or_waits, thread_id))
    if refused is not None:
        outage = refused["reason"] == "identity_unavailable"
        return JSONResponse({"deleted": False, "thread_id": thread_id, "error": refused["reason"],
                             "message": refused["message"]},
                            status_code=503 if outage else 403,
                            headers={"Retry-After": "5"} if outage else None)

    try:
        # What the thread's chat had running or waiting ends before its
        # state goes (chat_runs_end: a turn waiting on an approval stayed
        # open with nothing running it, and was paged stuck).
        from kazma_ui.chat_runs_end import end_chat_runs

        await end_chat_runs(thread_id, reason="chat_deleted")
        # Postgres checkpointers reject the SQLite '?' placeholder. The
        # saver's own delete knows the dialect and the related tables.
        if hasattr(_checkpoint_manager, "adelete_thread"):
            # The thread's checkpoint-mutation lock (Time Travel TT-04).
            from kazma_ui.thread_locks import thread_mutation

            async with thread_mutation(thread_id):
                await _checkpoint_manager.adelete_thread(thread_id)
        else:
            conn = _checkpoint_manager.conn if hasattr(_checkpoint_manager, "conn") else None
            if not conn:
                return JSONResponse({"deleted": False, "error": "Database not initialized"}, status_code=500)
            await conn.execute(
                "DELETE FROM checkpoints WHERE thread_id = ?",
                (thread_id,),
            )
            await conn.commit()

        # Gateway platform SessionStore (chat_id mapping)
        try:
            if _session_store is not None:
                await _session_store.delete(thread_id)
        except Exception as exc:
            logger.debug("gateway session store delete skipped: %s", exc)

        # The chat the thread belongs to (web and platform ids alike). Store
        # writes: off the event loop.
        chat_keys = [thread_id]
        leftovers = False
        try:
            chat_keys = await asyncio.to_thread(_delete_chats_of_thread, thread_id)
            from kazma_ui.chat_delete import end_chat

            for key in chat_keys:
                end_chat(key, thread_id)
        except Exception as exc:
            leftovers = True
            logger.warning(
                "[dashboard] the checkpoints of %s were deleted, but its chat was NOT (%s)",
                thread_id, type(exc).__name__, exc_info=True,
            )

        # Its Time Travel steps go with it, under every key it had (§12 G,
        # TT-05), as the chat page's delete does: they are copies of the chat.
        # This route left them in snapshots.db (audit 2026-10-26 AUD-055). Off
        # the loop: the process recorder is a loop-stall helper (§12 K).
        import sqlite3

        from kazma_core.time_travel import SnapshotStoreError, forget_thread_snapshots

        try:
            await asyncio.to_thread(forget_thread_snapshots, [thread_id, *chat_keys])
        except (SnapshotStoreError, sqlite3.Error, OSError):
            leftovers = True
            logger.warning(
                "[dashboard] %s deleted, but its saved steps were NOT", thread_id, exc_info=True
            )
        if not leftovers:
            # The thread's space record goes last, once nothing of the chat
            # is left: while a copy remains, the record keeps it in its space.
            # A thread no chat had (a worker's run) ends with nothing: it is
            # released, and its next run is recorded again.
            gone = _threads.forget_thread if _threads.thread_ended(thread_id) else _threads.release_thread
            try:
                await asyncio.to_thread(gone, thread_id)
            except (sqlite3.Error, OSError):
                logger.warning(
                    "[dashboard] the space record of thread %s was not removed", thread_id, exc_info=True
                )

        logger.info("Deleted session: %s (checkpoints + stores)", thread_id)
        return JSONResponse({
            "deleted": True,
            "thread_id": thread_id,
            "message": f"Session {thread_id} deleted successfully",
        })
    except Exception:
        logger.exception("Failed to delete session %s", thread_id)
        return JSONResponse({"deleted": False, "error": "Internal error"}, status_code=500)


def _turn_runs_or_waits(thread_id: str) -> bool:
    """Whether a turn of *thread_id* runs, or waits on an approval card (a
    live row of the gate registry: this router holds no graph). Only once
    Spaces is enforced; a registry that cannot be read counts as waiting.
    Blocking: the gate registry."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    from kazma_ui.sse_chat import is_turn_running

    if is_turn_running(thread_id):
        return True
    import sqlite3

    from kazma_core.safety.hitl_gates import live_gates

    try:
        return bool(live_gates(thread_id))
    except (sqlite3.Error, OSError):
        logger.warning("[dashboard] the approval cards of %s cannot be read", thread_id[:12], exc_info=True)
        return True


def _clear_all_refusal() -> JSONResponse | None:
    """Clear-all's refusal once Spaces is enforced: an owner of the bound
    space only (it clears every member's chats there). 503 with
    ``Retry-After`` when that cannot be read. Blocking: the identity store."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import bound_asker, current_scope, spaces_enforced

    if not spaces_enforced():
        return None
    scope = current_scope()
    person = bound_asker() or ""
    try:
        owner = bool(scope and person and identity.owns_space(person, scope.space_id))
    except identity.IdentityUnavailable:
        logger.warning("[dashboard] who owns the space cannot be read; clear-all refused", exc_info=True)
        return JSONResponse({"deleted": False, "error": "identity_unavailable"},
                            status_code=503, headers={"Retry-After": "5"})
    if owner:
        return None
    return JSONResponse({"deleted": False, "error": "not_an_owner"}, status_code=403)


@router.post("/api/sessions/clear-all")
async def clear_all_sessions(request: Request) -> JSONResponse:
    """Delete ALL checkpointed sessions.
    
    WARNING: This is a destructive operation. Use with caution.
    
    Returns:
        JSONResponse with deletion result:
        {"deleted": bool, "count": int, "message": str}
    """
    # Every thread, every tenant: this is the instance's checkpoint store, so
    # it is an admin view. It used to be open to any role — a viewer could list
    # every thread and an operator could delete one or clear them all (audit
    # 2026-09-22). platform_rbac lists /api/sessions as admin-only as well.
    if (denied := await asyncio.to_thread(require_admin, request)) is not None:
        return denied
    if not _checkpoint_manager:
        return JSONResponse({"deleted": False, "error": "CheckpointManager not initialized"}, status_code=500)
    # Once Spaces is enforced this clears every chat of the bound space,
    # every member's: only an owner of the space does (the review of
    # 3da533662).
    if (refused := await asyncio.to_thread(_clear_all_refusal)) is not None:
        return refused

    try:
        # What every chat cleared had running or waiting ends first
        # (chat_runs_end); once Spaces is enforced, the bound space's only.
        from kazma_core.spaces import threads as _threads

        from kazma_ui.chat_runs_end import end_every_chat_run

        await end_every_chat_run(reason="chat_cleared",
                                 mine=lambda thread_id: _threads.thread_refusal(thread_id) is None)
        if hasattr(_checkpoint_manager, "adelete_all_threads"):
            count = await _checkpoint_manager.adelete_all_threads()
        else:
            conn = _checkpoint_manager.conn if hasattr(_checkpoint_manager, "conn") else None
            if not conn:
                return JSONResponse({"deleted": False, "error": "Database not initialized"}, status_code=500)
            cursor = await conn.execute("SELECT COUNT(*) FROM checkpoints")
            count = (await cursor.fetchone())[0]
            await conn.execute("DELETE FROM checkpoints")
            await conn.commit()
        
        logger.warning("Cleared ALL sessions: %d checkpoints deleted", count)
        return JSONResponse({
            "deleted": True,
            "count": count,
            "message": f"Cleared {count} checkpoint(s)",
        })
    except Exception:
        logger.exception("Failed to clear all sessions")
        return JSONResponse({"deleted": False, "error": "Internal error"}, status_code=500)
