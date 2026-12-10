"""A swarm cancel is not reported done while the run is still going.

``cancel_task`` used to wait out the stop grace, record the run as
unstoppable, and return true. Stop then marked the child cancelled while
the work continued. The return is true only when the run has ended.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from kazma_core.swarm.config import SwarmConfig, WorkerConfig
from kazma_core.swarm.engine import SwarmEngine
from kazma_core.swarm.task import SwarmTask
from kazma_core.swarm.task_store import TaskStore

ROOT = Path(__file__).resolve().parents[1]
_SWARM = "kazma-core/kazma_core/swarm/"

# The body ``cancel_task`` had after the grace wait: record the run and
# report it ended whether or not it had.
_OLD_CANCEL = (
    "async def cancel_task(self, task_id):\n"
    "    run = self._runs.get(task_id)\n"
    "    if run is not None and not run.done():\n"
    "        run.cancel()\n"
    "        await asyncio.wait({run}, timeout=1)\n"
    "        if not run.done():\n"
    "            self._record_unstoppable(task_id)\n"
    "        await self._flush_writes(task_id)\n"
    "        return True\n"
    "    return False\n"
)


def _call_attr(node: ast.AST) -> str:
    if isinstance(node, ast.Await):
        return _call_attr(node.value)
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return func.id
    return ""


def _is_true(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _always_returns(stmts: list[ast.stmt]) -> bool:
    for stmt in stmts:
        if isinstance(stmt, (ast.Return, ast.Raise)):
            return True
        if (
            isinstance(stmt, ast.If)
            and stmt.orelse
            and _always_returns(stmt.body)
            and _always_returns(stmt.orelse)
        ):
            return True
    return False


def _exits_armed(stmts: list[ast.stmt]) -> bool:
    """True when a path leaves *stmts* after ``_record_unstoppable`` and
    without a return. A path that returns inside does not arm the caller."""
    armed = False
    for stmt in stmts:
        if isinstance(stmt, (ast.Return, ast.Raise)):
            return False
        if isinstance(stmt, ast.Expr) and _call_attr(stmt.value) == "_record_unstoppable":
            armed = True
            continue
        if isinstance(stmt, ast.If):
            if _exits_armed(stmt.body) or _exits_armed(stmt.orelse):
                armed = True
            if _always_returns(stmt.body) and stmt.orelse and _always_returns(stmt.orelse):
                return False
            continue
        inner = _nested_suites(stmt)
        if inner and any(_exits_armed(suite) for suite in inner):
            armed = True
    return armed


def _nested_suites(stmt: ast.stmt) -> list[list[ast.stmt]]:
    if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
        return [stmt.body, stmt.orelse] if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)) else [stmt.body]
    if isinstance(stmt, ast.Try):
        suites = [stmt.body, stmt.orelse, stmt.finalbody]
        suites.extend(handler.body for handler in stmt.handlers)
        return suites
    return []


def reports_success_after_unstoppable(fn: ast.AST) -> bool:
    """True when *fn* can ``return True`` after ``_record_unstoppable``
    without returning false on that path. That is the old ``cancel_task``."""

    def walk(stmts: list[ast.stmt], armed: bool) -> bool:
        for stmt in stmts:
            if isinstance(stmt, ast.Return):
                return bool(armed and _is_true(stmt.value))
            if isinstance(stmt, ast.Expr) and _call_attr(stmt.value) == "_record_unstoppable":
                armed = True
                continue
            if isinstance(stmt, ast.If):
                if walk(stmt.body, armed) or walk(stmt.orelse, armed):
                    return True
                if _exits_armed(stmt.body) or _exits_armed(stmt.orelse):
                    armed = True
                if _always_returns(stmt.body) and stmt.orelse and _always_returns(stmt.orelse):
                    return False
                continue
            for suite in _nested_suites(stmt):
                if walk(suite, armed):
                    return True
            if any(_exits_armed(suite) for suite in _nested_suites(stmt)):
                armed = True
        return False

    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    return walk(fn.body, False)


def _functions(tree: ast.AST) -> list[ast.AST]:
    return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _calls_unstoppable(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and _call_attr(node) == "_record_unstoppable":
            return True
    return False


@pytest.fixture(autouse=True)
def _inert(monkeypatch: pytest.MonkeyPatch) -> None:
    import kazma_core.swarm.patterns as patterns
    import kazma_core.swarm.worker_dispatch as wd

    async def _none(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(patterns, "_run_self_improvement", _none)
    monkeypatch.setattr(wd, "_index_worker_l4_memory", _none)
    monkeypatch.setenv("KAZMA_SHARED_BREAKERS", "0")
    monkeypatch.setenv("KAZMA_TEMPORAL", "0")
    monkeypatch.delenv("KAZMA_TEMPORAL_REQUIRED", raising=False)
    monkeypatch.setenv("KAZMA_GATE_REGISTRY", "0")
    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    monkeypatch.delenv("KAZMA_SWARM_MAX_ACTIVE", raising=False)
    monkeypatch.setattr("kazma_core.swarm.engine._STOP_GRACE_S", 0.05)


@pytest.fixture
def store(tmp_path: Path):
    kept = TaskStore(db_path=str(tmp_path / "tasks.db"))
    yield kept
    kept.close()


def _ok() -> dict[str, Any]:
    return {"worker": "w", "task_id": "", "status": "success", "output": "ok", "error": None}


async def test_a_run_that_ignores_cancel_is_not_reported_as_ended(store: TaskStore) -> None:
    """The worker denies the cancel. After the grace wait the run is still
    going, and ``cancel_task`` does not report it ended."""
    engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]), task_store=store)
    engine.add_worker(WorkerConfig(name="w", type="in_process"))
    started = asyncio.Event()
    release = asyncio.Event()

    async def worker(task: str, context: Any = None) -> dict[str, Any]:
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            current = asyncio.current_task()
            assert current is not None
            while current.cancelling():
                current.uncancel()
            await release.wait()
        return _ok()

    engine.get_worker("w").dispatch = worker
    task = SwarmTask(prompt="p", id=f"stuck-{uuid.uuid4().hex[:10]}", workers=["w"], timeout=60)
    caller = asyncio.create_task(engine.dispatch(task))
    try:
        assert await asyncio.wait_for(started.wait(), 5)
        reported = await engine.cancel_task(task.id)
        run = engine._runs.get(task.id)
        assert run is not None and not run.done()
        assert reported is False
    finally:
        release.set()
        try:
            await asyncio.wait_for(caller, 5)
        except Exception:
            caller.cancel()
            await asyncio.gather(caller, return_exceptions=True)


def test_negative_control_the_old_return_reports_a_live_run_ended() -> None:
    """The old ``cancel_task`` returned true after recording a run that had
    not ended. The gate flags that body, and the body on disk does not."""
    old = ast.parse(_OLD_CANCEL).body[0]
    assert reports_success_after_unstoppable(old) is True

    raw = subprocess.check_output(["git", "ls-files", "-z", _SWARM], cwd=ROOT)
    seen = False
    bad: list[str] = []
    for name in raw.decode().split("\0"):
        if not name.endswith(".py"):
            continue
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"), filename=name)
        for fn in _functions(tree):
            if not _calls_unstoppable(fn):
                continue
            seen = True
            if reports_success_after_unstoppable(fn):
                bad.append(f"{name}:{getattr(fn, 'name', '?')}")
    assert seen, "no swarm function records an unstoppable run, so the gate sees nothing"
    assert bad == []
