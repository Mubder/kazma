"""Memory tidy-up reviews as runs.

Source of truth: ``memory_tidy_runs`` in ``memory_ops.db``
(``memory/tidy_store.py``). Listed: the reviews running, and the ones that
ended within the window. Its owner is the task this process drives
(``tidy_propose.running``): a row still "running" that no task drives was
cut. Cancel is the Memory page's own (``tidy_propose.cancel``).
"""

from __future__ import annotations

import asyncio
from typing import Any

from kazma_core.runs.contract import ActionResult, Run, RunState

__all__ = ["ADAPTER"]


class _MemoryTidyAdapter:
    STATE_MAP: dict[str, str] = {
        "running": RunState.RUNNING,
        "done": RunState.DONE,
        "capped": RunState.DONE,
        "cancelled": RunState.CANCELLED,
        "failed": RunState.FAILED,
        "outdated": RunState.CANCELLED,
        "interrupted": RunState.FAILED,
    }

    async def list_runs(self, now: float, *, window_s: float) -> list[Run]:
        from kazma_core.memory.tidy_store import runs_for_supervision

        rows = await asyncio.to_thread(runs_for_supervision, now, window_s)
        return [self._run(row) for row in rows]

    def _run(self, row: dict[str, Any]) -> Run:
        from kazma_core.memory.tidy_propose import running

        native = str(row["status"])
        state = RunState(self.STATE_MAP.get(native, RunState.UNKNOWN))
        live = native == "running"
        done, total = int(row["batches_done"] or 0), int(row["batches_total"] or 0)
        return Run(
            run_id=f"memory_tidy:{row['id']}", kind="memory_tidy", native_id=str(row["id"]),
            title="memory tidy-up", state=state, native_state=native,
            started_at=float(row["started_at"] or 0.0) or None,
            progress_at=float(row["progress_at"] or 0.0) or None,
            progress_note=f"{done} of {total} parts, {int(row['proposed'] or 0)} proposals",
            owner_alive=running(str(row["id"])) if live else None,
            ended_at=float(row["ended_at"]) if row.get("ended_at") else None,
            version=str(row["progress_at"] or ""),
            actions=("cancel",) if live else (),
            link="/memory#hygiene",
            detail=str(row.get("stop_reason") or "")[:80] if native in ("failed", "interrupted") else "",
            space=str(row.get("tenant_id") or ""),
            asker=str(row.get("asker") or ""),
        )

    async def act(self, native_id: str, action: str, *, actor: str) -> ActionResult:
        del actor
        if action != "cancel":
            return ActionResult(False, "not_offered", f"Memory tidy-ups do not take {action}.")
        from kazma_core.memory.tidy_propose import cancel
        from kazma_core.memory.tidy_store import get_run

        row = await asyncio.to_thread(get_run, native_id)
        if row is None or not await cancel(native_id, str(row["tenant_id"])):
            return ActionResult(False, "not_found", "The review is no longer running.")
        return ActionResult(True, "cancelled", "The review stops; what it proposed so far stays.")


ADAPTER = _MemoryTidyAdapter()
