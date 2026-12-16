"""Narrow handoff races, forced without real clients, clocks or providers."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


async def test_overflow_requests_resync_before_idle(monkeypatch):
    from kazma_ui import delivery
    from kazma_ui.sse_chat import _streaming as stream

    broker = delivery.TurnBroker()
    monkeypatch.setattr(delivery, "SUBSCRIBER_QUEUE_MAX", 1)
    monkeypatch.setattr(stream, "get_turn_broker", lambda: broker)
    monkeypatch.setattr(stream, "is_turn_running", lambda tid: True)
    tail = stream._sse_attach_stream("t", "chat", 0, replay_is_history=True)
    try:
        assert "resumed" in await anext(tail)
        for event in ("token", "done", "stream_end"):
            await broker.emit("t", {"type": event, "data": {}})
        assert "resync" in await anext(tail)
        with pytest.raises(StopAsyncIteration):
            await anext(tail)
    finally:
        await tail.aclose()


@pytest.mark.parametrize("shift", [-10, 61])
async def test_job_must_still_be_due_after_queue(tmp_path, shift):
    from datetime import UTC, datetime

    from kazma_core.cron.scheduler import CronScheduler
    from kazma_core.cron.store import SQLiteCronStore
    from tests.test_cron_clock import _FakeClock
    from tests.test_cron_fire_record import _insert, _job

    clock = _FakeClock(datetime(2027, 1, 1, tzinfo=UTC))
    store = SQLiteCronStore(db_path=str(tmp_path / "cron.db"), clock=clock)
    await store.init()
    try:
        await _insert(store, job_id="late", timing="daily at 9am", next_run=clock.now().isoformat(),
                      catchup_seconds=60)
        sched = CronScheduler(store=store)
        job = await _job(store, "late")
        clock.advance(shift)
        sched._produce = AsyncMock(side_effect=AssertionError("outside fire window"))
        await sched._execute(job)
        sched._produce.assert_not_called()
        assert not sched.active_fire_count()
    finally:
        await store.close()


@pytest.mark.parametrize("kind", ["task", "reminder"])
async def test_due_job_waiting_for_a_slot_keeps_its_window(tmp_path, kind):
    import asyncio
    from datetime import UTC, datetime

    from kazma_core.cron.scheduler import CronScheduler
    from kazma_core.cron.store import FireResult, SQLiteCronStore
    from tests.test_cron_clock import _FakeClock
    from tests.test_cron_fire_record import _insert

    clock = _FakeClock(datetime(2027, 1, 1, tzinfo=UTC))
    store = SQLiteCronStore(db_path=str(tmp_path / "cron.db"), clock=clock)
    await store.init()
    sched = CronScheduler(store=store)
    sched._running = True
    sched._sem = asyncio.Semaphore(0)
    sched._produce = AsyncMock(return_value=FireResult(success=True, outcome="delivering", body="ready"))
    sched._drain_deliveries = AsyncMock()
    sched._drain_alerts = AsyncMock()
    try:
        await _insert(store, job_id="queued", timing="daily at 9am", next_run=clock.now().isoformat(),
                      kind=kind, catchup_seconds=60)
        await sched._poll_once()
        clock.advance(300)
        sched._sem.release()
        await asyncio.gather(*sched._exec_tasks)
        sched._produce.assert_awaited_once()
        assert await store.lateness(since=0) == [300.0]
    finally:
        await store.close()
