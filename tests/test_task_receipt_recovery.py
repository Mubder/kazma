"""Effects and claims survive fresh model calls and restarts."""
from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from kazma_core.agent import effect_journal as journal


@pytest.mark.parametrize("restart", [False, True])
async def test_new_call_recovers_one_step_after_restart_or_continue(tmp_path, monkeypatch, restart):
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)
    step = tl.LedgerStep("Append", id="s1", kind="write", status="running")
    assert store.save(tl.TaskLedger(thread_id="thread", task_id="plan", task_state="running", steps=[step]))
    executor = Mock(execute=AsyncMock(return_value={"content": "saved"}))
    state = {"thread_id": "thread", "created_at": "first", "iteration": 1, "turn_uid": "first",
             "turn_tasks": {"turn": "first", "live": ["plan"]}}
    call = {"id": "one", "name": "file_append"}
    await journal.execute_effect(executor, state, call, {"path": "one"})
    if restart:
        monkeypatch.setattr(journal, "_PROCESS", "restart")
    else:
        state.update(turn_uid="second", created_at="second", turn_tasks={"turn": "second", "live": ["plan"]})
    state["iteration"] += 1
    for _ in range(2):
        await journal.execute_effect(executor, state, {**call, "id": "resumed"}, {"path": "one"})
    assert executor.execute.await_count == 1
    await journal.execute_effect(executor, state, {**call, "id": "deliberate"}, {"path": "one"})
    assert executor.execute.await_count == 2
    await journal.execute_effect(executor, state, call, {"path": "two"})
    assert executor.execute.await_count == 3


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
    for _ in range(2):
        await journal.execute_effect(executor, state, {"id": "approved-retry", "name": "file_append"}, {"path": "a.txt"})
    assert executor.execute.await_count == 1
    assert journal.pending_receipts(store.active_for("t"), 0) == []


async def test_rerun_same_command_in_one_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    outputs = [{"content": "1 failed"}, {"content": "all passed"}]
    executor = Mock(execute=AsyncMock(side_effect=outputs))
    state = {"thread_id": "t", "created_at": "turn-1", "iteration": 1}
    first = await journal.execute_effect(executor, state, {"id": "a", "name": "shell_exec"}, {"command": "pytest -q"})
    state["iteration"] = 3
    second = await journal.execute_effect(executor, state, {"id": "b", "name": "shell_exec"}, {"command": "pytest -q"})
    assert first == outputs[0]
    assert executor.execute.await_count == 2
    assert second == outputs[1]


async def test_retry_after_known_error(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    outputs = [{"content": "SMTP timeout", "is_error": True}, {"content": "sent"}]
    executor = Mock(execute=AsyncMock(side_effect=outputs))
    state = {"thread_id": "t", "created_at": "turn-1", "iteration": 1}
    args = {"to": "a@example.com", "subject": "x", "body": "y"}
    await journal.execute_effect(executor, state, {"id": "a", "name": "send_email"}, args)
    state["iteration"] = 2
    second = await journal.execute_effect(executor, state, {"id": "b", "name": "send_email"}, args)
    assert executor.execute.await_count == 2
    assert second == outputs[1]


async def test_same_request_for_two_different_steps(tmp_path, monkeypatch):
    from kazma_core.agent import task_check, task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)
    steps = [tl.LedgerStep("Append", id=k, kind="write", status=s)
             for k, s in (("one", "running"), ("two", "pending"))]
    led = tl.TaskLedger(thread_id="t", task_id="plan", task_state="running", steps=steps)
    executor = Mock(execute=AsyncMock(return_value={"content": "saved"}))
    state = {"thread_id": "t", "created_at": "first", "turn_uid": "one",
             "turn_tasks": {"turn": "one", "live": ["plan"]}}
    for i, step in enumerate(steps, 1):
        assert store.save(led)
        proof = {"name": "file_append", "iteration": i}
        state["iteration"] = i
        await journal.execute_effect(executor, state, {"id": step.id, "name": "file_append"},
                                     {"path": "same"}, proof=proof)
        step.pending_claim = {"call_id": step.id}
        assert task_check._verify_pending_claims(led, {"tool_results": {step.id: proof}}) == (True, [])
    assert executor.execute.await_count == 2


async def test_deliberate_calls_within_each_scheduled_attempt(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    outputs = [{"content": "first"}, {"content": "second"}]
    executor = Mock(execute=AsyncMock(side_effect=outputs))
    for attempt in ("initial", "restart"):
        state = {"thread_id": "cron", "scheduled_occurrence": "due", "created_at": attempt}
        for i, result in enumerate(outputs, 1):
            state["iteration"] = i
            call = {"id": f"{attempt}-{i}", "name": "file_append"}
            assert await journal.execute_effect(executor, state, call, {"path": "one"}) == result
    assert executor.execute.await_count == 2


async def test_uncertain_error_keeps_the_reservation_across_fresh_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    executor = Mock(execute=AsyncMock(return_value={"is_error": True, "effect_uncertain": True}))
    for i in (1, 2):
        with pytest.raises(journal.EffectUncertain):
            await journal.execute_effect(executor, {"thread_id": "t", "created_at": "now", "iteration": i},
                                         {"id": str(i), "name": "email_send"}, {"to": "one@example.org"})
    assert executor.execute.await_count == 1


async def test_document_export_has_a_receipt_without_a_semantic_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    executor = Mock(execute=AsyncMock(return_value={"content": "Saved to: reports/summary.pptx"}))
    state = {"thread_id": "docs", "created_at": "now", "iteration": 1}
    call = {"id": "export", "name": "generate_pptx"}
    for _ in range(2):
        await journal.execute_effect(executor, state, call, {"title": "summary"})
    executor.execute.assert_awaited_once()
