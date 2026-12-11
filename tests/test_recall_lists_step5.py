"""Lists: a frequency is no list, a list's lines share the room, and
``memory_list`` shows the part it found (2026-12, step 5 of a model consult
on how recall shows its memories).

- "What do I drink every morning?" / "شنو أسوي كل أسبوع؟" read as a request
  for every memory (twelve short lines and an order to call memory_list):
  "every" before any word, "كل" before any word starting with "ا". A
  frequency asks how often, one fact, as "how often" already did. "Every
  time", "كل مرة", "list every book" stay lists.
- A list question's first line took up to 1,500 characters, a quarter of
  the block, before the others were cut: a list's lines now share the room
  evenly.
- ``memory_list`` found a memory by every asked word and showed its first
  160 characters: a word past them was never shown. A line is cut around the
  asked words when its start holds fewer of them, in no more room.
"""

from __future__ import annotations

import pytest
from kazma_core.memory import recall as recall_mod
from kazma_core.memory.episode_text import display_parts
from kazma_core.memory.limits import LIST_SHOW_ANSWER, LIST_SHOW_QUESTION, RECALL_OTHER_SHOW
from kazma_core.memory.question_shape import asks_for_all
from kazma_core.memory.recall import RecallHit, RecallResult, _shown

#: (English, Gulf, MSA): a frequency, no list.
FREQUENCY = [
    ("What do I drink every morning?", "شنو أشرب كل صبح؟", "ماذا أشرب كل صباح؟"),
    ("What do I do every week?", "شنو أسوي كل أسبوع؟", "ماذا أفعل كل أسبوع؟"),
    ("Where do I go every weekend?", "وين أروح كل ويكند؟", "إلى أين أذهب كل عطلة نهاية أسبوع؟"),
    ("What do I eat every day?", "شنو آكل كل يوم؟", "ماذا آكل كل يوم؟"),
]
#: (English, Gulf, MSA): still a list.
LISTS = [
    ("List every book I read.", "عطني كل الكتب اللي قريتها.", "اذكر لي جميع الكتب التي قرأتها."),
    ("List all my trips.", "عطني كل رحلاتي.", "اذكر لي جميع رحلاتي."),
]


@pytest.mark.parametrize("twins", FREQUENCY, ids=lambda t: t[0][:24])
def test_a_frequency_is_no_list_in_any_way(twins):
    assert [asks_for_all(q) for q in twins] == [False, False, False]


@pytest.mark.parametrize("twins", LISTS, ids=lambda t: t[0][:24])
def test_a_list_stays_a_list_in_every_way(twins):
    assert [asks_for_all(q) for q in twins] == [True, True, True]


LONG = "We talked about the garden and the weather for a while. " * 40


def _roomy(i: int) -> RecallHit:
    meta = _shown("Tell me about the garden", LONG, "")
    meta.update(sides=("Tell me about the garden", LONG, ""), beyond=(0, 0, 0))
    return RecallHit(id=f"e_{i}", content="garden", score=1.0 - i / 100, metadata=meta)


@pytest.mark.parametrize("listing", [True, False], ids=["list", "control_not_a_list"])
def test_a_lists_lines_share_the_room(listing):
    result = RecallResult(beliefs=[], episodes=[_roomy(i) for i in range(6)], focus_terms=frozenset({"garden"}),
                          listing=listing)
    shown, _exact = recall_mod._room_by_rank(result, lambda shown, exact: ((6,), True))
    lead = len(shown["e_0"][0])
    if listing:
        assert lead <= RECALL_OTHER_SHOW + 40  # no line above the others' room (labels aside)
    else:
        assert lead > RECALL_OTHER_SHOW + 40  # the best line keeps its room (control)


NEEDLE = {"en": "the sourdough starter died on Tuesday", "ar": "خميرة العجين ماتت يوم الثلاثاء"}
PAD = {"en": "We chatted about the weather and plans. ", "ar": "سولفنا عن الطقس والخطط. "}
TERMS = {"en": frozenset({"sourdough", "starter"}), "ar": frozenset({"خميره", "العجين"})}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_listed_line_shows_the_asked_words_past_its_start(lang):
    answer = PAD[lang] * 12 + NEEDLE[lang] + ". " + PAD[lang] * 4
    plain, _ = display_parts("Hi", answer, "", question_max=LIST_SHOW_QUESTION, answer_max=LIST_SHOW_ANSWER)
    moved, _ = display_parts("Hi", answer, "", question_max=LIST_SHOW_QUESTION, answer_max=LIST_SHOW_ANSWER,
                             terms=TERMS[lang])
    assert NEEDLE[lang].split()[1] not in plain
    assert NEEDLE[lang].split()[1] in moved
    assert len(moved) <= len(plain)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_a_line_whose_start_holds_the_words_is_as_before(lang):
    answer = NEEDLE[lang] + ". " + PAD[lang] * 12
    kwargs = {"question_max": LIST_SHOW_QUESTION, "answer_max": LIST_SHOW_ANSWER}
    assert display_parts("Hi", answer, "", terms=TERMS[lang], **kwargs) == display_parts("Hi", answer, "", **kwargs)
