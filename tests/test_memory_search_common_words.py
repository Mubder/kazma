"""The Memory page's search boxes do not find by common words (2026-12-06, live).

The facts search (``/api/memory/v2/beliefs``) and the things search
(``memory_api._fts_match_expr``) ORed every typed word into the full-text
query, "the", "by", "في" and "من" too: a search for "the book by Tolkien"
listed every fact that says "the", and the one about Tolkien was lost among
them. Both now ask ``query_terms.any_word_match``: the content words, the
stopwords of both languages dropped. The old expression is the negative
control.
"""

from __future__ import annotations

import sqlite3

import pytest

FACTS = [
    ("b_walk", "user", "enjoys", "the morning walk by the sea"),
    ("b_author", "user", "favourite_author", "Tolkien"),
    ("b_walk_ar", "user", "يحب", "المشي في الصباح من البيت"),
    ("b_author_ar", "user", "كاتبه_المفضل", "تولكين"),
]


def _old_expression(text: str) -> str:
    """The facts search's expression before 2026-12: every token of two letters."""
    toks: list[str] = []
    for part in text.lower().replace("-", " ").split():
        cleaned = "".join(c for c in part if c.isalnum())
        if len(cleaned) >= 2 and cleaned not in toks:
            toks.append(cleaned)
    return " OR ".join(toks)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema
    from kazma_core.paths import memory_ops_db, primary_memory_db

    primary = sqlite3.connect(primary_memory_db())
    ensure_primary_schema(primary)
    ops = sqlite3.connect(memory_ops_db())
    ensure_ops_schema(ops)
    with primary:
        primary.executemany(
            "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, confidence, "
            "structural_importance, valid_from, ingested_at) VALUES (?, 'default', ?, ?, 'set', ?, 1.0, 2, 1.0, 1.0)",
            FACTS)
    primary.close()
    ops.close()

    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    return TestClient(create_app())


def _found(client, query: str) -> set[str]:
    resp = client.get("/api/memory/v2/beliefs", params={"q": query})
    assert resp.status_code == 200, resp.text
    return {b["id"] for b in resp.json()["beliefs"]}


@pytest.mark.parametrize(("query", "wanted"), [
    ("the book written by Tolkien", {"b_author"}),
    ("الكتاب اللي كتبه تولكين في الحرب", {"b_author_ar"}),
])
def test_a_search_finds_the_rare_word_not_every_common_one(client, query, wanted):
    assert _found(client, query) == wanted


def test_a_search_of_only_common_words_reads_them_as_written(client):
    """Nothing but common words: the query as written ("by the sea")."""
    assert _found(client, "by the sea") == {"b_walk"}


def test_negative_control_the_old_expression_found_by_common_words(client, monkeypatch):
    from kazma_core.memory import query_terms

    monkeypatch.setattr(query_terms, "any_word_match", _old_expression)
    assert _found(client, "the book written by Tolkien") >= {"b_author", "b_walk"}
    assert _found(client, "الكتاب اللي كتبه تولكين في الحرب") >= {"b_author_ar", "b_walk_ar"}


@pytest.mark.parametrize(("text", "asked"), [
    ("the book written by Tolkien", {"book", "written", "tolkien"}),
    ("kazma_ai_admin", {"kazma", "ai", "admin"}),  # each word of an id finds a thing (2026-10-03)
    ("الكتاب اللي كتبه تولكين خلال الحرب", {"الكتاب", "كتاب", "كتبه", "تولكين", "الحرب", "حرب"}),
    ("by the way", set()),
])
def test_the_things_search_asks_the_content_words_only(text, asked):
    from kazma_ui.memory_api import _fts_match_expr

    expression = _fts_match_expr(text)
    assert {w.strip('"') for w in expression.split(" OR ") if w} == asked


@pytest.mark.parametrize(("english", "arabic"), [
    ("What was the name of the shop Hamdan told me about while we were driving during the trip?",
     "شنو اسم المحل اللي قال عنه حمدان لما كنا نسوق خلال الرحلة عشان كذا؟"),
])
def test_a_long_questions_common_words_do_not_count_as_its_words(english, arabic):
    """Recall's words of a question (``content_terms``): a conjunction or a
    clause word ("while", "during"; "لما", "خلال", "عشان", "كذا") is no word
    a memory is found by, in either language, so the rare name keeps its
    share of the question."""
    from kazma_core.memory.query_terms import content_terms

    assert not {"while", "during"} & set(content_terms(english))
    assert not {"لما", "خلال", "عشان", "كذا"} & set(content_terms(arabic))
    assert "hamdan" in content_terms(english) and "حمدان" in content_terms(arabic)
