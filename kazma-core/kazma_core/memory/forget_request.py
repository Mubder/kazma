"""Is the user asking Kazma to forget something? In English or in Arabic.

A memory tool that forgets keeps its own turn out of memory
(``forget.keep_turn_out``): written after the forget, "Forget every memory
that mentions BLUE-HERON-42" became a memory holding the codeword (live
2026-10-19). That is right only when the USER asked to forget. Until
2026-11-22 the turn was kept out whenever the model forgot something, and a
model that retired the old home on its own in an update turn ("I moved to
Porto last month", the Lisbon memory invalidated) kept the update itself out
of memory: no new home was written (the memory plan's finding 16).

Only the user's own words count (``memory.own_words``): never a "forget"
inside an attached document, a quote or a text to translate. English is read
lower-cased.

**Arabic is read by the shape of its words, not a list of spellings**
(2026-12). The list held five spellings of the imperative and a few verbs,
so "انس الموضوع", "انساه", "خلاص انساها", "إنسي", "الرجاء نسيان عنواني",
"أبغى تنسى عنواني", "احذفي عنواني من ذاكرتك", "بطل تتذكر عنواني" and
"لا تحفظه" were not seen as a request, and the forgetting turn stayed in
memory with what it forgot. Now each word is read with its marks and
stretch removed and its leading "و"/"ف" off, as one of:

- the imperative of "forget" (نسي): an alef with no hamza or one below it
  ("انس", "إنسى", "اِنسَ"), any ending of person and number ("انسي",
  "انسوا") and an object ("انساه", "انسها"); "أنسى" -- with the hamza
  above -- is "I forget", and so is any form after "أنا";
- a request ("ممكن", "تقدر", "أبغى", "أريد منك أن", "لازم", "هل يمكنك",
  "الرجاء", "لو سمحت") followed within three words by "you forget" in any
  form ("تنسى", "تنساه", "تنسين") or the noun "نسيان";
- taking something out of memory: an imperative of erasing (مسح, حذف, محا,
  أزال, شال, شطب, in any person, with an object) or a request followed by
  "you erase" or its noun ("مسح", "حذف", "إزالة"), when the same sentence
  names Kazma's memory ("ذاكرتك", "بالك") or what it knows ("اللي تعرفه",
  "كل ما تعرفه");
- "stop remembering" ("توقف عن تذكر", "بطل تتذكر");
- "don't keep" (لا / ما, or "ما أبيك", before "you save, store, keep,
  record" in any form: "لا تحفظي", "لا تخزن", "لا تحتفظ", "لا تسجله").

Words and windows of fixed size: linear.
"""

from __future__ import annotations

import re
import unicodedata

from kazma_core.memory.own_words import own_words
from kazma_core.product_knowledge import FOLDED_NAME_INPUTS

__all__ = ["is_forget_request"]

#: "forget" as a request: opening a clause, or after a polite opener ("please
#: forget", "can you forget"). Never "I forget", "did I forget", "don't
#: forget" (a request to remember) or "forget to" ("I tend to forget to").
_FORGET_EN = re.compile(
    r"(?:^|[.!?;:,]\s*|\b(?:please|pls|kazma|can you|could you|would you|will you|i want you to"
    r"|i'd like you to|i need you to|you need to|you must|you have to|you should|just|and|so|now)\s+)"
    r"forget\b(?!\s+to\b)"
)
#: Taking something out of Kazma's memory, named as such: "delete that from
#: your memory", "erase what you know about my address", "stop remembering",
#: "don't save this".
_ERASE_EN = re.compile(
    r"\b(?:delete|erase|remove|wipe|clear|drop)\b[^.!?\n]{0,60}?"
    r"\b(?:from (?:your |the )?memory|your memor(?:y|ies)|that memory|this memory|the memory"
    r"|what you (?:know|remember|saved|stored|noted))\b"
    r"|\b(?:stop|quit) remembering\b"
    r"|(?<!\bi )\b(?:don't|do not|never) (?:save|store|keep|record) (?:this|that|it)\b"
)

# ── Arabic ────────────────────────────────────────────────────────────────

#: Short vowels, shadda, sukun, the dagger alef, and the stretch (tatweel).
_MARKS_RE = re.compile("[ً-ٰٟـ]")
#: An Arabic word.
_AR_WORD_RE = re.compile("[ء-يٱ-ۓ]+")
#: Where a sentence ends: a request and what it names sit in one.
_AR_SENTENCE_RE = re.compile(r"[.!?؟\n؛;]+")

#: An object pronoun after a verb: "انساه", "احذفها", "لا تسجلهم".
_OBJ = "(?:ه|ها|هم|هن|ني|نا|ك|كم)?"
#: The imperative of "forget", as written (hamza kept): a bare alef or one
#: with the hamza below; the jussive "انس", the long vowel, the feminine and
#: plural endings, an object. "أنسى" (hamza above) is "I forget".
_FORGET_IMPERATIVE = re.compile(f"^[اإ]نس(?:ى|ي|ا|وا|و|ين)?{_OBJ}$")
#: "you forget", folded (ى is ي): "تنسى", "تنسين", "تنساه", "تنسيها".
_YOU_FORGET = re.compile(f"^تنس(?:ي|ا|ين|وا|و|ون)?{_OBJ}$")
#: Erasing verbs' stems, folded: wipe, delete, erase (محا), remove (أزال),
#: take off (شال), strike out.
_ERASE_STEMS = "(?:مسح|حذف|مح|محو|محي|زل|زيل|شيل|شطب)"
#: An imperative of erasing: "امسح", "احذفي", "امحُ", "أزل", "شيلها", "شطب".
_ERASE_IMPERATIVE = re.compile(f"^ا?{_ERASE_STEMS}(?:ي|وا|و)?{_OBJ}$")
#: "you erase": "تمسح", "تحذفين", "تشيلها", "تزيله".
_YOU_ERASE = re.compile(f"^ت{_ERASE_STEMS}(?:ي|ين|وا|و|ون)?{_OBJ}$")
#: The nouns: forgetting, wiping, deleting, removing, erasing.
_FORGET_NOUNS = frozenset({"نسيان"})
_ERASE_NOUNS = frozenset({"مسح", "حذف", "ازاله", "محو", "شطب"})
#: Asking someone to do something, folded: "can you", "I want (you)",
#: "must", "please"; the words between a request and its verb ("منك", "ان").
_REQUESTS = frozenset({
    "ممكن", "يمكنك", "يمكن", "تقدر", "تقدري", "تقدرين", "تكدر", "تستطيع", "تستطيعين", "تكدرين",
    "ابيك", "ابيج", "ابغاك", "ابغيك", "ابغي", "ابي", "ابا", "اريد", "اريدك", "ودي", "بودي", "اتمني",
    "لازم", "يجب", "الرجاء", "ارجو", "رجاء", "ارجوك", "ياليت", "ليت", "ليتك", "حاول", "تكفي", "تكفين",
    "خلاص", "سمحت", "سمحتي", "تكرمت",
})
_FILLERS = frozenset({"منك", "ان", "انك", "لو", "هل", "عليك", "اذا", "يا", *FOLDED_NAME_INPUTS})
#: "you save / store / keep / record / remember / note", folded.
_YOU_KEEP = re.compile(f"^ت(?:حفظ|خزن|حتفظ|سجل|تذكر|ذكر|دون|قيد)(?:ي|ين|وا|و|ون)?{_OBJ}$")
#: Kazma's memory, or what it knows, named in the sentence.
_MEMORY_WORDS = frozenset({"ذاكرتك", "ذاكرتج", "الذاكره", "ذاكره", "ذاكرتكم", "بالك", "بالج",
                           "المعلومه", "هالمعلومه", "المعلومات", "الذكري", "هالذكري", "ذكرياتك"})
#: "what you know / saved / remember": "اللي تعرفه", "كل ما تعرفه".
_WHAT_YOU_KNOW = re.compile(f"^ت(?:عرف|عرفين|حفظ|حفظت|ذكر|تذكر|سجل|سجلت|خزن|خزنت|دري)(?:ي|ين|ه|ها|و)?{_OBJ}$")
_WHAT = frozenset({"اللي", "الي", "ما", "الذي"})
#: "stop": "توقف عن", "بطل", "كف عن".
_STOP = frozenset({"توقف", "وقف", "بطل", "بطلي", "كف", "كفي", "توقفي"})
_NOT = frozenset({"لا", "ما"})
#: "I": the imperative's spelling without a hamza is also "I forget" after it.
_I = frozenset({"انا", "أنا"})


def is_forget_request(text: str | None) -> bool:
    """True when the user's own words in *text* ask Kazma to forget
    something: never a "forget" inside an attached document, a quote or a
    text the user asked Kazma to translate (``memory.own_words``). A request
    asked as a question counts ("Can you forget what I said about Dana?")."""
    return _asks_to_forget(own_words(text, questions=True))


def _asks_to_forget(text: str | None) -> bool:
    """Whether *text*, as it stands, asks Kazma to forget something."""
    if not text:
        return False
    lowered = " ".join(text.strip().lower().replace("’", "'").split())
    if _FORGET_EN.search(lowered) or _ERASE_EN.search(lowered):
        return True
    return any(_arabic_sentence_asks(s) for s in _AR_SENTENCE_RE.split(text) if s.strip())


def _words(sentence: str) -> tuple[list[str], list[str]]:
    """The sentence's Arabic words as written (marks and stretch off, hamza
    kept) and folded, each without a leading "و" / "ف" ("and" / "so")."""
    from kazma_core.documents.arabic import fold_for_search

    light = _MARKS_RE.sub("", unicodedata.normalize("NFKC", sentence))
    raw = [_without_and(w) for w in _AR_WORD_RE.findall(light)]
    return raw, [fold_for_search(w) for w in raw]


def _without_and(word: str) -> str:
    """*word* without a leading "و" / "ف" when what is left is a word of the
    classes read here ("وانساه", "فاحذفها", "ولا")."""
    if len(word) > 2 and word[0] in "وف":
        rest = word[1:]
        if (_FORGET_IMPERATIVE.match(rest) or rest in _NOT or rest in _REQUESTS or rest in _STOP
                or _ERASE_IMPERATIVE.match(rest)):
            return rest
    return word


def _arabic_sentence_asks(sentence: str) -> bool:
    raw, folded = _words(sentence)
    if not raw:
        return False
    names_memory = any(w in _MEMORY_WORDS for w in folded) or any(
        folded[i] in _WHAT and _WHAT_YOU_KNOW.match(folded[i + 1]) for i in range(len(folded) - 1))
    for i, (word, fold) in enumerate(zip(raw, folded, strict=True)):
        before = folded[i - 1] if i else ""
        # "انسه", "إنسى": never after "أنا" (I), nor right after "لا" / "ما"
        # (that is "you forget" misspelt: "لا انسى" is "I don't forget").
        if _FORGET_IMPERATIVE.match(word) and before not in _I and before not in _NOT and before != "انا":
            return True
        if _asked_before(folded, i) and (_YOU_FORGET.match(fold) or fold in _FORGET_NOUNS):
            return True
        if names_memory and (_ERASE_IMPERATIVE.match(fold) or (
                _asked_before(folded, i) and (_YOU_ERASE.match(fold) or fold in _ERASE_NOUNS))):
            return True
        if fold in _STOP and _remembering_after(folded, i):
            return True
        if _YOU_KEEP.match(fold) and _not_before(folded, i):
            return True
    return False


def _asked_before(folded: list[str], i: int) -> bool:
    """A request within the three words before word *i*, fillers aside
    ("أريد منك أن تنسى", "هل يمكنك نسيان")."""
    seen = 0
    for j in range(i - 1, -1, -1):
        if folded[j] in _REQUESTS:
            return True
        if folded[j] in _FILLERS:
            continue
        seen += 1
        if seen >= 2:
            return False
    return False


def _remembering_after(folded: list[str], i: int) -> bool:
    """"stop" then "remembering": "توقف عن تذكر", "بطل تتذكر"."""
    for word in folded[i + 1:i + 3]:
        if word == "عن":
            continue
        return word in ("تذكر", "التذكر", "تتذكر", "تتذكري", "تتذكرين", "تذكري")
    return False


def _not_before(folded: list[str], i: int) -> bool:
    """"لا" / "ما" right before word *i*, or before a request that is ("ما
    أبيك تحفظ هذا"): never a question "ما تحفظ؟" followed by more words is
    told apart -- the request is kept, as a forget already ran."""
    if i and folded[i - 1] in _NOT:
        return True
    return i > 1 and folded[i - 2] in _NOT and folded[i - 1] in _REQUESTS
