"""Stage 3a: Stage 2 merge review (Grok review 3) open-item regression tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest


@dataclass
class _FakeResp:
    content: str = "Done."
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


class _PromptRecorderLLM:
    def __init__(self, on_call: Any = None) -> None:
        self.prompts: list[str] = []
        self._on_call = on_call

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        joined = "\n".join(str(m.get("content") or "") for m in (messages or []) if isinstance(m, dict))
        self.prompts.append(joined)
        if self._on_call is not None:
            self._on_call(len(self.prompts))
        return _FakeResp()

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


@pytest.mark.asyncio
async def test_item1_forgotten_steer_stripped_even_after_switch_turned_off(tmp_path, monkeypatch):
    """High 1: steer drained while switch ON, then forgotten, then switch turned OFF.
    The next turn must strip the steer note from checkpoint-restored messages."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.steer import soft_steer_note
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    secret = "ZEPHYR_OFF_STRIP_8821"
    tid = "t-item1-off"
    try:
        led = store.get_or_create(tid)
        led.task_id = "task-1"
        led.task_state = "running"
        led.goal = f"Task mentioning {secret}"
        store.save(led)

        # Forget bumps stop_gen while runtime is on.
        assert tl.scrub_ledger_for_forget(thread_ids=[tid], reason="forgotten") == 1
        assert store.latest_stop_gen(tid) >= 1

        # Now turn the switch OFF.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")

        llm = _PromptRecorderLLM()
        controls = _NoopControls()
        graph = build_supervisor_graph(
            llm=llm,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=False,
        )
        restored_messages = [
            {"role": "user", "content": soft_steer_note(f"include {secret}")},
            {"role": "user", "content": "Hello"},
        ]
        await graph.ainvoke(
            {
                "messages": restored_messages,
                "thread_id": tid,
                "ledger_stop_gen": 0,
                "max_iterations": 5,
            },
            config={"configurable": {"thread_id": tid}, "recursion_limit": 20},
        )
        assert llm.prompts
        assert all(secret not in p for p in llm.prompts)
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_item2_dont_remember_chat_strips_restored_steer_same_turn(tmp_path, monkeypatch):
    """High 2, re-pointed by the owner's decision of 2026-12-08: a chat kept out
    of memory keeps its task record like its history and runs its tasks, so
    ``set_chat_remembered(False)`` alone no longer scrubs it. Forgetting the
    chat (``forget_chat``, the memory switch's forget_past) scrubs the record
    and bumps stop_gen, and the restored steer and task_ledger notes are then
    dropped before the same turn's LLM call: forgotten text never returns."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.steer import soft_steer_note
    from kazma_core.memory import forget as forget_mod
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    secret = "ZEPHYR_KEEP_OUT_7731"
    tid = "t-item2-keepout"
    try:
        led = store.get_or_create(tid)
        led.task_id = "task-2"
        led.task_state = "running"
        led.goal = f"Draft {secret}"
        store.save(led)

        # Kept out of memory without forgetting the past: the record stays.
        forget_mod.set_chat_remembered(tid, False, tenant_id="default")
        assert store.latest_stop_gen(tid) == 0
        assert store.active_for(tid) is not None
        # Forgetting the chat (as forget_chat does) scrubs it and bumps stop_gen.
        tl.scrub_ledger_for_forget(thread_ids=[tid], reason="forgotten")
        assert store.latest_stop_gen(tid) == 1

        llm = _PromptRecorderLLM()
        controls = _NoopControls()
        graph = build_supervisor_graph(
            llm=llm,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=True,
        )
        restored_messages = [
            {"role": "system", "content": f"[KAZMA:TASK-LEDGER]\nGoal: {secret}"},
            {"role": "user", "content": soft_steer_note(f"also {secret}")},
            {"role": "user", "content": "New question"},
        ]
        await graph.ainvoke(
            {
                "messages": restored_messages,
                "thread_id": tid,
                "ledger_stop_gen": 0,
                "max_iterations": 5,
            },
            config={"configurable": {"thread_id": tid}, "recursion_limit": 20},
        )
        assert llm.prompts
        assert all(secret not in p for p in llm.prompts)
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_item3_initial_supervisor_state_omits_runtime_keys_when_switch_off(tmp_path, monkeypatch):
    """Medium 3: initial_supervisor_state omits exit_cause, no_plan_bounce, task_check_nudge
    when agent.task_runtime.enabled is False, and sets them when True."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent.state import initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    try:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        st_off = initial_supervisor_state(thread_id="t-init-off", max_iterations=10)
        assert "exit_cause" not in st_off
        assert "no_plan_bounce" not in st_off
        assert "task_check_nudge" not in st_off

        cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
        st_on = initial_supervisor_state(thread_id="t-init-on", max_iterations=10)
        assert st_on.get("exit_cause") == ""
        assert st_on.get("no_plan_bounce") == 0
        assert st_on.get("task_check_nudge") is False
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_item5_switch_flipped_off_mid_node_skips_task_check(tmp_path, monkeypatch):
    """Low 5: flipping agent.task_runtime.enabled to False during an in-flight supervisor
    node refreshes the cached switch before routing so TASK_CHECK is NOT entered."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.state import NodeName
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    def _flip_off(_call_idx: int) -> None:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")

    try:
        llm = _PromptRecorderLLM(on_call=_flip_off)
        controls = _NoopControls()
        graph = build_supervisor_graph(
            llm=llm,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=True,
        )
        node_path: list[str] = []
        async for chunk in graph.astream(
            {"messages": [{"role": "user", "content": "Hi"}], "thread_id": "t-mid-flip", "max_iterations": 5},
            config={"configurable": {"thread_id": "t-mid-flip"}, "recursion_limit": 20},
            stream_mode="updates",
        ):
            for node_name in chunk:
                node_path.append(str(node_name))
        assert NodeName.TASK_CHECK not in node_path
        assert node_path[-2:] == [NodeName.SUPERVISOR, NodeName.RESPOND]
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
