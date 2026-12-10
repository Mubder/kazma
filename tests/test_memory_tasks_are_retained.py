"""Every task the memory package starts is a retained, named background task (2026-12).

The memory worker's poll loop, its lease renewal, each handler it runs and
the eight wall-clock schedulers ``start_memory_worker`` starts were bare
``create_task`` calls, held in module sets of their own. So the server's
stop never saw them (``background.drain_background`` cancels the loops that
never end and waits a bound for the rest: these were left to the loop's
close), a scheduler that died said so only when the task was collected, and
none had a name a log line could carry. AGENTS.md: background work uses
``spawn_background``, never a bare ``create_task``.

Behaviour: each one is in ``background.background_tasks()`` under a name, a
stop's drain ends the loops, a handler that is running is waited for.
Gate: no ``create_task`` or ``ensure_future`` in ``kazma_core/memory`` at
all (the AST of every module), with the old worker's lines as its negative
control.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest
from kazma_core import background
from kazma_core.memory import task_queue as tq
from kazma_core.memory import worker_bootstrap as wb

REPO = Path(__file__).resolve().parents[1]
MEMORY = REPO / "kazma-core" / "kazma_core" / "memory"

#: Every scheduler ``start_memory_worker`` starts (AGENTS.md §15 A's list).
STARTERS = (
    "_start_macro_sleep_scheduler",
    "_start_backup_export_scheduler",
    "_start_reconsolidation_scheduler",
    "_start_commitment_gc_scheduler",
    "_start_session_purge_scheduler",
    "_start_daily_digest_scheduler",
    "_start_firing_ledger_scheduler",
    "_start_restore_drill_scheduler",
)


def test_the_starters_listed_here_are_those_start_memory_worker_calls():
    import inspect

    called = {n.func.id for n in ast.walk(ast.parse(inspect.getsource(wb.start_memory_worker)))
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.startswith("_start_")}
    assert called == set(STARTERS)


@pytest.mark.parametrize("starter", STARTERS)
def test_each_scheduler_is_a_named_background_task_a_stop_cancels(starter, monkeypatch):
    monkeypatch.setattr("kazma_core.observability.daily_digest.digest_enabled", lambda: True)

    async def main():
        before = set(wb._scheduler_tasks)
        getattr(wb, starter)()
        started = set(wb._scheduler_tasks) - before
        assert len(started) == 1, starter
        task = started.pop()
        try:
            assert task in background.background_tasks(), f"{starter}: not a retained background task"
            assert task.get_name().startswith("memory-"), task.get_name()
            # The stop's drain ends it: a loop that never ends is cancelled,
            # never waited for.
            await background.drain_background(timeout=1.0)
            await asyncio.sleep(0)
            assert task.done(), starter
        finally:
            task.cancel()

    asyncio.run(main())


def test_the_queue_worker_its_renewal_and_each_handler_are_named_background_tasks(tmp_path, monkeypatch):
    from kazma_core.memory.schema_v2 import ensure_ops_schema

    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    import sqlite3

    conn = sqlite3.connect(str(tmp_path / "memory_ops.db"))
    ensure_ops_schema(conn)
    conn.close()
    seen: dict[str, set[str]] = {}
    release = asyncio.Event

    async def main():
        gate = release()

        async def probe(payload):
            seen["while_running"] = {t.get_name() for t in background.background_tasks()}
            await gate.wait()
            return True

        monkeypatch.setitem(tq._HANDLERS, "probe_retained", probe)
        worker = tq._MemoryWorker(poll_interval=0.05, max_concurrency=1)
        worker.start()
        try:
            names = {t.get_name() for t in background.background_tasks()}
            assert {"memory-queue-worker", "memory-queue-lease-renewal"} <= names, names
            assert tq.enqueue_task("probe_retained", {})
            for _ in range(100):
                if "while_running" in seen:
                    break
                await asyncio.sleep(0.05)
            assert any(n.startswith("memory-task:probe_retained") for n in seen.get("while_running", ())), seen
        finally:
            gate.set()
            await worker.stop()

    asyncio.run(main())


# ── the gate ────────────────────────────────────────────────────────────


def _task_starts(source: str, rel: str) -> list[str]:
    """Every ``create_task`` / ``ensure_future`` call in *source*, however
    it is reached (``asyncio.``, ``loop.``, a module alias, a lambda)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
        if name in ("create_task", "ensure_future"):
            found.append(f"{rel}:{node.lineno}")
    return found


def _memory_task_starts() -> list[str]:
    out: list[str] = []
    for path in sorted(MEMORY.rglob("*.py")):
        out += _task_starts(path.read_text(encoding="utf-8"), str(path.relative_to(REPO)).replace("\\", "/"))
    return out


def test_no_memory_module_starts_a_bare_task():
    """The class: no module of ``kazma_core/memory`` starts a task but
    through ``spawn_background``."""
    assert _memory_task_starts() == []


def test_negative_control_the_old_worker_lines_are_caught():
    old = (
        "import asyncio\n"
        "def start(self, loop):\n"
        "    self._task = loop.create_task(self._run())\n"
        "    self._renewal_task = loop.create_task(self._run_lease_renewal())\n"
        "async def run(self, lane, task):\n"
        "    t = asyncio.create_task(self._process(lane, task))\n"
        "def later(loop, coro):\n"
        "    loop.call_soon_threadsafe(lambda: asyncio.ensure_future(coro))\n"
    )
    assert len(_task_starts(old, "old.py")) == 4
    assert _task_starts("from kazma_core.background import spawn_background\n"
                        "spawn_background(work(), name='memory-x')\n", "new.py") == []
