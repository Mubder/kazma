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
import asyncio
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

#: Every ``" OR ".join`` not iterating a chunk of ``_or_chunks``, by (file,
#: function, what it joins), with what bounds its terms. Each join is its own
#: entry (the recheck: by function, a second join in a declared function
#: went unread).
DECLARED = {
    ("kazma-core/kazma_core/memory/chat_history.py", "_ranking", "there"):
        "the past-chat search: its one caller (transcript_recall._terms) keeps at most 6 terms of 2 spellings",
    ("kazma-core/kazma_core/memory/fact_names.py", "name_to_file", "_KIND_WORDS[kind]"):
        "a kind's words: the fixed _KIND_WORDS table",
    ("kazma-core/kazma_core/memory/forget.py", "_scrub_legacy_copies", "searched"): "the columns searched: a fixed set",
    ("kazma-core/kazma_core/memory/file_turn_copies.py", "<module>", "_FILE_MARKS"):
        "the three marks of a message that carries a file: a fixed set",
    ("kazma-core/kazma_core/memory/file_turn_copies.py", "<module>", "_STEER_MARKS"):
        "the two steer notes' openings: a fixed set",
    ("kazma-core/kazma_core/memory/forget_by_text.py", "_read", "columns"): "a table's columns: a fixed set",
    ("kazma-core/kazma_core/memory/query_terms.py", "any_word_match",
     "dict.fromkeys((w.replace('\"', '') for w in words))"):
        "an FTS5 MATCH expression, not SQL (the Memory page's facts and things search boxes)",
    ("kazma-core/kazma_core/memory/recall.py", "_fts_match_words", "words"):
        "an FTS5 MATCH expression, not SQL: no depth limit (5,000 terms read on 3.53)",
    ("kazma-core/kazma_core/memory/recall.py", "_episode_word_fallback", "words"):
        "the question's words and forms, at most _FALLBACK_WORDS (900, under SQLite's 998)",
    ("kazma-core/kazma_core/memory/schema_v2.py", "_ensure_graph_outbox", "GRAPH_EDGE_COLUMNS"):
        "GRAPH_EDGE_COLUMNS: a fixed set",
    ("kazma-core/kazma_core/memory/state_backend.py", "search_episodes", "terms"):
        "Postgres, which has no 1000-deep expression limit; the question's words",
    ("kazma-core/kazma_core/memory/state_backend.py", "search_beliefs", "terms"):
        "Postgres, which has no 1000-deep expression limit; the question's words",
    ("kazma-core/kazma_core/memory/sweep_cursors.py", "ensure_cursor_schema", "columns"):
        "a table's columns: a fixed set",
    ("kazma-core/kazma_core/observability/answer_quality.py", "snapshot", "SIGNALS"): "SIGNALS: a fixed set",
    ("kazma-core/kazma_core/security/vault.py", "erase_space", "prefixes"): "a space's name prefixes: a fixed few",
    ("kazma-core/kazma_core/spaces/space_data.py", "_vault_rows", "prefixes"): "a space's name prefixes: a fixed few",
    ("kazma-core/kazma_core/spaces/space_data.py", "_chat_where", "terms"):
        "at most three tests: the space's chats, its person's senders and the reply's stamp, each one IN list",
    ("kazma-core/kazma_core/spaces/space_data.py", "_pg_where", "clauses"):
        "at most two tests: the space column and the threads, which go as one array",
    ("kazma-core/kazma_core/stores/knowledge.py", "fts_search", "dict.fromkeys(terms)"):
        "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/memory_api.py", "_list_entities_sync", "written.values()"): "the id, name and type columns",
    ("kazma-ui/kazma_ui/routes_direct/memory.py", "_every_word_match", "forms"): "an FTS5 MATCH expression, not SQL",
    ("kazma-ui/kazma_ui/routes_direct/memory.py", "_memory_v2_beliefs", "either"):
        "at most four tests: the columns and the ids",
}


def _joined(call: ast.Call) -> str:
    """What a join joins: its generator's iterable, or its argument."""
    arg = call.args[0] if call.args else None
    if isinstance(arg, (ast.GeneratorExp, ast.ListComp)):
        return ast.unparse(arg.generators[0].iter)
    return ast.unparse(arg) if arg is not None else ""


def _or_joins(source: str) -> list[tuple[str, int, str, bool]]:
    """(function, line, what it joins, chunked) of each ``" OR ".join`` in
    *source*: chunked when it joins the chunk variable of a loop around it
    over ``_or_chunks`` (the recheck: a loop alone, its join over the whole
    list, passed)."""
    found: list[tuple[str, int, str, bool]] = []

    def walk(node: ast.AST, func: str, chunks: frozenset[str]) -> None:
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
            inner = chunks
            if (isinstance(child, (ast.For, ast.AsyncFor)) and isinstance(child.iter, ast.Call)
                    and ast.unparse(child.iter.func).split(".")[-1] == "_or_chunks"
                    and isinstance(child.target, ast.Name)):
                inner = chunks | {child.target.id}
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "join"
                    and isinstance(child.func.value, ast.Constant) and child.func.value.value == " OR "):
                over = _joined(child)
                found.append((name, child.lineno, over, over in chunks))
            walk(child, name, inner)

    walk(ast.parse(source), "<module>", frozenset())
    return found


def _unbounded(files: dict[str, str], declared: dict[tuple[str, str, str], str]) -> list[str]:
    problems, seen = [], set()
    for rel, source in sorted(files.items()):
        for func, line, over, chunked in _or_joins(source):
            seen.add((rel, func, over))
            if not chunked and (rel, func, over) not in declared:
                problems.append(f"{rel}:{line} {func}: an OR term per item of {over}, neither chunked nor declared")
    problems += [f"{rel} {func} {over}: declared, but no such OR join"
                 for rel, func, over in sorted(set(declared) - seen)]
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
    chunked = [func for func, _line, _over, ok in _or_joins(files["kazma-core/kazma_core/memory/recall.py"]) if ok]
    assert sorted(chunked) == ["_beliefs_from_turns", "_stated_in", "_with_neighbours"]


def test_control_a_planted_join_over_hits_is_found():
    planted = ("def _read(conn, hits):\n"
               "    marks = ' OR '.join('(id = ?)' for _ in hits)\n"
               "    return conn.execute(f'SELECT 1 WHERE {marks}', hits)\n"
               "def _chunked(conn, hits):\n"
               "    for chunk in _or_chunks(hits):\n"
               "        marks = ' OR '.join('(id = ?)' for _ in chunk)\n"
               "def _looped(conn, hits):\n"
               "    for chunk in _or_chunks(hits):\n"
               "        marks = ' OR '.join('(id = ?)' for _ in hits)\n"
               "def _two(conn, hits, cols):\n"
               "    a = ' OR '.join(c for c in cols)\n"
               "    b = ' OR '.join('(id = ?)' for _ in hits)\n")
    assert _unbounded({"planted.py": planted}, {("planted.py", "_two", "cols"): "a fixed set"}) == [
        "planted.py:2 _read: an OR term per item of hits, neither chunked nor declared",
        "planted.py:9 _looped: an OR term per item of hits, neither chunked nor declared",
        "planted.py:12 _two: an OR term per item of hits, neither chunked nor declared"]
    assert _unbounded({"planted.py": planted}, {("planted.py", "_read", "hits"): "why",
                                                ("planted.py", "_looped", "hits"): "why",
                                                ("planted.py", "_two", "cols"): "why",
                                                ("planted.py", "_two", "hits"): "why",
                                                ("planted.py", "_gone", "x"): "why"}) == [
        "planted.py _gone x: declared, but no such OR join"]


# -- the C4 review's recheck: a failed read is said; the limit is bounded ------


def _search(query: str, **kwargs) -> str:
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    return asyncio.run(registry.get_tool("memory_search").func(query=query, **kwargs))


def test_a_failed_read_beside_a_hit_marks_the_result(mem):
    """``RecallResult.beside_unread``: the follow-ups could not be read, and
    the recall says so (the recheck: it was only logged). Control: a read
    that works leaves it unset."""
    from kazma_core.memory import recall as rc
    from kazma_core.memory.recall import RecallHit, _with_neighbours

    leads = _turns(mem.db, 3)
    hits = [RecallHit(id=eid, content="", score=1.0, kind="episode", metadata={"display": "x"}) for eid in leads]
    memo: dict = {}
    token = rc._QUERY_MEMO.set(memo)
    try:
        _with_neighbours(mem.db, hits, "default")
        assert "beside_unread" not in memo
        mem.db.execute("DROP TABLE episodes")
        _with_neighbours(mem.db, hits, "default")
    finally:
        rc._QUERY_MEMO.reset(token)
    assert memo["beside_unread"] is True


@pytest.mark.parametrize(("query", "words"), [
    ("what did we book for saturday", "could not be read just now"),
    ("شنو حجزنا يوم السبت", "تعذّرت قراءتها الآن"),
])
def test_the_search_says_what_it_could_not_read_in_the_questions_language(mem, monkeypatch, query, words):
    from kazma_core.memory.recall import RecallHit, RecallResult

    hit = RecallHit(id="e1", content="We booked a table.", score=1.0, kind="episode", metadata={"display": "x"})
    result = RecallResult(beliefs=[], episodes=[hit])
    result.beside_unread = True
    monkeypatch.setattr("kazma_core.memory.recall.recall", lambda *a, **k: result)
    assert words in _search(query)
    result.beside_unread = False
    assert words not in _search(query)


def test_the_limit_is_bounded_at_the_tool_and_in_recall(mem, monkeypatch):
    """The model's limit reached recall whole, and a recall's id lists fail
    past SQLite's 32,766 variables (the recheck): both bound it."""
    from kazma_core.memory import recall as rc
    from kazma_core.memory.limits import RECALL_LIMIT_MAX
    from kazma_core.memory.recall import RecallResult

    asked = []
    real = rc._recall
    monkeypatch.setattr(rc, "_recall", lambda *a, **k: asked.append(k["limit"]) or real(*a, **k))
    rc.recall("where do I live", conn=mem.db, tenant_id="default", limit=50_000, local_only=True)
    assert asked == [RECALL_LIMIT_MAX]
    seen = []
    monkeypatch.setattr("kazma_core.memory.recall.recall",
                        lambda q, **k: seen.append(k["limit"]) or RecallResult([], []))
    _search("where do I live", limit=50_000)
    assert seen == [RECALL_LIMIT_MAX]


@pytest.mark.parametrize(("query", "words"), [
    ("where do I live", "At most 100 memories of each kind are searched for (asked for 50000)"),
    ("وين أسكن", "لا يُبحث عن أكثر من 100 من كل نوع من الذكريات (طُلب 50000)"),
])
def test_a_cut_limit_is_said_in_the_questions_language(mem, monkeypatch, query, words):
    """The limit was cut silently: the model asked for 50,000 and read 100
    as everything there is (the recheck of 2081c77fa). A limit within the
    bound says nothing (the control)."""
    from kazma_core.memory.recall import RecallHit, RecallResult

    hit = RecallHit(id="e1", content="I live in Porto.", score=1.0, kind="episode", metadata={"display": "x"})
    monkeypatch.setattr("kazma_core.memory.recall.recall", lambda *a, **k: RecallResult(beliefs=[], episodes=[hit]))
    assert words in _search(query, limit=50_000)
    assert words not in _search(query, limit=100) and "e1" in _search(query, limit=100)


def test_a_long_arabic_question_keeps_its_forms_in_the_keyword_fallback(mem):
    """The fallback took the first 200 search words, and a question's Arabic
    forms come after all its words: "كلبي" lost "كلب" (the recheck's nit).
    At ``_FALLBACK_WORDS`` a question of 2,000 characters keeps them."""
    import itertools

    from kazma_core.memory.recall import _FALLBACK_WORDS, _episode_word_fallback, _search_words

    with mem.db:
        mem.db.execute("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                       "created_at) VALUES ('e_dog', 'default', 'dogs', 1, 'أخذت الكلب للبيطري', 'تمام.', 1.0)")
    letters = "بتثجحخدذرزسشصضطظعغفقكلمنهو"
    filler = ["".join(w) + "ان" for w in itertools.islice(itertools.product(letters, repeat=2), 300)]
    question = "كلبي " + " ".join(filler)
    assert len(question) < 2000
    words = _search_words(question, asked=question)
    assert len(words) > 200 and "كلب" in words[200:] and len(words) <= _FALLBACK_WORDS
    shown = [h.id for h in _episode_word_fallback(mem.db, question, "default", 5)]
    assert shown == ["e_dog"]
