"""Stage 1 liveness tests, negative controls, and turn-path ticker gate.

Covers:
1. Heartbeat phase + 10 s ticker during tool awaits and in-flight model calls.
2. Stall rule (``supervisor_watchdog.supervised_invoke``), web detached-pump
   reaper (``active_turns.pump_is_stalled``, ``active_turns.reap_stale_turn``),
   and Runs page (``runs_chat_turn.ADAPTER`` + ``runs.contract.judge``) reading
   the heartbeat: a 6-minute fake tool is never cancelled as stalled/detached
   and never shown stalled.
3. Negative controls: the same scenarios with the heartbeat ticker removed
   (planted) fail (cancelled / reaped / shown stalled).
4. ``research_session_status`` in ``tool_loop_breaker.WAITING_TOOLS``.
5. ``start_deep_research`` spawns via ``spawn_background``, not bare
   ``asyncio.create_task``.
6. AST gate (§28, §35) finding every unticked tool await or model call in the
   turn path, with planted violations as negative controls.
"""

from __future__ import annotations

import ast
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests._source_segment import source_segment

REPO_ROOT = Path(__file__).resolve().parents[1]


# ── Fake monotonic clock helper (no real 6-minute waits) ──────────────


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


@asynccontextmanager
async def _noop_ticker(*_args: Any, **_kwargs: Any):
    """Planted negative-control replacement for ``heartbeat_ticker``."""
    yield


# ── 1. Heartbeat phase & ticker basics ────────────────────────────────


def test_heartbeat_records_phase_and_freshness(monkeypatch):
    from kazma_core.agent import supervisor_watchdog as sw

    clock = _FakeClock(5000.0)
    monkeypatch.setattr(sw, "_now", clock.monotonic)

    tid = "t-stage1-basic"
    sw.reset_heartbeat(tid)
    try:
        assert sw.get_heartbeat(tid) is None
        assert sw.get_heartbeat_phase(tid) == ""
        assert sw.is_heartbeat_fresh(tid) is False

        sw.record_heartbeat(tid, phase="tool:slow_tool")
        assert sw.get_heartbeat(tid) == 5000.0
        assert sw.get_heartbeat_phase(tid) == "tool:slow_tool"
        assert sw.is_heartbeat_fresh(tid) is True

        clock.advance(119.9)
        assert sw.is_heartbeat_fresh(tid) is True

        clock.advance(0.2)  # 120.1 s elapsed -> no longer fresh
        assert sw.is_heartbeat_fresh(tid) is False
    finally:
        sw.reset_heartbeat(tid)


@pytest.mark.asyncio
async def test_heartbeat_ticker_stamps_periodically_and_stops_cleanly(monkeypatch):
    from kazma_core.agent import supervisor_watchdog as sw

    clock = _FakeClock(2000.0)
    monkeypatch.setattr(sw, "_now", clock.monotonic)

    stamps: list[tuple[float, str]] = []
    orig_record = sw.record_heartbeat

    def _spy(thread_id: str, phase: str = "") -> None:
        orig_record(thread_id, phase=phase)
        stamps.append((clock.now, phase))

    monkeypatch.setattr(sw, "record_heartbeat", _spy)

    tid = "t-stage1-ticker"
    sw.reset_heartbeat(tid)
    try:
        assert sw.HEARTBEAT_INTERVAL_S == 10.0
        async with sw.heartbeat_ticker(tid, "model", interval_s=0.01):
            for _ in range(3):
                clock.advance(10.0)
                await asyncio.sleep(0.02)
        count_at_exit = len(stamps)
        assert count_at_exit >= 3
        assert all(phase == "model" for _, phase in stamps)

        # After exit, the ticker task is gone (stopped cleanly via cancel_and_wait).
        assert not any(t.get_name() == f"hb-ticker-{tid[:8]}" for t in asyncio.all_tasks())
        assert len(stamps) == count_at_exit
    finally:
        sw.reset_heartbeat(tid)


@pytest.mark.asyncio
async def test_invoke_llm_chat_stamps_model_phase():
    from kazma_core.agent import supervisor_watchdog as sw
    from kazma_core.llm_stream import invoke_llm_chat

    tid = "t-stage1-llm"
    sw.reset_heartbeat(tid)
    seen_phases: list[str] = []

    class _FakeClient:
        async def chat(self, *_args: Any, **_kwargs: Any) -> Any:
            seen_phases.append(sw.get_heartbeat_phase(tid))
            return SimpleNamespace(content="ok", tool_calls=[], usage={})

    try:
        resp = await invoke_llm_chat(_FakeClient(), [{"role": "user", "content": "hi"}], thread_id=tid)
        assert resp.content == "ok"
        assert seen_phases == ["model"]
        assert sw.get_heartbeat(tid) is not None
    finally:
        sw.reset_heartbeat(tid)


# ── 2. Six-minute fake tool: stall rule, detached reaper, Runs page ───


@pytest.mark.asyncio
@pytest.mark.parametrize("with_ticker", [True, False])
async def test_six_minute_tool_under_stall_rule_and_planted_control(monkeypatch, with_ticker):
    """A 6-minute fake tool (360 s > 180 s stall threshold) completes with
    the ticker active, and IS cancelled as stalled when the ticker is removed."""
    from kazma_core.agent import supervisor_watchdog as sw

    clock = _FakeClock(10_000.0)
    monkeypatch.setattr(sw, "_now", clock.monotonic)

    real_sleep = asyncio.sleep
    real_wait = asyncio.wait

    async def _fast_wait(fs, *, timeout=None, **_kwargs):
        # Each watchdog poll advances the simulated clock by 10 s.
        if timeout is not None and timeout >= 1.0:
            done, pending = await real_wait(fs, timeout=0.01)
            if not done:
                clock.advance(10.0)
            return done, pending
        return await real_wait(fs, timeout=timeout)

    monkeypatch.setattr(sw.asyncio, "wait", _fast_wait)

    tid = f"t-stage1-stall-{'ok' if with_ticker else 'planted'}"
    sw.reset_heartbeat(tid)

    nonstop_cfg = SimpleNamespace(
        watchdog=SimpleNamespace(stall_threshold_seconds=180.0),
        healing=SimpleNamespace(
            max_recovery_attempts=1,
            backoff_base_seconds=0.0,
            backoff_coefficient=1.0,
            backoff_max_seconds=0.0,
        ),
    )

    class _StubGraph:
        async def aget_state(self, _cfg: Any) -> Any:
            return SimpleNamespace(values={"messages": []})

        async def aupdate_state(self, _cfg: Any, _vals: Any) -> None:
            return None

    ticker_cm = (
        (lambda: sw.heartbeat_ticker(tid, "tool:six_min_tool", interval_s=0.01))
        if with_ticker
        else (lambda: _noop_ticker())
    )

    async def _six_minute_tool_invoke(_graph: Any, _state: Any, _cfg: Any) -> dict[str, Any]:
        start_t = clock.now
        async with ticker_cm():
            while clock.now - start_t < 360.0:
                await real_sleep(0.005)
        return {"ok": True, "elapsed_s": clock.now - start_t}

    try:
        if with_ticker:
            result = await sw.supervised_invoke(
                _StubGraph(),
                {"messages": []},
                {"configurable": {"thread_id": tid}},
                nonstop_config=nonstop_cfg,
                turn_timeout=0.0,
                invoke_fn=_six_minute_tool_invoke,
            )
            assert result["ok"] is True
            assert result["elapsed_s"] >= 360.0
            assert sw.get_heartbeat_phase(tid) == "tool:six_min_tool"
        else:
            with pytest.raises(sw._Stalled):
                await sw.supervised_invoke(
                    _StubGraph(),
                    {"messages": []},
                    {"configurable": {"thread_id": tid}},
                    nonstop_config=nonstop_cfg,
                    turn_timeout=0.0,
                    invoke_fn=_six_minute_tool_invoke,
                )
    finally:
        sw.reset_heartbeat(tid)


@pytest.mark.parametrize("with_ticker", [True, False])
def test_six_minute_detached_tool_reaper_and_planted_control(monkeypatch, with_ticker):
    """A 6-minute detached turn (360 s > DETACHED_TTL_S=300 s) is NOT reaped
    while heartbeats stay fresh (<120 s), and IS reaped when the ticker is removed."""
    from kazma_core.agent import supervisor_watchdog as sw
    from kazma_ui import active_turns as at

    clock = _FakeClock(20_000.0)
    monkeypatch.setattr(sw, "_now", clock.monotonic)
    monkeypatch.setattr(at, "_now", clock.monotonic)

    tid = f"t-stage1-detach-{'ok' if with_ticker else 'planted'}"
    task = SimpleNamespace(done=lambda: False)
    at.reset_active_turns()
    sw.reset_heartbeat(tid)
    try:
        at.register_turn(tid, task)
        at.mark_turn_orphaned(tid)
        last_stream_progress = clock.now
        sw.record_heartbeat(tid, phase="tool:six_min_tool")

        # Simulate 6 minutes (36 x 10 s ticks) with zero SSE stream events.
        for _ in range(36):
            clock.advance(10.0)
            if with_ticker:
                sw.record_heartbeat(tid, phase="tool:six_min_tool")

        assert clock.now - last_stream_progress == 360.0
        if with_ticker:
            assert at.pump_is_stalled(tid, last_stream_progress, now=clock.now) is False
            assert at.reap_stale_turn(tid) is None
            assert at.get_active_turn(tid) is task
        else:
            assert at.pump_is_stalled(tid, last_stream_progress, now=clock.now) is True
            assert at.reap_stale_turn(tid) is task
            assert at.get_active_turn(tid) is None
    finally:
        at.reset_active_turns()
        sw.reset_heartbeat(tid)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_ticker", [True, False])
async def test_runs_page_shows_long_tool_running_and_planted_control_stalled(monkeypatch, with_ticker):
    """Runs page reads the heartbeat: a live ticking tool stays RunState.RUNNING
    past 6 minutes and past chat_turn.stall_after_s (600 s); with the ticker
    removed it is judged Verdict.STALLED / RunState.STALLED."""
    from kazma_core.agent import supervisor_watchdog as sw
    from kazma_core.runs.contract import RunState, Verdict, judge, with_verdict
    from kazma_core.runs.kinds import KINDS
    from kazma_ui import active_turns as at
    from kazma_ui import reply_sink, runs_chat_turn

    mono_clock = _FakeClock(30_000.0)
    wall_start = 1_700_000_000.0
    wall_now = wall_start

    monkeypatch.setattr(sw.time, "monotonic", mono_clock.monotonic)
    monkeypatch.setattr(runs_chat_turn, "_mono_now", mono_clock.monotonic)
    monkeypatch.setattr(at.time, "time", lambda: wall_now)
    monkeypatch.setattr("kazma_ui.session_manager.peek_session_manager", lambda: None)

    tid = f"t-stage1-runs-{'ok' if with_ticker else 'planted'}"
    at.reset_active_turns()
    reply_sink.reset_reply_turns()
    sw.reset_heartbeat(tid)
    runs_chat_turn._abandoned_since.clear()
    try:
        at.register_turn(tid, SimpleNamespace(done=lambda: False))
        reply_sink.open_reply_turn(tid, "reply-1")
        sw.record_heartbeat(tid, phase="tool:six_min_tool")

        # Advance 6 minutes (360 s), then to 11 minutes (660 s > stall_after_s=600 s).
        for step_s in (360.0, 300.0):
            ticks = int(step_s // 10)
            for _ in range(ticks):
                mono_clock.advance(10.0)
                wall_now += 10.0
                if with_ticker:
                    sw.record_heartbeat(tid, phase="tool:six_min_tool")

        runs = await runs_chat_turn.ADAPTER.list_runs(wall_now, window_s=3600.0)
        run = next(r for r in runs if r.native_id == tid)
        spec = KINDS["chat_turn"]
        verdict = judge(run, spec, wall_now)
        shown = with_verdict(run, verdict)

        if with_ticker:
            assert verdict == Verdict.OK
            assert shown.state == RunState.RUNNING
            assert shown.progress_note == "tool:six_min_tool"
            assert wall_now - (shown.progress_at or 0.0) < sw.HEARTBEAT_FRESH_S
        else:
            assert verdict == Verdict.STALLED
            assert shown.state == RunState.STALLED
    finally:
        at.reset_active_turns()
        reply_sink.reset_reply_turns()
        sw.reset_heartbeat(tid)
        runs_chat_turn._abandoned_since.clear()


# ── 3. WAITING_TOOLS includes research_session_status ─────────────────


def test_research_session_status_is_a_waiting_tool():
    from kazma_core.agent import tool_loop_breaker as tlb

    assert "research_session_status" in tlb.WAITING_TOOLS

    running_json = json.dumps({"id": "rs_abc", "status": "running", "stage": "fetch"})
    assert tlb._is_progress_wait(running_json, "research_session_status") is True

    # Polling an active research session 5 times does NOT trip stagnation.
    prior: list[str] = []
    for _ in range(5):
        calls = [{"id": "c1", "name": "research_session_status", "arguments": {"session_id": "rs_abc"}}]
        results = [{"tool_call_id": "c1", "name": "research_session_status", "content": running_json}]
        prior = tlb.stagnation_signatures(prior, calls, results)
        assert tlb.detect_stagnation(prior) is None

    # Negative control: polling a finished session 3 times DOES trip stagnation.
    done_json = json.dumps({"id": "rs_abc", "status": "done"})
    assert tlb._is_progress_wait(done_json, "research_session_status") is False
    prior_done: list[str] = []
    for _ in range(tlb.STAGNATION_REPEAT_THRESHOLD):
        calls = [{"id": "c1", "name": "research_session_status", "arguments": {"session_id": "rs_abc"}}]
        results = [{"tool_call_id": "c1", "name": "research_session_status", "content": done_json}]
        prior_done = tlb.stagnation_signatures(prior_done, calls, results)
    assert tlb.detect_stagnation(prior_done) is not None

    # Negative control: another tool returning {"status": "running"} is NOT a wait.
    assert tlb._is_progress_wait(running_json, "web_search") is False


# ── 4. start_deep_research uses spawn_background ──────────────────────


def test_start_deep_research_uses_spawn_background_not_bare_create_task():
    path = REPO_ROOT / "kazma-core" / "kazma_core" / "tools" / "research_session.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))

    fn = next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "start_deep_research"
    )
    bare_create_tasks = []
    spawn_calls = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "create_task":
                bare_create_tasks.append(node.lineno)
            elif isinstance(node.func, ast.Name) and node.func.id == "spawn_background":
                spawn_calls.append(node.lineno)

    assert bare_create_tasks == [], f"bare create_task in start_deep_research: {bare_create_tasks}"
    assert len(spawn_calls) >= 1


# ── 5. Turn-path AST gate (§28, §35) ──────────────────────────────────

_TURN_PATH_FILES = (
    Path("kazma-core/kazma_core/llm_stream.py"),
    Path("kazma-core/kazma_core/agent/graph_tool_worker.py"),
    Path("kazma-core/kazma_core/agent/graph_supervisor.py"),
    Path("kazma-core/kazma_core/agent/graph_respond.py"),
    Path("kazma-core/kazma_core/agent/answer_format.py"),
    Path("kazma-core/kazma_core/agent/intent/classify.py"),
    Path("kazma-core/kazma_core/agent/intent/handlers/document.py"),
)

_TOOL_EXEC_RECEIVERS = frozenset({"tool_executor", "executor", "registry"})
_MODEL_CALL_ATTRS = frozenset({"chat", "chat_stream"})


def _is_heartbeat_ticker_context(node: ast.AsyncWith) -> bool:
    for item in node.items:
        ctx = item.context_expr
        if isinstance(ctx, ast.Call):
            fn = ctx.func
            if isinstance(fn, ast.Name) and fn.id == "heartbeat_ticker":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "heartbeat_ticker":
                return True
    return False


def _is_guarded_call(node: ast.Call) -> bool:
    fn = node.func
    if isinstance(fn, ast.Name) and fn.id == "execute_effect":
        return True
    if isinstance(fn, ast.Attribute):
        if fn.attr == "execute" and isinstance(fn.value, ast.Name) and fn.value.id in _TOOL_EXEC_RECEIVERS:
            return True
        if fn.attr in _MODEL_CALL_ATTRS:
            return True
    return False


def _find_unticked_turn_calls(source: str, filename: str) -> list[str]:
    """Return ``filename:lineno: <call>`` for every tool await or direct model
    call in *source* not enclosed by ``async with heartbeat_ticker(...)``."""
    tree = ast.parse(source, filename=filename)
    findings: list[str] = []

    def _visit(node: ast.AST, in_ticker: bool) -> None:
        if isinstance(node, ast.AsyncWith):
            now_ticked = in_ticker or _is_heartbeat_ticker_context(node)
            for item in node.items:
                _visit(item, in_ticker)
            for stmt in node.body:
                _visit(stmt, now_ticked)
            return
        if isinstance(node, ast.Call) and _is_guarded_call(node) and not in_ticker:
            seg = (source_segment(source, node) or "<call>").splitlines()[0].strip()
            findings.append(f"{filename}:{node.lineno}: {seg}")
        for child in ast.iter_child_nodes(node):
            _visit(child, in_ticker)

    _visit(tree, False)
    return findings


def test_turn_path_tool_awaits_and_model_calls_have_heartbeat_ticker():
    """Every tool await and model call in the turn path runs inside
    ``async with heartbeat_ticker(...)``."""
    all_findings: list[str] = []
    for rel in _TURN_PATH_FILES:
        full = REPO_ROOT / rel
        assert full.is_file(), f"missing turn-path file: {rel}"
        all_findings.extend(_find_unticked_turn_calls(full.read_text(encoding="utf-8"), str(rel)))
    assert all_findings == [], "Unticked turn-path calls:\n" + "\n".join(all_findings)


def test_turn_path_ticker_gate_negative_and_positive_controls():
    """§28 negative controls: planted unticked tool awaits and model calls MUST
    be flagged by the gate; ticked calls MUST pass."""
    planted_cases = [
        ("execute_effect", "async def f():\n    return await execute_effect(tool_executor, state, tc, args)\n"),
        ("tool_executor.execute", "async def f():\n    return await tool_executor.execute('file_write', {})\n"),
        ("llm.chat", "async def f():\n    return await llm.chat(messages)\n"),
        ("client.chat_stream", "async def f():\n    async for d in client.chat_stream(messages):\n        pass\n"),
    ]
    for label, src in planted_cases:
        hits = _find_unticked_turn_calls(src, f"<planted:{label}>")
        assert len(hits) == 1, f"gate failed to catch planted {label}: {hits}"

    ticked_src = (
        "async def f():\n"
        "    async with heartbeat_ticker(tid, 'tool:x'):\n"
        "        await execute_effect(tool_executor, state, tc, args)\n"
        "        await tool_executor.execute('file_write', {})\n"
        "    async with heartbeat_ticker(tid, 'model'):\n"
        "        await llm.chat(messages)\n"
        "        async for d in client.chat_stream(messages):\n"
        "            pass\n"
    )
    assert _find_unticked_turn_calls(ticked_src, "<positive>") == []
