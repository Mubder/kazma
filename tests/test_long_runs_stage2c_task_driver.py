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
# Non-run checkpoint rewriters allowed to call aupdate_state (M9).
_AUPDATE_STATE_ALLOWED = frozenset({
    "kazma-core/kazma_core/agent/supervisor_watchdog.py",
    "kazma-core/kazma_core/agent/turn_budget.py",
    "kazma-core/kazma_core/time_travel.py",
    "kazma-gateway/kazma_gateway/agent_handler/graph.py",
    "kazma-ui/kazma_ui/turn_abort.py",
    "kazma-ui/kazma_ui/thread_rewind.py",
})


def _find_direct_graph_runs(source: str, rel_path: str) -> list[str]:
    """Find any ``.ainvoke(``, ``.astream_events(``, ``.astream(``, dynamic
    ``getattr(..., 'ainvoke'|...)``, or rogue ``.aupdate_state(`` call.

    Inside ``task_driver.py``, ONLY ``drive_turn`` (and its nested helpers)
    may touch ``.ainvoke`` / ``.astream_events`` / ``.astream``.
    """
    norm = rel_path.replace("\\", "/")
    tree = ast.parse(source, filename=rel_path)
    hits: list[str] = []

    def _visit(node: ast.AST, *, in_drive_turn: bool = False) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if norm == _DRIVER_REL and node.name == "drive_turn":
                in_drive_turn = True
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr in _GRAPH_CALL_ATTRS and not (norm == _DRIVER_REL and in_drive_turn):
                    seg = (source_segment(source, node) or "<call>").splitlines()[0].strip()
                    hits.append(f"{norm}:{node.lineno}: {seg}")
                elif attr == "aupdate_state" and norm not in _AUPDATE_STATE_ALLOWED:
                    seg = (source_segment(source, node) or "<call>").splitlines()[0].strip()
                    hits.append(f"{norm}:{node.lineno}: {seg}")
            elif isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(node.args) >= 2:
                arg1 = node.args[1]
                if isinstance(arg1, ast.Constant) and isinstance(arg1.value, str) and arg1.value in _GRAPH_CALL_ATTRS:
                    if not (norm == _DRIVER_REL and in_drive_turn):
                        seg = (source_segment(source, node) or "<call>").splitlines()[0].strip()
                        hits.append(f"{norm}:{node.lineno}: {seg}")
        for child in ast.iter_child_nodes(node):
            _visit(child, in_drive_turn=in_drive_turn)

    _visit(tree)
    return hits


def test_only_task_driver_calls_supervisor_graph():
    """Spec section 9 gate: ONLY ``drive_turn`` in ``task_driver.py`` calls
    ``.ainvoke``, ``.astream_events``, or ``.astream``, and ``aupdate_state``
    is restricted to non-run checkpoint rewriters."""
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
    assert findings == [], "Direct graph calls outside task_driver.drive_turn:\n" + "\n".join(findings)


def test_single_driver_gate_catches_planted_calls():
    """§28 negative control: planted graph calls, getattr bypass, non-drive_turn helper, and rogue aupdate_state MUST be caught."""
    for attr in ("ainvoke", "astream_events", "astream"):
        planted = f"async def rogue(graph, state, cfg):\n    return await graph.{attr}(state, cfg)\n"
        hits = _find_direct_graph_runs(planted, "kazma-ui/kazma_ui/rogue.py")
        assert len(hits) == 1, f"gate missed planted .{attr}(): {hits}"

    # Planted getattr bypass outside drive_turn is caught.
    planted_getattr = "async def rogue(g, s, c):\n    return await getattr(g, 'ainvoke')(s, c)\n"
    assert len(_find_direct_graph_runs(planted_getattr, "kazma-ui/kazma_ui/rogue.py")) == 1

    # Planted ainvoke inside task_driver.py OUTSIDE drive_turn is caught.
    planted_outside_fn = "async def other_fn(g, s, c):\n    return await g.ainvoke(s, c)\n"
    assert len(_find_direct_graph_runs(planted_outside_fn, _DRIVER_REL)) == 1

    # Planted rogue aupdate_state outside allowlist is caught.
    planted_update = "async def rogue(g, c):\n    await g.aupdate_state(c, {})\n"
    assert len(_find_direct_graph_runs(planted_update, "kazma-ui/kazma_ui/rogue.py")) == 1

    # Positive control: drive_turn inside task_driver.py is allowed.
    allowed = "async def drive_turn(graph, state, cfg):\n    return await graph.ainvoke(state, cfg)\n"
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
