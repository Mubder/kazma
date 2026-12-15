"""The quick fact pass for Arabic (and Arabic mixed with English).

``belief_extractor.extract_beliefs_heuristic`` read English only: on the
extraction benchmark (Memory audit M24, 2026-10-14) it kept no Arabic fact
at all -- "اسمي ليلى وساكنة في دبي" gave neither the name nor the city, and
the deep pass, which reads Arabic, runs later and only when a model answers.
This module gives the same kinds of fact the English pass keeps -- name,
where the user lives, where they work, a favourite, a preference -- and an
allergy (both languages), read from the user's own words.

The rules come from Arabic grammar, not from example sentences, and refuse
what the English pass refuses by capitalisation, which Arabic does not have:

* the text is split into words, each compared folded
  (``documents.arabic.fold_for_search``: hamza forms, taa marbuta, alef
  maqsura and vowel marks do not matter) with an optional "و"/"ف" prefix;
  the value kept is the user's own spelling;
* a statement not said of the present keeps nothing: a negation before it
  in its sentence ("ما أحب", "لم أعد أسكن"), a tense or modal word in its
  clause ("كنت أسكن", "أتمنى أسكن", "راح أسكن"), a question --
  ``clause_subject.asserted``, the one test the English pass asks too
  (2026-12: a negation was read one word back, and no tense at all);
* "اسمي" (my name, also in "نسيت اسمي") counts only where the user's own
  clause begins: the start of a sentence, after "أنا", a greeting, or joined
  by "و" to what came before;
* a trigger whose form does not say who its subject is -- a participle
  ("ساكن", "شغال") or a past verb whose ending is the same for I, you and she
  ("انتقلت") -- counts where the user's own clause begins or after a time
  phrase that opens it ("قبل سنتين انتقلت إلى دبي"), and only when no one
  else is named before it (``memory.clause_subject``): "أخوي ساكن في دبي" is
  the brother, "أختي انتقلت إلى روتردام" the sister, and in "عندي أخت اسمها
  نورة وانتقلت إلى روتردام" it is Noura who moved, while "أنا مدير مشاريع
  وساكن في دبي" and "عندي بنت وساكن في الكويت" are the user;
* a verb without its hamza ("اشتغل", "استخدم") is the imperative the user
  gives Kazma unless "أنا" comes first;
* "أحب/أعشق" keep only a definite noun ("أحب الشاي"), never a verb
  ("أحب أعرف" -- "I'd like to know"); "أفضل" is also "the best", so it
  counts only as "أفضل X على Y";
* "أشتغل في X" is where OR what the user works, like "I work in X", which
  the English pass leaves alone: it counts only before an organisation
  ("شركة", "بنك" ...) or a Latin name; "عند/لدى X" is an employer;
* a place must END there -- end of sentence, a conjunction, a time word --
  so "انتقلت إلى وظيفة جديدة" (a new job) and "ساكن في شقة صغيرة" are not
  places. The present after it ends it too ("أسكن في لشبونة هالأيام":
  ``time_words.present_ar_words``, the one list of the present that recall
  reads; it kept nothing until 2026-11-22, the memory plan's finding 10).
"""

from __future__ import annotations

import re
from typing import Any

from kazma_core.memory.clause_subject import _NEGATIONS, OTHER, asserted, subjects
from kazma_core.memory.time_words import present_ar_words

__all__ = ["extract_arabic_facts", "favourite_kind_words", "first_person_words"]

#: A word, or one punctuation mark or line break of its own: a line break
#: ends a sentence (``clause_subject``) and a value.
_TOKEN_RE = re.compile(r"[^\s.,!?،؛؟:;()\"«»]+|[.,!?،؛؟:;()]|\n")
_PUNCT = set(".,!?،؛؟:;()\n")
_ARABIC_LETTER = re.compile(r"[ء-يٱ-ۓ]")
_LATIN_NAME = re.compile(r"^[A-Z][A-Za-z0-9&'.-]*$")
_LATIN_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9&'.+-]*$")

# Every word list is written folded.
_NAME_TRIGGERS = {"اسمي", "ناديني", "نادني"}
_NAME_SKIP = {"الكامل", "الاول", "الحقيقي", "المستعار", "هو", "هي"}
_NAME_HEADS = {"عبد", "ابو", "ام", "بن", "بنت", "ال"}
#: What "اسمي" says of a name that is no name: "اسمي مكتوب غلط" (my name is
#: written wrong), "اسمي طويل" (long). A closed list, never a pattern: the
#: participle's shape (مفعول) is one of the commonest names' (محمود، منصور،
#: مسعود). A negation after "اسمي" ("اسمي مو أحمد") is no name either
#: (2026-12: both were filed as the name).
_DESCRIBES_A_NAME = {"مكتوب", "مسجل", "موجود", "مذكور", "مطبوع", "مكرر", "ناقص", "غلط", "خطا", "طويل",
                     "قصير", "صعب", "سهل", "غريب", "حلو", "جميل", "مختلف", "جديد", "قديم", "نفسه", "مثل"}
_HOME_TRIGGERS = {"ساكن", "ساكنه", "ساكنين", "اسكن", "نسكن", "اعيش", "نعيش", "عايش", "عايشه",
                  "عايشين", "مقيم", "مقيمه", "اقيم", "نقيم"}
_MOVE_TRIGGERS = {"انتقلت", "انتقلنا"}
#: A home the statement names itself: "سكنت في الرياض" (settled in),
#: "نقلنا بيتنا إلى الرياض" (moved our home to). The user's own statement,
#: written at once; a bare "انتقلت إلى X" names no home, and is Kazma's
#: reading unless X begins with a place head ("مدينة", "جزيرة": the memory
#: plan's finding 15, 2026-11-22).
_SETTLE_TRIGGERS = {"سكنت", "سكنا"}
_MOVE_HOME_TRIGGERS = {"نقلت", "نقلنا"}
_HOME_NOUNS = {"بيتي", "بيتنا", "البيت", "سكني", "سكننا", "شقتي", "شقتنا"}
_IN = {"في", "فى"}
_TO = {"الي"}
_PLACE_HEADS = {"ابو", "ام", "راس", "مدينه", "شرم", "خميس", "حفر", "جزيره"}
#: Words that end a place or a value: time, company, cause.
_ENDERS = {"الشهر", "السنه", "الاسبوع", "العام", "امس", "قبل", "من", "منذ", "هذا", "هذي", "هذه",
           "الحين", "الان", "موخرا", "اليوم", "مع", "حاليا", "بعد", "لان", "عشان", "بس", "لكن",
           "علي", "كل", "دايم", "دايما", "دائما", "كثير", "وايد", "جدا", "مره", "اذا", "لما", "يعني"}
#: Names the search fold makes one of :data:`_ENDERS`: "علي" (Ali) and
#: "على" (on) fold alike; written with ي it is the name.
_NAMES_LIKE_ENDERS = {"علي"}
_WORK_TRIGGERS = {"اشتغل", "نشتغل", "اعمل", "نعمل", "شغال", "شغاله", "اداوم", "موظف", "موظفه"}
#: Triggers whose form does not say who their subject is: participles, and
#: a past verb whose ending is the same for I, you and she. The user's only
#: in the user's own clause (or after a time phrase that opens it), with no
#: one else named before them.
_UNMARKED = {"ساكن", "ساكنه", "ساكنين", "عايش", "عايشه", "عايشين", "مقيم", "مقيمه",
             "شغال", "شغاله", "موظف", "موظفه", "انتقلت", "سكنت", "نقلت"}
#: Triggers whose form says the user is their subject: a first-person prefix
#: or ending ("أسكن", "نسكن", "انتقلنا", "اسمي", "عندي"), or the imperative
#: "call me". Every trigger is in exactly one of the two.
_MARKED = {"اسمي", "ناديني", "نادني", "اسكن", "نسكن", "اعيش", "نعيش", "اقيم", "نقيم", "انتقلنا", "سكنا", "نقلنا",
           "اشتغل", "نشتغل", "اعمل", "نعمل", "اداوم", "احب", "اعشق", "استخدم", "استعمل", "افضل",
           "عندي", "لدي"}
#: Verbs that read as an imperative without their hamza ("اشتغل على الملف").
_HAMZA_VERBS = {"اشتغل", "اعمل", "استخدم", "استعمل"}
#: A time phrase that may open the user's clause, folded: "قبل سنتين",
#: "السنة الماضية", "بعد التخرج", "من سنة", "في 2020".
_TIME_WORDS = {"قبل", "بعد", "من", "منذ", "في", "خلال", "حوالي", "تقريبا", "السنه", "سنه", "سنتين",
               "سنين", "سنوات", "العام", "عام", "عامين", "الشهر", "شهر", "شهرين", "شهور", "اشهر",
               "الاسبوع", "اسبوع", "اسبوعين", "الماضي", "الماضيه", "اللي", "فات", "فاتت", "اخيرا",
               "موخرا", "حديثا", "التخرج", "الزواج", "زمان", "امس", "البارحه", "اليوم", "كم", "يوم",
               "ايام", "اول", "الصيف", "الشتا", "الشتاء", "رمضان"}
#: Words after which the user's own clause begins.
_OPENERS = {"انا", "وانا", "احنا", "نحن", "هلا", "مرحبا", "اهلا", "هاي", "السلام", "عليكم", "طيب",
            "اوكي", "حاليا", "الحين", "الان"}
_EMPLOYER_PREPS = {"عند", "لدي"}
_ORG_HEADS = {"شركه", "بنك", "مصرف", "موسسه", "مستشفي", "جامعه", "وزاره", "مدرسه", "مكتب", "هييه",
              "مصنع", "مجموعه", "بلديه", "جمعيه", "معهد", "كليه", "مطعم", "فندق"}
_FAVOURITE = {"المفضل", "المفضله"}
_MINE = {"عندي", "لي", "لدي"}
#: A favourite's kind, folded, as the English pass names it ("favorite_city").
_KINDS = {
    "رياضه": "sport", "لون": "color", "اكله": "food", "اكل": "food", "طبخه": "dish", "وجبه": "meal",
    "مشروب": "drink", "قهوه": "coffee", "فيلم": "movie", "كتاب": "book", "كاتب": "author",
    "شاعر": "poet", "مدينه": "city", "دوله": "country", "بلد": "country", "فريق": "team",
    "نادي": "team", "لاعب": "player", "مسلسل": "series", "فنان": "artist", "مطرب": "singer",
    "اغنيه": "song", "رقم": "number", "حيوان": "animal", "سياره": "car", "مطعم": "restaurant",
    "هوايه": "hobby", "لعبه": "game", "فصل": "season", "موسم": "season", "يوم": "day",
}
_LIKE_TRIGGERS = {"احب", "اعشق"}
_USE_TRIGGERS = {"استخدم", "استعمل"}
_I = {"انا", "وانا", "احنا", "نحن"}
_HAVE = {"عندي", "لدي"}
_ALLERGY = {"حساسيه"}
_ALLERGY_PREPS = {"من", "ضد", "علي", "تجاه"}


#: Every word that says the user speaks of themself: the pronouns and every
#: trigger the quick pass reads as the user's.
_FIRST_PERSON = frozenset(_I | _MARKED | _UNMARKED | _NAME_TRIGGERS | _HOME_TRIGGERS | _WORK_TRIGGERS
                          | _MOVE_TRIGGERS | _SETTLE_TRIGGERS | _MOVE_HOME_TRIGGERS | _LIKE_TRIGGERS
                          | _USE_TRIGGERS | _HAVE)


def first_person_words() -> frozenset[str]:
    """Every word, folded, that says the writer speaks of themself: "أنا",
    "اسمي", and every trigger this pass reads as the user's ("أسكن", "نسكن",
    "أقيم", "مقيمة", "شغالة"). ``own_words`` asks it whether a quote or a
    label speaks in the first person: one list (2026-12: its own copy lacked
    "نسكن", "أقيم", "مقيمة", "عايشة", "شغالة", so a quote of them stayed the
    user's)."""
    return _FIRST_PERSON


def favourite_kind_words(kind: str) -> tuple[str, ...]:
    """The Arabic words of a favourite's kind named in English ("color" ->
    "لون", "لوني"), with "my": what recall reads beside a favourite's fact
    (``fact_names.asked_words``)."""
    out: list[str] = []
    for stem, english in _KINDS.items():
        if english == kind:
            out += [stem, (stem[:-1] + "تي") if stem.endswith("ه") else stem + "ي"]
    return tuple(out)


class _Word:
    __slots__ = ("text", "folded", "bare")

    def __init__(self, text: str, folded: str) -> None:
        self.text = text
        self.folded = folded
        # Without a leading "and"/"so" ("وساكنة" -> "ساكنه").
        self.bare = folded[1:] if len(folded) > 3 and folded[0] in "وف" else folded

    @property
    def punct(self) -> bool:
        return self.text in _PUNCT

    @property
    def arabic(self) -> bool:
        return bool(_ARABIC_LETTER.search(self.text))


#: The marks a letter may carry, taken off with it ("بِالكويت").
_LEADING_LETTER = re.compile(r"^.[ً-ْٰ]*")


def _written_on(word: _Word, letter: str) -> _Word | None:
    """What *word* names after the preposition *letter* ("ب" in, "ل" to)
    written onto it -- "ساكن بالكويت" is "ساكن في الكويت", "انتقلت لدبي"
    "انتقلت إلى دبي" -- by the one rule for a one-letter prefix
    (``query_terms.without_prefix``: four letters left or a short place;
    "بكرة" is no "كرة"); None when it names nothing so. "للرياض" is left
    alone: "to the Riyadh" and "to London" ("للندن") are written alike.
    2026-12: "ساكن بالكويت" filed nothing where "I live in Kuwait" filed
    Kuwait."""
    from kazma_core.memory.query_terms import without_prefix

    rest = without_prefix(word.folded, letter)
    if not rest or (letter == "ل" and rest.startswith("ل")):
        return None
    return _Word(_LEADING_LETTER.sub("", word.text, count=1), rest)


def _after(words: list[_Word], at: int, letter: str, separate: set[str]) -> list[_Word] | None:
    """The words after a trigger at *at* - 1 from where its preposition's
    object begins: after a word of *separate* ("في"), or from *at* itself
    when the preposition *letter* is written onto it; None when neither."""
    if at >= len(words):
        return None
    if words[at].folded in separate:
        return words[at + 1:]
    held = _written_on(words[at], letter)
    return None if held is None else [held, *words[at + 1:]]


def _words(text: str) -> list[_Word]:
    from kazma_core.documents.arabic import fold_for_search

    return [_Word(t, fold_for_search(t)) for t in _TOKEN_RE.findall(text)]


def _is(word: _Word, names: set[str]) -> bool:
    return word.folded in names or word.bare in names


def _own_clause(words: list[_Word], i: int) -> bool:
    """Whether word *i* begins the user's own clause."""
    w = words[i]
    return i == 0 or words[i - 1].punct or words[i - 1].folded in _OPENERS or w.bare != w.folded


def _after_time_phrase(words: list[_Word], i: int) -> bool:
    """Whether word *i* follows only a time phrase in its clause ("قبل سنتين
    انتقلت", "بعد التخرج انتقلت", "في 2020 انتقلت"): the user's own clause
    still, where a name before the verb ("سارة انتقلت") is not."""
    j = i - 1
    while j >= 0 and not words[j].punct and words[j].folded not in _OPENERS:
        w = words[j]
        if not (w.folded in _TIME_WORDS or w.bare in _TIME_WORDS or w.folded.isdigit()):
            return False
        j -= 1
    return j < i - 1


def _present_lead(words: list[_Word], i: int) -> bool:
    if _own_clause(words, i) or _after_time_phrase(words, i):
        return True
    if words[i - 1].folded in {"زلت", "زلنا", "ازال", "صرت", "بس", "لكن", "بل"}:
        return True
    if words[i - 1].folded in {"اني", "انني", "اننا"}:
        opening = [w.folded for w in words[max(0, i - 3):i - 1]]
        return opening[-1:] in (["تذكر"], ["اخبرك"]) or opening == ["قلت", "لك"]
    return False


def _first_person(words: list[_Word], i: int, named: list[str | None]) -> bool:
    """Whether word *i*, a trigger, speaks of the user. *named* is who the
    words before each word last named (``clause_subject.subjects``)."""
    w = words[i]
    if w.bare in _UNMARKED:
        return (_own_clause(words, i) or _after_time_phrase(words, i)) and named[i] != OTHER
    if w.folded in _NAME_TRIGGERS:
        return _own_clause(words, i)
    # A present verb can also be the object of a wish, plan or report.
    # Only a fresh clause or a personal lead supports direct attribution.
    if w.bare in _MARKED and not _present_lead(words, i):
        return False
    if w.bare in _HAMZA_VERBS:
        return w.text.lstrip("وف").startswith("أ") or (i > 0 and words[i - 1].folded in _I)
    return True


def _ends(words: list[_Word], i: int) -> bool:
    """Whether a value may end before word *i*."""
    if i >= len(words):
        return True
    w = words[i]
    return (w.punct or w.folded in _ENDERS or w.folded in present_ar_words()
            or (w.arabic and w.folded[0] in "وف" and len(w.folded) > 3))


def _latin_run(words: list[_Word], i: int, pattern: re.Pattern[str] = _LATIN_NAME) -> tuple[str, int]:
    """Up to three Latin words from *i* ("Kuwait City"); "" when none."""
    j = i
    while j < len(words) and j - i < 3 and pattern.match(words[j].text):
        j += 1
    return " ".join(w.text for w in words[i:j]), j


def _place(words: list[_Word], i: int) -> str:
    """A place starting at *i* that ends there, or ""."""
    if i >= len(words):
        return ""
    latin, j = _latin_run(words, i)
    if latin:
        return latin if _ends(words, j) else ""
    first = words[i]
    if first.punct or not first.arabic:
        return ""
    j = i + 1
    if first.folded in _PLACE_HEADS and j < len(words) and words[j].arabic and not words[j].punct:
        j += 1
    return " ".join(w.text for w in words[i:j]) if _ends(words, j) else ""


def _phrase(words: list[_Word], i: int, *, first_definite: bool) -> str:
    """Up to three Arabic words from *i*, stopping where a value ends."""
    if i >= len(words):
        return ""
    first = words[i]
    if first.punct or not first.arabic or (first_definite and not first.folded.startswith("ال")):
        return ""
    j = i + 1
    while j < len(words) and j - i < 3 and words[j].arabic and not _ends(words, j):
        j += 1
    return " ".join(w.text for w in words[i:j])


def _written_as_name(word: _Word) -> bool:
    """Whether *word*, folded as one of the words that end a value, is
    written as the name the search fold makes it: "علي" (Ali), never "على"
    (on) -- "اسمي علي." kept nothing until 2026-12."""
    from kazma_core.documents.arabic import fold_keeping_word_ends

    return word.folded in _NAMES_LIKE_ENDERS and fold_keeping_word_ends(word.text) == word.folded


def _name(words: list[_Word], i: int) -> str:
    while i < len(words) and words[i].folded in _NAME_SKIP:
        i += 1
    if i >= len(words):
        return ""
    latin, _ = _latin_run(words, i)
    if latin:
        return latin
    first = words[i]
    if first.punct or not first.arabic or first.folded in _NEGATIONS | _DESCRIBES_A_NAME:
        return ""
    if first.folded in _ENDERS | _IN | _TO | _MINE and not _written_as_name(first):
        return ""
    if first.folded in _NAME_HEADS and i + 1 < len(words) and words[i + 1].arabic and not words[i + 1].punct:
        return f"{first.text} {words[i + 1].text}"
    return first.text


def _employer(words: list[_Word], i: int) -> str:
    """Where the user works, from the word after the verb."""
    if i >= len(words):
        return ""
    held = _written_on(words[i], "ب") if words[i].folded not in _IN | _EMPLOYER_PREPS else None
    if held is not None:  # "أشتغل بشركة النفط" is "أشتغل في شركة النفط"
        words, i = [_Word("في", "في"), held, *words[i + 1:]], 0
    prep = words[i]
    if prep.folded in _IN | _EMPLOYER_PREPS or prep.text.lower() in {"at", "for"}:
        latin, _ = _latin_run(words, i + 1)
        if latin:
            return latin
    if prep.folded not in _IN | _EMPLOYER_PREPS or i + 1 >= len(words):
        return ""
    head = words[i + 1]
    if head.folded in _ORG_HEADS:
        latin, _ = _latin_run(words, i + 2)
        if latin:
            return f"{head.text} {latin}"
        name = words[i + 2] if i + 2 < len(words) else None
        if name is None or name.punct or not name.arabic:
            return ""
        # The name goes on while one side is definite: "الملك فهد",
        # "الكويت الوطني", "أرامكو السعودية" -- not "أرامكو مهندسة" (a job).
        parts = [head.text, name.text]
        j = i + 3
        while (j < len(words) and len(parts) < 4 and words[j].arabic and not _ends(words, j)
               and (words[j - 1].folded.startswith("ال") or words[j].folded.startswith("ال"))):
            parts.append(words[j].text)
            j += 1
        return " ".join(parts)
    if prep.folded in _EMPLOYER_PREPS and head.arabic and not head.punct:
        return head.text
    return ""


def _kind(word: str) -> str:
    """The favourite's kind from "رياضتي" (my sport) or "اللون" (the colour)."""
    stem = word[2:] if word.startswith("ال") else word[:-1] if word.endswith("ي") else ""
    if stem.endswith("ت"):
        stem = stem[:-1] + "ه"  # رياضتي -> رياضه
    return _KINDS.get(stem, "")


def _fact(predicate: str, value: str, ptype: str, confidence: float, importance: int) -> dict[str, Any]:
    return {"subject": "user", "predicate": predicate, "predicate_type": ptype,
            "object": value.strip(), "confidence": confidence, "importance": importance}


def _favourite_fact(words: list[Any], i: int) -> dict[str, Any] | None:
    """The favourite *words[i]* names, the word after it being "favourite"
    ("لوني المفضل أزرق", "اللون المفضل عندي ..."): ``favorite_<kind>`` and
    its value, or None when the word is no kind, or "the favourite colour"
    is not said to be mine."""
    w = words[i]
    stem = w.folded if _kind(w.folded) else w.bare  # "فريقي" keeps its "ف"
    kind = _kind(stem)
    if not kind:
        return None
    j = i + 2
    if stem.startswith("ال"):
        if j >= len(words) or words[j].folded not in _MINE:
            return None  # "the favourite colour" with no "mine"
        j += 1
    while j < len(words) and words[j].folded in {"هو", "هي"}:
        j += 1
    value = _phrase(words, j, first_definite=False) or _latin_run(words, j, _LATIN_WORD)[0]
    return _fact(f"favorite_{kind}", value, "functional", 0.8, 4)


def extract_arabic_facts(text: str) -> list[dict[str, Any]]:
    """The facts an Arabic (or mixed) message states about its writer.

    One fact per kind, in the shape ``extract_beliefs_heuristic`` returns.
    """
    if not text or not _ARABIC_LETTER.search(text):
        return []
    words = _words(text)
    named = subjects([w.text for w in words])
    # Said of the present: no negation before it in its sentence, no tense
    # or modal word in its clause ("لم أعد أسكن", "كنت أسكن", "أتمنى أسكن"),
    # no question: the one test the English pass asks too.
    stated = asserted([w.text for w in words])
    found: dict[str, dict[str, Any]] = {}

    def keep(fact: dict[str, Any]) -> None:
        if fact["object"]:
            found.setdefault(fact["predicate"], fact)

    for i, w in enumerate(words):
        if w.punct or not stated[i] or not _first_person(words, i, named):
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        if _is(w, _NAME_TRIGGERS):
            keep(_fact("name_is", _name(words, i + 1), "functional", 0.9, 5))
        elif _is(w, _HOME_TRIGGERS | _SETTLE_TRIGGERS) and (where := _after(words, i + 1, "ب", _IN)) is not None:
            keep(_fact("lives_in", _place(where, 0), "functional", 0.85, 4))
        elif (_is(w, _MOVE_HOME_TRIGGERS) and nxt is not None and nxt.folded in _HOME_NOUNS
              and i + 2 < len(words) and words[i + 2].folded in _TO):
            place = _place(words, i + 3)
            if place and _ARABIC_LETTER.search(place):
                keep(_fact("lives_in", place, "functional", 0.85, 4))
        elif _is(w, _MOVE_TRIGGERS) and (where := _after(words, i + 1, "ل", _TO)) is not None:
            place = _place(where, 0)
            if place and _ARABIC_LETTER.search(place):  # "انتقلنا إلى Slack" is a tool
                fact = _fact("lives_in", place, "functional", 0.8, 4)
                if where[0].folded not in _PLACE_HEADS:
                    fact["reading"] = True  # no word says it is a place: Kazma's reading
                keep(fact)
        elif _is(w, _WORK_TRIGGERS):
            keep(_fact("works_at", _employer(words, i + 1), "functional", 0.85, 4))
        elif nxt is not None and nxt.folded in _FAVOURITE:
            favourite = _favourite_fact(words, i)
            if favourite is not None:
                keep(favourite)
        elif _is(w, _LIKE_TRIGGERS | _USE_TRIGGERS) or w.bare == "افضل":
            value = _phrase(words, i + 1, first_definite=True) or _latin_run(words, i + 1, _LATIN_WORD)[0]
            if w.bare == "افضل":
                end = i + 1 + len(value.split()) if value else i + 1
                if not value or end >= len(words) or words[end].folded != "علي":
                    continue  # "أفضل الطرق" is "the best ways"
            keep(_fact("prefers", value, "set", 0.7, 3))
        elif w.folded in _HAVE and nxt is not None and nxt.folded in _ALLERGY:
            j = i + 2
            if j < len(words) and words[j].folded in _ALLERGY_PREPS:
                j += 1
            value = _phrase(words, j, first_definite=False) or _latin_run(words, j, _LATIN_WORD)[0]
            if value.startswith("لل"):
                value = "ال" + value[2:]  # "حساسية للفول" -> "الفول"
            keep(_fact("allergic_to", value, "set", 0.85, 5))
    return list(found.values())
