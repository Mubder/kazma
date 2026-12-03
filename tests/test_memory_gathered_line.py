"""A count's possibly related line holds its instance (C5 22b of
docs/plans/MEMORY_RECALL_FIXES_PLAN.md).

A question asking how many, or a total (``question_shape.asks_how_many``:
"How many art events did I go to?", "كم فعالية فنية رحت؟", "What did I spend
in total?"), is answered by conversations that each name one instance --
"By the way, the art at the pottery exhibition was lovely" after a talk about
the weekend's chores. A possibly related line kept the fixed bounds, from
its start (a list's 120 + 160 characters), and the instance was further in
(W4).

Now a count's possibly related line is cut around the question's words, or
around the passage that brought it, at the least room
(``limits.RECALL_OTHER_LEAST``), in English and Arabic. The count reading
lists nothing and lowers no floor: gathering below the floor (22a) was
declined, and so was the count read as a list (it showed a neighbour's
wedding for "كم حفلة غنائية حضرت؟"). Controls: the same block made with
today's bounds (``_gathered`` off) shows the start and not the instance; an
ordinary question's possibly related line is made exactly as before.

The class gate: every alternative of the count shape's patterns, read from
the source, has an English and an Arabic question that read as a count, the
one in the pattern's own language exercising that alternative. A planted
alternative with no pair is the negative control.
"""

from __future__ import annotations

import math
import re
import sqlite3
from types import SimpleNamespace

import pytest

_DIM = 40
#: The kind clears the floor; the instance, which holds one of the question's
#: words late in a long turn, stands under "strong" (possibly related).
_KIND, _INSTANCE, _OTHERS = 0.40, 0.335, 0.305

_FILLER_EN = ("This weekend I sorted the garage, took the old boxes to the recycling centre, fixed the squeaky "
              "kitchen door, repainted the fence along the side of the house, cleared the gutters after the "
              "storm, and spent most of Sunday afternoon reorganising the spare room so the cousins have "
              "somewhere to sleep when they visit next month. ")
_FILLER_AR = ("هالويكند رتبت الكراج، وديت الكراتين القديمة لمركز إعادة التدوير، صلحت باب المطبخ اللي يزيّق، "
              "صبغت السور اللي على جنب البيت، نظفت المزاريب بعد العاصفة، وقضيت أغلب عصر الأحد أرتب الغرفة "
              "الزايدة عشان يكون للعيال مكان ينامون فيه لما يزورونا الشهر الجاي. ")

_STORES = {
    "en": {
        "count": "How many art events did I go to?",
        "ordinary": "Tell me about the art events.",
        "kind": ("I went to an art event downtown last night.", "Sounds like a fun evening."),
        "instance": (_FILLER_EN + "By the way, the art at the pottery exhibition was lovely.",
                     "That sounds like a busy and lovely weekend."),
        "others": [f"I {w}." for w in ("cooked rice for lunch", "fixed the bike chain", "paid the rent",
                                       "walked the dog by the river", "called my mum", "washed the car",
                                       "read a short novel", "planted tomatoes", "booked flights to Rome",
                                       "cleaned the windows", "baked bread", "ran five kilometres")],
        "okay": "Okay.",
        "late": "pottery",
    },
    "ar": {
        "count": "كم فعالية فنية رحت؟",
        "ordinary": "احكيلي عن الفعالية الفنية.",
        "kind": ("رحت فعالية فنية في وسط البلد البارحة.", "شكلها سهرة حلوة."),
        "instance": (_FILLER_AR + "وعلى فكرة، معرض الفخار في مركز الحرف كان أحلى فعالية هالشهر.",
                     "شكله ويكند حافل وحلو."),
        "others": [f"{w}." for w in ("طبخت عيش للغدا", "صلحت سلسلة السيكل", "دفعت الإيجار", "مشيت الكلب عند البحر",
                                     "كلمت أمي", "غسلت السيارة", "قريت رواية قصيرة", "زرعت طماط",
                                     "حجزت تذاكر لروما", "نظفت الدرايش", "خبزت خبز", "ركضت خمس كيلو")],
        "okay": "تمام.",
        "late": "الفخار",
    },
}


class _ScriptedEmbedder:
    dim = _DIM

    def __init__(self, questions: tuple[str, ...], cosines: dict[str, float]) -> None:
        self.questions, self.cosines = questions, cosines
        self.axes: dict[str, int] = {}

    def encode(self, text: str) -> list[float]:
        text = text or ""
        vec = [0.0] * _DIM
        if any(text.strip() == q for q in self.questions):
            vec[0] = 1.0
            return vec
        cos = next((c for said, c in self.cosines.items() if said in text), 0.0)
        axis = self.axes.setdefault(text, 1 + len(self.axes) % (_DIM - 1))
        vec[0], vec[axis] = cos, math.sqrt(1.0 - cos * cos)
        return vec


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from kazma_core.memory import dual_write
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    db = sqlite3.connect(str(tmp_path / "memory_state.db"))
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    dual_write._reset_mirror()
    yield SimpleNamespace(db=db, monkeypatch=monkeypatch)
    dual_write._reset_mirror()
    db.close()


def _store(mem, language: str) -> dict[str, str]:
    from kazma_core.memory.dual_write import mirror_episode

    s = _STORES[language]
    # Each text's cosine, keyed by what only it holds.
    late = s["instance"][0][len(_FILLER_EN if language == "en" else _FILLER_AR):]
    cosines = {s["kind"][0]: _KIND, late: _INSTANCE, **{o: _OTHERS for o in s["others"]}}
    embedder = _ScriptedEmbedder((s["count"], s["ordinary"]), cosines)
    mem.monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: embedder)
    mem.monkeypatch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: "scripted-test")
    ids = {}
    turns = [s["kind"], s["instance"], *[(o, s["okay"]) for o in s["others"]]]
    for n, (q, a) in enumerate(turns):
        ids[q] = mirror_episode(session_id=f"chat-{n}", turn_number=1, user_text=q, assistant_text=a,
                                source="chat", tenant_id="default")
        assert ids[q]
    return ids


def _block(mem, question: str):
    from kazma_core.memory.recall import format_recall_block, recall

    result = recall(question, conn=mem.db, tenant_id="default", local_only=True)
    return result, format_recall_block(result)


@pytest.mark.parametrize("language", ["en", "ar"])
def test_a_gathered_line_shows_its_instance(mem, language):
    ids = _store(mem, language)
    s = _STORES[language]
    result, block = _block(mem, s["count"])
    assert result.gathering
    gathered = [h for h in result.episodes if h.id == ids[s["instance"][0]]]
    assert gathered and gathered[0].metadata.get("strength") == "weak"
    assert s["late"] in block


@pytest.mark.parametrize("language", ["en", "ar"])
def test_control_with_todays_bounds_the_line_shows_its_start_only(mem, language):
    _store(mem, language)
    s = _STORES[language]
    mem.monkeypatch.setattr("kazma_core.memory.recall._gathered", lambda _h, _r: False)
    result, block = _block(mem, s["count"])
    assert result.gathering
    assert s["late"] not in block
    assert (_FILLER_EN if language == "en" else _FILLER_AR)[:40] in block


@pytest.mark.parametrize("language", ["en", "ar"])
def test_an_ordinary_questions_possibly_related_line_is_made_as_before(mem, language):
    """Not a count: the same possibly related line keeps the fixed bounds,
    from its start, and the block is byte for byte the one today's bounds
    make (the plan's stop rule: an ordinary turn's block is unchanged)."""
    ids = _store(mem, language)
    s = _STORES[language]
    result, block = _block(mem, s["ordinary"])
    assert not result.gathering
    weak = [h.id for h in result.episodes if h.metadata.get("strength") == "weak"]
    assert weak == [ids[s["instance"][0]]]
    assert s["late"] not in block
    mem.monkeypatch.setattr("kazma_core.memory.recall._gathered", lambda _h, _r: False)
    assert _block(mem, s["ordinary"])[1] == block


def test_a_gathered_line_shows_the_passage_that_brought_it():
    """With none of the question's words in it, a gathered line shows the
    passage that matched the question by meaning (its anchor); not gathered,
    it keeps the line recall made."""
    from kazma_core.memory.recall import RecallHit, RecallResult, _room_by_rank

    question = _FILLER_EN + "We also ordered from Uber Eats twice. " + _FILLER_EN
    start = question.index("We also")
    hit = RecallHit(id="e1", content="", score=0.03, kind="episode", source="dense",
                    metadata={"strength": "weak", "display": question[:300], "sides": (question, "", ""),
                              "beyond": (0, 0, 0), "passage": ("question", start, start + 38)})
    result = RecallResult(beliefs=[], episodes=[hit], summaries=[])
    result.gathering = True
    shown, exact = _room_by_rank(result, lambda *_a: ((1,), True))
    assert "Uber Eats" in shown["e1"][0] and not exact
    result.gathering = False
    assert _room_by_rank(result, lambda *_a: ((1,), True)) == ({}, False)


#: Counts and totals, and what is neither, in both languages: Arabic "كم"
#: before a noun is "how many", before a verb, a measure or "من الوقت" it is
#: "how much" or "how long" (the LongMemEval translations: 73 of the 77
#: English count questions read as one in Gulf Arabic, 74 in MSA; 12 and 43
#: before "كم" was read).
_COUNTS = ("How many art events did I go to?", "What did I spend in total on gifts?",
           "How much did the trips cost altogether?", "What is the combined page count of the two novels?",
           "How many days passed between the two trips?", "كم مرة رحت النادي؟", "كم وصفة جربت؟",
           "كم يوم مر بين الرحلتين؟", "كم المجموع اللي صرفته على الهدايا؟", "شنو الإجمالي اللي دفعته على الرحلات؟",
           "كم صرفت بالمجموع؟", "عدد الكتب اللي قريتها؟", "شنو التكلفة الإجمالية لزيارات البيطري؟",
           "كم عدد إخوتي الكلي؟", "كم ساعة قضيت على المنحوتة؟")
_NOT_COUNTS = ("How much did I save on the heels?", "How often do I run?", "How long did the move take?",
               "كم سعر التذكرة؟", "كم صرفت على الشنطة؟", "كم صرفنا لحد الحين؟", "كم من الوقت أخذ الانتقال؟",
               "كم كان عمري لما انولد أليكس؟", "كم رقم عداد الكهرباء في البيت؟", "كم الساعة الحين؟")


def test_the_question_shape_reads_counts_and_totals_in_both_languages():
    from kazma_core.memory.question_shape import asks_for_all, asks_how_many

    for said in _COUNTS:
        assert asks_how_many(said), said
    for said in ("List every note I asked you to keep.", "عطني كل الاشتراكات"):
        # A list names what it lists: a request for every memory, not a count.
        assert asks_for_all(said) and not asks_how_many(said), said
    for said in _NOT_COUNTS:
        assert not asks_how_many(said), said


@pytest.mark.parametrize("said", ["كم وصفة جربت؟", "كم فعالية فنية رحت؟", "What did I spend in total on gifts?",
                                  "How much did the trips cost altogether?", "كم المجموع اللي صرفته على الهدايا؟"])
def test_a_count_is_no_list_by_the_count_reading(said):
    """The count reading cuts a count's lines; it lists nothing. A list of
    "كم حفلة غنائية حضرت؟" showed a neighbour's wedding as possibly related
    (the main session's decision, 2026-12-03): what is a list stays as
    ``asks_for_all`` read it before ("how many" in English, "كم مرة",
    "عدد")."""
    from kazma_core.memory.question_shape import asks_for_all, asks_how_many

    assert asks_how_many(said) and not asks_for_all(said)


# -- the class gate: every alternative of the count shape is paired --------

#: Each alternative of ``question_shape._COUNT_EN`` and ``_COUNT_AR``, as the
#: source writes it, with an English and an Arabic question that both read as
#: a count; the one in the alternative's own language exercises it.
SHAPES = {
    "how many": ("How many art events did I go to?", "كم فعالية فنية رحت؟"),
    "total\\b": ("What did I spend in total on gifts?", "كم صرفت بالمجموع على الهدايا؟"),
    "altogether\\b": ("How much did the trips cost altogether?", "كم كلفت الرحلات إجمالاً؟"),
    "combined\\b": ("What is the combined page count of the two novels?", "كم عدد صفحات الروايتين؟"),
    "sum of\\b": ("What is the sum of my gym fees?", "شنو مجموع رسوم النادي؟"),
    "كم مره": ("How many times did I go to the gym?", "كم مرة رحت النادي؟"),
    "عدد": ("How many books have I read?", "عدد الكتب اللي قريتها؟"),
    "(?:ال|بال)?مجموع": ("What did I spend in total on gifts?", "كم المجموع اللي صرفته على الهدايا؟"),
    "(?:ال|بال)?اجمالي(?:ه)?": ("What is the total cost of the vet visits?", "شنو التكلفة الإجمالية لزيارات البيطري؟"),
    "اجمالا": ("How much did the trips cost altogether?", "كم كلفت الرحلات إجمالاً؟"),
    "الكلي": ("What is the total number of my siblings?", "كم عدد إخوتي الكلي؟"),
}
#: How each pattern wraps its alternatives.
_EN_WRAP = ("\\b(?:", ")")
_AR_WRAP = ("(?:^|\\s)(?:", ")(?=\\s|$|[؟?.,،!])")


def _alternatives(source: str, wrap: tuple[str, str]) -> list[str]:
    """The top-level alternatives of a pattern written ``head(...)tail``."""
    head, tail = wrap
    assert source.startswith(head) and source.endswith(tail), (
        f"the count pattern is no longer written {head}...{tail}: read it the new way here: {source}")
    inner = source[len(head):len(source) - len(tail)]
    found, depth, start, i, in_class = [], 0, 0, 0, False
    while i < len(inner):
        ch = inner[i]
        if ch == "\\":
            i += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            found.append(inner[start:i])
            start = i + 1
        i += 1
    found.append(inner[start:])
    return found


def _unpaired(en_source: str, ar_source: str, shapes: dict[str, tuple[str, str]]) -> list[str]:
    """Why the count shape is not paired: an alternative with no row, a row
    whose own-language question does not exercise its alternative, or a row
    whose questions do not both read as a count."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.question_shape import asks_how_many

    problems = []
    for source, wrap, flags, own, read in (
            (en_source, _EN_WRAP, re.IGNORECASE, 0, lambda t: t),
            (ar_source, _AR_WRAP, 0, 1, lambda t: fold_for_search(t).lower())):
        for alt in _alternatives(source, wrap):
            row = shapes.get(alt)
            if row is None:
                problems.append(f"{alt!r} has no English and Arabic pair")
                continue
            if not re.search(wrap[0] + alt + wrap[1], read(" ".join(row[own].split())), flags):
                problems.append(f"{alt!r}: {row[own]!r} does not exercise it")
            problems += [f"{alt!r}: {said!r} does not read as a count" for said in row if not asks_how_many(said)]
    return problems


def test_every_alternative_of_the_count_shape_is_paired():
    from kazma_core.memory.question_shape import _COUNT_AR, _COUNT_EN

    assert _unpaired(_COUNT_EN.pattern, _COUNT_AR.pattern, SHAPES) == []


def test_control_a_planted_alternative_with_no_pair_is_found():
    from kazma_core.memory.question_shape import _COUNT_AR, _COUNT_EN

    planted_en = _COUNT_EN.pattern[:-1] + "|in all\\b)"
    assert _unpaired(planted_en, _COUNT_AR.pattern, SHAPES) == ["'in all\\\\b' has no English and Arabic pair"]
    planted_ar = _COUNT_AR.pattern.replace("|الكلي)", "|بالتمام)")
    assert _unpaired(_COUNT_EN.pattern, planted_ar, SHAPES) == ["'بالتمام' has no English and Arabic pair"]
    wrong = dict(SHAPES, **{"عدد": ("How many books have I read?", "كم كتاب قريت؟")})
    assert _unpaired(_COUNT_EN.pattern, _COUNT_AR.pattern, wrong) == [
        "'عدد': 'كم كتاب قريت؟' does not exercise it"]
