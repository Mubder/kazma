"""Claims must prove the action they close, including after a restart."""
from __future__ import annotations

import pytest

from kazma_core.agent import task_check
from kazma_core.agent.task_ledger import LedgerStep, TaskLedger


def plan(kind="write", title="Write report.md"):
    return TaskLedger(thread_id="proof", task_id="plan", task_state="running",
                      steps=[LedgerStep(title, id="s1", kind=kind, status="running")])


def claim(ledger, result):
    ledger.steps[0].pending_claim = {"call_id": "call"}
    return task_check._verify_pending_claims(ledger, {"tool_results": {"call": {"iteration": 1, **result}}})[0]


@pytest.mark.parametrize(("kind", "title"), [("write", "Write report.md"), ("external", "أرسل التقرير")])
def test_read_cannot_prove_a_mutation(kind, title):
    assert not claim(plan(kind, title), {"name": "file_read", "content": "report.md"})


def test_wrong_target_is_not_evidence():
    assert not claim(plan(), {"name": "file_write", "arguments": {"path": "elsewhere.md"}})


@pytest.mark.parametrize("filler", ["x" * 220, "تم " * 60])
def test_length_is_not_synthesis(filler):
    ledger = plan("synthesis")
    assert not task_check._close_summary_with_answer(ledger, {}, filler)[0]


def test_explicit_tool_and_target_survive_serialization():
    from kazma_core.agent.task_plan_tool import _expectation

    ledger = plan("write", "Save results")
    step = LedgerStep("Save results", kind="write", id="s1", **_expectation({"tool": "file_write", "target": "a.txt"}))
    ledger.steps = [LedgerStep.from_dict(step.to_dict())]
    assert not claim(ledger, {"name": "file_write", "arguments": {"path": "b.txt"}})
    assert not claim(ledger, {"name": "file_edit", "arguments": {"path": "a.txt"}})
    assert claim(ledger, {"name": "file_write", "arguments": {"path": "a.txt"}})


async def test_blocking_every_step_leaves_unfinished_work(monkeypatch):
    from unittest.mock import AsyncMock

    ledger = plan()
    ledger.steps[0].status = "blocked"
    ledger.steps[0].blocked_reason = "Awaiting information"
    monkeypatch.setattr(task_check, "_steers_that_came", AsyncMock(return_value=[]))
    monkeypatch.setattr(task_check, "_save_ledger", AsyncMock(return_value=True))
    await task_check._check_live_task(ledger, {}, ledger.thread_id, [], "model_done")
    assert ledger.task_state == "stopped" and ledger.status != "done"
    assert ledger.next_action == ledger.steps[0].title and ledger.stop_reason


@pytest.mark.parametrize(("word", "reason"), [("continue", "budget:max_steps"), ("كمل", "no_progress"),
                                             ("continue", "blocked")])
async def test_continue_reopens_same_plan(tmp_path, monkeypatch, word, reason):
    from kazma_core import config_store
    from kazma_core.agent import task_ledger as tl
    from tests._no_models import keep_models_out
    from tests.test_long_runs_stage3c_approvals_parking import _drive_supervisor

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    config_store.reset_config_store()
    config_store.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)
    try:
        led = store.get_or_create("resume")
        led.task_id, led.task_state, led.stop_reason = "same", "stopped", reason
        led.budget = {"max_steps": 3}
        led.spend["steps"] = 3
        led.counters["no_progress"] = 3
        led.steps = [tl.LedgerStep("first", status="done", evidence={"call_id": "saved"}),
                     tl.LedgerStep("next", status="blocked" if reason == "blocked" else "running")]
        led.declare_next("next")
        assert store.save(led)
        await _drive_supervisor("resume", word)
        after = store.active_for("resume")
        assert after.task_state == "running" and after.task_id == "same"
        assert after.steps[1].status == "running" and after.steps[0].evidence == {"call_id": "saved"}
        # The supervisor call itself costs one more step.
        assert after.spend["steps"] == 4 and after.budget["max_steps"] == 6
        assert after.counters["no_progress"] == 0
    finally:
        config_store.reset_config_store()


def test_resume_cannot_overwrite_another_resume_or_user_stop(tmp_path):
    from kazma_core.agent.task_ledger import TaskLedgerStore

    store = TaskLedgerStore(tmp_path / "ledger.db")
    led = store.get_or_create("test")
    led.task_id, led.task_state, led.stop_reason = "same", "stopped", "cancelled"
    led.steps = [LedgerStep("pending", id="s1")]
    assert store.save(led)
    assert not task_check.resume_stopped_plan(store, led, "continue")
    led.stop_reason = "no_progress"
    assert store.save(led)
    stale = store.active_for("test")
    assert task_check.resume_stopped_plan(store, led, "continue")
    assert not task_check.resume_stopped_plan(store, stale, "continue")
