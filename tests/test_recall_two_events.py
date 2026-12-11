"""A question about two events' order, or the time between them, finds both
(2026-12, step 4 of a model consult on how recall shows its memories).

"How many days between my dentist visit and the Dubai trip?" scored each
memory by the share of the WHOLE question's words it held: a turn about the
dentist held half of them, the trip's turn the other half, and one under the
floor was left out. No reader knew the shape: "which came first", "before or
after", "how many days between" read as any question.

- ``question_shape.asks_order_or_span`` reads the shape, English, Gulf and
  MSA as twins; "between you and me" / "بيني وبينك" and "first of all" ask
  neither. ``order_parts`` reads the events it names.
- Each event's words are counted on their own: a memory holding one event's
  words whole holds that part of the question whole, and takes the better
  of the whole and its parts. The floor and the gap are unchanged.
- Up to eight memories of each kind, every dated occasion of an event, and
  the conversations oldest first (a time question).

Negative control: the same recall with the shape unread leaves the event
whose words are half the question out.
"""

from __future__ import annotations

import sqlite3

import pytest
from kazma_core.memory import benchmark
from kazma_core.memory import question_shape
from kazma_core.memory.question_shape import asks_order_or_span, order_parts
from kazma_core.memory.recall import recall
from kazma_core.memory.schema_v2 import ensure_primary_schema

#: (English, Gulf, MSA): each asks about two events' order or the time between.
TWINS = [
    ("Did I renew the passport before or after booking the flight?",
     "جددت الجواز قبل ولا بعد ما حجزت الطيارة؟", "هل جدّدتُ الجواز قبل حجز الرحلة أم بعده؟"),
    ("Which came first, the dentist or the Dubai trip?", "وش صار أول، الأسنان ولا سفرة دبي؟",
     "أيهما كان أولاً، طبيب الأسنان أم رحلة دبي؟"),
    ("How many days between my dentist visit and the Dubai trip?", "كم يوم بين موعد الأسنان وسفرة دبي؟",
     "كم يوماً مرّ بين موعد طبيب الأسنان ورحلتي إلى دبي؟"),
    ("In what order did I visit Rome and Paris?", "بأي ترتيب زرت روما وباريس؟", "بأي ترتيب زرتُ روما وباريس؟"),
    ("How many days passed between the day I finished the book and the trip?",
     "كم يوم مر بين اليوم اللي خلصت فيه الكتاب والسفرة؟",
     "كم عدد الأيام التي مرت بين اليوم الذي أنهيت فيه الكتاب والرحلة؟"),
    ("Who did I meet first, Mark or Tom?", "مين قابلت أول، مارك ولا توم؟", "من قابلتُ أولاً، مارك أم توم؟"),
    ("Which trip did I take first, the one to Europe or the one to Oman?",
     "أي رحلة سويتها أول، رحلة أوروبا ولا رحلة عمان؟", "أي رحلة قمتُ بها أولاً، رحلة أوروبا أم رحلة عُمان؟"),
]
#: (English, Gulf, MSA): none asks about two events.
NOT_TWO = [
    ("Between you and me, what's my salary?", "بيني وبينك، كم راتبي؟", "بيني وبينك، كم راتبي؟"),
    ("First of all, what car do I drive?", "أول شي، شنو سيارتي؟", "أول شيء، ما سيارتي؟"),
    ("When did I renew my passport?", "متى جددت الجواز؟", "متى جدّدتُ جواز سفري؟"),
    ("How many books did I read?", "كم كتاب قريت؟", "كم كتاباً قرأتُ؟"),
    ("What did I eat from the first day?", "شنو أكلت من أول يوم؟", "ماذا أكلتُ من أول يوم؟"),
]


@pytest.mark.parametrize("twins", TWINS, ids=lambda t: t[0][:28])
def test_the_shape_reads_in_every_way(twins):
    assert [asks_order_or_span(q) for q in twins] == [True, True, True]


@pytest.mark.parametrize("twins", NOT_TWO, ids=lambda t: t[0][:28])
def test_no_shape_reads_so_in_every_way(twins):
    assert [asks_order_or_span(q) for q in twins] == [False, False, False]


@pytest.mark.parametrize("question,first,second", [
    ("How many days between my dentist visit and the Dubai trip?", "dentist", "Dubai"),
    ("كم يوم بين موعد الأسنان وسفرة دبي؟", "الاسنان", "دبي"),
    ("Did I renew the passport before or after booking the flight?", "passport", "flight"),
], ids=["en", "ar", "before_or_after"])
def test_the_parts_name_each_event(question, first, second):
    parts = order_parts(question)
    assert any(first in p for p in parts) and any(second in p for p in parts)
    assert not any(first in p and second in p for p in parts)


DAY = 86400.0
STORES = {
    "en": ("How many days between my dentist appointment and the Dubai trip?",
           ("Booked a dentist appointment for Tuesday morning.", "Dentist appointment noted."),
           ("Flew out on the Dubai trip today with Sara.", "Have a great Dubai trip.")),
    "ar": ("كم يوم بين موعد الأسنان وسفرة دبي؟",
           ("حجزت موعد الأسنان يوم الثلاثاء الصبح.", "تم تسجيل موعد الأسنان."),
           ("طلعت سفرة دبي اليوم مع سارة.", "استمتع بسفرة دبي.")),
}


def _store(tmp_path, lang):
    question, dentist, trip = STORES[lang]
    dataset = {"sessions": [
        {"id": "dentist", "day": 10, "kind": "persona", "turns": [{"user": dentist[0], "assistant": dentist[1]}]},
        {"id": "trip", "day": 30, "kind": "persona", "turns": [{"user": trip[0], "assistant": trip[1]}]},
        *[{"id": f"pad{i}", "day": 40 + i, "kind": "persona", "turns": [
            {"user": f"Notes on the garden, week {i}.", "assistant": "Noted."}]} for i in range(6)],
    ], "facts": [], "summaries": []}
    conn = sqlite3.connect(str(tmp_path / "memory_state.db"))
    conn.row_factory = sqlite3.Row
    ensure_primary_schema(conn)
    refs = benchmark._seed(conn, dataset)
    return conn, refs, question


def _shown(conn, question):
    result = recall(question, conn=conn, tenant_id=benchmark.BENCH_TENANT, limit=5, local_only=True,
                    now=benchmark.BASE_TIME + 60 * DAY)
    return {h.id for h in result.episodes}, result


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_both_events_are_found(tmp_path, monkeypatch, lang):
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    conn, refs, question = _store(tmp_path, lang)
    try:
        ids, result = _shown(conn, question)
    finally:
        conn.close()
    assert {refs["dentist#1"], refs["trip#1"]} <= ids
    assert result.time_question


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_negative_control_the_shape_unread_loses_an_event(tmp_path, monkeypatch, lang):
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr(question_shape, "asks_order_or_span", lambda q: False)
    conn, refs, question = _store(tmp_path, lang)
    try:
        ids, _result = _shown(conn, question)
    finally:
        conn.close()
    assert not {refs["dentist#1"], refs["trip#1"]} <= ids
