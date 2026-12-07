"""Stage 2c tests: unified task_driver and single-graph-caller AST gate (§28, §35)."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests._source_segment import source_segment

REPO_ROOT = Path(__file__).resolve().parents[1]
_DRIVER_REL = "kazma-core/kazma_core/agent/task_driver.py"
_GRAPH_CALL_ATTRS = frozenset({"ainvoke", "astream_events", "astream"})


def _find_direct_graph_runs(source: str, rel_path: str) -> list[str]:
    """Find any ``.ainvoke(``, ``.astream_events(``, or ``.astream(`` call in *source*."""
    if rel_path.replace("\\", "/") == _DRIVER_REL:
        return []
    tree = ast.parse(source, filename=rel_path)
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _GRAPH_CALL_ATTRS:
                seg = (source_segment(source, node) or "<call>").splitlines()[0].strip()
                hits.append(f"{rel_path}:{node.lineno}: {seg}")
    return hits


def test_only_task_driver_calls_supervisor_graph():
    """Spec section 9 gate: no product module outside ``task_driver.py`` calls
    ``.ainvoke``, ``.astream_events``, or ``.astream`` on the supervisor graph."""
    files = subprocess.run(
        ["git", "ls-files", "kazma-*/kazma_*"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    findings: list[str] = []
    for rel in files:
        if not rel.endswith(".py") or "/tests/" in rel or "_tests/" in rel:
            continue
        p = REPO_ROOT / rel
        if not p.is_file():
            continue
        findings.extend(_find_direct_graph_runs(p.read_text(encoding="utf-8"), rel))
    assert findings == [], "Direct graph calls outside task_driver.py:\n" + "\n".join(findings)


def test_single_driver_gate_catches_planted_calls():
    """§28 negative control: planted graph calls outside task_driver MUST be caught."""
    for attr in ("ainvoke", "astream_events", "astream"):
        planted = f"async def rogue(graph, state, cfg):\n    return await graph.{attr}(state, cfg)\n"
        hits = _find_direct_graph_runs(planted, "kazma-ui/kazma_ui/rogue.py")
        assert len(hits) == 1, f"gate missed planted .{attr}(): {hits}"

    # Positive control: task_driver.py itself is allowed.
    allowed = "async def ok(graph, state, cfg):\n    return await graph.ainvoke(state, cfg)\n"
    assert _find_direct_graph_runs(allowed, _DRIVER_REL) == []


@pytest.mark.asyncio
async def test_drive_turn_streaming_non_streaming_and_interrupt_parking(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set(TASK_RUNTIME_ENABLED_KEY, True, "agent")
    try:
        seen_cfg: dict[str, Any] = {}

        class _FakeGraph:
            async def ainvoke(self, state: Any, cfg: dict[str, Any]) -> dict[str, Any]:
                seen_cfg.update(cfg)
                return {"messages": [{"role": "assistant", "content": "done"}]}

            async def astream_events(self, state: Any, config: dict[str, Any], **_kw: Any):
                seen_cfg.update(config)
                yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "hi"}}}
                yield {"event": "on_chain_end", "data": {"output": {"messages": [{"role": "assistant", "content": "hi"}]}}}

        # 1. Non-streaming mouth (e.g. Telegram/CLI/A2A)
        out1 = await drive_turn(
            graph=_FakeGraph(),
            thread_id="t-drv-1",
            graph_input={"messages": [{"role": "user", "content": "hello"}]},
            config={"configurable": {"thread_id": "t-drv-1"}},
            surface=SurfaceProfile(name="telegram", streams=False, edits_messages=True, buttons=True),
            origin={"platform": "telegram", "chat": "123"},
            preset="long",
            enforce_budget=False,
        )
        assert out1.parked is False
        assert out1.state["messages"][-1]["content"] == "done"
        assert seen_cfg["recursion_limit"] == 300 * 3 + 20

        # 2. Streaming mouth (Web) with sink
        received: list[dict[str, Any]] = []

        class _Sink:
            async def on_event(self, ev: dict[str, Any]) -> None:
                received.append(ev)

        out2 = await drive_turn(
            graph=_FakeGraph(),
            thread_id="t-drv-2",
            graph_input={"messages": [{"role": "user", "content": "hello"}]},
            config={"configurable": {"thread_id": "t-drv-2"}},
            surface=SurfaceProfile(name="web", streams=True, buttons=True),
            sink=_Sink(),
            enforce_budget=False,
        )
        assert out2.events_seen == 2
        assert len(received) == 2
        assert out2.state["messages"][-1]["content"] == "hi"

        # 3. Interrupt parking
        class _InterruptGraph:
            async def ainvoke(self, state: Any, cfg: dict[str, Any]) -> dict[str, Any]:
                return {"__interrupt__": [{"type": "hitl_approval", "tool": "shell_exec"}]}

        out3 = await drive_turn(
            graph=_InterruptGraph(),
            thread_id="t-drv-3",
            graph_input={"messages": [{"role": "user", "content": "run"}]},
            config={"configurable": {"thread_id": "t-drv-3"}},
            surface=SurfaceProfile(name="web", streams=False),
            enforce_budget=False,
        )
        assert out3.parked is True
        assert out3.interrupt == {"type": "hitl_approval", "tool": "shell_exec"}
    finally:
        cs_mod.reset_config_store()
