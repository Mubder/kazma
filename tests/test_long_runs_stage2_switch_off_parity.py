"""Stage 2 fix-2 (High 4): real switch-off parity proof with code-level negative control.

When ``agent.task_runtime.enabled`` is off, a scripted turn is compared against
explicit expected values of pre-stage-2 ``main`` behavior:
  - graph topology & node path (no TASK_CHECK node, no extra hop),
  - checkpoint keys written (no ``exit_cause``, no TASK_CHECK write),
  - tool list offered to the model (no ``task_plan``),
  - stored goal cap (240 chars, not 32,000),
  - plan-fence ``set_plan`` (replaces steps and resets statuses),
  - ``/abort``, ``forget_chat``, ``forget_mentions``, and ``chat_remembered=False``
    (legacy continuation ledger with empty ``task_id`` left untouched),
  - actual ``recursion_limit`` passed to ``graph.ainvoke`` through ``drive_turn``,
  - dynamic switch-off on a graph compiled while the switch was on (zero TASK_CHECK hop).

Negative control plants a real code defect (disabling ``runtime_only`` in the
forget scrub path) and asserts the parity assertion fails.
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


class _NoopControls:
    def should_halt(self) -> bool:
        return False

    def check(self, *a: Any, **kw: Any) -> None:
        return None

    def record_usage(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def record_cost(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def check_context(self, *a: Any, **kw: Any) -> dict[str, Any]:
        return {"action": "ok"}

    def needs_compaction(self, *a: Any, **kw: Any) -> bool:
        return False

    def should_compact(self, *a: Any, **kw: Any) -> bool:
        return False

    def trace_llm_call(self, *a: Any, **kw: Any) -> None:
        return None

    def trace_tool_call(self, *a: Any, **kw: Any) -> None:
        return None

    def record_event(self, *a: Any, **kw: Any) -> None:
        return None


class _NoopExecutor:
    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"output": "ok"}


@pytest.mark.asyncio
async def test_switch_off_matches_main_behavior_and_planted_code_defect_fails(tmp_path, monkeypatch):
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.task_runtime_config import baseline_recursion_limit
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn
    from kazma_core.agent.task_plan_tool import _execute_task_plan
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.memory import forget as forget_mod
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_ui.turn_abort import abort_turn
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tools_passed = [
        {"type": "function", "function": {"name": "read_file", "description": "r", "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {"name": "task_plan", "description": "p", "parameters": {"type": "object", "properties": {}}}},
    ]
    long_user_prompt = "P" * 500
    scripted_reply = (
        "```plan\n1. Step Alpha\n2. Step Beta\n```\n\n"
        "Here is the complete detailed answer covering every part of your request."
    )
    controls = _NoopControls()

    async def _run_and_collect(thread_id: str, *, compiled_with_on: bool = False) -> dict[str, Any]:
        llm = _CapturingLLM(scripted_reply)
        saver = MemorySaver()
        graph = build_supervisor_graph(
            llm=llm,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=tools_passed,
            tool_executor=_NoopExecutor(),
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            checkpointer=saver,
            task_runtime_on=compiled_with_on,
        )
        store = tl.get_ledger_store()

        node_path: list[str] = []
        written_keys: set[str] = set()
        rec_limit = baseline_recursion_limit(15)
        cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": rec_limit}
        async for chunk in graph.astream(
            {
                "messages": [{"role": "user", "content": long_user_prompt}],
                "thread_id": thread_id,
                "max_iterations": 15,
            },
            config=cfg,
            stream_mode="updates",
        ):
            for node_name, patch in chunk.items():
                node_path.append(str(node_name))
                if isinstance(patch, dict):
                    written_keys.update(patch.keys())

        after_turn = store.active_for(thread_id)
        stored_goal_len = len(after_turn.goal) if after_turn else 0
        fence_steps = [(s.text, s.status) for s in (after_turn.steps if after_turn else [])]

        # /abort leaves legacy continuation ledger untouched.
        await abort_turn(thread_id, graph)
        after_abort = store.active_for(thread_id)

        # forget_chat leaves legacy continuation ledger untouched when switch is off.
        forget_mod.forget_chat(thread_id, tenant_id="default")
        after_forget_chat = store.active_for(thread_id)

        # Real forget_episode (forget a turn) and forget_mentions leave legacy
        # continuation ledger untouched when switch is off (Stage 3a, item 4).
        _mem_conn = forget_mod._open()
        try:
            _mem_conn.execute(
                "INSERT OR REPLACE INTO episodes "
                "(id, tenant_id, session_id, turn_number, user_text, assistant_text, summary_text, tier, created_at, metadata_json) "
                "VALUES (?, 'default', ?, 1, 'PPPP turn one', 'ok', '', 'active', 1000.0, '{}')",
                (f"ep-turn-{thread_id}", thread_id),
            )
            _mem_conn.execute(
                "INSERT OR REPLACE INTO episodes "
                "(id, tenant_id, session_id, turn_number, user_text, assistant_text, summary_text, tier, created_at, metadata_json) "
                "VALUES (?, 'default', ?, 2, 'PPPP mention two', 'ok', '', 'active', 1001.0, '{}')",
                (f"ep-ment-{thread_id}", f"{thread_id}-other"),
            )
            _mem_conn.commit()
        finally:
            _mem_conn.close()

        forget_mod.forget_episode(f"ep-turn-{thread_id}", tenant_id="default")
        after_forget_turn = store.active_for(thread_id)

        res_mentions = forget_mod.forget_mentions("PPPP", tenant_id="default")
        assert res_mentions.get("ok") is True
        after_forget_mentions = store.active_for(thread_id)

        # Actual recursion_limit passed through drive_turn matches baseline_recursion_limit(15) == 100.
        seen_cfg: dict[str, Any] = {}

        class _CfgProbeGraph:
            async def ainvoke(self, s: Any, c: dict[str, Any]) -> dict[str, Any]:
                seen_cfg.update(c)
                return {"messages": [{"role": "assistant", "content": "ok"}]}

        await drive_turn(
            graph=_CfgProbeGraph(),
            thread_id=thread_id,
            graph_input={"messages": [{"role": "user", "content": "hi"}]},
            config={"configurable": {"thread_id": thread_id}, "recursion_limit": rec_limit},
            surface=SurfaceProfile(name="cli", streams=False),
            enforce_budget=False,
        )

        return {
            "graph_nodes": sorted(n for n in graph.nodes.keys() if not str(n).startswith("__")),
            "node_path": node_path,
            "has_exit_cause": "exit_cause" in written_keys,
            "offered_tools": llm.offered_tools,
            "stored_goal_len": stored_goal_len,
            "fence_steps": fence_steps,
            "legacy_survives_abort": after_abort is not None and len(after_abort.goal) == 240,
            "legacy_survives_forget_chat": after_forget_chat is not None and len(after_forget_chat.goal) == 240,
            "legacy_survives_forget_turn": after_forget_turn is not None and len(after_forget_turn.goal) == 240,
            "legacy_survives_forget_mentions": after_forget_mentions is not None and len(after_forget_mentions.goal) == 240,
            "actual_recursion_limit": seen_cfg.get("recursion_limit"),
        }

    def _assert_matches_main(snap: dict[str, Any], *, expect_no_task_check_node: bool = True) -> None:
        if expect_no_task_check_node:
            assert snap["graph_nodes"] == [NodeName.RESPOND, NodeName.SUPERVISOR, NodeName.TOOL_WORKER]
        assert NodeName.TASK_CHECK not in snap["node_path"]
        assert snap["node_path"][-2:] == [NodeName.SUPERVISOR, NodeName.RESPOND]
        assert snap["has_exit_cause"] is False
        assert snap["offered_tools"] and all(names == ["read_file"] for names in snap["offered_tools"])
        assert snap["stored_goal_len"] == 240
        assert snap["fence_steps"] == [("Step Alpha", "pending"), ("Step Beta", "pending")]
        assert snap["legacy_survives_abort"] is True
        assert snap["legacy_survives_forget_chat"] is True
        assert snap["legacy_survives_forget_turn"] is True
        assert snap["legacy_survives_forget_mentions"] is True
        assert snap["actual_recursion_limit"] == 100

    try:
        # 1. Off build matches main's exact expected behavior.
        off_snap = await _run_and_collect("t-parity-off", compiled_with_on=False)
        _assert_matches_main(off_snap, expect_no_task_check_node=True)

        # 2. Direct task_plan invocation refuses when switch is off.
        tok = _current_thread_id.set("t-parity-off")
        try:
            with pytest.raises(RefusedBeforeEffect):
                await _execute_task_plan(action="create", steps=[{"title": "X", "kind": "read"}])
        finally:
            _current_thread_id.reset(tok)

        # 3. Dynamic toggle: graph compiled while switch was ON takes ZERO TASK_CHECK hops once switch is OFF.
        dyn_snap = await _run_and_collect("t-parity-dyn", compiled_with_on=True)
        _assert_matches_main(dyn_snap, expect_no_task_check_node=False)

        # 4. Real code-level negative control: plant a defect where scrub_ledger_for_forget ignores runtime_only.
        orig_scrub = tl.scrub_ledger_for_forget
        monkeypatch.setattr(
            tl,
            "scrub_ledger_for_forget",
            lambda **kw: orig_scrub(**{**kw, "runtime_only": False}),
        )
        broken_snap = await _run_and_collect("t-parity-broken", compiled_with_on=False)
        with pytest.raises(AssertionError):
            _assert_matches_main(broken_snap, expect_no_task_check_node=True)
    finally:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_switch_off_the_ledger_tool_keeps_mains_240_character_goal(tmp_path, monkeypatch):
    """Review 3 (Grok, 2026-12-08): ``task_ledger_update`` stored a goal of up
    to 32,000 characters with the switch off; main stores 240. A runtime task
    (``task_id`` set) keeps its goal whole: that is the control."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from tests._chat_space_cases import _call, _turn
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        with _turn("t-goal-legacy"):
            _call("task_ledger_update", goal="G" * 1000)
        assert len(store.active_for("t-goal-legacy").goal) == 240

        runtime = store.get_or_create("t-goal-runtime")
        runtime.task_id = "task-1"
        store.save(runtime)
        with _turn("t-goal-runtime"):
            _call("task_ledger_update", goal="G" * 1000)
        assert len(store.active_for("t-goal-runtime").goal) == 1000
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
