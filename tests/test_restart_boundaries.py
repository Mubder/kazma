"""Recovery checks with local, synthetic graph and journal records."""
from __future__ import annotations

from types import SimpleNamespace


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
