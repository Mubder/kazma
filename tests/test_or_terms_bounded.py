"""A statement made of one OR term per item reads its items in chunks (the C4
review of the recall fixes plan, 2026-12-03).

SQLite's expression tree is at most 1000 deep, and each OR term nests one
deeper: measured on 3.53, 998 terms read and 999 are refused ("Expression tree
is too large"). Recall read the turns around every hit in one statement of a
term per hit, and ``memory_search`` passes the model's limit through: with
1,000 hits the statement failed, the error was logged at DEBUG and every
line lost its follow-ups, unsaid. Two siblings in recall did the same (where
a changed value was said; the facts the recalled turns stated) and the
keyword fallback took a term per word of a question up to 2,000 characters.

Now each reads ``recall._OR_TERMS`` items a statement (``recall._or_chunks``),
the fallback reads at most that many words, and a read that fails is said
(WARNING).

The class gate: every ``" OR ".join`` in the product, read from source, is
inside a loop over ``_or_chunks`` or declared here with what bounds it. A
planted join over hits is the negative control.
"""

from __future__ import annotations

import ast
import sqlite3
import subprocess
from pathlib import Path

import pytest

from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _turns(db: sqlite3.Connection, chats: int) -> list[str]:
    """*chats* chats of two turns: a question, then a follow-up ("Yes, book
    it for Saturday."). Returns the first turns' ids."""
    rows, leads = [], []
    for i in range(chats):
        leads.append(f"e_lead{i:05d}")
        rows += [(f"e_lead{i:05d}", "default", f"chat{i}", 1, f"Can you find a table for {i}?", "I found two.",
                  1000.0 + i),
                 (f"e_next{i:05d}", "default", f"chat{i}", 2, "Yes, book it for Saturday.", "Booked.", 1000.5 + i)]
    with db:
        db.executemany("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                       "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    return leads


def test_more_hits_than_one_statement_holds_keep_their_follow_ups(mem):
    from kazma_core.memory.recall import RecallHit, _with_neighbours

    leads = _turns(mem.db, 1100)
    hits = [RecallHit(id=eid, content="", score=1.0, kind="episode", metadata={"display": "x"}) for eid in leads]
    joined = _with_neighbours(mem.db, hits, "default")
    assert all(h.metadata.get("joined") == [f"e_next{h.id[6:]}"] for h in joined), joined[0].metadata


def test_a_neighbours_read_that_fails_is_said(mem, caplog):
    from kazma_core.memory.recall import RecallHit, _with_neighbours

    leads = _turns(mem.db, 3)
    hits = [RecallHit(id=eid, content="", score=1.0, kind="episode", metadata={"display": "x"}) for eid in leads]
    mem.db.execute("DROP TABLE episodes")
    with caplog.at_level("WARNING", logger="kazma_core.memory.recall"):
        assert _with_neighbours(mem.db, hits, "default") == hits
    assert any("turns beside the recalled turns could not be read" in r.getMessage() for r in caplog.records)


def test_where_a_value_was_said_is_read_for_more_turns_than_one_statement_holds(mem):
    from kazma_core.memory.recall import _stated_in

    leads = _turns(mem.db, 1100)
    found = _stated_in(mem.db, {(f"chat{i}", 1) for i in range(len(leads))}, "default")
    assert len(found) == 1100 and found[("chat7", 1)] == "e_lead00007"


# -- the class gate ---------------------------------------------------------

#: Every ``" OR ".join`` not inside a loop over ``_or_chunks``, by (file,
#: function), with what bounds its terms.
DECLARED = {
    ("kazma-core/kazma_core/memory/chat_history.py", "_ranking"):
        "the past-chat search: its one caller (transcript_recall._terms) keeps at most 6 terms of 2 spellings",
    ("kazma-core/kazma_core/memory/fact_names.py", "name_to_file"): "a kind's words: the fixed _KIND_WORDS table",
    ("kazma-core/kazma_core/memory/forget.py", "_scrub_legacy_copies"): "the columns searched: a fixed set",
    ("kazma-core/kazma_core/memory/forget_by_text.py", "_read"): "a table's columns: a fixed set",
    ("kazma-core/kazma_core/memory/recall.py", "_fts_match_words"):
        "an FTS5 MATCH expression, not SQL: no depth limit (5,000 terms read on 3.53)",
    ("kazma-core/kazma_core/memory/recall.py", "_episode_word_fallback"): "the question's words, at most _OR_TERMS",
    ("kazma-core/kazma_core/memory/schema_v2.py", "_ensure_graph_outbox"): "GRAPH_EDGE_COLUMNS: a fixed set",
    ("kazma-core/kazma_core/memory/state_backend.py", "search_episodes"):
        "Postgres, which has no 1000-deep expression limit; the question's words",
    ("kazma-core/kazma_core/memory/state_backend.py", "search_beliefs"):
        "Postgres, which has no 1000-deep expression limit; the question's words",
    ("kazma-core/kazma_core/memory/sweep_cursors.py", "ensure_cursor_schema"): "a table's columns: a fixed set",
    ("kazma-core/kazma_core/observability/answer_quality.py", "snapshot"): "SIGNALS: a fixed set",
    ("kazma-core/kazma_core/security/vault.py", "erase_space"): "a space's name prefixes: a fixed few",
    ("kazma-core/kazma_core/spaces/space_data.py", "_vault_rows"): "a space's name prefixes: a fixed few",
    ("kazma-core/kazma_core/stores/knowledge.py", "fts_search"): "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/memory_api.py", "_fts_match_expr"): "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/memory_api.py", "_list_entities_sync"): "the id, name and type columns",
    ("kazma-ui/kazma_ui/routes_direct/memory.py", "_every_word_match"): "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/routes_direct/memory.py", "_match_expr"): "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/routes_direct/memory.py", "_memory_v2_beliefs"): "at most four tests: the columns and the ids",
}


def _or_joins(source: str) -> list[tuple[str, int, bool]]:
    """(function, line, chunked) of each ``" OR ".join`` in *source*: chunked
    when a loop around it reads ``_or_chunks``."""
    found: list[tuple[str, int, bool]] = []

    def walk(node: ast.AST, func: str, loops: list[ast.expr]) -> None:
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
            around = [*loops, child.iter] if isinstance(child, (ast.For, ast.AsyncFor)) else loops
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "join"
                    and isinstance(child.func.value, ast.Constant) and child.func.value.value == " OR "):
                chunked = any(isinstance(it, ast.Call) and ast.unparse(it.func).split(".")[-1] == "_or_chunks"
                              for it in around)
                found.append((name, child.lineno, chunked))
            walk(child, name, around)

    walk(ast.parse(source), "<module>", [])
    return found


def _unbounded(files: dict[str, str], declared: dict[tuple[str, str], str]) -> list[str]:
    problems, seen = [], set()
    for rel, source in sorted(files.items()):
        for func, line, chunked in _or_joins(source):
            seen.add((rel, func))
            if not chunked and (rel, func) not in declared:
                problems.append(f"{rel}:{line} {func}: an OR term per item, neither chunked nor declared")
    problems += [f"{rel} {func}: declared, but holds no OR join" for rel, func in sorted(set(declared) - seen)]
    return problems


def _product() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/*.py", "kazma-*/**/*.py"], cwd=REPO, capture_output=True,
                            text=True, check=True).stdout.split()
    assert "kazma-core/kazma_core/memory/recall.py" in listed and len(listed) > 1000
    return {rel: text for rel in sorted(set(listed))
            if " OR " in (text := (REPO / rel).read_text(encoding="utf-8"))}


def test_every_or_term_statement_is_chunked_or_declared():
    files = _product()
    assert _unbounded(files, DECLARED) == []
    chunked = [func for func, _line, ok in _or_joins(files["kazma-core/kazma_core/memory/recall.py"]) if ok]
    assert sorted(chunked) == ["_beliefs_from_turns", "_stated_in", "_with_neighbours"]


def test_control_a_planted_join_over_hits_is_found():
    planted = ("def _read(conn, hits):\n"
               "    marks = ' OR '.join('(id = ?)' for _ in hits)\n"
               "    return conn.execute(f'SELECT 1 WHERE {marks}', hits)\n"
               "def _chunked(conn, hits):\n"
               "    for chunk in _or_chunks(hits):\n"
               "        marks = ' OR '.join('(id = ?)' for _ in chunk)\n")
    assert _unbounded({"planted.py": planted}, {}) == [
        "planted.py:2 _read: an OR term per item, neither chunked nor declared"]
    assert _unbounded({"planted.py": planted}, {("planted.py", "_read"): "why", ("planted.py", "_gone"): "why"}) == [
        "planted.py _gone: declared, but holds no OR join"]
