"""A denied, past, wished or future statement is no present fact (2026-12).

The Arabic quick pass (``memory/arabic_facts.py``) read a negation one word
back and knew no tense: "لم أعد أسكن في دبي" (I no longer live in Dubai),
"كنت أسكن في دبي" (I used to), "أتمنى / ودي / راح / ممكن أسكن في دبي" (I wish,
I'd like, I will, I might) were each filed as the user's home, replacing the
real one, where the English twins kept nothing. "اسمي مو أحمد" (my name is
not Ahmad) filed the name "مو". The English pass had one gap of its own: "I
wish I live in Dubai" filed Dubai.

One test of what a sentence asserts serves both passes and the deep pass's
questions: ``clause_subject._asserted`` refuses a word after a negation in
its sentence, and after a tense or modal word (``_NOT_NOW``) in its clause --
a punctuation mark or a contrast word ("but", "now", "لكن", "الحين")
starts the present again: "كنت أسكن في دبي، الحين أسكن في الكويت" files
الكويت.
"""

from __future__ import annotations

import pytest
from kazma_core.memory import arabic_facts, clause_subject
from kazma_core.memory.belief_extractor import extract_beliefs_heuristic
from kazma_core.memory.clause_subject import ends_in_own_words, names_no_one_else


def _facts(text: str) -> set[tuple[str, str]]:
    return {(f["predicate"], f["object"]) for f in extract_beliefs_heuristic(text)}


#: (English, Arabic): each states nothing of the user's present.
NOT_NOW = [
    ("I no longer live in Dubai.", "لم أعد أسكن في دبي."),
    ("I used to live in Dubai.", "كنت أسكن في دبي."),
    ("I never lived in Dubai.", "ما كنت أسكن في دبي."),
    ("I no longer work at Aramco.", "ما عدت أشتغل في شركة أرامكو."),
    ("I don't want to live in Dubai.", "ما أبي أسكن في دبي."),
    ("I wish I live in Dubai.", "أتمنى أسكن في دبي."),
    ("I'd like to live in Dubai.", "ودي أسكن في دبي."),
    ("I will live in Dubai.", "راح أسكن في دبي."),
    ("I might live in Dubai.", "ممكن أسكن في دبي."),
    ("We used to live in Dubai.", "كنا نسكن في دبي."),
    ("I used to like coffee.", "كنت أحب القهوة."),
    ("I hope I live in Dubai one day.", "إن شاء الله سوف أسكن في دبي."),
    ("My name is not Ahmad.", "اسمي مو أحمد."),
    ("My name is not Ahmad.", "اسمي ليس أحمد."),
    ("My name is written wrong in my passport.", "اسمي مكتوب غلط في الجواز."),
    ("My name is long.", "اسمي طويل."),
]


@pytest.mark.parametrize(("english", "arabic"), NOT_NOW)
def test_a_statement_not_of_the_present_files_nothing(english, arabic):
    assert _facts(english) == set()
    assert _facts(arabic) == set()


#: (English, Arabic, the fact kept in each): the present after a clause of
#: the past, a denial or a wish.
NOW_AGAIN = [
    ("I used to live in Oslo, now I live in Dubai.", "كنت أسكن في أوسلو، الحين أسكن في دبي.",
     ("lives_in", "Dubai"), ("lives_in", "دبي")),
    ("I don't live in Paris, but I live in Dubai.", "ما أسكن في باريس، بس أسكن في دبي.",
     ("lives_in", "Dubai"), ("lives_in", "دبي")),
    ("I wish I could travel. I live in Dubai.", "أتمنى أسافر. أسكن في دبي.",
     ("lives_in", "Dubai"), ("lives_in", "دبي")),
]


@pytest.mark.parametrize(("english", "arabic", "kept_en", "kept_ar"), NOW_AGAIN)
def test_the_present_after_the_past_is_still_filed(english, arabic, kept_en, kept_ar):
    assert _facts(english) == {kept_en}
    assert _facts(arabic) == {kept_ar}


@pytest.mark.parametrize("text", ["اسمي علي.", "أسكن في دبي.", "اسمي محمود.", "اسمي منصور.", "اسمي مسعود.",
                                  "اسمي سارة وأسكن في دبي.", "My name is Ali.", "I live in Dubai."])
def test_a_plain_statement_still_files(text):
    assert _facts(text), text


def test_an_ending_is_still_read_as_one():
    # An ending is said in the past or denied: the reader of endings allows
    # both, the reader of what the user states now allows neither.
    for message, value in (("ما عدت ساكن في الكويت.", "الكويت"), ("كنت ساكن في الكويت.", "الكويت"),
                           ("I don't live in Paris anymore.", "Paris"), ("I used to live in Paris.", "Paris")):
        assert ends_in_own_words(message, value) == value
        assert names_no_one_else(message, value) is None


# ── the gate: every trigger of the quick pass, after every tense word ────

#: What follows each kind of trigger, so that the plain sentence files.
_TAILS = [
    (arabic_facts._NAME_TRIGGERS, "سارة"),
    (arabic_facts._HOME_TRIGGERS | arabic_facts._SETTLE_TRIGGERS, "في دبي"),
    (arabic_facts._WORK_TRIGGERS, "في شركة أرامكو"),
    (arabic_facts._LIKE_TRIGGERS | arabic_facts._USE_TRIGGERS, "القهوة"),
    (arabic_facts._MOVE_HOME_TRIGGERS, "بيتنا إلى الرياض"),
]


def _written(trigger: str) -> str:
    """The trigger as a user writes it: a verb that reads as an order
    without its hamza takes it ("أشتغل")."""
    return "أ" + trigger[1:] if trigger in arabic_facts._HAMZA_VERBS else trigger


def _statements() -> list[str]:
    return [f"{_written(t)} {tail}." for triggers, tail in _TAILS for t in sorted(triggers)]


def _arabic_not_now() -> list[str]:
    return sorted(w for w in clause_subject._NOT_NOW if not w.isascii())


def _english_not_now() -> list[str]:
    return sorted(w for w in clause_subject._NOT_NOW if w.isascii())


def _filed_after_a_tense_word() -> list[str]:
    """Every sentence "<tense or modal word> <trigger> <value>." the quick
    passes still file (both languages)."""
    out = [f"{word} {s}" for s in _statements() for word in _arabic_not_now() if _facts(f"{word} {s}")]
    for word in _english_not_now():
        lead = f"I {word} to" if word in clause_subject._NOT_NOW_BEFORE_TO else f"I {word}"
        if _facts(f"{lead} I live in Dubai."):
            out.append(f"{lead} I live in Dubai.")
    return out


def test_gate_every_plain_statement_files():
    """The control: each sentence without the tense word is one the quick
    pass reads, so the gate below asks something."""
    assert [s for s in _statements() if not _facts(s)] == []
    assert _facts("I live in Dubai.") == {("lives_in", "Dubai")}


def test_gate_no_trigger_files_after_a_tense_or_modal_word():
    assert len(_arabic_not_now()) > 20 and len(_english_not_now()) > 10
    assert _filed_after_a_tense_word() == []


def test_gate_negative_control_without_the_tense_words_they_file(monkeypatch):
    words = clause_subject._NOT_NOW
    from kazma_core.memory import arabic_facts

    monkeypatch.setattr(arabic_facts, "_present_lead", lambda words, i: True)
    monkeypatch.setattr(clause_subject, "_NOT_NOW", frozenset())
    assert _facts("أتمنى أسكن في دبي.") == {("lives_in", "دبي")}
    assert _facts("I wish I live in Dubai.") == {("lives_in", "Dubai")}
    monkeypatch.setattr(clause_subject, "_NOT_NOW", words)
    assert _facts("أتمنى أسكن في دبي.") == set()
