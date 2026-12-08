"""Stage 3b: wait_for_child_run, child_runs tracking, registers, and end-of-job notes."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import pytest


@pytest.mark.asyncio
async def test_wait_for_child_run_research_waits_stamps_heartbeat_and_records_child(tmp_path, monkeypatch):
    """Spec §11 & §16 (stage 4): research child run is waited on, heartbeat stamped,
    recorded in child_runs, then the next step can read its result."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import supervisor_watchdog as wd
    from kazma_core.agent import task_ledger as tl
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_core.tools import research_session as rs

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(crt, "_POLL_INTERVAL_S", 0.02)
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tid = "t-child-research-1"
    led = store.get_or_create(tid)
    led.task_id = "task-cr-1"
    led.task_state = "running"
    led.goal = "Run research then summarize"
    store.save(led)

    sess = rs.create_session("Quantum batteries")
    rs.update_session(sess.id, status="running", stage="searching")

    heartbeats: list[tuple[str, str]] = []
    orig_hb = wd.record_heartbeat
    monkeypatch.setattr(
        crt,
        "record_heartbeat",
        lambda t, *, phase="": (heartbeats.append((t, phase)), orig_hb(t, phase=phase)),
    )

    async def _finish_soon() -> None:
        await asyncio.sleep(0.06)
        rs.update_session(sess.id, status="done", stage="done", summary="Key finding: 400 Wh/kg.", sources=5)

    tok = _current_thread_id.set(tid)
    try:
        finisher = asyncio.create_task(_finish_soon())
        raw = await crt.wait_for_child_run_impl("research", sess.id, timeout_s=5.0)
        await finisher
        data = json.loads(raw)
        assert data["kind"] == "research"
        assert data["id"] == sess.id
        assert data["state"] == "done"
        assert "400 Wh/kg" in data["summary"]
        assert any(t == tid and ph == "waiting:research" for t, ph in heartbeats)

        updated = store.active_for(tid)
        assert updated is not None
        assert any(c.get("kind") == "research" and c.get("id") == sess.id and c.get("state") == "done" for c in updated.child_runs)
    finally:
        _current_thread_id.reset(tok)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_wait_for_child_run_returns_early_on_stop_gen_advance(tmp_path, monkeypatch):
    """Spec §11: wait_for_child_run returns early when stop_gen moves, with negative control."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_core.tools import research_session as rs

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(crt, "_POLL_INTERVAL_S", 0.02)
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tid = "t-child-stopgen-1"
    led = store.get_or_create(tid)
    led.task_id = "task-sg-1"
    led.task_state = "running"
    led.stop_gen = 1
    store.save(led)

    sess = rs.create_session("Long topic")
    rs.update_session(sess.id, status="running", stage="searching")

    loop = asyncio.get_running_loop()
    first_poll = asyncio.Event()
    orig_query = crt._query_research
    poll_count = {"n": 0}

    def _signalling_query(cid: str):
        poll_count["n"] += 1
        if poll_count["n"] == 2:
            loop.call_soon_threadsafe(first_poll.set)
        return orig_query(cid)

    monkeypatch.setattr(crt, "_query_research", _signalling_query)

    async def _bump_stop_gen() -> None:
        await first_poll.wait()
        cur = store.active_for(tid)
        assert cur is not None
        cur.stop_gen = 2
        cur.task_state = "stopped"
        store.save(cur)

    tok = _current_thread_id.set(tid)
    try:
        stopper = asyncio.create_task(_bump_stop_gen())
        raw = await crt.wait_for_child_run_impl("research", sess.id, timeout_s=10.0)
        await stopper
        data = json.loads(raw)
        assert data["stopped"] is True
        assert data["state"] == "stopped"

        # Negative control: if stop_gen does NOT move and timeout_s is short, returns STILL_RUNNING_PREFIX.
        raw_still = await crt.wait_for_child_run_impl("research", sess.id, timeout_s=0.03)
        from kazma_core.agent.tool_loop_breaker import STILL_RUNNING_PREFIX, _is_progress_wait

        assert raw_still.startswith(STILL_RUNNING_PREFIX)
        assert _is_progress_wait(raw_still, "wait_for_child_run") is True
    finally:
        _current_thread_id.reset(tok)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_deliver_child_run_end_note_en_ar_and_drops_stale_stop_gen(tmp_path, monkeypatch):
    """End-of-job note goes to origin chat in EN/AR; dropped when stop_gen moved or stopped."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    sent_msgs: list[tuple[str, str, str]] = []
    crt._register_end_note_sender(lambda p, c, t: (sent_msgs.append((p, c, t)), True)[1])
    try:
        # English origin
        led_en = store.get_or_create("t-note-en")
        led_en.task_id = "task-en"
        led_en.task_state = "running"
        led_en.goal = "Research climate policy"
        led_en.origin = {"platform": "telegram", "chat": "chat-101"}
        led_en.upsert_child_run("research", "rs-en-1", "running", stop_gen=0)
        store.save(led_en)

        # Arabic origin
        led_ar = store.get_or_create("t-note-ar")
        led_ar.task_id = "task-ar"
        led_ar.task_state = "running"
        led_ar.goal = "ابحث في سياسات المناخ وأعد تقريراً"
        led_ar.origin = {"platform": "discord", "chat": "chat-202"}
        led_ar.upsert_child_run("research", "rs-ar-1", "running", stop_gen=0)
        store.save(led_ar)

        # Stopped task (stale stop_gen) -> must be dropped
        led_stopped = store.get_or_create("t-note-stopped")
        led_stopped.task_id = "task-st"
        led_stopped.task_state = "stopped"
        led_stopped.stop_gen = 3
        led_stopped.goal = "Cancelled task"
        led_stopped.origin = {"platform": "telegram", "chat": "chat-303"}
        led_stopped.upsert_child_run("research", "rs-st-1", "running", stop_gen=1)
        store.save(led_stopped)

        assert await crt.deliver_child_run_end_note("research", "rs-en-1", "done", summary="All done") == 1
        assert await crt.deliver_child_run_end_note("research", "rs-ar-1", "done", summary="تم البحث") == 1
        assert await crt.deliver_child_run_end_note("research", "rs-st-1", "done", summary="Late") == 0

        assert len(sent_msgs) == 2
        assert sent_msgs[0][0] == "telegram" and "finished" in sent_msgs[0][2]
        assert sent_msgs[1][0] == "discord" and "انتهت" in sent_msgs[1][2]
    finally:
        crt._register_end_note_sender(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_wait_for_child_run_registers_and_no_interrupt():
    """Verify every register declaration and that child_run_tool never uses interrupt()."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent.tool_loop_breaker import WAITING_TOOLS
    from kazma_core.safety.hitl import TOOL_TIERS
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile
    from kazma_core.spaces.tools import SPACE
    from kazma_core.store_registry import TOOL_WRITES

    assert TOOL_TIERS.get("wait_for_child_run") == "read"
    assert get_effect_profile("wait_for_child_run").effect == EffectKind.READ
    assert "wait_for_child_run" in TOOL_WRITES
    assert "wait_for_child_run" in WAITING_TOOLS
    assert "wait_for_child_run" in SPACE

    import ast

    tree = ast.parse(Path(crt.__file__).read_text(encoding="utf-8"))
    calls = [
        n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    ]
    assert "interrupt" not in calls


@pytest.mark.asyncio
async def test_an_end_note_after_a_forget_writes_nothing_back(tmp_path, monkeypatch):
    """The 3a-3f review (2026-12-08): the end note saved the whole stale row it
    had read, so a forget between the read and the save put the forgotten goal
    back (and the note quoted it). Now only ``child_runs`` is written, and
    nothing when ``stop_gen`` moved; the control is the same note with no
    forget in between, which records the state."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        for tid in ("t-note-forgot", "t-note-kept"):
            led = store.get_or_create(tid)
            led.task_id, led.task_state, led.goal = f"task-{tid}", "running", "SECRET-GOAL-ZEPHYR"
            led.upsert_child_run("research", f"rs-{tid}", "running", stop_gen=0)
            store.save(led)
        stale = store.active_for("t-note-forgot")
        store.scrub_thread("t-note-forgot", reason="forgotten")
        real_find = store.find_by_child_run
        monkeypatch.setattr(store, "find_by_child_run",
                            lambda kind, cid: [stale] if cid == "rs-t-note-forgot" else real_find(kind, cid))
        await crt.deliver_child_run_end_note("research", "rs-t-note-forgot", "done")
        cur = store.active_for("t-note-forgot")  # the forget closed the row
        assert cur is None or "ZEPHYR" not in (cur.goal or "")

        await crt.deliver_child_run_end_note("research", "rs-t-note-kept", "done")
        kept = store.active_for("t-note-kept")
        assert [c.get("state") for c in kept.child_runs] == ["done"]
    finally:
        tl.reset_ledger_store()


def _upsert_sites(source: str) -> list[ast.Call]:
    tree = ast.parse(source)
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "upsert_child_run"
    ]


def _enclosing_function(source: str, lineno: int) -> ast.AST | None:
    best = None
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= lineno <= (node.end_lineno or lineno):
            if best is None or node.lineno >= best.lineno:
                best = node
    return best


def _calls(fn: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            func = node.func
            names.add(func.id if isinstance(func, ast.Name) else getattr(func, "attr", ""))
    return names


def test_child_attach_sites_require_a_runtime_task():
    """Every production ``upsert_child_run`` is behind a runtime-task guard.

    The class is attaching a child. The plant is a function that does it
    through ``get_or_create`` with no task check: the same scan must name it.
    """
    root = Path(__file__).resolve().parents[1] / "kazma-core"
    sites: list[tuple[str, int, set[str]]] = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "upsert_child_run" not in text:
            continue
        rel = path.relative_to(root.parent).as_posix()
        for call in _upsert_sites(text):
            fn = _enclosing_function(text, call.lineno)
            assert fn is not None
            sites.append((rel, call.lineno, _calls(fn)))
    files = sorted({rel for rel, _, _ in sites})
    assert files == [
        "kazma-core/kazma_core/agent/child_run_tool.py",
        "kazma-core/kazma_core/agent/task_stop.py",
    ]
    for rel, _lineno, calls in sites:
        if rel.endswith("child_run_tool.py"):
            assert "_require_runtime_task" in calls
            assert "get_or_create" not in calls
        else:
            assert "task_id" in Path(root.parent, rel).read_text(encoding="utf-8")

    def _unprotected(source: str) -> list[str]:
        named: list[str] = []
        for call in _upsert_sites(source):
            fn = _enclosing_function(source, call.lineno)
            calls = _calls(fn) if fn is not None else set()
            if "get_or_create" in calls and "_require_runtime_task" not in calls:
                named.append(getattr(fn, "name", "?"))
        return named

    for rel, _lineno, _calls_here in sites:
        if rel.endswith("child_run_tool.py"):
            assert _unprotected(Path(root.parent, rel).read_text(encoding="utf-8")) == []
    planted = "def bad(store, led):\n    store.get_or_create('t')\n    led.upsert_child_run('research', 'c', 'running')\n"
    assert _unprotected(planted) == ["bad"]


@pytest.mark.asyncio
async def test_wait_refuses_unless_a_runtime_task_is_active(tmp_path, monkeypatch):
    """Stop skips ``child_runs`` when the active row has an empty ``task_id``.

    ``wait_for_child_run`` used to record a child on that row through
    ``get_or_create``. It now refuses before any write. The same refuse covers
    every kind in ``CHILD_RUN_KINDS`` and a thread with no ledger at all. The
    control is a row whose ``task_id`` is set: the wait records the child.
    """
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_stop
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_core.tools import research_session as rs

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    sess = rs.create_session("Batteries")
    rs.update_session(sess.id, status="done", stage="done", summary="400 Wh/kg")
    try:
        empty = store.get_or_create("t-empty-task")
        empty.task_state = "running"
        empty.goal = "a plan, not a runtime task"
        store.save(empty)
        assert empty.task_id == ""

        tok = _current_thread_id.set("t-empty-task")
        try:
            for kind in crt.CHILD_RUN_KINDS:
                with pytest.raises(RefusedBeforeEffect, match="active long task"):
                    await crt.wait_for_child_run_impl(kind, sess.id, timeout_s=5.0)
        finally:
            _current_thread_id.reset(tok)
        still = store.active_for("t-empty-task")
        assert still is not None and still.child_runs == []
        stopped = await task_stop.stop_task_and_children("t-empty-task")
        assert stopped["stopped"] is False
        assert stopped["children_cancelled"] == []

        tok = _current_thread_id.set("t-no-ledger")
        try:
            with pytest.raises(RefusedBeforeEffect, match="active long task"):
                await crt.wait_for_child_run_impl("research", sess.id, timeout_s=5.0)
        finally:
            _current_thread_id.reset(tok)
        assert store.active_for("t-no-ledger") is None

        live = store.get_or_create("t-live-task")
        live.task_id = "task-live"
        live.task_state = "running"
        store.save(live)
        tok = _current_thread_id.set("t-live-task")
        try:
            raw = await crt.wait_for_child_run_impl("research", sess.id, timeout_s=5.0)
        finally:
            _current_thread_id.reset(tok)
        data = json.loads(raw)
        assert data["state"] == "done"
        recorded = store.active_for("t-live-task")
        assert any(c.get("id") == sess.id and c.get("kind") == "research" for c in recorded.child_runs)
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _substring_child_lookups(source: str) -> list[str]:
    """Lines that find a child run by a substring. The match is the exact id."""
    return [line.strip() for line in source.splitlines() if "child_runs LIKE" in line]


def test_find_by_child_run_matches_the_exact_id_in_its_space(tmp_path, monkeypatch):
    """The same child id in two spaces is two children. A bound lookup returns
    only that space's ledger; with nothing bound it returns nothing. A shorter
    id is not a match (the control). With Spaces off, both ledgers are returned."""
    from kazma_core.agent import task_ledger as tl
    from kazma_core.spaces import scope as scope_mod

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    def _plant(tid: str, space: str, child_id: str, kind: str = "research") -> None:
        led = store.get_or_create(tid)
        led.task_id = f"task-{tid}"
        led.task_state = "running"
        led.tenant_id = space
        led.upsert_child_run(kind, child_id, "running", stop_gen=0)
        store.save(led)

    try:
        _plant("t-space-a", "space-a", "rs-same")
        _plant("t-space-b", "space-b", "rs-same")
        _plant("t-longer", "space-a", "rs-same-longer")
        _plant("t-crawl", "space-a", "rs-same", kind="crawl")

        off = {led.thread_id for led in store.find_by_child_run("research", "rs-same")}
        assert off == {"t-space-a", "t-space-b"}
        assert store.find_by_child_run("research", "rs-sam") == []
        assert store.find_by_child_run("research", "rs-same-longer")[0].thread_id == "t-longer"

        monkeypatch.setattr(scope_mod, "spaces_enforced", lambda: True)
        assert store.find_by_child_run("research", "rs-same") == []
        with scope_mod.bind_scope("space-a", "alice"):
            bound_a = {led.thread_id for led in store.find_by_child_run("research", "rs-same")}
            crawl = {led.thread_id for led in store.find_by_child_run("crawl", "rs-same")}
        assert bound_a == {"t-space-a"}
        assert crawl == {"t-crawl"}
        with scope_mod.bind_scope("space-b", "bob"):
            bound_b = {led.thread_id for led in store.find_by_child_run("research", "rs-same")}
        assert bound_b == {"t-space-b"}

        source = Path(tl.__file__).read_text(encoding="utf-8")
        assert _substring_child_lookups(source) == []
        assert _substring_child_lookups("SELECT child_runs LIKE ?") == ["SELECT child_runs LIKE ?"]
    finally:
        tl.reset_ledger_store()
