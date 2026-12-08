"""Stage 2 fix (High 6): forget-everywhere + chat_remembered ledger scrub tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest


@dataclass
class _FakeResp:
    content: str = "Understood."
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
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        joined = "\n".join(str(m.get("content") or "") for m in (messages or []) if isinstance(m, dict))
        self.prompts.append(joined)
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
async def test_forget_one_turn_and_chat_remembered_leave_secret_out_of_next_prompt(tmp_path, monkeypatch):
    """High 6: forget one turn -> later turn never sees forgotten text in any prompt;
    also verifies forget_mentions, rewind_memory, and chat_remembered=False."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.memory import forget as forget_mod
    from kazma_core.memory.memory_stores import EXTERNAL_SPACE_RULES, EXTERNAL_STORES

    # Declared in memory_stores.py so test_forget_means_gone / test_memory_spaces own it.
    assert any("task_ledgers.db" in s.name for s in EXTERNAL_STORES)
    assert "task ledgers (task_ledgers.db)" in EXTERNAL_SPACE_RULES

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    secret = "ZEPHYR_CODEWORD_9941"
    controls = _NoopControls()

    try:
        # 1. Negative control: before forget, the ledger goal IS injected in the prompt.
        store = tl.get_ledger_store()
        led = store.get_or_create("t-forget-1")
        led.task_id = "task-f1"
        led.task_state = "running"
        led.goal = f"Draft brief mentioning {secret} for Q4."
        led.steps = [tl.LedgerStep(text=f"Check {secret}", status="running", id="s1", kind="read")]
        led.steer_inbox = [f"Also include {secret}"]
        store.save(led)

        llm_before = _PromptRecorderLLM()
        graph_before = build_supervisor_graph(
            llm=llm_before,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=True,
        )
        await graph_before.ainvoke(
            {"messages": [{"role": "user", "content": "Continue"}], "thread_id": "t-forget-1", "max_iterations": 5},
            config={"configurable": {"thread_id": "t-forget-1"}, "recursion_limit": 25},
        )
        assert any(secret in p for p in llm_before.prompts), "negative control: secret must appear before forget"

        # 2. Forget one turn (via scrub_ledger_for_forget invoked by _forget_turn_steps / forget_mentions / rewind).
        # Test forget_mentions matcher directly on a second thread:
        led2 = store.get_or_create("t-forget-mentions")
        led2.task_id = "task-f2"
        led2.task_state = "running"
        led2.goal = f"Project {secret} roadmap"
        store.save(led2)
        assert tl.scrub_ledger_for_forget(text_matcher=secret, reason="forgotten") >= 1
        assert store.active_for("t-forget-mentions") is None

        # Now scrub t-forget-1 (as _forget_turn_steps does when forgetting one turn of that chat),
        # then run a later turn and assert the forgotten text is in NO prompt.
        assert tl.scrub_ledger_for_forget(thread_ids=["t-forget-1"], reason="forgotten") == 1
        llm_after = _PromptRecorderLLM()
        graph_after = build_supervisor_graph(
            llm=llm_after,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=True,
        )
        await graph_after.ainvoke(
            {"messages": [{"role": "user", "content": "Hello again"}], "thread_id": "t-forget-1", "max_iterations": 5},
            config={"configurable": {"thread_id": "t-forget-1"}, "recursion_limit": 25},
        )
        assert llm_after.prompts
        assert all(secret not in p for p in llm_after.prompts)

        # 3. A chat kept out of memory keeps its task record like its history and
        #    runs its tasks (owner, 2026-12-08): "Don't remember this chat" no
        #    longer scrubs the record; forgetting the chat does (forget_chat,
        #    the forget_past of the memory switch). Before, the record was
        #    scrubbed every turn and no long task could run in such a chat.
        led3 = store.get_or_create("t-not-remembered")
        led3.task_id = "task-f3"
        led3.task_state = "running"
        led3.goal = f"Secret goal {secret}"
        led3.steer_inbox = [f"Secret steer {secret}"]
        store.save(led3)

        monkeypatch.setattr(forget_mod, "chat_remembered", lambda key, *, tenant_id, conn=None: key != "t-not-remembered")
        llm_nr = _PromptRecorderLLM()
        graph_nr = build_supervisor_graph(
            llm=llm_nr,  # type: ignore[arg-type]
            system_prompt="You are a test assistant.",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=controls,
            authority=controls,
            tracer=controls,
            task_runtime_on=True,
        )
        await graph_nr.ainvoke(
            {"messages": [{"role": "user", "content": "Hi"}], "thread_id": "t-not-remembered", "max_iterations": 5},
            config={"configurable": {"thread_id": "t-not-remembered"}, "recursion_limit": 25},
        )
        assert llm_nr.prompts
        kept = store.active_for("t-not-remembered")
        assert kept is not None and kept.status != "forgotten"
        assert secret in kept.goal
        # Forgetting the chat still clears it: the forget path, not the flag.
        tl.scrub_ledger_for_forget(thread_ids=["t-not-remembered"], reason="forgotten")
        assert store.active_for("t-not-remembered") is None
    finally:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_forget_turn_scrubs_drained_steer_and_ledger_note_from_restored_checkpoint(tmp_path, monkeypatch):
    """High 6 (review 2): a running task drains a steer containing a secret into the checkpoint;
    forget_episode (real _forget_turn path) runs; the next turn restored from the SAME checkpoint
    has the secret in NO message and NO LLM prompt."""
    import sqlite3
    import time

    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.memory import forget as forget_mod
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    secret = "ZEPHYR_CHECKPOINT_SECRET_7731"
    tid = "t-cp-forget-1"
    controls = _NoopControls()
    saver = MemorySaver()
    llm = _PromptRecorderLLM()
    graph = build_supervisor_graph(
        llm=llm,  # type: ignore[arg-type]
        system_prompt="You are a test assistant.",
        tool_definitions=[],
        tool_executor=None,
        cost_breaker=controls,
        authority=controls,
        tracer=controls,
        checkpointer=saver,
        task_runtime_on=True,
    )
    cfg = {"configurable": {"thread_id": tid}, "recursion_limit": 25}

    try:
        # 1. Seed a running task with the secret in both goal and steer_inbox, then run Turn 1
        # so the ledger block AND drained steer land in the checkpoint.
        store = tl.get_ledger_store()
        led = store.get_or_create(tid)
        led.task_id = "task-cp-1"
        led.task_state = "running"
        led.goal = f"Task goal with {secret}"
        led.steps = [tl.LedgerStep(text="Do step 1", status="done", id="s1", kind="read")]
        led.steer_inbox = [f"Steer with {secret}"]
        store.save(led)

        await graph.ainvoke(
            {"messages": [{"role": "user", "content": "Run turn 1"}], "thread_id": tid, "max_iterations": 5},
            config=cfg,
        )
        # Negative control: secret IS in Turn 1's prompt AND in the saved checkpoint messages!
        assert any(secret in p for p in llm.prompts)
        snap1 = await graph.aget_state(cfg)
        cp_msgs1 = list((snap1.values or {}).get("messages") or [])
        assert any(secret in str(m.get("content") or "") for m in cp_msgs1 if isinstance(m, dict))

        # 2. Record Turn 1 as an episode in memory_state.db and call REAL forget_episode (_forget_turn).
        conn = forget_mod._open()
        conn.execute(
            "INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
            "summary_text, tier, created_at, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("ep-1", "default", tid, 1, "Run turn 1", "Understood.", "", "active", time.time(), "{}"),
        )
        conn.commit()
        conn.close()

        res = forget_mod.forget_episode("ep-1", tenant_id="default")
        assert res["ok"] is True
        assert store.latest_stop_gen(tid) >= 1

        # 3. Run Turn 2 restoring from the SAME checkpoint -> secret must be in NO prompt and NO checkpoint message!
        llm.prompts.clear()
        await graph.ainvoke(
            {
                "messages": cp_msgs1 + [{"role": "user", "content": "Follow-up after forget"}],
                "thread_id": tid,
                "max_iterations": 5,
            },
            config=cfg,
        )
        assert llm.prompts
        assert all(secret not in p for p in llm.prompts), f"secret leaked into Turn 2 prompt: {llm.prompts}"
        snap2 = await graph.aget_state(cfg)
        cp_msgs2 = list((snap2.values or {}).get("messages") or [])
        assert all(secret not in str(m.get("content") or "") for m in cp_msgs2 if isinstance(m, dict))
    finally:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
