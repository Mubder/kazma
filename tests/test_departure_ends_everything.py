"""What a person still runs in a space ends when they may no longer act
there (2026-12).

A member taken out of a shared space kept their long task running in it:
one graph run whose every tool call still worked in the space, and whose
chat-app answer still reached their linked chat. A disabled account kept
getting Web Push and approval pushes, and its approvers and owners were
still asked. One rule decides it now, ``identity.may_act_here``: the
account exists and is enabled, it is a member, and the space is not being
erased.

* The identity store says a departure for every pair that may no longer
  act, a disable too (control: the member pairs of before hear nothing).
* A runtime task of the person, its stub model calling ``file_read`` in a
  loop through the real tool path: taken out (or disabled), the next call
  is refused (control: the rule of before runs it), and with the listener
  the turn is cancelled, its task reads ``stopped`` / ``asker_left`` and the
  run is recorded ended, worded in EN and AR (control: no listener, the
  task runs on).
* A reply of their work to their linked chat is dropped, sent now or
  waiting in the outbox (control: the send of before delivers it).
* Disabled: their pushes stop, their approvers and the space's owners skip
  them for the admin, their own card goes to the admin, and their sockets
  close.
* The gate: every send or push recipient path asks the rule, read from the
  source, with planted paths as the controls.
"""

from __future__ import annotations

import ast
import asyncio
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY
from kazma_core.config_store import get_config_store
from kazma_core.spaces import chat_apps, chat_links, departures, identity, people, scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope
from kazma_gateway import send_report
from kazma_gateway.chat_outbox import ChatOutbox
from kazma_gateway.gateway import BaseAdapter, GatewayManager, OutboundMessage

from tests._keyword_gate import ROOT, calls_without, product_sources

#: The people hold the features the product gives them (not the tests'
#: "every feature"), so a disabled account's tools are refused as in
#: production.
pytestmark = pytest.mark.real_features

PASSWORD = "a-long-enough-password"
#: What the backstop says of a person who may no longer act
#: (``features._left_refusal``).
LEFT_WORDS = "can no longer work in this space"
_ARABIC = re.compile(r"[؀-ۿ]")


@pytest.fixture
def world(monkeypatch, tmp_path):
    from kazma_core.agent import task_ledger
    from kazma_core.security.vault import reset_posture_cache

    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    monkeypatch.setattr(scope, "_enforced", True)
    store = get_config_store()
    keys = (identity.REGISTRY_KEY, chat_apps.BINDINGS_KEY, chat_links.CODES_KEY)
    for key in keys:
        store.delete(key)
    chat_links._forget_attempts_for_tests()
    chat_links._forget_links_for_tests()
    runtime_was = store.get(TASK_RUNTIME_ENABLED_KEY, None)
    store.set(TASK_RUNTIME_ENABLED_KEY, True, "agent")
    ledgers = task_ledger.reset_ledger_store(tmp_path / "task_ledgers.db")
    reem = people.create_person(f"reem-{uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    omar = people.create_person(f"omar-{uuid4().hex[:6]}", PASSWORD, by=OWNER_ACCOUNT_ID)["id"]
    team = people.create_shared_space("Team", by=OWNER_ACCOUNT_ID)["id"]
    for person in (reem, omar):
        people.add_member(team, person, by=OWNER_ACCOUNT_ID)
    uid = f"8{uuid4().int % 10**8}"
    people.set_features(reem, {"chat_apps": True}, by=OWNER_ACCOUNT_ID)
    code = chat_links.issue_code(reem, "telegram")
    assert chat_links.redeem("telegram", uid, code["code"], direct=True,
                             target=f"telegram:{uid}").outcome == "linked"
    try:
        yield SimpleNamespace(reem=reem, omar=omar, team=team, uid=uid, chat=f"telegram:{uid}",
                              ledgers=ledgers)
    finally:
        task_ledger.reset_ledger_store()
        if runtime_was is None:
            store.delete(TASK_RUNTIME_ENABLED_KEY)
        else:
            store.set(TASK_RUNTIME_ENABLED_KEY, runtime_was, "agent")
        for key in keys:
            store.delete(key)
        chat_links._forget_links_for_tests()
        reset_posture_cache()


def _take_out(world: SimpleNamespace) -> None:
    people.remove_member(world.team, world.reem, by=OWNER_ACCOUNT_ID)


def _disable(world: SimpleNamespace) -> None:
    people.set_enabled(world.reem, False, by=OWNER_ACCOUNT_ID)


_CHANGES = {"taken_out": _take_out, "disabled": _disable}


def _left(result: dict[str, Any]) -> bool:
    """A tool call refused because its person may no longer act here (a
    disabled account's call says so in the words of S2-07)."""
    said = str(result.get("content") or "")
    return bool(result.get("refused")) and (LEFT_WORDS in said or "account is disabled" in said)


# ── the rule ────────────────────────────────────────────────────────────


def test_one_rule_says_who_may_act_here(world) -> None:
    personal = next(s for s, held in identity.read_registry()["spaces"].items()
                    if held.get("personal_of") == world.reem)
    assert identity.may_act_here(world.reem, world.team)
    assert identity.may_act_here(OWNER_ACCOUNT_ID, scope.OWNER_SPACE_ID)
    assert not identity.may_act_here("nobody", world.team)
    _disable(world)
    assert not identity.may_act_here(world.reem, world.team) and not identity.may_act_here(world.reem, personal)
    assert identity.is_member(world.reem, world.team), "a disabled member is still a member"
    people.set_enabled(world.reem, True, by=OWNER_ACCOUNT_ID)
    _take_out(world)
    assert not identity.may_act_here(world.reem, world.team) and identity.may_act_here(world.reem, personal)
    people.close_space(world.team, by=OWNER_ACCOUNT_ID)
    assert not identity.may_act_here(world.omar, world.team)
    registry = identity.read_registry()
    assert identity.left_here(registry, world.team, world.omar)
    # Work no person asked for, or a principal of before Spaces, never "left".
    assert not identity.left_here(registry, world.team, "operator")
    assert not identity.left_here(registry, world.team, "")


def test_the_refusal_is_worded_in_english_and_arabic() -> None:
    from kazma_core.spaces import features

    english, arabic = features._left_refusal("en"), features._left_refusal("ar")
    assert LEFT_WORDS in english and not _ARABIC.search(english)
    assert _ARABIC.search(arabic) and "المساحة" in arabic
    assert features._left_refusal() == f"{arabic}\n{english}"
    told = features.tool_refusal("file_read", features.Grants("p", frozenset(), left=True))
    assert told and LEFT_WORDS in told


# ── departures ──────────────────────────────────────────────────────────


def _heard_on(change: Callable[[], Any]) -> list[tuple[str, str]]:
    heard: list[tuple[str, str]] = []
    stop = departures.on_departure(lambda account, space: heard.append((account, space)))
    try:
        change()
    finally:
        stop()
    return heard


def test_a_disable_is_a_departure_from_every_space(world) -> None:
    theirs = {(world.reem, m["space"]) for m in identity.read_registry()["memberships"]
              if m.get("account") == world.reem}
    assert len(theirs) == 2  # their own space and the team
    assert set(_heard_on(lambda: _disable(world))) == theirs
    assert all(departures.departed(*pair) for pair in theirs)
    people.set_enabled(world.reem, True, by=OWNER_ACCOUNT_ID)
    assert not any(departures.departed(*pair) for pair in theirs), "enabled again, they are back"


def test_a_space_closed_for_erasing_is_a_departure_of_each_member(world) -> None:
    heard = _heard_on(lambda: people.close_space(world.team, by=OWNER_ACCOUNT_ID))
    assert {(world.reem, world.team), (world.omar, world.team)} <= set(heard)
    from kazma_core.spaces import departure_ends

    # Its erase ends its runs itself, recorded "space_erased".
    assert asyncio.run(departure_ends._end_their_work(world.reem, world.team)) == {}


def test_control_the_member_pairs_of_before_hear_no_disable(world, monkeypatch) -> None:
    def member_pairs(reg: dict[str, Any]) -> set[tuple[str, str]]:
        return {(str(m.get("account")), str(m.get("space"))) for m in reg.get("memberships") or ()}

    monkeypatch.setattr(identity, "_active_pairs", member_pairs)
    assert _heard_on(lambda: _disable(world)) == []


# ── a running task ──────────────────────────────────────────────────────


class _LoopingModel:
    """The graph of a turn whose stub model asks for ``file_read`` again and
    again, each call through the real tool path
    (``LocalToolRegistry.execute``). After its first call it waits for
    *go_on*: every later call is made after the change was written."""

    def __init__(self, *, until_left: bool, most: int = 400) -> None:
        self.results: list[dict[str, Any]] = []
        self.until_left = until_left
        self.most = most
        self.started = asyncio.Event()
        self.go_on = asyncio.Event()
        #: Makes the turn's task, as its first step does (``task_plan``).
        self.plan: Callable[[], Any] | None = None

    async def ainvoke(self, state: Any, cfg: dict[str, Any]) -> dict[str, Any]:
        from kazma_core.agent.tool_registry import get_tool_registry

        if self.plan is not None:
            await asyncio.to_thread(self.plan)
        while len(self.results) < self.most:
            result = await get_tool_registry().execute("file_read", {"path": "notes.txt"})
            self.results.append(result)
            if len(self.results) == 1:
                self.started.set()
                await self.go_on.wait()
            if self.until_left and _left(result):
                break
            await asyncio.sleep(0.02)
        return {"messages": [{"role": "assistant", "content": "done"}]}


def _runtime_task(world: SimpleNamespace, thread: str) -> None:
    with bind_scope(world.team, world.reem):
        threads.record_thread(thread, world.team, world.reem)
        led = world.ledgers.get_or_create(thread, tenant_id=world.team)
        led.task_id = f"task-{thread}"
        led.task_state = "running"
        led.goal = "read the notes, again and again"
        led.asker = world.reem
        assert world.ledgers.save(led)


def _task_row(world: SimpleNamespace, thread: str) -> Any:
    rows = world.ledgers.list_runtime_tasks(states=("running", "waiting", "stopped"), tenant_id=world.team)
    return next(r for r in rows if r.thread_id == thread)


async def _turn_then(world: SimpleNamespace, change: Callable[[], Any], *, listen: bool,
                     model: _LoopingModel) -> SimpleNamespace:
    """Run a turn of Reem's runtime task in the team; once its model made a
    call, *change* her place (in a thread, as a route does)."""
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn
    from kazma_core.bounded_cancel import cancel_and_wait
    from kazma_ui import runs_chat_turn
    from kazma_ui.active_turns import register_turn, unregister_turn

    thread = f"t-dep-{uuid4().hex[:10]}"
    # The task is made inside its turn: a record left running before a new
    # turn opens is a task whose turn is gone, and the turn ends it
    # (task_liveness).
    model.plan = lambda: _runtime_task(world, thread)
    stop = None
    if listen:
        from kazma_core.spaces import departure_ends

        stop = departure_ends.install(asyncio.get_running_loop())

    async def turn() -> Any:
        with bind_scope(world.team, world.reem):
            return await drive_turn(
                graph=model, thread_id=thread,
                graph_input={"messages": [{"role": "user", "content": "read my notes until I say stop"}]},
                config={"configurable": {"thread_id": thread}},
                surface=SurfaceProfile(name="telegram"), enforce_budget=False, wrap_workspace=False)

    task = asyncio.create_task(turn())
    register_turn(thread, task)
    try:
        await asyncio.wait_for(model.started.wait(), 10)
        before = len(model.results)
        await asyncio.to_thread(change)
        model.go_on.set()
        await asyncio.wait({task}, timeout=15)
        for _ in range(200):  # what the listener ends after the cancel
            row = await asyncio.to_thread(_task_row, world, thread)
            if not listen or (row.task_state == "stopped" and thread in runs_chat_turn._ended_turns()):
                break
            await asyncio.sleep(0.05)
        # Before the test's own cancel below.
        cancelled, finished = task.cancelled(), task.done() and not task.cancelled()
    finally:
        unregister_turn(thread, task)
        if stop is not None:
            stop()
        if not task.done():
            await cancel_and_wait(task, what="the test's turn")
    return SimpleNamespace(thread=thread, before=before, cancelled=cancelled, finished=finished,
                           row=await asyncio.to_thread(_task_row, world, thread))


@pytest.mark.parametrize("how", sorted(_CHANGES))
def test_their_next_tool_call_is_refused(world, how) -> None:
    model = _LoopingModel(until_left=True)
    ran = asyncio.run(_turn_then(world, lambda: _CHANGES[how](world), listen=False, model=model))
    assert not any(_left(r) for r in model.results[:ran.before]), "refused before they left"
    after = model.results[ran.before:]
    assert after and _left(after[-1]), f"the call after they were {how} ran: {after[-1:]}"
    assert ran.finished, "their turn did not end at the refusal"


def test_control_the_rule_of_before_runs_their_next_call(world, monkeypatch) -> None:
    monkeypatch.setattr(identity, "left_here", lambda *_a, **_k: False)
    model = _LoopingModel(until_left=True, most=6)
    ran = asyncio.run(_turn_then(world, lambda: _take_out(world), listen=False, model=model))
    assert len(model.results) > ran.before and not any(_left(r) for r in model.results)


@pytest.mark.parametrize("how", sorted(_CHANGES))
def test_the_listener_ends_their_task(world, how) -> None:
    from kazma_core.runs.text import ended_word
    from kazma_ui import runs_chat_turn

    model = _LoopingModel(until_left=False)
    ran = asyncio.run(_turn_then(world, lambda: _CHANGES[how](world), listen=True, model=model))
    assert ran.cancelled, "their turn ran on in the space"
    assert (ran.row.task_state, ran.row.stop_reason) == ("stopped", "asker_left")
    ended = runs_chat_turn._ended_turns()[ran.thread]
    assert ended.reason == "asker_left"
    english, arabic = ended_word("asker_left", "en"), ended_word("asker_left", "ar")
    assert "can no longer work in this space" in english and not _ARABIC.search(english)
    assert _ARABIC.search(arabic)
    assert all(_left(r) for r in model.results[ran.before:]), "a call after they left ran"


def test_control_without_the_listener_the_task_runs_on(world) -> None:
    model = _LoopingModel(until_left=False, most=8)
    ran = asyncio.run(_turn_then(world, lambda: _take_out(world), listen=False, model=model))
    assert ran.finished and not ran.cancelled and ran.row.task_state == "running"


# ── their chat-app chat ─────────────────────────────────────────────────


class _Telegram(BaseAdapter):
    name = "telegram"

    def __init__(self) -> None:
        super().__init__()
        self.delivered: list[str] = []
        self.down = False

    async def listen(self, queue, shutdown_event) -> None:  # pragma: no cover
        return None

    async def send(self, outbound: OutboundMessage) -> bool:
        if self.down:
            return False
        send_report.part_delivered()
        self.delivered.append(outbound.text)
        return True


def _manager(tmp_path: Path) -> tuple[GatewayManager, _Telegram, ChatOutbox]:
    telegram = _Telegram()
    manager = GatewayManager()
    manager.add_adapter(telegram)
    outbox = ChatOutbox(tmp_path / "chat_outbox.db")
    manager.set_outbox(outbox)
    return manager, telegram, outbox


def _send_in_her_turn(world: SimpleNamespace, manager: GatewayManager, text: str) -> bool:
    async def send() -> bool:
        with bind_scope(world.team, world.reem):
            return await manager.send(OutboundMessage(target_id=world.chat, text=text,
                                                      context_metadata={"chat_id": int(world.uid)}))
    return asyncio.run(send())


def _states(outbox: ChatOutbox) -> list[str]:
    conn = sqlite3.connect(outbox.path)
    try:
        return [r[0] for r in conn.execute("SELECT state FROM outbox ORDER BY created_at")]
    finally:
        conn.close()


@pytest.mark.parametrize("how", sorted(_CHANGES))
def test_the_answer_of_their_task_does_not_reach_their_chat(world, tmp_path, how) -> None:
    manager, telegram, _outbox = _manager(tmp_path)
    assert _send_in_her_turn(world, manager, "step one done")
    _CHANGES[how](world)
    sent = _send_in_her_turn(world, manager, "the long task's answer")
    assert not sent and telegram.delivered == ["step one done"], \
        "the answer reached a person no longer in the space"


def test_control_the_send_of_before_delivers_it(world, tmp_path, monkeypatch) -> None:
    from kazma_gateway import gateway

    monkeypatch.setattr(gateway, "_with_its_person", lambda outbound: outbound)
    with pytest.raises(AssertionError, match="no longer in the space"):
        test_the_answer_of_their_task_does_not_reach_their_chat(world, tmp_path, "taken_out")


def test_an_answer_waiting_in_the_outbox_is_dropped(world, tmp_path) -> None:
    manager, telegram, outbox = _manager(tmp_path)
    telegram.down = True
    assert not _send_in_her_turn(world, manager, "the long task's answer")
    assert _states(outbox) == ["pending"]
    telegram.down = False
    _take_out(world)
    due = outbox.claim_due
    outbox.claim_due = lambda: due(now=time.time() + 3600)  # type: ignore[method-assign]
    asyncio.run(manager._drain_outbox_once())
    assert telegram.delivered == [] and _states(outbox) == ["dropped"]


def test_a_reply_of_no_persons_work_is_unchanged(world, tmp_path) -> None:
    manager, telegram, _outbox = _manager(tmp_path)
    _take_out(world)
    assert asyncio.run(manager.send(OutboundMessage(target_id=world.chat, text="a notice",
                                                    context_metadata={"chat_id": int(world.uid)})))
    assert telegram.delivered == ["a notice"]


# ── disabled: pushes, approvals, sockets ────────────────────────────────


def _devices(world: SimpleNamespace, monkeypatch) -> None:
    from kazma_ui import push

    devices = [{"endpoint": "https://push.example/reem", "_account": world.reem},
               {"endpoint": "https://push.example/omar", "_account": world.omar},
               {"endpoint": "https://push.example/admin", "_account": OWNER_ACCOUNT_ID}]
    monkeypatch.setattr(push, "turn_complete_notifications_on", lambda: True)
    monkeypatch.setattr(push, "list_subscriptions", lambda: list(devices))
    monkeypatch.setattr(push, "ensure_vapid_keys", lambda: ("pub", "priv"))


def _endpoints(plan: Any) -> list[str]:
    return [s["endpoint"] for s in plan[1]] if plan else []


def test_a_disabled_person_is_pushed_nothing(world, monkeypatch) -> None:
    from kazma_ui import push

    _devices(world, monkeypatch)
    thread = f"t-push-{uuid4().hex[:8]}"
    threads.record_thread(thread, world.team, world.reem)
    card = {"asker": world.reem, "answered_by": [world.reem], "thread_id": thread, "tool": "file_write"}
    assert push._recipient(thread) == world.reem
    assert _endpoints(push._approval_plan(card)) == ["https://push.example/reem"]
    _disable(world)
    assert push._recipient(thread) is None, "a disabled person's finished turn was pushed to them"
    assert _endpoints(push._push_plan(thread)) == []
    assert push._approval_plan(card) is None, "a disabled person was pushed a card"


def test_a_person_taken_out_is_pushed_no_card(world, monkeypatch) -> None:
    from kazma_ui import push

    _devices(world, monkeypatch)
    thread = f"t-push-{uuid4().hex[:8]}"
    threads.record_thread(thread, world.team, world.reem)
    _take_out(world)
    card = {"asker": world.reem, "answered_by": [world.reem], "thread_id": thread, "tool": "file_write"}
    assert push._approval_plan(card) is None


def test_control_the_membership_of_before_pushes_a_disabled_person(world, monkeypatch) -> None:
    monkeypatch.setattr(identity, "may_act_here", identity.is_member)
    with pytest.raises(AssertionError, match="finished turn was pushed"):
        test_a_disabled_person_is_pushed_nothing(world, monkeypatch)


def _set_approvers(world: SimpleNamespace, *approvers: str) -> None:
    from kazma_core.spaces.approvals import APPROVERS_POLICY

    def change(reg: dict[str, Any]) -> None:
        reg.setdefault("policies", {}).setdefault(world.reem, {})[APPROVERS_POLICY] = list(approvers)

    identity.update_registry(change)


def test_a_disabled_approver_is_skipped_for_the_admin(world, monkeypatch) -> None:
    from kazma_core.spaces import approvals
    from kazma_ui import push

    _set_approvers(world, world.omar)
    assert approvals._answerers(world.team, world.reem).accounts == {world.omar}
    people.set_enabled(world.omar, False, by=OWNER_ACCOUNT_ID)
    found = approvals._answerers(world.team, world.reem)
    assert (found.accounts, found.why) == ({OWNER_ACCOUNT_ID}, "admin"), "a disabled approver was asked"
    assert approvals.approvers_now(world.reem) == frozenset({OWNER_ACCOUNT_ID})
    # Their own cards are still not theirs to skip (N4).
    with bind_scope(world.team, world.reem):
        assert approvals.standing_grant_refusal() == approvals.APPROVERS_DECIDE
    _devices(world, monkeypatch)
    card = {"asker": world.reem, "answered_by": [world.omar], "tool": "file_write"}
    assert push._approval_plan(card) is None, "a disabled approver was pushed a card"


def test_control_the_approvers_of_before_ask_a_disabled_one(world, monkeypatch) -> None:
    from kazma_core.spaces import approvals

    monkeypatch.setattr(approvals, "_answering_approvers", approvals._approvers)
    with pytest.raises(AssertionError, match="a disabled approver was asked"):
        test_a_disabled_approver_is_skipped_for_the_admin(world, monkeypatch)


def test_a_disabled_asker_and_owner_answer_nothing(world) -> None:
    from kazma_core.spaces import approvals

    assert approvals._answerers(world.team, world.reem).accounts == {world.reem}

    def owner(reg: dict[str, Any]) -> None:
        for m in reg["memberships"]:
            if m.get("account") == world.omar and m.get("space") == world.team:
                m["role"] = "owner"

    identity.update_registry(owner)
    assert set(approvals._answerers(world.team, None).accounts) == {OWNER_ACCOUNT_ID, world.omar}
    for person in (world.reem, world.omar):
        people.set_enabled(person, False, by=OWNER_ACCOUNT_ID)
    found = approvals._answerers(world.team, world.reem)
    assert (found.accounts, found.why) == ({OWNER_ACCOUNT_ID}, "admin"), "a disabled asker answers"
    assert approvals._answerers(world.team, None).accounts == {OWNER_ACCOUNT_ID}, "a disabled owner answers"


async def _socket_after(world: SimpleNamespace, change: Callable[[], Any]) -> int | None:
    from kazma_ui.live_connections import socket_watched

    class _Socket:
        closed: int | None = None

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.closed = code

    sock = _Socket()
    with socket_watched(world.reem, world.team, sock):
        await asyncio.to_thread(change)
        for _ in range(20):
            await asyncio.sleep(0.01)
    return sock.closed


def test_a_disabled_persons_sockets_close(world) -> None:
    assert asyncio.run(_socket_after(world, lambda: _disable(world))) == 4403


# ── the gate: every send or push recipient path asks the rule ───────────

#: The rule's own names (``kazma_core.spaces.identity``).
RULE = frozenset({"may_act_here", "_acts_in", "left_here"})

#: Each path that decides who is sent or pushed something of a person's
#: work, who answers for them, or whether their work goes on.
RECIPIENT_PATHS: dict[tuple[str, str], str] = {
    ("kazma-ui/kazma_ui/push.py", "_recipient"): "whose devices hear a finished turn",
    ("kazma-ui/kazma_ui/push.py", "_approval_plan"): "whose devices hear a waiting card",
    ("kazma-core/kazma_core/spaces/approvals.py", "_answerers"): "who answers a card",
    ("kazma-core/kazma_core/spaces/approvals.py", "_space_owners"): "which owners answer a card of no asker",
    ("kazma-core/kazma_core/spaces/chat_apps.py", "chat_is_the_askers"): "which chat a person's work reaches",
    ("kazma-gateway/kazma_gateway/gateway.py", "GatewayManager.send_result"): "a delivery receipt",
    ("kazma-gateway/kazma_gateway/gateway.py", "send_once"): "a send with an external retry owner",
    ("kazma-gateway/kazma_gateway/gateway.py", "GatewayManager.send"): "a chat-app reply sent now",
    ("kazma-gateway/kazma_gateway/gateway.py", "GatewayManager._drain_outbox_once"): "a reply that waited",
    ("kazma-core/kazma_core/spaces/features.py", "grants_here"): "each tool call of a running turn",
    ("kazma-core/kazma_core/spaces/threads.py", "_still_a_member"): "a turn's start",
    ("kazma-core/kazma_core/spaces/identity.py", "_active_pairs"): "who departs, and whose work ends",
}

#: The calls that send or push to a person, or pick their devices: any
#: function making one is a recipient path. ``_attempt`` is the gateway's
#: one try at a platform.
_SENDS = frozenset({"webpush", "list_subscriptions"})
_GATEWAY_SENDS = frozenset({"_attempt", "send_result"})

#: Calls of ``identity.is_member`` that ask about membership only, and why
#: it is not who may act.
MEMBERSHIP_ONLY: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/memory/forget_journal.py", "_still_a_member"):
        "a forget's replay keeps a current member's facts: a disabled member is still one and keeps theirs",
    ("kazma-ui/kazma_ui/space_binding.py", "space_for_request"):
        "a signed-in request's door: a disabled account holds no session (people.set_enabled ends them) "
        "and signs in to nothing, so membership is all that is left to ask there",
}


def _functions(tree: ast.Module) -> dict[str, ast.AST]:
    """The top-level functions and the methods of top-level classes, by
    qualified name."""
    out: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[f"{node.name}.{item.name}"] = item
    return out


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
        {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def asking(source: str) -> set[str]:
    """The functions of *source* that ask the rule, themselves or through a
    function of the same module that does."""
    funcs = _functions(ast.parse(source))
    refs = {q: _names(node) for q, node in funcs.items()}
    asks = {q for q, names in refs.items() if names & RULE}
    while True:
        short = {q.rsplit(".", 1)[-1] for q in asks}
        more = {q for q, names in refs.items() if q not in asks and names & short}
        if not more:
            return asks
        asks |= more


def senders(source: str, *, gateway: bool) -> set[str]:
    """The functions of *source* that send or push to a person (a call of
    :data:`_SENDS`, or in the gateway :data:`_GATEWAY_SENDS`), by the name
    of the outermost function holding the call."""
    wanted = _SENDS | (_GATEWAY_SENDS if gateway else frozenset())
    out: set[str] = set()
    for qual, node in _functions(ast.parse(source)).items():
        for call in ast.walk(node):
            if isinstance(call, ast.Call):
                func = call.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name in wanted and qual.rsplit(".", 1)[-1] != name:
                    out.add(qual)
    return out


def _sources() -> dict[str, str]:
    return {str(p.relative_to(ROOT)).replace("\\", "/"): p.read_text(encoding="utf-8")
            for p in product_sources() if p.exists() and str(p.relative_to(ROOT)).startswith("kazma-")}


def _missing_asks(sources: dict[str, str]) -> list[str]:
    found: list[str] = []
    for rel, text in sources.items():
        if not any(word in text for word in (*_SENDS, *_GATEWAY_SENDS)):
            continue
        asks = asking(text)
        for qual in sorted(senders(text, gateway=rel.startswith("kazma-gateway/")) - asks):
            found.append(f"{rel}: {qual} sends or pushes without asking who may act")
    return found


def _owner_of(tree: ast.Module, line: int) -> str:
    for qual, node in _functions(tree).items():
        if node.lineno <= line <= (node.end_lineno or node.lineno):
            return qual
    return "<module>"


def _membership_questions(sources: dict[str, str]) -> set[tuple[str, str]]:
    """Every place a product file calls (or hands on) ``identity.is_member``."""
    out: set[tuple[str, str]] = set()
    for rel, text in sources.items():
        if "is_member" not in text:
            continue
        own = rel.endswith("kazma_core/spaces/identity.py")
        lines = [line for line, _ in calls_without(text, "kazma_core.spaces.identity", "is_member", "_",
                                                   own=own)]
        tree = ast.parse(text)
        out |= {(rel, _owner_of(tree, line)) for line in lines}
    return out


def test_every_recipient_path_asks_who_may_act() -> None:
    sources = _sources()
    for (rel, qual), why in RECIPIENT_PATHS.items():
        assert qual in asking(sources[rel]), f"{rel}: {qual} ({why}) does not ask who may act"
    assert _missing_asks(sources) == []
    found = set().union(*(senders(text, gateway=rel.startswith("kazma-gateway/"))
                          for rel, text in sources.items() if rel.endswith(("push.py", "gateway.py"))))
    assert {"notify_push_approval", "notify_push_turn_complete", "GatewayManager.send",
            "GatewayManager.send_result", "send_once"} <= found, \
        "the gate reads no send"


def test_membership_alone_decides_nothing_but_what_is_declared() -> None:
    found = _membership_questions(_sources())
    assert found - set(MEMBERSHIP_ONLY) == set(), "ask identity.may_act_here, or declare why membership alone"
    assert set(MEMBERSHIP_ONLY) <= found, "a declared membership question is no longer in the code"


_OLD_RECIPIENT = '''
def _recipient(thread_id):
    from kazma_core.spaces import identity, threads
    record = threads.record_of(str(thread_id))
    space = threads.thread_home(str(thread_id))
    return record.opener if identity.is_member(record.opener, space) else None

def _push_plan(thread_id=None):
    person = _recipient(thread_id)
    return [s for s in list_subscriptions() if s.get("_account") == person]
'''

_PLANTED_PUSH = '''
def push_everyone(text):
    for sub in list_subscriptions():
        webpush(subscription_info=sub, data=text)
'''

_PLANTED_GATEWAY = '''
class Manager:
    async def send_fast(self, outbound):
        return await self._attempt(self.adapter, outbound)

    async def _attempt(self, adapter, outbound):
        return await adapter.send(outbound)
'''

_PLANTED_MEMBER = '''
from kazma_core.spaces.identity import is_member

def deliver_to(person, space):
    return is_member(person, space)
'''


def test_negative_controls_the_gate_finds_each_planted_path() -> None:
    # The push of before asked membership only.
    assert "_recipient" not in asking(_OLD_RECIPIENT) and "_push_plan" not in asking(_OLD_RECIPIENT)
    assert _missing_asks({"kazma-ui/kazma_ui/push.py": _OLD_RECIPIENT})
    # A new push, a new gateway send, a new membership question.
    assert _missing_asks({"kazma-ui/kazma_ui/rogue.py": _PLANTED_PUSH}) == [
        "kazma-ui/kazma_ui/rogue.py: push_everyone sends or pushes without asking who may act"]
    assert _missing_asks({"kazma-gateway/kazma_gateway/rogue.py": _PLANTED_GATEWAY}) == [
        "kazma-gateway/kazma_gateway/rogue.py: Manager.send_fast sends or pushes without asking who may act"]
    assert _membership_questions({"kazma-ui/kazma_ui/rogue.py": _PLANTED_MEMBER}) == {
        ("kazma-ui/kazma_ui/rogue.py", "deliver_to")}
    # Asking through a function of the same module counts.
    asked = _PLANTED_PUSH.replace("for sub", "if not may_act_here('p', 's'):\n        return\n    for sub")
    assert _missing_asks({"kazma-ui/kazma_ui/rogue.py": asked}) == []
