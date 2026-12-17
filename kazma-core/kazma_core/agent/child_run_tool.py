"""The ``wait_for_child_run`` tool and child-run completion notes (Spec §11).

A read-tier tool that waits for a background child run (``research``,
``crawl``, or ``swarm``) to finish, stamps the supervisor heartbeat every
interval, returns early when the parent task's ``stop_gen`` advances, and
records the child in ``task_ledgers.child_runs``.

No ``interrupt()`` is ever used for background work.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import threading
import time
from typing import Any, Callable, Awaitable

from kazma_core.agent.supervisor_watchdog import record_heartbeat
from kazma_core.agent.task_ledger import TaskLedger, get_ledger_store
from kazma_core.agent import task_runtime_config
from kazma_core.agent.tool_loop_breaker import STILL_RUNNING_PREFIX
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.spaces.threads import ThreadInAnotherSpace

logger = logging.getLogger(__name__)

__all__ = [
    "CHILD_RUN_KINDS",
    "deliver_child_run_end_note",
    "register_child_run_tool",
    "wait_for_child_run_impl",
]

CHILD_RUN_KINDS: tuple[str, ...] = ("research", "crawl", "swarm")
_VALID_KINDS = frozenset(CHILD_RUN_KINDS)

_MAX_TIMEOUT_S = 600.0
_POLL_INTERVAL_S = 1.0
_HEARTBEAT_EVERY_S = 10.0

_RESEARCH_TERMINAL = frozenset({"done", "partial", "error", "cancelled", "interrupted"})
# ``partial`` is a crawl's own ending too (``crawl_jobs._TERMINAL``): without
# it a wait on a crawl that ended partial never ended.
_CRAWL_TERMINAL = frozenset(
    {"completed", "partial", "done", "failed", "error", "cancelled", "interrupted", "stopped"}
)
_SWARM_ACTIVE = frozenset({"running", "pending"})

_active_waiters: set[tuple[str, str]] = set()
_active_waiters_lock = threading.Lock()

_EndNoteSender = Callable[[str, str, str], Awaitable[bool] | bool]
_end_note_sender: _EndNoteSender | None = None

_WAIT_FOR_CHILD_RUN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {
            "type": "string",
            "enum": list(CHILD_RUN_KINDS),
            "description": "Type of child run to wait on: research, crawl, or swarm.",
        },
        "id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 200,
            "description": "Identifier of the child run (research session id, crawl job id, or swarm task id).",
        },
        "timeout_s": {
            "type": "number",
            "minimum": 0,
            "maximum": _MAX_TIMEOUT_S,
            "description": "Maximum seconds to wait before returning a still-running status (default 60, max 600).",
        },
    },
    "required": ["kind", "id"],
    "additionalProperties": False,
}


def _register_end_note_sender(sender: _EndNoteSender | None) -> None:
    """Register (or clear) the origin-chat delivery callback for end-of-job notes."""
    global _end_note_sender
    _end_note_sender = sender


def _current_thread_id() -> str:
    try:
        from kazma_core.safety.hitl import get_current_thread_id

        return str(get_current_thread_id() or "").strip()
    except (ImportError, LookupError, RuntimeError):
        return ""


def _query_research(child_id: str) -> tuple[bool, str, bool, dict[str, Any]]:
    """Return ``(found, state, is_terminal, details)`` for a research session."""
    from kazma_core.tools.research_session import session_here

    sess = session_here(child_id)
    if sess is None:
        return False, "not_found", True, {}
    state = str(sess.status or "pending").lower()
    is_term = state in _RESEARCH_TERMINAL
    details: dict[str, Any] = {
        "topic": str(sess.topic or "")[:200],
        "stage": str(sess.stage or ""),
        "sources": int(sess.sources or 0),
        "report_path": str(sess.report_path or ""),
        "summary": str(sess.summary or "")[:4000],
        "error": str(sess.error or "")[:500],
    }
    return True, state, is_term, details


def _query_crawl(child_id: str) -> tuple[bool, str, bool, dict[str, Any]]:
    """Return ``(found, state, is_terminal, details)`` for a crawl job."""
    from kazma_core.web_acquire import crawl_jobs

    row = crawl_jobs.inspect_jobs(child_id, within=crawl_jobs.jobs_here())
    if not isinstance(row, dict):
        return False, "not_found", True, {}
    state = str(row.get("status") or "pending").lower()
    is_term = state in _CRAWL_TERMINAL
    details: dict[str, Any] = {
        "library": str(row.get("library_id") or ""),
        "seed": str(row.get("seed") or "")[:200],
        "pages_stored": int(row.get("pages_stored") or 0),
        "error": str(crawl_jobs.failure_reason(row) or "")[:500],
    }
    return True, state, is_term, details


def _query_swarm(child_id: str) -> tuple[bool, str, bool, dict[str, Any]]:
    """Return ``(found, state, is_terminal, details)`` for a swarm task."""
    from kazma_core.swarm import get_swarm_engine
    from kazma_core.swarm.single_operator import swarm_refusal, task_of_this_space

    refusal = swarm_refusal()
    if refusal:
        raise RefusedBeforeEffect(f"Error: {refusal}")
    engine = get_swarm_engine()
    found = engine.get_active_task(child_id) if engine else None
    if found is None and engine and getattr(engine, "_task_store", None):
        found = engine._task_store.get_task(child_id)
    if found is None or not task_of_this_space(found):
        return False, "not_found", True, {}
    state = str(getattr(found, "status", "pending")).lower().replace("taskstatus.", "")
    is_term = state not in _SWARM_ACTIVE
    result = getattr(found, "result", None)
    details: dict[str, Any] = {
        "error": str(getattr(result, "error", "") or "")[:500] if result else "",
        "output": str(getattr(result, "output", "") or "")[:4000] if result else "",
    }
    return True, state, is_term, details


def _query_child(kind: str, child_id: str) -> tuple[bool, str, bool, dict[str, Any]]:
    if kind == "research":
        return _query_research(child_id)
    if kind == "crawl":
        return _query_crawl(child_id)
    if kind == "swarm":
        return _query_swarm(child_id)
    raise RefusedBeforeEffect(f"Error: unknown child run kind {kind!r}")


def _require_runtime_task(thread_id: str) -> TaskLedger:
    """The active runtime task for *thread_id*, or a refusal before any child is attached.

    ``wait_for_child_run`` used to call ``get_or_create``, which writes a child
    onto a plan row whose ``task_id`` is empty. Stop then returns before
    cancelling ``child_runs`` (the 3a-3f review). A wait needs a runtime task.
    """
    from kazma_core.spaces.threads import thread_refusal

    if not thread_id:
        raise RefusedBeforeEffect("Error: wait_for_child_run needs an active long task.")
    if thread_refusal(thread_id):
        raise RefusedBeforeEffect(
            "Error: this chat belongs to another space; child run was not attached."
        )
    try:
        led = get_ledger_store().active_for(thread_id)
    except ThreadInAnotherSpace:
        raise RefusedBeforeEffect(
            "Error: this chat belongs to another space; child run was not attached."
        ) from None
    if led is None or not str(led.task_id or "").strip():
        raise RefusedBeforeEffect("Error: wait_for_child_run needs an active long task.")
    return led


def running_task_generation(thread_id: str) -> int | None:
    """The stop generation of *thread_id*'s running long task, or None when
    the chat has none (no task, a stopped one, the runtime off, another
    space's chat). Read when a child run is asked for, before it is made.
    Blocking."""
    tid = str(thread_id or "").strip()
    if not tid or not task_runtime_config.task_runtime_enabled():
        return None
    try:
        led = _require_runtime_task(tid)
    except RefusedBeforeEffect:
        return None
    return None if led.task_state == "stopped" else int(led.stop_gen or 0)


def attach_child_run(kind: str, child_id: str, thread_id: str, stop_gen: int) -> bool:
    """Record *child_id* on *thread_id*'s task as the child is admitted,
    before any of its work starts, with the generation read when it was
    asked for (:func:`running_task_generation`). False when that task was
    stopped since: the child must not run.

    Only a wait (``wait_for_child_run``) recorded a child, so background
    research started by a task and polled, or not yet waited on, ran on
    after the task's Stop, and its end note found no parent. Blocking."""
    try:
        led = _require_runtime_task(str(thread_id))
    except RefusedBeforeEffect:
        return False  # the task ended meanwhile
    if led.task_state == "stopped" or int(led.stop_gen or 0) != int(stop_gen):
        return False
    led.upsert_child_run(kind, child_id, "running", stop_gen=int(stop_gen))
    # A whole-row save refused when a Stop or a forget moved the row since it
    # was read: the child is then refused too.
    return bool(get_ledger_store().save(led))


def task_moved_past(thread_id: str, stop_gen: int) -> bool:
    """Whether *thread_id*'s task was stopped (or forgotten) since
    *stop_gen*: a child admitted under it must not hand over to new work.
    Blocking."""
    return get_ledger_store().latest_stop_gen(str(thread_id)) > int(stop_gen)


def _record_child_in_ledger(
    thread_id: str,
    kind: str,
    child_id: str,
    state: str,
    *,
    stop_gen: int | None = None,
) -> int:
    """Record or update *child_id* in *thread_id*'s ledger and return its stop_gen."""
    if not thread_id:
        raise RefusedBeforeEffect("Error: wait_for_child_run needs an active long task.")
    led = _require_runtime_task(thread_id)
    led.upsert_child_run(kind, child_id, state, stop_gen=stop_gen)
    get_ledger_store().save(led)
    return int(led.stop_gen or 0)


async def wait_for_child_run_impl(
    kind: str,
    id: str,
    timeout_s: float = 60.0,
) -> str:
    """Core implementation of ``wait_for_child_run(kind, id, timeout_s)``."""
    if not await asyncio.to_thread(task_runtime_config.task_runtime_enabled):
        raise RefusedBeforeEffect(
            "Error: wait_for_child_run is only available when the long-task runtime is enabled."
        )
    norm_kind = str(kind or "").strip().lower()
    child_id = str(id or "").strip()
    if norm_kind not in _VALID_KINDS:
        raise RefusedBeforeEffect(
            f"Error: invalid child run kind {kind!r}; expected one of {', '.join(CHILD_RUN_KINDS)}."
        )
    if not child_id:
        raise RefusedBeforeEffect("Error: child run id is required.")
    try:
        wait_limit = max(0.0, min(float(timeout_s if timeout_s is not None else 60.0), _MAX_TIMEOUT_S))
    except (TypeError, ValueError):
        raise RefusedBeforeEffect("Error: timeout_s must be a non-negative number.") from None

    tid = _current_thread_id()
    store = get_ledger_store()

    # Refuse before any child lookup or ledger write unless a runtime task is active.
    def _active_stop_gen() -> int:
        led = _require_runtime_task(tid)
        return int(led.stop_gen or 0)

    initial_stop_gen = await asyncio.to_thread(_active_stop_gen)

    found, state, is_term, details = await asyncio.to_thread(_query_child, norm_kind, child_id)
    if not found:
        raise RefusedBeforeEffect(f"Error: {norm_kind} child run {child_id!r} not found.")

    if tid:
        initial_stop_gen = await asyncio.to_thread(
            _record_child_in_ledger, tid, norm_kind, child_id, state, stop_gen=initial_stop_gen
        )

    key = (norm_kind, child_id)
    with _active_waiters_lock:
        _active_waiters.add(key)

    try:
        deadline = time.monotonic() + wait_limit
        last_hb = 0.0
        while not is_term:
            now = time.monotonic()
            if tid and (now - last_hb >= _HEARTBEAT_EVERY_S or last_hb == 0.0):
                record_heartbeat(tid, phase=f"waiting:{norm_kind}")
                last_hb = now

            if tid:
                cur_sg = await asyncio.to_thread(store.latest_stop_gen, tid)
                if cur_sg > initial_stop_gen:
                    await asyncio.to_thread(_record_child_in_ledger, tid, norm_kind, child_id, "stopped")
                    return json.dumps(
                        {
                            "kind": norm_kind,
                            "id": child_id,
                            "state": "stopped",
                            "stopped": True,
                            "summary": "Task was stopped while waiting for child run.",
                        },
                        ensure_ascii=False,
                    )

            if now >= deadline:
                return (
                    f"{STILL_RUNNING_PREFIX} {norm_kind} {child_id} is still {state}. "
                    f"Call wait_for_child_run(kind={norm_kind!r}, id={child_id!r}) again to keep waiting."
                )

            await asyncio.sleep(min(_POLL_INTERVAL_S, max(0.0, deadline - time.monotonic())))
            found, state, is_term, details = await asyncio.to_thread(_query_child, norm_kind, child_id)
            if not found:
                break

        if tid:
            # Drop stale completion if Stop fired right as the child finished.
            cur_sg = await asyncio.to_thread(store.latest_stop_gen, tid)
            if cur_sg > initial_stop_gen:
                await asyncio.to_thread(_record_child_in_ledger, tid, norm_kind, child_id, "stopped")
                return json.dumps(
                    {
                        "kind": norm_kind,
                        "id": child_id,
                        "state": "stopped",
                        "stopped": True,
                        "summary": "Task was stopped; child run completion dropped.",
                    },
                    ensure_ascii=False,
                )
            await asyncio.to_thread(_record_child_in_ledger, tid, norm_kind, child_id, state)

        if norm_kind == "swarm":
            from kazma_core.swarm.chat_delivery import note_result_handed

            note_result_handed(child_id)

        # Fence untrusted text from research/swarm outputs before returning to the model.
        from kazma_core.safety.prompt_fence import fence_untrusted

        payload: dict[str, Any] = {
            "kind": norm_kind,
            "id": child_id,
            "state": state,
        }
        if details.get("report_path"):
            payload["report_path"] = details["report_path"]
        if details.get("error"):
            payload["error"] = fence_untrusted(details["error"], source=f"child_run:{norm_kind}")
        body = details.get("summary") or details.get("output") or ""
        if body:
            payload["summary"] = fence_untrusted(body, source=f"child_run:{norm_kind}")
        if norm_kind == "crawl":
            payload["pages_stored"] = details.get("pages_stored", 0)
        elif norm_kind == "research":
            payload["sources"] = details.get("sources", 0)
        return json.dumps(payload, ensure_ascii=False)
    finally:
        with _active_waiters_lock:
            _active_waiters.discard(key)


def _format_child_end_note(
    goal: str,
    kind: str,
    child_id: str,
    state: str,
    summary: str = "",
) -> str:
    from kazma_core.language_lock import in_their_language
    from kazma_ui.i18n import t

    brief = (summary or "").strip()[:240]
    en_msg = t("task.child_end", "en", kind=kind, child_id=child_id, state=state)
    ar_msg = t("task.child_end", "ar", kind=kind, child_id=child_id, state=state)
    if brief:
        en_msg += f" {brief}"
        ar_msg += f" {brief}"
    return in_their_language(goal or "", en_msg, ar_msg)


async def deliver_child_run_end_note(
    kind: str,
    child_id: str,
    state: str,
    *,
    summary: str = "",
    stop_gen: int | None = None,
    child_space: str = "",
) -> int:
    """Deliver an end-of-job note to the origin chat of any task tracking *(kind, child_id)*.

    *child_space* is the space the child job records. A job that ends after a
    restart runs with no space bound, and with Spaces enforced its task is
    found only through it (the 2026-12-08 review: the note was lost).

    Skipped if:
    - a ``wait_for_child_run`` call is actively waiting on *(kind, child_id)*,
    - the parent task is already ``stopped`` or its ``stop_gen`` moved past *stop_gen*,
    - the task has no origin chat recorded.

    Returns the number of origin chats notified.
    """
    norm_kind = str(kind or "").strip().lower()
    cid = str(child_id or "").strip()
    if not norm_kind or not cid:
        return 0
    with _active_waiters_lock:
        if (norm_kind, cid) in _active_waiters:
            return 0

    store = get_ledger_store()
    ledgers: list[TaskLedger] = await asyncio.to_thread(
        functools.partial(store.find_by_child_run, norm_kind, cid, child_space=child_space)
    )
    sent = 0
    for led in ledgers:
        if led.task_state == "stopped":
            continue
        # Drop stale completion when stop_gen moved past what the child was recorded with.
        entry_sg: int | None = stop_gen
        if entry_sg is None:
            for item in led.child_runs:
                if isinstance(item, dict) and item.get("kind") == norm_kind and item.get("id") == cid:
                    if item.get("stop_gen") is not None:
                        entry_sg = int(item["stop_gen"])
                    break
        if entry_sg is not None and int(led.stop_gen or 0) > entry_sg:
            continue

        # Update child_runs state durably: only that column, read inside the
        # write, and no note at all when a forget or Stop moved stop_gen since
        # this copy was read (the copy's goal may be forgotten text).
        if not await asyncio.to_thread(
            store.set_child_run_state, led.thread_id, norm_kind, cid, state, stop_gen=int(led.stop_gen or 0)
        ):
            continue

        origin = led.origin if isinstance(led.origin, dict) else {}
        platform = str(origin.get("platform") or "").strip().lower()
        chat = str(origin.get("chat") or "").strip()
        if not platform or not chat:
            continue
        # Nothing more of the space's work reaches a person who may no
        # longer act in it (2026-12), as no reply of theirs does.
        from kazma_core.agent.task_parking import notices_reach_person

        if not await asyncio.to_thread(notices_reach_person, led):
            logger.info("[child_run] the end note of %s:%s is not sent: its task's person may no longer act "
                        "in its space", norm_kind, cid)
            continue

        text = _format_child_end_note(led.goal or "", norm_kind, cid, state, summary)

        if _end_note_sender is not None:
            res = _end_note_sender(platform, chat, text)
            if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                ok = bool(await res)
            else:
                ok = bool(res)
            if ok:
                sent += 1
        else:
            ok = await _default_send_origin_note(platform, chat, text)
            if ok:
                sent += 1
    return sent


async def note_crawl_ended(job_id: str) -> int:
    """Send a crawl child's end note when its background run is over.

    The Knowledge route's crawl task calls this as it ends (a crawl had no
    end note: the 2026-12-08 review). An ending a restart causes
    (``interrupted_by: process_ended``) is not one: the crawl resumes by
    itself at the next start. The job's own space finds the parent task.
    Returns the number of chats told.
    """
    from kazma_core.web_acquire import crawl_jobs

    row = await asyncio.to_thread(crawl_jobs.inspect_jobs, job_id)
    if not isinstance(row, dict):
        return 0
    state = str(row.get("status") or "").lower()
    if state not in _CRAWL_TERMINAL or row.get("interrupted_by") == "process_ended":
        return 0
    return await deliver_child_run_end_note(
        "crawl",
        str(job_id),
        state,
        summary=str(crawl_jobs.failure_reason(row) or "")[:240],
        child_space=str(row.get("space") or ""),
    )


async def _default_send_origin_note(platform: str, chat: str, text: str) -> bool:
    """Best-effort delivery through the platform notification bus."""
    if platform not in ("telegram", "discord", "slack", "whatsapp"):
        return False
    try:
        from kazma_core.tools.send_message import send_failed, send_message

        target = chat if ":" in chat else f"{platform}:{chat}"
        answer = await send_message(target, text, backend=platform)
        if send_failed(answer):
            logger.warning("[child_run] the end-of-job note did not reach its %s chat: %s", platform,
                           str(answer)[:200])
            return False
        return True
    except (RuntimeError, ValueError, OSError, LookupError, TypeError, AttributeError):
        logger.warning(
            "[child_run] Failed to deliver end-of-job note to %s:%s",
            platform,
            chat,
            exc_info=True,
        )
        return False


def register_child_run_tool(registry: Any) -> None:
    """Register the ``wait_for_child_run`` tool on *registry*."""
    registry.register_function(
        "wait_for_child_run",
        wait_for_child_run_impl,
        description=(
            "Wait for a background child run (research session, crawl job, or swarm task) "
            "to finish and return its status and summary. Stamps the task heartbeat while "
            "waiting, returns early if the task is stopped, and records the child run on "
            "the active task."
        ),
        category="system",
        input_schema=_WAIT_FOR_CHILD_RUN_SCHEMA,
    )
