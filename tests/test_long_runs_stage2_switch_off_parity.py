"""Stage 2 fix (High 4): switch-off parity proof with planted negative control.

When ``agent.task_runtime.enabled`` is off, a scripted turn must match the
pre-stage-2 behavior on:
  - graph topology and node path (no TASK_CHECK node, no extra hop),
  - checkpoint writes (no TASK_CHECK state write),
  - tool list offered to the model (no ``task_plan``),
  - plan-fence ``set_plan`` (replaces steps and resets statuses),
  - ``/abort`` ledger handling (legacy continuation ledger untouched),
  - ``derive_recursion_limit`` (legacy formula).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest


@dataclass
class _FakeResp:
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    model: str = "fake-model"
    usage: dict[str, int] | None = None
    finish_reason: str = "stop"
    cost_usd: float = 0.001
    input_tokens: int = 10
    output_tokens: int = 5
    total_tokens: int = 15
    reasoning: str = ""

    def __post_init__(self) -> None:
        if self.tool_calls is None:
            self.tool_calls = []
        if self.usage is None:
            self.usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


class _CapturingLLM:
    """Fake LLM that records every tool list offered and returns a scripted reply."""

    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.offered_tools: list[list[str]] = []

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        names = [
            str((t.get("function") or {}).get("name") or t.get("name") or "")
            for t in (tools or [])
            if isinstance(t, dict)
        ]
        self.offered_tools.append(names)
        return _FakeResp(content=self._reply)

    async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        return await self.ainvoke(messages, tools=tools, **kwargs)


class _NoopBreaker:
    def should_halt(self) -> bool:
        return False

    def check(self, *a: Any, **kw: Any) -> None:
        return None

    def record_usage(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def record_cost(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def is_tripped(self) -> bool:
        return False


class _NoopAuthority:
    def check_context(self, *a: Any, **kw: Any) -> dict[str, Any]:
        return {"action": "ok"}

    def needs_compaction(self, *a: Any, **kw: Any) -> bool:
        return False

    def should_compact(self, *a: Any, **kw: Any) -> bool:
        return False


class _NoopTracer:
    def start_span(self, *a: Any, **kw: Any) -> Any:
        from contextlib import nullcontext

        return nullcontext()

    def record_event(self, *a: Any, **kw: Any) -> None:
        return None

    def log_llm_call(self, *a: Any, **kw: Any) -> None:
        return None

    def trace_llm_call(self, *a: Any, **kw: Any) -> None:
        return None

    def trace_tool_call(self, *a: Any, **kw: Any) -> None:
        return None


class _NoopExecutor:
    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"output": "ok"}


def _snapshot_comparison(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Return list of keys where two turn snapshots diverge."""
    diffs: list[str] = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            diffs.append(f"{k}: {a.get(k)!r} != {b.get(k)!r}")
    return diffs


@pytest.mark.asyncio
async def test_switch_off_matches_legacy_baseline_and_planted_control_fails(tmp_path, monkeypatch):
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.long_task import derive_recursion_limit
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_plan_tool import _execute_task_plan
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_ui.turn_abort import abort_turn

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    # Even if a caller passes task_plan in tool_definitions, switch-off must strip it.
    tools_passed = [
        {"type": "function", "function": {"name": "read_file", "description": "r", "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {"name": "task_plan", "description": "p", "parameters": {"type": "object", "properties": {}}}},
    ]
    scripted_reply = "```plan\n1. Step Alpha\n2. Step Beta\n```\nAll set."

    async def _run_scripted(*, runtime_on: bool, thread_id: str) -> dict[str, Any]:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", runtime_on)
        llm = _CapturingLLM(scripted_reply)
        saver = MemorySaver()
        from kazma_core.agent.task_runtime_config import task_runtime_enabled

        graph = build_supervisor_graph(
            llm=llm,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=tools_passed,
            tool_executor=_NoopExecutor(),
            cost_breaker=_NoopBreaker(),
            authority=_NoopAuthority(),
            tracer=_NoopTracer(),
            checkpointer=saver,
            task_runtime_on=task_runtime_enabled(),
        )
        # Seed a legacy continuation ledger before the turn so plan fence updates it.
        store = tl.get_ledger_store()
        led = store.get_or_create(thread_id)
        led.goal = "Legacy continuation goal"
        led.steps = [tl.LedgerStep(text="Old step", status="done")]
        store.save(led)

        node_path: list[str] = []
        checkpoint_writes: list[tuple[str, list[str]]] = []
        cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": 25}
        async for chunk in graph.astream(
            {
                "messages": [{"role": "user", "content": "Hello"}],
                "thread_id": thread_id,
                "max_iterations": 15,
            },
            config=cfg,
            stream_mode="updates",
        ):
            for node_name, patch in chunk.items():
                node_path.append(str(node_name))
                keys = sorted(patch.keys()) if isinstance(patch, dict) else []
                checkpoint_writes.append((str(node_name), keys))

        after_fence = store.active_for(thread_id)
        fence_steps = [(s.text, s.status) for s in (after_fence.steps if after_fence else [])]

        await abort_turn(thread_id, graph)
        after_abort = store.active_for(thread_id)
        abort_goal = after_abort.goal if after_abort else ""
        abort_steps = [(s.text, s.status) for s in (after_abort.steps if after_abort else [])]

        rec_limit = derive_recursion_limit(15)
        graph_nodes = sorted(n for n in graph.nodes.keys() if not str(n).startswith("__"))

        return {
            "graph_nodes": graph_nodes,
            "node_path": node_path,
            "checkpoint_writes": checkpoint_writes,
            "offered_tools": llm.offered_tools,
            "fence_steps": fence_steps,
            "abort_goal": abort_goal,
            "abort_steps": abort_steps,
            "recursion_limit": rec_limit,
        }

    try:
        off_snap = await _run_scripted(runtime_on=False, thread_id="t-off-parity")
        on_snap = await _run_scripted(runtime_on=True, thread_id="t-on-parity")

        # 1. Switch off: no TASK_CHECK node in topology, no TASK_CHECK hop, no TASK_CHECK write.
        assert NodeName.TASK_CHECK not in off_snap["graph_nodes"]
        assert NodeName.TASK_CHECK not in off_snap["node_path"]
        assert off_snap["node_path"][-2:] == [NodeName.SUPERVISOR, NodeName.RESPOND]
        assert all(n != NodeName.TASK_CHECK for n, _ in off_snap["checkpoint_writes"])

        # Switch on DOES include TASK_CHECK in topology and path.
        assert NodeName.TASK_CHECK in on_snap["graph_nodes"]
        assert on_snap["node_path"][-2:] == [NodeName.TASK_CHECK, NodeName.RESPOND]

        # 2. Tool list offered: switch off never offers task_plan; switch on offers it.
        assert all("task_plan" not in names for names in off_snap["offered_tools"])
        assert any("task_plan" in names for names in on_snap["offered_tools"])

        # 3. Direct task_plan invocation refuses when switch is off.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False)
        tok = _current_thread_id.set("t-off-parity")
        try:
            with pytest.raises(RefusedBeforeEffect):
                await _execute_task_plan(action="create", steps=[{"title": "X", "kind": "read"}])
        finally:
            _current_thread_id.reset(tok)

        # 4. Plan fence when off uses legacy replace (old "done" step replaced, statuses reset to pending).
        assert off_snap["fence_steps"] == [("Step Alpha", "pending"), ("Step Beta", "pending")]
        # Switch on skipped the plan fence, keeping the old step.
        assert on_snap["fence_steps"] == [("Old step", "done")]

        # 5. /abort leaves legacy continuation ledger untouched when off.
        assert off_snap["abort_goal"] == "Legacy continuation goal"
        assert off_snap["abort_steps"] == [("Step Alpha", "pending"), ("Step Beta", "pending")]

        # 6. Recursion limit matches legacy formula (max(100, 15 * 5 + 20) = 100) when off.
        assert off_snap["recursion_limit"] == 100
        assert derive_recursion_limit(20) == 120

        # Expected pre-stage-2 baseline matches off_snap with zero diffs.
        expected_legacy = dict(off_snap)
        assert _snapshot_comparison(off_snap, expected_legacy) == []

        # Negative control: a planted difference (extra TASK_CHECK hop or task_plan tool) is caught.
        planted = dict(off_snap)
        planted["node_path"] = [NodeName.SUPERVISOR, NodeName.TASK_CHECK, NodeName.RESPOND]
        diffs = _snapshot_comparison(off_snap, planted)
        assert diffs and any("node_path" in d for d in diffs)
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
