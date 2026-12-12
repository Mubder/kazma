""""كل مرة" asks for every memory, as "every time" does (2026-12, the miss
recall's step 5 left).

Step 5 kept "every time", "each time", "every one", "everything" and "all
your / his / her / their / these" as requests for every memory in English,
and the Arabic reader knew "كل" only before a word with the article ("كل
الكتب"), one starting with "ا", or one ending in "my" / "our" ("كل خططي",
"كل رحلاتنا"). So "شنو طلبت كل مرة؟" got five lines where "What did I order
every time?" got the list; "كل وحدة"، "كل شي"، "كل توصياتك"، "كل كتبه"، "كل
هذي الكتب"، "القوايم" and "وكل مرة" (behind "and") were no list either.

- ``question_shape._ALL_AR`` reads "كل مرة"، "كل واحد / وحدة"، "كل شي / شيء"
  (never "قبل كل شي": "first of all"), "كل" before "these" and before a word
  ending in any "whose" ("ك"، "كم"، "ها"، "هم" beside "ي" and "نا"; "his"
  on a sound plural, "رحلاته": a bare "ه" is also the feminine ending), and
  "قوائم"؛ "كل" and the list words behind "و" / "ف" and the article by the
  one prefix reader (``query_terms.closed_words_apart``). "بكل صراحة"
  (frankly) and "لكل جالون" (per gallon) stay apart.
- A frequency after "كل" (يوم، أسبوع، صبح ...) is still no list.

Class gate: every word of the English list reader (``_ALL_EN``, read from its
pattern, the frequencies aside) is in a row of the twin table, and every row
reads as a list in English, Gulf and MSA. The reader as it was is the
negative control, and a word planted in the English pattern is found.
"""

from __future__ import annotations

import re

import pytest
from kazma_core.memory import question_shape
from kazma_core.memory.question_shape import asks_for_all

#: The English list words each row stands for, and (English, Gulf, MSA).
TWINS: list[tuple[frozenset[str], tuple[str, str, str]]] = [
    (frozenset({"how", "many"}), ("How many times did I go to the gym?", "كم مرة رحت النادي؟",
                                   "كم مرة ذهبت إلى النادي؟")),
    (frozenset({"list"}), ("List the plans I made.", "عطني قائمة الخطط اللي سويتها.", "اذكر لي الخطط التي وضعتها.")),
    (frozenset({"lists"}), ("What lists did I make for the trip?", "شنو القوائم اللي سويتها للسفرة؟",
                            "ما القوائم التي أعددتها للرحلة؟")),
    (frozenset({"all", "the"}), ("List all the books I read.", "عطني كل الكتب اللي قريتها.",
                                 "اذكر لي كل الكتب التي قرأتها.")),
    (frozenset({"all", "my", "of"}), ("Give me all of my plans.", "عطني كل خططي.", "أعطني كل خططي.")),
    (frozenset({"all", "your"}), ("What are all your recommendations for me?", "شنو كل توصياتك لي؟",
                                  "ما كل توصياتك لي؟")),
    (frozenset({"all", "our"}), ("What were all our trips?", "شنو كل رحلاتنا؟", "ما كل رحلاتنا؟")),
    (frozenset({"all", "his"}), ("Where did all his trips go?", "وين راحت كل رحلاته؟", "أين ذهبت كل رحلاته؟")),
    (frozenset({"all", "her"}), ("Where did all her books go?", "وين راحت كل كتبها؟", "أين ذهبت كل كتبها؟")),
    (frozenset({"all", "their"}), ("Where did all their books go?", "وين راحت كل كتبهم؟", "أين ذهبت كل كتبهم؟")),
    (frozenset({"all", "these"}), ("Where did I buy all these books?", "من وين شريت كل هذي الكتب؟",
                                   "من أين اشتريت كل هذه الكتب؟")),
    (frozenset({"all", "those"}), ("Who gave me all those books?", "منو عطاني كل هذيك الكتب؟",
                                   "من أعطاني كل تلك الكتب؟")),
    (frozenset({"every", "time"}), ("What did I order every time?", "شنو طلبت كل مرة؟", "ماذا طلبت في كل مرة؟")),
    (frozenset({"each", "time"}), ("Where did we eat each time?", "وين أكلنا كل مرة؟", "أين أكلنا في كل مرة؟")),
    (frozenset({"every", "single"}), ("What did I eat every single time?", "شنو أكلت كل مرة؟",
                                      "ماذا أكلت في كل مرة؟")),
    (frozenset({"every", "one"}), ("Tell me about every one of my trips.", "قولي عن كل وحدة من رحلاتي.",
                                   "أخبرني عن كل واحدة من رحلاتي.")),
    (frozenset({"each", "one"}), ("How did each one go?", "شلون كانت كل وحدة؟", "كيف كانت كل واحدة؟")),
    (frozenset({"each", "of"}), ("Where did I put each of the gifts?", "وين حطيت كل وحدة من الهدايا؟",
                                 "أين وضعت كل واحدة من الهدايا؟")),
    (frozenset({"everything"}), ("What is everything I told you about Maya?", "شنو كل شي قلته لك عن مايا؟",
                                 "ما كل شيء أخبرتك به عن مايا؟")),
    (frozenset({"all", "of", "them"}), ("Name all of them.", "سمهم كلهم.", "اذكرهم كلهم.")),
    (frozenset({"all", "the", "times"}), ("What happened all the times I went?", "شنو صار كل المرات اللي رحت؟",
                                          "ماذا حدث في كل المرات التي ذهبت فيها؟")),
    # Behind "and": English writes it apart.
    (frozenset({"every", "time"}), ("And every time, what did I order?", "وكل مرة شنو طلبت؟",
                                    "وفي كل مرة ماذا طلبت؟")),
    (frozenset({"list"}), ("And give me the list.", "وعطني القائمة.", "وأعطني القائمة.")),
]
#: (English, Gulf, MSA): none asks for every memory.
NOT_A_LIST = [
    ("First of all, what car do I drive?", "قبل كل شي، شنو سيارتي؟", "قبل كل شيء، ما سيارتي؟"),
    ("Anyway, where do I work?", "على كل حال، وين أشتغل؟", "على كل حال، أين أعمل؟"),
    ("Honestly, where do I work?", "بكل صراحة، وين أشتغل؟", "بكل صراحة، أين أعمل؟"),
    ("What do I drink every morning?", "شنو أشرب كل صبح؟", "ماذا أشرب كل صباح؟"),
    ("What do I do every week?", "شنو أسوي كل أسبوع؟", "ماذا أفعل كل أسبوع؟"),
    ("How much do I pay per month?", "كم أدفع لكل شهر؟", "كم أدفع لكل شهر؟"),
]


@pytest.mark.parametrize("row", TWINS, ids=lambda r: r[1][0][:30])
def test_every_twin_asks_for_every_memory_in_every_way(row):
    assert [asks_for_all(q) for q in row[1]] == [True, True, True]


@pytest.mark.parametrize("twins", NOT_A_LIST, ids=lambda t: t[0][:28])
def test_no_list_reads_so_in_any_way(twins):
    assert [asks_for_all(q) for q in twins] == [False, False, False]


def _list_words(pattern: str, span: str) -> set[str]:
    """The words of the English list reader's *pattern*, its frequencies
    (*span*, the words it is no list before) and escapes aside."""
    def words(text: str) -> set[str]:
        return set(re.findall(r"[a-z]{2,}", re.sub(r"\\[a-zA-Z]", " ", text)))

    return words(pattern) - words(span)


def test_every_english_list_word_has_its_arabic_twin():
    words = _list_words(question_shape._ALL_EN.pattern, question_shape._EVERY_SPAN_EN)
    covered = set().union(*(stands for stands, _ in TWINS))
    assert words - covered == set(), "an English list word with no twin row"


def test_negative_control_a_new_english_list_word_is_found():
    planted = question_shape._ALL_EN.pattern.replace("everything|", "everything|whenever|")
    covered = set().union(*(stands for stands, _ in TWINS))
    assert _list_words(planted, question_shape._EVERY_SPAN_EN) - covered == {"whenever"}


def test_negative_control_the_reader_as_it_was_misses_the_twins(monkeypatch):
    """Step 5's Arabic reader, and "كل" read with "كم" alone behind its prefixes."""
    old = re.compile(
        r"(?:^|\s)(?:كم مره|كل\s+(?!" + question_shape._EVERY_SPAN_AR + r")(?:ال|ا)\S+|كل\s+(?!"
        + question_shape._EVERY_SPAN_AR + r")\S{3,30}(?:ي|نا)|كلها|كلهم|جميع|اذكر لي|اذكرلي|عدد|قايمه|لسته|ليست|ليسته)"
        r"(?=\s|$|[؟?.,،!])")
    monkeypatch.setattr(question_shape, "_ALL_AR", old)
    monkeypatch.setattr(question_shape, "_ALL_CLOSED_AR", ("كم",))
    missed = [row[1][1] for row in TWINS if not asks_for_all(row[1][1])]
    assert "شنو طلبت كل مرة؟" in missed and "وكل مرة شنو طلبت؟" in missed
