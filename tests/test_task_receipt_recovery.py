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


def test_unknown_receipt_survives_display_limit(tmp_path, monkeypatch):
    from kazma_ui.turn_resume import _open_effects

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    db = journal._EffectJournal(tmp_path / "tool_effects.db")
    db.begin("lost", "old", "t", "send_message")
    for i in range(201):
        db.begin(str(i), "new", "t", "file_write")
        db.finish(str(i), {"content": "ok"})
    assert _open_effects("t", 0) == ["send_message"]


def test_ambiguous_answer_never_picks_first_step():
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger
    from kazma_core.agent.task_parking import _apply_effect_uncertain_answer

    steps = [LedgerStep(k, id=k, status="running") for k in ("a", "b")]
    led = TaskLedger(thread_id="t", steps=steps, task_state="waiting",
                     waiting_on={"kind": "effect_uncertain", "ref": "abc"})
    _apply_effect_uncertain_answer(led, "done")
    assert all(step.status == "running" for step in steps)


async def test_receipt_is_bound_to_correct_step_and_answer_survives(tmp_path, monkeypatch):
    from kazma_core.agent import task_ledger as tl, task_parking as parking

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)
    steps = [tl.LedgerStep(k, id=k, kind="write", status="running") for k in ("a.txt", "b.txt")]
    led = tl.TaskLedger(thread_id="t", task_id="plan", task_state="running", steps=steps)
    assert store.save(led)
    state = {"thread_id": "t", "created_at": "first", "turn_uid": "one",
             "turn_tasks": {"turn": "one", "live": ["plan"]}}
    executor = Mock(execute=AsyncMock(side_effect=TimeoutError()))
    for key in ("b.txt", "a.txt"):
        with pytest.raises(journal.EffectUncertain):
            await journal.execute_effect(executor, state, {"id": key, "name": "file_append"}, {"path": key})
    journal._EffectJournal(tmp_path / "tool_effects.db").begin(
        "other", "h", "t", "file_append", space="unrelated", task_id="plan",
    )
    rows = journal.pending_receipts(led, 0)
    first, other = sorted(rows, key=lambda row: row["step_id"], reverse=True)
    assert first["step_id"] == "b.txt"
    parked, _ = parking._park_task_effect_uncertain("t", first["effect_id"], tool_name=first["tool"],
                                                    step_id=first["step_id"], remaining=[other])
    assert parking._apply_effect_uncertain_answer(parked, "mark done") == "done"
    assert parked.task_state == "waiting" and parked.steps[1].status == "done"
    assert parked.steps[0].status == "running" and parked.waiting_on["ref"] == other["effect_id"]
    assert store.save(parked)
    assert journal.pending_receipts(store.active_for("t"), 0) == [other]
    assert parking._apply_effect_uncertain_answer(parked, "retry") == "retry"
    assert store.save(parked)
    executor.execute = AsyncMock(return_value={"content": "saved"})
    for i in (1, 2):
        await journal.execute_effect(executor, state, {"id": str(i), "name": "file_append"}, {"path": "a.txt"})
    assert executor.execute.await_count == 1
    assert journal.pending_receipts(store.active_for("t"), 0) == []
