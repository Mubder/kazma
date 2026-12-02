"""The parallel set counts each question's own evidence (C3 of the recall
fixes plan, 2026-12-02).

``ask`` counted a question found when any shown round held evidence. The
parallel set asks all its questions of one shared store, so a round that
answers ANOTHER question counted: English 91.7 / Gulf 89.5 / MSA 85.6 % by
that measure were 84.0 / 79.0 / 75.7 % counting each question's own answer
sessions only. A per-question store (dev, the report split) holds no
evidence outside its answer sessions (checked over all 500 questions), so
it reads exactly as before.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lme():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
    finally:
        sys.path.pop(0)
    return longmemeval_bench


def _shared_store(question: str) -> dict:
    """Two questions' sessions in one store: the asked question's answer
    session (s_own, about Huda), and another question's (s_other, about a
    cousin), each round holding its question's evidence."""
    sessions = [
        [{"role": "user", "content": "My sister Huda lives in Salmiya."},
         {"role": "assistant", "content": "Salmiya, noted.", "has_answer": True}],
        [{"role": "user", "content": "My cousin moved to Jabriya, close to the big park.",
          "has_answer": True},
         {"role": "assistant", "content": "Noted, thanks for telling me."}],
        [{"role": "user", "content": "Recommend a film about space."},
         {"role": "assistant", "content": "Try Interstellar."}],
    ]
    return {"question_id": "q1", "question_type": "single-session-user", "question": question, "answer": "Salmiya",
            "question_date": "2023/06/01 (Thu) 10:00", "haystack_sessions": sessions,
            "haystack_session_ids": ["s_own", "s_other", "s_film"],
            "haystack_dates": ["2023/05/10 (Wed) 09:00", "2023/05/11 (Thu) 09:00", "2023/05/12 (Fri) 09:00"],
            "answer_session_ids": ["s_own"]}


@pytest.fixture()
def quiet(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)


def test_another_questions_evidence_round_is_not_this_ones(lme, quiet):
    item = _shared_store("Where did my cousin move, close to the big park?")
    result = lme.ask(item, lme.history_rows(item))
    assert result["shown"] >= 1 and not result["answer_session"]
    assert result["evidence_turn"] is False


def test_the_questions_own_evidence_round_counts(lme, quiet):
    item = _shared_store("Where does my sister Huda live?")
    result = lme.ask(item, lme.history_rows(item))
    assert result["answer_session"] and result["evidence_turn"] is True


def test_negative_control_counting_any_evidence_round_finds_the_other_questions(lme, quiet, monkeypatch):
    """The old measure, rebuilt: any shown round with evidence."""
    item = _shared_store("Where did my cousin move, close to the big park?")
    rows = lme.history_rows(item)
    for entry in rows:  # every evidence round made this question's own
        if entry["evidence"]:
            entry["session"] = "s_own"
    assert lme.ask(item, rows)["evidence_turn"] is True


def test_the_result_names_the_translation_version_and_its_fixes(lme):
    """The set's translation is fixed by versions (C3): the result file says
    which one it was measured on and which fields were fixed, by id and
    field only -- no question text leaves the data folder."""
    held = {"version": 2, "translators": ["deepseek-flash"], "fixes": [
        {"id": "46a3abf7", "field": "question", "before": "BEFORE-TEXT", "after": "AFTER-TEXT", "why": "tanks"}]}
    body = lme.parallel_document(["46a3abf7"], 1, "bge-m3", held, {}, {})
    assert body["translation_version"] == 2
    assert body["translation_fixes"] == ["46a3abf7:question"]
    assert "BEFORE-TEXT" not in repr(body) and "AFTER-TEXT" not in repr(body)


def test_a_translation_with_no_version_is_the_first(lme):
    body = lme.parallel_document(["q1"], 1, "bge-m3", {"translators": ["deepseek-flash"]}, {}, {})
    assert body["translation_version"] == 1 and body["translation_fixes"] == []
