"""Background research a long task starts is its child from the start.

Only ``wait_for_child_run`` recorded a child on its task, so research a task
started and polled with ``research_session_status``, or stopped before its
first wait, was no child at all: the task's Stop cancelled only recorded
children and the research ran on, and its end note found no parent. The
child is now attached as it is admitted, under the generation read when it
was asked for; a task stopped meanwhile refuses it.
"""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def world(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.tools import research_session as rs
    from kazma_core.web_acquire import resources

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(rs, "_db_path", lambda: tmp_path / "research_sessions.db")
    monkeypatch.setattr(rs, "_RUNNING", {})
    monkeypatch.setattr(rs, "_SUBS", {})
    monkeypatch.setattr(resources, "_RESEARCH_SESSIONS", resources._CapacityPool("background research sessions", 2, 0))
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setattr("kazma_core.workspace.binding.resolve_active_root", lambda: root)
    sent: list[tuple[str, str, str]] = []
    crt._register_end_note_sender(lambda p, c, t: (sent.append((p, c, t)), True)[1])
    try:
        yield store, rs, sent
    finally:
        crt._register_end_note_sender(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _running_task(store, tid: str):
    led = store.get_or_create(tid)
    led.task_id, led.task_state, led.stop_gen = "task-1", "running", 1
    led.goal = "Compare solar panel efficiency studies"
    led.origin = {"platform": "telegram", "chat": "chat-1"}
    store.save(led)


async def _start(rs, tid: str | None, monkeypatch, *, hold: bool):
    from kazma_core.safety.hitl import _current_thread_id

    started = asyncio.Event()

    async def pipeline(topic, **kwargs):
        started.set()
        if hold:
            await asyncio.sleep(3600)
        return "# Deep research complete\n\n**Topic:** x\n**Sources acquired:** 2\n"

    monkeypatch.setattr("kazma_core.tools.research_pipeline.run_research_pipeline", pipeline)
    token = _current_thread_id.set(tid)
    try:
        sess = await rs.start_deep_research("solar panel efficiency", depth="brief", max_sources=2)
    finally:
        _current_thread_id.reset(token)
    return sess, started


async def _settled(rs, session_id: str):
    task = rs._RUNNING.get(session_id)
    if task is not None:
        await asyncio.wait({task}, timeout=10)
    async with asyncio.timeout(10):
        while rs._RUNNING.get(session_id) is not None:
            await asyncio.sleep(0.01)
    return rs.get_session(session_id)


@pytest.mark.asyncio
async def test_the_task_s_stop_reaches_research_it_never_waited_on(world, monkeypatch):
    from kazma_core.agent import task_stop as ts

    store, rs, _sent = world
    _running_task(store, "t-research")
    sess, started = await _start(rs, "t-research", monkeypatch, hold=True)
    await asyncio.wait_for(started.wait(), 10)
    assert [c["id"] for c in store.active_for("t-research").child_runs] == [sess.id]
    stopped = await ts.stop_task_and_children("t-research", wait_timeout_s=5)
    assert {"kind": "research", "id": sess.id} in stopped["children_cancelled"]
    assert (await _settled(rs, sess.id)).status == "cancelled"


@pytest.mark.asyncio
async def test_the_end_note_finds_the_task_that_started_the_research(world, monkeypatch):
    store, rs, sent = world
    _running_task(store, "t-note")
    sess, _started = await _start(rs, "t-note", monkeypatch, hold=False)
    assert (await _settled(rs, sess.id)).status == "done"
    assert [(p, c) for p, c, _t in sent] == [("telegram", "chat-1")]


@pytest.mark.asyncio
async def test_a_task_stopped_while_research_was_admitted_refuses_it(world, monkeypatch):
    from kazma_core.agent import child_run_tool as crt

    store, rs, _sent = world
    _running_task(store, "t-late")
    read = crt.running_task_generation

    def stopped_right_after_the_read(tid):
        generation = read(tid)
        led = store.active_for(tid)
        led.stop_gen, led.task_state = generation + 1, "stopped"
        store.save(led)
        return generation

    monkeypatch.setattr(crt, "running_task_generation", stopped_right_after_the_read)
    sess, started = await _start(rs, "t-late", monkeypatch, hold=True)
    assert sess.status == "cancelled"
    assert not started.is_set() and rs._RUNNING.get(sess.id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["stop", "restart"])
async def test_a_start_cut_while_its_child_is_attached_settles_both_records(world, monkeypatch, cut):
    # The caller was cancelled as the ledger write began: the write finished,
    # the child stayed "running" on its task and the session "pending", with
    # no runner in this process that would ever end either.
    import threading

    from kazma_core.agent import child_run_tool as crt
    from kazma_core.shutdown import reset_shutdown, signal_shutdown

    store, rs, _sent = world
    _running_task(store, "t-attach")
    entered, release = threading.Event(), threading.Event()
    attach = crt.attach_child_run

    def slow_attach(*args):
        entered.set()
        release.wait(5)
        return attach(*args)

    monkeypatch.setattr(crt, "attach_child_run", slow_attach)
    start = asyncio.create_task(_start(rs, "t-attach", monkeypatch, hold=True))
    assert await asyncio.to_thread(entered.wait, 5)
    try:
        if cut == "restart":
            signal_shutdown()
        start.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await start
    finally:
        reset_shutdown()
    child = store.active_for("t-attach").child_runs[0]
    sess = rs.get_session(child["id"])
    assert rs._RUNNING.get(sess.id) is None
    if cut == "stop":
        assert (sess.status, child["state"]) == ("cancelled", "cancelled"), (sess.to_dict(), child)
    else:
        # A restart leaves it resumable, and saying so: nothing had begun.
        assert (sess.status, child["state"]) == ("interrupted", "interrupted"), (sess.to_dict(), child)
        assert "before this research began" in sess.message


@pytest.mark.asyncio
async def test_negative_control_research_outside_a_task_is_nobody_s_child(world, monkeypatch):
    store, rs, sent = world
    sess, _started = await _start(rs, "t-no-task", monkeypatch, hold=False)
    assert (await _settled(rs, sess.id)).status == "done"
    assert store.active_for("t-no-task") is None and sent == []
