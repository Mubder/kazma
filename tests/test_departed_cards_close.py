"""A departed person's approval cards are closed at once as denied, and no
answer resumes their turn (2026-12).

Reem's turn waits on an approval card in a shared space; then she may no
longer act there (disabled, taken out, deleted).

* **Nobody's answer resumes it.** The admin, who is shown such a card, could
  Approve it, and the turn resumed as Reem -- every tool refused, every model
  call made. Now the approve route refuses the admin's Approve and Deny alike
  before anything is recorded (409 ``asker_left``, in the reader's language
  from the catalog, naming her), and Kazma closes the card as denied; the one
  decision writer refuses every surface's answer the same way, a chat app's
  press is told in its words, and a swarm request of hers is decided by no
  press either.
* **Closed at once.** Her departure closes her open cards first, as a denial
  nobody pressed (``departed_cards.DEPARTED_ACTOR``): the gate row ``deny``
  with ``ended_reason`` ``asker_left``, the journal's frame ``denied``. The
  approval watchdog closes any it finds on its first pass -- a long task's
  card it used to park for up to ``approval_wait_hours`` -- and ends the turn
  with a line saying why.

Controls: the rule of before (no resume check) lets the admin's Approve run
the turn as Reem; the watchdog of before parks her long task's card; the
departure of before leaves her card ``not_needed`` by nobody. The gates read
every decision writer and the watchdog's order from the source, each with a
planted control.
"""

from __future__ import annotations

import ast
import asyncio
import secrets
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.spaces import approvals, identity, people, scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope

from tests._keyword_gate import ROOT, product_sources
from tests.test_approvals_reach_the_asker import (  # noqa: F401 -- team is the shared fixture
    _as,
    _card,
    _state,
    chat_paused,
    team,
)

pytestmark = pytest.mark.real_features

DEPARTURES = ("disabled", "taken_out", "deleted")
ADMIN = {"source": "secret", "role": "admin", "username": "owner"}
#: Who closes a departed person's card (``departed_cards.DEPARTED_ACTOR``):
#: written out, so the test reads the old code's behaviour, not its imports.
DEPARTED = "kazma:asker_left"


def test_the_closer_is_named_as_the_tests_read_it() -> None:
    from kazma_ui.departed_cards import DEPARTED_ACTOR, REASON

    assert (DEPARTED_ACTOR, REASON) == (DEPARTED, "asker_left")


def _depart(team: Any, how: str) -> None:
    reem = team.accounts["reem"]
    if how == "disabled":
        people.set_enabled(reem, False, by=OWNER_ACCOUNT_ID)
    elif how == "taken_out":
        people.remove_member(team.space, reem, by=OWNER_ACCOUNT_ID)
    elif how == "deleted":
        people.delete_person(reem, by=OWNER_ACCOUNT_ID)
    else:
        raise AssertionError(how)


def _wait(predicate: Any, *, rounds: int = 300) -> None:
    for _ in range(rounds):
        if predicate():
            return
        time.sleep(0.01)


class _ClosableGraph:
    """A paused checkpoint that takes the turn's written end."""

    nodes = {"respond": object(), "supervisor": object()}
    checkpointer = object()

    def __init__(self, paused: Any) -> None:
        self.snapshot = paused.snapshot
        self.written: list[dict[str, Any]] = []

    async def aget_state(self, _config: Any) -> Any:
        return self.snapshot

    async def aupdate_state(self, _config: Any, update: dict[str, Any], as_node: str = "") -> None:
        self.written.append(update)
        self.snapshot = SimpleNamespace(next=(), tasks=[], values={**self.snapshot.values, **update})


def _closed_as_denied(gates: Any, gate_id: str) -> bool:
    row = gates.gate_for(gate_id)
    return (row is not None and row.state == "settled" and row.decision == "deny"
            and row.actor == DEPARTED and row.ended_reason == "asker_left")


def _press(world: Any, team: Any, action: str) -> Any:
    team.principals["admin"] = ADMIN
    return world.client.post(f"/api/approve/{world.thread}",
                             json={"action": action, "interrupt_id": world.gate, "scope": "once"},
                             headers=_as(team, "admin"))


# ── 3. nobody's answer resumes a departed person's card ─────────────────


@pytest.mark.parametrize("how", DEPARTURES)
@pytest.mark.parametrize("action", ["approve", "deny"])
def test_the_admins_answer_is_refused_and_the_card_closed(team, how, action) -> None:
    with chat_paused(team) as world:
        graph = _ClosableGraph(world.hitl_state["graph"])
        world.hitl_state["graph"] = graph
        _depart(team, how)
        got = _press(world, team, action)
        assert got.status_code == 409, got.text
        body = got.json()
        assert body["code"] == "asker_left" and body["hitl_state"] == "settled", body
        assert "can no longer act in this space" in body["error"], body
        if how != "deleted":
            assert "reem-s205" in body["error"], body
        _wait(lambda: graph.written and _closed_as_denied(world.gates, world.gate))
        assert world.resumed == [], "nothing resumed, as Reem or anyone"
        assert _closed_as_denied(world.gates, world.gate), world.gates.gate_for(world.gate)
        [end] = graph.written
        assert "can no longer act in this space" in end["messages"][-1]["content"] and end["turn_failed"]


def test_the_refusal_is_said_in_arabic(team, monkeypatch) -> None:
    from kazma_ui import i18n

    monkeypatch.setattr(i18n, "current_language", lambda: "ar")
    with chat_paused(team) as world:
        world.hitl_state["graph"] = _ClosableGraph(world.hitl_state["graph"])
        _depart(team, "disabled")
        body = _press(world, team, "approve").json()
    assert body["code"] == "asker_left"
    assert "لم يعد قادرًا على العمل في هذه المساحة" in body["error"] and "reem-s205" in body["error"], body


def test_control_with_no_resume_check_the_admins_approve_runs_her_turn(team, monkeypatch) -> None:
    """The rule of before: the admin answers a departed person's card, and
    the turn resumes as her."""
    monkeypatch.setattr(approvals, "resume_refusal", lambda *_a, **_k: None)
    with chat_paused(team) as world:
        _depart(team, "disabled")
        got = _press(world, team, "approve")
        assert got.status_code == 200, got.text
        _wait(lambda: world.resumed)
    assert world.resumed == [(team.space, team.accounts["reem"])]


def test_control_a_person_who_still_acts_answers_her_own_card(team) -> None:
    with chat_paused(team) as world:
        got = world.client.post(f"/api/approve/{world.thread}",
                                json={"action": "approve", "interrupt_id": world.gate, "scope": "once"},
                                headers=_as(team, "reem"))
        assert got.status_code == 200, got.text
        _wait(lambda: world.resumed)
    assert world.resumed == [(team.space, team.accounts["reem"])]


@pytest.mark.parametrize("how", DEPARTURES)
def test_the_one_decision_writer_refuses_every_surface(team, how) -> None:
    """The backstop every surface writes through (a chat app's button too):
    a person's answer on a departed person's card is refused, nothing is
    recorded."""
    from kazma_ui.hitl_decision import GateNotYours, record_gate_decision

    with chat_paused(team) as world:
        _depart(team, how)
        with bind_scope(team.space, OWNER_ACCOUNT_ID), pytest.raises(GateNotYours) as refused:
            asyncio.run(record_gate_decision(world.thread, decision="approved", actor="web:owner",
                                             payload=world.card, interrupt_id=world.gate, require_durable=True))
        assert refused.value.code == "asker_left"
        assert refused.value.whose.asker == team.accounts["reem"]
        assert _state(world.gates, world.gate) == "pending"


def test_control_with_spaces_off_the_writer_asks_nothing_more(team, monkeypatch) -> None:
    from kazma_ui.hitl_decision import record_gate_decision

    with chat_paused(team) as world:
        _depart(team, "disabled")
        monkeypatch.setattr(scope, "_enforced", False)
        monkeypatch.setattr(identity, "read_registry",
                            lambda: pytest.fail("the identity store was read with Spaces off"))
        asyncio.run(record_gate_decision(world.thread, decision="approved", actor="web:owner",
                                         payload=world.card, interrupt_id=world.gate, require_durable=True))
        assert _state(world.gates, world.gate) != "pending"


def _press_in_a_chat_app(team: Any, monkeypatch: Any) -> tuple[list[str], str, list[Any]]:
    """The owner's ``/hitl approve`` on a card of Reem's in the owner's
    space, where she may not act (a card of a person who left it)."""
    from unittest.mock import AsyncMock

    from kazma_core.safety import hitl_gates
    from kazma_core.sessions.directory import record_thread_owner
    from kazma_gateway.agent_handler import hitl
    from kazma_gateway.gateway import IncomingMessage
    from kazma_ui import hitl_timeout
    from kazma_ui.hitl_gate_bridge import gate_pending_from_payload

    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:42")
    closed: list[Any] = []

    async def _close_now(graph, thread_id, whose, payload, interrupt_id):
        closed.append(whose)

    monkeypatch.setattr(hitl_timeout, "close_departed_card_now", _close_now, raising=False)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        hitl_gates.set_db_path_for_tests(str(Path(tmp) / "hitl_gates.db"))
        try:
            thread = f"telegram-{secrets.token_hex(4)}"
            threads.record_thread(thread, OWNER_SPACE_ID, OWNER_ACCOUNT_ID)
            record_thread_owner(thread, "telegram:42")
            card = {**_card(OWNER_SPACE_ID, team.accounts["reem"]), "thread_id": thread, "interrupt_id": "i-gw"}
            asyncio.run(gate_pending_from_payload(card, session_id=""))

            async def pending(*_a: Any) -> dict[str, Any]:
                return card

            monkeypatch.setattr(hitl, "_check_graph_interrupt", pending)
            monkeypatch.setattr(hitl, "_approval_card_is_stale", lambda *_a: False)
            sent: list[str] = []

            async def send(message: Any) -> bool:
                sent.append(str(message.text))
                return True

            manager = SimpleNamespace(send=send)
            store = SimpleNamespace(get=AsyncMock(return_value={}))
            graph = SimpleNamespace(aget_state=AsyncMock(), ainvoke=AsyncMock(), astream=AsyncMock())
            msg = IncomingMessage("telegram", "telegram:42", f"/hitl approve {thread}~i-gw",
                                  context_metadata={"chat_id": 42})

            async def decide() -> None:
                with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
                    try:
                        await hitl._handle_hitl_resume(msg, graph, {}, thread, store, manager)
                    except Exception:  # noqa: BLE001 -- the resume after a decision is not under test
                        pass

            asyncio.run(decide())
            return sent, _state(hitl_gates, "i-gw"), closed
        finally:
            hitl_gates.set_db_path_for_tests(None)


def test_a_chat_app_press_is_refused_in_its_words_and_the_card_closed(team, monkeypatch) -> None:
    sent, gate, closed = _press_in_a_chat_app(team, monkeypatch)
    assert any("can no longer act in this space" in text and "reem-s205" in text for text in sent), sent
    assert any("لم يعد قادرًا" in text for text in sent), "said in both languages when the card has none"
    assert gate == "pending", "nothing recorded by the press: Kazma closes it"
    assert [w.asker for w in closed] == [team.accounts["reem"]]


def test_control_a_chat_app_press_without_the_check_approves_it(team, monkeypatch) -> None:
    from kazma_gateway.agent_handler import hitl

    async def _never(_whose: Any) -> None:
        return None

    monkeypatch.setattr(hitl, "_departed_refusal", _never)
    monkeypatch.setattr(approvals, "resume_refusal", lambda *_a, **_k: None)
    sent, gate, closed = _press_in_a_chat_app(team, monkeypatch)
    assert gate != "pending" and closed == [], (sent, gate)


def test_the_chat_app_words_are_the_catalogs_in_both_languages() -> None:
    from kazma_gateway.agent_handler import hitl
    from kazma_ui.i18n import TRANSLATIONS

    for key in ("gateway.hitl.asker_left", "chat.approve_asker_left", "swarm.approval.asker_left"):
        entry = TRANSLATIONS[key]
        assert entry.get("en") and entry.get("ar") and entry["en"] != entry["ar"], key
    whose = SimpleNamespace(asker="nobody-here", space_id=OWNER_SPACE_ID)
    english = asyncio.run(hitl._asker_left_words(whose, "asker_left", "en"))
    arabic = asyncio.run(hitl._asker_left_words(whose, "asker_left", "ar"))
    assert "can no longer act" in english and "nobody-here" in english
    assert "لم يعد قادرًا" in arabic and "nobody-here" in arabic


# ── 2. closed at once: the departure, and the watchdog's first pass ─────


@pytest.mark.parametrize("how", DEPARTURES)
def test_the_departure_closes_her_cards_first_as_denied(team, how, monkeypatch) -> None:
    from kazma_core.spaces import departure_ends
    from kazma_ui import delivery

    frames: list[dict[str, Any]] = []

    class _Broker:
        async def emit(self, _thread: str, frame: dict[str, Any]) -> None:
            frames.append(frame)

    monkeypatch.setattr(delivery, "get_turn_broker", lambda: _Broker())
    with chat_paused(team) as world:
        _depart(team, how)
        ended = asyncio.run(departure_ends._end_their_work(team.accounts["reem"], team.space))
        assert ended.get("cards") == 1, ended
        assert _closed_as_denied(world.gates, world.gate), world.gates.gate_for(world.gate)
        assert world.resumed == []
    assert any(f.get("type") == "hitl" and f["data"]["state"] == "denied" and f["data"]["actor"] == DEPARTED
               for f in frames), frames


def test_control_the_departure_of_before_left_it_not_needed(team, monkeypatch) -> None:
    from kazma_core.spaces import departure_ends

    async def _none(_account: str, _space: str) -> int:
        return 0

    monkeypatch.setattr(departure_ends, "_cards", _none)
    with chat_paused(team) as world:
        _depart(team, "disabled")
        asyncio.run(departure_ends._end_their_work(team.accounts["reem"], team.space))
        row = world.gates.gate_for(world.gate)
        assert row.decision == "not_needed" and not _closed_as_denied(world.gates, world.gate), row


@pytest.fixture
def runtime_on(tmp_path):
    from kazma_core.agent import task_ledger
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    was = store.get(TASK_RUNTIME_ENABLED_KEY, None)
    store.set(TASK_RUNTIME_ENABLED_KEY, True, "agent")
    ledgers = task_ledger.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        yield ledgers
    finally:
        task_ledger.reset_ledger_store()
        if was is None:
            store.delete(TASK_RUNTIME_ENABLED_KEY)
        else:
            store.set(TASK_RUNTIME_ENABLED_KEY, was, "agent")


def _reems_long_task(team: Any, ledgers: Any, thread_id: str) -> None:
    with bind_scope(team.space, team.accounts["reem"]):
        led = ledgers.get_or_create(thread_id)
        led.task_id, led.task_state, led.goal = f"task-{thread_id}", "running", "Write my notes"
        led.asker, led.task_created_at = team.accounts["reem"], time.time() - 3600
        led.origin = {"platform": "web"}
        assert ledgers.save(led)


def _one_pass(world: Any, graph: Any, monkeypatch: Any) -> None:
    """One pass of the real approval watchdog over the registry, its card
    seen long ago (past the 300 s timeout, inside the day a long task's card
    is parked for)."""
    from kazma_core.safety import hitl
    from kazma_ui import hitl_timeout

    calls = iter([False, False])
    monkeypatch.setattr(hitl_timeout, "is_shutting_down", lambda: next(calls, True))
    monkeypatch.setattr(hitl_timeout, "_SCAN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(hitl, "get_hitl_config", lambda: {
        "enabled": True, "approval_timeout_seconds": 300, "auto_deny_on_timeout": True})
    hitl_timeout._first_seen.clear()
    hitl_timeout._first_seen[world.thread] = time.monotonic() - 3600
    asyncio.run(hitl_timeout._watchdog_loop(lambda: graph, lambda: object()))


@pytest.mark.parametrize("how", DEPARTURES)
def test_the_watchdog_closes_her_long_tasks_card_at_once_not_parked(team, runtime_on, how, monkeypatch) -> None:
    with chat_paused(team) as world:
        _reems_long_task(team, runtime_on, world.thread)
        graph = _ClosableGraph(world.hitl_state["graph"])
        _depart(team, how)
        _one_pass(world, graph, monkeypatch)
        assert _closed_as_denied(world.gates, world.gate), world.gates.gate_for(world.gate)
        assert world.resumed == []
        [end] = graph.written
        assert "can no longer act in this space" in end["messages"][-1]["content"]
        led = runtime_on.active_for(world.thread)
        assert led.task_state == "stopped" and led.stop_reason == "asker_left", (led.task_state, led.stop_reason)


def test_control_the_watchdog_of_before_parks_her_card(team, runtime_on, monkeypatch) -> None:
    from kazma_ui import hitl_timeout

    async def _keep(_graph: Any, pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return pending

    monkeypatch.setattr(hitl_timeout, "_close_departed_cards", _keep)
    with chat_paused(team) as world:
        _reems_long_task(team, runtime_on, world.thread)
        graph = _ClosableGraph(world.hitl_state["graph"])
        _depart(team, "disabled")
        _one_pass(world, graph, monkeypatch)
        assert _state(world.gates, world.gate) == "pending", "parked, for up to approval_wait_hours"
        assert runtime_on.active_for(world.thread).task_state == "waiting"


def test_control_the_card_of_a_person_who_acts_times_out_as_before(team, monkeypatch) -> None:
    """Her card is not closed as a departed person's: the timeout denies it
    and her turn goes on, as her."""
    from kazma_core.safety.hitl_gates import TIMEOUT_ACTOR
    from kazma_ui import hitl_timeout

    with chat_paused(team) as world:
        graph = _ClosableGraph(world.hitl_state["graph"])
        _one_pass(world, graph, monkeypatch)
        hitl_timeout._first_seen.clear()
        _wait(lambda: world.resumed)
        row = world.gates.gate_for(world.gate)
        assert row.actor == TIMEOUT_ACTOR and not _closed_as_denied(world.gates, world.gate), row
        assert graph.written == []
    assert world.resumed == [(team.space, team.accounts["reem"])]


# ── a swarm request of hers ─────────────────────────────────────────────


def test_a_swarm_request_of_hers_is_decided_by_no_press_and_denied_by_kazma(team) -> None:
    from kazma_core.swarm import shared_approvals
    from kazma_ui.departed_cards import DEPARTED_ACTOR, close_other_card

    request = f"swarm-{secrets.token_hex(6)}"
    shared_approvals.open_request(request, tool="file_write", args="{}", deadline=time.time() + 60,
                                  space=team.space, asker=team.accounts["reem"])
    try:
        assert shared_approvals.departed_refusal(request) is None
        _depart(team, "disabled")
        assert shared_approvals.departed_refusal(request) == "asker_left"
        assert shared_approvals.decide_from_web(request, True, actor="owner") is False
        assert shared_approvals.get(request)["status"] == "pending"
        assert asyncio.run(close_other_card("swarm_bus", request)) is True
        row = shared_approvals.get(request)
        assert row["status"] == "denied" and row["actor"] == DEPARTED_ACTOR, row
    finally:
        shared_approvals.close(request)


def test_a_swarm_gate_whose_request_is_gone_is_closed_too(team) -> None:
    """A restart ended her worker: no request waits on the gate row any more.
    The watchdog takes her card out of its orphan sweep, so it is closed here
    -- left pending, nothing would ever close it."""
    from kazma_core.safety import hitl_gates
    from kazma_core.safety.hitl_gates import GateRow
    from kazma_ui.departed_cards import close_other_card

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        hitl_gates.set_db_path_for_tests(str(Path(tmp) / "hitl_gates.db"))
        try:
            gate = f"swarm-{secrets.token_hex(6)}"
            hitl_gates.register_gate(GateRow(gate_id=gate, thread_id="task-1", tool="file_write",
                                             mechanism="swarm_bus", tenant_id=team.space,
                                             asker=team.accounts["reem"]))
            _depart(team, "disabled")
            assert asyncio.run(close_other_card("swarm_bus", gate)) is True
            assert _closed_as_denied(hitl_gates, gate), hitl_gates.gate_for(gate)
            # Answered meanwhile (a request still there, decided): it stands.
            other = f"swarm-{secrets.token_hex(6)}"
            hitl_gates.register_gate(GateRow(gate_id=other, thread_id="task-2", tool="file_write",
                                             mechanism="swarm_bus", tenant_id=team.space,
                                             asker=team.accounts["reem"]))
            from kazma_core.swarm import shared_approvals

            shared_approvals.open_request(other, tool="file_write", args="{}", deadline=time.time() + 60,
                                          space=team.space, asker=team.accounts["reem"])
            shared_approvals.resolve(other, True, actor="owner", platform="web")
            try:
                assert asyncio.run(close_other_card("swarm_bus", other)) is False
                assert hitl_gates.gate_for(other).state == "pending", "the worker records what was decided"
            finally:
                shared_approvals.close(other)
        finally:
            hitl_gates.set_db_path_for_tests(None)


# ── the gates ───────────────────────────────────────────────────────────

#: A person's answer reaches a card through these: each caller asks the one
#: rule of who may no longer be resumed, or is declared Kazma's own.
DECIDERS = frozenset({"claim_gate", "claim_gate_async", "resolve_sampling_hitl"})
#: The names that ask it: the rule, and the helpers that hand it on.
ASKS = frozenset({"resume_refusal", "_departed_card", "_departed_refusal", "departed_refusal"})
#: The functions that decide a card that is no person's answer, with why.
KAZMA_DECIDES = {
    "kazma-core/kazma_core/swarm/checkpoint_manager.py": "a pipeline checkpoint's own work records its outcome",
    "kazma-core/kazma_core/swarm/safety.py": "the bus owner records the outcome a press decided",
    "kazma-ui/kazma_ui/hitl_gate_bridge.py": "the decision writer's own claim (record_gate_decision asks first)",
    "kazma-ui/kazma_ui/departed_cards.py": "Kazma closing a departed person's card as denied",
}


def _calls(node: ast.AST) -> set[str]:
    """The functions *node* calls or hands on to be called
    (``asyncio.to_thread(resume_refusal, ...)``): every name it reads."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            out.add(n.id)
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
            out.add(n.attr)
    return out


def deciders_that_do_not_ask(source: str) -> list[str]:
    """The functions of *source* that hand an answer to a decider and never
    ask whether its asker may still be resumed."""
    tree = ast.parse(source)
    found = []
    for func in ast.walk(tree):
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            called = _calls(func)
            if called & DECIDERS and not called & ASKS:
                found.append(func.name)
    return found


def test_every_place_a_person_decides_a_card_asks_the_rule() -> None:
    unasked: dict[str, list[str]] = {}
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith("kazma-") or rel.endswith("hitl_gates.py"):
            continue
        text = path.read_text(encoding="utf-8")
        if not any(name in text for name in DECIDERS):
            continue
        names = deciders_that_do_not_ask(text)
        if names:
            unasked[rel] = names
    assert set(unasked) == set(KAZMA_DECIDES), unasked


def test_the_one_decision_writer_and_the_swarms_press_ask_it() -> None:
    writer = (ROOT / "kazma-ui/kazma_ui/hitl_decision.py").read_text(encoding="utf-8")
    swarm = (ROOT / "kazma-core/kazma_core/swarm/shared_approvals.py").read_text(encoding="utf-8")
    for source, name in ((writer, "record_gate_decision"), (swarm, "_resolve_reported")):
        func = next(n for n in ast.walk(ast.parse(source))
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
        assert _calls(func) & ASKS, name


def test_control_a_planted_decider_that_does_not_ask_is_found() -> None:
    planted = (
        "async def decide_bridge(gate, actor):\n"
        "    await claim_gate_async(gate, 'approve', actor)\n"
        "async def decide_asked(gate, whose, actor):\n"
        "    if await _departed_card(whose):\n"
        "        return\n"
        "    await claim_gate_async(gate, 'approve', actor)\n"
    )
    assert deciders_that_do_not_ask(planted) == ["decide_bridge"]


def _order_in(source: str, function: str) -> list[str]:
    func = next(n for n in ast.walk(ast.parse(source))
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == function)
    names = [(n.lineno, n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))
             for n in ast.walk(func) if isinstance(n, ast.Call)]
    return [name for _line, name in sorted(names)]


def watchdog_closes_departed_first(source: str) -> bool:
    """Whether the watchdog's loop closes departed people's cards before it
    parks or times out any card."""
    order = _order_in(source, "_watchdog_loop")
    first = {name: order.index(name) for name in reversed(order)}
    return ("_close_departed_cards" in first
            and all(first["_close_departed_cards"] < first.get(name, 10**9)
                    for name in ("_handle_task_approval_window", "_time_out")))


def test_the_watchdog_closes_departed_cards_before_parking_or_timing_out() -> None:
    source = (ROOT / "kazma-ui/kazma_ui/hitl_timeout.py").read_text(encoding="utf-8")
    assert watchdog_closes_departed_first(source)


def test_control_a_planted_watchdog_that_parks_first_is_found() -> None:
    planted = (
        "async def _watchdog_loop(graph_getter, checkpointer_getter):\n"
        "    for item in pending:\n"
        "        action = await _handle_task_approval_window(tid, item, age_s=age)\n"
        "    pending = await _close_departed_cards(graph, pending)\n"
    )
    assert not watchdog_closes_departed_first(planted)


def test_the_departure_closes_cards_before_its_other_parts() -> None:
    source = (ROOT / "kazma-core/kazma_core/spaces/departure_ends.py").read_text(encoding="utf-8")
    func = next(n for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "_end_their_work")
    parts = [elt.elts[0].value for n in ast.walk(func) if isinstance(n, ast.Tuple)
             for elt in n.elts if isinstance(elt, ast.Tuple) and elt.elts
             and isinstance(elt.elts[0], ast.Constant)]
    assert parts and parts[0] == "cards", parts
