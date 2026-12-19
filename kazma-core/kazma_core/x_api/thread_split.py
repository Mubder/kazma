"""Split plain text into editable X drafts without sending or reserving anything."""

from __future__ import annotations

import logging
import re

from kazma_core.x_api.text_length import validate_text

logger = logging.getLogger(__name__)


class SplitRefused(ValueError):
    """The text cannot be split. ``code`` is one of four, which the page words:
    ``too_short``, ``too_many``, ``unbreakable`` or ``invalid_text``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
#: What ends a sentence, in English and in Arabic.
_SENTENCE_END = ".!?؟。！…"


def _label(index: int, count: int, numbering: str) -> str:
    if numbering == "none":
        return ""
    tag = f"{index}/{count} "
    return tag.translate(_ARABIC_DIGITS) if numbering == "arabic" else tag


def whole_sentences(text: str, *, maximum: int) -> str:
    """The whole sentences of *text* that fit in one post, or *text* when not one does."""
    ends = [i + 1 for i, char in enumerate(text)
            if char in _SENTENCE_END + "\n" and (i + 1 == len(text) or text[i + 1].isspace())]
    return next((text[:end].strip() for end in reversed(ends)
                 if validate_text(text[:end].strip(), maximum=maximum).valid), text)


def split_thread(text: str, *, maximum: int, numbering: str) -> list[str]:
    """Use the publication counter and never cut inside a word, URL or emoji.

    Estimate the denominator with one digit, then repeat with two if necessary.
    A third digit is impossible under the thread limit. Prefer sentence and
    paragraph boundaries in the last third of a segment.
    """
    if numbering not in ("none", "latin", "arabic") or not text.strip() or len(text) > 32000:
        raise SplitRefused("invalid_text")
    spans = [m.span() for m in re.finditer(r"\S+", text)]
    for estimate in (9, 25):
        pieces: list[str] = []
        start = 0
        while start < len(spans):
            if len(pieces) >= 25:
                raise SplitRefused("too_many")
            prefix = _label(len(pieces) + 1, estimate, numbering)
            left = spans[start][0]
            # Grow a word window exponentially so no segment repeatedly parses
            # the entire unused tail of a large paste.
            stop, step = start, 1
            while stop < len(spans):
                end = min(len(spans), stop + step)
                if not validate_text(prefix + text[left:spans[end - 1][1]], maximum=maximum).valid:
                    break
                stop, step = end, step * 2
            low, high = stop, min(len(spans), stop + step - 1)
            while low < high:
                mid = (low + high + 1) // 2
                if validate_text(prefix + text[left:spans[mid - 1][1]], maximum=maximum).valid:
                    low = mid
                else:
                    high = mid - 1
            if low == start:
                raise SplitRefused("unbreakable")
            stop = low
            if stop < len(spans):
                for index in range(stop, start + (stop - start) * 2 // 3, -1):
                    right = spans[index - 1][1]
                    if text[right - 1] in _SENTENCE_END or "\n" in text[right:spans[index][0]]:
                        stop = index
                        break
            pieces.append(text[left:spans[stop - 1][1]])
            start = stop
        if len(pieces) < 2:
            raise SplitRefused("too_short")
        if len(pieces) <= estimate or numbering == "none":
            result = [_label(i, len(pieces), numbering) + body for i, body in enumerate(pieces, 1)]
            if all(validate_text(part, maximum=maximum).valid for part in result):
                return result
    raise SplitRefused("invalid_text")
