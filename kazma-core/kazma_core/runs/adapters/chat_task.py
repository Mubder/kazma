"""Long-running chat tasks as runs (read-only, Spec §10 & §14, AGENTS §52).

Source of truth: ``task_ledgers.db`` (durable runtime task plans, step states,
waits, and budget spend ``active_s`` / ``tokens`` / ``cost_usd``). Because the
adapter reads directly from SQLite, progress on the Runs page survives a
process restart.

A record says ``running`` after the turn that ran its task is gone (a restart
the start pass did not continue, a crash, a cut-off turn) until the chat's
next message ends it (``agent/task_liveness.py``). Running work listed it as
running all that while (2026-12). A running task's owner is the turn that
drives it: ``owner_alive`` asks ``task_liveness.task_is_driven``, so one with
no turn behind it is judged dead and shown as left over (``KINDS``'s
``dead_key``), on the page, in ``/runs`` and to the agent's tools alike.
"""

from __future__ import annotations

import asyncio
from typing import Any

from kazma_core.runs.adapters._common import short_title
from kazma_core.runs.contract import ActionResult, Run, RunState

__all__ = ["ADAPTER"]

_TERMINAL_STATES = frozenset({"done", "stopped", "failed"})


def _step_summary(steps: list[Any]) -> tuple[int, int]:
    total = len(steps)
    if total == 0:
        return 0, 0
    done = sum(1 for s in steps if getattr(s, "status", "") == "done")
    for idx, s in enumerate(steps, start=1):
        if getattr(s, "status", "") == "running":
            return idx, total
    return min(done, total), total


def _format_progress_note(led: Any) -> str:
    parts: list[str] = []
    cur, total = _step_summary(led.steps or [])
    if total > 0:
        parts.append(f"step {cur} of {total}")
    waiting = led.waiting_on if isinstance(led.waiting_on, dict) else {}
    w_kind = str(waiting.get("kind") or "").strip()
    if led.task_state == "waiting" and w_kind:
        w_ref = str(waiting.get("ref") or "").strip()
        parts.append(f"waiting on {w_kind}" + (f" ({w_ref[:24]})" if w_ref else ""))
    elif led.task_state == "stopped" and led.stop_reason:
        parts.append(f"stopped ({led.stop_reason})")
    spend = led.spend if isinstance(led.spend, dict) else {}
    active_s = float(spend.get("active_s") or 0.0)
    tokens = int(spend.get("tokens") or 0)
    cost = float(spend.get("cost_usd") or 0.0)
    budget_bits: list[str] = []
    if active_s > 0:
        budget_bits.append(f"{active_s:.0f}s")
    if tokens > 0:
        budget_bits.append(f"{tokens:,} tok")
    if cost > 0:
        budget_bits.append(f"${cost:.3f}")
    if budget_bits:
        parts.append("spent: " + ", ".join(budget_bits))
    return " · ".join(parts) if parts else str(led.task_state or "running")


def _child_progress(child: dict[str, Any], since: dict[str, float], created: float | None) -> float:
    """Use the same stage/count changes and worker events as the child's own run."""
    from kazma_core.runs import progress

    key = child.get("id")
    changed = float(child.get("progress_at") or created or 0)
    if child.get("kind") == "swarm":
        stamp = progress.last(f"swarm_task:{key}")
        return max(changed, stamp[0]) if stamp else changed
    prefix = "session" if child.get("kind") == "research" else "job"
    return max(changed, since.get(f"{prefix}:{key}", 0))


class _ChatTaskAdapter:
    STATE_MAP: dict[str, str] = {
        "running": RunState.RUNNING,
        "waiting": RunState.WAITING_HUMAN,
        "done": RunState.DONE,
        "stopped": RunState.CANCELLED,
        "failed": RunState.FAILED,
    }

    async def list_runs(self, now: float, *, window_s: float) -> list[Run]:
        from kazma_core.agent.task_ledger import get_ledger_store
        from kazma_core.agent.task_runtime_config import task_runtime_enabled
        from kazma_core.spaces.scope import current_scope, spaces_enforced

        # Main has no chat_task kind. With the switch off the page stays empty.
        if not await asyncio.to_thread(task_runtime_enabled):
            return []

        if spaces_enforced():
            bound = current_scope()
            # Nothing bound reads nothing. A missing filter listed every
            # space's tasks, and the titles carry the goals (§70).
            if bound is None or not bound.space_id:
                return []
            tenant_filter = bound.space_id
        else:
            tenant_filter = None

        def _load() -> list[tuple[Any, bool | None]]:
            from kazma_core.agent.task_liveness import task_is_driven

            store = get_ledger_store()
            active = store.list_runtime_tasks(
                states=("running", "waiting"),
                tenant_id=tenant_filter,
            )
            recent_done = store.list_runtime_tasks(
                states=("done", "stopped", "failed"), limit=200,
                tenant_id=tenant_filter,
            )
            cutoff = now - max(0.0, float(window_s))
            kept_done = [r for r in recent_done if float(r.updated_at or 0.0) >= cutoff]
            # A running task's owner is the turn that drives it; a waiting
            # one waits on its person, and an ended one has none.
            return [(led, task_is_driven(led.thread_id) if led.task_state == "running" else None)
                    for led in [*active, *kept_done]]

        ledgers = await asyncio.to_thread(_load)
        since = {}
        if any(child.get("kind") in ("research", "crawl") for led, driven in ledgers
               if driven is not None for child in led.child_runs or []):
            from kazma_core.runs.adapters.research import _monitor_since

            since = await asyncio.to_thread(_monitor_since)
        return [self._to_run(led, owner_alive=driven, since=since) for led, driven in ledgers]

    def _to_run(self, led: Any, *, owner_alive: bool | None = None,
                since: dict[str, float] | None = None) -> Run:
        native = str(led.task_state or "running").lower()
        state = RunState(self.STATE_MAP.get(native, RunState.UNKNOWN))
        created = float(led.task_created_at or 0.0) or float(led.updated_at or 0.0) or None
        updated = float(led.updated_at or 0.0) or None
        progress = updated
        bounded = False
        if native == "running":
            from kazma_core.agent.task_ledger import live_child_runs

            children = [child for child in led.child_runs or [] if live_child_runs([child])]
            active = [child for child in children if child.get("state") != "paused"]
            if children and not active:
                state = RunState.WAITING_HUMAN
            if active:
                progress = min(_child_progress(child, since or {}, created) for child in active)
            elif not children:
                from kazma_core.agent.supervisor_watchdog import bounded_call_active

                bounded = bounded_call_active(led.thread_id)
        ended = updated if native in _TERMINAL_STATES else None
        done_cnt = sum(1 for s in (led.steps or []) if getattr(s, "status", "") == "done")
        return Run(
            run_id=f"chat_task:{led.task_id}",
            kind="chat_task",
            native_id=led.thread_id,
            title=short_title(led.goal or led.thread_id, 90),
            state=state,
            native_state=native,
            started_at=created,
            progress_at=progress,
            progress_note=_format_progress_note(led),
            owner_alive=owner_alive,
            bounded_call=bounded,
            ended_at=ended,
            version=f"{done_cnt}/{len(led.steps or [])}:g{int(led.stop_gen or 0)}",
            link="/",
            detail=short_title(led.stop_reason or "", 200) if native in ("stopped", "failed") else "",
            space=str(led.tenant_id or ""),
            asker=str(led.asker or ""),
        )

    async def act(self, native_id: str, action: str, *, actor: str) -> ActionResult:
        return ActionResult(
            False,
            "read_only",
            "Chat task progress is read-only; manage the active turn from its chat or chat_turn run.",
        )


ADAPTER = _ChatTaskAdapter()
