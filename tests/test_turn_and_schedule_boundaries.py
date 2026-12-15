"""Narrow handoff races, forced without real clients, clocks or providers."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


async def test_late_close_rejects_new_checkpoint(monkeypatch):
    from kazma_ui import turn_runtime

    save = Mock(return_value=True)
    monkeypatch.setattr(turn_runtime, "persist_reply", save)
    values = {"turn_uid": "second", "messages": [{"role": "user", "content": "another question"},
                                                  {"role": "assistant", "content": "another answer"}]}
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=SimpleNamespace(values=values, next=(), tasks=[])))
    assert not await turn_runtime.close_turn(graph, {}, session_id="chat", thread_id="thread",
                                             turn_id="first", interrupted=False)
    save.assert_not_called()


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


async def test_repeated_scheduled_occurrence_has_one_write(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from kazma_core.agent.effect_journal import execute_effect
    from kazma_core.cron.scheduler import CronScheduler
    from tests.test_cron_fire_record import _ReplyGraph, _ago, _insert, _job, _store

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = await _store(tmp_path)
    writes = SimpleNamespace(execute=AsyncMock(return_value={"content": "saved"}))

    class WritingGraph(_ReplyGraph):
        async def ainvoke(self, state, config=None):
            await execute_effect(writes, state, {"id": str(self.calls), "name": "file_write"}, {"path": "report"})
            return await super().ainvoke(state, config)

    graph = WritingGraph()
    scheduler = CronScheduler(store=store, graph_builder=lambda: graph)
    settings = SimpleNamespace(fire_without_hitl=True, task_budget_seconds=10)
    try:
        await _insert(store, job_id="cron-same", timing="daily at 9am", next_run=_ago(minutes=1))
        job = await _job(store, "cron-same")
        for offset in (1, 1, 2):
            job.fire_due = datetime(2026, 12, offset, tzinfo=UTC).isoformat()
            await scheduler._produce(job, settings, UTC, "UTC", due=datetime.fromisoformat(job.fire_due),
                                     now=datetime.now(UTC))
        assert graph.calls == 3 and writes.execute.await_count == 2
    finally:
        await store.close()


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
