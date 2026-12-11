"""A closed list's Arabic word behind its prefixes, read by one reader (2026-12).

Recall's word rules each held their own literals, so a word written onto
"and" (و), "so" (ف), a preposition (ب ك ل) or the article read nothing
where the word alone did, and English, which writes those apart, read it:

* time (``time_words``): "بالأسبوع الماضي", "بالأمس", "بأكتوبر", "بـ2025"
  and the forms "امبارح", "منذ ثلاثة أيام", "من اسبوعين", "عام 2025" read no
  time; "the day before yesterday" and "أول أمس" read yesterday's window;
* counts (``question_shape``): "چم كتاب قريت؟" was no count;
* follow-ups: "فوين يشتغل؟", "وهي وين تشتغل؟", "والثاني؟" went on from
  nothing;
* small talk (``episode_text``): "وشكراً", "جزاك الله خير", "تصبح على خير"
  (and "God bless you", "Have a good day") were statements to remember;
* the quick fact pass (``arabic_facts``): "ساكن بالكويت" filed nothing.

Now ``query_terms.closed_word`` reads a word of a closed list behind them
("and"/"so", the article with a preposition, a bare preposition by the one
rule of ``without_prefix``), and each reader asks it. The class gates
enumerate each reader's own words from its source and read every one behind
a prefix; the readers without the prefix reader are the negative controls.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC).timestamp()


def _window(question: str) -> tuple[str, str] | None:
    from kazma_core.memory.time_words import read_time

    ask = read_time(question, now=NOW, zone=UTC)
    if ask is None or not ask.period:
        return None
    day = lambda ts: datetime.fromtimestamp(ts, UTC).date().isoformat()  # noqa: E731
    return day(ask.start), day(ask.end)


# ── the reader ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("word", "words", "read"), [
    ("بالاسبوع", {"الاسبوع"}, ("ب", "الاسبوع")),
    ("بالامس", {"امس"}, ("ب", "امس")),
    ("الامس", {"امس"}, ("", "امس")),
    ("وفي", {"في"}, ("و", "في")),
    ("فوين", {"وين"}, ("ف", "وين")),
    ("وباكتوبر", {"اكتوبر"}, ("وب", "اكتوبر")),
    ("للاسبوع", {"الاسبوع"}, ("ل", "الاسبوع")),
    ("بكره", {"بكره", "كره"}, ("", "بكره")),  # tomorrow stays tomorrow
    ("لامس", {"امس"}, ("", "")),  # "touched": a bare preposition leaves four letters
    ("باب", {"اب"}, ("", "")),  # a door is no August
    ("بشهر", {"شهر"}, ("", "")),
    ("قهوه", {"امس"}, ("", "")),
])
def test_the_reader_reads_a_closed_lists_word_behind_its_prefixes(word, words, read):
    from kazma_core.memory.query_terms import closed_word

    assert closed_word(word, frozenset(words)) == read


def test_written_apart_the_patterns_read_the_word_alone():
    from kazma_core.memory.query_terms import closed_words_apart

    words = frozenset({"الاسبوع", "امس", "في", "اكتوبر"})
    assert closed_words_apart("شنو قلت بالاسبوع الماضي", words) == "شنو قلت ب الاسبوع الماضي"
    assert closed_words_apart("وفي اكتوبر؟", words) == "و في اكتوبر؟"
    assert closed_words_apart("قلت ب2025", words) == "قلت ب 2025"
    assert closed_words_apart("بكره قهوه", words) == "بكره قهوه"


# ── time words, both languages ───────────────────────────────────────────


@pytest.mark.parametrize(("english", "arabic"), [
    ("What did I tell you last week?", "شنو قلتلك بالأسبوع الماضي؟"),
    ("What did I say yesterday?", "شنو قلت بالأمس؟"),
    ("What did I say yesterday?", "شنو قلت امبارح؟"),
    ("What did I say three days ago?", "ماذا قلت منذ ثلاثة أيام؟"),
    ("What did I say two weeks ago?", "شنو قلت من اسبوعين؟"),
    ("What did I say in October?", "شنو قلت بأكتوبر؟"),
    ("What did I say in October?", "وفي أكتوبر شنو قلت؟"),
    ("What did I say in 2025?", "شنو قلت عام 2025؟"),
    ("What did I say in the year 2025?", "شنو قلت سنة ٢٠٢٥؟"),
    ("What did I say in 2025?", "شنو قلت بـ2025؟"),
    ("What did I say the day before yesterday?", "شنو قلت أول أمس؟"),
    ("What did I say the day before yesterday?", "شنو قلت اول امبارح؟"),
])
def test_a_time_behind_a_prefix_reads_the_window_its_english_twin_reads(english, arabic):
    assert _window(english) is not None
    assert _window(arabic) == _window(english)


def test_the_day_before_yesterday_is_not_yesterday_in_either_language():
    yesterday = _window("What did I say yesterday?")
    before = _window("What did I say the day before yesterday?")
    assert before == ("2026-12-09", "2026-12-10") != yesterday
    assert _window("ماذا قلت قبل أمس؟") == before
    assert _window("شنو قلت أمس؟") == yesterday


def test_a_prefixed_time_word_is_left_out_of_the_questions_words():
    """Recall leaves a question's time words out of its search words
    (``recall._without_time_words``): the word as the question wrote it."""
    from kazma_core.memory.query_terms import content_terms
    from kazma_core.memory.time_words import read_time

    def left(question: str) -> list[str]:
        ask = read_time(question, now=NOW, zone=UTC)
        assert ask is not None, question
        return [t for t in content_terms(question) if t not in ask.words]

    assert left("شنو قلت بأكتوبر عن الرحلة؟") == left("شنو قلت في أكتوبر عن الرحلة؟") == ["قلت", "رحله"]
    assert left("شنو قلت بالأمس عن الرحلة؟") == left("شنو قلت أمس عن الرحلة؟") == ["قلت", "رحله"]


def test_a_statement_says_its_day_behind_a_prefix_too():
    from kazma_core.memory.time_words import says_day

    assert says_day("رحت السوق بالأمس", "2026-12-10", "2026-12-11")
    assert says_day("I went to the market yesterday", "2026-12-10", "2026-12-11")
    assert says_day("وصلت باكتوبر", "2026-10", "2026-12-11")
    assert says_day("I arrived in October", "2026-10", "2026-12-11")


# ── the class gate: every Arabic time phrase, behind every prefix ─────────


def _relative_phrases() -> list[str]:
    """The Arabic relative phrases ``time_words._AR_RELATIVE`` reads, from its
    own source: each alternative of its group."""
    from kazma_core.memory import time_words

    source = time_words._AR_RELATIVE.pattern
    assert source.startswith("(?:^|\\s)(") and ")(?=" in source, "the pattern changed shape: read its phrases again"
    return [p for p in source[len("(?:^|\\s)("):source.index(")(?=")].split("|") if p]


def _prefixed(phrase: str) -> list[str]:
    out = ["و" + phrase, "ف" + phrase]
    if phrase.startswith("ال"):
        out += ["ب" + phrase, "و" + "ب" + phrase]
    return out


def test_gate_every_arabic_relative_phrase_is_read_behind_its_prefixes():
    phrases = _relative_phrases()
    assert len(phrases) >= 25, "the gate reads no phrase: is the source where it looks?"
    missed = [(phrase, form) for phrase in phrases for form in _prefixed(phrase)
              if _window(f"شنو قلت {form}؟") != _window(f"شنو قلت {phrase}؟")]
    assert missed == []


def test_gate_negative_control_without_the_reader_the_phrases_are_lost(monkeypatch):
    from kazma_core.memory import time_words

    monkeypatch.setattr(time_words, "_apart", lambda folded: folded)
    missed = [phrase for phrase in _relative_phrases()
              if _window(f"شنو قلت و{phrase}؟") != _window(f"شنو قلت {phrase}؟")]
    assert len(missed) >= 10


def test_gate_every_month_is_read_written_onto_in():
    from kazma_core.memory import time_words

    months = time_words._ar_months()
    missed = [name for name in months if _window(f"شنو قلت ب{name}؟") != _window(f"شنو قلت في {name}؟")]
    # "اب" (August, Levantine) keeps its letters: "باب" is a door.
    assert missed == ["اب"]


def test_gate_the_time_words_come_from_the_readers_own_source():
    """``_ar_time_words`` reads every pattern and table of the module: a word
    added to one is read behind a prefix with no second list."""
    from kazma_core.memory.time_words import _ar_time_words

    words = _ar_time_words()
    for word in ("امس", "امبارح", "الاسبوع", "الماضي", "اكتوبر", "منذ", "عام", "سنه", "في", "اول", "البارحه"):
        assert word in words, word
    assert "ال" not in words and "بفو" not in words  # an article alone, a character class


# ── counts ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("english", "arabic", "as_lists"), [
    # "how many books" is a list in English and "كم كتاب" is not: a declined
    # parity, measured on the locks (``test_memory_gathered_line``,
    # DECLINED_PARITY). Its count is read alike.
    ("How many books did I read?", "چم كتاب قريت؟", False),
    ("How many books did I read?", "جم كتاب قريت؟", False),
    ("And how many times did I go?", "وچم مرة رحت؟", True),
    ("And how many times did I go?", "وكم مرة رحت؟", True),
    ("How much did I spend?", "شكثر صرفت؟", True),
    ("How much did I spend?", "قد ايش صرفت؟", True),
    ("How much did I spend in total?", "شكثر صرفت بالمجموع؟", True),
])
def test_a_count_reads_alike_in_both_languages(english, arabic, as_lists):
    from kazma_core.memory.question_shape import asks_for_all, asks_how_many

    assert asks_how_many(arabic) == asks_how_many(english)
    assert (asks_for_all(arabic) == asks_for_all(english)) is as_lists


def test_gate_every_spelling_of_how_many_counts_as_how_many():
    from kazma_core.memory.question_shape import _KAM_SPELLINGS, asks_how_many

    assert _KAM_SPELLINGS
    for spelling in _KAM_SPELLINGS:
        for before in ("", "و", "ف"):
            assert asks_how_many(f"{before}{spelling} كتاب قريت؟"), (before, spelling)


def test_gate_negative_control_without_the_spellings_chem_is_no_count(monkeypatch):
    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_kam_spelled", lambda folded: folded)
    assert not question_shape.asks_how_many("چم كتاب قريت؟")


# ── follow-ups ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("english", "arabic"), [
    ("So where does he work?", "فوين يشتغل؟"),
    ("So when?", "فمتى؟"),
    ("And where does she work?", "وهي وين تشتغل؟"),
    ("And him?", "وهو؟"),
    ("And the second one?", "والثاني؟"),
    ("And for her?", "ولها؟"),
    ("But where?", "لكن وين؟"),
])
def test_a_follow_up_reads_alike_in_both_languages(english, arabic):
    from kazma_core.memory.question_shape import is_follow_up

    assert is_follow_up(english) and is_follow_up(arabic)


def test_gate_every_word_and_or_so_opens_a_follow_up_with():
    from kazma_core.memory.episode_text import is_small_talk_words
    from kazma_core.memory.question_shape import _GOES_ON_FROM_AR, is_follow_up

    # A message that is small talk ("وطيب", "وخلاص") goes on from nothing, by
    # design, in both languages.
    missed = [(c, w) for w in _GOES_ON_FROM_AR for c in ("و", "ف")
              if not is_small_talk_words(w) and not is_follow_up(f"{c}{w}؟")]
    assert missed == []


def test_gate_every_arabic_word_that_points_back_is_read_behind_and():
    from kazma_core.memory.question_shape import _ANAPHOR_WORDS_AR, _points_back_ar

    missed = [w for w in _ANAPHOR_WORDS_AR if not (_points_back_ar(w) and _points_back_ar("و" + w))]
    assert missed == []


def test_gate_negative_control_the_old_openers_missed_so(monkeypatch):
    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_GOES_ON_FROM_AR", frozenset())
    assert not question_shape.is_follow_up("فوين يشتغل؟")


# ── small talk ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("english", "arabic"), [
    ("God bless you", "جزاك الله خير"),
    ("God bless you", "بارك الله فيك"),
    ("Good night", "تصبح على خير"),
    ("And thanks", "وشكراً"),
    ("Thanks and good night", "شكراً وتصبح على خير"),
    ("Have a good day", "في أمان الله"),
    ("Much appreciated", "ما قصرت"),
])
def test_small_talk_reads_alike_in_both_languages(english, arabic):
    from kazma_core.memory.episode_text import is_small_talk_words

    assert is_small_talk_words(english) and is_small_talk_words(arabic)


@pytest.mark.parametrize("statement", ["I am a man", "عندي سكري", "وشكراً على الوصفة، جربتها وطلعت حلوة",
                                       "God bless my brother, he lives in Dubai"])
def test_a_statement_with_small_talk_in_it_is_not_small_talk(statement):
    from kazma_core.memory.episode_text import is_small_talk_words

    assert not is_small_talk_words(statement)


def test_gate_every_arabic_phrase_is_small_talk_behind_and():
    from kazma_core.memory.episode_text import _SMALL_TALK_PHRASES, _SMALL_TALK_WORDS, is_small_talk_words

    arabic = sorted(p for p in _SMALL_TALK_PHRASES if re.search("[ء-ي]", p))
    assert len(arabic) >= 60
    # "و" onto "الله ..." writes the oath "والله", a word of its own.
    missed = [p for p in arabic if "و" + p.split()[0] not in _SMALL_TALK_WORDS and not is_small_talk_words("و" + p)]
    assert missed == []


def test_gate_negative_control_without_the_reader_and_thanks_is_a_statement(monkeypatch):
    from kazma_core.memory import episode_text

    monkeypatch.setattr(episode_text, "_without_and", lambda folded: folded)
    assert not episode_text.is_small_talk_words("وشكراً")


# ── the quick fact pass ──────────────────────────────────────────────────


def _facts(text: str) -> list[tuple[str, str]]:
    from kazma_core.memory.belief_extractor import extract_beliefs_heuristic

    return sorted((f["predicate"], f["object"]) for f in extract_beliefs_heuristic(text))


@pytest.mark.parametrize(("english", "arabic", "value"), [
    ("I live in Kuwait.", "ساكن بالكويت.", "الكويت"),
    ("I live in Kuwait.", "أنا ساكن بالكويت حالياً.", "الكويت"),
    ("I live in Dubai.", "أسكن بِدبي.", "دبي"),
    ("I live in London.", "عايش بلندن.", "لندن"),
    ("I moved to Dubai.", "انتقلت لدبي.", "دبي"),
    ("I work at Aramco.", "أشتغل بشركة أرامكو.", "شركة أرامكو"),
])
def test_a_place_written_onto_in_is_filed_as_its_english_twin_is(english, arabic, value):
    assert [p for p, _ in _facts(english)] == [p for p, _ in _facts(arabic)]
    assert _facts(arabic)[0][1] == value


@pytest.mark.parametrize("text", ["ما أسكن بالكويت.", "كنت ساكن بالكويت.", "أتمنى أسكن بالكويت.",
                                  "أخوي ساكن بالكويت.", "ساكن بكرة.", "انتقلت للرياض."])
def test_a_place_written_onto_in_keeps_every_refusal(text):
    """Denied, past, wished, another's; "بكرة" (tomorrow) is no place; "للرياض"
    is "to the Riyadh" or "to London"'s shape ("للندن") and is left alone."""
    assert _facts(text) == []
