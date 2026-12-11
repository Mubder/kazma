"""Gates over long tasks' notices and resumes (2026-12), read from the source.

1. Every field of a task record (``TaskLedger``) that product code reads is
   written by product code. ``origin`` was read by every notice of a task and
   written by nothing, so none reached a chat app.
2. Every decision whether a person's work goes on at a start or at an
   approval's expiry asks the one rule (``identity.asker_left`` over
   ``identity.left_here``): the callers are found in the source, each is
   driven by a behavioural test, and the rule is checked over every kind of
   departure. Membership alone let a disabled person's work go on.
3. Every function that reads a task's origin and sends to it asks whether
   the task's person may still hear of the space's work
   (``task_parking.notices_reach_person``).
4. The start-up pass stops the task of an asker who may no longer act before
   anything else -- a budget stop, a park, a question, a continue -- and
   every ledger write of ``turn_resume`` is made bound to the asker.

Each gate has a negative control: the old source, or a planted one.
"""

from __future__ import annotations

import ast
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
LEDGER = "kazma-core/kazma_core/agent/task_ledger.py"
TURN_RESUME = "kazma-ui/kazma_ui/turn_resume.py"
_MUTATORS = frozenset({"append", "extend", "insert", "update", "setdefault", "pop", "clear", "remove"})


def _product_files() -> list[str]:
    out = subprocess.check_output(["git", "ls-files", "--", "kazma-*/*.py"], cwd=REPO, text=True)
    return [line for line in out.splitlines() if line and "/tests/" not in line]


def _sources(filter_text: str = "") -> dict[str, str]:
    found: dict[str, str] = {}
    for rel in _product_files():
        text = (REPO / rel).read_text(encoding="utf-8")
        if filter_text in text:
            found[rel] = text
    return found


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _enclosing(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    cur = parents.get(node)
    while cur is not None and not isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
        cur = parents.get(cur)
    return cur


def _outermost(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    """The top function (or method) *node* is in: a helper nested in it is
    the function's own work."""
    found = None
    cur = parents.get(node)
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found = cur
        cur = parents.get(cur)
    return found


def _call_name(call: ast.Call) -> str:
    fn = call.func
    return fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""


# ── 1. a field that is read is written ──────────────────────────────────


def _ledger_fields(ledger_source: str) -> list[str]:
    for node in ast.walk(ast.parse(ledger_source)):
        if isinstance(node, ast.ClassDef) and node.name == "TaskLedger":
            return [b.target.id for b in node.body
                    if isinstance(b, ast.AnnAssign) and isinstance(b.target, ast.Name)
                    and not b.target.id.startswith("_")]
    raise AssertionError("TaskLedger is not in task_ledger.py")


def read_never_written(sources: Mapping[str, str]) -> list[str]:
    """The fields of ``TaskLedger`` read in *sources* (outside its own row
    conversion) that nothing in *sources* writes: an assignment, an item or
    a mutating call on the field, a keyword of a ``TaskLedger(...)`` made in
    code, or a ``setattr``. A row read back (``from_row``) writes nothing."""
    fields = _ledger_fields(sources[LEDGER])
    reads: set[str] = set()
    writes: set[str] = set()
    serial = {"to_row", "from_row"}
    for text in sources.values():
        tree = ast.parse(text)
        parents = _parents(tree)
        for node in ast.walk(tree):
            func = _enclosing(node, parents)
            in_serial = getattr(func, "name", "") in serial
            if isinstance(node, ast.Attribute) and node.attr in fields:
                parent = parents.get(node)
                if isinstance(node.ctx, (ast.Store, ast.Del)):
                    writes.add(node.attr)
                elif isinstance(parent, ast.Subscript) and parent.value is node and isinstance(parent.ctx, ast.Store):
                    writes.add(node.attr)
                elif (isinstance(parent, ast.Attribute) and parent.attr in _MUTATORS
                      and isinstance(parents.get(parent), ast.Call)):
                    writes.add(node.attr)
                elif not in_serial:
                    reads.add(node.attr)
            if isinstance(node, ast.Call):
                name = _call_name(node)
                if name in ("TaskLedger", "cls") and not in_serial:
                    writes.update(kw.arg for kw in node.keywords if kw.arg in fields)
                if (name == "setattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                        and node.args[1].value in fields):
                    writes.add(str(node.args[1].value))
    return sorted(f for f in fields if f in reads and f not in writes)


def test_every_task_record_field_that_is_read_is_written() -> None:
    sources = _sources("task_ledger")
    assert LEDGER in sources and len(sources) > 5, "the scan must see the ledger's users"
    assert read_never_written(sources) == []


def test_the_field_gate_sees_a_field_nobody_writes() -> None:
    """The negative control: the origin as it was -- read by the notices,
    its one write taken out -- is found."""
    sources = _sources("task_ledger")
    ledger = sources[LEDGER]
    assert "        ledger.origin = origin\n" in ledger
    old = dict(sources)
    old[LEDGER] = ledger.replace("        ledger.origin = origin\n", "        pass\n")
    assert read_never_written(old) == ["origin"]


# ── 2. a person's work goes on only while they may act ─────────────────

#: Every product function that asks ``identity.asker_left``, and the
#: behavioural test that drives it with a person who may no longer act.
ASKER_LEFT_CALLERS = {
    f"{TURN_RESUME}::_whose_turn_goes_on":
        "test_departed_work_does_not_resume.py::test_a_disabled_persons_cut_turn_is_not_continued "
        "and ::test_a_running_task_of_one_who_may_no_longer_act_is_stopped_at_start",
    "kazma-ui/kazma_ui/hitl_timeout.py::_whose_and_departed":
        "test_departed_work_does_not_resume.py::test_the_approval_watchdog_does_not_go_on_as_a_disabled_person",
    "kazma-core/kazma_core/spaces/approvals.py::resume_refusal":
        "test_departed_cards_close.py::test_the_admins_answer_is_refused_and_the_card_closed "
        "and ::test_the_one_decision_writer_refuses_every_surface",
}
#: Modules that resume, stop or tell of a person's task: none asks
#: membership alone (``is_member``, ``work_scope``) whether it goes on.
_RESUMERS = (TURN_RESUME, "kazma-ui/kazma_ui/hitl_timeout.py",
             "kazma-core/kazma_core/agent/task_parking.py", "kazma-core/kazma_core/agent/child_run_tool.py")
_MEMBERSHIP_ONLY = frozenset({"is_member", "work_scope"})


def callers_of(sources: Mapping[str, str], names: frozenset[str]) -> set[str]:
    found: set[str] = set()
    for rel, text in sources.items():
        tree = ast.parse(text)
        parents = _parents(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in names:
                func = _outermost(node, parents)
                if not (rel.endswith("spaces/identity.py") and getattr(func, "name", "") in names):
                    found.add(f"{rel}::{getattr(func, 'name', '<module>')}")
    return found


def test_every_caller_of_the_rule_is_driven() -> None:
    sources = _sources("asker_left")
    found = callers_of(sources, frozenset({"asker_left"}))
    assert found == set(ASKER_LEFT_CALLERS), (
        "a new decision whether a person's work goes on: drive it with a person who may no longer act, "
        f"and declare it here. Found {sorted(found)}")


def test_no_resumer_asks_membership_alone() -> None:
    sources = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in _RESUMERS}
    assert callers_of(sources, _MEMBERSHIP_ONLY) == set()


def test_the_caller_gates_see_a_new_caller() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py":
               "def go_on(space, asker):\n    return not identity.asker_left(space, asker)\n"
               "def go_on_too(space, asker):\n    return identity.is_member(asker, space)\n"}
    assert callers_of(planted, frozenset({"asker_left"})) == {"kazma-ui/kazma_ui/planted.py::go_on"}
    assert callers_of(planted, _MEMBERSHIP_ONLY) == {"kazma-ui/kazma_ui/planted.py::go_on_too"}


@pytest.fixture
def people_of_every_kind(tmp_path, monkeypatch):
    """The owner; Reem enabled in Team; Dana disabled in Team; Omar taken out
    of Team; Lina deleted; Sami in Erased, a space being erased."""
    from kazma_core import config_store as cs_mod
    from kazma_core.security.vault import reset_posture_cache
    from kazma_core.spaces import identity, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    monkeypatch.setattr(scope, "_enforced", True)
    cs_mod.get_config_store().delete(identity.REGISTRY_KEY)
    owner = OWNER_ACCOUNT_ID
    who = {name: people.create_person(name, "a-long-enough-password", by=owner)["id"]
           for name in ("Reem", "Dana", "Omar", "Lina", "Sami")}
    team = people.create_shared_space("Team", by=owner)["id"]
    erased = people.create_shared_space("Erased", by=owner)["id"]
    for name in ("Reem", "Dana", "Omar", "Lina"):
        people.add_member(team, who[name], by=owner)
    people.add_member(erased, who["Sami"], by=owner)
    people.set_enabled(who["Dana"], False, by=owner)
    people.remove_member(team, who["Omar"], by=owner)
    people.delete_person(who["Lina"], by=owner)

    def _erasing(reg: dict[str, Any]) -> None:
        reg["spaces"][erased]["erasing_at"] = "2026-12-10T00:00:00+00:00"

    identity.update_registry(_erasing)
    try:
        yield {"who": who, "team": team, "erased": erased}
    finally:
        cs_mod.get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()
        cs_mod.reset_config_store()


def _matrix(kinds: dict[str, Any]) -> list[tuple[str, str, str, bool]]:
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

    who, team = kinds["who"], kinds["team"]
    return [
        ("the owner, at home", OWNER_SPACE_ID, OWNER_ACCOUNT_ID, False),
        ("a principal that never was a person", OWNER_SPACE_ID, "operator", False),
        ("no person asked", team, "", False),
        ("a member who acts", team, who["Reem"], False),
        ("a disabled member", team, who["Dana"], True),
        ("a member taken out", team, who["Omar"], True),
        ("a deleted person", team, who["Lina"], True),
        ("a member of a space being erased", kinds["erased"], who["Sami"], True),
        ("a person in the owner's own space", OWNER_SPACE_ID, who["Reem"], True),
        ("a space of no install", "space-of-nowhere", who["Reem"], True),
    ]


def disagreements(rule: Callable[[str, str], bool], kinds: dict[str, Any]) -> list[str]:
    return [case for case, space, asker, gone in _matrix(kinds) if bool(rule(space, asker)) != gone]


def test_the_rule_says_every_kind_of_departure(people_of_every_kind) -> None:
    from kazma_core.spaces import identity

    assert disagreements(identity.asker_left, people_of_every_kind) == []
    registry = identity.read_registry()
    for case, space, asker, _gone in _matrix(people_of_every_kind):
        if space in (registry.get("spaces") or {}):
            assert identity.asker_left(space, asker) == identity.left_here(registry, space, asker), case


def test_the_rule_gate_sees_membership_alone(people_of_every_kind) -> None:
    """The negative control: the rule as it was -- membership alone, the
    owner's space never refused -- is found wrong for a disabled member and
    a space being erased."""
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    def _membership_alone(space_id: str, asker: str) -> bool:
        # ``identity.work_scope``'s rule as it was until 2026-12 (the
        # registry's memberships alone: a disabled member, and a member of a
        # space being erased, still counted). Written out here since
        # ``work_scope`` itself asks the one rule now.
        if not asker or space_id == OWNER_SPACE_ID:
            return False
        registry = identity.read_registry()
        if space_id not in (registry.get("spaces") or {}):
            return True
        member = any(m.get("account") == asker and m.get("space") == space_id
                     for m in registry.get("memberships") or ())
        return not member and identity._was_a_person(registry, asker)

    found = disagreements(_membership_alone, people_of_every_kind)
    assert "a disabled member" in found and "a member of a space being erased" in found


# ── 3. a task's notice asks whether its person may still hear ──────────

_RAW_SENDERS = frozenset({"send_message", "_parking_notifier", "_end_note_sender", "_default_send_origin_note"})


def notice_senders_without_the_check(sources: Mapping[str, str]) -> tuple[set[str], set[str]]:
    """``(senders, unchecked)``: the functions that read a task's ``origin``
    and send to it, and those of them that never ask
    ``notices_reach_person``."""
    senders: set[str] = set()
    unchecked: set[str] = set()
    for rel, text in sources.items():
        for func in ast.walk(ast.parse(text)):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            reads_origin = any(isinstance(n, ast.Attribute) and n.attr == "origin" and isinstance(n.ctx, ast.Load)
                               for n in ast.walk(func))
            calls = {_call_name(n) for n in ast.walk(func) if isinstance(n, ast.Call)}
            # Asked directly, or handed to a thread (``asyncio.to_thread``).
            named = {n.id for n in ast.walk(func) if isinstance(n, ast.Name)} | {
                n.attr for n in ast.walk(func) if isinstance(n, ast.Attribute)}
            if reads_origin and calls & _RAW_SENDERS:
                senders.add(f"{rel}::{func.name}")
                if "notices_reach_person" not in named:
                    unchecked.add(f"{rel}::{func.name}")
    return senders, unchecked


def test_every_notice_of_a_task_asks_whether_its_person_may_hear() -> None:
    senders, unchecked = notice_senders_without_the_check(_sources("origin"))
    assert {"kazma-core/kazma_core/agent/task_parking.py::notify_origin",
            "kazma-core/kazma_core/agent/child_run_tool.py::deliver_child_run_end_note"} <= senders
    assert unchecked == set()


def test_the_notice_gate_sees_a_sender_that_does_not_ask() -> None:
    planted = {"kazma-core/kazma_core/agent/planted.py":
               "async def tell(led, text):\n"
               "    origin = led.origin\n"
               "    await send_message(origin['chat'], text)\n"}
    assert notice_senders_without_the_check(planted)[1] == {"kazma-core/kazma_core/agent/planted.py::tell"}


# ── 4. the start-up pass: the departed first, every write as the asker ──

_FIRST_AFTER_GONE = frozenset({"_continue_running_task", "set_stopped", "_park_task_effect_uncertain",
                               "continue_turn", "notify_origin", "_reattach_and_continue"})
_LEDGER_WRITES = frozenset({"set_stopped", "_park_task_effect_uncertain", "stop_task_and_children", "save",
                            "set_child_run_state", "end_chat_runs"})


def acted_before_the_departed(source: str) -> list[str]:
    """What ``_resume_runtime_tasks``'s loop does to a task before it asks
    whether its asker may still act (``_asker_gone``)."""
    for func in ast.walk(ast.parse(source)):
        if isinstance(func, ast.AsyncFunctionDef) and func.name == "_resume_runtime_tasks":
            loop = next(n for n in ast.walk(func) if isinstance(n, ast.For))
            early: list[str] = []
            for stmt in loop.body:
                if isinstance(stmt, ast.If) and any(isinstance(n, ast.Call) and _call_name(n) == "_asker_gone"
                                                    for n in ast.walk(stmt.test)):
                    return early
                early += [_call_name(n) for n in ast.walk(stmt)
                          if isinstance(n, ast.Call) and _call_name(n) in _FIRST_AFTER_GONE]
            return early + ["(no departed check)"]
    raise AssertionError("_resume_runtime_tasks is not in the source")


def writes_not_as_the_asker(source: str) -> list[str]:
    """Ledger writes of the module made outside ``with as_the_asker(...)``."""
    tree = ast.parse(source)
    parents = _parents(tree)
    bad: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _call_name(node) in _LEDGER_WRITES):
            continue
        cur: ast.AST | None = node
        bound = False
        while cur is not None:
            if isinstance(cur, (ast.With, ast.AsyncWith)) and any(
                    isinstance(item.context_expr, ast.Call) and _call_name(item.context_expr) == "as_the_asker"
                    for item in cur.items):
                bound = True
                break
            cur = parents.get(cur)
        if not bound:
            bad.append(f"{getattr(_enclosing(node, parents), 'name', '<module>')}:{_call_name(node)}")
    return bad


def test_the_start_pass_stops_the_departed_first_and_writes_as_the_asker() -> None:
    source = (REPO / TURN_RESUME).read_text(encoding="utf-8")
    assert acted_before_the_departed(source) == []
    assert writes_not_as_the_asker(source) == []


def test_the_start_pass_gates_see_the_old_order() -> None:
    """The negative controls: the order as it was (the budget stop and the
    park came first), and a write with nothing bound."""
    old = (
        "async def _resume_runtime_tasks():\n"
        "    for led in tasks:\n"
        "        whose, refusal = await _whose_turn_goes_on(tid)\n"
        "        if spent:\n"
        "            store.set_stopped(tid, 'budget', stop_gen=0)\n"
        "        await _continue_running_task(graph, store, led)\n"
    )
    assert acted_before_the_departed(old) == ["set_stopped", "_continue_running_task", "(no departed check)"]
    late = (
        "async def _resume_runtime_tasks():\n"
        "    for led in tasks:\n"
        "        await _continue_running_task(graph, store, led)\n"
        "        if _asker_gone(refusal):\n"
        "            continue\n"
    )
    assert acted_before_the_departed(late) == ["_continue_running_task"]
    unbound = "async def stop(tid):\n    await stop_task_and_children(tid, reason='asker_left')\n"
    assert writes_not_as_the_asker(unbound) == ["stop:stop_task_and_children"]
