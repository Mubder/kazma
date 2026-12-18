"""Councils of models as runs (``kazma_core.council``).

A council driven by this process runs; one paused waits for its person
(raise the cap, continue, close), and so does one whose driver died with a
restart: it never continues by itself, because it spends money. A paused
council whose direct question is being answered runs too: a call is in
flight, and Cancel stops it. Its owner is this process's driver task.
"""

from __future__ import annotations

import asyncio
from typing import Any

from kazma_core.runs.contract import ActionResult, Run, RunState

__all__ = ["ADAPTER"]


class _CouncilAdapter:
    STATE_MAP: dict[str, str] = {
        "running": RunState.RUNNING, "closing": RunState.RUNNING, "paused": RunState.WAITING_HUMAN,
        "done": RunState.DONE, "cancelled": RunState.CANCELLED, "failed": RunState.FAILED,
    }

    async def list_runs(self, now: float, *, window_s: float) -> list[Run]:
        from kazma_core.council.store import runs_for_supervision

        rows = await asyncio.to_thread(runs_for_supervision, now, window_s)
        return [self._run(row) for row in rows]

    def _run(self, row: dict[str, Any]) -> Run:
        from kazma_core.council.engine import running

        native = str(row["status"])
        live = native in ("running", "closing")
        orphaned = bool(row.get("orphaned"))
        # A driver of this process holds it: rounds, a closing, or a paused
        # council's direct question being answered (a call in flight, which
        # costs money and can be cancelled).
        driven = native in ("running", "closing", "paused") and not orphaned and running(str(row["id"]))
        if live and orphaned:
            # Its driver died with the process: it waits for Continue.
            state = RunState.WAITING_HUMAN
            note = "interrupted by a restart; waits for Continue"
        elif native == "paused" and driven:
            state = RunState.RUNNING
            note = f"paused: {row.get('pause_reason') or 'by its person'}; answering a direct question"
        else:
            state = RunState(self.STATE_MAP.get(native, RunState.UNKNOWN))
            note = (f"paused: {row.get('pause_reason') or 'by its person'}" if native == "paused"
                    else f"round {int(row.get('round') or 1)}")
        watched = (live and not orphaned) or driven
        return Run(
            run_id=f"council:{row['id']}", kind="council", native_id=str(row["id"]),
            title=str(row.get("title") or "council")[:80], state=state, native_state=native,
            started_at=float(row.get("created_at") or 0.0) or None,
            progress_at=float(row.get("progress_at") or 0.0) or None,
            progress_note=note,
            owner_alive=running(str(row["id"])) if watched else None,
            ended_at=float(row["ended_at"]) if row.get("ended_at") else None,
            version=str(row.get("progress_at") or ""),
            actions=("cancel",) if watched else (),
            link="/council",
            detail=str(row.get("stop_reason") or "")[:80] if native == "failed" else "",
            space=str(row.get("tenant_id") or ""),
            asker=str(row.get("asker") or ""),
        )

    async def act(self, native_id: str, action: str, *, actor: str) -> ActionResult:
        del actor
        if action != "cancel":
            return ActionResult(False, "not_offered", f"Councils do not take {action}.")
        from kazma_core.council import engine
        from kazma_core.council.store import runs_for_supervision
        from kazma_core.spaces.scope import bind_scope

        rows = await asyncio.to_thread(runs_for_supervision, 0.0, 0.0)
        row = next((r for r in rows if str(r["id"]) == native_id), None)
        if row is None or not engine.running(native_id):
            return ActionResult(False, "not_found", "The council is no longer running.")
        with bind_scope(str(row["tenant_id"]), str(row["asker"])):
            await engine.stop(native_id)
        return ActionResult(True, "cancelled", "The council pauses; what was said stays, and it can continue.")


ADAPTER = _CouncilAdapter()
