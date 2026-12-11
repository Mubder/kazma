"""Stage 3d: Stop with child runs, bounded_cancel, and stale stop_gen drop (Spec §7, §16)."""

from __future__ import annotations

import asyncio

import pytest


@pytest.mark.asyncio
async def test_stop_at_step_3_cancels_child_research_and_drops_late_result(tmp_path, monkeypatch):
    """Spec §7 & §16 (stage 3): Stop at step 3 ends the task, cancels its child
    research run with bounded_cancel, and drops a late completion with older stop_gen."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_stop as ts
    from kazma_core.tools import research_session as rs

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    sent: list[tuple[str, str, str]] = []
    crt._register_end_note_sender(lambda p, c, t: (sent.append((p, c, t)), True)[1])

    tid = "t-stop-step3"
    sess = rs.create_session("Deep market analysis")
    rs.update_session(sess.id, status="running", stage="searching")

    # Attach a live fake asyncio task in research_session._RUNNING to verify bounded_cancel awaits it.
    cancelled_flag = {"hit": False}

    async def _fake_research_worker() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled_flag["hit"] = True
            raise

    live_task = asyncio.create_task(_fake_research_worker())
    with rs._RUNNING_LOCK:
        rs._RUNNING[sess.id] = live_task

    try:
        led = store.get_or_create(tid)
        led.task_id = "task-stop-3"
        led.task_state = "running"
        led.stop_gen = 1
        led.goal = "7-step market analysis"
        led.origin = {"platform": "telegram", "chat": "chat-stop-3"}
        led.steps = [
            tl.LedgerStep(text="Step 1", status="done", id="s1", kind="read"),
            tl.LedgerStep(text="Step 2", status="done", id="s2", kind="read"),
            tl.LedgerStep(text="Step 3 research", status="running", id="s3", kind="read"),
        ]
        led.upsert_child_run("research", sess.id, "running", stop_gen=1)
        store.save(led)

        # Negative control check BEFORE Stop: stop_gen 1 is NOT stale.
        assert ts._is_stale_stop_gen(tid, 1) is False

        res = await ts.stop_task_and_children(tid, reason="cancelled", wait_timeout_s=2.0)
        assert res["stopped"] is True
        assert res["stop_gen"] == 2
        assert {"kind": "research", "id": sess.id} in res["children_cancelled"]
        assert cancelled_flag["hit"] is True
        assert live_task.cancelled() or live_task.done()
        assert ts._is_stale_stop_gen(tid, 1) is True

        cur = store.active_for(tid)
        assert cur is not None
        assert cur.task_state == "stopped"
        assert cur.stop_gen == 2

        # Late completion carrying older stop_gen=1 must be dropped (no end-of-job note sent).
        delivered = await crt.deliver_child_run_end_note(
            "research", sess.id, "done", summary="Late result", stop_gen=1
        )
        assert delivered == 0
        assert sent == []
    finally:
        with rs._RUNNING_LOCK:
            rs._RUNNING.pop(sess.id, None)
        if not live_task.done():
            live_task.cancel()
        crt._register_end_note_sender(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_stop_task_and_children_noop_when_switch_off(tmp_path, monkeypatch):
    """Switch off -> stop_task_and_children is a complete no-op."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_stop as ts

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    try:
        led = store.get_or_create("t-stop-off")
        led.goal = "Legacy goal"
        store.save(led)

        res = await ts.stop_task_and_children("t-stop-off")
        assert res == {"stopped": False, "stop_gen": 0, "children_cancelled": []}
        assert store.active_for("t-stop-off").goal == "Legacy goal"
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _plant(store, tid: str, kind: str, cid: str):
    from kazma_core.agent import task_ledger as tl

    led = store.get_or_create(tid)
    led.task_id = f"task-{tid}"
    led.task_state = "running"
    led.upsert_child_run(kind, cid, "running", stop_gen=0)
    store.save(led)
    return tl


@pytest.mark.asyncio
async def test_a_failed_child_cancel_is_not_reported_as_cancelled(tmp_path, monkeypatch):
    """A research cancel that is refused, with no task in this process, must not
    mark the child cancelled. The same rule covers a swarm cancel that raises.
    A cancel that is accepted, and a refused cancel whose task is awaited to
    its end, do mark the child cancelled (the control).
    """
    import inspect

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_stop as ts
    from kazma_core.tools import research_session as rs

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    def _busy(_cid: str):
        raise rs.ResearchSessionBusyError("owned by another live process")

    monkeypatch.setattr(rs, "cancel_session", _busy)
    try:
        _plant(store, "t-busy", "research", "rs-busy")
        res = await ts.stop_task_and_children("t-busy", wait_timeout_s=1.0)
        assert res["stopped"] is True
        assert res["children_cancelled"] == []
        busy = store.active_for("t-busy")
        assert busy.child_runs[0]["state"] == "running"

        async def _dies() -> None:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                raise

        ending = asyncio.create_task(_dies())
        with rs._RUNNING_LOCK:
            rs._RUNNING["rs-ending"] = ending
        _plant(store, "t-ending", "research", "rs-ending")
        res_end = await ts.stop_task_and_children("t-ending", wait_timeout_s=2.0)
        assert {"kind": "research", "id": "rs-ending"} in res_end["children_cancelled"]
        assert ending.cancelled() or ending.done()
        assert store.active_for("t-ending").child_runs[0]["state"] == "cancelled"

        class _Engine:
            def cancel_task(self, _cid: str) -> None:
                raise RuntimeError("swarm busy")

        import kazma_core.swarm as swarm_pkg

        monkeypatch.setattr(swarm_pkg, "get_swarm_engine", lambda: _Engine())
        _plant(store, "t-swarm", "swarm", "sw-busy")
        res_sw = await ts.stop_task_and_children("t-swarm", wait_timeout_s=1.0)
        assert res_sw["children_cancelled"] == []
        assert store.active_for("t-swarm").child_runs[0]["state"] == "running"

        accepted = rs.create_session("Accepted cancel")
        monkeypatch.setattr(rs, "cancel_session", lambda cid: rs.get_session(cid))
        _plant(store, "t-ok", "research", accepted.id)
        res_ok = await ts.stop_task_and_children("t-ok", wait_timeout_s=1.0)
        assert {"kind": "research", "id": accepted.id} in res_ok["children_cancelled"]
        assert store.active_for("t-ok").child_runs[0]["state"] == "cancelled"

        # The plant: research used to end with an unconditional ``return True``.
        assert "return True" not in inspect.getsource(ts._cancel_research_child)
        assert "return False" in inspect.getsource(ts._cancel_swarm_child)
        assert "return False" in inspect.getsource(ts._cancel_crawl_child)
    finally:
        with rs._RUNNING_LOCK:
            task = rs._RUNNING.pop("rs-ending", None)
        if task is not None and not task.done():
            task.cancel()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_stop_ends_a_background_crawl_and_it_never_resumes_by_itself(tmp_path, monkeypatch):
    """The 3a-3f review (2026-12-08): Stop looked up crawl functions that did
    not exist, so a crawl child kept running and was never marked. Now the
    crawl's task (``kb-crawl:<id>``, as the Knowledge route names it) is
    cancelled within its bound, and the row is ``interrupted_by: stopped``, so
    the next start does not resume it (a reload's ``process_ended`` would).
    The control: a crawl running with no task here (another process owns it)
    is not reported stopped."""
    from kazma_core import config_store
    from kazma_core.background import spawn_background
    from kazma_core.web_acquire import crawl_jobs

    store = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    monkeypatch.setenv("KAZMA_ACQUISITION_MODE", "local_only")
    policy = dict(mode="local_only", providers=[], robots=False, max_pages=2, scope="tree", delay_ms=0)
    try:
        job = crawl_jobs.start("stop-lib", "https://docs.example/", policy, kind="site")

        async def _crawl() -> None:
            try:
                await asyncio.Event().wait()
            finally:
                await crawl_jobs.call(job.finish, "interrupted")

        task = spawn_background(_crawl(), name=f"kb-crawl:{job.job_id}")
        await asyncio.sleep(0)
        assert await crawl_jobs.stop(job.job_id, wait_s=2.0) is True
        assert task.done()
        row = crawl_jobs.inspect_jobs(job.job_id)
        assert row["status"] == "interrupted" and row.get("interrupted_by") == "stopped"
        assert crawl_jobs.auto_resume_due(row) is False

        other = crawl_jobs.start("stop-lib-2", "https://docs2.example/", policy, kind="site")
        assert await crawl_jobs.stop(other.job_id, wait_s=0.5) is False
        assert crawl_jobs.inspect_jobs(other.job_id)["status"] == "running"
        await crawl_jobs.call(other.finish, "interrupted")
    finally:
        store.close()


def test_a_crawl_child_is_found_with_its_state(tmp_path, monkeypatch):
    """The crawl-stop takeover (2026-12-08): ``_query_crawl`` read the job's own
    row as a mapping of rows, so every crawl child was "not found" and a wait on
    one ended at once. The control is a job id that does not exist."""
    from kazma_core import config_store
    from kazma_core.agent import child_run_tool as crt
    from kazma_core.web_acquire import crawl_jobs

    store = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: store)
    monkeypatch.setenv("KAZMA_ACQUISITION_MODE", "local_only")
    policy = dict(mode="local_only", providers=[], robots=False, max_pages=2, scope="tree", delay_ms=0)
    try:
        job = crawl_jobs.start("query-lib", "https://docs.example/", policy, kind="site")
        found, state, terminal, details = crt._query_crawl(job.job_id)
        assert (found, state, terminal) == (True, "running", False)
        assert details["library"] == "query-lib"
        job.finish("completed")
        assert crt._query_crawl(job.job_id)[:3] == (True, "completed", True)
        assert crt._query_crawl("no-such-job")[:2] == (False, "not_found")
    finally:
        store.close()
