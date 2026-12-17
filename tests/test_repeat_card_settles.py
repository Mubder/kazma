"""How an unknown outcome is settled, and by whom (the review-7 findings).

* Only a call that ran -- its result is in the state (``SEEN_KEY``) --
  covers an earlier receipt with its "again"; a call merely pending in the
  step never does (R7-1).
* A plan store that fails at dispatch withholds the call, typed (R7-3).
* A push carries its remote's name as well as its address, and its branch
  read from ``.git/HEAD`` when it names none (R7-4, R7-4b).
* Receipts gone, a decision keeps no words of them (§15 I).
* "Skip" on a card clears the chat's move / fork guard for those receipts
  (R7-2b), and the guard has its own settle card, answered by the person
  whose call it was or the space's owner (R7-2).
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent import effect_journal as journal
from kazma_core.agent import task_ledger as tl

from tests.test_repeat_card_asks_for_the_same_work import (  # noqa: F401 - plan, swarm and the hold are fixtures
    _BRIEF,
    _EMAIL,
    _call,
    _cut,
    _receipt,
    _restart,
    _run,
    _steps_hold_their_calls,
    _turn,
    _worker_state,
    plan,
    swarm,
)

_SARA = {**_EMAIL, "to": "sara@example.org"}


def _busy_once(monkeypatch) -> None:
    """The receipts are busy for one call's admission: that call is withheld
    before it has a receipt of its own, and never runs."""
    real = journal._EffectJournal.begin
    state = {"done": False}

    def begin(self: Any, *args: Any, **kwargs: Any) -> Any:
        if not state["done"]:
            state["done"] = True
            raise sqlite3.OperationalError("database is locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(journal._EffectJournal, "begin", begin)


# ── R7-1: a pending sibling's "again" never covers ──────────────────────────


@pytest.mark.parametrize("sibling_withheld", [True, False], ids=["sibling-withheld", "control-no-sibling-answer"])
async def test_r7_1_a_withheld_sibling_s_again_never_covers_the_call_that_runs(plan, monkeypatch, tmp_path,
                                                                              sibling_withheld):
    """Two sends of one step, both carded about one unknown outcome. The
    person says "Send it again" for b, which is withheld before its receipt
    (never ran), then for c, which runs. b sat in the step's pending calls,
    and its answer read as "covering" the outcome: c ran without settling
    it, and every later send of the chat kept asking."""
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    two = _turn("two")
    b, c = _call("b", "email_send"), _call("c", "email_send")
    two["tool_calls_pending"] = [b, c]
    card_b, card_c = journal.repeat_of(two, b, _EMAIL), journal.repeat_of(two, c, _SARA)
    assert card_b is not None and card_c is not None and card_b.receipts == card_c.receipts
    if sibling_withheld:
        assert journal.record_card_answer(two, b, card_b.receipts, "again")
        _busy_once(monkeypatch)
        with pytest.raises(journal.EffectUncertain) as held:
            await journal.execute_effect(executor, two, b, _EMAIL)
        assert held.value.kind == "withheld"
    assert journal.record_card_answer(two, c, card_c.receipts, "again")
    assert await journal.execute_effect(executor, two, c, _SARA) == {"content": "sent"}
    assert _receipt(tmp_path, card_c.receipts[0])["answer"] == "again"
    assert journal.repeat_of(_turn("three"), _call("d", "email_send"), {**_EMAIL, "to": "zed@example.org"}) is None
    assert journal.unanswered_unknown("t", space="") == []


async def test_r7_1_control_a_sibling_that_ran_covers_a_done_receipt_for_the_next(plan, monkeypatch):
    """A call whose result the state holds (it ran on its "again") still
    covers the done receipt it was answered about: the step's next send to
    the same place is the model's own, not asked again."""
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    b, c = _call("b", "email_send"), _call("c", "email_send")
    resumed["tool_calls_pending"] = [b, c]
    card = journal.repeat_of(resumed, b, _EMAIL)
    assert card is not None and card.kind == "done"
    assert journal.record_card_answer(resumed, b, card.receipts, "again")
    assert await journal.execute_effect(executor, resumed, b, _EMAIL) == {"content": "sent"}
    assert journal.repeat_of(resumed, c, _EMAIL) is None
    assert await journal.execute_effect(executor, resumed, c, _EMAIL) == {"content": "sent"}


async def test_r7_1_an_again_for_a_call_only_pending_covers_nothing(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    d, e = _call("d", "email_send"), _call("e", "email_send")
    resumed["tool_calls_pending"] = [d, e]
    card_d = journal.repeat_of(resumed, d, _EMAIL)
    assert card_d is not None and journal.record_card_answer(resumed, d, card_d.receipts, "again")
    assert journal.repeat_of(resumed, e, _EMAIL) is not None, "d never ran, yet its answer let e through"


@pytest.mark.parametrize("sibling_withheld", [True, False], ids=["sibling-withheld", "control-no-sibling-answer"])
async def test_r7_1_of_two_redispatches_the_one_that_runs_is_keyed_by_the_first(swarm, monkeypatch,
                                                                              sibling_withheld):
    """The same with two ``dispatch_swarm`` calls re-running a job a restart
    cut: the one that ran was keyed by its own receipt, so its worker emailed
    Bob a second time."""
    sent: list[str] = []

    async def send(_name: str, args: dict[str, Any]) -> dict[str, Any]:
        sent.append(args["to"])
        return {"content": "sent"}

    await journal.execute_effect(swarm.dispatcher, _turn("one"), _call("d1", "dispatch_swarm"), _BRIEF)
    first = swarm.engine.tasks[-1]
    await journal.execute_effect(Mock(execute=send), _worker_state(first), _call("w1", "email_send"), _EMAIL)
    _restart(monkeypatch)
    swarm.jobs[first.id] = SimpleNamespace(status="failed", metadata={"execution_outcome": "unknown"})
    resumed = _turn("one", 2)
    d2, d3 = _call("d2", "dispatch_swarm"), _call("d3", "dispatch_swarm")
    resumed["tool_calls_pending"] = [d2, d3]
    card2, card3 = journal.repeat_of(resumed, d2, _BRIEF), journal.repeat_of(resumed, d3, _BRIEF)
    assert card2 is not None and card3 is not None and card2.kind == "unknown"
    if sibling_withheld:
        assert journal.record_card_answer(resumed, d2, card2.receipts, "again")
        _busy_once(monkeypatch)
        assert await _run(swarm.dispatcher, resumed, "d2", _BRIEF, "dispatch_swarm") == "HELD"
    assert journal.record_card_answer(resumed, d3, card3.receipts, "again")
    await journal.execute_effect(swarm.dispatcher, resumed, d3, _BRIEF)
    second = swarm.engine.tasks[-1]
    assert second.metadata["effect_scope"] == first.metadata["effect_scope"]
    out = await _run(Mock(execute=send), _worker_state(second), "w1", _EMAIL, "email_send")
    assert out["not_run"] and sent == ["bob@example.org"]


# ── R7-3: a plan store that fails at dispatch withholds the call ────────────


@pytest.mark.parametrize("error", [RuntimeError("the store's pool is not there"), LookupError("no such plan"),
                                   sqlite3.OperationalError("database is locked")],
                         ids=["pool-gone", "lookup", "control-sqlite"])
async def test_r7_3_a_plan_store_that_fails_at_dispatch_withholds_the_call(plan, monkeypatch, error):
    """The plan is read strictly at dispatch (whether a command acts outside,
    which step it serves); a failure ``store_errors`` names -- a pool that
    is not there -- escaped ``execute_effect`` untyped, and the tool worker's
    danger path does not catch it."""
    plan(tl.LedgerStep("Email the report", id="s1", kind="external", status="running"))

    def broken(self: Any, thread_id: str, tenant_id: str | None = None, *, strict: bool = False) -> Any:
        if strict:
            raise error
        return None

    monkeypatch.setattr(tl.TaskLedgerStore, "active_for", broken)
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    for name, args in (("email_send", _EMAIL), ("shell_exec", {"command": "git push origin main"})):
        with pytest.raises(journal.EffectUncertain) as held:
            await journal.execute_effect(executor, _turn("one", live=True), _call(f"a-{name}", name), args)
        assert held.value.kind == "withheld" and held.value.tool == name
    assert executor.execute.await_count == 0
