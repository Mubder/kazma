"""A request to remember opens its clause, in English and in Arabic (2026-12).

``remember_request`` decides whether the user asked Kazma to remember: the
turn goes to the recall tier, and a ``memory_store`` note holding the value
is the user's own statement (``provenance.agent_write_source``). It matched
its phrases anywhere: "تذكر" is also "you remember" and "she mentions",
"احفظ" also "I memorise", "لا تنسى" also "she does not forget", "remember"
also "I remember". So "هل تذكر ذلك الفيلم؟", "المقالة تذكر أن سارة مريضة"
(the article's claim) and "I remember that day" asked to remember, and
common requests were missed: "ما تنسى إن ...", "تذكّري أن ...", "حط ببالك",
"سجّل:", "دوّن عندك:", "Remember I'm allergic to nuts.", "Keep in mind ...".

Now a phrase asks only where it opens its clause (nothing before it but a
greeting, an "and", a "please", a way to ask), and a clause ending in a
question mark asks only after a way to ask -- the same rule in both
languages. The provenance of a note follows (the article's claim is not
``user_explicit``).

Gate: every phrase of the module's own lists, enumerated from source, asks
when it opens a clause, and does not after a subject or as a question, in
its language; the old reader as the negative control.
"""

from __future__ import annotations

import re

import pytest
from kazma_core.memory import remember_request as rr
from kazma_core.memory.remember_request import asks_to_remember, is_remember_request

ASKS = [
    # The requests it missed.
    "ما تنسى إن عندي موعد بكرة",
    "تذكّري أن موعدي الأحد",
    "حط ببالك إني نباتي",
    "سجّل: موعدي مع الطبيب الأحد",
    "دوّن عندك: رقم الغرفة 512",
    "Remember I'm allergic to nuts.",
    "Keep in mind I'm vegan.",
    "Bear in mind that my flight is at 6.",
    # And those it heard, still heard.
    "Remember that I am vegan",
    "don't forget my sister's birthday",
    "تذكر أن اجتماعي يوم الثلاثاء",
    "وتذكر أن الحفلة السبت",
    "لا تنسى موعد الطبيب",
    "احفظ رقم الغرفة 512",
    "سجّل عندك رقمي",
    "خلك فاكر إن عندي اجتماع",
    "حط في بالك إني ما آكل لحم",
    "remember this: my code is ZX-41",
    # Openers and ways to ask before it, a tag question after it.
    "Please remember that my wife's name is Sara",
    "Kazma, remember that I moved to Porto",
    "Can you remember that my meeting is on Tuesday?",
    "لو سمحت احفظ رقم الغرفة 512",
    "يا كازما حط ببالك إني نباتي",
    "تذكر إن الاجتماع الثلاثاء، تمام؟",
    "Remember that I'm vegan, ok?",
]

NOT = [
    # A question about remembering, and someone remembering or mentioning.
    "هل تذكر ذلك الفيلم؟",
    "تذكر ذاك الفيلم؟",
    "المقالة تذكر أن سارة مريضة",
    "أمي لا تنسى شيئاً",
    "أنا أحفظ أرقام الهواتف",
    "ما تذكر اسمه؟",
    "لا تذكر هذا لأحد",
    "Do you remember that film?",
    "Remember that film?",
    "I remember that day in Paris",
    "We remember this place",
    "I don't forget birthdays",
    "Don't remember this",
    "I can't remember my password",
    "Remember when we went to Paris?",
    "remember to buy milk",
    # Not a request at all.
    "حجزت تذكرة الطيران",
    "What time is it?",
    "",
]


@pytest.mark.parametrize("text", ASKS)
def test_a_request_that_opens_its_clause_asks(text):
    assert is_remember_request(text) is True, text


@pytest.mark.parametrize("text", NOT)
def test_a_phrase_that_does_not_open_its_clause_or_asks_a_question_does_not(text):
    assert is_remember_request(text) is False, text


@pytest.mark.parametrize(("message", "value", "expected"), [
    ("المقالة تذكر أن سارة مريضة", "سارة مريضة", "agent_asserted"),
    ("I remember that my old flat was in Leeds", "Leeds", "agent_asserted"),
    ("تذكّري أن موعدي الأحد", "الأحد", "user_explicit"),
    ("Remember I'm allergic to nuts.", "allergic to nuts", "user_explicit"),
])
def test_a_note_is_the_users_own_only_when_they_asked(message, value, expected):
    from kazma_core.memory.provenance import agent_write_source

    assert agent_write_source(value, message) == expected


def test_a_record_request_written_with_its_marks_is_the_users_own_words():
    """"سجّل:" with its shadda was read as someone's name before a colon (a
    pasted chat's line), so the whole request was dropped as not the user's;
    "صحّح: اسمي أحمد" (correct: my name is Ahmed) too."""
    from kazma_core.memory.own_words import own_words

    for text in ("سجّل: موعدي مع الطبيب الأحد", "دوّن عندك: رقم الغرفة 512", "صحّح: اسمي أحمد"):
        assert own_words(text) == text
    # Control: a name before a colon still heads someone's line.
    assert own_words("نورة: اسمي نورة") == ""


# ── the gate: every phrase of the lists, in its language ─────────────────


def _phrases(pattern_list: tuple[str, ...]) -> list[str]:
    """Each listed phrase as it is written (a lookahead is what follows it)."""
    out = []
    for p in pattern_list:
        written = re.sub(r"\(\?[=!].*$", "", p)
        colon = ":" if "(?=\\s*:" in p else ""
        out.append(written.replace("\\", "") + colon)
    return out


def _cases(reader) -> list[str]:
    bad = []
    for phrase in _phrases(rr._ENGLISH):
        body = phrase if phrase.endswith(":") else f"{phrase} my code is ZX-41"
        if not reader(f"{body}."):
            bad.append(f"opens: {phrase}")
        if reader(f"I {body}."):
            bad.append(f"after a subject: {phrase}")
        if not phrase.endswith(":") and reader(f"{body}?"):
            bad.append(f"as a question: {phrase}")
    for phrase in _phrases(rr._ARABIC):
        body = phrase if phrase.endswith(":") else f"{phrase} رقم الغرفة 512"
        if not reader(f"{body}."):
            bad.append(f"opens: {phrase}")
        if reader(f"أمي {body}."):
            bad.append(f"after a subject: {phrase}")
        if not phrase.endswith(":") and reader(f"{body}؟"):
            bad.append(f"as a question: {phrase}")
    return bad


def test_every_listed_phrase_asks_only_where_it_opens_its_clause():
    assert len(rr._ENGLISH) >= 8 and len(rr._ARABIC) >= 30
    assert _cases(asks_to_remember) == []


def test_negative_control_the_old_reader_is_caught():
    """The reader before 2026-12: its lists anywhere, after no negation."""
    from kazma_core.documents.arabic import fold_for_search

    old_en = re.compile(
        r"(?<![\w'])(?<!do you )(?<!did you )(?<!n't )(?<!not )(?<!never )(?<!cannot )(?<!dont )(?<!cant )"
        r"(?<!no need to )(?:remember that|remember my|remember this|remember:|don't forget|do not forget|note that)"
        r"(?![\w'])")
    old_ar = re.compile(r"(?<!\w)(?<!لا )(?<!ما )(?<!مو )(?<!ليس )[وف]?(?:تذكر|لا تنسي|لا تنس|احفظ|سجل عندك|خلك فاكر"
                        r"|خليك فاكر|خل في بالك|خله في بالك|خلها في بالك|حط في بالك|خذ في بالك)(?!\w)")

    def old(text: str) -> bool:
        lowered = " ".join(text.strip().lower().replace("’", "'").split())
        return bool(old_en.search(lowered) or old_ar.search(fold_for_search(text)))

    bad = _cases(old)
    assert any(b.startswith("after a subject") for b in bad) and any(b.startswith("as a question") for b in bad)
    assert any(b.startswith("opens: سجل:") for b in bad) and any(b.startswith("opens: keep in mind") for b in bad)
