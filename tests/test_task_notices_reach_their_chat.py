"""A long task's notices reach the chat app it was asked in (2026-12).

A task record's origin -- the chat app and chat of the turn that made the
task -- was read by every notice of the task and written by nothing: the
paused notice of an approval that waits (§30 J), the question about an
outcome a restart left unknown, and a child run's end note never reached a
chat app. A task is made by the ``task_plan`` tool inside a turn, where the
tool worker binds the turn's platform and chat (``tools.send_message``); the
task's first save now writes them.

Driven through the product: the real ``task_plan`` tool makes the task in a
Telegram, Discord and Slack turn, the real approval watchdog, start-up pass
and child-run end deliver through the gateway's send backend (a fake one,
registered where the gateway registers its own). English and Arabic goals
each get the notice in their own language.

Controls: a web turn's task tells no chat app (its page shows it; the
operator's Telegram a web turn binds for reminders is not the conversation);
a record saved outside a turn keeps the origin it was given; the first
origin of a task stands, and a new task takes its own turn's.

Once Spaces is enforced a notice reaches a person only while they may act in
the task's space, as their replies do: a disabled person, or one taken out,
hears nothing more (the control: the same task, its person enabled, does).
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from kazma_ui.i18n import t

_EN_GOAL = "Collect the quarterly figures and send them to the board"
_AR_GOAL = "اجمع أرقام الربع وأرسلها إلى مجلس الإدارة"
_STEPS = [{"title": "Collect the figures", "kind": "read"}, {"title": "Send them", "kind": "external"}]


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
def runtime(tmp_path, monkeypatch):
    """The long-task runtime on, its stores in this test's folder, and a fake
    chat-app send backend for each platform the gateway registers."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.tools import send_message as sm

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 24, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    sent: list[tuple[str, str, str]] = []

    def _backend(name: str):
        async def _send(target_id: str, text: str, **_kw: Any) -> str:
            sent.append((name, target_id, text))
            return f"sent:{target_id}"

        return _send

    for name in ("telegram", "discord", "slack"):
        monkeypatch.setitem(sm._message_backends, name, _backend(name))
    try:
        yield store, sent
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@contextlib.contextmanager
def _turn(thread_id: str, platform: str, target: str) -> Iterator[None]:
    """What the tool worker binds for a turn's tools: its thread, its
    platform and its delivery target, from the turn's routing block."""
    from kazma_core.safety.hitl import _current_thread_id
    from kazma_core.tools.send_message import (
        reset_current_delivery_target,
        reset_current_platform,
        set_current_delivery_target,
        set_current_platform,
    )

    thread = _current_thread_id.set(thread_id)
    plat = set_current_platform(platform)
    deliver = set_current_delivery_target(target)
    try:
        yield
    finally:
        reset_current_delivery_target(deliver)
        reset_current_platform(plat)
        _current_thread_id.reset(thread)


async def _make_task(store: Any, thread_id: str, goal: str, platform: str, target: str) -> Any:
    """The turn's goal on the chat's record, then the model's ``task_plan``
    create, as a turn on *platform* runs it."""
    import asyncio

    from kazma_core.agent.task_plan_tool import _execute_task_plan

    led = await asyncio.to_thread(store.get_or_create, thread_id)
    led.goal = goal
    await asyncio.to_thread(store.save, led)
    with _turn(thread_id, platform, target):
        await _execute_task_plan(action="create", steps=_STEPS)
    made = store.active_for(thread_id)
    assert made is not None and made.task_id and made.task_state == "running"
    return made


def _lang(goal: str) -> str:
    return "ar" if goal == _AR_GOAL else "en"


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
@pytest.mark.parametrize("goal", [_EN_GOAL, _AR_GOAL])
async def test_the_paused_notice_of_a_task_reaches_its_chat_app(runtime, platform, goal):
    from kazma_ui import hitl_timeout as ht

    store, sent = runtime
    tid = f"t-paused-{platform}-{_lang(goal)}"
    chat = f"{platform}:4242"
    made = await _make_task(store, tid, goal, platform, chat)
    assert made.origin == {"platform": platform, "chat": chat}

    # The approval waited past its window: the watchdog parks the task and
    # tells the chat once.
    assert await ht._handle_task_approval_window(tid, {"gate_id": f"g-{tid}"}, age_s=400.0) == "parked"
    assert await ht._handle_task_approval_window(tid, {"gate_id": f"g-{tid}"}, age_s=900.0) == "parked"
    expected = t("task.approval_paused_step", _lang(goal), step=1, total=2)
    assert sent == [(platform, chat, expected)], "the paused notice must reach the task's chat, once"
    assert store.active_for(tid).waiting_on.get("notified") is True


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [_EN_GOAL, _AR_GOAL])
async def test_the_question_about_an_unknown_outcome_after_a_restart_reaches_the_chat(runtime, tmp_path, goal):
    from kazma_core.agent import effect_journal as ej
    from kazma_ui import turn_resume as tr

    store, sent = runtime
    tid = f"t-unknown-{_lang(goal)}"
    made = await _make_task(store, tid, goal, "telegram", "telegram:777")
    # The restart came while a send was under way: its receipt has no result.
    ej._EffectJournal(tmp_path / "tool_effects.db").begin(f"eff-{tid}", "h", tid, "email_send")
    tr._left.clear()
    try:
        graph = _FakeGraph({tid: _FakeSnap(values={"messages": [], "task_status": "in_progress"})})
        await tr.resume_cut_turns(lambda: graph, lambda: _NoCheckpoints(), delay_s=0.0)
    finally:
        tr._left.clear()
    parked = store.active_for(tid)
    assert parked.task_state == "waiting" and parked.waiting_on.get("kind") == "effect_uncertain"
    assert made.task_created_at > 0
    expected = t("task.effect_uncertain", _lang(goal), label="email_send",
                 check=t("task.unknown_outcome.check.outbound", _lang(goal)))
    assert sent == [("telegram", "telegram:777", expected)], "the question must reach the chat it is about"


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [_EN_GOAL, _AR_GOAL])
async def test_a_child_runs_end_note_reaches_the_chat(runtime, goal):
    import asyncio

    from kazma_core.agent.child_run_tool import deliver_child_run_end_note

    store, sent = runtime
    tid = f"t-child-{_lang(goal)}"
    await _make_task(store, tid, goal, "discord", "discord:55")
    led = store.active_for(tid)
    led.upsert_child_run("research", "rs-end", "running", stop_gen=int(led.stop_gen or 0))
    assert await asyncio.to_thread(store.save, led)

    told = await deliver_child_run_end_note("research", "rs-end", "done", summary="")
    assert told == 1
    expected = t("task.child_end", _lang(goal), kind="research", child_id="rs-end", state="done")
    assert sent == [("discord", "discord:55", expected)]


@pytest.mark.asyncio
async def test_a_web_task_tells_no_chat_app(runtime):
    """A web turn binds the operator's Telegram as its delivery target (where
    a reminder rings). Its task's notices are the web page's: none goes to
    Telegram."""
    from kazma_ui import hitl_timeout as ht

    store, sent = runtime
    made = await _make_task(store, "t-web", _EN_GOAL, "web", "telegram:operator")
    assert made.origin == {"platform": "web"}
    assert await ht._handle_task_approval_window("t-web", {"gate_id": "g-web"}, age_s=400.0) == "parked"
    assert sent == []


@pytest.mark.asyncio
async def test_a_tasks_origin_is_its_own_turns_and_stands(runtime):
    import asyncio

    store, _sent = runtime
    # Outside any turn the record keeps the origin it was given.
    led = await asyncio.to_thread(store.get_or_create, "t-given")
    led.task_id, led.task_state = "task-given", "running"
    led.origin = {"platform": "slack", "chat": "slack:C1"}
    assert await asyncio.to_thread(store.save, led)
    assert store.active_for("t-given").origin == {"platform": "slack", "chat": "slack:C1"}

    made = await _make_task(store, "t-stands", _EN_GOAL, "telegram", "telegram:1")
    assert made.origin == {"platform": "telegram", "chat": "telegram:1"}
    # A later save of the same task -- a page, a watchdog, another chat --
    # leaves it as it was first written.
    again = store.active_for("t-stands")
    again.add_finding("figures collected")
    with _turn("t-stands", "discord", "discord:2"):
        assert await asyncio.to_thread(store.save, again)
    assert store.active_for("t-stands").origin == {"platform": "telegram", "chat": "telegram:1"}

    # The task ends; the chat's next task is made in another turn: its own.
    done = store.active_for("t-stands")
    done.task_state = "done"
    assert await asyncio.to_thread(store.save, done)
    with _turn("t-stands", "telegram", "telegram:3"):
        from kazma_core.agent.task_plan_tool import _execute_task_plan

        await _execute_task_plan(action="create", steps=_STEPS)
    assert store.active_for("t-stands").origin == {"platform": "telegram", "chat": "telegram:3"}

    # A task from before its origin was written takes it from the next turn
    # of its chat that saves it.
    old = await asyncio.to_thread(store.get_or_create, "t-old")
    old.task_id, old.task_state = "task-old", "running"
    assert await asyncio.to_thread(store.save, old)
    assert store.active_for("t-old").origin == {}
    old = store.active_for("t-old")
    old.declare_next("send the figures")
    with _turn("t-old", "slack", "slack:C9"):
        assert await asyncio.to_thread(store.save, old)
    assert store.active_for("t-old").origin == {"platform": "slack", "chat": "slack:C9"}


# ── Spaces: a person who may no longer act hears nothing more ──────────


@pytest.fixture
def team(runtime, monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.security.vault import reset_posture_cache
    from kazma_core.spaces import identity, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    monkeypatch.setattr(scope, "_enforced", True)
    get_config_store().delete(identity.REGISTRY_KEY)
    reem = people.create_person("Reem", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    space = people.create_shared_space("Team", by=OWNER_ACCOUNT_ID)["id"]
    people.add_member(space, reem, by=OWNER_ACCOUNT_ID)
    try:
        yield {"space": space, "reem": reem, "store": runtime[0], "sent": runtime[1]}
    finally:
        get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()


async def _reems_task(team: dict[str, Any], thread_id: str, goal: str) -> Any:
    from kazma_core.spaces import threads
    from kazma_core.spaces.scope import bind_scope

    threads.record_thread(thread_id, team["space"], team["reem"])
    with bind_scope(team["space"], team["reem"]):
        made = await _make_task(team["store"], thread_id, goal, "telegram", f"telegram:{thread_id}")
    assert made.asker == team["reem"] and made.tenant_id == team["space"]
    return made


def _depart(team: dict[str, Any], how: str) -> None:
    from kazma_core.spaces import people
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    if how == "disabled":
        people.set_enabled(team["reem"], False, by=OWNER_ACCOUNT_ID)
    elif how == "taken_out":
        people.remove_member(team["space"], team["reem"], by=OWNER_ACCOUNT_ID)
    else:
        raise AssertionError(how)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["disabled", "taken_out"])
async def test_no_notice_reaches_a_person_who_may_no_longer_act(team, how):
    import asyncio

    from kazma_core.agent.child_run_tool import deliver_child_run_end_note
    from kazma_ui import hitl_timeout as ht

    sent = team["sent"]
    tid = f"t-gone-{how}"
    led = await _reems_task(team, tid, _AR_GOAL)
    led.upsert_child_run("research", f"rs-{how}", "running", stop_gen=int(led.stop_gen or 0))
    assert await asyncio.to_thread(team["store"].save, led)
    _depart(team, how)

    assert await ht._handle_task_approval_window(tid, {"gate_id": f"g-{tid}"}, age_s=400.0) == "parked"
    assert await deliver_child_run_end_note("research", f"rs-{how}", "done", child_space=team["space"]) == 0
    assert sent == [], "nothing of the space's work may reach a person who may no longer act in it"


@pytest.mark.asyncio
async def test_the_same_notices_reach_a_person_who_still_acts(team):
    """The control of the test above: Reem is still in the space."""
    import asyncio

    from kazma_core.agent.child_run_tool import deliver_child_run_end_note
    from kazma_ui import hitl_timeout as ht

    sent = team["sent"]
    tid = "t-still-here"
    led = await _reems_task(team, tid, _AR_GOAL)
    led.upsert_child_run("research", "rs-here", "running", stop_gen=int(led.stop_gen or 0))
    assert await asyncio.to_thread(team["store"].save, led)

    assert await ht._handle_task_approval_window(tid, {"gate_id": f"g-{tid}"}, age_s=400.0) == "parked"
    assert await deliver_child_run_end_note("research", "rs-here", "done", child_space=team["space"]) == 1
    chat = f"telegram:{tid}"
    assert [(p, c) for p, c, _ in sent] == [("telegram", chat), ("telegram", chat)]
    assert sent[0][2] == t("task.approval_paused_step", "ar", step=1, total=2)
    assert sent[1][2] == t("task.child_end", "ar", kind="research", child_id="rs-here", state="done")
