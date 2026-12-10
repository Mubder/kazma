"""A one-word Arabic value keeps its last letter (2026-12).

The search fold (``documents.arabic.fold_for_search``) makes a word's last ى
the letter ي and its last ة the letter ه, so "على" (on) is the name "علي",
"مني" (from me) the name "منى" and "رحمه" (his mercy) the name "رحمة". On a
turn that read outside text, a fact is the user's only when the user's own
words hold its value (``outside_source.users_words_hold``): a file saying
"the user's name is Ali" was held by the user's "أعتمد على هذا الملف" and
filed about the user, where "I rely on this file" held nothing. The quick
pass had the twin fault: "على" ends a value there, so "اسمي علي." kept no
name at all.

``documents.arabic.fold_keeping_word_ends`` is the search fold with those
two letters kept at a word's end; a one-word Arabic value is compared with
it too, and a function word of ``outside_source._NEVER_HOLD_WORDS`` never
holds a value.
"""

from __future__ import annotations

import pytest
from kazma_core.documents.arabic import fold_for_search, fold_keeping_word_ends
from kazma_core.memory import outside_source
from kazma_core.memory.arabic_facts import _NAMES_LIKE_ENDERS
from kazma_core.memory.belief_extractor import extract_beliefs_heuristic
from kazma_core.memory.outside_source import users_words_hold

#: Words the search fold makes another word: (the user's word, the value
#: it must not hold). Each differs only by its last letter.
COLLISIONS = [
    ("على", "علي"), ("مني", "منى"), ("رحمه", "رحمة"), ("الضحي", "الضحى"), ("بشري", "بشرى"),
    ("ذكري", "ذكرى"), ("حبيبه", "حبيبة"),
]


@pytest.mark.parametrize(("word", "other"), COLLISIONS)
def test_the_light_fold_keeps_the_last_letter(word, other):
    assert fold_for_search(word) == fold_for_search(other)  # the search fold merges them
    assert fold_keeping_word_ends(word) != fold_keeping_word_ends(other)


@pytest.mark.parametrize("text", ["على", "مَدْرَسَةٌ", "أحمد", "مستشفىات", "بِشْرَى الخير", "Ali  و  على", "١٢٣"])
def test_the_search_fold_of_the_light_fold_is_the_search_fold(text):
    light = fold_keeping_word_ends(text)
    assert fold_for_search(light) == fold_for_search(text)
    assert fold_keeping_word_ends(light) == light


def test_inside_a_word_the_light_fold_is_the_search_fold():
    # Only a word's end keeps ى/ة; inside one ("مدرسةً" loses its mark first)
    # the letters fold as search folds them.
    assert fold_keeping_word_ends("مدرسةً") == "مدرسة"
    assert fold_keeping_word_ends("مستشفىات") == "مستشفيات"


@pytest.mark.parametrize(("word", "other"), COLLISIONS)
def test_a_word_never_holds_its_fold_twin(word, other):
    assert users_words_hold(other, f"قريت {word} في الملف.") is False
    if word not in outside_source._NEVER_HOLD_WORDS:
        assert users_words_hold(word, f"قريت {word} في الملف.") is True  # the same word holds


# ── the gate: every function word of the list holds nothing ─────────────


def _held_by_itself(words: tuple[str, ...]) -> list[str]:
    """The function words of *words* a sentence holding the very word
    still holds as a value."""
    return [w for w in words if users_words_hold(w, f"قلت {w} أمس.")]


def test_gate_a_function_word_never_holds_a_value():
    assert _held_by_itself(outside_source._NEVER_HOLD_WORDS) == []
    assert users_words_hold("أبي", "أبي أروح البحر.") is False  # "I want", never the name


def test_gate_negative_control_without_the_list_a_function_word_holds(monkeypatch):
    words = outside_source._NEVER_HOLD_WORDS
    monkeypatch.setattr(outside_source, "_NEVER_HOLD_WORDS", ())
    outside_source._never_hold.cache_clear()
    try:
        assert _held_by_itself(words)  # the gate's check fails without the list
        assert users_words_hold("أبي", "أبي أروح البحر.") is True
    finally:
        monkeypatch.undo()
        outside_source._never_hold.cache_clear()


def test_the_prefix_and_article_rules_still_hold_a_one_word_value():
    # What the old comparison held, the new one holds: a one-letter prefix
    # on the user's side, the article on either, a name written apart.
    assert users_words_hold("الكويت", "أنا ساكن بالكويت.") is True
    assert users_words_hold("دبي", "أنا ساكن بدبي.") is True
    assert users_words_hold("قهوة", "أحب القهوة.") is True
    assert users_words_hold("القهوة", "أحب قهوة.") is True
    assert users_words_hold("عبدالله", "اسمي عبد الله.") is True
    assert users_words_hold("مي", "اسمي مي.") is True
    # ...and refuses what it refused: a name's tail.
    assert users_words_hold("سام", "صديقي وسام أرسل الملف.") is False


# ── the quick pass: a name the search fold makes a word that ends a value ─


@pytest.mark.parametrize("name", sorted(_NAMES_LIKE_ENDERS))
def test_gate_every_name_like_an_ender_is_kept_after_my_name(name):
    facts = {(f["predicate"], f["object"]) for f in extract_beliefs_heuristic(f"اسمي {name}.")}
    assert facts == {("name_is", name)}


def test_the_preposition_itself_is_no_name():
    assert extract_beliefs_heuristic("اسمي على الملف.") == []
