"""A contraction is no word asked for (2026-12, the bug an outside review
found).

The token rule (``query_terms._TOKEN``) splits a word at its apostrophe, so
"I've", "didn't", "haven't" gave a question the words "ve", "didn" and
"haven". ``memory_list`` lists what holds EVERY asked word: "List the books
you've recommended" listed nothing that did not also say "I've". The keyword
index was asked for "ve", and a long memory could be cut around "I've".

An earlier fix joined a word across its apostrophe in the token rule itself:
every text was read another way ("O'Brien" one word where the keyword index
holds two), a locked row fell and the question bounds broke. Kept here:

- ``query_terms.text_words`` is the one split of a text into words. An English
  contraction is written apart first: its ending after a letter and an
  apostrophe (straight, curly or the modifier letter: "'ve", "'re", "'ll",
  "'d", "'m", "'s") comes off, and "n't" is "not" beside its word ("didn't"
  is "did not", "can't" "can not", "won't" "will not"). Nothing else changes:
  "O'Brien", "rock'n'roll" and "the 90's" read as before; a text with no
  apostrophe costs the same.
- The keyword index's words, the list tools' asked words, the words a long
  memory is cut around and an event's forms read through it.
- Recall's evidence share (``content_terms``) keeps the token rule as it
  was, declared below: without the fragment the scale lock's two list
  questions with a contraction each showed one more weak line (precision
  0.4384 -> 0.4378) -- the fragment raised a bar, and lowering it is a
  measured change of its own.

Class gate: every call of the token rule or a copy of it, in every package,
is inside ``text_words`` -- or declared with why; a planted call is the control.
"""

from __future__ import annotations

import ast
import sqlite3
from datetime import UTC
from pathlib import Path

import pytest
from kazma_core.memory import benchmark, query_terms
from kazma_core.memory.memory_list import list_memories
from kazma_core.memory.query_terms import search_terms, text_words, word_spans
from kazma_core.memory.schema_v2 import ensure_primary_schema
from kazma_core.memory.word_search import Asked

ROOT = Path(__file__).resolve().parents[1]

#: A question and the words a list tool asks for.
QUESTIONS = [
    ("List every flight number I've given you.", ("list", "flight", "number", "given")),
    ("What are all the books you've recommended to me?", ("book", "recommended")),
    ("Why didn't I go to the gym?", ("gym",)),
    ("I'm wondering what I’ve read", ("wondering", "read")),
    ("What books haven't I read?", ("book", "read")),
    ("Don't you remember what we'd planned?", ("remember", "planned")),
    ("Where's Sara's car? She can't find it and won't say.", ("sara", "car", "find")),
    ("Whatʼs the name they're using?", ("name", "using")),
]


@pytest.mark.parametrize("question,asked", QUESTIONS, ids=[q for q, _ in QUESTIONS])
def test_a_contraction_leaves_no_fragment_among_the_asked_words(question, asked):
    assert Asked.of(question).terms == asked


@pytest.mark.parametrize("text,read", [
    ("Ask O'Brien about rock'n'roll in the 90's", ["Ask", "O", "Brien", "about", "rock", "n", "roll", "in", "the",
                                                   "90", "s"]),
    ("no apostrophe here", ["no", "apostrophe", "here"]),
    ("شنو الكتب اللي ما قريتها؟", ["شنو", "الكتب", "اللي", "ما", "قريتها"]),
])
def test_a_word_that_is_no_contraction_reads_as_before(text, read):
    assert text_words(text) == read == query_terms._TOKEN.findall(text)


def test_the_keyword_index_is_asked_no_fragment():
    asked = search_terms("List every flight number I've given you. I didn't keep them.", asked="")
    assert not {"ve", "didn"} & set(asked)
    assert {"flight", "number", "given"} <= set(asked)


def test_a_long_memory_is_never_cut_around_a_contraction():
    """A question word that is also a fragment ("haven") is no span of a
    memory's "haven't"."""
    text = "I haven't been anywhere safe lately. My safe haven is the cabin."
    assert [text[s:e] for s, e, _ in word_spans(text, frozenset({"haven"}))] == ["haven"]


# ── The list tool finds what was asked, in either language ───────────────

DAY = 86400.0
STORE = {"sessions": [
    {"id": "dune", "day": 10, "kind": "persona", "turns": [
        {"user": "Any novel for the long flight?", "assistant": "I recommended Dune: a great book for a long flight."}]},
    {"id": "dune_ar", "day": 12, "kind": "persona", "turns": [
        {"user": "عطني رواية للرحلة الطويلة", "assistant": "نصحت بكثيب: من أحسن الكتب للرحلة."}]},
    {"id": "coffee", "day": 20, "kind": "persona", "turns": [
        {"user": "I've given up coffee.", "assistant": "Good for you."}]},
], "facts": [], "summaries": []}
ASKED = {"en": ("the books you've recommended", "dune#1"), "ar": ("الكتب اللي نصحت فيها", "dune_ar#1")}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    conn = sqlite3.connect(str(tmp_path / "memory_state.db"))
    conn.row_factory = sqlite3.Row
    ensure_primary_schema(conn)
    refs = benchmark._seed(conn, STORE)
    yield conn, refs
    conn.close()


def _listed(conn, about: str) -> list[str]:
    got = list_memories(conn=conn, tenant_id=benchmark.BENCH_TENANT, about=about,
                        now=benchmark.BASE_TIME + 60 * DAY, zone=UTC)
    return [line["id"] for line in got.lines]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_list_tool_lists_the_recommendation_in_both_languages(store, lang):
    conn, refs = store
    about, ref = ASKED[lang]
    assert _listed(conn, about) == [refs[ref]]


def test_negative_control_the_old_split_lists_nothing(store, monkeypatch):
    """The token rule as it was: "you've" asked for "ve", which the
    recommendation does not hold."""
    conn, refs = store
    monkeypatch.setattr(query_terms, "text_words", query_terms._TOKEN.findall)
    assert _listed(conn, ASKED["en"][0]) == []


# ── The class: every split by the token rule goes through ``text_words`` ──────

#: Where the token rule or a copy of it still splits a text, and why.
DECLARED = {
    "kazma-core/kazma_core/memory/held_facts.py": "indexes where each word of a turn stands, asked only for a "
                                                  "fact's subject (a slug, never a contraction)",
    "kazma-core/kazma_core/memory/query_terms.py:_content_terms": "recall's evidence share: without the fragment "
                                                                  "the scale lock's precision fell 0.4384 -> 0.4378 "
                                                                  "(a measured change of its own)",
}
_METHODS = {"findall", "finditer", "search", "match", "fullmatch", "split", "sub", "subn"}


def _token_splits(source: str, pattern: str) -> list[str]:
    """Where *source* calls the token rule outside ``text_words``: a name bound
    to ``query_terms._TOKEN`` (imported) or to a pattern compiled from the
    same text. ``"function:line"`` each."""
    tree = ast.parse(source)
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("query_terms"):
            bound |= {a.asname or a.name for a in node.names if a.name == "_TOKEN"}
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and node.value.args:
            first = node.value.args[0]
            if isinstance(first, ast.Constant) and first.value == pattern:
                bound |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    out: list[str] = []

    def visit(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr in _METHODS and isinstance(child.func.value, ast.Name)
                    and child.func.value.id in bound and where != "text_words"):
                out.append(f"{where}:{child.lineno}")
            visit(child, inside)

    visit(tree, "<module>")
    return out


def _sources() -> list[Path]:
    return [p for package in ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-cli", "kazma-tui", "kazma-skills")
            for p in (ROOT / package).rglob("*.py") if "__pycache__" not in p.parts]


def _undeclared(rel: str, calls: list[str]) -> list[str]:
    if rel in DECLARED:
        return []
    return [c for c in calls if f"{rel}:{c.split(':')[0]}" not in DECLARED]


def test_every_split_by_the_token_rule_goes_through_text_words():
    pattern = query_terms._TOKEN.pattern
    found = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        if "_TOKEN" not in text and pattern not in text:
            continue
        rel = path.relative_to(ROOT).as_posix()
        if left := _undeclared(rel, _token_splits(text, pattern)):
            found[rel] = left
    assert found == {}
    for key in DECLARED:  # a declaration names a place that still splits so
        rel, _, function = key.partition(":")
        calls = _token_splits((ROOT / rel).read_text(encoding="utf-8"), pattern)
        assert any(not function or c.split(":")[0] == function for c in calls), key


def test_negative_control_a_split_outside_words_is_found():
    planted = ("from kazma_core.memory.query_terms import _TOKEN\n\n"
               "def question_words(text):\n    return _TOKEN.findall(text)\n")
    assert _token_splits(planted, query_terms._TOKEN.pattern) == ["question_words:4"]
    copied = f"import re\n_T = re.compile({query_terms._TOKEN.pattern!r})\nx = _T.findall('a')\n"
    assert _token_splits(copied, query_terms._TOKEN.pattern) == ["<module>:3"]
    assert _undeclared("kazma-core/kazma_core/memory/query_terms.py", ["search_terms:9"]) == ["search_terms:9"]
