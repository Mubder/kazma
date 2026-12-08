"""Stage 3f: Durable progress (active_s, step states) and Runs page chat_task kind (Spec §10, §14, §52)."""

from __future__ import annotations

import time

import pytest


@pytest.mark.asyncio
async def test_chat_task_runs_adapter_survives_restart_and_reports_step_wait_budget(tmp_path, monkeypatch):
    """Spec §10 & §14: active_s, step states, and waiting_on survive a store reload (restart)
    and are reported by the read-only chat_task runs adapter."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs.adapters.chat_task import ADAPTER
    from kazma_core.runs.contract import RunState
    from kazma_core.runs.kinds import KINDS, NOT_RUNS

    assert "chat_task" in KINDS
    assert KINDS["chat_task"].read_only is True
    assert "task_ledgers" in KINDS["chat_task"].tables
    assert "task_ledgers" not in NOT_RUNS

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    db_path = tmp_path / "task_ledgers.db"
    store = tl.reset_ledger_store(db_path)

    try:
        led = store.get_or_create("t-runs-1")
        led.task_id = "task-runs-1"
        led.task_state = "waiting"
        led.goal = "Audit repository security posture"
        led.waiting_on = {"kind": "approval", "ref": "gate-77"}
        led.steps = [
            tl.LedgerStep(text="Scan dependencies", status="done", id="s1", kind="read"),
            tl.LedgerStep(text="Run static check", status="running", id="s2", kind="write"),
            tl.LedgerStep(text="Write report", status="pending", id="s3", kind="synthesis"),
        ]
        led.spend = {"steps": 2, "tokens": 12500, "cost_usd": 0.125, "unpriced_calls": 0, "active_s": 42.5}
        led.task_created_at = time.time() - 50
        store.save(led)

        # Simulate process restart: reset in-memory store singleton and reopen from disk.
        tl.reset_ledger_store(db_path)

        runs = await ADAPTER.list_runs(time.time(), window_s=3600.0)
        assert len(runs) == 1
        r = runs[0]
        assert r.kind == "chat_task"
        assert r.run_id == "chat_task:task-runs-1"
        assert r.state == RunState.WAITING_HUMAN
        assert "step 2 of 3" in r.progress_note
        assert "waiting on approval" in r.progress_note
        assert "42s" in r.progress_note or "43s" in r.progress_note
        assert "12,500 tok" in r.progress_note
        assert "$0.125" in r.progress_note

        # Read-only adapter refuses actions cleanly.
        res = await ADAPTER.act("t-runs-1", "cancel", actor="admin")
        assert res.ok is False
        assert res.code == "read_only"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
