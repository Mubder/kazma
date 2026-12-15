"""Effects and claims survive fresh model calls and restarts."""
from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from kazma_core.agent import effect_journal as journal


@pytest.mark.parametrize("planned", [False, True])
async def test_new_call_reuses_operation(tmp_path, monkeypatch, planned):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    state = {"thread_id": "thread", "created_at": "first", "iteration": 1}
    call = {"id": "one", "name": "file_append"}
    executor = Mock(execute=AsyncMock(return_value={"content": "saved"}))
    for turn in ("first", "second"):
        if planned:
            state.update(turn_uid=turn, created_at=turn, turn_tasks={"turn": turn, "live": ["plan"]})
        await journal.execute_effect(executor, state, {**call, "id": turn}, {"path": "one"})
        state["iteration"] += 1
    assert executor.execute.await_count == 1
    await journal.execute_effect(executor, state, call, {"path": "two"})
    assert executor.execute.await_count == 2


async def test_unknown_operation_blocks_fresh_id(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    executor = Mock(execute=AsyncMock(side_effect=TimeoutError()))
    for i in (1, 2):
        with pytest.raises(journal.EffectUncertain):
            await journal.execute_effect(executor, {"thread_id": "t", "created_at": "now", "iteration": i},
                                         {"id": str(i), "name": "file_append"}, {"path": "same"})
    assert executor.execute.await_count == 1


async def test_evicted_success_remains_provable():
    from kazma_core.agent.graph_tool_worker import tool_worker_node
    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    old = {"proof": {"name": "file_write", "content": "private", "iteration": 1}}
    old.update({str(i): {"name": "web_search", "iteration": 2} for i in range(199)})
    state = await tool_worker_node({
        "thread_id": "t", "messages": [{"role": "user", "content": "plan"}],
        "tool_results": old, "iteration": 3,
        "tool_calls_pending": [{"id": "latest", "name": "web_search", "arguments": {"q": "q"}}],
    }, tool_executor=Mock(execute=AsyncMock(return_value={"content": "ok"})), tracer=Mock(), allow_interrupt=False)
    assert len(state["tool_results"]) == 200 and "proof" not in state["tool_results"]
    step = LedgerStep("write", kind="write", status="running", pending_claim={"call_id": "proof"})
    ledger = TaskLedger(thread_id="t", task_id="plan", steps=[step])
    assert _verify_pending_claims(ledger, state)[0]
    assert "private" not in str(state["task_proofs"])
    assert step.evidence["call_id"] == "proof"
