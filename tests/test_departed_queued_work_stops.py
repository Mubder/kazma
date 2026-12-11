"""Queued work of a person who may no longer act in its space runs nothing
(2026-12).

``identity.work_scope`` -- the one answer for every job that runs later --
asked membership alone. A disabled person is still a member, and a member of
a space being erased is a member too, so their queued work was bound to them:
a finished swarm task's lessons called a model as a disabled person; in a
space being erased a swarm worker ran, a booked X post went out, a crawl
resumed at start and a memory task's model call ran. Where a second check
caught a disabled person it said the wrong thing (a swarm task "Swarm is
off", a crawl "feature_off"), and a person taken out had their booked post
held as "no space holds this post". A swarm task's lessons let the refusal
escape.

Now ``work_scope`` asks the one rule (``identity._acts_in``, as
``left_here`` does) and says why: ``AskerLeft`` for a person taken out,
deleted, or whose space is being erased; ``AskerDisabled`` (an
``AskerLeft``) for a disabled one. Booked work of a disabled person waits, as
S2-07 has it (a scheduled job pauses, a booked post waits, a memory task's
model call waits, a crawl waits for Resume); every other job stops, and its
record says why.

Controls: the same person enabled and in the space runs; work no person
asked for, and a principal that never was a person, run as the space's own;
membership alone (the rule of before) lets the departed cases through. The
gate: every caller of ``work_scope`` catches the refusal (read from the
source; a planted caller that lets it escape is its control).
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, current_scope

from tests._keyword_gate import ROOT, product_sources

#: A disabled person's work is refused as in production (the tests' "every
#: feature" grants drop ``disabled``).
pytestmark = pytest.mark.real_features

DEPARTURES = ("disabled", "taken_out", "deleted", "space_erasing")
#: What each departure's refusal says (``identity.AskerLeft``'s text).
SAID = {
    "disabled": "disabled",
    "taken_out": "no longer in its space",
    "deleted": "no longer in its space",
    "space_erasing": "being erased",
}


@pytest.fixture
def team(monkeypatch):
    from kazma_core.security.vault import reset_posture_cache

    monkeypatch.setattr(scope, "_enforced", True)
    get_config_store().delete(identity.REGISTRY_KEY)
    reem = people.create_person("Reem", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    space = people.create_shared_space("Team", by=OWNER_ACCOUNT_ID)["id"]
    people.add_member(space, reem, by=OWNER_ACCOUNT_ID)
    # Every feature the work below needs is on for her: only her departure
    # refuses it.
    people.set_features(reem, {"swarm": True, "x_studio": True, "scheduled": True, "knowledge": True},
                        by=OWNER_ACCOUNT_ID)
    try:
        yield SimpleNamespace(space=space, reem=reem)
    finally:
        get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()


def _depart(team: SimpleNamespace, how: str) -> None:
    if how == "disabled":
        people.set_enabled(team.reem, False, by=OWNER_ACCOUNT_ID)
    elif how == "taken_out":
        people.remove_member(team.space, team.reem, by=OWNER_ACCOUNT_ID)
    elif how == "deleted":
        people.delete_person(team.reem, by=OWNER_ACCOUNT_ID)
    elif how == "space_erasing":
        def _erasing(reg: dict[str, Any]) -> None:
            reg["spaces"][team.space]["erasing_at"] = "2026-12-11T00:00:00+00:00"

        identity.update_registry(_erasing)
    else:
        raise AssertionError(how)


def _membership_alone(space_id: str, asker: str | None) -> tuple[str, str] | None:
    """``identity.work_scope`` as it was: membership alone."""
    space = str(space_id or "")
    registry = identity.read_registry()
    if space not in (registry.get("spaces") or {}):
        return None
    who = str(asker or "")
    if who and any(m.get("account") == who and m.get("space") == space
                   for m in registry.get("memberships") or ()):
        return space, who
    if who and identity._was_a_person(registry, who):
        raise identity.AskerLeft("the person who asked for this work is no longer in its space, so it does not run")
    return space, identity.acting_account(space)


# ── the one answer ──────────────────────────────────────────────────────


@pytest.mark.parametrize("how", DEPARTURES)
def test_the_one_answer_refuses_and_says_why(team, how) -> None:
    assert identity.work_scope(team.space, team.reem) == (team.space, team.reem)
    _depart(team, how)
    with pytest.raises(identity.AskerLeft) as refused:
        identity.work_scope(team.space, team.reem)
    assert SAID[how] in str(refused.value), str(refused.value)
    assert isinstance(refused.value, identity.AskerDisabled) is (how == "disabled")
    assert refused.value.why == {"taken_out": "gone", "deleted": "gone", "space_erasing": "erasing"}.get(how, how)
    # Work no person asked for, and a principal that never was a person,
    # stay the space's own.
    if how != "space_erasing":
        assert identity.work_scope(team.space, None) == (team.space, OWNER_ACCOUNT_ID)
        assert identity.work_scope(team.space, "operator") == (team.space, OWNER_ACCOUNT_ID)


@pytest.mark.parametrize("how", ["disabled", "space_erasing"])
def test_control_membership_alone_let_them_through(team, how) -> None:
    _depart(team, how)
    assert _membership_alone(team.space, team.reem) == (team.space, team.reem)


def test_the_answer_agrees_with_the_one_rule_over_every_case(team) -> None:
    """For every person and space of a registry holding each kind of
    departure, ``work_scope`` refuses exactly when ``left_here`` says the
    person may no longer act there; membership alone disagrees (control)."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    others = [people.create_person(name, "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
              for name in ("Omar", "Dana", "Sara")]
    second = people.create_shared_space("Second", by=OWNER_ACCOUNT_ID)["id"]
    for person in others:
        people.add_member(team.space, person, by=OWNER_ACCOUNT_ID)
        people.add_member(second, person, by=OWNER_ACCOUNT_ID)
    people.set_enabled(others[0], False, by=OWNER_ACCOUNT_ID)
    people.remove_member(team.space, others[1], by=OWNER_ACCOUNT_ID)

    def _erasing(reg: dict[str, Any]) -> None:
        reg["spaces"][second]["erasing_at"] = "2026-12-11T00:00:00+00:00"

    identity.update_registry(_erasing)
    registry = identity.read_registry()
    disagreed_before = 0
    for space in (team.space, second, OWNER_SPACE_ID):
        for person in (team.reem, *others, OWNER_ACCOUNT_ID, "operator"):
            left = identity.left_here(registry, space, person)
            try:
                identity.work_scope(space, person)
                refused = False
            except identity.AskerLeft:
                refused = True
            assert refused is left, (space, person)
            try:
                _membership_alone(space, person)
                before = False
            except identity.AskerLeft:
                before = True
            disagreed_before += before is not left
    assert disagreed_before, "the control: membership alone agreed with the rule everywhere"


# ── the swarm ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_swarm_worker_does_not_run_and_its_result_says_why(team, how) -> None:
    from kazma_core.swarm import worker_dispatch
    from kazma_core.swarm.blackboard import SwarmDispatchContext

    _depart(team, how)
    context = SwarmDispatchContext("do it", metadata={"tenant_id": team.space, "asker": team.reem})
    engine = SimpleNamespace(_autoscaler=None)
    answer = asyncio.run(worker_dispatch._scope_or_refusal(engine, SimpleNamespace(name="w1"), context, None))
    assert isinstance(answer, list) and answer[0].status == "error", answer
    assert SAID[how] in answer[0].error, answer[0].error


def test_control_a_member_s_worker_runs_as_them(team) -> None:
    from kazma_core.swarm import worker_dispatch

    with worker_dispatch._worker_scope(team.space, team.reem)():
        assert current_scope().asker == team.reem


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_finished_task_teaches_nothing_for_them(team, how, monkeypatch) -> None:
    """The lessons of a swarm task call a model as its person: none for one
    who may no longer act (before: a disabled person's ran, and a removed
    person's refusal escaped the hook)."""
    from kazma_core.swarm import patterns

    learned: list[str | None] = []

    async def _learn(task, results, status, *, space):
        learned.append(current_scope().asker if current_scope() else None)

    monkeypatch.setattr(patterns, "_learn_from_workers", _learn)
    task = SimpleNamespace(id="t-1", prompt="Summarise the tides",
                           metadata={"tenant_id": team.space, "asker": team.reem})
    asyncio.run(patterns._run_self_improvement(task, [], "completed"))
    assert learned == [team.reem], "the control: an acting member's task teaches as them"
    learned.clear()
    _depart(team, how)
    asyncio.run(patterns._run_self_improvement(task, [], "completed"))
    assert learned == []


@pytest.mark.parametrize("how", DEPARTURES)
def test_their_task_is_answered_for_by_the_space_s_own_account(team, how) -> None:
    from kazma_core.swarm.single_operator import _acts_for

    assert _acts_for(team.space, team.reem) == team.reem
    _depart(team, how)
    assert _acts_for(team.space, team.reem) == OWNER_ACCOUNT_ID


# ── Scheduled ───────────────────────────────────────────────────────────


def _job(team: SimpleNamespace) -> Any:
    from kazma_core.cron.store import ScheduledJob

    return ScheduledJob(job_id="j1", prompt="Remind me", timing="in 5 minutes", platform="web",
                        thread_id="t1", tenant_id=team.space, creator=team.reem)


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_scheduled_job_pauses_for_a_disabled_person_and_stops_for_the_rest(team, how) -> None:
    from kazma_core.cron.scheduler import _fire_binding

    _depart(team, how)
    binding = _fire_binding(_job(team))
    assert binding.refusal == ("creator_disabled" if how == "disabled" else "asker_left"), binding
    assert binding.asker != OWNER_ACCOUNT_ID


# ── X ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_booked_post_waits_for_a_disabled_person_and_is_held_with_why_for_the_rest(team, how) -> None:
    from kazma_core.x_api import publication_service

    publication_service._SAID_NOT_RUN.clear()
    _depart(team, how)
    answer = asyncio.run(publication_service._work_scope(team.space, team.reem, tool="x_schedule_post"))
    if how == "disabled":
        assert answer is publication_service._WAIT
        return
    assert isinstance(answer, str), answer
    assert answer != publication_service._NO_SPACE and "booked" in answer, answer


def test_control_a_member_s_post_goes_as_them(team) -> None:
    from kazma_core.x_api import publication_service

    answer = asyncio.run(publication_service._work_scope(team.space, team.reem, tool="x_schedule_post"))
    assert callable(answer)
    with answer():
        assert current_scope().asker == team.reem


# ── a crawl resumed at start ────────────────────────────────────────────


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_crawl_is_not_resumed_and_says_why(team, how, monkeypatch) -> None:
    from kazma_core.stores import knowledge
    from kazma_ui import kb_api

    monkeypatch.setattr(knowledge, "get_knowledge_store",
                        lambda: SimpleNamespace(library_space=lambda library: team.space))
    resumed: list[str | None] = []

    async def route(job_id):
        resumed.append(scope.bound_asker())
        return {"ok": True}

    row = {"job_id": "crawl-1", "library_id": "lib-1", "asker": team.reem}
    _depart(team, how)
    answer = asyncio.run(kb_api._in_the_crawls_space(row, route))
    assert resumed == []
    assert answer == {"ok": False, "code": "creator_disabled" if how == "disabled" else "asker_left"}, answer


# ── the memory queue ────────────────────────────────────────────────────


@pytest.mark.parametrize("how", DEPARTURES)
def test_a_memory_task_s_model_call_waits_or_is_dropped(team, how) -> None:
    from kazma_core.memory.task_queue import _task_binding

    payload = {"tenant_id": team.space, "asker": team.reem}
    assert _task_binding("micro_consolidation", payload).asker == team.reem
    _depart(team, how)
    binding = _task_binding("micro_consolidation", payload)
    assert binding.asker is None
    if how == "disabled":
        assert binding.wait and not binding.dropped, binding
    else:
        assert binding.dropped and not binding.wait, binding


# ── the gate: every caller catches the refusal ──────────────────────────

#: A caller that may let the refusal through, with why: it names no person.
NAMES_NOBODY = {
    "kazma-core/kazma_core/observability/connector_health.py": "a connector's health check names no person",
}
_REFUSALS = {"AskerLeft", "AskerDisabled"}


def _handles(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any((isinstance(k, ast.Name) and k.id in _REFUSALS)
               or (isinstance(k, ast.Attribute) and k.attr in _REFUSALS) for k in kinds if k is not None)


def _uses(node: ast.AST) -> list[int]:
    """Lines where *node* names ``work_scope`` (a call, or the function
    handed on: ``to_thread(work_scope, ...)``)."""
    return [n.lineno for n in ast.walk(node)
            if (isinstance(n, ast.Name) and n.id == "work_scope" and isinstance(n.ctx, ast.Load))
            or (isinstance(n, ast.Attribute) and n.attr == "work_scope")]


def unguarded_uses(source: str) -> list[int]:
    """Lines of *source* where ``work_scope`` is used outside a ``try`` that
    catches its refusal (``AskerLeft`` or ``AskerDisabled``)."""
    tree = ast.parse(source)
    guarded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(_handles(h) for h in node.handlers):
            for stmt in node.body:
                guarded.update(_uses(stmt))
    defined = {n.lineno for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "work_scope"}
    imports = {n.lineno for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))}
    return sorted(line for line in set(_uses(tree)) - guarded - imports - defined)


def _callers() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for path in product_sources():
        text = path.read_text(encoding="utf-8")
        if "work_scope" not in text:
            continue
        rel = path.relative_to(ROOT).as_posix()
        lines = unguarded_uses(text)
        if lines:
            out[rel] = lines
    return out


def test_every_caller_of_the_one_answer_catches_its_refusal() -> None:
    found = _callers()
    assert set(found) == set(NAMES_NOBODY), found
    # It reads the callers it should: the swarm, Scheduled, X, the crawl, the
    # memory queue and the lessons are among those that use it.
    users = {p.relative_to(ROOT).as_posix() for p in product_sources()
             if "work_scope(" in p.read_text(encoding="utf-8") or "work_scope," in p.read_text(encoding="utf-8")}
    for expected in ("kazma-core/kazma_core/swarm/worker_dispatch.py", "kazma-core/kazma_core/swarm/patterns.py",
                     "kazma-core/kazma_core/cron/scheduler.py", "kazma-core/kazma_core/x_api/ownership.py",
                     "kazma-ui/kazma_ui/kb_api.py", "kazma-core/kazma_core/memory/task_queue.py",
                     "kazma-core/kazma_core/swarm/single_operator.py"):
        assert expected in users, expected


def test_control_a_planted_caller_that_lets_it_escape_is_found() -> None:
    planted = (
        "import asyncio\n"
        "from kazma_core.spaces.identity import AskerLeft, IdentityUnavailable, work_scope\n"
        "async def lessons(task):\n"
        "    try:\n"
        "        found = await asyncio.to_thread(work_scope, task.space, task.asker)\n"
        "    except IdentityUnavailable:\n"
        "        return\n"
        "def caught(space, asker):\n"
        "    try:\n"
        "        return work_scope(space, asker)\n"
        "    except AskerLeft:\n"
        "        return None\n"
    )
    assert unguarded_uses(planted) == [5]


def test_the_gate_reads_this_repository() -> None:
    assert Path(ROOT / "kazma-core/kazma_core/spaces/identity.py").is_file()
