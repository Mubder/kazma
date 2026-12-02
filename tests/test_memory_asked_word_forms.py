"""A question's Arabic word meets the memory's plain word (C3 of the recall
fixes plan, 2026-12-02).

Recall weighs a memory by its meaning and by how many of the question's
content words it holds (``query_terms.coverage``). The words were compared as
they were written, so "ما هي سلالة كلبي؟" ("What breed is my dog?") held half
its words in a memory that says "كلب", where the English question holds them
all: English writes "my" and "to" as words of their own, Arabic onto the
word ("كلبي", "لمتحف"). And a Modern Standard Arabic question counted its
function words (يمكنك, قمت, بما, لدي) as content words, so it had more words
to hold than its English twin.

The fix: the stopwords hold MSA's function words, and ``coverage`` reads the
question as it was written (``asked=``): a question's word without the
one-letter preposition or the "my" ending it was asked with also meets the
memory's word -- "my" read by ``word_search``'s rule, so a name ("سامي") and
a word whose ending is its own keep their last letter. One way only: read
the other way too, a memory's "سيارتي" (its speaker's car) met "شنو سيارة
عمر؟" in a shared space, and precision fell on the locked sets (measured).

The preposition is "ل" alone, by ``query_terms.without_prefix``'s one rule
(the stage 2 reviews): "ب" made other words ("بنبات", we will stay the night,
read as "نبات", a plant), and "ل" before three letters did too ("لطيف",
kind, read as "طيف", a spectre); four letters are counted on the word
without its "my" ("لحافي", my quilt, is never "حافي", barefoot), and a name
of the space is only itself. Measured 2026-12-02: "ل" earns one MSA question
of the parallel set ("لمتحف"), which the rule keeps; the locked sets read the
same without it.

The class: every product call of ``coverage`` passes the question as written
(read from the git-listed source), or passes ``asked=""`` in a file declared
below with its measured reason -- the fact lane, whose "my" is read by its
own tables (``fact_names.asked_as_mine``): with the question's forms too, a
fact in another sense was shown more often. The planted calls are its control.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from kazma_core.memory.query_terms import _asked_forms, content_terms, coverage

from tests._keyword_gate import calls_without, product_sources

ROOT = Path(__file__).resolve().parents[1]
_MODULE = "kazma_core.memory.query_terms"

#: (question, a memory that holds every word of it in its plain form).
MET = [
    ("What breed is my dog?", "Our dog is a golden retriever breed."),
    ("شنو سلالة كلبي؟", "عندنا كلب من سلالة جولدن."),
    ("ما هي سلالة كلبي؟", "عندنا كلب من سلالة جولدن."),
    ("How many times did I go to a museum?", "I went to a museum two times."),
    ("كم مرة رحت لمتحف؟", "رحت مرة إلى متحف الفن."),
    ("كم مرة ذهبت لمتحف؟", "ذهبت مرة إلى متحف الفن."),
    ("Which university did I present my thesis at?", "I will present the thesis at Kuwait University."),
    ("في أي جامعة قدمت أطروحتي؟", "قدمت الأطروحة في جامعة الكويت."),
]


@pytest.mark.parametrize(("question", "memory"), MET)
def test_an_affixed_question_word_meets_the_memorys_plain_word(question: str, memory: str) -> None:
    assert coverage(content_terms(question), memory, asked=question) == 1.0


@pytest.mark.parametrize(("question", "memory"), [pair for pair in MET if not pair[0].isascii()])
def test_negative_control_without_the_question_as_written_the_word_is_unmet(question: str, memory: str) -> None:
    """Today's terms compared as they are (the old reading): the Arabic
    question holds less of the memory than its English twin."""
    assert coverage(content_terms(question), memory) < 1.0


def test_a_memorys_my_is_its_speakers_not_the_askers() -> None:
    question = "شنو سيارة عمر؟"
    assert coverage(["سياره"], "سيارتي حمراء", asked=question) == 0.0
    assert coverage(["سياره"], "سيارة عمر حمراء", asked=question) == 1.0


@pytest.mark.parametrize(("question", "word", "not_a_form"), [
    ("وين سامي؟", "سامي", "سام"),  # a name keeps its last letter
    ("هذا شي عادي؟", "عادي", "عاد"),  # a word whose ending is its own
    ("كم مرة رحت المستشفى؟", "مستشفي", "مستشف"),  # written with alef maqsura: no "my"
    ("شنو ذكرى زواجنا؟", "ذكري", "ذكر"),
])
def test_a_word_whose_last_letter_is_its_own_keeps_it(question: str, word: str, not_a_form: str) -> None:
    assert word in content_terms(question)
    assert not_a_form not in _asked_forms(question).get(word, frozenset())


def test_a_word_with_both_a_preposition_and_my() -> None:
    assert {"متحف", "متحفي", "لمتحف"} <= _asked_forms("لمتحفي")["لمتحفي"]


@pytest.mark.parametrize(("question", "word", "not_a_form", "memory"), [
    # Gulf Arabic's future: "we will stay the night", never a plant (the
    # stage 2 second review's M2, from the replay's henna night).
    ("وين بنبات ليلة العرس؟", "بنبات", "نبات", "زرعت نبات الصبار في الحديقة."),
    ("بتسافر بكرة؟", "بكره", "كره", "عندي كره للسفر الطويل."),  # tomorrow, not hatred
    ("شنو نوع بشرتي؟", "بشرتي", "شره", "الشره في الأكل عادة سيئة."),  # my skin, not greed
])
def test_a_word_that_begins_with_b_is_its_own(question, word, not_a_form, memory):
    assert word in content_terms(question)
    assert not_a_form not in _asked_forms(question).get(word, frozenset())
    assert coverage([word], memory, asked=question) == 0.0


def test_negative_control_b_read_as_a_preposition_makes_other_words(monkeypatch):
    """The rule of d39047adb: ب taken off like ل."""
    from kazma_core.memory import query_terms

    monkeypatch.setattr(query_terms, "_ASKED_PREPOSITIONS", frozenset("بل"))
    query_terms._asked_forms.cache_clear()
    try:
        assert "نبات" in query_terms._asked_forms("وين بنبات ليلة العرس؟")["بنبات"]
        assert query_terms.coverage(["بنبات"], "زرعت نبات الصبار في الحديقة.", asked="وين بنبات ليلة العرس؟") == 1.0
    finally:
        query_terms._asked_forms.cache_clear()


#: (question, its word, what the word is not, a memory that holds only that):
#: "ل" leaves four letters or more, counted on the word without its "my"
#: (the stage 2 third review's M2).
NOT_TO = [
    ("وين اجتماع اللجنة؟", "لجنه", "جنه", "في الجنه نعيم."),  # the committee, not paradise
    ("كم لقمة أكلت؟", "لقمه", "قمه", "شفت قمه الجبل."),  # a bite, not a summit
    ("هو لطيف؟", "لطيف", "طيف", "شفت طيف في الليل."),  # kind, not a spectre
    ("وين لحافي؟", "لحافي", "حافي", "مشيت حافي على الرمل."),  # my quilt, not barefoot
    ("وين لبنى؟", "لبني", "بني", "البيت بني من الطين."),  # a name, not "built"
]


@pytest.mark.parametrize(("question", "word", "not_a_form", "memory"), NOT_TO)
def test_a_preposition_leaves_four_letters(question, word, not_a_form, memory):
    assert word in content_terms(question)
    assert not_a_form not in _asked_forms(question).get(word, frozenset())
    assert coverage([word], memory, asked=question) == 0.0


def test_negative_control_three_letters_left_make_other_words(monkeypatch):
    """The rule of 4f6886997: "ل" before three letters, counted on the word
    as written."""
    from kazma_core.memory import query_terms

    monkeypatch.setattr(query_terms, "PREFIX_LEAVES", 3, raising=False)  # the parent's rule already
    query_terms._asked_forms.cache_clear()
    try:
        made = [(q, w) for q, w, other, memory in NOT_TO if other in query_terms._asked_forms(q).get(w, ())]
        assert len(made) >= 4, made
        assert query_terms.coverage(["لطيف"], "شفت طيف في الليل.", asked="هو لطيف؟") == 1.0
    finally:
        query_terms._asked_forms.cache_clear()


def test_a_members_name_is_only_itself():
    """"لطيفة" leaves four letters after "ل": it is a name in the space, and no
    preposition comes off it (the third review's M2)."""
    names = frozenset({"Latifa", "لطيفة"})  # as written: speakers.Room.all_names
    assert _asked_forms("وين لطيفة؟") == {"لطيفه": frozenset({"طيفه"})}  # a stranger's: the rule alone
    assert _asked_forms("وين لطيفة؟", names) == {}
    assert coverage(["لطيفه"], "طيفه بعيد", asked="وين لطيفة؟") == 1.0
    assert coverage(["لطيفه"], "طيفه بعيد", asked="وين لطيفة؟", names=names) == 0.0


def test_recall_reads_the_spaces_names_for_the_question(monkeypatch):
    """recall() hands the space's people's names to every question-side
    reading of its words (``recall._asked_names``)."""
    from kazma_core.memory import recall, speakers

    class Read(Exception):
        """Stops the recall once its names are read."""

    room = speakers.Room(space="s", shared=True,
                         members={"m1": speakers.Member(account="m1", name="Latifa", called=("لطيفة",))})
    monkeypatch.setattr(speakers, "room", lambda tenant_id: room)
    seen: list[frozenset[str]] = []

    def captured(query, **kwargs):
        seen.append(getattr(recall, "_asked_names", frozenset)())  # none before the fourth review
        raise Read

    monkeypatch.setattr(recall, "_recall", captured)
    with pytest.raises(Read):
        recall.recall("وين لطيفة؟", tenant_id="s", asker="m1")
    assert seen == [frozenset({"Latifa", "لطيفة"})]
    assert recall._asked_names() == frozenset()


@pytest.mark.parametrize(("english", "msa"), [
    ("Can you remind me what you suggested?", "هل يمكنك أن تذكرني بما اقترحته؟"),
    ("How many tanks do I have?", "كم حوض لدي؟"),
    ("Was I at the museum?", "هل كنت في المتحف؟"),
])
def test_msa_function_words_are_not_content_words(english: str, msa: str) -> None:
    assert len(content_terms(msa)) == len(content_terms(english))


# ── the class gate ───────────────────────────────────────────────────────

#: A file whose calls may pass ``asked=""`` (the words as written), and why.
DECLARED: dict[str, str] = {
    "kazma-core/kazma_core/memory/recall.py":
        "a fact's words (_rank_by_evidence for kind 'belief', the mirror's fact top-up): a fact's 'my' is read by "
        "fact_names.asked_as_mine; with the question's forms as well, the fact kinds' told set showed a fact in "
        "another sense more often (Gulf 18 -> 19 of 70, 41 -> 42), measured 2026-12-02",
}


def _unasked(source: str) -> list[tuple[int, str]]:
    """Where *source* calls ``query_terms.coverage`` with no ``asked=`` (or
    hands it on): ``(line, "missing")``; with ``asked=""``: ``(line,
    "blank")`` -- read by the shared reader (``tests/_keyword_gate.py``)."""
    return calls_without(source, _MODULE, "coverage", "asked")


def _calls(source: str) -> int:
    return source.count("coverage(")


def test_every_coverage_call_passes_the_question_as_written() -> None:
    found: dict[str, list[tuple[int, str]]] = {}
    blank: set[str] = set()
    seen = 0
    for path in product_sources():
        source = path.read_text(encoding="utf-8")
        if "coverage" not in source or path.name == "query_terms.py":
            continue
        rel = path.relative_to(ROOT).as_posix()
        seen += _calls(source)
        lines = _unasked(source)
        blank |= {rel for _line, why in lines if why == "blank"}
        wrong = [(line, why) for line, why in lines if why == "missing" or rel not in DECLARED]
        if wrong:
            found[rel] = wrong
    assert seen >= 5, "the gate reads no call of coverage: is the source where it looks?"
    assert not found, f"coverage called without the question as written (asked=), or asked='' undeclared: {found}"
    assert set(DECLARED) == blank, "declared, and no asked='' there any more"


#: The files that know the space's people: every call of theirs that reads
#: the question as written passes its names too (the third review's M2).
KNOWS_THE_PEOPLE = ("kazma-core/kazma_core/memory/recall.py",)


def _unnamed(source: str) -> list[int]:
    """Lines of *source* that call ``coverage`` with the question as written
    (``asked=`` and not blank) and no ``names=``."""
    blank = {line for line, why in calls_without(source, _MODULE, "coverage", "asked")}
    return sorted({line for line, _why in calls_without(source, _MODULE, "coverage", "names")} - blank)


def test_every_question_read_in_a_space_passes_its_names() -> None:
    found = {rel: _unnamed((ROOT / rel).read_text(encoding="utf-8")) for rel in KNOWS_THE_PEOPLE}
    assert all("coverage(" in (ROOT / rel).read_text(encoding="utf-8") for rel in KNOWS_THE_PEOPLE)
    assert not any(found.values()), f"a question's words read with no names (names=): {found}"


def test_negative_control_the_names_gate_sees_a_question_without_names() -> None:
    planted = ("from kazma_core.memory.query_terms import coverage\n"
               "a = coverage(terms, text, asked=query)\n"
               "b = coverage(terms, text, asked='')\n"
               "c = coverage(terms, text, asked=query, names=people)\n")
    assert _unnamed(planted) == [2]


@pytest.mark.parametrize("planted", [
    "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, cand.text, digits=True)\n",
    "from kazma_core.memory.query_terms import content_terms, coverage as share\nok = share(terms, body) >= 0.5\n",
    "from kazma_core.memory import query_terms\nx = query_terms.coverage(terms, text)\n",
    "from kazma_core.memory import query_terms as qt\nx = qt.coverage(terms, text)\n",
    "import kazma_core.memory.query_terms as qt\nx = qt.coverage(terms, text)\n",
    "import kazma_core.memory.query_terms\nx = kazma_core.memory.query_terms.coverage(terms, text)\n",
    "from kazma_core.memory.query_terms import coverage\nfrom functools import partial\nf = partial(coverage, terms)\n",
    "from kazma_core.memory.query_terms import coverage\nSCORERS = {'words': coverage}\n",
    "def f(terms, text):\n    from kazma_core.memory.query_terms import coverage\n"
    "    return coverage(terms, text, digits=True, **{})\n",
])
def test_negative_control_the_gate_sees_a_call_without_the_question(planted: str) -> None:
    assert "missing" in {why for _line, why in _unasked(planted)}


def test_negative_control_the_gate_sees_a_call_that_passes_no_question() -> None:
    planted = "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, text, asked='')\n"
    assert _unasked(planted) == [(2, "blank")]


@pytest.mark.parametrize("planted", [
    "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, cand.text, digits=True, asked=query)\n",
    "from kazma_core.memory import query_terms\nx = query_terms.coverage(terms, text, asked=topic)\n",
    "def coverage(a, b):\n    return 0.0\nx = coverage(1, 2)\n",  # another module's own coverage
    # knowledge_index's shape: imported in one function, a local value of
    # the same name in another.
    "def judge(terms, text, query):\n    from kazma_core.memory.query_terms import coverage\n"
    "    return coverage(terms, text, asked=query)\n"
    "def metrics(report):\n    coverage = report.get('coverage') or {}\n    return sorted(coverage.items())\n",
])
def test_a_call_with_the_question_passes_the_gate(planted: str) -> None:
    assert not _unasked(planted)
