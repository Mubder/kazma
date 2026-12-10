"""Who a shared space's question is about: the Arabic forms of "I" the
reading missed (2026-12).

``speakers.refers_to_asker`` decides whether a question is about the person
asking; recall then shows them their own facts and keeps other members'
apart (``recall._whose_facts``). A question it misses shows every member's
facts. It missed "and" or "so" joined to "I" ("وأنا وين ساكن؟"), a
three-letter possessive ("من هي أمي؟", "مين أخي؟") and a first-person past
("وين سكنت قبل؟"), so a member asking about themself was shown everyone's
homes.

* each form is read, in Arabic and in its English counterpart, through the
  reading and through real recall in a shared space;
* the words that look like a form and are not "I" stay apart: another
  person's pronoun or a member's name, a noun in "-ت", a plural, the
  article after a prefix letter;
* the gate reads the module's own word lists: every word of a named form is
  read as the asker's in a question, every listed look-alike is not;
* controls: the reading as it was before misses each form; recall with it
  shows Omar Sara's home.
"""

from __future__ import annotations

import pytest

from tests.test_memory_speakers import OMAR, SARA, _say, _shown, team  # noqa: F401  (the fixture)

NAMES = ["Sara", "سارة", "Omar", "عمر", "أحمد"]

#: Each form: Arabic questions about the asker, and English ones of the same meaning.
FORMS = {
    "joined_pronoun": (["وأنا وين ساكن؟", "فأنا متى موعد السفر؟", "وأنا وين؟"],
                       ["And where do I live?", "So when is my trip?", "And where am I?"]),
    "short_possessive": (["من هي أمي؟", "مين أخي؟", "شو اسم عمي؟", "شو فصيلة دمي؟"],
                         ["Who is my mother?", "Who is my brother?", "What is my uncle's name?",
                          "What is my blood type?"]),
    "past_i": (["وين سكنت قبل؟", "متى تزوجت؟", "وين حطيت المفتاح؟", "وين ولدت؟", "وين سافرت الصيف؟",
                "كم دفعت على السيارة؟"],
               ["Where did I live before?", "When did I get married?", "Where did I put the key?",
                "Where was I born?", "Where did I travel in the summer?", "How much did I pay for the car?"]),
    "short_past_i": (["وين كنت أمس؟", "شو قلت لك عن السفر؟", "متى رحت للطبيب؟"],
                     ["Where was I yesterday?", "What did I tell you about the trip?",
                      "When did I go to the doctor?"]),
}

#: Questions that look like a form and are not about the asker.
NOT_THE_ASKER = [
    "انت وين سكنت؟",  # "you": the "-ت" is theirs
    "هي وين ولدت؟",  # "she"
    "وين سكنت سارة قبل؟",  # a member's name: hers
    "آخر مرة متى كانت؟",  # a hollow root's "she" ("ا" second of four)
    "مين ساكن بالكويت؟",  # the article after a prefix letter
    "وبيت عمر وين؟",  # "and" before a noun in "-ت"
    "وين نروح بوقت الظهر؟",  # a preposition before one
    "كم سيارات عندنا؟",  # a plural in "-ات"
    "شو توقيت الاجتماع؟",  # a weak verbal noun
    "ولي العهد مين؟",  # "ولي", a noun
    "هذا ثابت؟",  # a participle
    "وين الروبوت؟",
    "يسكت ليش؟",  # a third person's imperfect
    "Where does Omar live?",
]


def _old_refers_to_asker(question: str, names: list[str]) -> bool:
    """The reading as it was before these forms (2026-12): the control."""
    from kazma_core.memory import speakers as sp

    not_mine = {w for name in names for w in sp._words(name)}
    written = sp._WORD_RE.findall(sp._AR_MARKS_RE.sub("", str(question or "")).replace("’", "'"))
    for raw in written:
        word = sp._fold(raw)
        if word in sp._EN_SELF:
            return True
        if not sp._is_arabic(word) or word in not_mine:
            continue
        if word in sp._AR_SELF:
            return True
        joined = len(word) > 4 and word[0] in ("و", "ف")
        bare = word[1:] if joined else word
        if bare in sp._AR_NOT_MINE or bare in not_mine or bare.startswith("ال"):
            continue
        if bare in sp._AR_SHORT_I_VERBS or sp._object_me(bare):
            return True
        unjoined = raw[1:] if joined else raw
        if len(unjoined) == 3 and unjoined[0] == "آ" and unjoined not in sp._AR_MADDA_NOT_I:
            return True
        if len(bare) >= 4 and bare.endswith("ي") and bare[0] != "ي":
            return True
        if len(bare) >= 4 and bare[0] == "ا" and bare not in sp._AR_ALEF_NOT_I:
            return True
    return False


@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form_is_read_as_the_asker_in_both_languages(form) -> None:
    from kazma_core.memory.speakers import refers_to_asker

    arabic, english = FORMS[form]
    for asks in arabic + english:
        assert refers_to_asker(asks, NAMES), asks
    # Each Arabic question is new to the reading: the one of before missed it.
    for asks in arabic:
        assert not _old_refers_to_asker(asks, NAMES), f"the reading of before already read {asks}"


def test_what_only_looks_like_a_form_is_not_the_asker() -> None:
    from kazma_core.memory.speakers import refers_to_asker

    for asks in NOT_THE_ASKER:
        assert not refers_to_asker(asks, NAMES), asks


def test_every_word_of_the_module_lists_reads_as_its_list_says() -> None:
    """The gate reads the reading's own lists (``speakers``): a word of a
    named form, asked alone, is the asker's; a listed look-alike is not, and
    a third person's pronoun turns the past's "-ت" away."""
    from kazma_core.memory import speakers as sp

    assert sp._AR_SHORT_MINE and sp._AR_SHORT_PAST_I and sp._AR_T_NOT_I, "the gate reads no list"
    for word in sorted(sp._AR_SHORT_MINE | sp._AR_SHORT_PAST_I):
        assert sp.refers_to_asker(f"شو {word}؟"), word
    for word in sorted(sp._AR_SHORT_PAST_I):
        assert not sp.refers_to_asker(f"هي {word}؟"), word
    for word in sorted(sp._AR_T_NOT_I):
        assert not sp._past_of_mine(word), word
        assert not sp.refers_to_asker(f"وين {word}؟"), word


def test_negative_control_the_gate_fails_on_the_reading_of_before(monkeypatch) -> None:
    from kazma_core.memory import speakers as sp

    monkeypatch.setattr(sp, "refers_to_asker", lambda q, names=(): _old_refers_to_asker(q, list(names)))
    with pytest.raises(AssertionError):
        test_every_word_of_the_module_lists_reads_as_its_list_says()


def test_negative_control_the_gate_sees_a_listed_word_another_rule_reads(monkeypatch) -> None:
    """A look-alike listed for the past that the alef rule still reads as
    "I" ("انترنت"): the list would hold it in vain, and the gate says so."""
    from kazma_core.memory import speakers as sp

    monkeypatch.setattr(sp, "_AR_T_NOT_I", sp._AR_T_NOT_I | {"انترنت"})
    with pytest.raises(AssertionError, match="انترنت"):
        test_every_word_of_the_module_lists_reads_as_its_list_says()


QUESTIONS = {
    "ar": ("أنا ساكنة في الكويت", "أنا ساكن في الدوحة", ["وأنا وين ساكن؟", "وين سكنت قبل؟"], "الكويت"),
    "en": ("I live in Kuwait City.", "I live in Doha.", ["And where do I live?", "Where did I live before?"],
           "Kuwait City"),
}


@pytest.mark.parametrize("lang", sorted(QUESTIONS))
def test_omar_asking_about_himself_is_not_shown_saras_home(team, lang) -> None:
    sara_says, omar_says, asked, sara_city = QUESTIONS[lang]
    _say(SARA, f"chat-sara-{lang}", sara_says, at=1_780_000_000.0)
    _say(OMAR, f"chat-omar-{lang}", omar_says, at=1_780_000_600.0)
    for question in asked:
        facts, _turns = _shown(OMAR, question)
        assert not any(sara_city in f for f in facts), (question, facts)


def test_control_recall_with_the_reading_of_before_shows_omar_saras_home(team, monkeypatch) -> None:
    from kazma_core.memory import speakers

    monkeypatch.setattr(speakers, "refers_to_asker", _old_refers_to_asker)
    with pytest.raises(AssertionError, match="الكويت"):
        test_omar_asking_about_himself_is_not_shown_saras_home(team, "ar")
