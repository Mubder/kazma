"""A fact forgotten by its id leaves every copy, as a forgotten turn's facts do (2026-12).

Two holes in the facts a forget reaches by id rather than by their turn:

- The convergence pass ("forget convergence", ``forget.enforce_ledger``)
  sweeps a fact written late for a turn already forgotten -- a fact pass that
  read the turn before its forget landed. It emptied the row and nothing
  else: the fact's value stayed in the audit log (``memory_audit_log``) and
  its vector in the remote index. A member's entry forgotten
  (``forget_entry``) kept the audit log's values and the full-text index's
  words the same way, and old tombstones finished on the pass kept both.
- "Forget this fact" in chat (``memory_invalidate`` with
  ``forget_source_turn``) ended the fact and forgot the turn it came from. A
  fact with no source turn -- a note, a link, an import -- was only ended:
  its value, vector, index words and audit rows stayed.

Behaviour, through the real memory databases and a recording remote index,
in English and Arabic: each fails on the code before (the sweep, the entry
forget and the tool emptied the row alone). Control: a fact the user only
says is wrong is ended and keeps its history.

Gates read the source: every function of ``memory/forget.py`` that empties
facts reaches the remote index and the audit log after its commit
(``_after_facts``, ``_facts_gone_everywhere`` or ``_scrub_ops_ids``), and
every chat tool that forgets a fact's source turn forgets the fact itself.
Each is run on yesterday's code planted as its negative control.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import sqlite3
from pathlib import Path

import pytest

from kazma_core.memory import forget
from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]
FORGET = REPO / "kazma-core" / "kazma_core" / "memory" / "forget.py"
TOOLS = REPO / "kazma-core" / "kazma_core" / "agent" / "tool_builtins"

WORDS = {"en": "Zephyrinox", "ar": "قنطرينوس"}
QUESTIONS = {"en": "Please note my project codename.", "ar": "سجّل اسم مشروعي الرمزي من فضلك."}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    for var in ("KAZMA_PRODUCTION", "KAZMA_MULTI_USER", "KAZMA_MEMORY_ENFORCE_TENANT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("kazma_core.memory.forget.chat_keys", lambda key, **_: [key])
    yield from open_mem(tmp_path, monkeypatch)


def _holding(mem, word: str) -> set[str]:
    """``[ops:]table.column`` of every value in both memory databases that
    holds *word* -- in text, or in a full-text index segment (its tail)."""
    tail = word[2:].lower().encode("utf-8")
    found: set[str] = set()
    for prefix, name in (("", "memory_state.db"), ("ops:", "memory_ops.db")):
        conn = sqlite3.connect(str(mem.dir / name))
        try:
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                cur = conn.execute(f'SELECT * FROM "{table}"')  # nosec B608 - a table name read from the schema
                cols = [d[0] for d in cur.description]
                for row in cur.fetchall():
                    for col, value in zip(cols, row, strict=True):
                        if (isinstance(value, str) and word.lower() in value.lower()) or (
                                isinstance(value, bytes) and tail in value.lower()):
                            found.add(f"{prefix}{table}.{col}")
        finally:
            conn.close()
    return found


def _fact(mem, word: str, **source) -> str:
    from kazma_core.memory.belief_mutation import mutate_belief

    made = mutate_belief(mem.db, "user", "project_codename", f"{word} alpha", ops_conn=mem.ops,
                         predicate_type="functional", extraction_method="user_explicit", **source)
    mem.db.commit()
    fid = made["belief_id"]
    # What the fact left beside its row: the audit log's event, its vector.
    assert any(h.startswith("ops:memory_audit_log") for h in _holding(mem, word)), _holding(mem, word)
    assert fid in mem.vectors.held
    return fid


def _value(mem, fid: str) -> str:
    row = mem.db.execute("SELECT object FROM beliefs WHERE id = ?", (fid,)).fetchone()
    return str(row[0]) if row is not None else ""


# ── the convergence pass ─────────────────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_fact_the_pass_sweeps_late_leaves_the_audit_log_and_the_remote_index(mem, lang):
    word = WORDS[lang]
    fid = _fact(mem, word, source_session="chat-late", source_turn=1)
    # The forget lands after the fact pass read the turn.
    assert forget.keep_turn_out("chat-late", 1, QUESTIONS[lang], tenant_id="default")
    out = forget.enforce_ledger(mem.db)
    assert out["facts"] >= 1
    assert _value(mem, fid) == ""
    assert fid not in mem.vectors.held
    assert _holding(mem, word) == set()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_members_entry_forgotten_leaves_the_audit_log_and_the_index(mem, lang):
    from kazma_core.memory.belief_mutation import mutate_belief

    word = WORDS[lang]
    made = mutate_belief(mem.db, "member_sara", "favorite_food", f"{word} stew", ops_conn=mem.ops,
                         predicate_type="functional", extraction_method="user_stated", tenant_id="team-1")
    mem.db.commit()
    assert any(h.startswith("ops:memory_audit_log") for h in _holding(mem, word))
    out = forget.forget_entry("member_sara", tenant_id="team-1")
    assert out["ok"] and out["facts"] == [made["belief_id"]]
    assert made["belief_id"] not in mem.vectors.held
    assert _holding(mem, word) == set()


# ── "forget this fact" in chat ───────────────────────────────────────────


def _tools():
    from kazma_core.agent.tool_builtins.memory import register_memory_tools

    class _Registry:
        def __init__(self):
            self.tools = {}

        def register(self, **_kw):
            def wrap(fn):
                self.tools[fn.__name__] = fn
                return fn
            return wrap

    registry = _Registry()
    register_memory_tools(registry)
    return registry.tools


def _invalidate(fid: str, forget_source_turn: bool) -> dict:
    return json.loads(asyncio.run(_tools()["memory_invalidate"](fid, forget_source_turn)))


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_forgetting_a_fact_with_no_source_turn_leaves_nothing_of_it(mem, lang):
    word = WORDS[lang]
    fid = _fact(mem, word)  # a note's or an import's fact: no source turn
    out = _invalidate(fid, True)
    assert out["ok"] and out["source_turn"]["error"] == "no_source_turn"
    assert _value(mem, fid) == ""
    assert fid not in mem.vectors.held
    assert _holding(mem, word) == set()
    assert out["fact_forgotten"]["ok"]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_forgetting_a_fact_with_a_source_turn_leaves_nothing_of_it(mem, lang):
    from kazma_core.memory.dual_write import mirror_episode

    word = WORDS[lang]
    mirror_episode(session_id="chat-told", turn_number=1, user_text=f"My codename is {word} alpha.",
                   assistant_text="Noted.")
    fid = _fact(mem, word, source_session="chat-told", source_turn=1)
    out = _invalidate(fid, True)
    assert out["ok"]
    assert _value(mem, fid) == ""
    assert _holding(mem, word) == set()
    assert out["fact_forgotten"]["ok"]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_a_fact_the_user_says_is_wrong_is_ended_and_kept(mem, lang):
    word = WORDS[lang]
    fid = _fact(mem, word)
    out = _invalidate(fid, False)
    assert out["ok"] and "fact_forgotten" not in out
    assert _value(mem, fid) == f"{word} alpha"  # ended, its history kept
    row = mem.db.execute("SELECT invalidated_at FROM beliefs WHERE id = ?", (fid,)).fetchone()
    assert row[0] is not None


def test_a_forgotten_fact_is_journaled_and_a_restore_forgets_it_again(mem):
    from kazma_core.memory import forget_journal

    word = WORDS["en"]
    fid = _fact(mem, word)
    before = mem.dir / "memory_state.before.db"
    with sqlite3.connect(str(before)) as copy:
        mem.db.backup(copy)
    copy.close()
    assert forget.forget_fact(fid, tenant_id="default")["ok"]
    with sqlite3.connect(str(before)) as copy:
        copy.backup(mem.db)  # the older copy restored
    copy.close()
    assert _value(mem, fid) == f"{word} alpha"
    conn = sqlite3.connect(str(mem.dir / "memory_state.db"))
    conn.row_factory = sqlite3.Row
    try:
        assert forget_journal.pending(conn)
        forget.converge(conn)
    finally:
        conn.close()
    assert _value(mem, fid) == ""


def test_another_spaces_fact_reads_as_not_found(mem):
    from kazma_core.memory.belief_mutation import mutate_belief

    made = mutate_belief(mem.db, "user", "pet", "Rex", ops_conn=mem.ops, predicate_type="functional",
                         extraction_method="user_stated", tenant_id="team-2")
    mem.db.commit()
    assert forget.forget_fact(made["belief_id"], tenant_id="team-1") == {"ok": False, "error": "not_found"}
    assert _value(mem, made["belief_id"]) == "Rex"


# ── gate: every forget of facts reaches the remote index and the audit log ─

#: The helpers that empty fact rows (no value, no vector).
EMPTIERS = frozenset({"_forget_fact_rows", "_forget_turn_facts", "_forget_chat_facts",
                      "_forget_archived_facts", "_scrub_archived_rows"})
#: What reaches the remote vector index and the audit log after the commit.
FINISHERS = frozenset({"_after_facts", "_facts_gone_everywhere", "_scrub_ops_ids"})


def _functions(source: str) -> dict[str, set[str]]:
    """Each top-level function of *source*: the names it calls."""
    out: dict[str, set[str]] = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = {
                n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute))
            }
    return out


def facts_left_behind(source: str) -> list[str]:
    """Every function that empties facts (calls an emptier) without reaching
    the remote index and the audit log itself -- the emptiers aside, each is
    a step of a caller that does."""
    return sorted(name for name, calls in _functions(source).items()
                  if name not in EMPTIERS and calls & EMPTIERS and not calls & FINISHERS)


def test_every_forget_of_facts_reaches_the_remote_index_and_the_audit_log():
    source = FORGET.read_text(encoding="utf-8")
    callers = sorted(n for n, calls in _functions(source).items() if n not in EMPTIERS and calls & EMPTIERS)
    # The gate sees the forgets it guards.
    assert {"enforce_ledger", "forget_entry", "finish_old_tombstones", "_apply_mentions", "forget_chat",
            "_forget_turn_steps"} <= set(callers), callers
    assert facts_left_behind(source) == []


@pytest.mark.parametrize("planted", [
    # Yesterday's sweep: the facts emptied, nothing after the commit.
    ("    _facts_gone_everywhere(conn, swept)\n", ""),
    # Yesterday's entry forget: the mirror and the vectors, no audit log.
    ("        remote = _facts_gone_everywhere(conn, {str(r[\"id\"]): owner for r in rows})\n",
     "        remote = [_delete_remote_vector(conn, str(r[\"id\"]), owner) for r in rows]\n"),
])
def test_negative_control_yesterdays_forgets_are_caught(planted):
    source = FORGET.read_text(encoding="utf-8").replace("\r\n", "\n")
    old, new = planted
    assert source.count(old) == 1, old
    assert facts_left_behind(source.replace(old, new)), old


# ── gate: a chat tool that forgets a fact's turn forgets the fact ────────


def facts_only_ended(source: str) -> list[str]:
    """Functions that forget a fact's source turn (``forget_belief_source``)
    and not the fact itself (``forget_fact``)."""
    return sorted(name for name, calls in _functions_deep(source).items()
                  if "forget_belief_source" in calls and "forget_fact" not in calls)


def _own_calls(fn: ast.AST) -> set[str]:
    """The names *fn* calls in its own body: a function nested in it is its own."""
    names: set[str] = set()
    todo = list(ast.iter_child_nodes(fn))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            names.add(node.func.id if isinstance(node.func, ast.Name) else node.func.attr)
        todo.extend(ast.iter_child_nodes(node))
    return names


def _functions_deep(source: str) -> dict[str, set[str]]:
    """Every function, nested ones included, with the names it calls itself."""
    return {node.name: _own_calls(node) for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_every_chat_tool_that_forgets_a_facts_turn_forgets_the_fact():
    seen = 0
    for path in sorted(TOOLS.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "forget_belief_source" not in source:
            continue
        seen += 1
        assert facts_only_ended(source) == [], path.name
    assert seen >= 1  # the gate reads the tool that forgets a fact


def test_negative_control_yesterdays_tool_only_ends_the_fact():
    source = (TOOLS / "memory.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    old = re.search(r"\n\s+result\[\"fact_forgotten\"\] = forget_fact\(bid, tenant_id=tenant\)\n", source)
    assert old is not None
    assert facts_only_ended(source.replace(old.group(0), "\n")) == ["_mem_invalidate"]
