"""Does a stored text mention what the user asked to forget, and in which form? One answer.

The memory framework audit's F5 (part D, 2026-11-21) gave "forget everything
that mentions X" one matcher. It read the search fold's text as a substring,
then (the stage 2 sixth review) whole words with every prefixed form forgotten
by default -- and "forget سام" forgot "بسام" and "وسام", "ريم" "كريم", "أمل"
"بشكل كامل", "جود" "عدم وجود", "دينا" "لدينا اجتماع", "علا" "فعلا", "علي"
"لعلي أشوفك بكرة", "حمد" "بحمد الله", "حسن" "لحسن الحظ", "عمر" "توفي بعمر
ثمانين"; "Will" forgot "I will go". A forget is final.

**Only the exact form is forgotten by default** (the recall fixes' xhigh
review, 2026-12-02). Every place a text holds something that may be the
needle is a :class:`Form` of it, and the approval card lists each with its
own example:

* ``exact`` -- the needle as the person wrote it (marks, the stretch and the
  hamza forms of alef aside: they are written or left out freely);
* ``prefixed`` -- with "and"/"so" or a one-letter preposition ("وعمر",
  "لعمر", "بسام": a prefix or a name of its own, the card shows which);
* ``article`` -- with the article added or taken away ("العمر", "the age";
  "للعنود", "to Al-Anoud", whose alef the "ل" drops; "عنود" for "العنود");
* ``spelling`` -- another spelling of the same letters: ى/ي, the Persian ya
  ("علی"), ة/ه ("رحمه" for "رحمة"), Latin accents ("Jose" for "José");
* ``joined`` -- written with or without a space ("عبدالله", "عبد الله");
* ``case`` -- another class of case: small letters ("will" for "Will"),
  or a capital mid-sentence ("Will" for "will": a name, a codeword --
  "ZORBLAXQUINT" and "Zorblaxquint" are one class); ``start`` -- a capital
  that only starts a sentence of a text written in sentences ("^Will": "Will
  you come?" may be the verb), so a capitalised word mid-sentence and one
  at a sentence start are two forms;
* ``attached`` -- inside a handle or a word with digits ("@omar_99", "Omar2");
* ``id`` -- some words of a name or id Kazma keeps (``#omar_khaled``);
* ``other alphabet`` -- the name in the other alphabet, by the name table
  only (``name_alphabets.forget_spellings``: "عمر" for "Omar"), never by
  letters, on a line of its own.

No list says which forms are other words (a closed one was always
incomplete, and kept "علي" while "Ali" was forgotten): every form, the exact
one included, shows up to three examples of itself on the card, so "كامل" in
"بشكل كامل" reads as what it is before anything is approved. Names and ids
match exactly: an id is the needle when its words are the needle's, case
aside (ids are written in small letters); anything less is a form of its
own.

Forget reads with its own folds, never the search fold (which joins ى/ي and
ة/ه and is built to find more): :func:`loose` finds every candidate, keeping
where each letter came from, and :func:`forget_fold` is a form's key, what
the person chooses by. ``tests/test_forget_means_gone.py`` patches the search
fold to raise while a forget by text reads.
"""

from __future__ import annotations

import functools
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from typing import NamedTuple

__all__ = ["KINDS", "MIN_LETTERS", "Form", "Found", "Needle", "forget_fold", "forget_name_fold", "id_key", "look_text",
           "loose", "register", "same_letters"]

#: The marks an Arabic word may or may not carry: harakat, tanwin, shadda,
#: sukun, the dagger alef, Quranic marks.
_ARABIC_MARKS = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭ]")
#: The stretch, the invisible joiners and direction marks, and the spacing
#: modifier letters ("ʿOmar"): none is a letter of the word.
_INVISIBLE = frozenset("\u0640\u200b\u200d\u200e\u200f\u2060\ufeff" + "".join(map(chr, range(0x2B0, 0x300))))
#: The non-joiner sits between two words written without a space.
_ZWNJ = "\u200c"
#: The hamza forms of alef. A bare alef is any of them (the hamza is often
#: left out); two different ones are two words ("آمل", I hope, is not
#: "أمل"; "إمام" is not "أمام").
_HAMZA_ALEFS = frozenset("أإآٱ")
_ALEF = str.maketrans({ch: "ا" for ch in _HAMZA_ALEFS})
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
#: What :func:`loose` reads as one letter: every ya as ي, ta marbuta as ه,
#: the Persian kaf as ك (alef, waw and ya hamza lose the hamza by NFKD).
_LOOSE = str.maketrans({"ى": "ي", "ی": "ي", "ة": "ه", "ۀ": "ه", "ک": "ك", "ٱ": "ا"})


def forget_fold(text: object) -> str:
    """A form's key, what the person chooses by: the text as written, with
    the compatibility forms joined (a presentation form is its letter), the
    Arabic marks, the stretch and the invisible marks out, digits as ASCII
    digits and spaces as one. Case, Latin accents, the hamza of alef,
    ى/ي/ی and ة/ه stay: each makes another form (:func:`same_letters` lets a
    bare alef stand for a hamza one)."""
    plain = unicodedata.normalize("NFKC", str(text or "")).replace(_ZWNJ, " ")
    plain = _ARABIC_MARKS.sub("", plain)
    plain = "".join(ch for ch in plain if ch not in _INVISIBLE)
    return " ".join(plain.translate(_DIGITS).split())


def forget_name_fold(text: object) -> str:
    """:func:`forget_fold` with every hamza form of alef as alef: how the name
    table (``name_alphabets.forget_spellings``) looks a name up -- a lookup,
    never a form's key."""
    return forget_fold(text).translate(_ALEF)


def same_letters(one: str, other: str) -> bool:
    """Whether two keys are one form: the same letters, except that a bare
    alef stands for a hamza form of alef ("امل" is "أمل"), and two different
    hamza forms do not ("آمل" is not "أمل")."""
    if len(one) != len(other):
        return False
    for a, b in zip(one, other, strict=True):
        if a != b and not ({a, b} & {"ا"} and {a, b} - {"ا"} <= _HAMZA_ALEFS):
            return False
    return True


def id_key(value: object, salt: str = "") -> str:
    """The key of a form found in a name or id Kazma keeps: ``#`` and a hash
    of the id, never the id (an entity id is a name made a slug, and the key
    stays in the approval record and on a chat app's card), salted with the
    space (*salt*), as ``forget._entity_sha`` is. The web card shows the id
    itself, read when it is shown; a chat app's card its label
    (:meth:`Needle.label`)."""
    import hashlib

    return "#" + hashlib.sha256(f"{salt}\x1f{value or ''}".encode()).hexdigest()[:8]


def loose(text: object) -> tuple[str, list[int]]:
    """*text* read to find candidates, and for each letter of it where it came
    from in *text*: every mark (Latin accents, harakat, the hamza) out, the
    stretch out, ى/ی/ي as one, ة/ه as one, digits as ASCII, case folded.
    Never a key: two forms it reads alike are two forms (:func:`forget_fold`)."""
    out: list[str] = []
    at: list[int] = []
    for i, ch in enumerate(str(text or "")):
        if ch == _ZWNJ:  # two words written without a space
            out.append(" ")
            at.append(i)
            continue
        for part in unicodedata.normalize("NFKD", ch):
            if unicodedata.combining(part) or part in _INVISIBLE:
                continue
            for folded in part.translate(_LOOSE).translate(_DIGITS).casefold():
                out.append(folded)
                at.append(i)
    return "".join(out), at


@functools.lru_cache(maxsize=1)
def _not_loose() -> dict[int, None]:
    """What :func:`loose` leaves out of a decomposed text, as a translation
    table: every combining character there is, and the invisible ones."""
    import sys

    return {code: None for code in range(sys.maxunicode + 1)
            if unicodedata.combining(chr(code)) or chr(code) in _INVISIBLE}


def _loose_text(text: object) -> str:
    """:func:`loose`'s text without where each letter came from: the same
    steps over the whole text at once, fifty times faster (a 2,000-letter
    turn: 20 microseconds, not a millisecond), for a scan that folds every
    row (``entity_retire``) and :meth:`Needle.maybe`.
    ``tests/test_forgotten_name_said_in_any_spelling.py`` holds it to
    :func:`loose` for every character there is."""
    plain = unicodedata.normalize("NFKD", str(text or "").replace(_ZWNJ, " "))
    return plain.translate(_not_loose()).translate(_LOOSE).translate(_DIGITS).casefold()


def look_text(value: object) -> str:
    """*value* as :meth:`Needle.maybe` reads it: a data fence's own wording
    left out (``prompt_fence.without_fence_wording``), then
    :func:`_loose_text`. Read once, it is asked of many needles
    (:meth:`Needle.maybe_in`)."""
    from kazma_core.safety.prompt_fence import without_fence_wording

    return _loose_text(without_fence_wording(str(value or "")))


#: The fewest letters (or digits) a forget by text takes, read loosely, in
#: either language: "عمر" as "Ali" and "Sam" (§57). "فِي" is two letters,
#: as "ok".
MIN_LETTERS = 3

#: Every kind of form, the exact one first (the card's order).
KINDS = ("exact", "start", "case", "spelling", "joined", "prefixed", "article", "attached", "id", "other alphabet")


class Form(NamedTuple):
    """One way a text writes the needle: its key (:func:`forget_fold` of the
    words as written, ``^`` before an English word whose capital only starts
    a sentence, ``#`` before a name or id Kazma keeps) and its kind
    (:data:`KINDS`)."""

    key: str
    kind: str

    @property
    def default(self) -> bool:
        """Forgotten unless the person says otherwise: the exact form alone."""
        return self.kind == "exact"


class Found(NamedTuple):
    """A form, and where it is in the value as stored (``[start, end)``)."""

    form: Form
    start: int
    end: int


#: What separates the words of an id: anything but a letter, mark or digit.
_ID_WORD_BREAK = re.compile(r"[\W_]+")
#: A letter on either side ends a candidate; a digit, "_" or "@" does not
#: (the candidate is then a form of its own, ``attached``).
_NO_LETTER_BEFORE = r"(?<![^\W\d_])"
_NO_LETTER_AFTER = r"(?![^\W\d_])"
#: What is written before an Arabic word, read loosely: "and"/"so", then a
#: one-letter preposition, the article, or both, or "ل" with the article's
#: alef dropped ("للعمر").
_AR_BEFORE = r"(?P<pre>[وف]?(?:[بك]?ال|لل|[بكل])?)"
#: What ends a sentence: ".", "!", "?", the Arabic "؟" (as
#: ``clause_subject`` and ``episode_text`` read it) or "…" -- then a closing
#: quote or bracket, if any, and space.
_SENTENCE_ENDS = (".", "!", "?", "؟", "…")
_CLOSERS = "\"'”’)]"
#: How far back a sentence end is looked for.
_LOOK_BACK = 12


def _starts_a_sentence(raw: str, at: int) -> bool:
    r"""Whether a sentence starts at *at* in *raw*: nothing but space before
    it, or the end of one -- :data:`_SENTENCE_ENDS` (a closing quote or
    bracket after it) then space, or a line break then nothing but space.
    Read by the characters, not a pattern: ``\n\s*$`` searched over a run
    of line breaks went back over it from each one (the regex sweep)."""
    before = raw[:at]
    if not before.strip():
        return True
    tail = before[-_LOOK_BACK:]
    said = tail.rstrip()
    space = tail[len(said):]
    return bool(space) and ("\n" in space or said.rstrip(_CLOSERS).endswith(_SENTENCE_ENDS))


def _arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" or "\ufb50" <= ch <= "\ufeff" for ch in text)


@dataclass(frozen=True)
class Needle:
    """What the user asked to forget, and which of its forms to forget:
    *chosen* (form keys), or None for the default (:attr:`Form.default`)."""

    text: str
    #: Its exact form's key (:func:`forget_fold`).
    key: str
    #: It read loosely (:func:`loose`), its words one space apart.
    folded: str
    chosen: frozenset[str] | None = None
    #: What an id's key is salted with: the space (:func:`id_key`).
    salt: str = ""
    #: A spelling in the other alphabet, searched as ``other alphabet``.
    other: bool = False

    @classmethod
    def of(cls, text: str, forms: object = None, *, salt: str = "") -> Needle:
        raw = " ".join(str(text or "").split())
        chosen = None if forms is None else frozenset(
            k for k in (_form_key(f) for f in (forms if isinstance(forms, (list, tuple, set, frozenset))
                                               else [forms])) if k)
        return cls(raw, forget_fold(raw), " ".join(loose(raw)[0].split()), chosen, salt)

    def choosing(self, forms: object) -> Needle:
        """This needle with *forms* chosen (None: the default)."""
        return Needle.of(self.text, forms)

    @property
    def letters(self) -> int:
        """How many letters and digits it has, read loosely (:data:`MIN_LETTERS`)."""
        return len(re.findall(r"[^\W_]", self.folded))

    @property
    def is_arabic(self) -> bool:
        return _arabic(self.folded)

    @property
    def words(self) -> tuple[str, ...]:
        """Its words as an id has them (read loosely)."""
        return tuple(w for w in _ID_WORD_BREAK.split(self.folded) if w)

    @functools.cached_property
    def parts(self) -> tuple[str, ...]:
        """The pieces every form holds in this order, on :func:`loose` text,
        with only a space or what an id writes between two of them: the
        needle's words (an Arabic name's article and a compound's two parts
        apart). A text without one of them holds no form."""
        words = self.folded.split()
        if not words or not self.is_arabic:
            return tuple(words)
        first, rest = words[0], words[1:]
        if self._article:
            # "العنود": with the article ("العنود", "بالعنود", "للعنود"), or
            # without it ("عنود", a form of its own).
            first = first[2:]
        for compound in ("عبد", "ابو"):
            if not rest and first.startswith(compound) and len(first) > len(compound) + 1:
                return (compound, first[len(compound):])
        return (first, *rest)

    @functools.cached_property
    def pattern(self) -> re.Pattern[str] | None:
        """Every candidate form, on :func:`loose` text. None for no text."""
        if not self.parts:
            return None
        # Between two words: space, or what an id writes there ("_").
        if not self.is_arabic:
            core = r"[\s\-_]*".join(re.escape(w) for w in self.parts)
            return re.compile(_NO_LETTER_BEFORE + r"(?P<pre>)(?P<word>" + core + ")" + _NO_LETTER_AFTER)
        core = r"[\s_]*".join(re.escape(w) for w in self.parts)
        return re.compile(_NO_LETTER_BEFORE + _AR_BEFORE + r"(?P<word>" + core + ")" + _NO_LETTER_AFTER)

    @functools.cached_property
    def others(self) -> tuple[Needle, ...]:
        """The needle in the other alphabet, by the name table only
        (``name_alphabets.forget_spellings``)."""
        if self.other:
            return ()
        from kazma_core.memory.name_alphabets import forget_spellings

        return tuple(Needle(s, forget_fold(s), " ".join(loose(s)[0].split()), other=True)
                     for s in forget_spellings(self.text))

    def maybe(self, value: object) -> bool:
        """Whether *value* may hold a form of it (a cheap first look). A data
        fence's own wording is not read (``prompt_fence.without_fence_wording``)."""
        if value is None or self.pattern is None:
            return False
        return self.maybe_in(look_text(value))

    def maybe_in(self, text: str) -> bool:
        """:meth:`maybe` on a text :func:`look_text` read (one read, many
        needles). A form is looked for only where the text holds each of its
        :attr:`parts` (a substring test, a microsecond; the pattern costs
        forty to three hundred on a long turn)."""
        if self.pattern is None:
            return False
        return any(n.pattern is not None and all(p in text for p in n.parts) and n.pattern.search(text)
                   for n in (self, *self.others))

    def find(self, value: object, *, prose: bool = True) -> list[Found]:
        """Every form of the needle the text *value* holds, in order, and
        where each is in *value* (the other alphabet's after its own).
        *prose*: the value is written in sentences (a turn, a summary, a
        lesson), so a capital that starts a sentence is a form of its own; a
        value that is not (a fact's value, a name) has no sentences."""
        if value is None or self.pattern is None:
            return []
        from kazma_core.safety.prompt_fence import without_fence_wording

        # A data fence's own wording is Kazma's, never a memory's: a forget
        # reaches the person's words and what a page said, not the fence's
        # preamble ("colleague", "administrator"), which every turn that
        # pasted a page holds (the recheck of aa691b366). Offsets are kept.
        raw = without_fence_wording(str(value))
        text, at = loose(raw)
        out = self._find(raw, text, at, prose)
        for other in self.others:
            out += [Found(Form(f.form.key, "other alphabet"), f.start, f.end)
                    for f in other._find(raw, text, at, prose)]
        return out

    def _find(self, raw: str, text: str, at: list[int], prose: bool) -> list[Found]:
        pattern = self.pattern
        if pattern is None:
            return []
        out = []
        for m in pattern.finditer(text):
            start, end = m.start(), m.end()
            attached = False
            while start > 0 and (text[start - 1] in "_@" or text[start - 1].isdigit()
                                 or (attached and text[start - 1].isalnum())):
                start -= 1
                attached = True
            while end < len(text) and (text[end] == "_" or text[end].isalnum()):
                end += 1
                attached = True
            first, last = at[start], at[end - 1] + 1
            while last < len(raw) and unicodedata.combining(raw[last]):
                last += 1
            key = forget_fold(raw[first:last])
            if attached:
                kind = "exact" if same_letters(key, self.key) else "attached"
            elif self.is_arabic:
                kind = self._kind(key, m.group("pre") or "", m.group("word"))
            else:
                kind, key = self._latin(key, raw, first, prose)
            # Every exact form is one form, under the needle's key -- an
            # Arabic one keeps the hamza it was written with, and the scan
            # reads it against the rest of memory (``forget_by_text.settled``:
            # two different hamza spellings of a bare needle are two forms).
            exact_key = key if self.is_arabic else self.key
            out.append(Found(Form(exact_key if kind == "exact" else key, kind), first, last))
        return out

    def _latin(self, key: str, raw: str, at: int, prose: bool) -> tuple[str, str]:
        """``(kind, key)`` of a Latin form at *at* in *raw*. Case is a form's
        only by its class: small letters ("will"), a capital mid-sentence
        ("Will", "ZORBLAXQUINT": a name or a codeword), or a capital that
        only starts a sentence ("^Will": "Will you come?"). The class the
        needle is written in is the exact form, whatever else of its case.
        Only for words of letters: a codeword with digits or marks
        ("BLUE-HERON-42") is no word, and its case says nothing."""
        if key.casefold() != self.key.casefold():
            def flat(text: str) -> str:
                return re.sub(r"[\s\-_]", "", text.casefold())

            return ("joined" if flat(key) == flat(self.key) else "spelling"), key
        if not all(ch.isalpha() or ch.isspace() for ch in self.key):
            return "exact", self.key
        if prose and key[:1].isupper() and _starts_a_sentence(raw, at):
            return "start", "^" + key
        if (key == key.lower()) == (self.key == self.key.lower()):
            return "exact", self.key
        return "case", key

    def _kind(self, key: str, pre: str, word: str) -> str:
        """What an Arabic form is beside the needle (:data:`KINDS`)."""
        if same_letters(key, self.key):
            return "exact"
        core = self.folded
        has_article = pre.endswith(("ال", "لل"))
        extra = pre[:-2] if pre.endswith("ال") else pre[:-1] if pre.endswith("لل") else pre
        if self._article:
            core = core[2:]
            if not has_article:
                return "article"
        elif has_article:
            return "article"
        if extra:
            return "prefixed"
        return "joined" if word != core and word.replace(" ", "") == core.replace(" ", "") else "spelling"

    @property
    def _article(self) -> bool:
        """Whether the needle is written with the article ("العنود")."""
        first = self.folded.split()[0] if self.folded else ""
        return self.is_arabic and first.startswith("ال") and len(first) > 3

    def find_id(self, value: object, *, name: bool = False) -> list[Found]:
        """The form of the needle the id *value* holds, if any: the exact form
        when its words are the needle's (case aside: ids are written in small
        letters), else ``#<id>`` -- ``spelling`` for the same letters read
        loosely, ``id`` when the needle's words are some of its words, and,
        for a name (*name*), ``other alphabet`` when it is the needle's name
        in the other alphabet (the name table). Kazma's own ids for the
        person and itself are never a mention (*name*)."""
        if value is None or not self.words:
            return []
        raw = str(value)
        if name:
            from kazma_core.memory.entity_protection import is_core_entity

            if is_core_entity(raw):
                return []
        have = tuple(w for w in _ID_WORD_BREAK.split(loose(raw)[0]) if w)
        keyed = " ".join(w for w in _ID_WORD_BREAK.split(forget_fold(raw).casefold()) if w)
        mine = " ".join(w for w in _ID_WORD_BREAK.split(self.key.casefold()) if w)
        tag = id_key(raw, self.salt)
        if same_letters(keyed, mine):
            return [Found(Form(self.key, "exact"), 0, len(raw))]
        if have == self.words:
            return [Found(Form(tag, "spelling"), 0, len(raw))]
        n = len(self.words)
        if any(have[i:i + n] == self.words for i in range(len(have) - n + 1)):
            return [Found(Form(tag, "id"), 0, len(raw))]
        if name and not self.other:
            from kazma_core.memory.name_alphabets import forget_same_name

            if forget_same_name(self.text, raw):
                return [Found(Form(tag, "other alphabet"), 0, len(raw))]
        return []

    def label(self, value: object, form: Form) -> str:
        """What a card shows for a form found in an id or a name: the id when
        it is the needle (or its name in the other alphabet), else its words
        with every word that is not the needle's shown as "…" ("omar_…") --
        nothing the person did not write."""
        raw = str(value or "")
        if form.kind != "id":
            return raw
        mine = set(self.words)
        return re.sub(r"[^\W_]+", lambda m: m.group(0) if loose(m.group(0))[0] in mine else "…", raw)

    def chooses(self, form: Form) -> bool:
        """Whether *form* is forgotten: chosen by the person, or by default."""
        return form.default if self.chosen is None else form.key in self.chosen

    def in_text(self, value: object, *, prose: bool = True) -> bool:
        """True when the text *value* holds a form of it that is forgotten."""
        return any(self.chooses(f.form) for f in self.find(value, prose=prose))


def _form_key(form: object) -> str:
    """A chosen form as the person or the model wrote it, as a key."""
    text = " ".join(str(form or "").split())
    for mark in ("^", "#"):
        if text.startswith(mark):
            return mark + forget_fold(text[1:])
    return forget_fold(text)


def register(conn: sqlite3.Connection, needle: Needle) -> None:
    """``kazma_maybe(value)`` on *conn*: 1 when the value may hold a form of
    *needle* (:meth:`Needle.maybe`), the first look a scan's rows pass
    before every column of them is read in Python."""
    conn.create_function("kazma_maybe", 1, lambda v: int(needle.maybe(v)), deterministic=True)
