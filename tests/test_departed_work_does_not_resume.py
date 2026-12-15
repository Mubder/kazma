"""A person who may no longer act in a space has no work resume there at a
start, and is asked about nothing (2026-12).

The start-up pass (``kazma_ui.turn_resume``) and the approval watchdog asked
membership alone whether a turn goes on as its asker. A disabled person is
still a member: their cut turn and their running long task went on at a
start, every tool refused and every model call run. And a task of someone
who had left, cut while a send was under way, was parked first and its
question sent to their chat; the stop for one who left came after, and was
never reached. A task waiting on its person was never looked at.

Now every one of them asks the one rule (``identity.left_here``, through
``identity.asker_left``): taken out, gone, disabled, deleted, or the space
being erased. Such a person's task is stopped ``asker_left`` first, whatever
else it is -- running or waiting, with a started effect or not -- with its
child runs, as their departure ends it, and nobody is asked.

Real identity store, ledger, effect journal and thread records; the graph is
a stand-in whose checkpoint says the turn is half way, and the drive that
would run a turn is a stand-in that says it ran.

Controls: the same person still enabled and in the space has the task
continued, parked and asked (in the goal's language, English or Arabic); and
with Spaces off nothing is read and the task goes on as before.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from kazma_ui.i18n import t

_EN_GOAL = "Email the signed contract to the supplier"
_AR_GOAL = "أرسل العقد الموقّع إلى المورّد بالبريد"


@dataclass
class _FakeSnap:
    values: dict[str, Any]
    next: tuple[str, ...] = ("supervisor",)
    tasks: tuple[Any, ...] = ()


class _FakeGraph:
    def __init__(self, snaps: dict[str, _FakeSnap]) -> None:
        self._snaps = snaps

    async def aget_state(self, cfg: dict[str, Any]) -> _FakeSnap | None:
        return self._snaps.get(str((cfg.get("configurable") or {}).get("thread_id") or ""))


class _NoCheckpoints:
    async def alist(self, *_a: Any, **_kw: Any):
        if False:
            yield None


@pytest.fixture
def team(tmp_path, monkeypatch):
    """Spaces enforced; Reem a member of the shared space Team; the runtime
    on, its stores here; a fake chat-app send backend."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.security.vault import reset_posture_cache
    from kazma_core.spaces import identity, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from kazma_core.tools import send_message as sm
    from kazma_ui import turn_resume as tr

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    monkeypatch.setattr(scope, "_enforced", True)
    cs_mod.get_config_store().delete(identity.REGISTRY_KEY)
    reem = people.create_person("Reem", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    space = people.create_shared_space("Team", by=OWNER_ACCOUNT_ID)["id"]
    people.add_member(space, reem, by=OWNER_ACCOUNT_ID)
    sent: list[tuple[str, str]] = []

    async def _send(target_id: str, text: str, **_kw: Any) -> str:
        sent.append((target_id, text))
        return f"sent:{target_id}"

    monkeypatch.setitem(sm._message_backends, "telegram", _send)
    continued: list[str] = []

    async def _continue(graph: Any, turn: Any, *, drive: Any = None):
        continued.append(turn.thread_id)
        return True, "The turn continues."

    monkeypatch.setattr(tr, "_continuer", _continue)  # the gateway is ready
    tr._left.clear()
    try:
        yield {"space": space, "reem": reem, "store": store, "sent": sent, "continued": continued,
               "stub_continue": _continue, "tmp": tmp_path}
    finally:
        tr._left.clear()
        cs_mod.get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _depart(team: dict[str, Any], how: str) -> None:
    from kazma_core.spaces import identity, people
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    if how == "disabled":
        people.set_enabled(team["reem"], False, by=OWNER_ACCOUNT_ID)
    elif how == "taken_out":
        people.remove_member(team["space"], team["reem"], by=OWNER_ACCOUNT_ID)
    elif how == "deleted":
        people.delete_person(team["reem"], by=OWNER_ACCOUNT_ID)
    elif how == "space_erasing":
        def _erasing(reg: dict[str, Any]) -> None:
            reg["spaces"][team["space"]]["erasing_at"] = "2026-12-10T00:00:00+00:00"

        identity.update_registry(_erasing)
    else:
        raise AssertionError(how)


def _reems_task(team: dict[str, Any], thread_id: str, *, goal: str = _EN_GOAL, state: str = "running",
                waiting_on: dict[str, Any] | None = None) -> Any:
    from kazma_core.spaces import threads
    from kazma_core.spaces.scope import bind_scope

    store = team["store"]
    threads.record_thread(thread_id, team["space"], team["reem"])
    with bind_scope(team["space"], team["reem"]):
        led = store.get_or_create(thread_id)
        led.task_id, led.task_state, led.goal = f"task-{thread_id}", state, goal
        led.asker, led.task_created_at = team["reem"], 100.0
        led.waiting_on = dict(waiting_on or {})
        led.origin = {"platform": "telegram", "chat": f"telegram:{thread_id}"}
        led.budget = {"preset": "standard", "max_active_s": 3600}
        assert store.save(led)
    return led


def _row(team: dict[str, Any], thread_id: str) -> Any:
    """The record as it stands (a read that binds nothing: the test's own)."""
    return team["store"].active_for(thread_id)


async def _start(tids: list[str]) -> int:
    from kazma_ui import turn_resume as tr

    graph = _FakeGraph({tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"}) for tid in tids})
    return await tr.resume_cut_turns(lambda: graph, lambda: _NoCheckpoints(), delay_s=0.0)


# ── a disabled (or departed) person's running task does not go on ───────


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["disabled", "taken_out", "deleted", "space_erasing"])
async def test_a_running_task_of_one_who_may_no_longer_act_is_stopped_at_start(team, monkeypatch, how):
    from kazma_core.tools import research_session as rs
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    from kazma_core.spaces.scope import bind_scope

    tid = f"t-run-{how}"
    led = _reems_task(team, tid)
    with bind_scope(team["space"], team["reem"]):
        session = rs.create_session("supplier terms")
        with_child = team["store"].active_for(tid)
        with_child.upsert_child_run("research", session.id, "running", stop_gen=int(led.stop_gen or 0))
        assert team["store"].save(with_child)
    _depart(team, how)

    assert await _start([tid]) == 0
    assert team["continued"] == [], f"a {how} person's task must not go on at a start"
    stopped = _row(team, tid)
    assert stopped.task_state == "stopped" and stopped.stop_reason == "asker_left"
    assert any(c.get("id") == session.id and c.get("state") == "cancelled" for c in stopped.child_runs), \
        "its research must not run on either"
    assert team["sent"] == []


@pytest.mark.asyncio
async def test_the_same_running_task_goes_on_while_its_person_acts(team, monkeypatch):
    """The control: Reem still enabled and in the space."""
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    _reems_task(team, "t-run-here")
    assert await _start(["t-run-here"]) == 1
    assert team["continued"] == ["t-run-here"]
    assert _row(team, "t-run-here").task_state == "running"


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["web", "telegram"])
async def test_a_disabled_persons_cut_turn_is_not_continued(team, monkeypatch, platform):
    """A cut turn's Continue (the start pass, or the owner's button) goes on
    as its asker only while they may act: a disabled person's does not."""
    from kazma_core.spaces import threads
    from kazma_ui import turn_resume as tr

    tid = f"t-cut-{platform}"
    threads.record_thread(tid, team["space"], team["reem"])
    drove: list[str] = []

    async def _drive(graph: Any, cmd: Any, config: Any, *, thread_id: str, **_kw: Any) -> None:
        drove.append(thread_id)

    async def _continuer(*, thread_id: str, **_kw: Any) -> None:
        drove.append(thread_id)

    monkeypatch.setattr(tr, "_continuer", _continuer)
    turn = tr.CutTurn(thread_id=tid, at=0.0, next=("supervisor",), platform=platform,
                      target=f"{platform}:1" if platform != "web" else "", user_text="go on")
    _depart(team, "disabled")
    started, words = await tr.continue_turn(object(), turn, drive=_drive)
    await asyncio.sleep(0)
    assert (started, drove) == (False, []), "a disabled person's cut turn must not go on"
    assert "no longer" in words


@pytest.mark.asyncio
async def test_the_approval_watchdog_does_not_go_on_as_a_disabled_person(team, monkeypatch):
    """The watchdog's expiry resumes a turn as its card's asker, unless they
    left (``_whose_and_departed``): a disabled person has left too. The
    control: the same card, its person enabled, goes on."""
    from kazma_core.spaces import people
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from kazma_ui import hitl_answerers, hitl_timeout

    whose = hitl_answerers.GateWhose(space_id=team["space"], asker=team["reem"], tools=())
    monkeypatch.setattr(hitl_answerers, "whose_card", lambda *_a, **_kw: whose)
    assert await hitl_timeout._whose_and_departed("t-card", "intr-1", {}) == (whose, False)
    _depart(team, "disabled")
    assert await hitl_timeout._whose_and_departed("t-card", "intr-1", {}) == (whose, True)
    people.set_enabled(team["reem"], True, by=OWNER_ACCOUNT_ID)
    assert await hitl_timeout._whose_and_departed("t-card", "intr-1", {}) == (whose, False)


# ── one who left is stopped, never parked and asked ──────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [_EN_GOAL, _AR_GOAL])
@pytest.mark.parametrize("how", ["taken_out", "disabled"])
async def test_a_started_send_of_one_who_left_is_stopped_and_nobody_is_asked(team, monkeypatch, goal, how):
    from kazma_core.agent import effect_journal as ej
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    tid = f"t-unknown-{how}-{'ar' if goal == _AR_GOAL else 'en'}"
    _reems_task(team, tid, goal=goal)
    ej._EffectJournal(team["tmp"] / "tool_effects.db").begin(
        f"eff-{tid}", "h", tid, "email_send", space=team["space"],
    )
    _depart(team, how)

    assert await _start([tid]) == 0
    row = _row(team, tid)
    assert row.task_state == "stopped" and row.stop_reason == "asker_left", \
        "a task of someone who left is stopped, not parked"
    assert row.waiting_on == {}
    assert team["sent"] == [], "the question must not go to the chat of someone who left"
    assert tid not in tr.cut_turns(), "nor is it offered to go on"
    assert team["continued"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [_EN_GOAL, _AR_GOAL])
async def test_a_started_send_of_one_who_acts_is_parked_and_they_are_asked(team, monkeypatch, goal):
    """The control: Reem still acts; the task is parked and she is asked, in
    the goal's language."""
    from kazma_core.agent import effect_journal as ej
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    lang = "ar" if goal == _AR_GOAL else "en"
    tid = f"t-unknown-here-{lang}"
    _reems_task(team, tid, goal=goal)
    ej._EffectJournal(team["tmp"] / "tool_effects.db").begin(
        f"eff-{tid}", "h", tid, "email_send", space=team["space"],
    )

    assert await _start([tid]) == 0
    row = _row(team, tid)
    assert row.task_state == "waiting" and row.waiting_on.get("kind") == "effect_uncertain"
    asked = t("task.effect_uncertain", lang, label="email_send", check=t("task.unknown_outcome.check.outbound", lang))
    assert team["sent"] == [(f"telegram:{tid}", asked)]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["approval", "effect_uncertain"])
async def test_a_task_waiting_on_one_who_left_is_stopped_at_start(team, kind):
    tid = f"t-wait-{kind}"
    from kazma_core.spaces import people, threads
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope

    _reems_task(team, tid, state="waiting", waiting_on={"kind": kind, "ref": "r1"})
    # The control: another member's task, waiting the same way; she stays.

    sara = people.create_person("Sara", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    people.add_member(team["space"], sara, by=OWNER_ACCOUNT_ID)
    other = f"{tid}-sara"
    threads.record_thread(other, team["space"], sara)
    with bind_scope(team["space"], sara):
        led = team["store"].get_or_create(other)
        led.task_id, led.task_state, led.asker = f"task-{other}", "waiting", sara
        led.waiting_on = {"kind": kind, "ref": "r3"}
        assert team["store"].save(led)
    _depart(team, "taken_out")

    await _start([tid, other])
    assert _row(team, tid).task_state == "stopped" and _row(team, tid).stop_reason == "asker_left"
    assert _row(team, other).task_state == "waiting", "Sara's task still waits on her"


@pytest.mark.asyncio
async def test_with_spaces_off_nothing_is_read_and_the_task_goes_on(team, monkeypatch):
    from kazma_core.spaces import identity, scope
    from kazma_ui import turn_resume as tr

    monkeypatch.setattr(tr, "continue_turn", team["stub_continue"])
    _reems_task(team, "t-off")
    _depart(team, "disabled")
    monkeypatch.setattr(scope, "_enforced", False)

    def _no_read() -> None:
        raise AssertionError("an install without Spaces reads no identity here")

    monkeypatch.setattr(identity, "read_registry", _no_read)
    assert await _start(["t-off"]) == 1
    assert team["continued"] == ["t-off"]
