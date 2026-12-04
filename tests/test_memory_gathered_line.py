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
from pathlib import Path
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


#: A parity gap declined, with why (AGENTS.md section 57, 2026-12-03): the
#: English is a list ("how many"), the Arabic is not; both are counts.
#: Reading the Arabic as a list lost locked precision (dense 0.2259 ->
#: 0.2199, the small store 0.6771 -> 0.6712) and failed the fact kinds' lock.
DECLINED_PARITY = (("How many recipes have I tried?", "كم وصفة جربت؟"),)


@pytest.mark.parametrize(("english", "arabic"), DECLINED_PARITY)
def test_the_declined_parity_gap_is_as_recorded(english, arabic):
    """Both count; only the English lists. When this changes, the record in
    section 57 goes with it."""
    from kazma_core.memory.question_shape import asks_for_all, asks_how_many

    assert asks_how_many(english) and asks_how_many(arabic)
    assert asks_for_all(english) and not asks_for_all(arabic)
    section = (Path(__file__).resolve().parents[1] / "docs/agents/57-weak-spot-roadmap.md").read_text(encoding="utf-8")
    assert arabic in section and "DECLINED_PARITY" in section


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
    "(?:what(?:'s| is| was| are| were)|tell me|give me)\\s+(?:the\\s+|my\\s+|our\\s+)?(?:total\\s+)?number of\\b": (
        "What's the number of books I read?", "شنو عدد الكتب اللي قريتها؟"),
    "(?:a|the|my|our)\\s+(?:\\w+\\s+)?count of\\b": (
        "Give me a count of my trips to the coast.", "عطني عدد رحلاتي للساحل."),
    "sum of\\b": ("What is the sum of my gym fees?", "شنو مجموع رسوم النادي؟"),
    "in total\\b": ("What did I spend in total on gifts?", "كم صرفت بالمجموع على الهدايا؟"),
    "totals\\b": ("What are my totals for the month?", "شنو مجموع مصاريفي هالشهر؟"),
    "total (?:number|amount|cost|count|spend|spent|price|time|distance|weight|money|value|sum|length|size"
    "|hours|days|weeks|months|years|of)\\b": (
        "What is the total cost of the vet visits?", "شنو التكلفة الإجمالية لزيارات البيطري؟"),
    "(?:the|my|our|your|their) total(?=\\s*(?:$|[?.!,]|is\\b|was\\b|came\\b|for\\b))": (
        "What's my total for groceries this month?", "كم المجموع حق البقالة هالشهر؟"),
    "(?:the|my|our|your|their) combined(?=\\s*(?:$|[?.!,]|is\\b|was\\b|came\\b|for\\b)|\\s+(?:\\w+\\s+)?(?:total"
    "|cost|amount|spend|spent|price|time|distance|weight|value|sum|number|count|bill|hours|minutes|miles|days"
    "|pages|steps)\\b)": (
        "What is the combined page count of the two novels?", "كم عدد صفحات الروايتين؟"),
    "(?:overall|grand)\\s+(?:total|cost|amount|spend|spent|price|sum|number|count|bill)\\b": (
        "What was the overall cost of the trip?", "شنو التكلفة الإجمالية للرحلة؟"),
    "total\\s+(?:\\w+\\s+)?(?:minutes|hours|miles|kilometres|kilometers|km|steps|laps|pages|calories)\\b": (
        "What were my total running miles in March?", "كم كيلو ركضت بالمجموع في مارس؟"),
    "[وف]?كم مر(?:ه|ات)": ("And how many times did I go to the gym?", "وكم مرة رحت النادي؟"),
    "(?:ال|بال)?عدد(?:هم|هن|ها|ه|ي|ك|نا|كم)?": ("How many of them are there?", "عددهم كم؟"),
    "(?:ال|بال)?مجموع(?:هم|هن|ها|ي|ك|نا|كم)?": ("What is their total?", "مجموعهم كم؟"),
    "(?:ال|بال)?اجمالي(?:ه)?": ("What is the total cost of the vet visits?", "شنو التكلفة الإجمالية لزيارات البيطري؟"),
    "اجمالا": ("How much did the trips cost altogether?", "كم كلفت الرحلات إجمالاً؟"),
    "(?:ال|بال)?(?:عدد|مجموع|مبلغ|حساب|وقت|وزن|سعر|مصروف|دخل|تكلفه|ثمن|طول|مسافه|عمر)\\S{0,3}\\s+الكلي(?:ه)?": (
        "What was the total amount I paid for the trips?", "وش المبلغ الكلي اللي دفعته على الرحلات؟"),
}
#: ``question_shape._TOTAL_EN``'s alternatives: a total word ending a
#: question that asks an amount or a count.
TOTALS = {
    "altogether\\b": ("How much money did I spend altogether on concerts?", "كم صرفت إجمالاً على الحفلات؟"),
    "in all\\b(?!\\s+(?:of|my|the|your|our|their|his|her|these|those|its|this|that)\\b)": (
        "How much did I spend on books in all?", "كم صرفت على الكتب بالمجموع؟"),
    "overall(?=\\s*(?:$|[?.!])|\\W+how (?:much|many|long|far)\\b)": (
        "Overall, how much did I spend on books?", "إجمالاً، كم صرفت على الكتب؟"),
    "combined(?=\\s*(?:$|[?.!]))": ("What did the two phones cost combined?", "كم كلف التلفونين بالمجموع؟"),
}
#: ``question_shape._BARE_TOTAL_EN``'s alternative: "total" in a question
#: of money or of how many.
BARE_TOTALS = {
    "total(?=\\s*(?:$|[?.!,])|\\s+(?:this|that|in|for|of|last|during|so|across|over|on|at|from|between"
    "|since|per|altogether)\\b)": (
        "How long did I practice piano total this week?", "كم ساعة تمرنت على البيانو هالأسبوع بالمجموع؟"),
}
#: How each pattern wraps its alternatives.
_EN_WRAP = ("\\b(?:", ")")
_AR_WRAP = ("(?:^|\\s)(?:", ")(?=\\s|$|[؟?.,،!])")
_TOTAL_WRAP = ("\\b(?:", ")")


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


def _unpaired(en_source: str, ar_source: str, shapes: dict[str, tuple[str, str]],
              total_source: str | None = None, totals: dict[str, tuple[str, str]] | None = None,
              bare_source: str | None = None) -> list[str]:
    """Why the count shape is not paired: an alternative with no row, a row
    whose own-language question does not exercise its alternative, or a row
    whose questions do not both read as a count."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.question_shape import _BARE_TOTAL_EN, _TOTAL_EN, asks_how_many

    problems = []
    for source, wrap, flags, own, read, rows in (
            (en_source, _EN_WRAP, re.IGNORECASE, 0, lambda t: t, shapes),
            (ar_source, _AR_WRAP, 0, 1, lambda t: fold_for_search(t).lower(), shapes),
            (total_source or _TOTAL_EN.pattern, _TOTAL_WRAP, re.IGNORECASE, 0, lambda t: t,
             TOTALS if totals is None else totals),
            (bare_source or _BARE_TOTAL_EN.pattern, _TOTAL_WRAP, re.IGNORECASE, 0, lambda t: t, BARE_TOTALS)):
        for alt in _alternatives(source, wrap):
            row = rows.get(alt)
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
    planted_ar = _COUNT_AR.pattern.replace("|اجمالا|", "|اجمالا|بالتمام|")
    assert _unpaired(_COUNT_EN.pattern, planted_ar, SHAPES) == ["'بالتمام' has no English and Arabic pair"]
    key = "(?:ال|بال)?عدد(?:هم|هن|ها|ه|ي|ك|نا|كم)?"
    wrong = dict(SHAPES, **{key: ("How many books have I read?", "كم كتاب قريت؟")})
    assert _unpaired(_COUNT_EN.pattern, _COUNT_AR.pattern, wrong) == [
        f"{key!r}: 'كم كتاب قريت؟' does not exercise it"]
    from kazma_core.memory.question_shape import _TOTAL_EN

    planted_total = _TOTAL_EN.pattern[:-1] + "|in sum\\b)"
    assert _unpaired(_COUNT_EN.pattern, _COUNT_AR.pattern, SHAPES, planted_total) == [
        "'in sum\\\\b' has no English and Arabic pair"]


# -- what "كم" reads as no count, and its English twin (the C5 review) -------

#: Each word after which "كم" asks "how much" or "how long", not "how many",
#: with an English question that is no count either; a noun's "ال" and
#: possessive forms read as it does ("كم السعر", "كم سعرها"). True marks a
#: noun.
KAM_TWINS: dict[str, tuple[str, bool]] = {
    "من": ("How much of it?", False), "منذ": ("How long ago?", False), "كان": ("How much was it?", False),
    "كانت": ("How much was she?", False), "كنت": ("How old was I?", False), "صار": ("How much is it now?", False),
    "صارت": ("How much has it become?", False), "زاد": ("How much did it rise?", False),
    "زادت": ("How much did it go up?", False), "نقص": ("How much did it drop?", False),
    "بقي": ("How much is left?", False), "باقي": ("How much remains?", False), "ضل": ("How much is left?", False),
    "ظل": ("How long did it stay?", False), "مضي": ("How long has passed?", False),
    "فات": ("How long has gone by?", False), "استغرق": ("How long did it take?", False),
    "استغرقت": ("How long did it last?", False), "اخذ": ("How long did it take?", False),
    "ياخذ": ("How long does it take?", False), "تاخذ": ("How long does she take?", False),
    "يكلف": ("How much does it cost?", False), "تكلف": ("How much does it cost?", False),
    "كلف": ("How much did it cost?", False), "سعر": ("What's the price?", True), "ثمن": ("What's its price?", True),
    "عمر": ("How old is it?", True), "رقم": ("What's the number?", True), "الساعه": ("What time is it?", False),
    "الوقت": ("How much time?", False), "وقت": ("How much time?", True), "مبلغ": ("What's the amount?", True),
    "نسبه": ("What's the rate?", True), "طول": ("How tall is it?", True), "وزن": ("How heavy is it?", True),
    "حجم": ("How big is it?", True), "مسافه": ("How far is it?", True), "درجه": ("What's the temperature?", True),
    "تكلفه": ("What's the cost?", True), "قيمه": ("What's it worth?", True),
    "مده": ("How long is it?", True), "يستغرق": ("How long does it take?", False),
    "تستغرق": ("How long does it take her?", False), "بعد": ("How much further is it?", False),
    "يبعد": ("How far is it?", False), "تبعد": ("How far is she?", False), "اسرع": ("How much faster?", False),
    "اكثر": ("How much more?", False), "اقل": ("How much less?", False), "اغلي": ("How much dearer?", False),
    "ارخص": ("How much cheaper?", False), "اطول": ("How much longer?", False), "اقصر": ("How much shorter?", False),
    "اكبر": ("How much bigger?", False), "اصغر": ("How much smaller?", False), "ابعد": ("How much further?", False),
    "اقرب": ("How much nearer?", False), "احتاج": ("How much do I need?", False),
    "يحتاج": ("How much does he need?", False), "تحتاج": ("How much do you need?", False),
    "وانا": ("And how am I?", False), "وانت": ("And how are you?", False), "وهو": ("And how is he?", False),
    "وهي": ("And how is she?", False), "واحنا": ("And how are we?", False), "ونحن": ("And how are we?", False),
    "انا": ("How I am!", False), "انت": ("How kind you are!", False), "انتي": ("How kind you are!", False),
    "انتم": ("How kind you all are!", False), "احنا": ("How lucky we are!", False), "نحن": ("How lucky we are!", False),
    "هو": ("How kind he is!", False), "هي": ("How kind she is!", False), "هم": ("How kind they are!", False),
    "لي": ("How long since I went?", False), "له": ("How long since he called?", False),
    "لك": ("How long since you came?", False), "لها": ("How long since she left?", False),
    "لنا": ("How long since we met?", False), "لهم": ("How long since they moved?", False),
    "لكم": ("How long since you all came?", False),
    "راتب": ("What's the salary?", True), "معاش": ("What's the pension?", True), "رصيد": ("What's the balance?", True),
    "ايجار": ("How much is the rent?", True), "فلوس": ("How much money?", True),
    "مصروف": ("What's the allowance?", True), "ميزانيه": ("What's the budget?", True),
    "اجره": ("What's the fare?", True), "اجر": ("What's the wage?", True), "دخل": ("What's the income?", True),
    "مهر": ("What's the dowry?", True), "عربون": ("What's the deposit?", True),
    # The recheck of 7edff6f32.
    "مرتب": ("What's the pay?", True), "حراره": ("What's the temperature?", True),
    "سرعه": ("What's the speed?", True), "نتيجه": ("What's the score?", True), "معدل": ("What's the average?", True),
    "كميه": ("What's the quantity?", True), "فرق": ("What's the difference?", True),
}
#: Each verb of how long or how far, and "حق" with its owners, "كم" asks
#: how much by (the recheck of 7edff6f32), with an English twin.
KAM_VERB_TWINS: dict[str, str] = {
    "نمت": "How long did I sleep?", "نمنا": "How long did we sleep?", "نام": "How long did he sleep?",
    "نامت": "How long did she sleep?", "ناموا": "How long did they sleep?", "رحت": "How far did I go?",
    "رحنا": "How far did we go?", "راح": "How far did he go?", "راحت": "How far did she go?",
    "راحوا": "How far did they go?", "جيت": "How late did I come?", "جينا": "How late did we come?",
    "جا": "How late did he come?", "جات": "How late did she come?", "جوا": "How late did they come?",
    "استمر": "How long did it last?", "استمرت": "How long did she keep at it?",
    "استمروا": "How long did they keep at it?", "دام": "How long did it last?", "دامت": "How long did it go on?",
    "مشي": "How far did he walk?", "مشت": "How far did she walk?", "مشوا": "How far did they walk?",
    "سافر": "How long did he travel?", "سافرت": "How long did I travel?", "سافروا": "How long did they travel?",
    "تبي": "How much do you want?", "يبي": "How much does he want?", "ابي": "How much do I want?",
    "نبي": "How much do we want?", "تبون": "How much do you all want?", "يبون": "How much do they want?",
    "تبين": "How much do you want, love?", "يطول": "How long will it take?", "تطول": "How long will she take?",
    "بيطول": "How long is it going to take?", "بتطول": "How long is she going to take?",
    "يدوم": "How long does it last?", "تدوم": "How long does she last?", "يستمر": "How long does it go on?",
    "تستمر": "How long does she go on?", "ينام": "How long does he sleep?", "تنام": "How long does she sleep?",
    "انام": "How long do I sleep?", "يمشي": "How far does he walk?", "تمشي": "How far does she walk?",
    "امشي": "How far do I walk?", "يسافر": "How long does he travel?", "تسافر": "How long does she travel?",
    "اسافر": "How long do I travel?",
    "حق": "How much is it?", "حقه": "How much is his?", "حقها": "How much is hers?", "حقي": "How much is mine?",
    "حقك": "How much is yours?", "حقهم": "How much is theirs?", "حقنا": "How much is ours?",
    "حقكم": "How much is yours, all of you?",
}
#: Money that is counted too: no count bare or with "ال" or an owner; a count
#: before a verb or a holding ("كم فاتورة دفعت؟", "How many bills did I pay?").
KAM_COUNTED_TWINS: dict[str, tuple[str, str]] = {
    "حساب": ("What's the bill?", "How many accounts do I have?"),
    "فاتوره": ("How much is the invoice?", "How many bills did I pay?"),
    "قسط": ("How much is the instalment?", "How many instalments did I pay?"),
    "اقساط": ("How much are the instalments?", "How many instalments do I have?"),
    "دين": ("How much is the debt?", "How many debts do I have?"),
    "قرض": ("How much is the loan?", "How many loans did I take?"),
    "رسم": ("What's the fee?", "How many fees did I pay?"),
    "رسوم": ("What are the fees?", "How many fees did I pay?"),
    "ضريبه": ("How much is the tax?", "How many taxes did I pay?"),
    "تامين": ("How much is the insurance?", "How many insurance policies do I have?"),
    "اشتراك": ("How much is the subscription?", "How many subscriptions do I have?"),
}


#: The owners a noun is asked with ("my", "his", "her", "their", "your", "our").
_OWNERS = ("ي", "ه", "ها", "هم", "ك", "كم", "نا")


def _owned_forms(word: str) -> list[str]:
    """*word* as a person asks it: with "ال", and with each owner, a "ة"
    (folded "ه") written "ت" before it ("تكلفته", "فاتورتي"), as Arabic is
    written; never "تكلفهي", which no one writes."""
    stem = word[:-1] + "ت" if word.endswith("ه") else word
    return [f"ال{word}", *(stem + owner for owner in _OWNERS)]


def _kam_unpaired(twins: dict[str, tuple[str, bool]], counted: dict[str, tuple[str, str]],
                  verbs: dict[str, str] | None = None) -> list[str]:
    from kazma_core.memory.question_shape import (
        _KAM_COUNTABLE_AMOUNTS,
        _KAM_HOW_LONG_VERBS,
        _KAM_NOT_A_COUNT,
        _KAM_PRICE_OF,
        asks_how_many,
    )

    verbs = KAM_VERB_TWINS if verbs is None else verbs
    problems = [f"{w!r} has no English twin" for w in sorted(_KAM_NOT_A_COUNT - set(twins))]
    problems += [f"{w!r} has no English twin" for w in sorted(_KAM_COUNTABLE_AMOUNTS - set(counted))]
    problems += [f"{w!r} has no English twin" for w in sorted((_KAM_HOW_LONG_VERBS | _KAM_PRICE_OF) - set(verbs))]
    for word, english in verbs.items():
        problems += [f"{said!r} reads as a count" for said in (f"كم {word}؟", english) if asks_how_many(said)]
    for word, (english, noun) in twins.items():
        asked = [f"كم {word}؟"] + ([f"كم {form}؟" for form in _owned_forms(word)] if noun else [])
        problems += [f"{said!r} reads as a count" for said in [*asked, english] if asks_how_many(said)]
    for word, (english, english_count) in counted.items():
        asked = [f"كم {word}؟", *(f"كم {form}؟" for form in _owned_forms(word))]
        problems += [f"{said!r} reads as a count" for said in [*asked, english] if asks_how_many(said)]
        problems += [f"{said!r} reads as no count" for said in (f"كم {word} عندي؟", f"كم {word} دفعت؟",
                                                                   english_count) if not asks_how_many(said)]
    return problems


def test_every_word_kam_reads_as_no_count_has_an_english_twin():
    """Each word "كم" asks "how much" or "how long" by, with its "ال" and
    possessive forms, and an English twin that is no count either (the C5
    review's Medium: "كم السعر", "كم عمرك", "كم راتبي" read as counts)."""
    assert _kam_unpaired(KAM_TWINS, KAM_COUNTED_TWINS) == []


def test_control_a_word_without_a_twin_or_read_as_a_count_is_found():
    short = {k: v for k, v in KAM_TWINS.items() if k != "سعر"}
    assert _kam_unpaired(short, KAM_COUNTED_TWINS) == ["'سعر' has no English twin"]
    verbs = {k: v for k, v in KAM_VERB_TWINS.items() if k != "نمت"}
    assert _kam_unpaired(KAM_TWINS, KAM_COUNTED_TWINS, verbs) == ["'نمت' has no English twin"]
    counted = dict(KAM_TWINS, سعر=("How many prices are there?", True))
    assert _kam_unpaired(counted, KAM_COUNTED_TWINS) == ["'How many prices are there?' reads as a count"]


def test_control_the_owned_forms_are_the_ones_people_write(monkeypatch):
    """The bases before the recheck, planted: "ة" written "ت" before an owner
    ("كم تكلفته؟") read as a count, and the gate, asking the forms people
    write, finds it (it asked "كم تكلفهي؟" before, and passed)."""
    from kazma_core.memory import question_shape

    def without_the_taa(word):
        bases = {word}
        for prefix in ("بال", "وال", "فال", "ال"):
            if word.startswith(prefix) and len(word) - len(prefix) >= 2:
                bases.add(word[len(prefix):])
                break
        for base in list(bases):
            for owner in question_shape._KAM_OWNERS:
                if base.endswith(owner) and len(base) - len(owner) >= 2:
                    bases.add(base[: -len(owner)])
                    break
        return bases

    monkeypatch.setattr(question_shape, "_kam_bases", without_the_taa)
    assert "'كم تكلفته؟' reads as a count" in _kam_unpaired(KAM_TWINS, KAM_COUNTED_TWINS)


#: The C5 review's rows, each Arabic question with its English twin: both
#: read the same way.
PAIRED_READINGS = (
    ("كم السعر؟", "What's the price?", False), ("كم عمرك؟", "How old are you?", False),
    ("كم عمرهم؟", "How old are they?", False), ("كم راتبي؟", "What's my salary?", False),
    ("كم رصيدي؟", "What's my balance?", False), ("كم الحساب؟", "How much is the bill?", False),
    ("كم الفاتورة؟", "How much is the invoice?", False), ("كم إيجار الشقة؟", "How much is the flat's rent?", False),
    ("كم قسط السيارة؟", "How much is the car instalment?", False),
    ("كم أصرف بالشهر؟", "How much do I spend a month?", False), ("كم يطلع؟", "How much does it come to?", False),
    ("كم دفع أبوي؟", "How much did my dad pay?", False), ("كم صرفوا؟", "How much did they spend?", False),
    ("كم دفعتها؟", "How much did I pay for it?", False), ("كم كلفتني؟", "How much did it cost me?", False),
    ("كم لي ما رحت النادي؟", "How long since I went to the gym?", False),
    ("كم له ما اتصل؟", "How long since he called?", False), ("كم ضل؟", "How much is left?", False),
    ("كم مضى؟", "How long has passed?", False), ("كم أنت لطيف!", "How kind you are!", False),
    ("كم أحبك", "How much I love you", False),
    ("وش قال الدكتور عن الكلى؟", "What did the doctor say about the kidneys?", False),
    ("شفت الكسوف الكلي؟", "Did you see the total eclipse?", False),
    ("دمجت الوصفتين، كيف طلعت؟", "I combined the two recipes, how did it turn out?", False),
    ("هل هو سيئ تماماً؟", "Is it altogether bad?", False),
    ("كيف كانت الرحلة بشكل عام؟", "How was the trip overall?", False),
    ("أي مجموعة انضميت لها أول؟", "Which group did I join first?", False),
    ("وش رقم هاتف مكتب السياحة؟", "What's the phone number of the tourism office?", False),
    ("كم دفعته؟", "How much did I pay for it?", False),
    ("كم نبتة طماطم زرعت؟", "How many tomato plants did I plant?", True),
    ("كم تكلفته؟", "What did it cost?", False), ("كم قيمته؟", "What's it worth?", False),
    ("كم فاتورتي؟", "How much is my bill?", False), ("كم ميزانيتي؟", "What's my budget?", False),
    ("كم درجتي؟", "What's my grade?", False), ("كم نسبته؟", "What's his share?", False),
    ("كم أجرته؟", "What's his fee?", False), ("كم مدة الرحلة؟", "How long is the trip?", False),
    ("كم المدة؟", "How long is it?", False), ("كم مدته؟", "How long did it last?", False),
    ("كم يستغرق المشوار؟", "How long does the drive take?", False),
    ("كم تبعد دبي؟", "How far is Dubai?", False), ("كم يبعد المطار؟", "How far is the airport?", False),
    ("كم بالشهر؟", "How much a month?", False), ("كم بالساعة؟", "How much an hour?", False),
    ("كم أعطيته؟", "How much did I give him?", False), ("كم عطيته؟", "How much did I give him?", False),
    ("شنو التكلفة الإجمالية للرحلة؟", "What was the overall cost of the trip?", True),
    ("شنو المجموع الكلي؟", "What's the grand total?", True),
    ("كم صرفت إجمالاً على الحفلات؟", "How much money did I spend altogether on concerts?", True),
    ("إجمالاً، كم صرفت على الكتب؟", "Overall, how much did I spend on books?", True),
    ("أي يوم كان الكسوف الكلي؟", "What day was the total eclipse?", False),
    ("هل كان الكسوف الكلي ظاهر لدقايق؟", "Was the total eclipse visible for minutes?", False),
    ("كم بالون اشتريت للحفلة؟", "How many balloons did I buy for the party?", True),
    ("كم بالضبط كتاب قريت هالسنة؟", "Exactly how many books did I read this year?", True),
    ("كم بالضبط مرة رحت الجيم؟", "Exactly how many times did I go to the gym?", True),
    ("كم بالتحديد مطعم جربت؟", "How many restaurants exactly did I try?", True),
    ("كم بالتقريب حفلة حضرت؟", "Roughly how many concerts did I attend?", True),
    ("كم ساعة تمرنت على البيانو هالأسبوع بالمجموع؟", "How long did I practice piano total this week?", True),
    ("كم كيلو ركضت بالمجموع في مارس؟", "What were my total running miles in March?", True),
    ("كم دقيقة تأملت الأسبوع اللي فات إجمالاً؟", "Total minutes I meditated last week?", True),
    ("كم ساعة أخذت رحلاتي بالمجموع؟", "How long did my trips take total?", True),
    ("وين صرفت أكثر فلوس في كل ٢٠٢٣؟", "Where did I spend the most money in all of 2023?", False),
    ("في كل رحلاتي، أي فندق قعدت فيه أكثر أيام؟", "In all my trips, which hotel did I stay at the most days?",
     False),
    ("كيف كان شعوري بشكل عام عن ساعات شغلي؟", "How did I feel overall about my hours at work?", False),
    ("كم دفعت أمس وكم كتاب اشتريت؟", "How much did I pay yesterday, and how many books did I buy?", True),
    ("كم صرفت امس وكم كتاب شريت؟", "How much did I spend yesterday and how many books did I get?", True),
    ("كم السعر الحين وكم حبة باقي؟", "What's the price now, and how many are left?", True),
    ("كم بالضبط دفعت وكم كتاب اشتريت؟", "How much exactly did I pay, and how many books did I buy?", True),
    ("كم بالضبط؟", "How much exactly?", False), ("كم بالتحديد؟", "How much precisely?", False),
    ("كم بالتقريب؟", "Roughly how much?", False), ("كم بالريال؟", "How much in riyals?", False),
    ("كم بالدرهم؟", "How much in dirhams?", False), ("كم بالدولار دفعت؟", "How much did I pay in dollars?", False),
    ("كم بالدينار كلفت الرحلة؟", "How much did the trip cost in dinars?", False),
    ("كم بالمية خصم؟", "What percent off was it?", False), ("كم بالمئة؟", "What percentage?", False),
    ("كم صرفت هالسنة بالمجموع؟", "How much did I spend in all this year?", True),
    ("كم صرفت في كل رحلاتي بالمجموع؟", "How much did I spend in all of my trips?", True),
    ("إجمالاً كم صرفت؟", "How much overall did I spend?", True),
    ("كم صرفت على الكتب إجمالاً؟", "How much did I spend, overall, on books?", True),
    ("كم ساعة أخذت تماريني هالشهر بالمجموع؟", "How long did my workouts take overall this month?", True),
    # The recheck of 7edff6f32: a noun with the article, a holding, a
    # measure, a verb of how long or how far after "كم" asks how much.
    ("كم النتيجة؟", "What was the score?", False), ("كم السرعة؟", "What was the speed?", False),
    ("كم الحرارة اليوم؟", "What's the temperature today?", False),
    ("كم حرارة الجو؟", "What's the temperature outside?", False), ("كم المعدل؟", "What's the average?", False),
    ("كم الكمية؟", "What's the quantity?", False), ("كم الفرق؟", "What's the difference?", False),
    ("كم مرتبك؟", "What's your salary?", False), ("كم الحين الساعة؟", "What time is it now?", False),
    ("كم الكتب اللي قريت؟", "How much were the books I read?", False),
    ("كم نمت أمس؟", "How long did I sleep yesterday?", False), ("كم رحت مشي؟", "How far did I walk?", False),
    ("كم جيت متأخر؟", "How late did I come?", False), ("كم استمر الاجتماع؟", "How long did the meeting last?", False),
    ("كم دام المؤتمر؟", "How long did the conference last?", False),
    ("كم نام الولد؟", "How long did the boy sleep?", False), ("كم مشى أبوي؟", "How far did my father walk?", False),
    ("كم سافر أخوي؟", "How long did my brother travel?", False), ("كم تبي؟", "How much do you want?", False),
    ("كم يبي؟", "How much does he want?", False), ("كم يطول الطريق؟", "How long does the road take?", False),
    ("كم بيطول الانتظار؟", "How long will the wait be?", False), ("كم حقه؟", "How much is it?", False),
    ("كم عندك؟", "How much do you have?", False), ("كم معك؟", "How much have you got on you?", False),
    ("كم ألف شخص حضر الحفلة؟", "How many thousand people came to the concert?", True),
    ("كم كتاب قريت؟", "How many books did I read?", True),
    ("شنو الوزن الكلي للعلف اللي شريته؟", "What is the total weight of the feed I bought?", True),
    ("وكم مرة رحت؟", "And how many times did I go?", True),
    ("وكم كتاب قريت؟", "And how many books did I read?", True),
    ("كم من مرة زرت الطبيب؟", "How many times did I visit the doctor?", True),
    ("كم تيشيرت اشتريت؟", "How many T-shirts did I buy?", True),
    ("كم جاكيت عندي؟", "How many jackets do I have?", True),
    ("كم مرات رحت السينما؟", "How many times did I go to the cinema?", True),
    ("عددهم كم؟", "How many of them are there?", True), ("مجموعهم كم؟", "What is their total?", True),
    ("شنو العدد؟", "What's the number of them?", True), ("كم فاتورة دفعت؟", "How many bills did I pay?", True),
    ("كم حساب عندي؟", "How many accounts do I have?", True),
    ("شنو عدد الكتب اللي قريتها؟", "What's the number of books I read?", True),
    ("عطني عدد رحلاتي.", "Give me a count of my trips.", True),
    ("كم صرفت بالمجموع؟", "How much did I spend in all?", True),
    ("كم صرفت إجمالاً؟", "What did I spend overall?", True),
    ("شنو مجموع مصاريفي هالشهر؟", "What are my totals for the month?", True),
)


@pytest.mark.parametrize(("arabic", "english", "count"), PAIRED_READINGS)
def test_arabic_and_english_read_a_count_alike(arabic, english, count):
    from kazma_core.memory.question_shape import asks_how_many

    assert (asks_how_many(arabic), asks_how_many(english)) == (count, count)


# -- the gate: every total word, in every kind of amount, in both languages ---

#: Each word a total is asked with, in a question of money, of time and of
#: distance, with its Arabic twin: both read as a count. A context lost on
#: one side fails a row (aa691b366 kept "total" for money alone: "How long
#: did I practice piano total this week?" read as no count while its Arabic
#: twin counted; the recheck's Medium).
def _total_words() -> tuple[str, ...]:
    """The words a total is asked with, read from the module's patterns
    (each alternative's leading words): a new one is asked here too."""
    from kazma_core.memory.question_shape import _BARE_TOTAL_EN, _COUNT_EN, _TOTAL_EN

    words = {re.match(r"[a-z ]+", alt).group().strip() for source, wrap in ((_TOTAL_EN.pattern, _TOTAL_WRAP),
                                                                          (_BARE_TOTAL_EN.pattern, _TOTAL_WRAP))
             for alt in _alternatives(source, wrap)}
    words |= {alt.removesuffix("\\b") for alt in _alternatives(_COUNT_EN.pattern, _EN_WRAP) if alt == "in total\\b"}
    return tuple(sorted(words))


TOTAL_WORDS = ("total", "in total", "altogether", "overall", "in all", "combined")
AMOUNT_KINDS = ("money", "time", "distance")
TOTAL_CONTEXTS: dict[tuple[str, str], tuple[str, str]] = {
    ("total", "money"): ("How much did I spend total on gifts?", "كم صرفت على الهدايا بالمجموع؟"),
    ("total", "time"): ("How long did I practice piano total this week?",
                        "كم ساعة تمرنت على البيانو هالأسبوع بالمجموع؟"),
    ("total", "distance"): ("What were my total running miles in March?", "كم كيلو ركضت بالمجموع في مارس؟"),
    ("in total", "money"): ("How much did I spend in total on gifts?", "كم صرفت بالمجموع على الهدايا؟"),
    ("in total", "time"): ("How long did I study in total last week?", "كم ساعة ذاكرت بالمجموع الأسبوع اللي فات؟"),
    ("in total", "distance"): ("How far did I walk in total last month?", "كم كيلو مشيت بالمجموع الشهر اللي فات؟"),
    ("altogether", "money"): ("How much money did I spend altogether on concerts?", "كم صرفت إجمالاً على الحفلات؟"),
    ("altogether", "time"): ("How long did the flights take altogether?", "كم ساعة أخذت الرحلات إجمالاً؟"),
    ("altogether", "distance"): ("How far did I cycle altogether?", "كم كيلو سقت سيكل إجمالاً؟"),
    ("overall", "money"): ("Overall, how much did I spend on books?", "إجمالاً، كم صرفت على الكتب؟"),
    ("overall", "time"): ("Overall, how long did I spend on the project?", "إجمالاً، كم ساعة قضيت على المشروع؟"),
    ("overall", "distance"): ("How far did I drive overall?", "كم كيلو سقت إجمالاً؟"),
    ("in all", "money"): ("How much did I spend on books in all?", "كم صرفت على الكتب بالمجموع؟"),
    ("in all", "time"): ("How long did I train in all?", "كم ساعة تدربت بالمجموع؟"),
    ("in all", "distance"): ("How far did I hike in all?", "كم كيلو مشيت في الهايكنق بالمجموع؟"),
    ("combined", "money"): ("What did the two phones cost combined?", "كم كلف التلفونين بالمجموع؟"),
    ("combined", "time"): ("How long were the two films combined?", "كم مدة الفيلمين بالمجموع؟"),
    ("combined", "distance"): ("How far are the two trails combined?", "كم طول المسارين بالمجموع؟"),
}
#: The same words where no total is asked, with Arabic twins that ask none.
NOT_TOTALS = (
    ("What day was the total eclipse?", "أي يوم كان الكسوف الكلي؟"),
    ("Was the total eclipse visible for minutes?", "هل كان الكسوف الكلي ظاهر لدقايق؟"),
    ("Where did I spend the most money in all of 2023?", "وين صرفت أكثر فلوس في كل ٢٠٢٣؟"),
    ("In all my trips, which hotel did I stay at the most days?", "في كل رحلاتي، أي فندق قعدت فيه أكثر أيام؟"),
    ("How did I feel overall about my hours at work?", "كيف كان شعوري بشكل عام عن ساعات شغلي؟"),
    ("Is it altogether bad?", "هل هو سيئ تماماً؟"),
    ("I combined the two recipes, how did it turn out?", "دمجت الوصفتين، كيف طلعت؟"),
    # The recheck of 7edff6f32: "total" and "overall" qualifying a word, in
    # a question that asks an amount.
    ("How long was the total eclipse?", "كم كانت مدة الكسوف الكلي؟"),
    ("How long did the total eclipse last?", "كم دام الكسوف الكلي؟"),
    ("How much did the total eclipse tour cost?", "كم كلفت رحلة الكسوف الكلي؟"),
    ("How much is a total station survey?", "كم سعر المسح بجهاز المحطة الشاملة؟"),
    ("How far was the hotel overall from the beach?", "كم يبعد الفندق عن الشاطئ؟"),
    ("Which is the overall best restaurant I tried, and how much was it?", "أي مطعم جربته كان الأفضل، وكم سعره؟"),
    ("How much was the combined ticket?", "كم كانت التذكرة المشتركة؟"),
)


def _contexts_unpaired(contexts: dict[tuple[str, str], tuple[str, str]],
                       not_totals: tuple[tuple[str, str], ...]) -> list[str]:
    from kazma_core.memory.question_shape import asks_how_many

    problems = [f"{cell} has no row" for cell in sorted({(w, k) for w in TOTAL_WORDS for k in AMOUNT_KINDS}
                                                        - set(contexts))]
    for (word, kind), (english, arabic) in sorted(contexts.items()):
        if word not in english.lower():
            problems.append(f"{(word, kind)}: {english!r} does not say {word!r}")
        problems += [f"{(word, kind)}: {said!r} reads as no count" for said in (english, arabic)
                     if not asks_how_many(said)]
    problems += [f"{said!r} reads as a count" for row in not_totals for said in row if asks_how_many(said)]
    return problems


def test_every_total_word_counts_in_every_kind_of_amount_in_both_languages():
    assert set(_total_words()) == set(TOTAL_WORDS), "a total word with no rows: add its cells"
    assert _contexts_unpaired(TOTAL_CONTEXTS, NOT_TOTALS) == []


#: Each kind of amount, as an English question that asks it, and its Arabic
#: twin (the twin counts by its own word, "بالمجموع").
AMOUNT_QUESTIONS = {
    "money": (("How much", "did I spend on books"), "كم صرفت على الكتب بالمجموع؟"),
    "time": (("How long", "did I train this month"), "كم ساعة تدربت هالشهر بالمجموع؟"),
    "distance": (("How far", "did I run in March"), "كم كيلو ركضت في مارس بالمجموع؟"),
}
#: Where a total word stands in the question.
POSITIONS = {
    "start": lambda w, ask, rest: f"{w.capitalize()}, {ask.lower()} {rest}?",
    "middle": lambda w, ask, rest: f"{ask} {w} {rest}?",
    "end": lambda w, ask, rest: f"{ask} {rest} {w}?",
    "after a comma": lambda w, ask, rest: f"{ask} {rest}, {w}?",
}


def _positions_unread() -> list[str]:
    """Each total word (read from the patterns), in each kind of amount, at
    each place in an English question, with its Arabic twin: both count."""
    from kazma_core.memory.question_shape import asks_how_many

    problems = []
    for word in _total_words():
        for kind, ((ask, rest), arabic) in AMOUNT_QUESTIONS.items():
            for where, said in POSITIONS.items():
                english = said(word, ask, rest)
                problems += [f"{(word, kind, where)}: {q!r} reads as no count" for q in (english, arabic)
                             if not asks_how_many(q)]
    return problems


def test_a_total_word_counts_wherever_it_stands_in_an_amount_question():
    """"How much did I spend in all this year?", "How much overall did I
    spend?": a total word counted only at the end or before a closed list
    of words, and the Arabic twins counted (the recheck of 25b85517d)."""
    assert _positions_unread() == []


def test_control_a_total_word_read_in_its_places_alone_is_found(monkeypatch):
    """25b85517d's English, planted: no word counts but in its own places."""
    import re as re_mod

    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_ASKS_AMOUNT_EN", re_mod.compile(r"(?!x)x"))
    found = _positions_unread()
    assert "('overall', 'money', 'middle'): 'How much overall did I spend on books?' reads as no count" in found


# -- the gate: "كم", read from the test's own words, at every place ----------

#: Nouns "كم" counts, each with what follows it (none ends in "ت": "كم
#: جاكيت؟" alone is read as a verb, a known limit; with a verb after it, it
#: counts: the paired rows).
AR_NOUNS = (("كتاب", "قريت"), ("حفلة", "حضرت"), ("مطعم", "جربت"), ("بالون", "اشتريت"), ("مرة", "رحت النادي"),
            ("رحلة", "سويت"), ("فيلم", "شفت"), ("ساعة", "نمت"), ("بالطو", "عندي"))
#: What "كم" asks the amount of: a measure, money, a duration.
AR_AMOUNTS = (("السعر", "الحين"), ("عمرك", ""), ("راتبي", ""), ("تكلفته", ""), ("المسافة", "للمطار"),
              ("مدة", "الرحلة"), ("الفاتورة", ""), ("إيجار", "الشقة"))
#: Verbs "كم" asks how much by.
AR_VERBS = (("صرفت", "على الهدايا"), ("دفعت", "للمطعم"), ("أصرف", "بالشهر"), ("يطلع", "علي"), ("كلفتني", "الرحلة"),
            ("دفعتها", "كاش"))
#: A rate: "بال" and a unit, money or a share.
AR_UNITS = ("بالشهر", "بالساعة", "باليوم", "بالريال", "بالدرهم", "بالدولار", "بالدينار", "بالمية", "بالمئة",
            "بالكيلو")
#: Adverbs read through to the word after them.
AR_ADVERBS = ("بالضبط", "بالتحديد", "بالتقريب", "تقريباً", "تحديداً")
#: Where the "كم" clause stands.
AR_PLACES = {
    "start": lambda clause: f"{clause}؟",
    "middle": lambda clause: f"قلي بصراحة {clause}؟",
    "end": lambda clause: f"سؤال أخير: {clause}؟",
    "second clause": lambda clause: f"كم دفعت أمس و{clause}؟",
}


def _kam_unread() -> list[str]:
    from kazma_core.memory.question_shape import asks_how_many

    rows = []
    for noun, after in AR_NOUNS:
        rows += [(f"كم {noun} {after}", True), (f"كم {AR_ADVERBS[0]} {noun} {after}", True)]
        rows += [(f"كم {adverb} {noun} {after}", True) for adverb in AR_ADVERBS[1:]]
    for word, after in AR_AMOUNTS + AR_VERBS:
        rows += [(f"كم {word} {after}".strip(), False), (f"كم {AR_ADVERBS[0]} {word} {after}".strip(), False)]
    rows += [(f"كم {unit}", False) for unit in AR_UNITS]
    rows += [(f"كم {unit} دفعت", False) for unit in AR_UNITS]
    rows += [(f"كم {adverb}", False) for adverb in AR_ADVERBS]
    problems = []
    for clause, counts in rows:
        for where, said in AR_PLACES.items():
            question = said(clause)
            if asks_how_many(question) != counts:
                problems.append(f"{where}: {question!r} reads as {'no ' if counts else ''}count")
    return problems


def test_kam_reads_each_clause_by_what_follows_it_at_every_place():
    """One reading of "كم" (the recheck of 25b85517d: three rounds of
    patterns broke readings that worked): each clause by its first word,
    adverbs read through, at the start, mid-question, at the end and as a
    second clause, from words this test owns."""
    assert _kam_unread() == []


#: Words after "كم" that ask how much, which the module's own lists do not
#: hold: a measure with the article, read by the article; a past verb, read
#: by its ending. A gate of the module's own words cannot find one missing
#: (the recheck of 7edff6f32).
AR_UNKNOWN_DEFINITE = ("العرض", "الارتفاع", "الضغط", "المساحة", "العمق", "المدى", "الحد", "الاستهلاك")
AR_UNKNOWN_VERBS = ("شربت", "أكلت", "لعبت", "كتبت", "سمعت", "رسمت")


def _unknown_words_counted() -> list[str]:
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory import question_shape as qs

    known = (qs._KAM_NOT_A_COUNT | qs._KAM_COUNTABLE_AMOUNTS | qs._KAM_HOW_LONG_VERBS | qs._KAM_AMOUNT_VERBS
             | qs._KAM_HOLDING | qs._KAM_PRICE_OF)
    problems = []
    for word in AR_UNKNOWN_DEFINITE + AR_UNKNOWN_VERBS:
        folded = fold_for_search(word)
        assert not ({folded, folded[2:]} & known), f"{word} is the module's own: the gate needs a word it lacks"
        for where, said in AR_PLACES.items():
            question = said(f"كم {word}")
            if qs.asks_how_many(question):
                problems.append(f"{where}: {question!r} reads as a count")
    return problems


def test_kam_asks_how_much_of_words_the_module_does_not_know():
    assert _unknown_words_counted() == []


@pytest.mark.parametrize("planted", ["no article rule", "no verb endings"])
def test_control_a_reading_by_vocabulary_alone_is_found(monkeypatch, planted):
    from kazma_core.memory import question_shape

    if planted == "no article rule":
        monkeypatch.setattr(question_shape, "_KAM_NOT_THE_ARTICLE", _EVERY_WORD())
    else:
        monkeypatch.setattr(question_shape, "_KAM_VERB_ENDS", ("xyz",))
    assert _unknown_words_counted()


class _EVERY_WORD(frozenset):  # noqa: N801 - a set that holds every word
    def __contains__(self, item: object) -> bool:
        return True


@pytest.mark.parametrize("planted", ["first clause only", "no money units", "no adverbs"])
def test_control_a_reading_that_loses_a_clause_a_unit_or_an_adverb_is_found(monkeypatch, planted):
    from kazma_core.memory import question_shape

    if planted == "first clause only":
        real = question_shape._kam_clauses
        monkeypatch.setattr(question_shape, "_kam_clauses", lambda folded: real(folded)[:1])
    elif planted == "no money units":
        monkeypatch.setattr(question_shape, "_KAM_RATE_UNITS",
                            question_shape._KAM_RATE_UNITS - {"ريال", "درهم", "دولار", "دينار", "ميه"})
    else:
        monkeypatch.setattr(question_shape, "_KAM_SEE_THROUGH", frozenset())
    assert _kam_unread()


def test_control_a_kind_of_amount_lost_on_one_side_is_found(monkeypatch):
    """aa691b366's bare "total", planted (money and counts alone): the time
    and distance rows of "total" read as no count in English."""
    import re as re_mod

    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_ASKS_AMOUNT_EN", re_mod.compile(r"(?!x)x"))
    monkeypatch.setattr(question_shape, "_BARE_TOTAL_EN", re_mod.compile(r"\b(?:total\b)", re_mod.IGNORECASE))
    monkeypatch.setattr(question_shape, "_AMOUNT_EN", re_mod.compile(r"\b(?:how much|how many|spen[dt]|cost)\b",
                                                                     re_mod.IGNORECASE))
    found = _contexts_unpaired(TOTAL_CONTEXTS, NOT_TOTALS)
    assert "('total', 'time'): 'How long did I practice piano total this week?' reads as no count" in found
    short = {k: v for k, v in TOTAL_CONTEXTS.items() if k != ("in all", "distance")}
    assert "('in all', 'distance') has no row" in _contexts_unpaired(short, NOT_TOTALS)


# -- the gate: what "كم" counts, read through its adverbs, and its rates ------

#: A noun after "كم", read through an adverb, counts; "بال" + a unit is a
#: rate; a noun that itself starts with "بال" counts (the recheck of
#: aa691b366: every "بال" word read as a rate).
KAM_COUNTS = ("كم بالون اشتريت للحفلة؟", "كم بالطو عندي؟")


def _kam_positive_problems() -> list[str]:
    from kazma_core.memory.question_shape import asks_how_many

    _KAM_RATE_UNITS = frozenset(unit.removeprefix("بال") for unit in AR_UNITS)
    problems = [f"{said!r} reads as no count" for said in KAM_COUNTS if not asks_how_many(said)]
    for adverb in AR_ADVERBS:
        problems += [f"{said!r} reads as no count" for said in (f"كم {adverb} كتاب قريت هالسنة؟",
                                                                 f"كم {adverb} مره رحت الجيم؟")
                     if not asks_how_many(said)]
        problems += [f"{said!r} reads as a count" for said in (f"كم {adverb} السعر؟",) if asks_how_many(said)]
    problems += [f"{said!r} reads as a count" for unit in sorted(_KAM_RATE_UNITS)
                 for said in (f"كم بال{unit}؟",) if asks_how_many(said)]
    return problems


def test_kam_counts_through_its_adverbs_and_reads_a_rate_only_of_a_unit():
    assert _kam_positive_problems() == []


def test_control_every_bal_word_read_as_a_rate_is_found(monkeypatch):
    """aa691b366's rule, planted: any word starting with "بال" was a rate."""
    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_KAM_RATE_UNITS", _EVERY_UNIT())
    found = _kam_positive_problems()
    assert "'كم بالون اشتريت للحفلة؟' reads as no count" in found


class _EVERY_UNIT(frozenset):
    """Holds every word: the planted rule's "any بال word is a rate"."""

    def __contains__(self, _word: object) -> bool:
        return True


# -- the gate: a bare verb after "كم", read by the subject after it ----------

#: Verbs with no ending and no amount verb's prefix, none on the module's
#: lists, each with the English twin of "كم <verb> <someone>" (2026-12-04:
#: each read as "how many" while its twin read "how long"). The rule reads
#: who follows the verb, so the words are the test's own, not the module's.
AR_BARE_VERBS: dict[str, str] = {
    "ركض": "How far did {who} run?", "صام": "How long did {who} fast?", "سهر": "How late did {who} stay up?",
    "درس": "How long did {who} study?", "لعب": "How long did {who} play?", "اشتغل": "How long did {who} work?",
    "انتظر": "How long did {who} wait?", "تأخر": "How late was {who}?", "تمرن": "How long did {who} train?",
    "يركض": "How far does {who} run?", "ينتظر": "How long does {who} wait?", "يشتغل": "How long does {who} work?",
}
#: Who did it, after the verb: someone by relation, a pronoun, a name.
AR_SOMEONE = {"أخوي": "my brother", "أبوي": "my father", "صديقي": "my friend", "هو": "he", "أحمد": "Ahmad"}
#: A definite subject: read so only after a verb shaped as a derived one.
AR_DEFINITE_SUBJECTS = {"الولد": "the boy", "الباص": "the bus"}
#: What "كم" still counts before a subject: a unit, a noun in "ة", a noun
#: whose subject has a verb or a holding after it, and a part of a definite
#: whole ("كم طابق الكيكة ومن وين؟" is the memory benchmark's q1004), each
#: with its English twin.
KAM_COUNTS_BEFORE_A_SUBJECT = (
    ("كم ساعة الرحلة", "How many hours is the trip?"), ("كم يوم الإجازة", "How many days is the vacation?"),
    ("كم صفحة الكتاب", "How many pages is the book?"), ("كم كتاب أبوي عنده", "How many books does my father have?"),
    ("كم سيارة أحمد عنده", "How many cars does Ahmad have?"), ("كم طابق الكيكة", "How many tiers is the cake?"),
    ("كم دور العمارة", "How many floors does the building have?"),
    ("كم سنة أبوي اشتغل هناك", "How many years did my father work there?"),
    ("كم شهر أبوي اشتغل هناك", "How many months did my father work there?"),
    ("كم شهر أخوي هناك", "How many months was my brother there?"),
    ("كم كتاب البارحة قريت", "How many books did I read yesterday?"),
    # The review of f26a7b86c: a counted noun, whose it is or who did it,
    # and a bare verb after them; a person counted; a reporting verb; the
    # verbal nouns "تفعيل" and "استفعال".
    ("كم كتاب أخوي قرأ", "How many books did my brother read?"),
    ("كم كتاب أحمد اشترى", "How many books did Ahmad buy?"),
    ("كم فلم أخوي شاف", "How many films did my brother watch?"),
    ("كم سهم أبوي اشترى", "How many shares did my father buy?"),
    ("كم مقال هو كتب", "How many articles did he write?"),
    ("كم ولد أخوك", "How many sons does your brother have?"),
    ("كم بنت أحمد", "How many daughters does Ahmad have?"),
    ("كم كتاب قال أبوي إنه قرا", "How many books did my father say he read?"),
    ("كم تقرير الفريق", "How many reports does the team have?"),
    ("كم تطبيق الجوال", "How many apps are on the phone?"),
    ("كم تمرين الولد سوى", "How many exercises did the boy do?"),
    ("كم استثمار الشركة", "How many investments does the company have?"),
)


def _bare_verbs_unread() -> list[str]:
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory import question_shape as qs

    known = (qs._KAM_NOT_A_COUNT | qs._KAM_COUNTABLE_AMOUNTS | qs._KAM_HOW_LONG_VERBS | qs._KAM_AMOUNT_VERBS
             | qs._KAM_HOLDING | qs._KAM_PRICE_OF)
    problems = []
    for verb, twin in AR_BARE_VERBS.items():
        folded = fold_for_search(verb)
        assert folded not in known and not qs._kam_is_verb(folded, ""), (
            f"{verb} is read by the module's lists or endings: the gate needs a bare verb")
        subjects = dict(AR_SOMEONE)
        if qs._verb_shaped(folded):
            subjects.update(AR_DEFINITE_SUBJECTS)
        for who, english_who in subjects.items():
            for when, english_when in AR_WHEN_AFTER_THE_SUBJECT.items():
                english = twin.format(who=english_who).replace("?", f"{english_when}?")
                if qs.asks_how_many(english):
                    problems.append(f"{english!r} reads as a count")
                for where, said in AR_PLACES.items():
                    question = said(f"كم {verb} {who}{when}")
                    if qs.asks_how_many(question):
                        problems.append(f"{where}: {question!r} reads as a count")
    return problems


#: What may follow the subject and keep the verb a verb: nothing, a time, a
#: place (anything else is the counted noun's verb: the review of f26a7b86c).
AR_WHEN_AFTER_THE_SUBJECT = {"": "", " أمس": " yesterday", " هالأسبوع": " this week", " هناك": " there"}


def _counts_before_a_subject_lost() -> list[str]:
    from kazma_core.memory.question_shape import asks_how_many

    problems = []
    for clause, english in KAM_COUNTS_BEFORE_A_SUBJECT:
        if not asks_how_many(english):
            problems.append(f"{english!r} reads as no count")
        for where, said in AR_PLACES.items():
            question = said(clause)
            if not asks_how_many(question):
                problems.append(f"{where}: {question!r} reads as no count")
    return problems


def test_a_bare_verb_with_its_subject_after_kam_asks_how_long_in_both_languages():
    """Each verb, before someone, a name or (shaped as a derived verb) a
    definite subject, at the start, mid-question, at the end and as a second
    clause, reads as no count, as its English twin does."""
    assert _bare_verbs_unread() == []
    shaped = [verb for verb in AR_BARE_VERBS if _shaped(verb)]
    assert shaped and len(shaped) < len(AR_BARE_VERBS)  # both kinds are asked


def _shaped(verb: str) -> bool:
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.question_shape import _verb_shaped

    return _verb_shaped(fold_for_search(verb))


def test_kam_still_counts_a_noun_before_a_subject_in_both_languages():
    assert _counts_before_a_subject_lost() == []


def test_control_the_subject_rule_switched_off_is_found(monkeypatch):
    """The reading before 2026-12-04, planted: a bare verb is counted."""
    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_kam_verb_by_its_subject", lambda word, rest: False)
    found = _bare_verbs_unread()
    assert "start: 'كم ركض أخوي؟' reads as a count" in found
    assert "second clause: 'كم دفعت أمس وكم انتظر الولد؟' reads as a count" in found
    assert _counts_before_a_subject_lost() == []


@pytest.mark.parametrize("planted", ["any word before the article", "no unit", "anything after the subject",
                                     "verbal nouns as verbs", "reporting verbs as people", "people counted as verbs"])
def test_control_a_subject_rule_that_eats_counts_is_found(monkeypatch, planted):
    """Each planted rule is one the review of f26a7b86c found, or one of its
    parts taken away: the kept counts find it."""
    from kazma_core.memory import clause_subject, question_shape

    if planted == "any word before the article":
        monkeypatch.setattr(question_shape, "_verb_shaped", lambda word: True)
        expected = "start: 'كم طابق الكيكة؟' reads as no count"
    elif planted == "no unit":
        monkeypatch.setattr(question_shape, "_KAM_RATE_UNITS", frozenset())
        expected = "start: 'كم شهر أخوي هناك؟' reads as no count"
    elif planted == "anything after the subject":  # f26a7b86c: only a verb by its ending
        monkeypatch.setattr(question_shape, "_a_time_or_place",
                            lambda after: not question_shape._kam_after_is_verb(after))
        expected = "start: 'كم كتاب أخوي قرأ؟' reads as no count"
    elif planted == "verbal nouns as verbs":  # f26a7b86c's shape
        monkeypatch.setattr(question_shape, "_verb_shaped", lambda word: len(word) >= 4 and (
            (len(word) == 5 and word[0] == "ا" and word[2] == "ت") or word.startswith(("است", "ان", "ت", "ي"))))
        expected = "start: 'كم تقرير الفريق؟' reads as no count"
    elif planted == "reporting verbs as people":
        monkeypatch.setattr(question_shape, "_a_time_or_place", lambda after: True)
        monkeypatch.setattr(clause_subject, "names_a_person",
                            lambda word: clause_subject._classify(word).person == clause_subject.OTHER)
        expected = "start: 'كم كتاب قال أبوي إنه قرا؟' reads as no count"
    else:
        monkeypatch.setattr(question_shape, "_is_a_person_noun", lambda word: False)
        expected = "start: 'كم ولد أخوك؟' reads as no count"
    assert expected in _counts_before_a_subject_lost()


def test_control_reporting_verbs_are_left_out_on_their_own(monkeypatch):
    """With the words after the subject ignored, the reporting-verb rule
    alone keeps "كم كتاب قال أبوي إنه قرا؟" a count."""
    from kazma_core.memory import question_shape

    monkeypatch.setattr(question_shape, "_a_time_or_place", lambda after: True)
    assert "start: 'كم كتاب قال أبوي إنه قرا؟' reads as no count" not in _counts_before_a_subject_lost()
