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
                            lambda kind, cid, **kw: [stale] if cid == "rs-t-note-forgot" else real_find(kind, cid, **kw))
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
    # Stop marks its cancelled children with ``set_child_run_state`` (one
    # column, fenced by ``stop_gen``) since the 2026-12-08 review, so the tool
    # is the only site left.
    assert files == [
        "kazma-core/kazma_core/agent/child_run_tool.py",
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


def _calls_named(nodes: list[ast.AST], name: str) -> bool:
    """True when *nodes* contain a call of *name*."""
    for node in nodes:
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            func = child.func
            if isinstance(func, ast.Name) and func.id == name:
                return True
            if isinstance(func, ast.Attribute) and func.attr == name:
                return True
    return False


def _handler_name(handler: ast.ExceptHandler) -> str:
    kind = handler.type
    if isinstance(kind, ast.Name):
        return kind.id
    if isinstance(kind, ast.Attribute):
        return kind.attr
    return ""


def _funcs_named(source: str, name: str) -> list[ast.AST]:
    tree = ast.parse(source)
    return [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]


def _research_endings_without_a_note(source: str) -> list[str]:
    """Research endings that do not tell the parent task. The control is a planted copy."""
    missing: list[str] = []
    runs = _funcs_named(source, "_run")
    if not runs:
        return ["research _run"]
    for run in runs:
        handlers = [node for node in ast.walk(run) if isinstance(node, ast.ExceptHandler)]
        for label in ("CancelledError", "Exception"):
            matched = [h for h in handlers if _handler_name(h) == label]
            if not matched or not any(_calls_named(h.body, "_note_research_ended") for h in matched):
                missing.append(f"research {label}")
        cancelling = [
            node for node in ast.walk(run)
            if isinstance(node, ast.If)
            and any(isinstance(c, ast.Constant) and c.value == "cancelling" for c in ast.walk(node.test))
        ]
        if not cancelling or not any(_calls_named(node.body, "_note_research_ended") for node in cancelling):
            missing.append("research cancelling")
    settles = _funcs_named(source, "settle_unstarted")
    if not settles or not any(_calls_named(fn.body, "_note_research_ended") for fn in settles):
        missing.append("research settle_unstarted")
    return missing


def _swarm_endings_without_a_note(source: str) -> list[str]:
    """A swarm note that is not under ``if ending`` also fires for a pause."""
    finals = _funcs_named(source, "_finalize_task")
    if not finals:
        return ["swarm _finalize_task"]
    missing: list[str] = []
    for fn in finals:
        guarded = [
            node for node in ast.walk(fn)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "ending"
            and _calls_named(node.body, "_schedule_child_end_note")
        ]
        if not guarded:
            missing.append("swarm ending")
    return missing


_PLANTED_RESEARCH_ENDING = """
async def _run():
    try:
        pass
    except asyncio.CancelledError:
        await _complete_cancellation(s)
        raise
    except Exception:
        await _note_research_ended(s, "error")

async def settle_unstarted():
    await _complete_cancellation(s)
"""

_PLANTED_SWARM_ENDING = """
def _finalize_task(self):
    ending = True
    self._schedule_child_end_note(task.id, status, "")
"""


def test_research_and_swarm_endings_note_the_parent_and_a_pause_does_not():
    """Every research terminal path and a swarm ending note the parent.

    A planted cancel that only completes, and a swarm note that is not under
    ``if ending`` (so a pause would send one too), are the controls. A crawl
    has no such path: ``_CrawlJob.finish`` takes no hook.
    """
    import inspect

    from kazma_core.swarm import engine as swarm_engine
    from kazma_core.tools import research_session
    from kazma_core.web_acquire.crawl_jobs import _CrawlJob

    research = Path(research_session.__file__).read_text(encoding="utf-8")
    engine_src = Path(swarm_engine.__file__).read_text(encoding="utf-8")
    assert _research_endings_without_a_note(research) == []
    assert _swarm_endings_without_a_note(engine_src) == []
    assert _research_endings_without_a_note(_PLANTED_RESEARCH_ENDING) == [
        "research CancelledError", "research cancelling", "research settle_unstarted",
    ]
    assert _swarm_endings_without_a_note(_PLANTED_SWARM_ENDING) == ["swarm ending"]

    finish_src = inspect.getsource(_CrawlJob.finish)
    finish_args = inspect.signature(_CrawlJob.finish).parameters
    assert "deliver_child_run_end_note" not in finish_src
    assert "callback" not in finish_args and "hook" not in finish_args


def _plant_child(store, thread_id: str, kind: str, child_id: str, *, ledger_sg: int, child_sg: int, chat: str) -> None:
    led = store.get_or_create(thread_id)
    led.task_id = f"task-{thread_id}"
    led.task_state = "running"
    led.stop_gen = ledger_sg
    led.goal = "Follow the child"
    led.origin = {"platform": "telegram", "chat": chat}
    led.upsert_child_run(kind, child_id, "running", stop_gen=child_sg)
    store.save(led)


@pytest.mark.asyncio
async def test_research_error_and_cancel_send_the_child_end_note(tmp_path, monkeypatch):
    """An error, a cancel, and a pipeline that returns while cancelling each
    note the parent, using the child's stored stop_gen. A ledger whose
    stop_gen has moved is not noted (the control)."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.tools import research_pipeline as pipeline
    from kazma_core.tools import research_session as sessions
    from kazma_core.web_acquire import resources

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(resources, "_RESEARCH", resources._CapacityPool("research pipelines", 1, 0))
    monkeypatch.setattr(resources, "_RESEARCH_SESSIONS", resources._CapacityPool("background research sessions", 4, 0))
    monkeypatch.setattr(sessions, "_db_path", lambda: tmp_path / "sessions.db")
    monkeypatch.setattr(pipeline, "_get_ws_root", lambda: tmp_path)
    monkeypatch.setattr(
        "kazma_core.tools.research_readiness.research_readiness", lambda **kw: {"ready": True},
    )
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    calls: list[tuple[str, str, str, object]] = []
    sent: list[str] = []
    real = crt.deliver_child_run_end_note

    async def _spy(kind, child_id, state, *, summary="", stop_gen=None, child_space=""):
        calls.append((kind, child_id, state, stop_gen))
        return await real(kind, child_id, state, summary=summary, stop_gen=stop_gen, child_space=child_space)

    monkeypatch.setattr(crt, "deliver_child_run_end_note", _spy)
    crt._register_end_note_sender(lambda _p, chat, _t: (sent.append(chat), True)[1])

    async def _start(run, topic: str):
        monkeypatch.setattr(pipeline, "run_research_pipeline", run)
        return await sessions.start_deep_research(topic)

    try:
        gate = asyncio.Event()
        release = asyncio.Event()

        async def explode(*_a, **_k):
            gate.set()
            await release.wait()
            raise RuntimeError("pipeline broke")

        failed = await _start(explode, "error path")
        await asyncio.wait_for(gate.wait(), 15)
        _plant_child(store, "t-live-err", "research", failed.id, ledger_sg=1, child_sg=1, chat="chat-live")
        _plant_child(store, "t-stale-err", "research", failed.id, ledger_sg=5, child_sg=1, chat="chat-stale")
        err_task = sessions._RUNNING[failed.id]
        release.set()
        await err_task
        assert ("research", failed.id, "error", None) in calls
        assert sent == ["chat-live"]
        live = store.active_for("t-live-err")
        stale = store.active_for("t-stale-err")
        assert any(c.get("state") == "error" for c in live.child_runs)
        assert any(c.get("state") == "running" for c in stale.child_runs)

        held = asyncio.Event()

        async def hang(*_a, **_k):
            held.set()
            await asyncio.Event().wait()

        cancelled = await _start(hang, "cancel path")
        await asyncio.wait_for(held.wait(), 15)
        _plant_child(store, "t-cancel", "research", cancelled.id, ledger_sg=2, child_sg=2, chat="chat-cancel")
        task = sessions._RUNNING[cancelled.id]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert ("research", cancelled.id, "cancelled", None) in calls
        assert "chat-cancel" in sent

        seen = asyncio.Event()
        go = asyncio.Event()
        holder: dict[str, str] = {}

        async def return_while_cancelling(*_a, **_k):
            seen.set()
            await go.wait()
            sessions.update_session(
                holder["id"], status="cancelling", stage="cancelling", message="Cancellation requested",
            )
            return "a finished report"

        quiet = await _start(return_while_cancelling, "cancelling return")
        holder["id"] = quiet.id
        await asyncio.wait_for(seen.wait(), 15)
        _plant_child(store, "t-quiet", "research", quiet.id, ledger_sg=0, child_sg=0, chat="chat-quiet")
        quiet_task = sessions._RUNNING[quiet.id]
        go.set()
        await quiet_task
        assert ("research", quiet.id, "cancelled", None) in calls
        assert "chat-quiet" in sent
        assert sessions.get_session(quiet.id).status == "cancelled"
    finally:
        crt._register_end_note_sender(None)
        tl.reset_ledger_store()


@pytest.mark.asyncio
async def test_swarm_ending_sends_the_child_end_note_and_a_pause_does_not(tmp_path, monkeypatch):
    """A failed swarm ending notes the parent once. A pause does not, and a
    second finalize of the same ending does not note again."""
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.background import background_tasks
    from kazma_core.swarm.config import SwarmConfig
    from kazma_core.swarm.engine import SwarmEngine
    from kazma_core.swarm.task import SwarmTask

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    calls: list[tuple[str, str, str, object]] = []
    sent: list[str] = []
    real = crt.deliver_child_run_end_note

    async def _spy(kind, child_id, state, *, summary="", stop_gen=None, child_space=""):
        calls.append((kind, child_id, state, stop_gen))
        return await real(kind, child_id, state, summary=summary, stop_gen=stop_gen, child_space=child_space)

    monkeypatch.setattr(crt, "deliver_child_run_end_note", _spy)
    crt._register_end_note_sender(lambda _p, chat, _t: (sent.append(chat), True)[1])
    try:
        _plant_child(store, "t-swarm", "swarm", "swarm-fail-1", ledger_sg=3, child_sg=3, chat="chat-swarm")
        _plant_child(store, "t-swarm-stale", "swarm", "swarm-fail-1", ledger_sg=9, child_sg=3, chat="chat-swarm-stale")
        _plant_child(store, "t-pause", "swarm", "swarm-pause-1", ledger_sg=0, child_sg=0, chat="chat-pause")
        engine = SwarmEngine(SwarmConfig(enabled=True, workers=[]), task_store=None)
        failed = SwarmTask(prompt="count the shops", id="swarm-fail-1")
        engine._finalize_task(failed, worker_results=[], status="failed", duration_seconds=0.1, error="disk full")
        pending = [t for t in background_tasks() if t.get_name() == "swarm-child-end:swarm-fail-1"]
        assert pending, "a terminal swarm ending schedules the child-run note"
        await asyncio.wait_for(asyncio.gather(*pending), 5)
        assert ("swarm", "swarm-fail-1", "failed", None) in calls
        assert sent == ["chat-swarm"]
        assert any(c.get("state") == "failed" for c in store.active_for("t-swarm").child_runs)
        assert any(c.get("state") == "running" for c in store.active_for("t-swarm-stale").child_runs)

        before = len(calls)
        engine._finalize_task(failed, worker_results=[], status="failed", duration_seconds=0.1, error="disk full")
        assert [t for t in background_tasks() if t.get_name() == "swarm-child-end:swarm-fail-1"] == []
        assert len(calls) == before

        paused = SwarmTask(prompt="wait for approval", id="swarm-pause-1")
        engine._finalize_task(paused, worker_results=[], status="paused", duration_seconds=0)
        assert ("swarm", "swarm-pause-1", "paused", None) not in calls
        assert "chat-pause" not in sent
        assert any(c.get("state") == "running" for c in store.active_for("t-pause").child_runs)
    finally:
        crt._register_end_note_sender(None)
        tl.reset_ledger_store()
