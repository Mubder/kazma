"""Gates: a long task is its person's, whichever way a message reaches it
(section 70 (7), 2026-12; section 28: each gate with a negative control).

A member's plain message in a shared group chat went into another member's
running task, a web message did too while no turn ran in this process, and
another member's "done" or "yes" answered the task's question. The rule now
lives where the task is changed (``task_ledger.another_persons_task``), and
every way in has to meet it. Three gates, each read from the git-listed
source:

1. every product use of ``steer_running_task`` sits in a ``try`` that
   catches ``TaskOfAnotherPerson``: a channel that forgets it fails loudly
   instead of starting a turn on another person's task;
2. every function that changes a task's question or steer inbox from a
   person's words (a parameter named ``*text``) asks whose task it is;
3. nothing reads a field ``Scope`` does not have from the bound scope: the
   task's person was read from ``account_id`` and was always empty, and
   ``/unrestricted`` refused every owner the same way.

The behavioural cases are in ``tests/test_turn_control_per_person.py``;
here, the owner of a space is let through ``/unrestricted`` again.
"""

from __future__ import annotations

import ast
import dataclasses

import pytest

from tests._keyword_gate import ROOT, product_sources


def _sources(word: str) -> list[tuple[str, str]]:
    """``(path, text)`` of every git-listed product file naming *word*."""
    out = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith("kazma-") or not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if word in text:
            out.append((rel, text))
    return out


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


# ── 1. every use of the steer catches the refusal ─────────────────────────


def _catches(handler: ast.ExceptHandler, name: str) -> bool:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any((isinstance(k, ast.Name) and k.id == name) or (isinstance(k, ast.Attribute) and k.attr == name)
               for k in kinds if k is not None)


def unguarded_steers(source: str) -> list[int]:
    """Lines that use ``steer_running_task`` (a call, or the function handed
    to ``asyncio.to_thread``) outside a ``try`` catching
    ``TaskOfAnotherPerson``. Its definition and imports are not uses."""
    tree = ast.parse(source)
    parents = _parents(tree)
    found = []
    for node in ast.walk(tree):
        named = (isinstance(node, ast.Name) and node.id == "steer_running_task") or (
            isinstance(node, ast.Attribute) and node.attr == "steer_running_task")
        if not named:
            continue
        up, guarded = node, False
        while up in parents and not guarded:
            child, up = up, parents[up]
            guarded = isinstance(up, ast.Try) and child in up.body and any(
                _catches(h, "TaskOfAnotherPerson") for h in up.handlers)
        if not guarded:
            found.append(node.lineno)
    return found


def test_every_steer_of_a_task_catches_another_persons_task() -> None:
    open_ = {rel: lines for rel, text in _sources("steer_running_task")
             if (lines := unguarded_steers(text))}
    assert open_ == {}, (
        "steer_running_task refuses a message into another person's task by raising "
        f"TaskOfAnotherPerson; catch it and tell the sender whose task it is: {open_}")
    users = {rel for rel, text in _sources("steer_running_task")
             if "steer_running_task(" in text or "steer_running_task," in text}
    assert {"kazma-gateway/kazma_gateway/agent_handler/graph.py",
            "kazma-ui/kazma_ui/sse_chat/__init__.py"} <= users, users


def test_control_a_steer_with_no_catch_is_found() -> None:
    planted = (
        "async def say(thread, text):\n"
        "    return await asyncio.to_thread(steer_running_task, thread, text)\n")
    assert unguarded_steers(planted) == [2]
    caught = (
        "async def say(thread, text):\n"
        "    try:\n"
        "        return await asyncio.to_thread(steer_running_task, thread, text)\n"
        "    except TaskOfAnotherPerson:\n"
        "        return None\n")
    assert unguarded_steers(caught) == []
    elsewhere = (
        "async def say(thread, text):\n"
        "    try:\n"
        "        pass\n"
        "    except TaskOfAnotherPerson:\n"
        "        return steer_running_task(thread, text)\n")
    assert unguarded_steers(elsewhere) == [5], "a use in the handler is not guarded"


# ── 2. what changes a task from a person's words asks whose task it is ───

#: What a person's words change on a task: its question, its state, its inbox.
_TASK_FIELDS = frozenset({"waiting_on", "task_state", "steer_inbox"})


def _changes_task(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
        for target in targets:
            for t in (target.elts if isinstance(target, ast.Tuple) else [target]):
                if isinstance(t, ast.Attribute) and t.attr in _TASK_FIELDS:
                    return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("append", "extend", "insert")
                and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "steer_inbox"):
            return True
        # The store's own steer write (2026-12): the inbox changes only there.
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append_steer":
            return True
    return False


def _takes_words(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    a = fn.args
    return any(arg.arg.endswith("text") for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs))


def _asks_whose(fn: ast.AST) -> bool:
    return any((isinstance(n, ast.Name) and n.id == "another_persons_task")
               or (isinstance(n, ast.Attribute) and n.attr == "another_persons_task") for n in ast.walk(fn))


def unasked_task_writers(source: str) -> list[str]:
    """Functions that take a person's words and change a task's question,
    state or inbox without asking whose task it is."""
    return [fn.name for fn in ast.walk(ast.parse(source))
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
            and _takes_words(fn) and _changes_task(fn) and not _asks_whose(fn)]


def test_every_reader_of_a_persons_words_into_a_task_asks_whose_it_is() -> None:
    open_, seen = {}, set()
    for rel, text in _sources("steer_inbox") + _sources("waiting_on"):
        tree = ast.parse(text)
        seen |= {fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and _takes_words(fn) and _changes_task(fn)}
        if names := unasked_task_writers(text):
            open_[rel] = names
    assert open_ == {}, f"ask task_ledger.another_persons_task before a person's words change a task: {open_}"
    assert {"steer_running_task", "_apply_effect_uncertain_answer", "apply_read_only_answer"} <= seen, seen


def test_control_a_reader_that_never_asks_is_found() -> None:
    planted = (
        "def apply_answer(ledger, user_text):\n"
        "    if user_text == 'done':\n"
        "        ledger.waiting_on = {}\n"
        "    ledger.steer_inbox.append(user_text)\n")
    assert unasked_task_writers(planted) == ["apply_answer"]
    stored = "def add(store, thread, task, text):\n    return store.append_steer(thread, task, text)\n"
    assert unasked_task_writers(stored) == ["add"], "the store's steer write is a change too"
    asked = planted.replace("    if user_text", "    if another_persons_task(ledger):\n        return None\n"
                                               "    if user_text")
    assert unasked_task_writers(asked) == []
    assert unasked_task_writers("def stop(led, reason):\n    led.task_state = 'stopped'\n") == [], (
        "a change that reads no person's words is not this gate's")


# ── 3. the bound scope's fields are the ones Scope has ───────────────────

_SCOPE_FIELDS = frozenset(f.name for f in dataclasses.fields(__import__(
    "kazma_core.spaces.scope", fromlist=["Scope"]).Scope))
_SCOPE_READERS = frozenset({"current_scope", "require_scope"})


def _is_scope_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id in _SCOPE_READERS) or (
        isinstance(f, ast.Attribute) and f.attr in _SCOPE_READERS)


def missing_scope_fields(source: str) -> list[tuple[int, str]]:
    """``(line, field)`` of every read of a field ``Scope`` lacks, from a
    value of ``current_scope()`` / ``require_scope()``: directly, through a
    name it was assigned to in the same function, or by ``getattr``."""
    found = []
    tree = ast.parse(source)
    for fn in [tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))]:
        names = {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign) and _is_scope_call(n.value)
                 for t in n.targets if isinstance(t, ast.Name)}

        def scope_value(node: ast.AST) -> bool:
            return _is_scope_call(node) or (isinstance(node, ast.Name) and node.id in names)  # noqa: B023

        for node in ast.walk(fn):
            if isinstance(node, ast.Attribute) and scope_value(node.value) and not node.attr.startswith("__"):
                if node.attr not in _SCOPE_FIELDS:
                    found.append((node.lineno, node.attr))
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                    and len(node.args) >= 2 and scope_value(node.args[0])
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value not in _SCOPE_FIELDS):
                found.append((node.lineno, str(node.args[1].value)))
    return sorted(set(found))


def test_nothing_reads_a_field_scope_does_not_have() -> None:
    open_ = {}
    for rel, text in _sources("current_scope") + _sources("require_scope"):
        if found := missing_scope_fields(text):
            open_[rel] = found
    assert open_ == {}, f"Scope has {sorted(_SCOPE_FIELDS)} only: {open_}"


def test_control_a_read_of_a_field_scope_lacks_is_found() -> None:
    planted = (
        "def asker():\n"
        "    scope = current_scope()\n"
        "    return str(getattr(scope, 'account_id', '') or '') if scope is not None else ''\n"
        "def space():\n"
        "    return require_scope().space\n")
    assert missing_scope_fields(planted) == [(3, "account_id"), (5, "space")]
    fixed = "def asker():\n    scope = current_scope()\n    return scope.asker if scope else ''\n"
    assert missing_scope_fields(fixed) == []


# ── the owner of a space has /unrestricted again ─────────────────────────


@pytest.mark.asyncio
async def test_the_owner_of_a_space_turns_unrestricted_on(tmp_path, monkeypatch) -> None:
    """Spaces enforced, the bound person owns the space: ``/unrestricted`` is
    not refused (it read ``account_id`` and refused every owner)."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent.capacity_commands import apply_capacity_command
    from kazma_core.spaces import identity
    from kazma_core.spaces import scope as sp_scope

    from tests._ledger_here import ledger_store_in

    # This test's own settings and task records; the process's ledger store
    # is put back exactly as it was (tests/conftest.py's folder check).
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    ledger_store_in(tmp_path, monkeypatch)
    asked: list[tuple[str, str]] = []

    def owns(account: str, space: str) -> bool:
        asked.append((account, space))
        return (account, space) == ("owner1", "sp1")

    try:
        monkeypatch.setattr(sp_scope, "spaces_enforced", lambda: True)
        monkeypatch.setattr(identity, "owns_space", owns)
        monkeypatch.setattr(sp_scope, "current_scope", lambda: sp_scope.Scope(space_id="sp1", asker="owner1"))
        done = apply_capacity_command("t-owner-unres", "/unrestricted", actor="owner1")
        assert asked == [("owner1", "sp1")], asked
        assert "space owners" not in (done.reply or "").lower(), done
        monkeypatch.setattr(sp_scope, "current_scope", lambda: sp_scope.Scope(space_id="sp1", asker="member1"))
        refused = apply_capacity_command("t-member-unres2", "/unrestricted", actor="member1")
        assert refused.action == "error" and "space owners" in refused.reply.lower()
    finally:
        cs_mod.reset_config_store()
