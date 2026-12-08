"""Stage 3b: wait_for_child_run, child_runs tracking, registers, and end-of-job notes."""

from __future__ import annotations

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
