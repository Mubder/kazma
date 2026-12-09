"""Gates: a forgotten turn is named by its question, never by its number
alone (section 15 I, 2026-12; section 28: each gate with a negative control).

A turn's number is a count of the user messages in the list a writer holds:
the live writer counts the graph's state, turn reconcile counts the stored
chat, and a trimmed state counts again from a lower number. Two failures
followed from code keyed on the number:

- a reader compared a ledger row's question hash to ``question_sha(text)``
  itself, with the number beside it: a copy numbered otherwise, or a row
  written before the hash took the user's words alone, was not the turn
  (``forget.held_question`` / ``_names_question`` compare by every key a
  question may be held under, at any number);
- a forget took a turn's facts, notes, changes and archived copies by chat
  and number: forgetting one turn emptied another's facts. Each such take
  keeps to the forgotten question (``forget._of_question_sql`` /
  ``_SPARED``: the other remembered turns of its number, ``changes.forget_turn(spared_shas=)``).

Both are read from the git-listed source.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests._keyword_gate import ROOT, product_sources
from tests._source_segment import source_segment

# ── 1. a ledger hash is compared through the shared matcher ───────────────


def _calls_question_sha(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            func = sub.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name == "question_sha":
                return True
    return False


def _own_compares(source: str, path: str) -> list[str]:
    """Each comparison (``==``, ``!=``, ``in``, ``not in``) one side of which
    computes ``question_sha(...)``: a ledger hash compared by one key."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare) and any(
                _calls_question_sha(side) for side in (node.left, *node.comparators)):
            out.append(f"{path}:{node.lineno}")
    return out


def test_no_reader_compares_a_ledger_hash_by_one_key():
    found = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if "/tests/" in rel or not path.exists():
            continue
        source = path.read_text(encoding="utf-8")
        if "question_sha" in source:
            found += _own_compares(source, rel)
    assert found == [], (
        "compare a ledger row's hash with forget._names_question / held_question (every key a question "
        f"is held under, at any number): {found}")


def test_the_compare_gate_sees_todays_and_yesterdays_compares():
    """Negative control: the compares the fix replaced are each caught."""
    planted = (
        "def a(r, sha):\n    return question_sha(r) == sha\n"
        "def b(turns, row):\n    return (int(row[0]), question_sha(row[1])) in turns\n"
        "def c(msg, shas):\n    return forget.question_sha(msg) in shas\n"
        "def d(r, sha):\n    return _names_question(sha, r)\n"
    )
    assert _own_compares(planted, "planted") == ["planted:2", "planted:4", "planted:6"]


# ── 2. a forget of one turn keeps to its question ─────────────────────────

#: Where a forget takes what one turn left: facts, archived facts, notes,
#: changes. Each statement scoped to a turn's number is in a function that
#: also scopes it to the turn's question.
FORGET_MODULES = ("kazma-core/kazma_core/memory/forget.py", "kazma-core/kazma_core/memory/changes.py")
#: A statement scoped to one turn of a chat by its number.
_BY_NUMBER = re.compile(r"source_turn'?\)? = |chat_turn'\) = |source_turn = f\.turn_number")
#: What scopes it to the question.
_BY_QUESTION = ("_of_question_sql", "_SPARED", "TURN_SHA", "spared_shas")
#: Functions that read a turn by number and take nothing of another turn.
TAKES_NOTHING = {
    # The memories of a turn already forgotten (tombstones): a list of ids
    # whose summaries are emptied, nothing taken from a remembered turn.
    "_forgotten_of_turn": "reads tombstones only",
}


def _by_number_without_question(source: str, path: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = source_segment(source, node) or ""
        own = [s for s in ast.walk(node) if isinstance(s, ast.Constant) and isinstance(s.value, str)
               and _BY_NUMBER.search(s.value)]
        if own and node.name not in TAKES_NOTHING and not any(k in body for k in _BY_QUESTION):
            out.append(f"{path}:{node.name}")
    return out


def test_every_take_of_one_turn_keeps_to_its_question():
    found = []
    for rel in FORGET_MODULES:
        found += _by_number_without_question((ROOT / rel).read_text(encoding="utf-8"), rel)
    assert found == [], f"a forget of one turn takes by its number alone (another turn may hold it): {found}"


def test_the_take_gate_sees_yesterdays_fact_take():
    """Negative control: the fact take before the fix, and one that keeps to
    the question."""
    planted = '''
def _forget_turn_facts(conn, keys, turn):
    sql = ("SELECT id FROM beliefs WHERE tenant_id = ? AND source_turn = ? AND source_session IN (?)")
    return conn.execute(sql, (1, turn, keys)).fetchall()

def _kept(conn, keys, turn):
    sql = "SELECT id FROM beliefs WHERE source_turn = ?"
    clause, more = _of_question_sql("x")
    return conn.execute(sql + clause, more).fetchall()
'''
    assert _by_number_without_question(planted, "planted") == ["planted:_forget_turn_facts"]


def test_the_modules_the_take_gate_reads_still_take_by_number():
    """The gate reads live code: each module still holds takes by number."""
    for rel in FORGET_MODULES:
        assert _BY_NUMBER.search(Path(ROOT / rel).read_text(encoding="utf-8")), rel
