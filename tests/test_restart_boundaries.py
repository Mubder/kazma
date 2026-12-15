"""Recovery checks with local, synthetic graph and journal records."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kazma_core.agent.task_ledger import TaskLedger
from kazma_ui import turn_resume as resume


def test_paused_swarm_is_live(monkeypatch):
    from kazma_core import swarm
    from kazma_core.agent import child_run_tool
    from kazma_core.swarm import single_operator
    from kazma_core.swarm.task import TaskStatus, is_terminal

    child = SimpleNamespace(status=TaskStatus.PAUSED)
    monkeypatch.setattr(swarm, "get_swarm_engine", lambda: SimpleNamespace(get_active_task=lambda key: child))
    monkeypatch.setattr(single_operator, "swarm_refusal", lambda: "")
    monkeypatch.setattr(single_operator, "task_of_this_space", lambda task: True)
    for status in [TaskStatus.PAUSED, *TaskStatus]:
        child.status = status
        assert child_run_tool._query_swarm("job")[2] == is_terminal(status)


def runtime(monkeypatch, *threads):
    from kazma_core.agent import task_ledger, task_runtime_config

    rows = [TaskLedger(thread_id=key, task_id=key, task_state="running") for key in threads]
    monkeypatch.setattr(task_runtime_config, "task_runtime_enabled", lambda: True)
    monkeypatch.setattr(task_ledger, "get_ledger_store", lambda: SimpleNamespace(list_runtime_tasks=lambda **kw: rows))
    monkeypatch.setattr(resume, "_whose_turn_goes_on", AsyncMock(return_value=(None, "")))
    monkeypatch.setattr(resume, "_open_effects", lambda *args, **kwargs: [])
    monkeypatch.setattr(resume, "continue_turn", AsyncMock(return_value=(True, "")))
    return rows


def snapshot(nodes=("next",), **values):
    return SimpleNamespace(values={"messages": [], **values}, next=nodes, tasks=[])


@pytest.mark.parametrize("state", [snapshot(()), snapshot(turn_failed=True),
    snapshot(turn_uid="now", turn_tasks={"turn": "then", "live": ["ended"]})])
async def test_terminal_checkpoint_is_not_driven(monkeypatch, state):
    runtime(monkeypatch, "ended")
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=state))
    assert await resume._resume_runtime_tasks(graph, already_seen=set()) == 0
    resume.continue_turn.assert_not_called()


async def test_failed_read_does_not_hide_next_task(monkeypatch):
    runtime(monkeypatch, "bad", "good")
    graph = SimpleNamespace(aget_state=AsyncMock(side_effect=[OSError("busy"), snapshot()]))
    assert await resume._resume_runtime_tasks(graph, already_seen=set()) == 1
    assert resume.continue_turn.await_args.args[1].thread_id == "good"


async def test_retry_only_failed_reads_after_readiness(monkeypatch):
    from kazma_core import shutdown

    runtime(monkeypatch, "bad", "good")
    graph = SimpleNamespace(aget_state=AsyncMock(side_effect=[OSError(), snapshot(), snapshot()]))
    ready = iter([None, graph, graph])
    monkeypatch.setattr(shutdown, "sleep_or_shutdown", AsyncMock(side_effect=[False] * 3))
    monkeypatch.setattr(resume, "_find_cut_turns", AsyncMock(return_value=[]))
    assert await resume.resume_cut_turns(lambda: next(ready), lambda: object()) == 2
    assert [call.args[1].thread_id for call in resume.continue_turn.await_args_list] == ["good", "bad"]


def test_every_open_ledger_is_listed(tmp_path):
    from kazma_core.agent.task_ledger import TaskLedgerStore

    store = TaskLedgerStore(tmp_path / "plans.db")
    for i in range(201):
        assert store.save(TaskLedger(thread_id=str(i), task_id=str(i), task_state="running"))
    assert len(store.list_runtime_tasks()) == 201
    assert len(store.list_runtime_tasks(limit=21)) == 21


async def test_repeated_checkpoints_do_not_hide_later_threads(monkeypatch):
    from kazma_core import checkpoint_retention

    async def listing(config, *, limit):
        for key in (["a"] * 401 + ["b"])[:limit]:
            yield SimpleNamespace(config={"configurable": {"thread_id": key, "checkpoint_id": "now"}})

    monkeypatch.setattr(checkpoint_retention, "checkpoint_time", lambda key: 100)
    monkeypatch.setattr(resume, "_chat_archived", lambda key: False)
    monkeypatch.setattr(resume, "_open_effects", lambda *args, **kw: [])
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=snapshot()))
    found = await resume._find_cut_turns(SimpleNamespace(alist=listing), graph, now=100)
    assert [turn.thread_id for turn in found] == ["a", "b"]


def test_wait_heartbeat_cannot_refresh_progress(monkeypatch):
    from kazma_core.runs.adapters.chat_task import ADAPTER
    from kazma_core.runs.contract import Verdict, judge
    from kazma_core.runs.kinds import KINDS

    led = TaskLedger(thread_id="parent", task_id="plan", task_state="running")
    monkeypatch.setattr("kazma_core.agent.task_ledger.time.time", lambda: 100)
    led.upsert_child_run("swarm", "child", "running")
    monkeypatch.setattr("kazma_core.agent.task_ledger.time.time", lambda: 800)
    led.upsert_child_run("swarm", "child", "running")
    run = ADAPTER._to_run(led, owner_alive=True)
    assert judge(run, KINDS["chat_task"], 800) == Verdict.STALLED
    led.upsert_child_run("swarm", "child", "paused")
    assert judge(ADAPTER._to_run(led, owner_alive=True), KINDS["chat_task"], 1500) == Verdict.OK


@pytest.mark.parametrize("origin", ["checkpoint", "ledger"])
async def test_whatsapp_waits_for_late_chat_adapter(monkeypatch, origin):
    from kazma_core import shutdown
    from kazma_core.agent import effect_journal

    rows = runtime(monkeypatch, "phone")
    monkeypatch.setattr(effect_journal, "pending_receipts", lambda led, since: [])
    monkeypatch.setattr(resume, "_continuer", None)
    monkeypatch.setattr(resume, "_find_cut_turns", AsyncMock(return_value=[]))
    gateway = {"platform": "whatsapp", "delivery_target": "whatsapp:42"}
    if origin == "ledger":
        rows[0].origin = {"platform": "whatsapp", "chat": "42"}
        gateway = {}
    graph = SimpleNamespace(aget_state=AsyncMock(return_value=snapshot(_gateway=gateway)))

    async def readiness(delay):
        if graph.aget_state.await_count:
            monkeypatch.setattr(resume, "_continuer", AsyncMock())
        return graph.aget_state.await_count > 1

    monkeypatch.setattr(shutdown, "sleep_or_shutdown", readiness)
    assert await resume.resume_cut_turns(lambda: graph, lambda: object()) == 1
    assert graph.aget_state.await_count == 2
    resume.continue_turn.assert_awaited_once()
    assert resume.continue_turn.await_args.args[1].target == "whatsapp:42"
