"""An Arabic memory's word behind "and", and a question's plural in "-ات",
meet their plain word (2026-12, step 6 of a model consult on how recall
shows its memories).

- Word coverage compared whole words: a memory's "ودبي" ("and Dubai") did not
  hold a question's "دبي", where "and Dubai" holds "Dubai" in English. The
  keyword search and the cut already read "و"/"ف" before a word by the one
  rule for a one-letter prefix (``query_terms.without_prefix``); coverage now
  reads it the same way.
- A question's "اشتراكات" (subscriptions) meets a memory's "اشتراك", as
  "subscriptions" meets "subscription": the question's side only, and four
  letters left, so "بنات" is no "بن".

The prefix-rule gate (``tests/test_memory_prefix_rule.py``) holds that both
readers ask the one rule. Measured: Kazma's benchmark and every lock as
before; the parallel set, Gulf evidence 82.3 -> 82.9 %, MSA 77.9 -> 78.5 %.
"""

from __future__ import annotations

import pytest
from kazma_core.memory import query_terms
from kazma_core.memory.query_terms import _asked_forms, content_terms, coverage

AND_CASES = [
    ("كم مرة رحت دبي؟", "رحت السوق ودبي الشهر الماضي", "How many times did I go to Dubai?",
     "I went to the market and Dubai last month"),
    ("وين المطعم الياباني؟", "رحنا السينما فالمطعم الياباني", "Where is the Japanese restaurant?",
     "We went to the cinema, then the Japanese restaurant"),
]


@pytest.mark.parametrize("ar_q,ar_memory,en_q,en_memory", AND_CASES, ids=["and", "so"])
def test_a_word_behind_and_holds_the_word_in_both_languages(ar_q, ar_memory, en_q, en_memory):
    ar = coverage(content_terms(ar_q), ar_memory, asked=ar_q)
    en = coverage(content_terms(en_q), en_memory, asked=en_q)
    assert ar == pytest.approx(en) or ar >= en - 1e-9


def test_control_without_the_reading_and_dubai_is_another_word(monkeypatch):
    monkeypatch.setattr(query_terms, "_AND_SO", frozenset())
    q = "كم مرة رحت دبي؟"
    assert coverage(content_terms(q), "رحت السوق ودبي الشهر الماضي", asked=q) < 2 / 3


def test_a_short_word_keeps_its_letter():
    """By the one rule: "وجه" (a face) is no "جه"."""
    q = "شنو الجه؟"
    assert coverage(content_terms(q), "غسلت وجه", asked=q) == 0.0


@pytest.mark.parametrize("question,word,one", [
    ("كم اشتراكات عندي؟", "اشتراكات", "اشتراك"),
    ("وش الملاحظات اللي كتبتها؟", "ملاحظات", "ملاحظه"),
])
def test_a_plural_question_meets_its_one(question, word, one):
    query_terms._asked_forms.cache_clear()
    assert one in _asked_forms(question)[word]
    assert coverage([word], f"عندي {one} واحد بس", asked=question) == 1.0


def test_a_word_whose_ending_is_its_own_keeps_it():
    query_terms._asked_forms.cache_clear()
    assert "بن" not in _asked_forms("كم بنات عندي؟").get("بنات", frozenset())


def test_control_without_the_plural_reading_the_one_is_missed(monkeypatch):
    monkeypatch.setattr(query_terms, "_one_of", lambda word: "")
    query_terms._asked_forms.cache_clear()
    try:
        assert coverage(["اشتراكات"], "عندي اشتراك واحد بس", asked="كم اشتراكات عندي؟") == 0.0
    finally:
        query_terms._asked_forms.cache_clear()
