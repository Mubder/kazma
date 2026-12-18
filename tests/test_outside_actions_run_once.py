"""An action outside Kazma never runs again on Kazma's guess (the run-2, run-3
and run-4 reviews).

When a call that reaches outside might repeat something earlier -- the same
tool to the same destination (``side_effects.DESTINATIONS``; for a tool that
names none, the same task or turn), a receipt the state the model works from
does not hold -- Kazma never decides. It asks the person on one card, always
shown (approvals on or off, YOLO or not), bound to the exact earlier
receipts, and only that card's answer, from the person whose task it is (or
the space's owner), counts.

* An unknown outcome: "Send it again" (runs once), "It went out", "Skip".
  Nothing the person writes in the chat -- "retry", "كرر", "done", "تم" --
  is read as an answer.
* Done: "Already done at <time>; do this one too?" -- yes or no. The card
  holds the time, the tool and the destination, never what the call returned.
* Where no card can pause the graph, the call is held: unrun and unsettled.
* A scheduled retry of the same occurrence is held with no one to ask, by
  tool and destination: a reworded retry is held too.
* Controls: a new destination runs; local writes and commands run again; two
  sends the model made in one turn with the first's result in front of it both
  run, whatever the provider's call ids and however long the turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kazma_core.agent import effect_journal as journal
from kazma_core.agent import task_ledger as tl


def hold_the_step(monkeypatch) -> None:
    """Every call made here from a turn's state (one with a ``turn_uid``)
    runs with its step's calls held in that state (``tool_calls_pending``),
    as ``tool_worker_node`` passes it to the receipts -- the review-6 finding
    H1 hid while these states held none: the running call's own identity
    counted as "covered" there. A swarm worker's state (no ``turn_uid``) is
    left as ``swarm.worker`` passes it."""

    def holding(fn: Any, at: int) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            state, tc = args[at], args[at + 1]
            if isinstance(state, dict) and state.get("turn_uid") and isinstance(tc, dict) and tc.get("id"):
                held = state.setdefault("tool_calls_pending", [])
                if not any(isinstance(c, dict) and c.get("id") == tc.get("id") for c in held):
                    held.append(dict(tc))
            return fn(*args, **kwargs)

        return call

    monkeypatch.setattr(journal, "execute_effect", holding(journal.execute_effect, 1))
    monkeypatch.setattr(journal, "repeat_of", holding(journal.repeat_of, 0))
    monkeypatch.setattr(journal, "record_card_answer", holding(journal.record_card_answer, 0))


@pytest.fixture(autouse=True)
def _steps_hold_their_calls(monkeypatch):
    hold_the_step(monkeypatch)


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """An isolated data folder and plan store; returns a saver of the plan."""
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    store = tl.TaskLedgerStore(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(tl, "get_ledger_store", lambda: store)

    def save(*steps: tl.LedgerStep) -> tl.TaskLedgerStore:
        assert store.save(tl.TaskLedger(thread_id="t", task_id="plan", task_state="running", steps=list(steps)))
        return store

    return save


def _step(title: str, kind: str, sid: str = "s1", status: str = "running") -> tl.LedgerStep:
    return tl.LedgerStep(title, id=sid, kind=kind, status=status)


def _turn(uid: str, iteration: int = 1, *, said: str = "", live: bool = True, occurrence: str = "",
          seen: dict[str, Any] | None = None) -> dict[str, Any]:
    """A turn's state: its start, what the person said, its plan, and (*seen*)
    the outside calls whose results the checkpoint it resumed from holds."""
    state: dict[str, Any] = {"thread_id": "t", "created_at": uid, "turn_uid": uid, "iteration": iteration}
    if said:
        state["messages"] = [{"role": "user", "content": said}]
    if live:
        state["turn_tasks"] = {"turn": uid, "live": ["plan"]}
    if occurrence:
        state["scheduled_occurrence"] = occurrence
    if seen is not None:
        state[journal.SEEN_KEY] = json.loads(json.dumps(seen))  # as a checkpoint carries it
    return state


def _call(cid: str, name: str) -> dict[str, Any]:
    return {"id": cid, "name": name}


def _restart(monkeypatch) -> None:
    monkeypatch.setattr(journal, "_PROCESS", "the-next-process")


async def _send(executor: Any, state: dict[str, Any], cid: str, args: dict[str, Any], name: str = "email_send"):
    return await journal.execute_effect(executor, state, _call(cid, name), args)


def _answer(state: dict[str, Any], cid: str, args: dict[str, Any], answer: str, name: str = "email_send",
            *, by: str = "") -> journal.Repeat:
    """The person answers the card the tool worker shows for call *cid*, on
    the receipts it named (graph_tool_worker._keep_repeat_answer)."""
    card = journal.repeat_of(state, _call(cid, name), args)
    assert card is not None, "the call should have asked"
    assert journal.record_card_answer(state, _call(cid, name), card.receipts, answer, by=by)
    return card


_EMAIL = {"to": "x@example.org", "subject": "report", "body": "attached"}


def _plant(tmp_path: Any, effect_id: str, state: dict[str, Any], args: dict[str, Any], *,
           result: dict[str, Any] | None = None, tool: str = "email_send") -> None:
    """Another process's outside call of *tool* in *state*'s turn, as its
    receipt holds it: started (its outcome unknown), or done with *result*."""
    fence = journal._fence_of(state, tool, args, outside=True)
    with contextlib.closing(journal._EffectJournal(tmp_path / "tool_effects.db")._connect()) as conn, conn:
        conn.execute(
            "INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, result_json, started_at, "
            "completed_at, turn_at, process, destination, turn_uid, task, step, reach) VALUES (?, 'h', 't', ?, ?, ?, "
            "?, ?, ?, 'another-process', ?, ?, ?, ?, 'outside')",
            (effect_id, tool, "completed" if result is not None else "started",
             json.dumps(result) if result is not None else None, time.time(),
             time.time() if result is not None else None, fence.turn_at, fence.destination, fence.turn_uid,
             fence.task, fence.step))
_EMAIL_A = {"to": "ali@example.org", "subject": "Agenda", "body": "Here is the agenda for Sunday."}
_EMAIL_B = {"to": "sara@example.org", "subject": "Invoice", "body": "Your invoice is attached."}


# ── 1. an unknown outcome: only its card's answer lets it run ───────────────


@pytest.fixture
async def unknown(plan, monkeypatch):
    """An email whose send timed out in turn one; the process restarted."""
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}, {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    _restart(monkeypatch)
    return executor


@pytest.mark.parametrize("said", [
    "retry", "try again", "rerun", "run again", "كرر", "أعد", "إعادة", "done", "تم", "ignore", "skip",
    "Continue.", "نعم", "what's the status?", "Email x the report", "",
])
async def test_an_unknown_outcome_never_runs_again_whatever_the_person_writes(unknown, said):
    """The run-4 review: any turn's "retry" / "كرر" answered every open
    question, and "done" / "تم" settled an unsent email. Nothing written in
    the chat is read as an answer now; the card asks, bound to the receipt."""
    assert not hasattr(journal, "record_unknown_answer")
    for state, cid in ((_turn("two", said=said), "b"), (_turn("three", said="continue"), "c"), (_turn("one", 5), "d")):
        with pytest.raises(journal.EffectUncertain) as held:
            await _send(unknown, state, cid, _EMAIL)
        assert held.value.kind == "replay" and held.value.tool == "email_send"
    assert unknown.execute.await_count == 1
    card = journal.repeat_of(_turn("four", said=said), _call("e", "email_send"), _EMAIL)
    assert card is not None and card.kind == "unknown" and len(card.receipts) == 1
    assert card.answers == ("again", "went_out", "skip") and card.destination == "x@example.org"


async def test_send_it_again_runs_the_call_it_was_said_for_once(unknown):
    state = _turn("two", said="continue")
    _answer(state, "b", _EMAIL, "again")
    with pytest.raises(journal.EffectUncertain):  # another call of the turn was not on that card
        await _send(unknown, _turn("two", 2, said="continue"), "c", _EMAIL)
    assert await _send(unknown, state, "b", _EMAIL) == {"content": "sent"}
    assert unknown.execute.await_count == 2
    # It ran: the next one is asked as already done, and is not run unasked.
    later = _turn("three", said="continue")
    card = journal.repeat_of(later, _call("d", "email_send"), _EMAIL)
    assert card is not None and card.kind == "done"
    held = await _send(unknown, later, "d", _EMAIL)
    assert held["not_run"] and unknown.execute.await_count == 2


@pytest.mark.parametrize("answer", ["went_out", "skip"])
async def test_it_went_out_or_skip_runs_nothing(unknown, answer):
    state = _turn("two", said="continue")
    _answer(state, "b", _EMAIL, answer)
    out = await _send(unknown, state, "b", _EMAIL)
    assert out["not_run"] and out["answer"] == answer and unknown.execute.await_count == 1
    # "It went out" makes it done; "Skip" answered one call: the next is asked again.
    later = journal.repeat_of(_turn("three"), _call("c", "email_send"), _EMAIL)
    assert later is not None and later.kind == ("done" if answer == "went_out" else "unknown")


async def test_an_answer_binds_only_the_receipts_its_card_named(plan, monkeypatch, tmp_path):
    """The run-4 review: one "retry" to Sara's question released Ali's send
    too. An answer covers the receipts its card named, and no other: an
    unknown outcome that came after the card still asks."""
    plan(_step("Email Ali and Sara", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "sent"}, {"content": "sent"}]))
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("one", said="Email Ali the agenda"), "a", _EMAIL_A)
    _restart(monkeypatch)
    state = _turn("three", said="Now email Sara the invoice")
    card = journal.repeat_of(state, _call("c", "email_send"), _EMAIL_B)
    assert card is not None and card.kind == "unknown" and len(card.receipts) == 1
    assert card.destination == ""  # Ali's send went elsewhere: the card names no place it does not know
    # Meanwhile another send's outcome became unknown: the card did not name it.
    _plant(tmp_path, "late", _turn("two"), _EMAIL_B)
    assert journal.record_card_answer(state, _call("c", "email_send"), card.receipts, "again")
    with pytest.raises(journal.EffectUncertain):  # the late one was never answered
        await _send(executor, state, "c", _EMAIL_B)
    assert executor.execute.await_count == 1
    again = journal.repeat_of(state, _call("c", "email_send"), _EMAIL_B)
    assert again is not None and again.receipts == ("late",)
    assert journal.record_card_answer(state, _call("c", "email_send"), again.receipts, "again")
    assert await _send(executor, state, "c", _EMAIL_B) == {"content": "sent"}
    assert executor.execute.await_count == 2


async def test_a_receipt_that_came_after_the_card_asks_again(plan, tmp_path):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    state = _turn("three", said="send it again")
    _answer(state, "c", _EMAIL, "again")
    # Meanwhile the same email went in another turn: the card did not name it.
    _plant(tmp_path, "late", _turn("two"), _EMAIL, result={"content": "sent"})
    held = await _send(executor, state, "c", _EMAIL)
    assert held["not_run"] and held["refused"] and executor.execute.await_count == 1


async def test_an_unknown_outcome_from_before_this_build_asks_with_the_card(plan, tmp_path):
    """The run-4 review: a send cut by the deploy left main's receipt (its own
    request hash, no turn or process); the same send ran again unasked."""
    from kazma_core.workspace.binding import resolve_active_root

    plan(_step("Email the report", "external"))
    main_hash = hashlib.sha256(json.dumps({"arguments": _EMAIL, "workspace": str(resolve_active_root())},
                                          sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    store = journal._EffectJournal(tmp_path / "tool_effects.db")
    with contextlib.closing(store._connect()) as conn, conn:
        conn.execute("INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, started_at, "
                     "turn_id, space) VALUES ('old', ?, 't', 'email_send', 'started', ?, '', '')",
                     (main_hash, time.time() - 60))
        conn.execute("INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, result_json, "
                     "started_at, completed_at, turn_id, space) VALUES ('old-done', 'h', 't', 'send_message', "
                     "'completed', '{\"content\": \"ok\"}', ?, ?, '', '')", (time.time() - 60, time.time() - 59))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("after-deploy", said="continue"), "a", _EMAIL)
    card = journal.repeat_of(_turn("after-deploy", said="continue"), _call("a", "email_send"), _EMAIL)
    assert card is not None and card.kind == "unknown" and card.receipts == ("old",)
    # Control: a done receipt from before asks nothing.
    await _send(executor, _turn("after-deploy"), "b", {"target_id": "telegram:1", "text": "hi"}, "send_message")
    assert executor.execute.await_count == 1


def _people(monkeypatch, space: str) -> None:
    """An identity store: *space* shared, ``owner`` its owner, ``asker`` and
    ``member`` its members, ``approver`` set to approve for the asker."""
    from kazma_core.spaces import approvals, identity

    registry = {
        "accounts": {"owner": {"name": "Owner", "role": "admin"}, "asker": {"name": "Asker", "role": "user"},
                     "member": {"name": "Member", "role": "user"}, "approver": {"name": "Approver", "role": "user"}},
        "memberships": [{"space": space, "account": "owner", "role": "owner"},
                        {"space": space, "account": "asker", "role": "member"},
                        {"space": space, "account": "member", "role": "member"}],
        "policies": {"asker": {"approvers": ["approver"]}},
        "spaces": {space: {"kind": "shared"}},
    }
    monkeypatch.setattr(identity, "read_registry", lambda: registry)
    monkeypatch.setattr(identity, "_acts_in", lambda reg, who, where: who in ("owner", "asker", "member"))
    monkeypatch.setattr(identity, "_enabled_account", lambda reg, who: True)
    monkeypatch.setattr(approvals, "spaces_enforced", lambda: True)


async def test_only_the_person_whose_task_it_is_or_the_owner_answers(unknown, monkeypatch):
    """Who answers is the one rule of a repeat card (``spaces.approvals``,
    own=True): the person whose call it was or the space's owner -- never
    another member, an approver, or an answer that names nobody."""
    from kazma_core.spaces import scope

    home = scope.OWNER_SPACE_ID
    _people(monkeypatch, home)
    state = {**_turn("two", said="continue"), "tenant_id": home}
    with scope.bind_scope(home, "asker"):
        card = journal.repeat_of(state, _call("b", "email_send"), _EMAIL)

    def answered(by: str) -> journal.CardAnswer:
        with monkeypatch.context() as enforced, scope.bind_scope(home, "asker"):
            enforced.setattr(scope, "_enforced", True)
            return journal.record_card_answer(state, _call("b", "email_send"), card.receipts, "again", by=by)

    assert card is not None and card.kind == "unknown"
    refused = [answered(who) for who in ("member", "approver", "")]
    assert not any(refused) and {r.why for r in refused} == {"not_yours"}
    with pytest.raises(journal.EffectUncertain):  # another member's answer was not taken
        await _send(unknown, state, "b", _EMAIL)
    assert answered("owner") and answered("asker")
    assert await _send(unknown, state, "b", _EMAIL) == {"content": "sent"}


def test_the_card_goes_to_the_asker_and_the_owner_never_another_member(monkeypatch):
    from kazma_core.spaces import approvals, identity

    registry = {
        "accounts": {"owner": {"name": "Owner", "role": "admin"}, "asker": {"name": "Asker", "role": "user"},
                     "member": {"name": "Member", "role": "user"}, "approver": {"name": "Approver", "role": "user"}},
        "memberships": [{"space": "s", "account": "owner", "role": "owner"},
                        {"space": "s", "account": "asker", "role": "member"},
                        {"space": "s", "account": "member", "role": "member"}],
        "policies": {"asker": {"approvers": ["approver"]}},
        "spaces": {"s": {"kind": "shared"}},
    }
    monkeypatch.setattr(identity, "read_registry", lambda: registry)
    monkeypatch.setattr(identity, "_acts_in", lambda reg, who, space: who in ("owner", "asker", "member"))
    monkeypatch.setattr(identity, "_enabled_account", lambda reg, who: True)
    monkeypatch.setattr(approvals, "spaces_enforced", lambda: True)
    for who, refused in (("asker", None), ("owner", None), ("member", "not_yours"), ("approver", "not_yours")):
        assert approvals.answer_refusal("s", "asker", ["email_send"], caller=who, own=True) == refused, who
    # Control: the same card without the repeat goes to the asker's approvers.
    assert approvals.answer_refusal("s", "asker", ["email_send"], caller="approver") is None


# ── 2. done: asked, never resent and never skipped unasked ──────────────────


@pytest.mark.parametrize("said", [
    "continue", "Continue.", "continue!", "Please continue", "go on", "carry on", "keep going please",
    "yes please", "sure", "ok, continue", "Continue where you left off, please.",
    "كمل", "كمل.", "اكمل", "كملي", "يلا كمل", "واصل", "استمر.", "نعم", "تمام", "كمل الشغل",
    "Also translate the report into Arabic", "use a formal tone from now on", "what's the status?", "وين وصلت؟",
    "Email x the report", "send it again", "again", "rerun", "re-run", "try again", "كرر", "أعد", "do it",
    "same", "yes", "أرسلها مرة ثانية",
])
async def test_a_done_send_never_runs_again_unasked(plan, said):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent id=SECRET-RESULT"}))
    await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    state = _turn("two", said=said)
    held = await _send(executor, state, "b", _EMAIL)
    assert executor.execute.await_count == 1
    assert held["not_run"] and held["refused"] and "SECRET-RESULT" not in held["content"]
    card = journal.repeat_of(state, _call("b", "email_send"), _EMAIL)
    assert card is not None and card.kind == "done" and card.when and card.destination == "x@example.org"
    assert "SECRET" not in json.dumps(card.note()) and card.note()["code"] == "already_done"


@pytest.mark.parametrize("said", ["send it again", "كرر", "أرسلها مرة ثانية", "yes"])
async def test_asked_again_in_their_own_words_the_card_s_yes_runs_it_once(plan, said):
    """The run-3 review's other side: the person's own repeat is not held for
    good -- the card asks and its yes runs it, once."""
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one", said="Email x the report"), "a", _EMAIL)
    state = _turn("two", said=said)
    _answer(state, "b", _EMAIL, "again")
    assert await _send(executor, state, "b", _EMAIL) == {"content": "sent"}
    held = await _send(executor, _turn("three", said=said), "c", _EMAIL)
    assert held["not_run"] and executor.execute.await_count == 2


async def test_no_on_the_card_runs_nothing(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    state = _turn("two", said="send it again")
    _answer(state, "b", _EMAIL, "no")
    out = await _send(executor, state, "b", _EMAIL)
    assert out["not_run"] and out["answer"] == "no" and "said no" in out["content"]
    assert executor.execute.await_count == 1


_SAME_PLACE = [
    ("email_send", _EMAIL, {**_EMAIL, "body": "attached\n"}, False),
    ("email_send", _EMAIL, {"to": "X@Example.org", "subject": " report ", "body": "attached"}, False),
    ("email_send", _EMAIL, {"to": ["x@example.org"], "subject": "report", "body": "attached"}, False),
    ("email_send", _EMAIL, {"to": "Mr X <x@example.org>", "subject": "report", "body": "attached"}, False),
    ("email_send", _EMAIL, {**_EMAIL, "cc": "", "bcc": []}, False),
    ("email_send", _EMAIL_A, {**_EMAIL_A, "body": "Here's the agenda for Sunday."}, False),
    ("email_send", {"to": "ali@example.org", "body": "مرحباً يا علي، هذا جدول الأعمال."},
     {"to": "ali@example.org", "body": "مرحبا يا علي، هذا جدول الأعمال."}, False),
    ("email_send", _EMAIL, {**_EMAIL, "body": "Attached is the report."}, True),
    ("email_send", _EMAIL_A, {"to": "ali@example.org", "subject": "Minutes", "body": "The minutes."}, True),
    ("x_post", {"text": "We launch today!"}, {"text": "We're launching today!"}, True),
    ("create_event", {"summary": "Review", "start": "2027-01-03T10:00", "attendees": ["ali@example.org"]},
     {"summary": "Design review", "start": "2027-01-03T10:00", "attendees": ["ALI@example.org"]}, False),
]


@pytest.mark.parametrize(("name", "first", "second", "same_turn"), _SAME_PLACE)
async def test_the_same_place_again_is_asked_however_it_is_written(plan, monkeypatch, name, first, second,
                                                                   same_turn):
    """The run-3 and run-4 reviews: a body written again after a restart (in
    the turn, or after "continue"), a post with no destination, an event's
    guests -- each went out twice, or a different email to the same person
    was answered "already done". Now each is asked, never decided."""
    plan(_step("Do it", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "done"}))
    await _send(executor, _turn("one", 1), "a", first, name)
    _restart(monkeypatch)
    state = _turn("one", 2) if same_turn else _turn("two", said="continue")
    held = await _send(executor, state, "b", second, name)
    assert executor.execute.await_count == 1 and held["not_run"] and held["refused"]
    assert journal.repeat_of(state, _call("b", name), second) is not None
    _answer(state, "b", second, "again", name)
    await _send(executor, state, "b", second, name)
    assert executor.execute.await_count == 2


async def test_a_post_with_no_destination_asks_in_the_same_plan_task_too(plan):
    plan(_step("Publish it", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "done"}))
    await _send(executor, _turn("one"), "a", {"text": "We launch today!"}, "x_post")
    held = await _send(executor, _turn("two", said="continue"), "b", {"text": "Launch day!"}, "x_post")
    assert held["not_run"] and executor.execute.await_count == 1
    # Control: with no plan, another turn's post is a post of its own.
    await _send(executor, _turn("three", live=False), "c", {"text": "And a new one"}, "x_post")
    assert executor.execute.await_count == 2


async def test_another_open_folder_is_the_same_send(plan, monkeypatch):
    from kazma_core.workspace import binding

    plan(_step("Email the report", "external"))
    roots = iter(["C:/ws/a", "C:/ws/b"])
    monkeypatch.setattr(binding, "resolve_active_root", lambda: next(roots))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    held = await _send(executor, _turn("two"), "b", _EMAIL)
    assert held["not_run"] and executor.execute.await_count == 1


async def test_an_older_receipts_file_asks_too(plan, tmp_path):
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        conn.executescript(
            "CREATE TABLE tool_effects (effect_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, thread_id TEXT NOT"
            " NULL, tool TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('started','completed')), result_json"
            " TEXT, started_at REAL NOT NULL, completed_at REAL, turn_id TEXT NOT NULL DEFAULT '', space TEXT NOT"
            " NULL DEFAULT '');")
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    held = await _send(executor, _turn("two", said="continue"), "b", _EMAIL)
    assert held["not_run"] and executor.execute.await_count == 1


# Controls: what runs with no card.


async def test_control_a_new_destination_runs(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    await _send(executor, _turn("two", said="Now email y the report"), "b", {**_EMAIL, "to": "y@example.org"})
    assert executor.execute.await_count == 2


async def test_control_another_space_s_receipt_asks_nothing(plan):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    await _send(executor, {**_turn("one"), "tenant_id": "space-a"}, "a", _EMAIL)
    await _send(executor, {**_turn("two", said="continue"), "tenant_id": "space-b"}, "b", _EMAIL)
    assert executor.execute.await_count == 2


async def test_control_two_sends_the_model_made_in_one_turn_both_run(plan, monkeypatch):
    """Asked for twice, sent twice -- the second made with the first's result
    in front of the model, a restart between them included."""
    plan(_step("Send the reminder twice", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    wake = {"target_id": "telegram:1", "text": "Wake up"}
    first = _turn("one", 1, said="send 'Wake up' to me twice")
    await _send(executor, first, "a", wake, "send_message")
    _restart(monkeypatch)
    await _send(executor, _turn("one", 2, seen=first[journal.SEEN_KEY]), "b", wake, "send_message")
    assert executor.execute.await_count == 2


async def test_control_reused_call_ids_never_hide_a_send_the_model_saw(plan):
    """The run-4 review: a reply streamed with no ids got "call_0" every
    iteration, and a later read under that id took the send's place in what
    the model "saw". What the state holds is kept by receipt now."""
    plan(_step("Send Ali both", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    first = _turn("one", 1, said="send ali the agenda, read the doc, then send him the minutes")
    await _send(executor, first, "call_0", _EMAIL_A)
    third = _turn("one", 3, seen=first[journal.SEEN_KEY])
    third["tool_results"] = {"call_0": {"tool_call_id": "call_0", "name": "read_url", "iteration": 2}}
    await _send(executor, third, "call_0", {"to": "ali@example.org", "subject": "Minutes", "body": "The minutes."})
    assert executor.execute.await_count == 2


async def test_control_a_long_turn_keeps_seeing_its_first_send(plan):
    """The run-4 review: tool_results keeps the newest 200; past them the
    turn's own first send read as an earlier one."""
    plan(_step("Research and keep Ali posted", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "sent"}))
    first = _turn("one", 1)
    await _send(executor, first, "e1", _EMAIL_A)
    late = _turn("one", 60, seen=first[journal.SEEN_KEY])
    late["tool_results"] = {f"r{i}": {"tool_call_id": f"r{i}", "name": "web_search", "iteration": 2 + i // 5}
                            for i in range(200)}
    await _send(executor, late, "e2", {"to": "ali@example.org", "subject": "Done", "body": "Finished."})
    assert executor.execute.await_count == 2


async def test_control_a_swarm_worker_s_messages_are_its_own(plan):
    """The run-4 review: a worker's second, different message to the same chat
    was answered "not run again"; its state holds what it sent now."""
    effect_state: dict[str, Any] = {"thread_id": "swarm-w-1", "tenant_id": "default", "created_at": "swarm-w-1",
                                    "iteration": 1}
    executor = Mock(execute=AsyncMock(return_value={"content": "delivered"}))
    await _send(executor, effect_state, "c1", {"target_id": "telegram:42", "text": "Part 1"}, "send_message")
    effect_state["iteration"] = 2
    out = await _send(executor, effect_state, "c2", {"target_id": "telegram:42", "text": "Part 2"}, "send_message")
    assert out == {"content": "delivered"} and executor.execute.await_count == 2


@pytest.mark.parametrize(("name", "a", "b"), [
    ("git_checkout", {"branch": "main"}, {"branch": "feature"}),
    ("vault_store", {"name": "k", "value": "A"}, {"name": "k", "value": "B"}),
])
async def test_control_a_local_action_a_then_b_then_a_is_done_again(plan, name, a, b):
    plan(_step("Switch branches", "write"))
    now: dict[str, Any] = {}

    async def act(_name, args):
        now["value"] = args
        return {"content": f"done {args}"}

    executor = Mock(execute=act)
    await journal.execute_effect(executor, _turn("one", 1), _call("a", name), a)
    await journal.execute_effect(executor, _turn("one", 2), _call("b", name), b)
    await journal.execute_effect(executor, _turn("two", said="continue"), _call("c", name), a)
    assert now["value"] == a


async def test_control_files_tests_and_an_undeclared_plugin_run_again(plan, monkeypatch):
    plan(_step("Make the tests pass", "write"))
    outputs = iter(["1 failed", "all passed", "x", "y", "z", "w"])
    executor = Mock(execute=AsyncMock(side_effect=lambda *a: {"content": next(outputs)}))
    await _send(executor, _turn("one"), "a", {"command": "pytest -q"}, "shell_exec")
    _restart(monkeypatch)
    fresh = await _send(executor, _turn("two", said="continue"), "b", {"command": "pytest -q"}, "shell_exec")
    assert fresh == {"content": "all passed"}
    await _send(executor, _turn("two", 2), "c", {"text": "hi"}, "some_plugin_publish")
    await _send(executor, _turn("three", said="continue"), "d", {"text": "hi"}, "some_plugin_publish")
    assert executor.execute.await_count == 4


async def test_control_a_known_failure_is_tried_again(plan, monkeypatch):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[{"content": "Error: refused", "is_error": True},
                                                   {"content": "sent"}]))
    await _send(executor, _turn("one"), "a", _EMAIL)
    _restart(monkeypatch)
    assert await _send(executor, _turn("two", said="continue"), "b", _EMAIL) == {"content": "sent"}


async def test_control_a_named_operation_is_never_held_by_another(plan, monkeypatch):
    dispatch = AsyncMock(return_value={"content": "pushed"})
    await journal.execute_operation("ide", "op-1", "git_push", {"remote": "origin"}, dispatch)
    _restart(monkeypatch)
    await journal.execute_operation("ide", "op-2", "git_push", {"remote": "origin"}, dispatch)
    assert dispatch.await_count == 2


@pytest.mark.parametrize(("kind", "later"), [("write", "two"), (None, "one")])
async def test_a_push_through_a_command_asks_in_its_plan_or_its_own_turn(plan, monkeypatch, kind, later):
    """A command that pushes, done: its plan's step continued in a later
    turn, or its own turn resumed after a restart (no plan), may replay it."""
    if kind:
        plan(_step("Commit and push the fix", kind))
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    push = {"command": "git push origin main"}
    await _send(executor, _turn("one", live=bool(kind)), "a", push, "shell_exec")
    _restart(monkeypatch)
    held = await _send(executor, _turn(later, 2, said="continue", live=bool(kind)), "b", push, "shell_exec")
    assert held["not_run"] and executor.execute.await_count == 1


async def test_control_a_push_in_a_new_turn_with_no_plan_runs(plan):
    executor = Mock(execute=AsyncMock(return_value={"content": "pushed"}))
    push = {"command": "git push origin main"}
    await _send(executor, _turn("one", live=False), "a", push, "shell_exec")
    await _send(executor, _turn("two", said="push it again", live=False), "b", push, "shell_exec")
    assert executor.execute.await_count == 2


async def test_a_post_command_of_an_external_step_asks(plan):
    plan(_step("Post the update to the status page", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "200 OK"}))
    post = {"command": "python post_status.py"}
    await _send(executor, _turn("one"), "a", post, "shell_exec")
    held = await _send(executor, _turn("two", said="continue"), "b", post, "shell_exec")
    assert held["not_run"] and executor.execute.await_count == 1


# ── 3. a scheduled retry: held with no one to ask ───────────────────────────


@pytest.mark.parametrize("restart", [False, True])
async def test_a_scheduled_retry_is_held_reworded_or_not_and_the_next_occurrence_sends(plan, monkeypatch, restart):
    """The run-4 review: the retry of an interrupted fire wrote the digest
    again in other words, and it went out twice."""
    due = "job-7@2027-01-04T07:00:00+00:00"
    executor = Mock(execute=AsyncMock(return_value={"content": "delivered"}))
    fire1 = {"thread_id": "cron-job-7", "created_at": "f1", "turn_uid": "f1", "iteration": 1,
             "scheduled_occurrence": due}
    await _send(executor, fire1, "a", {"target_id": "telegram:42", "text": "Good morning! 3 meetings today."},
                "send_message")
    if restart:
        _restart(monkeypatch)
    fire2 = {**fire1, "created_at": "f2", "turn_uid": "f2"}
    reworded = {"target_id": "telegram:42", "text": "Good morning! You have 3 meetings."}
    held = await _send(executor, fire2, "b", reworded, "send_message")
    assert executor.execute.await_count == 1 and held["scheduled"] and held["not_run"]
    assert journal.repeat_of(fire2, _call("b", "send_message"), reworded) is None  # no one to ask
    nxt = {**fire1, "created_at": "f3", "turn_uid": "f3", "scheduled_occurrence": "job-7@2027-01-05T07:00:00+00:00"}
    await _send(executor, nxt, "c", reworded, "send_message")
    assert executor.execute.await_count == 2


async def test_control_one_fire_s_two_messages_both_go(plan):
    fire = {"thread_id": "cron-job-8", "created_at": "f1", "turn_uid": "f1", "iteration": 1,
            "scheduled_occurrence": "job-8@2027-01-04T07:00:00+00:00"}
    executor = Mock(execute=AsyncMock(return_value={"content": "delivered"}))
    await _send(executor, fire, "a", {"target_id": "telegram:42", "text": "Part 1"}, "send_message")
    fire["iteration"] = 2
    await _send(executor, fire, "b", {"target_id": "telegram:42", "text": "Part 2"}, "send_message")
    assert executor.execute.await_count == 2


def test_fires_with_no_due_time_are_each_their_own_occurrence():
    from kazma_core.cron.scheduler import _fire_turn_state

    first = _fire_turn_state("j", system="s", prompt="p", created_at="2027-01-01T09:00:00")
    second = _fire_turn_state("j", system="s", prompt="p", created_at="2027-01-02T09:00:00")
    assert first["scheduled_occurrence"] != second["scheduled_occurrence"]


# ── 4. the card, through the real graph ─────────────────────────────────────


def _last(messages: list[Any]) -> tuple[str, str]:
    for m in reversed(messages or []):
        role = m.get("role") if isinstance(m, dict) else getattr(m, "type", "")
        content = m.get("content") if isinstance(m, dict) else getattr(m, "content", "")
        role = {"human": "user"}.get(str(role), str(role))
        if role in ("user", "tool"):
            return role, str(content or "")
    return "", ""


class _Model:
    """Posts when the person's newest words ask for it (*posts*: their text ->
    the calls); answers in text otherwise and after a tool's result."""

    def __init__(self, posts: dict[str, list[tuple[str, dict]]]):
        self.posts = posts
        self.calls = 0

    async def chat(self, *args: Any, **kwargs: Any):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        messages = kwargs.get("messages") or (args[0] if args else [])
        role, text = _last(messages)
        self.calls += 1
        calls = self.posts.get(text.strip()) if role == "user" else None
        if calls:
            return LLMResponse(content="", finish_reason="tool_calls", model="stub", usage={"total_tokens": 1},
                               cost_usd=0.0, tool_calls=[ToolCall(id=f"c{self.calls}-{i}", name=n, arguments=a)
                                                         for i, (n, a) in enumerate(calls)])
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


class _Script:
    """A model that runs the planned steps in order: a list of calls, or None
    for an answer."""

    def __init__(self, steps: list[list[tuple[str, dict]] | None]):
        self.steps = steps
        self.step = 0

    async def chat(self, *args: Any, **kwargs: Any):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        calls = self.steps[self.step] if self.step < len(self.steps) else None
        self.step += 1
        if calls:
            return LLMResponse(content="", finish_reason="tool_calls", model="stub", usage={"total_tokens": 1},
                               cost_usd=0.0, tool_calls=[ToolCall(id=f"s{self.step}-{i}", name=n, arguments=a)
                                                         for i, (n, a) in enumerate(calls)])
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


_POST = [("post_probe", {"to": "bob@example.org", "text": "hello"})]


@pytest.fixture
def card_world(tmp_path, monkeypatch):
    """A stub action that reaches outside, declared so (its destination is
    ``to``), never carded by its tier, and the gate on."""
    from kazma_core.config_store import get_config_store
    from kazma_core.safety import hitl, side_effects
    from kazma_core.safety.hitl_grants import clear_grants
    from kazma_core.safety.yolo import disable_yolo

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setitem(hitl.TOOL_TIERS, "post_probe", "write")
    monkeypatch.setitem(side_effects._PROF, "post_probe", (
        side_effects.EffectKind.OUTBOUND, side_effects.SemanticTier.HIGH, None, ()))
    monkeypatch.setitem(side_effects.DESTINATIONS, "post_probe", ("to",))
    store = get_config_store()
    store.set("safety.hitl_enabled", True, category="safety")
    ran: list[str] = []
    threads: list[str] = []
    hang = {"first": False}

    def graph(posts: dict[str, list[tuple[str, dict]]] | _Script, *, hitl_on: bool = True):
        from kazma_core.agent.graph_builder import build_supervisor_graph
        from kazma_core.agent.tool_registry import LocalToolRegistry
        from kazma_core.authority import create_authority
        from kazma_core.cost_breaker import create_cost_breaker
        from kazma_core.tracing import KazmaTracer
        from langgraph.checkpoint.memory import InMemorySaver

        async def post_probe(to: str = "", text: str = "") -> str:
            if hang["first"]:
                hang["first"] = False
                await asyncio.Event().wait()  # the send never answers: its outcome is unknown
            ran.append(to)
            return f"posted to {to}: PRIVATE-RESULT-WORDS id=77"

        registry = LocalToolRegistry(include_builtins=False)
        registry.register_function("post_probe", post_probe, description="Post a note")
        store.set("safety.hitl_enabled", hitl_on, category="safety")
        return build_supervisor_graph(
            llm=posts if isinstance(posts, _Script) else _Model(posts), system_prompt="base", tool_definitions=registry.get_tool_definitions(),
            tool_executor=registry, cost_breaker=create_cost_breaker(),
            authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
            checkpointer=InMemorySaver(), hitl_config=hitl.get_hitl_config({}),
        )

    def thread(name: str) -> str:
        threads.append(name)
        disable_yolo(name)
        clear_grants(name)
        return name

    def long_task(name: str) -> None:
        """*name* drives a long task whose running step posts to bob: each
        turn of the chat continues it (the supervisor marks it live)."""
        assert tl.get_ledger_store().save(tl.TaskLedger(
            thread_id=name, task_id="plan", task_state="running",
            steps=[_step("Post hello to bob", "external")]))

    yield SimpleNamespace(ran=ran, graph=graph, thread=thread, hang=hang, tmp=tmp_path, long_task=long_task)
    store.delete("safety.hitl_enabled")
    for name in threads:
        disable_yolo(name)
        clear_grants(name)


def _config(thread: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}


async def _say(graph, thread: str, text: str) -> Any:
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent.turn_identity import open_turn

    state = {**initial_supervisor_state(thread_id=thread, max_iterations=15),
             "messages": [{"role": "user", "content": text}]}
    open_turn(state)  # as task_driver.drive_turn names every turn
    await graph.ainvoke(state, _config(thread))
    return await graph.aget_state(_config(thread))


async def _card(graph, thread: str) -> dict[str, Any] | None:
    from kazma_core.safety.commitment.resume import pending_interrupt

    payload, _iid = await pending_interrupt(graph, _config(thread))
    return payload


async def _press(graph, thread: str, *, approved: bool, effect_answer: str = "", by: str = "") -> Any:
    """Answer the live card as a surface does (the approve route, a chat app):
    its answer and, for a repeat card, who pressed."""
    from kazma_core.safety.commitment.resume import build_resume_command, pending_interrupt

    payload, iid = await pending_interrupt(graph, _config(thread))
    extra = {"answered_by": by, **({"effect_answer": effect_answer} if effect_answer else {})}
    await graph.ainvoke(build_resume_command(payload, approved=approved, interrupt_id=iid, extra=extra),
                        _config(thread))
    return await graph.aget_state(_config(thread))


def _said_to_model(snap: Any) -> str:
    return " ".join(str(r.get("content") or "") for r in (snap.values.get("tool_results") or {}).values()
                    if isinstance(r, dict) and r.get("name") == "post_probe")


def _answers(world: Any) -> list[tuple[str, str]]:
    with sqlite3.connect(world.tmp / "data" / "tool_effects.db") as conn:
        return conn.execute("SELECT answer, answered_by FROM tool_effect_answers").fetchall()


@pytest.mark.parametrize(("text", "lang"), [("Post it again", "en"), ("Continue.", "en"), ("أرسلها مرة ثانية", "ar")])
@pytest.mark.parametrize("approved", [True, False])
def test_a_done_send_asked_again_raises_a_card_that_says_when_and_where(card_world, text, lang, approved):
    """In the long task's step that already posted to bob, a post to bob
    again may replay it: the card asks."""
    thread = card_world.thread(f"t-again-{approved}-{lang}-{len(text)}")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, text: _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    assert card_world.ran == ["bob@example.org"]  # its tier asks nothing: the first one runs
    asyncio.run(_say(graph, thread, text))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card_world.ran == ["bob@example.org"], "asked before it runs again"
    note = next(n for n in card.get("card_notes") or () if n.get("code") == "already_done")
    assert note["when"] and note["tool"] == "post_probe" and note["destination"] == "bob@example.org"
    assert "PRIVATE-RESULT-WORDS" not in json.dumps(card)  # never what the earlier call returned
    assert card["effect_card"]["kind"] == "done" and card["always_ask"] is True
    from kazma_core.safety.card_notes import note_lines

    line = note_lines([note], card.get("card_lang") or lang)[0]
    assert ("Do this one too?" in line) if lang == "en" else ("هل تنفّذ هذا أيضًا" in line)
    snap = asyncio.run(_press(graph, thread, approved=approved, effect_answer="again" if approved else "no"))
    if approved:
        assert card_world.ran == ["bob@example.org", "bob@example.org"]  # yes: once more
        assert _answers(card_world) == [("again", "")]
    else:
        assert card_world.ran == ["bob@example.org"]
        assert "Not run again" in _said_to_model(snap) and "said no" in _said_to_model(snap)


@pytest.mark.parametrize("gate", ["yolo", "approvals off"])
def test_the_card_is_shown_under_yolo_and_with_approvals_off(card_world, gate):
    """The run-4 review: with approvals off the person's own "Post it again"
    was answered "not run again" for good; no card could ask."""
    from kazma_core.safety.yolo import enable_yolo

    thread = card_world.thread(f"t-gate-{gate[:3]}")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, "Post it again": _POST}, hitl_on=gate == "yolo")
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    if gate == "yolo":
        enable_yolo(thread, actor="web:test", force=True)
    asyncio.run(_say(graph, thread, "Post it again"))
    assert asyncio.run(_card(graph, thread)) is not None and card_world.ran == ["bob@example.org"]
    asyncio.run(_press(graph, thread, approved=True, effect_answer="again"))
    assert card_world.ran == ["bob@example.org", "bob@example.org"]


@pytest.mark.parametrize("unrelated", ["كرر", "try again", "done", "تم"])
@pytest.mark.parametrize("answer", ["again", "went_out", "skip"])
def test_an_unknown_outcome_is_asked_on_its_card_and_nothing_else_answers_it(card_world, monkeypatch, unrelated,
                                                                            answer):
    """The run-4 review: after a post timed out, "كرر" or "try again" said
    about anything else released it on the next "continue"."""
    from kazma_core.agent import graph_tool_worker

    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    card_world.hang["first"] = True
    thread = card_world.thread(f"t-unknown-{answer}-{len(unrelated)}")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, unrelated))
    assert asyncio.run(_card(graph, thread)) is None and card_world.ran == []
    asyncio.run(_say(graph, thread, "continue"))
    card = asyncio.run(_card(graph, thread))
    assert card is not None and card_world.ran == [], "asked, never run by itself"
    assert card["effect_card"]["kind"] == "unknown" and card["effect_card"]["answers"] == ["again", "went_out",
                                                                                          "skip"]
    assert any(n.get("code") == "repeat_unknown" for n in card.get("card_notes") or ())
    snap = asyncio.run(_press(graph, thread, approved=answer == "again", effect_answer=answer))
    assert card_world.ran == (["bob@example.org"] if answer == "again" else [])
    if answer != "again":
        assert "Not run" in _said_to_model(snap)


def test_control_a_bare_deny_is_no_answer_and_the_card_asks_again(card_world, monkeypatch):
    from kazma_core.agent import graph_tool_worker

    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    card_world.hang["first"] = True
    thread = card_world.thread("t-bare-deny")
    graph = card_world.graph({"Post hello to bob": _POST, "continue": _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "continue"))
    asyncio.run(_press(graph, thread, approved=False))  # a deny no repeat card's surface sends
    assert _answers(card_world) == [] and card_world.ran == []
    asyncio.run(_say(graph, thread, "continue"))
    assert asyncio.run(_card(graph, thread))["effect_card"]["kind"] == "unknown"


def test_another_member_s_answer_is_not_taken(card_world, monkeypatch):
    thread = card_world.thread("t-member")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, "Post it again": _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "Post it again"))
    # Who may answer is the rule of test_only_the_person_whose_task_it_is_or_the_owner_answers.
    monkeypatch.setattr(journal, "_answer_refusal",
                        lambda space, person, tool, by: "" if by == "asker" else "not_yours")
    snap = asyncio.run(_press(graph, thread, approved=True, effect_answer="again", by="member"))
    assert card_world.ran == ["bob@example.org"] and _answers(card_world) == []
    from kazma_ui.i18n import t

    assert t("task.repeat_answer.not_yours", "en", tool="post_probe") in _said_to_model(snap)


def test_the_card_keeps_no_copy_of_what_a_forgotten_turn_returned(card_world, monkeypatch):
    """The run-4 review: the card carried 100 characters of the earlier
    result into the approval records (kept 90 days), which a forget of that
    turn left behind."""
    from kazma_core.safety import hitl_gates
    from kazma_ui import hitl_gate_bridge

    thread = card_world.thread("t-copy")
    card_world.long_task(thread)
    graph = card_world.graph({"Post hello to bob": _POST, "Post it again": _POST})
    snap1 = asyncio.run(_say(graph, thread, "Post hello to bob"))
    first_uid = str(snap1.values.get("turn_uid") or "")
    asyncio.run(_say(graph, thread, "Post it again"))
    card = asyncio.run(_card(graph, thread))
    monkeypatch.setattr(hitl_gate_bridge, "registry_on", lambda: True)
    asyncio.run(hitl_gate_bridge.gate_pending_from_payload({**card, "thread_id": thread}))
    assert journal.forget_turn_receipts([thread], first_uid) >= 1
    with sqlite3.connect(hitl_gates._db_path()) as conn:
        kept = [r[0] for r in conn.execute("SELECT payload_json FROM hitl_gates WHERE thread_id = ?", (thread,))]
    assert kept and not any("PRIVATE-RESULT-WORDS" in k for k in kept)


def test_control_two_posts_in_one_live_turn_run_without_a_card(card_world):
    thread = card_world.thread("t-twice")
    graph = card_world.graph(_Script([_POST, _POST, None]))
    asyncio.run(_say(graph, thread, "Post hello to bob twice"))
    assert asyncio.run(_card(graph, thread)) is None
    assert card_world.ran == ["bob@example.org", "bob@example.org"]


@pytest.mark.parametrize("text", ["Post it again", "Post hello to bob", "أرسلها مرة ثانية"])
def test_a_new_turn_s_post_to_the_same_person_runs_without_a_card(card_world, text):
    """The run-5 review's design: a done action asks only where a call can
    replay the same work. A new turn that continues no plan asks nothing
    (the model sees the earlier result in the chat): no card, every time."""
    thread = card_world.thread(f"t-new-turn-{len(text)}")
    graph = card_world.graph({"Post hello to bob": _POST, text: _POST})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, text))
    assert asyncio.run(_card(graph, thread)) is None
    assert card_world.ran == ["bob@example.org", "bob@example.org"]


def test_control_a_new_post_to_someone_else_runs_without_a_card(card_world):
    thread = card_world.thread("t-other")
    graph = card_world.graph({"Post hello to bob": _POST,
                              "Now post hello to sara": [("post_probe", {"to": "sara@example.org", "text": "hi"})]})
    asyncio.run(_say(graph, thread, "Post hello to bob"))
    asyncio.run(_say(graph, thread, "Now post hello to sara"))
    assert asyncio.run(_card(graph, thread)) is None
    assert card_world.ran == ["bob@example.org", "sara@example.org"]


# ── 5. the chat apps and the approve route speak the card's answers ─────────


def _repeat_payload(kind: str = "unknown") -> dict[str, Any]:
    answers = list(journal.UNKNOWN_ANSWERS if kind == "unknown" else journal.DONE_ANSWERS)
    return {"type": "hitl_approval", "kind": "security", "tool": "email_send",
            "args": {"to": "x@example.org"}, "tools": [{"id": "c1", "name": "email_send", "args": {}}],
            "card_notes": [{"code": "repeat_unknown" if kind == "unknown" else "already_done",
                            "when": "2027-01-01 09:00 UTC", "tool": "email_send", "destination": "x@example.org"}],
            "card_lang": "en", "always_ask": True, "yolo_allowed": False,
            "effect_card": {"kind": kind, "answers": answers, "calls": {"c1": ["r1"]}}}


@pytest.mark.parametrize(("option", "approved"), [("again", True), ("went_out", False), ("skip", False)])
def test_a_chat_app_s_option_is_the_card_s_answer(option, approved):
    from kazma_core.safety.commitment.resume import build_resume_command

    cmd = build_resume_command(_repeat_payload(), approved=False, semantic_option=option, interrupt_id="")
    assert cmd.resume["approved"] is approved and cmd.resume["effect_answer"] == option
    assert cmd.resume["effect_card"] == {"calls": {"c1": ["r1"]}}
    # Control: an option no card offers is no answer.
    other = build_resume_command(_repeat_payload("done"), approved=False, semantic_option="went_out")
    assert "effect_answer" not in other.resume


@pytest.mark.parametrize(("kind", "labels"), [("unknown", ["Send it again", "It went out", "Skip"]),
                                              ("done", ["Do this one too", "No"])])
@pytest.mark.parametrize("platform", ["telegram", "discord", "slack", "whatsapp"])
def test_the_chat_app_card_offers_the_card_s_answers(kind, labels, platform):
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    out = _build_approval_prompt(_repeat_payload(kind), "thread-1", platform=platform)
    shown = json.dumps(out["markup"], ensure_ascii=False)
    for label in labels:
        assert label in shown, (platform, label)
    words = "Tried at" if kind == "unknown" else "Already done at"
    assert words in out["text"] and "x@example.org" in out["text"]


@pytest.mark.parametrize(("body", "approved", "scope", "refused", "answer"), [
    ({"effect_answer": "again"}, True, "once", False, "again"),
    ({"effect_answer": "went_out"}, False, "once", False, "went_out"),
    ({"effect_answer": "skip"}, False, "once", False, "skip"),
    ({}, True, "once", False, None),
    ({"effect_answer": "went_out"}, True, "once", True, None),  # disagrees with its Approve
    ({"effect_answer": "no"}, False, "once", True, None),       # not an answer this card offers
    ({"effect_answer": "again"}, True, "tool", True, None),     # a grant never answers it
    ({}, True, "yolo", True, None),
])
def test_the_approve_route_takes_only_the_card_s_answers(monkeypatch, body, approved, scope, refused, answer):
    from kazma_core.spaces import scope as scopes
    from kazma_ui.routes_direct.misc import _repeat_answer

    monkeypatch.setattr(scopes, "bound_asker", lambda: "presser")
    extra, was_refused = _repeat_answer(_repeat_payload(), body, approved, scope)
    assert was_refused is refused
    if not refused:
        assert extra["answered_by"] == "presser" and extra.get("effect_answer") == answer
    # Control: on any other card the field means nothing and refuses nothing.
    assert _repeat_answer({"tool": "x"}, {"effect_answer": "again"}, True, "tool") == (None, False)


def test_the_chat_app_card_speaks_arabic_when_asked_in_arabic():
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    payload = {**_repeat_payload(), "card_lang": "ar"}
    out = _build_approval_prompt(payload, "thread-1", platform="telegram")
    shown = json.dumps(out["markup"], ensure_ascii=False)
    assert "أرسله مرة أخرى" in shown and "تم إرساله" in shown and "تخطَّ" in shown
    assert "جرت محاولة في" in out["text"]


# ── 6. what reaches outside, and where it goes, is declared ─────────────────


def _known_tools() -> set[str]:
    from kazma_core.safety import hitl, side_effects

    return set(side_effects._PROF) | set(hitl.TOOL_TIERS) | set(hitl.CANONICAL_DANGER_TOOLS)


def test_every_known_tool_s_reach_is_declared():
    from kazma_core.safety.side_effects import _reach_declared

    assert sorted(n for n in _known_tools() if not _reach_declared(n)) == []


def test_control_an_undeclared_tool_fails_the_gate(monkeypatch):
    from kazma_core.safety import hitl
    from kazma_core.safety.side_effects import Reach, _reach_declared, reach

    monkeypatch.setitem(hitl.TOOL_TIERS, "post_to_partner", "danger")
    assert not _reach_declared("post_to_partner") and "post_to_partner" in _known_tools()
    assert reach("post_to_partner") == Reach.MAYBE  # never guessed outside


def test_every_tool_that_may_reach_outside_says_where_it_goes():
    from kazma_core.safety.side_effects import _destinations_declared

    assert sorted(n for n in _known_tools() if not _destinations_declared(n)) == []


def test_control_a_planted_sender_with_no_destination_fails_the_gate(monkeypatch):
    from kazma_core.safety import hitl, side_effects

    monkeypatch.setitem(hitl.TOOL_TIERS, "partner_post", "write")
    monkeypatch.setitem(side_effects._PROF, "partner_post", (
        side_effects.EffectKind.OUTBOUND, side_effects.SemanticTier.HIGH, None, ()))
    assert not side_effects._destinations_declared("partner_post") and "partner_post" in _known_tools()
    monkeypatch.setitem(side_effects.DESTINATIONS, "partner_post", ("channel",))
    assert side_effects._destinations_declared("partner_post")


def test_where_a_call_goes_is_read_from_its_declared_fields():
    from kazma_core.agent.outside_request import destination_key, destination_text

    assert destination_key("send_message", {"target_id": "telegram:42", "text": "a"}) == destination_key(
        "send_message", {"target_id": "Telegram:42 ", "text": "b"})
    assert destination_key("send_message", {"target_id": "telegram:42"}) != destination_key(
        "send_message", {"target_id": "telegram:43"})
    assert destination_key("x_post", {"text": "hi"}) == ""  # names none: compared by its tool
    assert destination_text("email_send", {"subject": "s", "to": ["a@x.org", "b@x.org"]}) == "a@x.org, b@x.org"
    notion = {"parent": {"page_id": "p1"}, "properties": {"title": "Meeting"}}
    assert destination_key("mcp__notion__create_page", notion) == destination_key(
        "mcp__notion__create_page", {**notion, "properties": {"title": "Other"}})
    assert destination_key("mcp__notion__create_page", notion) != destination_key(
        "mcp__notion__create_page", {**notion, "parent": {"page_id": "p2"}})


# ── 7. a request is read whole ───────────────────────────────────────────────


def _notion_page(text: str) -> dict[str, Any]:
    return {"parent": {"page_id": "p1"}, "properties": {"title": "Meeting"},
            "children": [{"object": "block", "type": "paragraph",
                          "paragraph": {"rich_text": [{"type": "text", "text": {"content": text}}]}}]}


def test_a_request_is_read_whole_however_deep():
    """The run-4 review: values deeper than 6 were dropped, so two Notion pages
    were one request."""
    from kazma_core.agent.outside_request import request_key

    name = "mcp__notion__create_page"
    assert request_key(name, _notion_page("First notes")) != request_key(name, _notion_page("Second notes"))
    deep: Any = "leaf-a"
    other: Any = "leaf-b"
    for _ in range(40):
        deep, other = {"x": [deep]}, {"x": [other]}
    assert request_key(name, deep) != request_key(name, other)
    # Controls: what does not change a request still does not.
    assert request_key("email_send", {"to": "علي <ALI@example.org>، sara@example.org", "body": "x"}) == request_key(
        "email_send", {"to": ["sara@example.org", "ali@example.org"], "body": "x"})
    first, again = request_key(name, _notion_page("Same")), request_key(name, _notion_page("Same"))
    assert first == again  # the same page is one request, however often it is built


async def test_a_second_page_under_the_same_parent_is_asked_never_dropped(plan):
    plan(_step("Write the notes", "external"))
    name = "mcp__notion__create_page"
    executor = Mock(execute=AsyncMock(return_value={"content": "created"}))
    await _send(executor, _turn("one"), "a", _notion_page("First notes"), name)
    state = _turn("two", said="Now create a page with the second notes")
    held = await _send(executor, state, "b", _notion_page("Second notes"), name)
    assert held["not_run"] and executor.execute.await_count == 1
    _answer(state, "b", _notion_page("Second notes"), "again", name)
    await _send(executor, state, "b", _notion_page("Second notes"), name)
    assert executor.execute.await_count == 2


# ── 8. delegations ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("status", "runs_again"), [
    (None, True), ("failed", True), ("running", False), ("completed", False), ("cancelled", False),
    ("timeout", False),
])
async def test_a_delegation_runs_again_unasked_only_when_its_job_is_gone(plan, monkeypatch, status, runs_again):
    """The run-4 review: a swarm task the person cancelled, or one that timed
    out, was dispatched again after a restart with no card."""
    from kazma_core.swarm.task_store import TaskStore

    plan(_step("Research the market", "external"))
    monkeypatch.setattr(TaskStore, "get_task", lambda self, task_id: (
        None if status is None else SimpleNamespace(status=status)))
    executor = Mock(execute=AsyncMock(return_value={"content": "Swarm task dispatched (id: abc). Use it."}))
    task = {"prompt": "Research the EV market in Kuwait"}
    await _send(executor, _turn("one"), "a", task, "dispatch_swarm")
    _restart(monkeypatch)  # the job may have died with the process
    state = _turn("two", said="continue")
    card = await asyncio.to_thread(journal.repeat_of, state, _call("b", "dispatch_swarm"), task)
    await _send(executor, state, "b", task, "dispatch_swarm")
    assert executor.execute.await_count == (2 if runs_again else 1)
    assert (card is None) is runs_again


async def test_a_job_store_that_cannot_be_read_asks(plan, monkeypatch):
    from kazma_core.swarm.task_store import TaskStore

    def unreadable(self, task_id):
        raise sqlite3.OperationalError("database is locked")

    plan(_step("Research the market", "external"))
    monkeypatch.setattr(TaskStore, "get_task", unreadable)
    executor = Mock(execute=AsyncMock(return_value={"content": "Swarm task dispatched (id: abc). Use it."}))
    task = {"prompt": "Research"}
    await _send(executor, _turn("one"), "a", task, "dispatch_swarm")
    _restart(monkeypatch)
    held = await _send(executor, _turn("two", said="continue"), "b", task, "dispatch_swarm")
    assert held["not_run"] and executor.execute.await_count == 1


async def test_a_slow_job_store_never_holds_another_call_s_receipt(plan, monkeypatch):
    """The run-4 review: the job was read inside the receipts' write
    transaction; past the busy timeout an email that DID go out was
    reported "receipt not committed"."""
    from kazma_core.swarm.task_store import TaskStore

    monkeypatch.setattr(journal, "_CONNECT_TIMEOUT_S", 1)
    plan(_step("Research the EV market", "external"))
    task = {"prompt": "Research the EV market"}
    dispatched = Mock(execute=AsyncMock(return_value={"content": "Swarm task dispatched (id: abc). Use it."}))
    await _send(dispatched, _turn("one"), "d1", task, "dispatch_swarm")
    _restart(monkeypatch)

    def slow(self, task_id):
        time.sleep(2.5)  # a busy swarm store, or Postgres riding out an outage (§44)
        return SimpleNamespace(status="running")

    monkeypatch.setattr(TaskStore, "get_task", slow)
    sent = asyncio.Event()

    async def send(*args):
        sent.set()
        await asyncio.sleep(1.0)
        return {"content": "sent id=1"}

    other = {"thread_id": "other", "created_at": "x", "turn_uid": "x", "iteration": 1}
    email = asyncio.ensure_future(_send(Mock(execute=send), other, "e1", _EMAIL))
    await sent.wait()
    swarm = asyncio.ensure_future(_send(dispatched, _turn("two"), "d2", task, "dispatch_swarm"))
    assert await email == {"content": "sent id=1"}
    assert (await swarm)["not_run"]


# ── 9. the start pass never parks a turn, and never stalls another chat ──────


@pytest.fixture
def start_pass(plan, monkeypatch):
    from kazma_core.agent import task_runtime_config
    from kazma_ui import turn_resume

    monkeypatch.setattr(task_runtime_config, "task_runtime_enabled", lambda: True)
    monkeypatch.setattr(turn_resume, "_whose_turn_goes_on", AsyncMock(return_value=(None, "")))
    monkeypatch.setattr(turn_resume, "continue_turn", AsyncMock(return_value=(True, "")))
    store = plan()
    led = store.active_for("t")
    led.goal, led.task_created_at = "Email it", time.time() - 5
    led.steps = [_step("Email it", "external")]
    assert store.save(led)
    snap = SimpleNamespace(values={"messages": [], **_turn("one")}, next=("tool_worker",), tasks=[])

    async def run(graph: Any = None) -> tl.TaskLedger:
        graph = graph or SimpleNamespace(aget_state=AsyncMock(return_value=snap))
        await turn_resume._resume_runtime_tasks(graph, already_seen=set(), only={"t"}, deferred=set(), handled=set())
        return store.active_for("t")

    return SimpleNamespace(run=run, snap=snap)


async def test_a_turn_that_starts_while_the_pass_reads_is_not_parked(start_pass, monkeypatch):
    from kazma_core.agent.task_liveness import driving
    from kazma_ui import turn_resume

    gate, started = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        started.set()
        await gate.wait()
        return {"content": "sent"}

    held: dict[str, Any] = {}
    stack = contextlib.ExitStack()

    async def read_while_a_turn_starts(graph, tid, deferred):
        stack.enter_context(driving("t"))  # the person's message arrives now
        held["call"] = asyncio.ensure_future(_send(Mock(execute=slow), _turn("new"), "a", _EMAIL))
        await started.wait()
        return start_pass.snap

    monkeypatch.setattr(turn_resume, "_read_for_restart", read_while_a_turn_starts)
    now = await start_pass.run()
    gate.set()
    await held["call"]
    stack.close()
    assert now.task_state == "running" and not now.waiting_on


async def test_control_the_pass_parks_a_send_cut_by_the_restart(start_pass):
    gate, started = asyncio.Event(), asyncio.Event()

    async def cut(*args):
        started.set()
        await gate.wait()

    call = asyncio.ensure_future(_send(Mock(execute=cut), _turn("one"), "a", _EMAIL))
    await started.wait()  # admitted: its receipt says started, and nothing drives the thread
    now = await start_pass.run()
    call.cancel()
    with pytest.raises((asyncio.CancelledError, journal.EffectUncertain)):
        await call
    assert now.task_state == "waiting" and now.waiting_on["kind"] == "effect_uncertain"


async def test_the_pass_never_holds_another_chat_s_turn_start(start_pass, tmp_path, capsys):
    """The run-4 review: the park ran under the lock every turn start takes;
    while it waited on a busy plan store, a turn starting in an unrelated
    chat froze the event loop (1.7 s measured)."""
    from kazma_core.agent.task_liveness import driving

    gate = asyncio.Event()

    async def cut(*args):
        await gate.wait()

    call = asyncio.ensure_future(_send(Mock(execute=cut), _turn("one"), "a", _EMAIL))
    await asyncio.sleep(0.3)
    blocker = sqlite3.connect(tmp_path / "task_ledgers.db", timeout=5, isolation_level=None, check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")  # another writer holds the plan store for 1.5 s
    threading.Timer(1.5, lambda: (blocker.execute("COMMIT"), blocker.close())).start()
    passing = asyncio.ensure_future(start_pass.run())
    await asyncio.sleep(0.3)  # the pass waits on the plan store now
    ticks: list[float] = []

    async def ticker():
        for _ in range(30):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.02)

    ticking = asyncio.ensure_future(ticker())
    await asyncio.sleep(0.05)
    t0 = time.monotonic()
    with driving("another-chat"):  # task_driver.drive_turn does exactly this, on the loop
        waited = time.monotonic() - t0
    await ticking
    await passing
    call.cancel()
    with contextlib.suppress(asyncio.CancelledError, journal.EffectUncertain):
        await call
    gap = max(b - a for a, b in zip(ticks, ticks[1:]))
    with capsys.disabled():
        print(f"\n[measure] another chat's turn start waited {waited * 1000:.1f} ms; longest loop gap "
              f"{gap * 1000:.1f} ms")
    assert waited < 0.05 and gap < 0.2


async def test_the_legacy_pass_leaves_a_turn_that_started_while_it_read(plan, monkeypatch):
    """The run-4 review: the legacy pass read a live turn's in-flight send as a
    cut turn's unknown outcome."""
    from kazma_core.agent.task_liveness import driving
    from kazma_ui import turn_resume
    from langgraph.checkpoint.base.id import uuid6

    gate, started = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        started.set()
        await gate.wait()
        return {"content": "sent"}

    class _Saver:
        async def alist(self, *args, **kwargs):
            yield SimpleNamespace(config={"configurable": {"thread_id": "t", "checkpoint_ns": "",
                                                           "checkpoint_id": str(uuid6())}})

    stack = contextlib.ExitStack()
    held: dict[str, Any] = {}

    async def read_while_a_turn_starts(graph, tid, deferred):
        stack.enter_context(driving("t"))
        held["call"] = asyncio.ensure_future(_send(Mock(execute=slow), _turn("new"), "a", _EMAIL))
        await started.wait()
        return SimpleNamespace(values={"messages": [], "thread_id": "t", "created_at": "2026-12-17T00:00:00+00:00"},
                               next=("tool_worker",), tasks=[])

    monkeypatch.setattr(turn_resume, "_read_for_restart", read_while_a_turn_starts)
    monkeypatch.setattr(turn_resume, "_chat_archived", lambda tid: False)
    found = await turn_resume._find_cut_turns(_Saver(), SimpleNamespace())
    gate.set()
    await held["call"]
    stack.close()
    assert not any(t.unknown for t in found)


async def test_control_the_legacy_pass_reports_a_cut_send(plan, monkeypatch):
    from kazma_ui import turn_resume
    from langgraph.checkpoint.base.id import uuid6

    gate, started = asyncio.Event(), asyncio.Event()

    async def cut(*args):
        started.set()
        await gate.wait()

    call = asyncio.ensure_future(_send(Mock(execute=cut), _turn("2026-12-17T00:00:00+00:00"), "a", _EMAIL))
    await started.wait()

    class _Saver:
        async def alist(self, *args, **kwargs):
            yield SimpleNamespace(config={"configurable": {"thread_id": "t", "checkpoint_ns": "",
                                                           "checkpoint_id": str(uuid6())}})

    async def read(graph, tid, deferred):
        return SimpleNamespace(values={"messages": [], "thread_id": "t", "created_at": "2026-12-17T00:00:00+00:00"},
                               next=("tool_worker",), tasks=[])

    monkeypatch.setattr(turn_resume, "_read_for_restart", read)
    monkeypatch.setattr(turn_resume, "_chat_archived", lambda tid: False)
    found = await turn_resume._find_cut_turns(_Saver(), SimpleNamespace())
    call.cancel()
    with contextlib.suppress(asyncio.CancelledError, journal.EffectUncertain):
        await call
    assert [t.unknown for t in found] == [["email_send"]]


# ── 10. a forgotten turn's and a deleted chat's results go ───────────────────


def _rows(tmp_path) -> list[tuple[str, str, bool]]:
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        return conn.execute("SELECT turn_uid, state, result_json LIKE '%SECRET%' FROM tool_effects "
                            "ORDER BY started_at").fetchall()


async def test_forgetting_a_turn_removes_its_results_and_answers_and_keeps_an_unknown_outcome(plan, tmp_path):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(side_effect=[{"content": "SECRET"}, TimeoutError()]))
    await _send(executor, _turn("one"), "a", _EMAIL)
    _answer(_turn("three"), "c", _EMAIL, "no")
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("two"), "b", {**_EMAIL, "to": "y@example.org"})
    assert journal.forget_turn_receipts(["t"], "one") == 1
    assert _rows(tmp_path) == [("two", "started", None)]  # no words left; the unknown outcome still asks
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM tool_effect_answers").fetchone()[0] == 0
    assert journal.forget_turn_receipts(["t"], "") == 0


async def test_deleting_a_chat_removes_its_results(plan, tmp_path):
    plan(_step("Email the report", "external"))
    executor = Mock(execute=AsyncMock(return_value={"content": "SECRET"}))
    await _send(executor, _turn("one"), "a", _EMAIL)
    state = _turn("two", said="send it again")
    _answer(state, "b", _EMAIL, "no")
    await _send(executor, state, "b", _EMAIL)
    assert not any(secret for _uid, _state, secret in _rows(tmp_path)[1:])  # the note copied nothing
    assert journal.forget_thread_receipts("t") == 2 and _rows(tmp_path) == []


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    from kazma_core.memory import dual_write
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr("kazma_core.memory.embedder.encode_text_to_blob", lambda text: None)
    db = sqlite3.connect(str(tmp_path / "memory_state.db"))
    ensure_primary_schema(db)
    db.close()
    dual_write._reset_mirror()
    yield tmp_path
    dual_write._reset_mirror()


async def _chat_with_a_receipt(chat: str, uid: str) -> str:
    from kazma_core.memory.dual_write import mirror_episode

    state = {"thread_id": chat, "created_at": uid, "turn_uid": uid, "iteration": 1}
    executor = Mock(execute=AsyncMock(return_value={"content": "sent to ali@example.org: PRIVATE-WORDS"}))
    await journal.execute_effect(executor, state, _call("a", "email_send"),
                                 {"to": "ali@example.org", "body": "PRIVATE-WORDS"})
    eid = mirror_episode(session_id=chat, turn_number=1, user_text="email ali the private words",
                         assistant_text="sent", created_at=time.time() - 3600, metadata={"turn_uid": uid})
    assert eid
    return eid


def _results(tmp_path) -> list[str]:
    with sqlite3.connect(tmp_path / "tool_effects.db") as conn:
        return [r[0] for r in conn.execute("SELECT result_json FROM tool_effects WHERE state = 'completed'")]


@pytest.mark.parametrize("journal_entry", [True, False])
async def test_forgetting_a_whole_chat_removes_its_results_on_every_path(memory, journal_entry):
    """The run-4 review: "/memory off confirm" and the web's "forget its past"
    forget each turn with journal=False, and the receipts stayed with what
    each call returned. The forget journal's replay takes the same path."""
    from kazma_core.memory import forget

    await _chat_with_a_receipt("th-chat", "u1")
    out = forget.forget_chat("th-chat", tenant_id="default", journal=journal_entry)
    assert out.get("ok") and "receipts_deleted" in out
    assert not any("PRIVATE-WORDS" in r for r in _results(memory))


async def test_control_forgetting_one_turn_removes_its_results(memory):
    from kazma_core.memory import forget

    eid = await _chat_with_a_receipt("th-turn", "u2")
    out = forget.forget_episode(eid, tenant_id="default", by="user")
    assert out.get("ok") and _results(memory) == []


async def test_control_a_rewind_keeps_what_was_sent(memory):
    from kazma_core.memory import forget

    eid = await _chat_with_a_receipt("th-rewind", "u3")
    assert forget.forget_episode(eid, tenant_id="default", by="rewind", journal=False).get("ok")
    assert len(_results(memory)) == 1  # sent is sent: the next send asks


# ── 11. the unknown outcome's answer offers the card ────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_unknown_outcome_answer_offers_the_card_s_answers(lang):
    from kazma_core.agent.unknown_outcome import unknown_outcome_answer
    from kazma_ui.i18n import t

    said = unknown_outcome_answer("email_send", _EMAIL, "timeout", user_text="Email it" if lang == "en" else "أرسله")
    assert t("task.unknown_outcome.card_asks", lang) in said
    for word in ("chat.hitl_effect_again", "chat.hitl_effect_went_out", "chat.hitl_effect_skip"):
        assert t(word, lang) in said
    local = unknown_outcome_answer("file_append", {"path": "n.txt"}, "timeout", user_text="ok" if lang == "en" else "تمام")
    assert t("task.unknown_outcome.ask_again", lang) in local  # a local write: ask again, as before


async def test_a_command_of_an_external_step_is_judged_with_its_step(plan, monkeypatch):
    """The run-4 review: a command run for an external step was told "ask me
    again" (judged with no step), and asking again was held by the receipts
    (which read the step): the same answer every time."""
    from kazma_core.agent.unknown_outcome import unknown_outcome_answer
    from kazma_ui.i18n import t

    plan(_step("Post the status update", "external"))
    post = {"command": "python post_status.py"}
    executor = Mock(execute=AsyncMock(side_effect=[TimeoutError(), {"content": "200"}]))
    with pytest.raises(journal.EffectUncertain):
        await _send(executor, _turn("one"), "a", post, "shell_exec")
    said = unknown_outcome_answer("shell_exec", post, "timeout", user_text="post it", step_kind="external")
    assert t("task.unknown_outcome.card_asks", "en") in said
    assert t("task.unknown_outcome.ask_again", "en") not in said
    _restart(monkeypatch)
    card = journal.repeat_of(_turn("two"), _call("b", "shell_exec"), post)
    assert card is not None and card.kind == "unknown"  # asking again asks the card it named


# ── 12. a provider's id-less calls get ids of their own ─────────────────────


def test_streamed_calls_with_no_id_never_share_one_across_iterations():
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    provider = LLMProvider(LLMConfig(model="stub", base_url="http://127.0.0.1:9/v1", api_key="k"))
    ids = []
    for _iteration in range(3):
        response = provider._response_from_stream_acc(
            content="", tool_acc={0: {"id": "", "name": "email_send", "arguments": "{}"},
                                  1: {"id": "", "name": "read_url", "arguments": "{}"}},
            finish_reason="tool_calls", model="stub", usage={}, duration_ms=1.0)
        ids.extend(tc.id for tc in response.tool_calls)
    assert len(set(ids)) == 6 and all(i.startswith("call_") and i not in ("call_0", "call_1") for i in ids)
    # Control: an id the provider sent is kept.
    kept = provider._response_from_stream_acc(
        content="", tool_acc={0: {"id": "call_abc", "name": "x", "arguments": "{}"}},
        finish_reason="tool_calls", model="stub", usage={}, duration_ms=1.0)
    assert kept.tool_calls[0].id == "call_abc"


def test_a_whole_reply_s_call_with_no_id_gets_one():
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    provider = LLMProvider(LLMConfig(model="stub", base_url="http://127.0.0.1:9/v1", api_key="k"))
    data = {"choices": [{"message": {"content": "", "tool_calls": [
        {"type": "function", "function": {"name": "email_send", "arguments": "{}"}}]},
        "finish_reason": "tool_calls"}], "model": "stub", "usage": {}}
    first = provider._parse_response(data, 1.0).tool_calls[0].id
    second = provider._parse_response(data, 1.0).tool_calls[0].id
    assert first and second and first != second


# ── a timed-out picture, deck or research run stays a tool error ─────────────


@pytest.mark.parametrize("name", ["generate_image", "generate_pptx", "run_research_pipeline"])
async def test_an_export_timeout_is_a_tool_error_and_the_turn_goes_on(tmp_path, monkeypatch, name):
    from kazma_core.agent import graph_tool_worker
    from kazma_core.agent.state import NodeName, initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    state = initial_supervisor_state(thread_id="export")
    state["messages"] = [{"role": "user", "content": "make it"}]
    state["tool_calls_pending"] = [{"id": "1", "name": name, "arguments": {"prompt": "a cat"}}]

    async def stalled(*args):
        await asyncio.Event().wait()

    out = await graph_tool_worker.tool_worker_node(
        state, tool_executor=Mock(execute=AsyncMock(side_effect=stalled)), tracer=Mock(), hitl_config=None)
    assert not out.get("turn_failed") and out["next_node"] != NodeName.RESPOND
    result = out["tool_calls_done"][0]
    assert result["is_error"] and "timed out" in result["content"] and "unknown" not in result["content"]
    assert not (tmp_path / "tool_effects.db").exists()


async def test_control_an_email_timeout_ends_the_turn_on_the_unknown_outcome(tmp_path, monkeypatch):
    from kazma_core.agent import graph_tool_worker
    from kazma_core.agent.state import initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr(graph_tool_worker, "_resolve_tool_timeout", lambda *a: 1)
    state = initial_supervisor_state(thread_id="send")
    state["messages"] = [{"role": "user", "content": "send it"}]
    state["tool_calls_pending"] = [{"id": "1", "name": "email_send", "arguments": _EMAIL}]

    async def stalled(*args):
        await asyncio.Event().wait()

    out = await graph_tool_worker.tool_worker_node(
        state, tool_executor=Mock(execute=AsyncMock(side_effect=stalled)), tracer=Mock(), hitl_config=None)
    assert out["turn_failed"]


async def test_the_tool_worker_returns_what_its_state_now_holds(tmp_path, monkeypatch):
    """The outside calls a step ran are in the state it returns: the next step
    (and a restart's checkpoint) holds them (effect_journal.SEEN_KEY)."""
    from kazma_core.agent import graph_tool_worker
    from kazma_core.agent.state import initial_supervisor_state

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    state = initial_supervisor_state(thread_id="seen")
    state["messages"] = [{"role": "user", "content": "send it"}]
    state["tool_calls_pending"] = [{"id": "1", "name": "send_message",
                                    "arguments": {"target_id": "telegram:1", "text": "hi"}}]
    out = await graph_tool_worker.tool_worker_node(
        state, tool_executor=Mock(execute=AsyncMock(return_value={"content": "sent"})), tracer=Mock(),
        hitl_config=None)
    seen = out[journal.SEEN_KEY]
    assert seen["turn"] == state["created_at"] and len(seen["ids"]) == 1
