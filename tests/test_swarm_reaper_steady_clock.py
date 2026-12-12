"""The swarm watchdog judges a running task's age by a steady clock.

A wall clock set forward (a time sync, a machine woken from sleep) once ended
running work early: the reaper subtracted the task's wall-clock start stamp
from the wall clock's now. The stamp now says only how long a task had run
when this process first saw it; from then on the steady clock counts.
"""

from __future__ import annotations

import ast
import datetime as datetime_module
import inspect
import textwrap
import time
from datetime import UTC, datetime, timedelta

import pytest
from kazma_core.swarm import SwarmConfig, SwarmTask, TaskType
from kazma_core.swarm import engine as engine_module
from kazma_core.swarm.engine import SwarmEngine
from kazma_core.swarm.task import TaskStatus

from tests._no_models import finish_turn_memory, keep_models_out


@pytest.fixture(autouse=True)
def _no_models(monkeypatch):
    keep_models_out(monkeypatch, llm=False)
    yield
    finish_turn_memory()


def _running(started: datetime, timeout: float = 100.0) -> SwarmTask:
    task = SwarmTask(prompt="audit", type=TaskType.DISPATCH, workers=["a"], timeout=timeout)
    task.status = TaskStatus.RUNNING
    task.started_at = started.isoformat()
    return task


def _wall_clock_moved(monkeypatch, by: timedelta) -> None:
    """The wall clock reads *by* later, wherever it is asked."""
    real = datetime

    class Moved(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + by

    monkeypatch.setattr(datetime_module, "datetime", Moved)
    monkeypatch.setattr(engine_module, "datetime", Moved)


def _steady_at(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(engine_module, "_steady_clock", lambda: seconds)


def test_a_wall_clock_set_forward_does_not_end_a_running_task(monkeypatch) -> None:
    _steady_at(monkeypatch, 1000.0)
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]))
    task = _running(datetime.now(UTC))
    engine._active_tasks[task.id] = task
    assert engine.reap_stale_tasks() == 0  # seen now, at 1000 on the steady clock
    _wall_clock_moved(monkeypatch, timedelta(hours=2))
    _steady_at(monkeypatch, 1010.0)
    assert engine.reap_stale_tasks() == 0, "a wall clock set forward ended running work"
    assert task.id in engine._active_tasks and task.status == TaskStatus.RUNNING
    # The watchdog still stops work that is really past its budget.
    _steady_at(monkeypatch, 1000.0 + 100.0 + engine_module.WATCHDOG_MARGIN_S + 1)
    assert engine.reap_stale_tasks() == 1
    assert task.id not in engine._active_tasks


def test_a_task_first_seen_late_keeps_the_time_it_had_run(monkeypatch) -> None:
    """After a restart the stamp is all there is: a task 500 s into a 100 s
    budget is reaped at once, and one 10 s in is not."""
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]))
    old, fresh = _running(datetime.now(UTC) - timedelta(seconds=500)), _running(datetime.now(UTC) - timedelta(seconds=10))
    engine._active_tasks.update({old.id: old, fresh.id: fresh})
    assert engine.reap_stale_tasks() == 1
    assert old.id not in engine._active_tasks and fresh.id in engine._active_tasks


def test_a_new_start_stamp_starts_the_count_again(monkeypatch) -> None:
    """A resumed task gets a new start stamp: its count starts there."""
    _steady_at(monkeypatch, 50.0)
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]))
    task = _running(datetime.now(UTC))
    engine._active_tasks[task.id] = task
    engine.reap_stale_tasks()
    _steady_at(monkeypatch, 50.0 + 120.0)
    task.started_at = datetime.now(UTC).isoformat()
    assert engine.reap_stale_tasks() == 0
    _steady_at(monkeypatch, 50.0 + 120.0 + 131.0)
    assert engine.reap_stale_tasks() == 1


def test_a_start_stamp_that_cannot_be_read_is_said_and_skipped(monkeypatch, caplog) -> None:
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]))
    task = _running(datetime.now(UTC))
    task.started_at = "not a time"
    engine._active_tasks[task.id] = task
    with caplog.at_level("WARNING", logger="kazma_core.swarm.engine"):
        assert engine.reap_stale_tasks() == 0
    assert "cannot read the start time" in caplog.text


# ── the gate: the watchdog's age is the steady clock's ───────────────────


def _reads_the_wall_clock(function_source: str) -> list[str]:
    """Every wall-clock read in *function_source*: ``datetime.now``,
    ``datetime.utcnow``, ``time.time``."""
    found = []
    for node in ast.walk(ast.parse(textwrap.dedent(function_source))):
        if isinstance(node, ast.Attribute) and (
                (node.attr in ("now", "utcnow") and isinstance(node.value, ast.Name) and node.value.id == "datetime")
                or (node.attr == "time" and isinstance(node.value, ast.Name) and node.value.id == "time")):
            found.append(f"{node.value.id}.{node.attr}")
    return found


#: What the watchdog runs to judge a task's age; only ``_wall_elapsed`` (a
#: task's age when first seen) may read the wall clock.
_THE_WATCHDOG = ("reap_stale_tasks", "_steady_start")


def test_the_watchdog_reads_no_wall_clock() -> None:
    for name in _THE_WATCHDOG:
        function = getattr(SwarmEngine, name)
        assert _reads_the_wall_clock(inspect.getsource(function)) == [], name
    assert engine_module._steady_clock is time.monotonic
    assert _reads_the_wall_clock(inspect.getsource(engine_module._wall_elapsed)) == ["datetime.now"]


def test_control_the_old_watchdog_is_found() -> None:
    old = '''
def reap(t):
    from datetime import datetime, timezone
    dt = datetime.fromisoformat(t.started_at)
    return (datetime.now(timezone.utc) - dt).total_seconds()
'''
    assert _reads_the_wall_clock(old) == ["datetime.now"]
    assert _reads_the_wall_clock("def f():\n    return time.time() - start\n") == ["time.time"]
