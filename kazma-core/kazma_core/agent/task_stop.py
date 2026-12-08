"""Unified Stop for a long-running task and all its child runs (Spec §7).

Called by every Stop surface (web Stop button, ``/stop``, ``/abort``,
chat-app stop, A2A cancel, chat delete/space erase):

1. Bumps ``stop_gen``, marks ``task_state = "stopped"`` and ``stop_reason``,
   and clears ``waiting_on`` in ``task_ledgers.db`` (off the event loop) BEFORE
   cancelling children, so any concurrent completion or wake carrying an older
   ``stop_gen`` is dropped immediately.
2. Cancels every entry in ``child_runs`` (``research``, ``swarm``, ``crawl``)
   with a bound on each wait (``bounded_cancel.cancel_and_wait`` /
   ``wait_for_bounded``).
3. Settles any open gates for the thread (``settle_thread_gates_async``).

When ``agent.task_runtime.enabled`` is off, returns immediately without
touching legacy ledgers or child runs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from kazma_core.agent.task_ledger import get_ledger_store
from kazma_core.agent.task_runtime_config import task_runtime_enabled
from kazma_core.bounded_cancel import cancel_and_wait, wait_for_bounded

logger = logging.getLogger(__name__)

__all__ = ["DEFAULT_CHILD_CANCEL_WAIT_S", "stop_task_and_children"]

DEFAULT_CHILD_CANCEL_WAIT_S = 10.0
_STOP_ERRORS = (RuntimeError, ValueError, OSError, LookupError, TypeError, AttributeError, asyncio.TimeoutError)


def _is_stale_stop_gen(thread_id: str, recorded_stop_gen: int) -> bool:
    """True if *thread_id*'s ledger ``stop_gen`` has moved past *recorded_stop_gen*."""
    if not thread_id:
        return False
    cur = get_ledger_store().latest_stop_gen(thread_id)
    return cur > int(recorded_stop_gen or 0)


async def _cancel_research_child(child_id: str, *, wait_s: float) -> bool:
    """Cancel one research child. True only when the cancel was accepted, or
    a still-running task was awaited until it ended.

    A failed ``cancel_session`` (another process owns the session:
    ``ResearchSessionBusyError``) with no task in this process used to return
    True, and Stop then marked the child cancelled while it kept running.
    """
    from kazma_core.tools import research_session as rs

    accepted = False
    try:
        await asyncio.wait_for(asyncio.to_thread(rs.cancel_session, child_id), timeout=wait_s)
        accepted = True
    except _STOP_ERRORS:
        logger.warning("[task_stop] research cancel_session(%s) failed", child_id, exc_info=True)
    task = rs._running_task(child_id)
    if task is not None and not task.done():
        return await cancel_and_wait(task, timeout=wait_s, what=f"research child {child_id}")
    return accepted


async def _cancel_swarm_child(child_id: str, *, wait_s: float) -> bool:
    from kazma_core.swarm import get_swarm_engine

    engine = get_swarm_engine()
    if engine is None:
        return False
    cancel_fn = getattr(engine, "cancel_task", None)
    if cancel_fn is None:
        return False
    try:
        res = cancel_fn(child_id)
        if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
            # ``cancel_task`` waits its own grace for the run to end and
            # answers whether it did; wait past that grace for the answer.
            from kazma_core.swarm import engine as swarm_engine

            grace = float(getattr(swarm_engine, "_STOP_GRACE_S", 10.0))
            res = await wait_for_bounded(res, wait_s + grace, what=f"swarm child {child_id}")
        # True only when the run ended: a run that ignored the cancel is
        # still going and is not marked cancelled (the 2026-12-08 review).
        return res is True
    except _STOP_ERRORS:
        logger.warning("[task_stop] swarm cancel_task(%s) failed", child_id, exc_info=True)
        return False


async def _cancel_crawl_child(child_id: str, *, wait_s: float) -> bool:
    """Stop a crawl child through ``crawl_jobs.stop`` (the 3a-3f review: the
    old lookup asked for functions that did not exist, so a crawl kept
    running and was never marked)."""
    from kazma_core.web_acquire import crawl_jobs
    from kazma_core.web_acquire.result import AcquisitionError

    try:
        return await crawl_jobs.stop(child_id, wait_s=wait_s)
    except (*_STOP_ERRORS, AcquisitionError):
        logger.warning("[task_stop] crawl stop(%s) failed", child_id, exc_info=True)
        return False


async def stop_task_and_children(
    thread_id: str,
    *,
    reason: str = "cancelled",
    wait_timeout_s: float = DEFAULT_CHILD_CANCEL_WAIT_S,
    settle_gates: bool = True,
) -> dict[str, Any]:
    """Stop *thread_id*'s runtime task, bump ``stop_gen``, cancel every child run,
    and settle open gates. Safe no-op when the runtime switch is off."""
    tid = str(thread_id or "").strip()
    if not tid or not await asyncio.to_thread(task_runtime_enabled):
        return {"stopped": False, "stop_gen": 0, "children_cancelled": []}

    def _mark_stopped() -> tuple[bool, int, list[dict[str, Any]]]:
        store = get_ledger_store()
        led = store.active_for(tid)
        if led is None or not led.task_id:
            return False, store.latest_stop_gen(tid), []
        led.stop_gen = int(led.stop_gen or 0) + 1
        led.task_state = "stopped"
        led.stop_reason = str(reason or "cancelled")
        led.waiting_on = {}
        children = [dict(c) for c in (led.child_runs or []) if isinstance(c, dict)]
        led.touch()
        if not store.save(led):
            # A forget, an abort or another Stop came between the read and
            # this write: the task is already stopped and its row is not
            # written back. Its children are still stopped below.
            return True, store.latest_stop_gen(tid), children
        return True, int(led.stop_gen), children

    stopped, new_sg, children = await asyncio.to_thread(_mark_stopped)
    cancelled: list[dict[str, str]] = []
    for child in children:
        kind = str(child.get("kind") or "").strip().lower()
        cid = str(child.get("id") or "").strip()
        if not kind or not cid:
            continue
        ok = False
        if kind == "research":
            ok = await _cancel_research_child(cid, wait_s=wait_timeout_s)
        elif kind == "swarm":
            ok = await _cancel_swarm_child(cid, wait_s=wait_timeout_s)
        elif kind == "crawl":
            ok = await _cancel_crawl_child(cid, wait_s=wait_timeout_s)
        if ok:
            cancelled.append({"kind": kind, "id": cid})

    if cancelled:
        def _mark_children_cancelled() -> None:
            # Only each child's state, and nothing once a forget moved the
            # generation past this Stop's.
            store = get_ledger_store()
            for item in cancelled:
                store.set_child_run_state(tid, item["kind"], item["id"], "cancelled", stop_gen=new_sg)

        await asyncio.to_thread(_mark_children_cancelled)

    if settle_gates and stopped:
        try:
            from kazma_core.safety.hitl_gates import live_gates_async, settle_gate_async

            for row in await live_gates_async(tid):
                if row.state in ("pending", "claimed", "resuming"):
                    await settle_gate_async(row.gate_id, "cancelled")
        except _STOP_ERRORS:
            logger.debug("[task_stop] settle gates skipped", exc_info=True)

    return {"stopped": stopped, "stop_gen": new_sg, "children_cancelled": cancelled}
