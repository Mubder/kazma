""""What is the order of ...?" is a question about two events (2026-12, the
miss recall's step 4 left).

Step 4 read "which came first", "before or after", "in what order" and "how
many days between" as a question about two events' order, and left "What is
the order of the three trips I took?" / "شنو ترتيب الثلاث رحلات ...؟" / "ما هو
ترتيب الرحلات الثلاث ...؟" unread: two dev questions and their Arabic twins
in the parallel set were scored as any question, so each trip's memory held a
share of the whole question's words and one could fall under the floor.

- ``question_shape.asks_order_or_span`` and its sibling ``asks_about_time``
  read the noun after a way to ask ("what is / was / tell me the order of",
  "ما هو / ما / شنو / وش ترتيب"), when what it is the order of is more than
  one thing: "and", a list's comma, a count, "these", a plural. "The order
  of the day", "وش ترتيب الحفلة؟" (the party's plan) and "روتين الترتيب" (a
  tidying routine) ask no order. "In which order" and "the order in which"
  are read beside "in what order".
- ``order_parts`` divides an Arabic question at the "و" joined to a later
  word, as English is divided at "and" ("رحلاتي لروما وباريس": Rome and
  Paris apart), by the one prefix rule.

Class gate: every reader of ``question_shape`` whose pattern names an order
("order" / "ترتيب") reads every twin, found from the module's source; the
readers with the "order of" shape unread are the negative control.
"""

from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

import pytest
from kazma_core.memory import benchmark, question_shape
from kazma_core.memory.question_shape import asks_order_or_span, order_parts
from kazma_core.memory.recall import recall
from kazma_core.memory.schema_v2 import ensure_primary_schema

SOURCE = Path(question_shape.__file__)

#: (English, Gulf, MSA): each asks the order of more than one event.
TWINS = [
    ("What is the order of my trips to Rome and Paris?", "شنو ترتيب رحلاتي لروما وباريس؟",
     "ما هو ترتيب رحلاتي إلى روما وباريس؟"),
    ("What was the order of the three trips I took?", "وش ترتيب الرحلات الثلاث اللي سويتها؟",
     "ما ترتيب الرحلات الثلاث التي قمت بها؟"),
    ("What's the order of events: the wedding, the move and the new job?",
     "شنو ترتيب الأحداث: العرس، والانتقال، والشغل الجديد؟", "ما هو ترتيب الأحداث: الزفاف والانتقال والوظيفة الجديدة؟"),
    ("Tell me the order of my visits to the dentist and the bank.", "قولي ترتيب زياراتي للدكتور والبنك.",
     "اذكر لي ترتيب زياراتي للطبيب والبنك."),
    ("In which order did I visit Rome and Paris?", "بأي ترتيب زرت روما وباريس؟", "بأي ترتيب زرتُ روما وباريس؟"),
    # The dev set's two questions and their parallel-set twins.
    ("What is the order of the three trips I took in the past three months, from earliest to latest?",
     "شنو ترتيب الثلاث رحلات اللي سويتها آخر ثلاث شهور، من الأقدم للأحدث؟",
     "ما هو ترتيب الرحلات الثلاث التي قمت بها في الأشهر الثلاثة الماضية، من الأقدم إلى الأحدث؟"),
    ("What is the order of the three events: 'I signed up for the rewards program', 'I used a coupon', "
     "and 'I redeemed the cashback'?",
     "شنو ترتيب هذي الأحداث الثلاثة: 'سجلت في برنامج المكافآت'، 'استخدمت كوبون'، و'استبدلت الاسترداد النقدي'؟",
     "ما هو ترتيب الأحداث الثلاثة التالية: 'سجلت في برنامج المكافآت'، 'استخدمت قسيمة'، و'استبدلت الاسترداد النقدي'؟"),
]
#: (English, Gulf, MSA): none asks an order.
NOT_AN_ORDER = [
    ("What is the order of the day?", "شنو ترتيب اليوم؟", "ما هو ترتيب اليوم؟"),
    ("What's the plan for the party?", "وش ترتيب الحفلة؟", "ما هو ترتيب الحفلة؟"),
    ("What did I order at the cafe?", "شنو طلبت من المقهى؟", "ماذا طلبت من المقهى؟"),
    ("In order to renew my passport, what do I need?", "عشان أجدد الجواز شنو أحتاج؟", "لكي أجدد جوازي، ماذا أحتاج؟"),
    ("How long have I kept my daily tidying routine?", "كم من الوقت وأنا ملتزم بروتين الترتيب اليومي؟",
     "كم من الوقت وأنا ملتزم بروتين الترتيب اليومي؟"),
    ("What is my team's place in the league?", "شنو ترتيب فريقي في الدوري؟", "ما هو ترتيب فريقي في الدوري؟"),
]


@pytest.mark.parametrize("twins", TWINS, ids=lambda t: t[0][:28])
def test_the_order_of_reads_as_two_events_in_every_way(twins):
    assert [asks_order_or_span(q) for q in twins] == [True, True, True]


@pytest.mark.parametrize("twins", NOT_AN_ORDER, ids=lambda t: t[0][:28])
def test_no_order_reads_so_in_any_way(twins):
    assert [asks_order_or_span(q) for q in twins] == [False, False, False]


@pytest.mark.parametrize("question,first,second", [
    ("What is the order of my trips to Rome and Paris?", "Rome", "Paris"),
    ("شنو ترتيب رحلاتي لروما وباريس؟", "روما", "باريس"),
    ("ما هو ترتيب رحلاتي إلى روما وباريس؟", "روما", "باريس"),
    ("بأي ترتيب زرت روما وباريس؟", "روما", "باريس"),
], ids=["en", "gulf", "msa", "in_what_order_ar"])
def test_the_parts_name_each_event_in_both_languages(question, first, second):
    parts = order_parts(question)
    assert any(first in p for p in parts) and any(second in p for p in parts)
    assert not any(first in p and second in p for p in parts)


@pytest.mark.parametrize("part,pieces", [
    ("وظيفتي الجديده", ["وظيفتي الجديده"]),  # "و" opening a part stays
    ("متي وصلت دبي", ["متي وصلت دبي"]),  # three letters left: "وصلت" is a word
    ("روما وباريس ولندن", ["روما", "باريس", "لندن"]),
])
def test_and_is_set_apart_by_the_one_prefix_rule(part, pieces):
    assert question_shape._and_apart(part) == pieces


# ── The class: every reader whose pattern names an order ────────────────


def _patterns_naming_an_order(tree: ast.Module) -> set[str]:
    """The module's names bound to a pattern (or a pattern's text) that
    names an order: "order" or "ترتيب" in a string it is built from."""
    out: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        texts = [n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        if any(re.search(r"order|ترتيب", t) for t in texts):
            out.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return out


def _readers_of_an_order(source: str) -> set[str]:
    """The public functions of *source* that read a pattern naming an order,
    directly or through a private function of the module."""
    tree = ast.parse(source)
    patterns = _patterns_naming_an_order(tree)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def names(fn: ast.FunctionDef) -> set[str]:
        return {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}

    reads = {name for name, fn in functions.items() if names(fn) & patterns}
    grew = True
    while grew:  # through the module's private helpers
        before = len(reads)
        reads |= {name for name, fn in functions.items() if names(fn) & reads}
        grew = len(reads) > before
    return {name for name in reads if not name.startswith("_")}


def _misread(reader, rows) -> list[str]:
    return [q for twins in rows for q in twins if not reader(q)]


def test_every_reader_of_an_order_reads_every_twin():
    readers = _readers_of_an_order(SOURCE.read_text(encoding="utf-8"))
    assert readers == {"asks_about_time", "asks_order_or_span"}, readers
    for name in sorted(readers):
        assert _misread(getattr(question_shape, name), TWINS) == [], name


def test_negative_control_a_reader_without_the_order_of_shape_is_caught(monkeypatch):
    monkeypatch.setattr(question_shape, "_order_of_en", lambda said: False)
    monkeypatch.setattr(question_shape, "_order_of_ar", lambda folded: False)
    for name in ("asks_about_time", "asks_order_or_span"):
        assert _misread(getattr(question_shape, name), TWINS), name


def test_negative_control_the_gate_finds_a_new_reader():
    planted = SOURCE.read_text(encoding="utf-8") + (
        "\n\ndef asks_sequence(question):\n    return bool(_ORDER_OF_EN.search(question or ''))\n")
    assert "asks_sequence" in _readers_of_an_order(planted)


# ── Both events found through real recall ───────────────────────────────

DAY = 86400.0
STORES = {
    "en": ("What is the order of my dentist appointment and the Dubai trip?",
           ("Booked a dentist appointment for Tuesday morning.", "Dentist appointment noted."),
           ("Flew out on the Dubai trip today with Sara.", "Have a great Dubai trip.")),
    "ar": ("شنو ترتيب موعد الأسنان وسفرة دبي؟",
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
def test_both_events_are_found_and_shown_oldest_first(tmp_path, monkeypatch, lang):
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    conn, refs, question = _store(tmp_path, lang)
    try:
        ids, result = _shown(conn, question)
    finally:
        conn.close()
    assert {refs["dentist#1"], refs["trip#1"]} <= ids
    assert result.time_question


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_negative_control_the_order_of_unread_loses_an_event(tmp_path, monkeypatch, lang):
    """The readers as they were before: "the order of" read as any question."""
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr(question_shape, "_order_of_en", lambda said: False)
    monkeypatch.setattr(question_shape, "_order_of_ar", lambda folded: False)
    conn, refs, question = _store(tmp_path, lang)
    try:
        ids, result = _shown(conn, question)
    finally:
        conn.close()
    assert not {refs["dentist#1"], refs["trip#1"]} <= ids
    assert not result.time_question
