"""Arabic (and general RTL) text policy — the single home for every transform.

Before this module the codebase held four partial notions of "what Arabic is":
a block regex in :mod:`~kazma_core.documents.profile`, a presentation-form
regex in :mod:`~kazma_core.documents.quality`, a bidi-class probe in
:mod:`~kazma_core.documents.ocr.tesseract`, and a hand-rolled shape/wrap in
:mod:`~kazma_core.documents.rich_render`. They disagreed. Everything Arabic
now routes through the four public operations here:

``direction_of`` / ``has_rtl`` / ``rtl_ratio``
    Direction classification by **Unicode bidi class** (``R``/``AL``), not by
    codepoint block. Covers Hebrew, Syriac, Thaana, N'Ko, Adlam and Arabic
    Extended-B, which a block regex silently missed.

``to_logical``
    Repair an extracted text layer: NFKC folds Arabic Presentation Forms-A/B
    (``U+FB50–FDFF`` / ``U+FE70–FEFF``) and the lam-alef ligatures back to
    logical base letters, and explicit bidi controls are dropped. A legacy
    "visual glyph dump" PDF becomes searchable text without an OCR round trip.

``fold_for_search``
    The search normal form: NFKC, harakat/tatweel removal, alef-hamza /
    taa-marbuta / alef-maqsura / hamza-carrier folding, and Arabic-Indic and
    Eastern Arabic-Indic digits mapped to ASCII. Applied at BOTH index time
    and query time — a fold applied to only one side is worse than none.

``shape_spans``
    Paragraph-level shaping for visual drawing engines (ReportLab). The
    Unicode BiDi algorithm is defined over a *paragraph*; shaping each styled
    markdown span on its own reorders each piece internally and then emits the
    pieces in logical order, so the sentence reads inside-out and words jam at
    every style boundary. ``shape_spans`` resolves embedding levels once over
    the whole paragraph, splits the styled spans at level boundaries, applies
    the UBA rule L2 reordering to those segments, and only then reshapes each
    one. Style survives the reorder because it rides on the segment.

Word (DOCX) and browsers do their own shaping; they must never call into the
shaping half of this module. They may still use the classification and folding
halves, which are engine-independent.
"""

from __future__ import annotations

import functools
import logging
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "Direction",
    "ShapedSegment",
    "direction_of",
    "first_strong",
    "has_rtl",
    "rtl_ratio",
    "is_rtl_dominant",
    "spelling_pattern",
    "to_logical",
    "fold_for_search",
    "fold_keeping_word_ends",
    "folded_otherwise",
    "strip_bidi_controls",
    "isolate_ltr_runs",
    "script_runs",
    "shape_spans",
    "shape_text",
    "shaping_available",
    "to_arabic_numerals",
    "visual_order",
    "number_in_logical_order",
    "arabic_number_separators",
    "ARABIC_DECIMAL_SEPARATOR",
    "ARABIC_THOUSANDS_SEPARATOR",
    "PRESENTATION_FORMS_RE",
]

Direction = str  # "ltr" | "rtl"

# ── character classes ────────────────────────────────────────────────────

# Explicit bidi formatting controls. They carry no content and corrupt both
# search folding and the shaping pipeline's index alignment.
#
# Written as escapes, not literals. As literal characters these twelve are
# invisible in every editor, so the line could not be read as written and
# bandit flagged the file under B613 (Trojan Source) -- the one rule you
# never want to suppress, because suppressing it is how a real one hides.
# Same twelve codepoints, now legible:
#   U+200E/200F LRM/RLM, U+061C ALM, U+202A-202E embeddings+overrides,
#   U+2066-2069 isolates.
_BIDI_CONTROLS = "\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_BIDI_CONTROL_RE = re.compile(f"[{_BIDI_CONTROLS}]")

# Arabic Presentation Forms-A/B — what a "visual glyph dump" extractor emits.
PRESENTATION_FORMS_RE = re.compile(r"[ﭐ-﷿ﹰ-﻿]")

# Harakat (short vowels), Quranic annotation marks, and the superscript alef.
# All are Unicode category Mn, so SQLite's unicode61 tokenizer treats them as
# separators and shatters a vocalized word into individual letters.
_HARAKAT_RE = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")

_TATWEEL = "ـ"  # kashida — pure justification filler, never semantic

# Orthographic variants that must collapse for search. A user typing "احمد"
# must find "أحمد"; a document set using "المكتبه" must be found by "المكتبة".
_SEARCH_FOLD_MAP = {
    "آ": "ا",  # آ alef madda      → ا
    "أ": "ا",  # أ alef hamza above→ ا
    "إ": "ا",  # إ alef hamza below→ ا
    "ٱ": "ا",  # ٱ alef wasla      → ا
    "ى": "ي",  # ى alef maqsura    → ي
    "ة": "ه",  # ة taa marbuta     → ه
    "ؤ": "و",  # ؤ waw hamza       → و
    "ئ": "ي",  # ئ yeh hamza       → ي
    "ك": "ك",  # ك keheh normalised below
    "ک": "ك",  # ک farsi keheh     → ك
    "ی": "ي",  # ی farsi yeh       → ي
    "ھ": "ه",  # ھ heh doachashmee → ه
}

# Arabic-Indic (٠-٩) and Eastern Arabic-Indic (۰-۹) digits.
_ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
_EASTERN_INDIC = "۰۱۲۳۴۵۶۷۸۹"
_DIGIT_FOLD = {ord(c): str(i) for i, c in enumerate(_ARABIC_INDIC)}
_DIGIT_FOLD.update({ord(c): str(i) for i, c in enumerate(_EASTERN_INDIC)})
_ASCII_TO_ARABIC = {ord(str(i)): _ARABIC_INDIC[i] for i in range(10)}

_SEARCH_TRANSLATE = {ord(k): v for k, v in _SEARCH_FOLD_MAP.items()}
_SEARCH_TRANSLATE.update(_DIGIT_FOLD)
_SEARCH_TRANSLATE[ord(_TATWEEL)] = None  # type: ignore[assignment]
for _c in _BIDI_CONTROLS:
    _SEARCH_TRANSLATE[ord(_c)] = None  # type: ignore[assignment]

_WS_RE = re.compile(r"\s+")


# ── classification (bidi-class based, never a codepoint block) ────────────


def _is_strong_rtl(char: str) -> bool:
    return unicodedata.bidirectional(char) in ("R", "AL")


def _is_strong_ltr(char: str) -> bool:
    return unicodedata.bidirectional(char) == "L"


def has_rtl(text: str) -> bool:
    """True when *text* contains any strong right-to-left character."""
    return any(_is_strong_rtl(c) for c in text or "")


def first_strong(text: str) -> Direction | None:
    """Direction of the first strong character, or ``None`` if there is none.

    ``None`` is the meaningful case: a divider rule, a bare number, a date or
    an empty line has no direction of its own and must inherit the document's
    rather than defaulting to LTR.
    """
    for char in text or "":
        if _is_strong_rtl(char):
            return "rtl"
        if _is_strong_ltr(char):
            return "ltr"
    return None


def rtl_ratio(text: str) -> float:
    """Fraction of *strong directional* characters that are RTL.

    Combining marks (``Mn``) and digits are excluded from the denominator:
    counting harakat as letters inflated the ratio on vocalized Arabic, and
    counting Arabic-Indic digits inflated it on numeric tables.
    """
    if not text:
        return 0.0
    strong = [c for c in text if _is_strong_rtl(c) or _is_strong_ltr(c)]
    if not strong:
        return 0.0
    return sum(1 for c in strong if _is_strong_rtl(c)) / len(strong)


def is_rtl_dominant(text: str, *, threshold: float = 0.35) -> bool:
    """True when RTL text dominates enough to drive the page layout.

    Deliberately has **no** "any RTL character near the start" escape hatch.
    The previous ``or _AR_RE.search(text[:200])`` clause made ``threshold``
    dead code and flipped an English report to RTL — reversed table columns,
    Arabic chrome and all — because a product name appeared in the first
    paragraph.
    """
    return bool(text) and has_rtl(text) and rtl_ratio(text) >= threshold


def direction_of(text: str, *, threshold: float = 0.35) -> Direction:
    """Resolve paragraph direction the way ``dir=auto`` and the UBA do.

    First-strong wins when it agrees with a non-trivial share of the text;
    otherwise the ratio decides. This keeps a mostly-Arabic document RTL even
    when it opens with a Latin heading, and keeps a mostly-English document
    LTR even when it opens with an Arabic quotation.
    """
    if not text:
        return "ltr"
    ratio = rtl_ratio(text)
    for char in text:
        if _is_strong_rtl(char):
            return "rtl" if ratio >= threshold * 0.5 else "ltr"
        if _is_strong_ltr(char):
            return "rtl" if ratio >= (1.0 - threshold) else "ltr"
    return "rtl" if ratio >= threshold else "ltr"


# ── repair / folding ─────────────────────────────────────────────────────


def strip_bidi_controls(text: str) -> str:
    """Remove explicit bidi formatting controls (LRM/RLM/isolates/embeds)."""
    return _BIDI_CONTROL_RE.sub("", text or "")


_LRM = "\u200e"
_ISOLATE_RE = re.compile("[\u2066-\u2069]")
#: Bidi classes a left-to-right run may carry between its strong characters.
_LTR_RUN_INNER = frozenset({"L", "EN", "ES", "ET", "CS", "ON", "WS", "NSM", "BN"})
#: Classes a run may start and end on (a strong letter or a digit).
_LTR_RUN_EDGE = frozenset({"L", "EN"})


#: Sentence punctuation that belongs to the left-to-right run it follows.
_LTR_TRAILING_PUNCT = frozenset(".!?,;:")


def script_runs(text: str, *, rtl: bool) -> list[tuple[str, bool]]:
    """Split *text* into runs of one script: ``[(text, is_rtl), ...]``.

    PowerPoint lays a run out by its language (``a:rPr/@lang``): a single
    run holding both Arabic and English drew its spaces on the wrong side of
    the Arabic words as ``en-US`` and moved the full stop of an English
    sentence as ``ar-SA`` (measured in PowerPoint, 2026-11-11). PowerPoint's
    own runs follow the keyboard, one language each, and split so they lay
    out right. A letter takes its script (bidi class R/AL or L); a neutral
    -- space, digit, punctuation, mark -- the script of the letters on both
    sides when they agree, else the paragraph's (*rtl*): the bidi
    algorithm's own rule for neutrals (N1, N2).
    """
    if not text:
        return []
    sides: list[bool | None] = [
        True if _is_strong_rtl(c) else False if _is_strong_ltr(c) else None for c in text
    ]
    n = len(text)
    i = 0
    while i < n:
        if sides[i] is not None:
            i += 1
            continue
        j = i
        while j < n and sides[j] is None:
            j += 1
        before = sides[i - 1] if i > 0 else None
        after = sides[j] if j < n else None
        side = before if before is not None and before == after else rtl
        for k in range(i, j):
            sides[k] = side
        i = j
    runs: list[tuple[str, bool]] = []
    start = 0
    for k in range(1, n + 1):
        if k == n or sides[k] != sides[start]:
            runs.append((text[start:k], bool(sides[start])))
            start = k
    return runs


def isolate_ltr_runs(text: str) -> str:
    """In right-to-left text, mark each left-to-right run that holds a Latin
    letter with LRM on both sides.

    A run is a stretch of Latin letters and European digits with the
    separators between them ("10 · 2026-10-05 — 15:15 UTC · 2107127443748266448"),
    up to the next right-to-left letter. Without the isolate the digits
    before the Latin word are Arabic numbers to the bidi algorithm (rule W2)
    and the run's groups came out in reverse order around it (live
    2026-10-18, a deleted tweet's heading in a tweet archive). A run of
    digits alone is left to that convention: a date reads right to left
    there, and Kazma's readers expect it. Text with no right-to-left letter,
    and text already marked, is returned as it is.

    LRM, not the isolates LRI ... PDI: the strong mark before the run makes
    its digits left to right (rule W7) and its separators with them, which is
    the isolate's effect for these runs. The DOCX engine draws each mark in
    a face that has its glyph (``fonts.direction_mark_family``): the bundled
    Plex has none, LibreOffice drew the isolates with its space glyph, and
    the PDF's text map then named every space of the bold face U+2066
    (live 2026-10-18: spaces gone from copied text and the reader failing).
    """
    if not text or not has_rtl(text) or _LRM in text:
        return text
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        # "@KazmaAI", "#Kazma", "$5", "+3", "-5": the sign belongs to the run
        # it touches ("(+3)" drew as "(3+)").
        nxt = unicodedata.bidirectional(text[i + 1]) if i + 1 < n else ""
        attached = ((text[i] in "@#$" and nxt in _LTR_RUN_EDGE)
                    or (text[i] in "+-\u2212" and nxt == "EN"))
        if not attached and unicodedata.bidirectional(text[i]) not in _LTR_RUN_EDGE:
            out.append(text[i])
            i += 1
            continue
        j = i
        last_edge = i
        while j < n:
            cls = unicodedata.bidirectional(text[j])
            if cls in _LTR_RUN_EDGE:
                last_edge = j
            elif cls not in _LTR_RUN_INNER or text[j] == "\n":
                break
            j += 1
        run = text[i:last_edge + 1]
        # Only a run holding a Latin letter. A number alone keeps the Arabic
        # convention (rule W2: "في 2026-09-30" draws "30-09-2026", read right
        # to left as the date): Word draws it so, and Kazma's PDF and OCR
        # readers read it back by that rule (parsers/pdf_rtl).
        if any(unicodedata.bidirectional(c) == "L" for c in run):
            # The sentence's own punctuation, right after its last letter,
            # is the sentence's: left outside, an English sentence ending an
            # Arabic paragraph drew its full stop on the far side of the
            # next line (".long-term ...", live 2026-10-20).
            end = last_edge + 1
            while end < n and text[end] in _LTR_TRAILING_PUNCT:
                end += 1
            run = text[i:end]
            last_edge = end - 1
            out.append(_LRM + run + _LRM)
        else:
            out.append(run)
        i = last_edge + 1
    return "".join(out)


def to_logical(text: str) -> str:
    """Repair an extracted text layer into logical-order base letters.

    NFKC decomposes Arabic Presentation Forms-A/B — the joining forms and the
    lam-alef ligatures a visual-dump extractor emits — back to their base
    letters, so the text becomes searchable, chunkable and re-renderable.

    This does **not** repair *ordering*: an extractor that also reverses the
    character stream still needs OCR. Callers should re-measure
    :func:`~kazma_core.documents.quality.presentation_form_ratio` afterwards
    and only escalate to OCR for pages that are still bad.
    """
    if not text:
        return text
    if not PRESENTATION_FORMS_RE.search(text) and not _BIDI_CONTROL_RE.search(text):
        return text
    return strip_bidi_controls(unicodedata.normalize("NFKC", text))


def fold_for_search(text: str) -> str:
    """The search normal form. Apply at index time AND at query time.

    NFKC → drop harakat/tatweel/bidi controls → fold alef-hamza, taa-marbuta,
    alef-maqsura, hamza carriers and the Farsi/Urdu letter variants → map
    Arabic-Indic and Eastern Arabic-Indic digits to ASCII → collapse
    whitespace → casefold (a no-op for Arabic, correct for the Latin that
    shares the field).
    """
    return _fold_stable(text, _SEARCH_TRANSLATE)


def _fold_stable(text: str, table: dict[int, Any]) -> str:
    if not text:
        return ""
    folded = _fold_once(text, table)
    # Folded until stable: a fold of a fold is the fold. Removing a mark can
    # leave two characters NFKC then composes, so one pass was not a fixed
    # point -- "a" + tatweel + combining acute folded to "á", and again
    # to "á" -- and the index and the query fold separately (found by
    # fuzz/fuzz_arabic_text.py, 2026-11-16).
    for _ in range(4):
        again = _fold_once(folded, table)
        if again == folded:
            break
        folded = again
    return folded


def _fold_once(text: str, table: dict[int, Any]) -> str:
    folded = unicodedata.normalize("NFKC", text)
    folded = _HARAKAT_RE.sub("", folded)
    folded = folded.translate(table)
    return _WS_RE.sub(" ", folded).strip().casefold()


#: Keep hamza and madda, and the alef maqsura and taa marbuta that
#: :func:`fold_keeping_word_ends` folds inside a word only.
_LIGHT_TRANSLATE = {k: v for k, v in _SEARCH_TRANSLATE.items() if chr(k) not in "ىةأإآؤئ"}
#: Alef maqsura or taa marbuta inside a word, where neither ends one.
_INNER_ENDS_RE = re.compile(r"[ىة](?=\w)")


def fold_keeping_word_ends(text: str) -> str:
    """:func:`fold_for_search`, preserving hamza and madda. A final ى stays apart
    from ي and ة apart from ه: the search fold makes "على" (on) the name
    "علي", "مني" (from me) the name "منى", "رحمه" (his mercy) the name "رحمة".

    For telling one-word values apart, never for search: an index and its
    query fold with :func:`fold_for_search`, and the search fold of this
    fold is the search fold (2026-12: a name planted by outside text was
    held by the user's "على")."""
    folded = _fold_stable(text, _LIGHT_TRANSLATE)
    return _INNER_ENDS_RE.sub(lambda m: "ي" if m.group(0) == "ى" else "ه", folded)


# Where the characters that fold are: the Arabic blocks, their presentation
# forms, and the marks a fold takes out (the bidi controls among them); and
# the Greek letters, whose final sigma folds to the sigma.
_SPELLED_IN = (
    (0x370, 0x3FF), (0x600, 0x6FF), (0x750, 0x77F), (0x8A0, 0x8FF), (0x2000, 0x206F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF),
)
# The joined letters a person or a PDF writes as one character. The typographic
# ligatures of Presentation Forms-A ("ﱁ" for two letters) are not among
# them: a font draws those from the letters, nobody types them.
_JOINED = ("الله", "لا")


@functools.lru_cache(maxsize=1)
def _spellings() -> tuple[str, dict[str, str]]:
    """What :func:`fold_for_search` reads as nothing, and as each letter
    (and each of :data:`_JOINED`): asked of the fold itself, so this table
    cannot disagree with it."""
    removed: list[str] = []
    of: dict[str, list[str]] = {}
    for first, last in _SPELLED_IN:
        for point in range(first, last + 1):
            char = chr(point)
            # Between two letters, as it stands in a word: alone, a space the
            # fold trims would read as nothing.
            inside = fold_for_search(f"ب{char}ب")[1:-1]
            if not inside:
                removed.append(char)
            elif (len(inside) == 1 and inside != char) or inside in _JOINED:
                of.setdefault(inside, []).append(char)
    return "".join(removed), {letter: "".join(chars) for letter, chars in of.items()}


@functools.lru_cache(maxsize=512)
def spelling_pattern(term: str) -> str:
    """A regular expression for the written forms of *term*: what
    :func:`fold_for_search` folds to the same letters, but for the few
    :func:`folded_otherwise` names.

    For a text too long to fold (a whole chat, in SQL or not): the pattern is
    read where the text lies -- Python's ``re`` and Postgres' ``~`` both take
    it -- and is linear. A hit is confirmed with the fold. "" for a term the
    fold reads as nothing.
    """
    removed, of = _spellings()
    marks = f"[{removed}]*"
    folded = fold_for_search(term)
    if not folded:
        return ""
    letters = [_written(c) for c in folded]
    # A term may begin or end inside a joined lam-alef.
    lam, alef = _JOINED[1]
    if folded[0] == alef:
        letters[0] = f"(?:{letters[0]}|[{of[_JOINED[1]]}])"
    if folded[-1] == lam:
        letters[-1] = f"(?:{letters[-1]}|[{of[_JOINED[1]]}])"
    parts: list[str] = []
    at = 0
    while at < len(folded):
        joined = next((j for j in _JOINED if folded.startswith(j, at)), "")
        end = at + (len(joined) or 1)
        one = marks.join(letters[at:end])
        parts.append(f"(?:{one}|[{of[joined]}])" if joined else one)
        at = end
    return marks.join(parts)


#: The end of the CJK compatibility ideographs, the last that fold.
_WRITTEN_TO = 0x2FA20
#: The old scripts and the styled letters beyond the first plane, up to the
#: emoji: one range, whole. A class of their single runs reads 8 MB a second.
_BEYOND = (0x10000, 0x1F2FF)


@functools.lru_cache(maxsize=1)
def folded_otherwise() -> str:
    """A character class (Python's ``re`` and Postgres' ``~``) of what
    :func:`spelling_pattern` does not read and :func:`fold_for_search` does: a
    letter written as another ("ﬁ", "ß", the final "ς", "２", "ﷺ") and a mark
    that joins the letter before it ("e" and an accent). A text without one is
    read by the patterns alone; a word with one is folded. Asked of the fold,
    as :func:`_spellings` is."""
    joining = {chr(c) for c in (*range(0x1161, 0x1176), *range(0x11A8, 0x11C3))}  # Hangul, decomposed
    odd: list[int] = []
    for point in range(0x80, _WRITTEN_TO):
        char = chr(point)
        parts = unicodedata.decomposition(char).split()
        if len(parts) == 2 and not parts[0].startswith("<"):
            joining.add(chr(int(parts[1], 16)))
    removed, _of = _spellings()
    for point in range(0x80, _WRITTEN_TO):
        char = chr(point)
        joins = char in joining or (unicodedata.combining(char) and char not in removed)
        if joins or _BEYOND[0] <= point <= _BEYOND[1]:
            odd.append(point)
        elif unicodedata.normalize("NFKC", char) != char or char.casefold() != char.lower() or len(char.lower()) > 1:
            folded = fold_for_search(f"ب{char}ب")[1:-1]
            alone = len(folded) == 1 and char in _forms(folded)
            if not alone and (char.isalnum() or any(c.isalnum() for c in folded)):
                odd.append(point)
    runs: list[list[int]] = []
    for point in odd:
        if runs and point == runs[-1][1] + 1:
            runs[-1][1] = point
        else:
            runs.append([point, point])
    return "[" + "".join(chr(a) if a == b else f"{chr(a)}-{chr(b)}" for a, b in runs) + "]"


def _forms(letter: str) -> set[str]:
    """What :func:`spelling_pattern` reads as one folded character."""
    _removed, of = _spellings()
    return {letter, *of.get(letter, ""), *(c for c in (letter.upper(), letter.lower()) if len(c) == 1)}


def _written(letter: str) -> str:
    """One folded character, as a class of what folds to it."""
    forms = _forms(letter)
    inside = "".join(sorted(forms))
    if len(forms) > 1:
        return f"[{inside}]"
    return letter if letter.isalnum() else "\\" + letter


def to_arabic_numerals(text: str) -> str:
    """Render ASCII digits as Arabic-Indic (٠-٩) for Arabic document chrome."""
    return (text or "").translate(_ASCII_TO_ARABIC)


# ── paragraph-level shaping for visual (ReportLab) engines ───────────────


@dataclass(frozen=True, slots=True)
class ShapedSegment:
    """One visually-ordered, already-reshaped run of text plus its style."""

    text: str
    style: Any
    level: int

    @property
    def rtl(self) -> bool:
        return self.level % 2 == 1


def _resolve_levels(text: str, base_dir: str) -> list[int]:
    """Per-character bidi embedding levels for *text* under *base_dir*.

    Runs the reference pipeline from ``python-bidi`` up to (but not
    including) the reordering step, so we keep a 1:1 character↔level map that
    style spans can be split against. Falls back to a flat base level when the
    library is unavailable or its internals move.
    """
    base_level = 1 if base_dir == "R" else 0
    try:
        from bidi import algorithm as _bidi

        storage = _bidi.get_empty_storage()
        storage["base_level"] = base_level
        storage["base_dir"] = base_dir
        _bidi.get_embedding_levels(text, storage, False, False)
        _bidi.explicit_embed_and_overrides(storage, False)
        _bidi.resolve_weak_types(storage, False)
        _bidi.resolve_neutral_types(storage, False)
        _bidi.resolve_implicit_levels(storage, False)
        chars = storage["chars"]
        if len(chars) == len(text):
            return [int(c["level"]) for c in chars]
        logger.debug("[arabic] bidi pipeline changed length; using flat levels")
    except Exception:  # pragma: no cover - defensive, exercised by the fallback test
        logger.debug("[arabic] bidi level resolution unavailable", exc_info=True)
    return [base_level] * len(text)


def _reorder_l2(segments: list[ShapedSegment]) -> list[ShapedSegment]:
    """UBA rule L2 over level-uniform segments.

    "From the highest level down to the lowest odd level, reverse any
    contiguous sequence of characters at that level or higher." Applied to
    segments rather than characters, which is equivalent when every segment
    holds a single level.
    """
    if not segments:
        return segments
    levels = [s.level for s in segments]
    highest = max(levels)
    lowest_odd = min((lv for lv in levels if lv % 2), default=highest + 1)
    ordered = list(segments)
    for level in range(highest, lowest_odd - 1, -1):
        start: int | None = None
        for index in range(len(ordered) + 1):
            at_or_above = index < len(ordered) and ordered[index].level >= level
            if at_or_above and start is None:
                start = index
            elif not at_or_above and start is not None:
                ordered[start:index] = reversed(ordered[start:index])
                start = None
    return ordered


_NUMBER_PART = "[0-9\u0660-\u0669\u06f0-\u06f9]+(?:[.,:/\u066b\u066c][0-9\u0660-\u0669\u06f0-\u06f9]+)*"
_SEPARATED_NUMBER_RE = re.compile(rf"^{_NUMBER_PART}(?:[-+]{_NUMBER_PART})+$")


def number_in_logical_order(drawn: str, preceding: str) -> str:
    """A number token read left to right off a line (an OCR word), in
    logical order, given the text that comes before it in its paragraph.

    After Arabic letters the bidi algorithm reads digits as Arabic numbers
    (rule W2) and does not join them across "-" or "+" (W4): "2026-09-30"
    is drawn "30-09-2026", and a reader that reads the token left to right
    returns its parts reversed. Those are put back; a number after Latin
    letters, or at the start (joined, drawn as written), a number whose parts
    are joined by "/ , . :" (joined either way) and anything that is not a
    separated number are returned unchanged.
    """
    start = 0
    while start < len(drawn) and unicodedata.bidirectional(drawn[start]) not in {"EN", "AN"}:
        start += 1
    end = len(drawn)
    while end > start and unicodedata.bidirectional(drawn[end - 1]) not in {"EN", "AN"}:
        end -= 1
    core = drawn[start:end]
    if not core or not _SEPARATED_NUMBER_RE.match(core):
        return drawn
    context = next(
        (kind for kind in (unicodedata.bidirectional(c) for c in reversed(preceding))
         if kind in {"L", "R", "AL"}),
        None,
    )
    if context != "AL":
        return drawn
    parts = re.split(r"([-+])", core)
    numbers, separators = parts[0::2], parts[1::2]
    rebuilt = [numbers[-1]]
    for number, separator in zip(reversed(numbers[:-1]), reversed(separators), strict=True):
        rebuilt.extend((separator, number))
    return drawn[:start] + "".join(rebuilt) + drawn[end:]


ARABIC_DECIMAL_SEPARATOR = "\u066b"
ARABIC_THOUSANDS_SEPARATOR = "\u066c"
_INDIC_DIGIT_RANGES = "\u0660-\u0669\u06f0-\u06f9"
# A run of Arabic-Indic digits joined by ASCII "," or "." -- the whole run:
# no digit or separator-and-digit of any script on either side.
_STAND_IN_NUMBER_RE = re.compile(
    rf"(?<![0-9{_INDIC_DIGIT_RANGES}.,])[{_INDIC_DIGIT_RANGES}]+(?:[.,][{_INDIC_DIGIT_RANGES}]+)+"
    rf"(?![0-9{_INDIC_DIGIT_RANGES}]|[.,][0-9{_INDIC_DIGIT_RANGES}])"
)


def _number_separators(match: re.Match[str]) -> str:
    token = match.group(0)
    groups = re.split(r"[.,]", token)
    head, inner, last = groups[0], groups[1:-1], groups[-1]
    if inner and (len(head) > 3 or any(len(group) != 3 for group in inner)):
        return token  # not one grouped number: a date, a version, a list
    if len(last) == 3:
        return token  # thousands or three decimals: not decidable, kept as read
    return ARABIC_THOUSANDS_SEPARATOR.join([head, *inner]) + ARABIC_DECIMAL_SEPARATOR + last


def arabic_number_separators(text: str) -> str:
    """An OCR reading's numbers in Arabic-Indic digits with Arabic separators.

    No recognizer Kazma reads numbers with can write the Arabic decimal
    separator ``٫`` or thousands separator ``٬`` (EasyOCR ``arabic_g1`` and
    Tesseract ``ara`` have neither in their character sets): each writes the
    nearest mark it has, an ASCII "," or ".". Between Arabic-Indic digits
    that mark is never the page's, so it is put back by the grammar of a
    number, which holds whatever mark was read:

    * a thousands group is exactly three digits, so a separator followed by
      a group of any other length is the decimal separator ``٫`` -- and only
      the last separator of a number can be that;
    * a separator followed by three digits AND by another separator is a
      thousands separator ``٬`` (a number has one decimal separator, last);
    * the last separator before exactly three digits stays as read, and so
      does the whole number: ``١٢,٣٤٥`` is twelve thousand or twelve point
      three four five -- a Kuwaiti dinar has three decimal places (fils) --
      and a guess would change the value a thousandfold;
    * a run whose inner groups are not three digits (a date such as
      ``٣٠.٠٩.٢٠٢٦``, a version, a list) is not one number and stays as read.

    European digits are left alone: "99.95" in Arabic text is written with
    the European marks. Only for OCR readings: a text layer's characters are
    the page's own.
    """
    if not text or not any("\u0660" <= c <= "\u0669" or "\u06f0" <= c <= "\u06f9" for c in text):
        return text
    return _STAND_IN_NUMBER_RE.sub(_number_separators, text)


def visual_order(text: str, base_dir: str) -> str | None:
    """The order the Unicode bidi algorithm draws *text* in, left to right,
    under paragraph direction *base_dir* ("R"/"L"); ``None`` when the
    algorithm is unavailable. Characters, not shapes: no reshaping.

    The PDF reader (``parsers/pdf_rtl``) asks it which logical reading of a
    drawn line a conforming renderer would have drawn that way.
    """
    try:
        from bidi.algorithm import get_display
    except ImportError:
        return None
    # python-bidi has no isolates ("LRI not allowed here"): a PDF whose text
    # layer holds one failed the reading of its whole page.
    text = _ISOLATE_RE.sub("", text)
    return str(get_display(text, base_dir="R" if base_dir == "R" else "L"))


def shaping_available() -> bool:
    """True when the libraries a visual engine needs for Arabic are installed.

    The one place that knows which libraries those are — engines ask here
    instead of importing ``arabic_reshaper`` / ``bidi`` themselves.
    """
    try:
        import arabic_reshaper  # noqa: F401
        from bidi.algorithm import get_display  # noqa: F401
    except ImportError:
        return False
    return True


@functools.lru_cache(maxsize=1)
def _shared_reshaper() -> Any:
    """The one ``ArabicReshaper`` for the process.

    Building one reads its configuration and, on first use, compiles a
    regex over every ligature. ``_reshape`` used to build a fresh reshaper
    per call, and line wrapping shapes each candidate line: 130,123
    constructions were 96% of ``tests/test_document_layout.py``'s 112s, and
    on the slower CI runner one PDF test outlived its 120s timeout
    (2026-09-25). ``reshape`` keeps no per-call state, so one instance
    serves every thread.
    """
    import arabic_reshaper

    return arabic_reshaper.ArabicReshaper(
        configuration={"delete_harakat": False, "support_ligatures": True}
    )


def _reshape(text: str) -> str:
    """Apply Arabic joining forms (no bidi reordering)."""
    if not text or not has_rtl(text):
        return text
    try:
        import arabic_reshaper  # noqa: F401 — availability probe
    except ImportError:
        return text
    try:
        return _shared_reshaper().reshape(text)
    except Exception:  # pragma: no cover - defensive
        logger.debug("[arabic] reshape failed", exc_info=True)
        return text


def shape_spans(
    spans: Sequence[tuple[str, Any]],
    *,
    base_dir: Direction | None = None,
) -> list[ShapedSegment]:
    """Shape a styled paragraph as ONE bidi paragraph.

    *spans* is the paragraph in **logical** order as ``(text, style)`` pairs,
    where ``style`` is any opaque marker the caller uses to re-apply markup
    (``"b"``, ``"i"``, a tuple, ``None`` for plain). The returned segments are
    in **visual** order, already reshaped, each still carrying the style of the
    span it came from — so a caller can wrap them in ``<b>``/``<i>``/``<font>``
    and concatenate them left to right for a visual drawing engine.

    Segments are split wherever the embedding level changes, which is exactly
    where a Latin word, a number or a bracket sits inside Arabic text.
    """
    pairs = [(str(t or ""), s) for t, s in spans if str(t or "")]
    if not pairs:
        return []
    logical = "".join(t for t, _ in pairs)
    if not has_rtl(logical):
        # No RTL anywhere: nothing to reorder and nothing to reshape.
        return [ShapedSegment(text=t, style=s, level=0) for t, s in pairs]

    direction = base_dir or direction_of(logical)
    base = "R" if direction == "rtl" else "L"
    levels = _resolve_levels(logical, base)

    # Split the styled spans at every embedding-level change.
    segments: list[ShapedSegment] = []
    cursor = 0
    for text, style in pairs:
        start = 0
        for offset in range(1, len(text) + 1):
            boundary = offset == len(text) or levels[cursor + offset] != levels[cursor + start]
            if boundary:
                chunk = text[start:offset]
                if chunk:
                    segments.append(
                        ShapedSegment(chunk, style, int(levels[cursor + start]))
                    )
                start = offset
        cursor += len(text)

    ordered = _reorder_l2(segments)
    out: list[ShapedSegment] = []
    for seg in ordered:
        shaped = _reshape(seg.text)
        # Within a level-uniform run the bidi algorithm's reordering reduces to
        # a reversal for odd (RTL) levels.
        visual = shaped[::-1] if seg.rtl else shaped
        out.append(ShapedSegment(visual, seg.style, seg.level))
    return out


def shape_text(text: str, *, base_dir: Direction | None = None) -> str:
    """Shape an unstyled paragraph for a visual engine (convenience wrapper)."""
    return "".join(seg.text for seg in shape_spans([(text, None)], base_dir=base_dir))


def iter_style_runs(segments: Iterable[ShapedSegment]) -> list[tuple[str, Any]]:
    """Merge adjacent visual segments that share a style, preserving order."""
    merged: list[list[Any]] = []
    for seg in segments:
        if merged and merged[-1][1] == seg.style:
            merged[-1][0] += seg.text
        else:
            merged.append([seg.text, seg.style])
    return [(text, style) for text, style in merged]
