"""Stage 3f: Durable progress (active_s, step states) and Runs page chat_task kind (Spec §10, §14, §52)."""

from __future__ import annotations

import ast
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_ADAPTER_PREFIX = "kazma-core/kazma_core/runs/adapters/"
_LEDGER_CALLS = frozenset({"list_runtime_tasks", "get_ledger_store"})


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
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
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


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _calls(fn: ast.AST, names: frozenset[str]) -> bool:
    for child in ast.walk(fn):
        if isinstance(child, ast.Call) and _call_name(child.func) in names:
            return True
    return False


def _off_loop_switch(fn: ast.AST) -> bool:
    """True when *fn* awaits ``asyncio.to_thread(task_runtime_enabled)``."""
    for child in ast.walk(fn):
        if not isinstance(child, ast.Await) or not isinstance(child.value, ast.Call):
            continue
        call = child.value
        if _call_name(call.func) != "to_thread":
            continue
        if call.args and _call_name(call.args[0]) == "task_runtime_enabled":
            return True
    return False


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    found: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            found[child] = node
    return found


def ledger_lists_missing_the_switch(tree: ast.AST) -> list[str]:
    """Functions that read the task ledger and do not check the switch off the loop.

    The check may sit on the function or on a function that contains it. A direct
    ``task_runtime_enabled()`` call on the loop does not count.
    """
    parents = _parents(tree)
    gaps: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not _calls(node, _LEDGER_CALLS):
            continue
        cur: ast.AST | None = node
        covered = False
        while cur is not None:
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)) and _off_loop_switch(cur):
                covered = True
                break
            cur = parents.get(cur)
        if not covered:
            gaps.append(node.name)
    return gaps


_PLANTED_ON_THE_LOOP = (
    "async def list_runs(self, now, *, window_s):\n"
    "    if not task_runtime_enabled():\n"
    "        return []\n"
    "    return store.list_runtime_tasks()\n"
)


@pytest.mark.asyncio
async def test_chat_task_runs_stay_hidden_when_off_and_in_their_space(tmp_path, monkeypatch):
    """With the switch off the Runs page lists no chat task. With it on, a bound
    space sees only its own row."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs.adapters.chat_task import ADAPTER
    from kazma_core.spaces import scope as scope_mod

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    def _plant(thread_id: str, space: str, task_id: str) -> None:
        led = store.get_or_create(thread_id)
        led.task_id = task_id
        led.task_state = "running"
        led.tenant_id = space
        led.goal = f"Work in {space}"
        store.save(led)

    try:
        _plant("t-space-a", "space-a", "task-a")
        _plant("t-space-b", "space-b", "task-b")

        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        hidden = await ADAPTER.list_runs(time.time(), window_s=3600.0)
        assert hidden == []

        cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
        monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
        with scope_mod.bind_scope("space-a", "alice"):
            only_a = {run.run_id for run in await ADAPTER.list_runs(time.time(), window_s=3600.0)}
        assert only_a == {"chat_task:task-a"}
        with scope_mod.bind_scope("space-b", "bob"):
            only_b = {run.run_id for run in await ADAPTER.list_runs(time.time(), window_s=3600.0)}
        assert only_b == {"chat_task:task-b"}
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_every_ledger_run_list_checks_the_switch_off_the_loop():
    """Every runs adapter that reads the task ledger refuses the list when the
    switch is off, and the read is off the loop. A planted on-loop check fails."""
    assert ledger_lists_missing_the_switch(ast.parse(_PLANTED_ON_THE_LOOP)) == ["list_runs"]

    raw = subprocess.check_output(["git", "ls-files", "-z", _ADAPTER_PREFIX], cwd=ROOT)
    gaps: list[str] = []
    found = False
    for name in raw.decode().split("\0"):
        if not name.endswith(".py"):
            continue
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"), filename=name)
        missing = ledger_lists_missing_the_switch(tree)
        if _calls(tree, _LEDGER_CALLS):
            found = True
        gaps.extend(f"{name}:{fn}" for fn in missing)
    assert found, "no runs adapter reads the task ledger, so the gate sees nothing"
    assert gaps == []


@pytest.mark.asyncio
async def test_chat_task_lists_nothing_when_spaces_are_enforced_and_nothing_is_bound(
    tmp_path, monkeypatch,
):
    """Spaces enforced and nothing bound lists no chat task. Bound to one
    space, only that space. Spaces off, both, as before. The store with no
    tenant filter still returns both: that was the old list."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.runs.adapters.chat_task import ADAPTER
    from kazma_core.spaces import scope as scope_mod

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    def _plant(thread_id: str, space: str, task_id: str) -> None:
        led = store.get_or_create(thread_id)
        led.task_id = task_id
        led.task_state = "running"
        led.tenant_id = space
        led.goal = f"Work in {space}"
        store.save(led)

    try:
        _plant("t-space-a", "space-a", "task-a")
        _plant("t-space-b", "space-b", "task-b")
        cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")

        # The old list: no tenant filter, so both spaces come back.
        old = {row.task_id for row in store.list_runtime_tasks(states=("running", "waiting"))}
        assert old == {"task-a", "task-b"}

        monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: False)
        off = {run.run_id for run in await ADAPTER.list_runs(time.time(), window_s=3600.0)}
        assert off == {"chat_task:task-a", "chat_task:task-b"}

        monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
        assert scope_mod.current_scope() is None
        assert await ADAPTER.list_runs(time.time(), window_s=3600.0) == []

        with scope_mod.bind_scope("space-a", "alice"):
            only_a = {run.run_id for run in await ADAPTER.list_runs(time.time(), window_s=3600.0)}
        assert only_a == {"chat_task:task-a"}
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
