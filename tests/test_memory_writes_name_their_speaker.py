"""Every write of a fact names who said it, and every change of one asks
whose it is (2026-12; Spaces S1-11).

The Memory page's link filed "I" under the one ``user`` entry with no
author, its edit kept another member's fact as their own words, and its
forget let any member close it (``tests/test_memory_page_writes_per_member.py``
has the behaviour). The class, read from the product's source:

1. **A write names its speaker.** Every call of ``mutate_belief`` passes
   ``said_by`` (``speakers.Room.said_by`` or ``Room.writing``; None in a
   personal space), or its function is declared below with why it writes
   no person's words in a shared space.
2. **A change asks whose fact it is.** Every function a person reaches
   (``kazma-ui``, ``kazma-gateway``, the agent's tools) that closes or
   changes a fact -- ``invalidate_belief``, ``end_belief``, ``UPDATE
   beliefs SET`` -- asks the one rule (``speakers.may_change_fact``, or a
   wrapper of it), is a closure of a function that asked, or is declared.
3. **An in-place label is the writer helper's.** Such a function that sets
   ``extraction_method`` files the write by ``speakers.Room.writing``.
4. **One copy of the decision.** No function but ``may_change_fact`` reads a
   member's entry and asks who owns the space.

Each gate has a negative control: the code of before, planted.
"""

from __future__ import annotations

import ast
import functools
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_M = "kazma-core/kazma_core/memory/"
_UI = "kazma-ui/kazma_ui/"
_TOOLS = "kazma-core/kazma_core/agent/tool_builtins/memory.py"

# ── 1. a write names its speaker ─────────────────────────────────────────

#: (file, function) whose mutate_belief call names no speaker, and why.
NO_SPEAKER = {
    (_M + "backfill_v2.py", "_llm_extract_beliefs_from_memories"):
        "V1's memories, read into the owner's personal space (OWNER_SPACE_ID): V1 had no members, and a "
        "personal space's rows name no author",
    (_M + "benchmark.py", "_seed"): "the retrieval benchmark's fixture, on a private database",
    (_M + "benchmark_held.py", "_hold"): "the held-facts benchmark's fixture, on a private database",
    (_M + "benchmark_kinds.py", "_hold"): "the fact-kinds benchmark's fixture, on a private database",
    (_M + "eval_golden.py", "_seed_belief"): "the golden eval's fixture, on a private database",
    (_M + "ego_anchor.py", "anchor_leaf_subject"):
        "the hub's own link (system_tool), never written in a shared space (it asks speakers.room)",
}

# ── 2. a change asks whose fact it is ────────────────────────────────────

#: The rule, and the wrappers that ask it (test_the_wrappers_ask_the_rule).
ASKERS = {"may_change_fact", "_change_refusal", "_belief_change_refusal", "_clear_refusal"}
#: Where a person reaches memory.
PERSON_FACING = (_UI, "kazma-gateway/kazma_gateway/", "kazma-core/kazma_core/agent/tool_builtins/")
#: What closes or changes a fact.
_CLOSERS = {"invalidate_belief", "end_belief", "forget_fact", "forget_belief_source"}
_UPDATE_RE = re.compile(r"UPDATE\s+beliefs\s+SET\b", re.IGNORECASE)

#: (file, function) that changes a fact without asking, and why.
UNASKED = {
    (_UI + "memory_api.py", "_link_entities_sync._restore_link"):
        "the undo of the fact this request itself just wrote",
    (_UI + "memory_api.py", "_merge_entities_sync"):
        "rewires an entity's facts after entity_protection.merge_refusal, which refuses a member's entry "
        "and a shared space's hub as the target; a member's entry is never a source (core)",
    (_TOOLS, "register_memory_tools._mem_merge_entities"):
        "the same merge, by the same merge_refusal",
}

# ── 3. an in-place label is the writer helper's ──────────────────────────

#: The writer helper, and the wrappers that ask it.
WRITERS = {"writing", "_filed_as_said"}


def _product_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines()
            if re.match(r"kazma-[a-z]+/kazma_[a-z]+/", p) and "/tests/" not in p and "_tests/" not in p]


@functools.cache
def _trees() -> tuple[tuple[str, ast.Module], ...]:
    return tuple((p, ast.parse((ROOT / p).read_text(encoding="utf-8"))) for p in _product_files())


def _called(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def _functions(tree: ast.AST):
    """``(qualified name, function, decorated, enclosing function or None)``
    for every function of *tree* ("outer.inner"; a method "Class.method")."""
    stack: list[tuple[str, ast.AST, ast.AST | None]] = [("", tree, None)]
    while stack:
        where, node, enclosing = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{where}.{child.name}" if where else child.name
                yield name, child, bool(child.decorator_list), enclosing
                stack.append((name, child, child))
            elif isinstance(child, ast.ClassDef):
                stack.append((f"{where}.{child.name}" if where else child.name, child, enclosing))
            else:
                stack.append((where, child, enclosing))


def _own(function: ast.AST) -> list[ast.AST]:
    """The nodes of *function* outside the functions nested in it."""
    nested = {id(n) for child in ast.walk(function) if child is not function
              and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) for n in ast.walk(child)}
    return [n for n in ast.walk(function) if id(n) not in nested]


def _calls(nodes: list[ast.AST]) -> set[str]:
    return {_called(n) for n in nodes if isinstance(n, ast.Call)}


def _closes(nodes: list[ast.AST]) -> bool:
    """A closer called, or handed on to be called (``to_thread(invalidate_belief, ...)``)."""
    return bool(_calls(nodes) & _CLOSERS) or any(
        isinstance(n, ast.Name) and n.id in _CLOSERS and isinstance(n.ctx, ast.Load) for n in nodes)


def _sql(nodes: list[ast.AST]) -> list[str]:
    return [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def speakerless_writes(source: str | ast.Module) -> list[str]:
    """The functions of *source* that call ``mutate_belief`` with no
    ``said_by``."""
    tree = ast.parse(source) if isinstance(source, str) else source
    found = []
    for name, function, _decorated, _enclosing in _functions(tree):
        for node in _own(function):
            if (isinstance(node, ast.Call) and _called(node) == "mutate_belief"
                    and "said_by" not in {k.arg for k in node.keywords}):
                found.append(name)
    return sorted(set(found))


def unasked_changes(source: str | ast.Module) -> list[str]:
    """The functions of *source* that close or change a fact and neither ask
    the rule nor are a closure of a function that asked."""
    tree = ast.parse(source) if isinstance(source, str) else source
    asks: dict[int, bool] = {}
    found = []
    # Outer functions first: a closure is judged after the function it is in.
    for name, function, decorated, enclosing in sorted(_functions(tree), key=lambda f: f[0].count(".")):
        own = _own(function)
        asks[id(function)] = bool(_calls(own) & ASKERS)
        changes = _closes(own) or any(_UPDATE_RE.search(s) for s in _sql(own))
        covered = asks[id(function)] or (enclosing is not None and not decorated and asks.get(id(enclosing), False))
        if changes and not covered:
            found.append(name)
    return found


def unfiled_labels(source: str | ast.Module) -> list[str]:
    """The functions of *source* that set a fact's ``extraction_method`` in
    place (``UPDATE beliefs SET ... extraction_method``) without the writer
    helper, nor as a closure (an undo) of a function that filed by it."""
    tree = ast.parse(source) if isinstance(source, str) else source
    files: dict[int, bool] = {}
    found = []
    for name, function, decorated, enclosing in sorted(_functions(tree), key=lambda f: f[0].count(".")):
        own = _own(function)
        files[id(function)] = bool(_calls(own) & WRITERS)
        sets_label = any(_UPDATE_RE.search(s) and re.search(r"extraction_method\s*=", s) for s in _sql(own))
        covered = files[id(function)] or (enclosing is not None and not decorated and files.get(id(enclosing), False))
        if sets_label and not covered:
            found.append(name)
    return found


def _person_facing() -> list[tuple[str, ast.Module]]:
    return [(p, t) for p, t in _trees() if p.startswith(PERSON_FACING)]


def test_every_write_of_a_fact_names_its_speaker() -> None:
    found = {(p, n) for p, t in _trees() for n in speakerless_writes(t)}
    seen = {p for p, t in _trees() if "mutate_belief(" in ast.unparse(t)}
    assert len(seen) >= 10, f"the gate reads {len(seen)} writers: is the source where it looks?"
    undeclared = sorted(found - set(NO_SPEAKER))
    assert not undeclared, (
        "a write of a fact that names no speaker: in a shared space it reads as no one's, or as every "
        f"member's (pass said_by: speakers.Room.writing / Room.said_by): {undeclared}")
    stale = sorted(set(NO_SPEAKER) - found)
    assert not stale, f"declared, and it names its speaker now (or is gone): {stale}"


def test_every_change_a_person_makes_asks_whose_fact_it_is() -> None:
    files = _person_facing()
    assert any(p.endswith("memory_api.py") for p, _t in files), "the gate reads no Memory page"
    found = {(p, n) for p, t in files for n in unasked_changes(t)}
    undeclared = sorted(found - set(UNASKED))
    assert not undeclared, (
        "a person's change or close of a fact that does not ask whose it is (speakers.may_change_fact): "
        f"{undeclared}")
    stale = sorted(set(UNASKED) - found)
    assert not stale, f"declared, and it asks now (or is gone): {stale}"


def test_every_label_set_in_place_is_filed_by_the_writer_helper() -> None:
    found = sorted((p, n) for p, t in _person_facing() for n in unfiled_labels(t))
    assert not found, f"a fact's label set in place without speakers.Room.writing: {found}"
    # The gate reads the edit it is about.
    assert any(n == "_edit_belief_sync" for p, t in _person_facing() if p.endswith("memory_api.py")
               for n, f, _d, _e in _functions(t)
               if any(_UPDATE_RE.search(s) and "extraction_method" in s for s in _sql(_own(f))))


def test_the_wrappers_ask_the_rule_and_the_helper() -> None:
    """Each wrapper named in :data:`ASKERS` / :data:`WRITERS` asks the rule
    or the helper itself (or another wrapper that does)."""
    defined = {n.split(".")[-1]: f for p, t in _trees() if p.startswith((_UI, _M))
               for n, f, _d, _e in _functions(t)}
    for wrappers, rule in ((ASKERS - {"may_change_fact"}, ASKERS), (WRITERS - {"writing"}, WRITERS)):
        for wrapper in sorted(wrappers):
            assert wrapper in defined, f"{wrapper} is gone: take it out of the gate's list"
            assert {_called(n) for n in ast.walk(defined[wrapper]) if isinstance(n, ast.Call)} & (rule - {wrapper}), (
                f"{wrapper} does not ask the rule")


def test_one_copy_of_who_may_change_a_fact() -> None:
    copies = sorted((p, n) for p, t in _trees() for n, f, _d, _e in _functions(t)
                    if {"account_of_entry", "owns_space"} <= {_called(c) for c in ast.walk(f)
                                                              if isinstance(c, ast.Call)})
    assert copies == [(_M + "speakers.py", "may_change_fact")], (
        f"a second copy of who may change a member's fact (ask speakers.may_change_fact): {copies}")


# ── Negative controls: the code of before ────────────────────────────────

OLD_LINK = '''
def _link_entities_sync(body):
    result = mutate_belief(primary, subject, predicate, obj_id, ops_conn=ops, predicate_type="set",
                           extraction_method="user_explicit", tenant_id=_memory_tenant_id(),
                           subject_id=sub_id if subject_is_node else None)
'''

OLD_ROUTES = '''
def register_memory_routes(self):
    @self.app.post("/api/memory/v2/beliefs/{belief_id}/invalidate")
    def _memory_v2_belief_invalidate(belief_id: str):
        return invalidate_belief(belief_id, remove_graph=True, tenant_id=_mem_tid())

    @self.app.post("/api/memory/graph/clear")
    def _memory_graph_clear(request, tenant="", confirm=False):
        conn.execute("UPDATE beliefs SET valid_until=?, invalidated_at=? WHERE tenant_id=?", (now, now, tid))
'''

OLD_EDIT = '''
def _edit_belief_sync(belief_id, payload):
    conn.execute("""UPDATE beliefs SET subject=?, predicate=?, object=?, predicate_type=?,
                    extraction_method='user_explicit', metadata_json=? WHERE id=?""", values)

    def _restore_edit_sync():
        c.execute("UPDATE beliefs SET subject=?, predicate=?, object=?, predicate_type=? WHERE id=?", prior)
'''

OLD_DECISION = '''
def _not_theirs_to_decide(row, tenant_id):
    member = account_of_entry(row.get("subject"))
    if member is None:
        return
    person = bound_asker() or ""
    if person != member and not owns_space(person, tenant_id):
        raise ChangeRefusedError("not_theirs")
'''


def test_negative_control_the_old_link_names_no_speaker() -> None:
    assert speakerless_writes(OLD_LINK) == ["_link_entities_sync"]
    assert speakerless_writes(OLD_LINK.replace("subject_id=", "said_by=writing.said_by, subject_id=")) == []


def test_negative_control_the_old_forget_and_clear_ask_no_one() -> None:
    assert unasked_changes(OLD_ROUTES) == ["register_memory_routes._memory_v2_belief_invalidate",
                                           "register_memory_routes._memory_graph_clear"]
    asked = OLD_ROUTES.replace("        return invalidate_belief(",
                               "        refused = _belief_change_refusal(conn, belief_id, tid)\n"
                               "        return invalidate_belief(")
    assert unasked_changes(asked) == ["register_memory_routes._memory_graph_clear"]


def test_negative_control_the_old_edit_asks_no_one_and_files_nothing() -> None:
    # Its undo is a closure of the edit: judged with it.
    assert unasked_changes(OLD_EDIT) == ["_edit_belief_sync", "_edit_belief_sync._restore_edit_sync"]
    assert unfiled_labels(OLD_EDIT) == ["_edit_belief_sync"]
    fixed = OLD_EDIT.replace("    conn.execute(\"\"\"UPDATE",
                             "    refused = _change_refusal(tid, row['subject'])\n"
                             "    filed = _filed_as_said(tid, subject, obj)\n    conn.execute(\"\"\"UPDATE")
    assert unasked_changes(fixed) == [] and unfiled_labels(fixed) == []


def test_negative_control_the_old_decision_is_a_copy() -> None:
    tree = ast.parse(OLD_DECISION)
    assert [n for n, f, _d, _e in _functions(tree)
            if {"account_of_entry", "owns_space"} <= {_called(c) for c in ast.walk(f) if isinstance(c, ast.Call)}
            ] == ["_not_theirs_to_decide"]


def test_forget_operations_guard_their_own_writes():
    rules = {"forget_episode": "may_forget_turn", "forget_fact": "may_change_fact",
             "forget_belief_source": "may_change_fact", "invalidate_belief": "may_change_fact",
             "forget_mentions": "scan", "scan": "_own_account", "_own_account": "bound_asker"}
    methods = {name: f for p, tree in _trees()
               if p in {_M + file for file in ("forget.py", "hygiene.py", "forget_by_text.py")}
               for name, f, *_ in _functions(tree) if name in rules}
    for name, rule in rules.items():
        assert rule in _calls(_own(methods[name])), name
        bare = ast.parse(f"def {name}(): return delete()").body[0]
        assert rule not in _calls(_own(bare))
    for closer in ("forget_fact", "forget_belief_source"):
        assert unasked_changes(f"def close(): return {closer}(bid)") == ["close"]
