"""A question about time reads its conversations oldest first (2026-12,
step 3 of a model consult on how recall shows its memories).

The block printed its lines in score order: "Did I renew the passport
before or after booking the flight?" read Thursday's turn above Tuesday's.
Now a question that asks when, how long ago or in what order -- or names a
period, or what was true before (``time_words.TimeAsk``) -- shows the
conversations it kept oldest first. Which lines are kept, and the room each
gets, stay as score order chose them (the best line keeps its room); every
other question keeps score order.

``question_shape.asks_about_time`` reads the question, English, Gulf and MSA
as twins, each Arabic word behind "و"/"ف" and a preposition; "first of all",
"أول شي" and Gulf's closing "بعد" (yet) ask nothing of time.
"""

from __future__ import annotations

import pytest
from kazma_core.memory.question_shape import asks_about_time
from kazma_core.memory.recall import RecallHit, RecallResult, _shown, format_recall_block

#: (English, Gulf, MSA): each asks about time in all three ways.
TIME_TWINS = [
    ("When did I renew my passport?", "متى جددت الجواز؟", "متى جدّدتُ جواز سفري؟"),
    ("How many days ago did I change the car oil?", "كم يوم صار من غيرت زيت السيارة؟",
     "كم يوماً مضى منذ غيّرتُ زيت السيارة؟"),
    ("Did I renew the passport before or after booking the flight?",
     "جددت الجواز قبل ولا بعد ما حجزت الطيارة؟", "هل جدّدتُ الجواز قبل حجز الرحلة أم بعده؟"),
    ("Which came first, the dentist or the Dubai trip?", "وش صار أول، الأسنان ولا سفرة دبي؟",
     "أيهما كان أولاً، طبيب الأسنان أم رحلة دبي؟"),
    ("When was the last time I went to the gym?", "متى آخر مرة رحت النادي؟", "متى كانت آخر مرة ذهبتُ فيها إلى النادي؟"),
    ("And when did I go?", "ومتى رحت؟", "ومتى ذهبتُ؟"),
]
#: (English, Gulf, MSA): none asks about time.
NOT_TIME = [
    ("What is my dog's name?", "شنو اسم كلبي؟", "ما اسم كلبي؟"),
    ("First of all, what car do I drive?", "أول شي، شنو سيارتي؟", "أول شيء، ما سيارتي؟"),
    ("Firstly, what car do I drive?", "أول شي، شنو سيارتي؟", "أولاً، ما سيارتي؟"),
    ("Did I finish the report?", "خلصت التقرير بعد؟", "هل أنهيتُ التقرير؟"),
    ("Where do I live?", "وين أسكن؟", "أين أسكن؟"),
]


@pytest.mark.parametrize("twins", TIME_TWINS, ids=lambda t: t[0][:24])
def test_a_question_about_time_reads_so_in_every_way(twins):
    assert [asks_about_time(q) for q in twins] == [True, True, True]


@pytest.mark.parametrize("twins", NOT_TIME, ids=lambda t: t[0][:24])
def test_a_question_of_no_time_reads_so_in_every_way(twins):
    assert [asks_about_time(q) for q in twins] == [False, False, False]


DAY = 86400.0
TURNS = {"en": [("I booked the flight to Muscat.", "Done."), ("I renewed my passport today.", "Great.")],
         "ar": [("حجزت الطيارة لمسقط.", "تم."), ("جددت جوازي اليوم.", "زين.")]}


def _result(lang: str, *, time_question: bool) -> RecallResult:
    hits = []
    # Score order: Thursday's turn first, Tuesday's second.
    for i, (at, (q, a)) in enumerate(zip((3 * DAY, 1 * DAY), TURNS[lang], strict=True)):
        meta = _shown(q, a, "")
        meta["at"] = 1_780_000_000.0 + at
        hits.append(RecallHit(id=f"e_{i}", content=q, score=1.0 - i / 10, metadata=meta))
    return RecallResult(beliefs=[], episodes=hits, focus_terms=frozenset(), time_question=time_question)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_time_question_reads_oldest_first(lang):
    block = format_recall_block(_result(lang, time_question=True))
    assert block.index("(memory e_1)") < block.index("(memory e_0)")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_any_other_question_keeps_score_order(lang):
    block = format_recall_block(_result(lang, time_question=False))
    assert block.index("(memory e_0)") < block.index("(memory e_1)")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_order_moves_no_line_and_no_room(lang):
    ordered = format_recall_block(_result(lang, time_question=True))
    plain = format_recall_block(_result(lang, time_question=False))
    assert sorted(ordered.splitlines()) == sorted(plain.splitlines())
