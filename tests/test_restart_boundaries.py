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
