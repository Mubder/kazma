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

C3's rest (2026-12-03): the same forms reach the keyword index
(``search_terms(asked=)``, in the question's spelling and folded: the index
holds a memory as written), the confirm of a keyword match
(``mentions``, through those words) and the words a long memory is cut
around (``word_spans``' *forms*, the question's word counted once). The fact
lane keeps its words as asked. Gates: every ``search_terms`` call says
whether it reads a question, every turn keyword search reads it, every cut
passes the forms -- each with a planted control.
"""

from __future__ import annotations

import ast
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


# ── C3's rest: the keyword index, its confirm and the block's focus ──────
#
# The same question's forms (2026-12-03): the keyword index was asked for
# "كلبي" alone, so it held no "كلب" where "What is my dog's name?" asks
# "dog"; the LIKE fallback and the mirror confirmed by the same words; and a
# long memory was cut around the question's words as written, so its "كلب"
# was left out of the block. Each pair below shares only the affixed word.
# The behavioural tests call what the parent has too, so they fail there
# for the reason they name.

#: (question, a memory that holds only its affixed word, in its plain form).
KEYWORD = [
    ("What is my dog's name?", "We adopted a dog from the shelter."),
    ("شنو اسم كلبي؟", "تبنينا كلب من الملجأ."),
    ("ما اسم كلبي؟", "تبنينا كلب من الملجأ."),
    ("Where did I defend my thesis?", "The thesis was accepted with honours."),
    ("أين ناقشت أطروحتي؟", "قُبلت أطروحة الدكتوراه بامتياز."),  # the index holds it as written: "أطروحة"
    ("وين ناقشت اطروحتي؟", "انقبلت اطروحه الدكتوراه بامتياز."),  # typed as the fold reads it
    ("When did I go to a museum?", "We visited a museum of modern art."),
    ("متى ذهبت لمتحف؟", "زرنا متحف الفن الحديث."),
]
ARABIC_KEYWORD = [pair for pair in KEYWORD if not pair[0].isascii()]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from tests._memory_plant import open_mem

    yield from open_mem(tmp_path, monkeypatch)


def _planted(memory: str) -> None:
    from kazma_core.memory.dual_write import mirror_episode

    assert mirror_episode(session_id="s1", turn_number=1, user_text=memory, assistant_text="")


@pytest.mark.parametrize(("question", "memory"), KEYWORD)
def test_the_keyword_index_finds_the_memorys_plain_word(mem, question: str, memory: str) -> None:
    from kazma_core.memory.recall import _episode_fts

    _planted(memory)
    assert [h.content for h in _episode_fts(mem.db, question, "default", 10)] == [memory]


def _matched(mem, words: list[str]) -> int:
    from kazma_core.memory.recall import _fts_match_words

    return len(mem.db.execute("SELECT rowid FROM episodes_fts WHERE episodes_fts MATCH ?",
                              (_fts_match_words(words),)).fetchall())


@pytest.mark.parametrize(("question", "memory"), ARABIC_KEYWORD)
def test_negative_control_the_words_as_asked_alone_find_nothing(mem, question: str, memory: str) -> None:
    """Today's words (``asked=""``) against the same index: nothing."""
    from kazma_core.memory.recall import _search_words

    _planted(memory)
    assert _matched(mem, _search_words(question, asked="")) == 0
    assert _matched(mem, _search_words(question, asked=question)) == 1


@pytest.mark.parametrize(("question", "memory"), KEYWORD)
def test_the_word_fallback_confirms_the_plain_word(mem, question: str, memory: str) -> None:
    """The LIKE fallback (the index unreadable) confirms a match by the
    same words (``query_terms.mentions``)."""
    from kazma_core.memory.recall import _episode_word_fallback

    _planted(memory)
    assert [h.content for h in _episode_word_fallback(mem.db, question, "default", 10)] == [memory]


@pytest.mark.parametrize(("question", "memory"), KEYWORD)
def test_the_mirror_is_handed_the_plain_word(monkeypatch, question: str, memory: str) -> None:
    """The Postgres mirror reads the words recall hands it (``search_terms``,
    cut at eight) and confirms by them, as ``state_backend`` does."""
    from types import SimpleNamespace

    from kazma_core.memory import recall, state_backend
    from kazma_core.memory.query_terms import mentions, search_terms

    handed: list[str] = []
    monkeypatch.setattr(state_backend, "search_state_episodes", lambda words, **_k: handed.append(words) or [])
    monkeypatch.setattr(state_backend, "state_episodes_between", lambda *_a, **_k: [])
    token = recall._ASK.set(SimpleNamespace(period=True, start=0.0, end=1.0, words=frozenset()))
    try:
        recall._primary_period_rows(question, "default", 5)
    finally:
        recall._ASK.reset(token)
    [words] = handed
    assert mentions(memory, search_terms(words)[:8]), words


@pytest.mark.parametrize("question", [q for q, _m in KEYWORD + MET] + [
    "في أي جامعة قدمت أطروحتي ومتى ناقشت رسالتي مع مشرفي ولجنتي؟"])
def test_the_forms_follow_every_word_and_take_no_words_place(question: str) -> None:
    """A reader that keeps the first few words (the mirror keeps eight)
    keeps the words it kept before: the forms come after them all."""
    from kazma_core.memory.query_terms import search_terms

    words = search_terms(question)
    assert search_terms(question, asked=question)[:len(words)] == words


def test_a_fact_keeps_the_words_as_asked() -> None:
    """The fact lane's words stay as asked: a fact's "my" is read by its own
    tables (``fact_names``), measured with ``coverage``'s fact lane."""
    from kazma_core.memory.recall import _belief_search_words

    assert "كلب" not in _belief_search_words("شنو اسم كلبي؟")


def test_a_time_words_forms_are_the_time_too() -> None:
    """A word the time reading took is left out with its forms."""
    from types import SimpleNamespace

    from kazma_core.memory import recall

    question = "شنو صار في صباحي؟"
    token = recall._ASK.set(SimpleNamespace(words=frozenset({"صباحي"})))
    try:
        taken = recall._fts_match_query(question)
    finally:
        recall._ASK.reset(token)
    assert "صباح" not in taken, taken
    assert '"صباح"*' in recall._fts_match_query(question)  # no time read: the word and its forms


def test_a_members_name_is_searched_as_itself() -> None:
    from kazma_core.memory import recall

    assert '"طيفه"*' in recall._fts_match_query("وين لطيفة؟")  # a stranger's: the rule alone
    token = recall._QUERY_MEMO.set({"names": frozenset({"لطيفة"})})
    try:
        assert "طيف" not in recall._fts_match_query("وين لطيفة؟").replace("لطيف", "")
    finally:
        recall._QUERY_MEMO.reset(token)


OPEN_EN, OPEN_AR = "Notes from the vet visit.", "ملاحظات من زيارة الطبيب."
FILL_EN = " The weather was hot all summer and we stayed inside most days." * 40
FILL_AR = " كان الجو حارا طوال الصيف وبقينا في البيت اغلب الايام." * 40


def _block_line(question: str, text: str) -> str:
    """The block's line of *text*, recall's best memory, at its room by rank
    (``limits.RECALL_LEAD_SHOW``), cut around the question's words as recall
    reads them (``_keep_sides``)."""
    from kazma_core.memory.recall import RecallHit, RecallResult, _keep_sides, _room_by_rank

    result = RecallResult(beliefs=[], episodes=[])
    _keep_sides(result, question, conn=None, tenant_id="default")  # no line to read: the words alone
    result.episodes = [RecallHit(id="e1", content=text[:200], score=1.0,
                                 metadata={"sides": (text, "", ""), "beyond": (0, 0, 0)})]
    lines, _exact = _room_by_rank(result, lambda shown, exact: ([len(shown)], True))
    return lines["e1"][0]


@pytest.mark.parametrize(("question", "opening", "fill", "words"), [
    ("What is my dog's name?", OPEN_EN, FILL_EN, "We have a small white dog"),
    ("شنو اسم كلبي؟", OPEN_AR, FILL_AR, "عندنا كلب أبيض صغير"),
    ("ما اسم كلبي؟", OPEN_AR, FILL_AR, "لدينا كلب أبيض صغير"),
    ("When did I go to a museum?", OPEN_EN, FILL_EN, "We saw a museum of modern art"),
    ("متى ذهبت لمتحف؟", OPEN_AR, FILL_AR, "زرنا متحف الفن الحديث"),
])
def test_a_long_memory_is_cut_around_the_plain_word(question: str, opening: str, fill: str, words: str) -> None:
    from kazma_core.memory.episode_text import display_at
    from kazma_core.memory.query_terms import content_terms

    text = opening + fill + " " + words + "." + fill
    assert words in _block_line(question, text)
    if not question.isascii():  # control: the question's words as written -- the memory's start
        assert words not in display_at(text, "", "", 1500, frozenset(content_terms(question)))[0]


@pytest.mark.parametrize(("question", "opening", "fill", "far", "near"), [
    ("What breed is my dog?", OPEN_EN, FILL_EN, "My dog sleeps a lot and the dog snores", "A dog of a rare breed"),
    ("شنو سلالة كلبي؟", OPEN_AR, FILL_AR, "كلبي ينام كثير والكلب يشخر", "كلب من سلالة نادرة"),
])
def test_a_question_word_counts_once_whichever_form(question, opening, fill, far, near) -> None:
    """The stretch holding two of the question's words wins over one holding
    one word twice, in two of its forms (``word_spans``' *forms*)."""
    from kazma_core.memory.episode_text import display_at
    from kazma_core.memory.recall import RecallResult, _keep_sides

    text = opening + fill + " " + far + "." + fill + " " + near + "." + fill
    shown = _block_line(question, text)
    assert near in shown and far not in shown
    if not question.isascii():  # control: each form counted as a word of its own -- a tie, the first
        result = RecallResult(beliefs=[], episodes=[])
        _keep_sides(result, question, conn=None, tenant_id="default")
        assert far in display_at(text, "", "", 1500, result.focus_terms)[0]


def test_the_focus_reads_the_spaces_names() -> None:
    from kazma_core.memory.recall import RecallResult, _keep_sides

    result = RecallResult(beliefs=[], episodes=[])
    _keep_sides(result, "وين لطيفة؟", conn=None, tenant_id="default", names=frozenset({"لطيفة"}))
    assert result.focus_forms == ()
    _keep_sides(result, "وين لطيفة؟", conn=None, tenant_id="default")
    assert result.focus_forms == (("طيفه", "لطيفه"),)  # a stranger's: the rule alone


def test_recall_hands_the_focus_the_spaces_names() -> None:
    source = (ROOT / "kazma-core/kazma_core/memory/recall.py").read_text(encoding="utf-8")
    assert '_keep_sides(result, query, conn=conn, tenant_id=tenant_id, names=memo["names"])' in source


# ── the class gate: every reader of a question's keyword words ───────────

#: A file whose ``search_terms`` calls pass ``asked=""``, and why.
DECLARED_SEARCH: dict[str, str] = {
    "kazma-core/kazma_core/memory/state_backend.py":
        "the mirror's keyword search reads the words recall chose (recall._search_words): a question's forms are "
        "among them already",
    "kazma-core/kazma_core/memory/transcript_recall.py":
        "past chats, not memory: one content word's spellings at a time; no locked set measures the past-chat "
        "fallback, so C3 left it as it was (docs/plans/MEMORY_RECALL_FIXES_PLAN.md C3)",
    "kazma-ui/kazma_ui/routes_direct/memory.py":
        "the memory panel's search box: an operator's words, each one required, found as typed -- not a question",
}


def _unasked_search(source: str) -> list[tuple[int, str]]:
    return calls_without(source, _MODULE, "search_terms", "asked")


def test_every_search_terms_call_says_whether_it_reads_a_question() -> None:
    found: dict[str, list[tuple[int, str]]] = {}
    blank: set[str] = set()
    seen = 0
    for path in product_sources():
        source = path.read_text(encoding="utf-8")
        if "search_terms" not in source or path.name == "query_terms.py":
            continue
        rel = path.relative_to(ROOT).as_posix()
        seen += source.count("search_terms(")
        lines = _unasked_search(source)
        blank |= {rel for _line, why in lines if why == "blank"}
        wrong = [(line, why) for line, why in lines if why == "missing" or rel not in DECLARED_SEARCH]
        if wrong:
            found[rel] = wrong
    assert seen >= 5, "the gate reads no call of search_terms: is the source where it looks?"
    assert not found, f"search_terms called with no asked=, or asked='' undeclared: {found}"
    assert set(DECLARED_SEARCH) == blank, "declared, and no asked='' there any more"


def test_negative_control_the_search_gate_sees_a_call_that_does_not_say() -> None:
    planted = ("from kazma_core.memory.query_terms import search_terms\n"
               "a = search_terms(query)\n"
               "b = search_terms(query, asked='')\n"
               "c = search_terms(query, asked=query)\n")
    assert _unasked_search(planted) == [(2, "missing"), (3, "blank")]


#: Where recall may ask for a fact's words as asked: the fact lane.
_FACT_LANE_FUNCTIONS = frozenset({"_belief_search_words"})
_FACT_LANE_CALLS = frozenset({"search_state_beliefs"})


def _turn_words_as_asked(source: str) -> list[int]:
    """Lines of *source* (recall) that call ``_search_words`` without the
    question as written -- no ``asked=``, or ``asked=""`` -- outside the
    fact lane (a function of :data:`_FACT_LANE_FUNCTIONS`, or inside a call
    of :data:`_FACT_LANE_CALLS`)."""
    tree = ast.parse(source)
    facts: set[int] = set()
    for node in ast.walk(tree):
        fact_fn = isinstance(node, ast.FunctionDef) and node.name in _FACT_LANE_FUNCTIONS
        fact_call = isinstance(node, ast.Call) and getattr(node.func, "id", "") in _FACT_LANE_CALLS
        if fact_fn or fact_call:
            facts |= {id(inner) for inner in ast.walk(node)}
    bad = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_search_words"):
            continue
        asked = next((k.value for k in node.keywords if k.arg == "asked"), None)
        blank = asked is None or (isinstance(asked, ast.Constant) and asked.value == "")
        if blank and id(node) not in facts:
            bad.append(node.lineno)
    return bad


def test_every_turn_keyword_search_reads_the_question_as_written() -> None:
    source = (ROOT / "kazma-core/kazma_core/memory/recall.py").read_text(encoding="utf-8")
    assert source.count("_search_words(") >= 7
    assert _turn_words_as_asked(source) == []


def test_negative_control_the_turn_gate_sees_words_as_asked() -> None:
    planted = ("def _episode_fts(q):\n    return _search_words(q, asked='')\n"
               "def _belief_search_words(q):\n    return _search_words(q, asked='')\n"
               "def _merge(q):\n    a = search_state_beliefs(' '.join(_search_words(q, asked='')))\n"
               "    b = search_state_episodes(' '.join(_search_words(q)))\n"
               "    c = search_state_episodes(' '.join(_search_words(q, asked=q)))\n")
    assert _turn_words_as_asked(planted) == [2, 7]


_FOCUS_MODULE = "kazma_core.memory.episode_text"


def _unfocused(source: str) -> list[tuple[int, str]]:
    return [*calls_without(source, _FOCUS_MODULE, "display_at", "forms"),
            *calls_without(source, _FOCUS_MODULE, "focused", "forms")]


def test_every_cut_around_the_question_reads_its_forms() -> None:
    """Every product call of the block's cut passes the question's forms."""
    found = {}
    seen = 0
    for path in product_sources():
        source = path.read_text(encoding="utf-8")
        if "episode_text" not in source or path.name == "episode_text.py":
            continue
        seen += source.count("display_at(") + source.count("focused(")
        lines = _unfocused(source)
        if lines:
            found[path.relative_to(ROOT).as_posix()] = lines
    assert seen >= 1, "the gate reads no cut: is the source where it looks?"
    assert not found, f"the block's cut without the question's forms (forms=): {found}"


def test_negative_control_the_focus_gate_sees_a_cut_without_the_forms() -> None:
    planted = ("from kazma_core.memory.episode_text import display_at, focused\n"
               "a = display_at(u, a, s, room, terms)\n"
               "b = focused(text, 40, terms, forms=forms)\n")
    assert _unfocused(planted) == [(2, "missing")]
