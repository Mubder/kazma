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
* A forget that lands after Continue's own check never lets the continued
  turn's replay send again; a runtime task of a forgotten chat is closed,
  never parked; Continue says so in the catalog's words (L1).
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent import effect_journal as journal
from kazma_core.agent import task_ledger as tl

from tests.test_outside_actions_run_once import start_pass  # noqa: F401 - a fixture
from tests.test_repeat_card_asks_for_the_same_work import (  # noqa: F401 - plan, swarm, the hold, cut_turn are fixtures
    _BRIEF,
    _EMAIL,
    _call,
    _cut,
    _forget_the_chat,
    _receipt,
    _remotes,
    _restart,
    _run,
    _settle as _turn_ended,
    _steps_hold_their_calls,
    _turn,
    _worker_state,
    cut_turn,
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


# ── R7-4, R7-4b: a push is one place however its remote or branch is read ──


def _locked_config(monkeypatch) -> None:
    from kazma_core.agent import outside_request

    def locked(_root: Any) -> Any:
        raise PermissionError("the config is being rewritten")

    monkeypatch.setattr(outside_request, "_git_config", locked)


@pytest.mark.parametrize("config", ["unreadable", "control-read"])
async def test_r7_4_the_same_push_text_asks_when_the_config_cannot_be_read(plan, tmp_path, monkeypatch, config):
    """Turn one pushed ``git push origin main`` with origin read as its
    address; the resumed turn replays the very same text while the config
    cannot be read: the remote fell back to its name, the marks no longer
    met, and the replay ran with no card."""
    _remotes(tmp_path, monkeypatch)
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    push = {"command": "git push origin main"}
    await _run(executor, _turn("one"), "a", push, "shell_exec")
    _restart(monkeypatch)
    if config == "unreadable":
        _locked_config(monkeypatch)
    card = journal.repeat_of(_turn("one", 2), _call("b", "shell_exec"), push)
    assert card is not None and card.kind == "done"
    tool = journal.repeat_of(_turn("one", 2), _call("c", "git_push"), {"branch": "main"})
    assert tool is None  # the tool's own receipts are its own: another tool asks nothing


def test_r7_4_the_tool_form_keeps_the_remote_s_name_too(tmp_path, monkeypatch):
    from kazma_core.agent.outside_request import destination_key, same_destination

    _remotes(tmp_path, monkeypatch)
    read = destination_key("git_push", {"remote": "origin", "branch": "main"})
    _locked_config(monkeypatch)
    assert same_destination(read, destination_key("git_push", {"remote": "origin", "branch": "main"}))
    # Control: another remote by name is another place, read or not.
    assert not same_destination(read, destination_key("git_push", {"remote": "fork", "branch": "main"}))


_ON_MAIN = ["git push", "git push origin", "git push origin HEAD", "git push origin @", "git push origin HEAD:main",
            "git push origin +main", "git push origin refs/heads/main", "git push origin main"]


@pytest.mark.parametrize("second", _ON_MAIN)
async def test_r7_4b_a_push_of_the_checked_out_branch_written_another_way_asks(plan, tmp_path, monkeypatch, second):
    """``git push`` and ``git push origin HEAD`` with main checked out push
    main to origin: a resumed turn's replay of ``git push origin main``
    written so ran with no card."""
    _remotes(tmp_path, monkeypatch)
    (tmp_path / "work" / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    await _run(executor, _turn("one"), "a", {"command": "git push origin main"}, "shell_exec")
    _restart(monkeypatch)
    card = journal.repeat_of(_turn("one", 2), _call("b", "shell_exec"), {"command": second})
    assert card is not None and card.kind == "done", f"`{second}` replays `git push origin main` with no card"


@pytest.mark.parametrize(("head", "second"), [
    ("ref: refs/heads/dev\n", "git push"), ("ref: refs/heads/dev\n", "git push origin HEAD"),
    ("ref: refs/heads/main\n", "git push origin dev"), ("ref: refs/heads/main\n", "git push fork HEAD"),
    ("0123456789abcdef0123456789abcdef01234567\n", "git push origin HEAD"),  # detached: names no branch
])
async def test_r7_4b_control_another_branch_or_remote_is_another_place(plan, tmp_path, monkeypatch, head, second):
    _remotes(tmp_path, monkeypatch)
    (tmp_path / "work" / ".git" / "HEAD").write_text(head, encoding="utf-8")
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    await _run(executor, _turn("one"), "a", {"command": "git push origin main"}, "shell_exec")
    _restart(monkeypatch)
    assert journal.repeat_of(_turn("one", 2), _call("b", "shell_exec"), {"command": second}) is None


@pytest.mark.parametrize("second", [{"remote": "origin"}, {"branch": "HEAD"}, {"remote": "origin", "branch": "main"}])
def test_r7_4b_the_tool_s_branch_left_out_is_the_checked_out_one(tmp_path, monkeypatch, second):
    from kazma_core.agent.outside_request import destination_key, same_destination

    _remotes(tmp_path, monkeypatch)
    (tmp_path / "work" / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    one = destination_key("git_push", {"branch": "main"})
    assert same_destination(one, destination_key("git_push", second))
    assert not same_destination(one, destination_key("git_push", {"branch": "dev"}))


def test_r7_4b_a_head_that_cannot_be_read_leaves_the_written_form(tmp_path, monkeypatch):
    """Reading HEAD fails: the same text still meets, and ``git push`` is
    not taken for a push of any branch."""
    from kazma_core.agent import outside_request
    from kazma_core.agent.outside_request import destination_key, same_destination

    _remotes(tmp_path, monkeypatch)
    monkeypatch.setattr(outside_request, "_git_folders", Mock(side_effect=PermissionError("locked")))
    bare = destination_key("shell_exec", {"command": "git push"})
    assert same_destination(bare, destination_key("shell_exec", {"command": "git push"}))
    assert not same_destination(bare, destination_key("shell_exec", {"command": "git push origin main"}))


# ── §15 I: a decision whose receipts are gone keeps no word of them ────────


@pytest.mark.parametrize("answer", ["no", "skip", "went_out"])
async def test_a_decision_kept_after_a_forget_holds_no_word_of_what_was_forgotten(plan, monkeypatch, tmp_path,
                                                                                    answer):
    """The chat was forgotten while its card waited; the person's "No" (or
    "It went out") is kept as the call's own receipt so its replay never
    runs. That receipt kept the forgotten turn's request hash, where it
    went, its turn, and a note naming the earlier send -- a forget must take
    the words and leave only the guard (§15 I)."""
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    asked = {**_call("b", "email_send"), "arguments": _EMAIL}
    card = journal.repeat_of(resumed, asked, _EMAIL)
    assert card is not None and card.kind == "done"
    journal.forget_thread_receipts("t")
    kept = journal.record_card_answer(resumed, asked, card.receipts, answer)
    assert kept.decided
    [row] = [r for r in _all(tmp_path)]
    assert (row["request_hash"], row["destination"], row["turn_uid"], row["turn_id"]) == ("", "", "", "")
    words = str(row["result_json"])
    for gone in ("bob", "Invoice", "example.org", "said no", "went out", "UTC", "email_send"):
        assert gone not in words, f"the decision keeps {gone!r}: {words}"
    out = await _run(executor, resumed, "b", _EMAIL, "email_send")
    assert out["not_run"] and executor.execute.await_count == 1  # its replay is the decision, never a run


async def test_control_an_answer_on_receipts_still_there_is_kept_on_them_and_no_decision_row(plan, monkeypatch,
                                                                                              tmp_path):
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _run(executor, _turn("one"), "a", _EMAIL, "email_send")
    _restart(monkeypatch)
    resumed = _turn("one", 2)
    card = journal.repeat_of(resumed, _call("b", "email_send"), _EMAIL)
    kept = journal.record_card_answer(resumed, _call("b", "email_send"), card.receipts, "no")
    assert kept.kept == 1 and not kept.decided and len(_all(tmp_path)) == 1
    out = await _run(executor, resumed, "b", _EMAIL, "email_send")
    assert out["not_run"] and out["answer"] == "no" and "said no" in out["content"]


def _all(tmp_path: Any) -> list[dict[str, Any]]:
    from contextlib import closing

    with closing(sqlite3.connect(str(tmp_path / "tool_effects.db"))) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM tool_effects ORDER BY started_at")]


# ── R7-2b: "Skip" clears the chat's move / fork guard ──────────────────────


@pytest.mark.parametrize("answer", ["skip", "went_out", "again"])
async def test_r7_2b_an_answer_on_the_repeat_card_clears_the_move_and_fork_guard(plan, monkeypatch, tmp_path,
                                                                                answer):
    """The person checked and decided on the card ("Skip": it did not go
    out and should not). The chat stayed refused for a move or a fork;
    only "Send it again" or "It went out" cleared it. Each answer clears it
    now; "Skip" still has a later call of the tool asked first."""
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    two = _turn("two")
    card = journal.repeat_of(two, _call("b", "email_send"), _EMAIL)
    assert card is not None and journal.record_card_answer(two, _call("b", "email_send"), card.receipts, answer)
    await _run(executor, two, "b", _EMAIL, "email_send")
    assert journal.unanswered_unknown("t", space="") == [], f"answered {answer!r}: the chat is still refused"
    later = journal.repeat_of(_turn("three"), _call("c", "email_send"), {**_EMAIL, "to": "zed@example.org"})
    if answer == "skip":
        assert later is not None and later.kind == "unknown"  # seen and decided; the tool still asks first


async def test_r7_2b_control_a_skipped_outcome_is_still_settled_by_a_later_answer_and_keeps_its_guard(
        plan, monkeypatch, tmp_path):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    two = _turn("two")
    card = journal.repeat_of(two, _call("b", "email_send"), _EMAIL)
    assert journal.record_card_answer(two, _call("b", "email_send"), card.receipts, "skip")
    receipt = card.receipts[0]
    assert _receipt(tmp_path, receipt)["answer"] == "skip"
    journal.forget_turn_receipts(["t"], "one")  # a skipped outcome's guard outlives the forget, no words
    assert _receipt(tmp_path, receipt)["request_hash"] == ""
    three = _turn("three")
    again = journal.repeat_of(three, _call("c", "email_send"), _EMAIL)
    assert again is not None and again.receipts == (receipt,)
    assert journal.record_card_answer(three, _call("c", "email_send"), again.receipts, "again")
    assert await _run(executor, three, "c", _EMAIL, "email_send") == {"content": "sent"}
    assert _receipt(tmp_path, receipt)["answer"] == "again"
    assert journal.repeat_of(_turn("four"), _call("d", "email_send"), {**_EMAIL, "to": "zed@example.org"}) is None


async def test_r7_2b_control_with_no_answer_the_chat_stays_refused(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    card = journal.repeat_of(_turn("two"), _call("b", "email_send"), _EMAIL)
    assert card is not None
    assert journal.unanswered_unknown("t", space="") == ["email_send"]


# ── R7-2: the move / fork refusal's settle card ────────────────────────────


async def _shared_cut(monkeypatch, tmp_path) -> Mock:
    """Spaces enforced; the asker's send in a shared chat is cut (unknown)."""
    from kazma_core.spaces import scope

    from tests.test_outside_actions_run_once import _people

    _people(monkeypatch, "shared")
    monkeypatch.setattr(scope, "_enforced", True)
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}]))
    with scope.bind_scope("shared", "asker"):
        await _cut(executor, _turn("one", space="shared"), "a", _EMAIL)
    _restart(monkeypatch)
    return executor


def _settle(who: str, receipts: Any, answer: str = "skip") -> journal.CardAnswer:
    from kazma_core.spaces import scope

    with scope.bind_scope("shared", who):
        return journal.settle_unknown("t", space="shared", receipts=receipts, answer=answer, by=who)


async def test_r7_2_another_writer_s_unknown_outcome_is_settled_by_the_space_s_owner(plan, monkeypatch, tmp_path):
    """The asker's send in a shared chat is cut. The chat may not be moved or
    forked; the refusal said "ask for it again and answer its card" -- but
    nobody else is shown that card (each writer is asked about their own
    receipts), so only the asker could ever clear it. The settle card is
    bound to exactly those receipts and answered by the one rule of a repeat
    card: the asker or the space's owner, never another member."""
    from kazma_core.spaces import scope

    executor = await _shared_cut(monkeypatch, tmp_path)
    with scope.bind_scope("shared", "owner"):
        card = journal.settle_card("t", space="shared", by="owner")
    [item] = card["items"]
    assert (item["tool"], item["may_answer"], card["answers"]) == ("email_send", True, ["went_out", "skip"])
    assert set(item) == {"receipt", "tool", "when", "at", "may_answer", "answered_by_names"}  # no words
    with scope.bind_scope("shared", "member"):
        assert journal.settle_card("t", space="shared", by="member")["items"][0]["may_answer"] is False
    refused = _settle("member", [item["receipt"]])
    assert not refused and refused.why == "not_yours"
    assert journal.unanswered_unknown("t", space="shared") == ["email_send"]
    assert _settle("owner", [item["receipt"]], "went_out")
    assert journal.unanswered_unknown("t", space="shared") == []
    assert executor.execute.await_count == 1  # settling ran nothing


async def test_r7_2_once_the_writer_left_the_owner_still_settles_it(plan, monkeypatch, tmp_path):
    from kazma_core.spaces import identity

    await _shared_cut(monkeypatch, tmp_path)
    [item] = journal.settle_card("t", space="shared", by="owner")["items"]
    monkeypatch.setattr(identity, "_acts_in", lambda reg, who, where: who in ("owner", "member"))  # asker left
    assert not _settle("asker", [item["receipt"]]) and not _settle("member", [item["receipt"]])
    assert _settle("owner", [item["receipt"]])
    assert journal.unanswered_unknown("t", space="shared") == []


async def test_r7_2_the_card_binds_exactly_the_receipts_it_showed(plan, monkeypatch, tmp_path):
    """A receipt that came after the card, and one of another thread, are
    not settled by its answer."""
    from kazma_core.spaces import scope

    executor = await _shared_cut(monkeypatch, tmp_path)
    [item] = journal.settle_card("t", space="shared", by="asker")["items"]
    executor.execute.side_effect = [TimeoutError(), TimeoutError()]
    with scope.bind_scope("shared", "asker"):
        late = _turn("late", space="shared")
        card = journal.repeat_of(late, _call("z", "x_post"), {"text": "hi"})
        assert card is None  # another tool: not asked
        await _cut(executor, late, "z", {"text": "hi"}, name="x_post")
    assert _settle("asker", [item["receipt"], "not-a-receipt"])
    assert journal.unanswered_unknown("t", space="shared") == ["x_post"]


async def test_r7_2_control_the_asker_settles_their_own_and_with_spaces_off_anyone_does(plan, monkeypatch):
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError()]))
    await _cut(executor, _turn("one"), "a", _EMAIL)
    [item] = journal.settle_card("t", space="", by="")["items"]
    assert item["may_answer"] is True and item["answered_by_names"] == []
    assert not journal.settle_unknown("t", space="", receipts=[item["receipt"]], answer="again", by="")
    assert journal.settle_unknown("t", space="", receipts=[item["receipt"]], answer="skip", by="")
    assert journal.unanswered_unknown("t", space="") == []
    gone = journal.settle_unknown("t", space="", receipts=[item["receipt"]], answer="skip", by="")
    assert not gone and gone.why == journal.ANSWER_GONE


# ── L1: a forget that lands after Continue's own check ─────────────────────


@pytest.mark.parametrize("forget", [True, False], ids=["forgotten-after-the-check", "control-not-forgotten"])
async def test_l1_a_forget_after_continue_s_check_never_lets_the_replay_send_again(cut_turn, monkeypatch, forget):
    """Continue checked the forget journal, found nothing, and started the
    turn; the person forgot the chat before the replay reached the tool --
    its receipts gone, the done send to Bob went a second time. Each call the
    continued turn admits asks again, under the receipts' write lock (the
    lock the forget takes them under). Control: not forgotten, the replay is
    answered by its receipts and a new send of the turn runs."""
    from kazma_ui import turn_resume

    world = cut_turn
    turn = await world.setup()
    replay = turn_resume._continuer

    async def forgotten_meanwhile(**kwargs: Any) -> None:
        if forget:
            _forget_the_chat()
        await replay(**kwargs)
        fresh = {**_turn("one"), "tool_calls_pending": world.pending}
        world.new = await _run(world.executor, fresh, "c", {**_EMAIL, "to": "zed@example.org"}, "email_send")

    monkeypatch.setattr(turn_resume, "_continuer", forgotten_meanwhile)
    started, _words = await turn_resume.continue_turn(world.graph, turn)
    assert started
    await _turn_ended()
    if forget:
        assert world.executor.execute.await_count == 2, "the cut step's done send to Bob went again"
        assert world.new == "HELD"
    else:
        assert world.executor.execute.await_count == 3 and world.new == {"content": "sent"}


async def test_l1_a_forget_journal_that_cannot_be_read_withholds_the_continued_turn_s_send(cut_turn, monkeypatch):
    from kazma_core.memory import forget_journal
    from kazma_ui import turn_resume

    world = cut_turn
    turn = await world.setup()
    replay = turn_resume._continuer

    async def unread_meanwhile(**kwargs: Any) -> None:
        journal.forget_thread_receipts("t")  # a forget's receipts went, and its journal cannot be read now
        monkeypatch.setattr(forget_journal, "forgotten_since", Mock(side_effect=sqlite3.OperationalError("locked")))
        await replay(**kwargs)

    monkeypatch.setattr(turn_resume, "_continuer", unread_meanwhile)
    assert (await turn_resume.continue_turn(world.graph, turn))[0]
    await _turn_ended()
    assert world.executor.execute.await_count == 2


@pytest.mark.parametrize("forgotten", [True, False], ids=["forgotten", "control-not-forgotten"])
async def test_l1_a_runtime_task_of_a_forgotten_chat_is_closed_never_parked_or_asked(start_pass, monkeypatch,
                                                                                    forgotten):
    """The runtime-task path parked a cut send of a chat forgotten since the
    task started, asked about it in the chat, and offered Continue. It is
    closed now, as the legacy pass and Continue close a cut turn."""
    import asyncio

    from kazma_core.agent import task_parking
    from kazma_ui import reply_sink, turn_abort, turn_resume

    abandoned = AsyncMock()
    monkeypatch.setattr(turn_abort, "mark_turn_abandoned", abandoned)
    monkeypatch.setattr(reply_sink, "close_reply_turn", Mock())
    asked = AsyncMock()
    monkeypatch.setattr(task_parking, "notify_origin", asked)
    gate, started = asyncio.Event(), asyncio.Event()

    async def cut(*args: Any) -> None:
        started.set()
        await gate.wait()

    call = asyncio.ensure_future(journal.execute_effect(Mock(execute=cut), _turn("one"), _call("a", "email_send"),
                                                        _EMAIL))
    await started.wait()
    if forgotten:
        _forget_the_chat()
    now = await start_pass.run()
    call.cancel()
    with pytest.raises((asyncio.CancelledError, journal.EffectUncertain)):
        await call
    if forgotten:
        assert now.task_state == "running" and not now.waiting_on, now.waiting_on
        assert abandoned.await_count == 1 and "t" not in turn_resume.cut_turns() and asked.await_count == 0
    else:
        assert now.task_state == "waiting" and now.waiting_on["kind"] == "effect_uncertain"
        assert abandoned.await_count == 0 and "t" in turn_resume.cut_turns()
    turn_resume._left.pop("t", None)


@pytest.mark.parametrize(("said", "lang"), [("Email Bob the invoice", "en"), ("أرسل الفاتورة لبوب", "ar"),
                                            ("", "both")])
async def test_l1_continue_s_forget_words_are_the_catalog_s_in_the_turn_s_language(cut_turn, monkeypatch, said,
                                                                                  lang):
    from kazma_ui import turn_resume
    from kazma_ui.i18n import t

    world = cut_turn
    turn = await world.setup()
    turn.user_text = said
    _forget_the_chat()
    started, words = await turn_resume.continue_turn(world.graph, turn)
    en, ar = t("task.cut_turn_forgotten", "en"), t("task.cut_turn_forgotten", "ar")
    assert not started and en != ar
    assert words == {"en": en, "ar": ar, "both": f"{ar}\n{en}"}[lang]
