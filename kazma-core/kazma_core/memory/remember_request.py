"""Is the user asking Kazma to remember something? In English or in Arabic.

A turn that says "remember this" goes straight to the recall tier
(``dual_write.episode_row``) and counts as a durable cue for fact extraction
(``belief_extractor.is_filler_turn``); a ``memory_store`` note is the user's
own (``user_explicit``) only when the user's words ask for it
(``provenance.agent_write_source``). Both read only English phrases until
2026-09-27 (plan W4): "تذكر أن اجتماعي يوم الثلاثاء" was treated like small
talk.

Arabic is compared folded (``documents.arabic.fold_for_search``: harakat,
hamza forms, taa marbuta and alef maqsura do not matter) and as whole words,
with an optional "and"/"so" prefix: "تذكرة" (a ticket) is not "تذكر".

**A request opens its clause** (2026-12). "تذكر" is also "you remember" and
"she mentions", "احفظ" also "I memorise", "لا تنسى" also "she does not
forget", and "remember" "I remember": "هل تذكر ذلك الفيلم؟", "المقالة تذكر
أن ..." and "I remember that day" were requests to remember, so a note the
model wrote from them was the user's own statement. A phrase asks only where
it opens its clause -- the text's start or after a stop, a comma, a colon or
a line, with nothing before it but a greeting, an "and", a "please" or a way
to ask ("can you", "لو سمحت") -- and a clause it opens that ends in a
question mark asks only after a way to ask ("Can you remember that ...?";
"Remember that film?" and "تذكر ذاك الفيلم؟" recall). The same rule in both
languages; the common requests it missed are heard: "ما تنسى إن ...",
"تذكّري أن ...", "حط ببالك", "سجّل:", "دوّن عندك:", "Remember I'm ...",
"Keep in mind ...".
"""

from __future__ import annotations

import re

from kazma_core.memory.own_words import own_words
from kazma_core.product_knowledge import FOLDED_NAME_INPUTS

__all__ = ["asks_to_remember", "is_remember_request"]

#: English requests, lower-cased, as whole words. "remember" takes what
#: follows it ("Remember I'm allergic to nuts", "remember: ..."), but not a
#: task or a recollection ("remember to call", "remember when we ...").
_ENGLISH = (
    r"remember(?=\s*[:,]|\s+(?!(?:to|when|how|what|who|where|why|if|whether)\b)[\w\"'“])",
    r"don't forget",
    r"do not forget",
    r"dont forget",
    r"note that",
    r"keep in mind",
    r"bear in mind",
    r"make a note",
)
#: Arabic requests, folded: "remember" (also feminine), "keep / save",
#: "don't forget" (MSA and Gulf), "note it down" (with "for you" or a colon),
#: "keep it in mind".
_ARABIC = (
    "تذكر", "تذكري",
    "احفظ", "احفظي",
    "لا تنس", "لا تنسي", "ما تنس", "ما تنسي",
    "سجل عندك", "سجلي عندك", "دون عندك", "دوني عندك",
    r"سجل(?=\s*:)", r"سجلي(?=\s*:)", r"دون(?=\s*:)", r"دوني(?=\s*:)",
    "خلك فاكر", "خليك فاكر", "خلك فاكره", "خليك فاكره",
    "خل في بالك", "خله في بالك", "خلها في بالك", "خلي في بالك", "حط في بالك", "حطي في بالك",
    "خل ببالك", "خله ببالك", "خلها ببالك", "خلي ببالك", "حط ببالك", "حطي ببالك",
    "خذ في بالك",
)

#: What may stand before a request in its clause: a greeting, an "and", a
#: "please", the assistant's name (lower-cased / folded).
_ENGLISH_OPENERS = frozenset({
    "please", "pls", "plz", "and", "so", "also", "oh", "ok", "okay", "hey", "hi", "hello", "just", "now",
    "btw", "kazma", "yes", "yeah", "sure", "alright", "but", "then", "oh,",
})
_ARABIC_OPENERS = frozenset({
    "و", "ف", "طيب", "اوكي", "اوك", "تمام", "زين", "بس", "عاد", *FOLDED_NAME_INPUTS, "يا", "تكفي", "تكفين", "بليز", "رجاء",
    "رجاءا", "ارجوك", "ارجوكي", "ارجو", "مرحبا", "هلا", "اهلا", "ايضا", "كمان", "وكمان", "بعد",
})
#: A way to ask: the request is one in a question too ("Can you remember
#: that my meeting is Tuesday?", "ممكن تحفظ رقمي؟").
_ENGLISH_ASKING = (
    "can you", "could you", "would you", "will you", "can u", "could u", "would you please",
    "i want you to", "i need you to", "i'd like you to", "i would like you to", "make sure you",
    "make sure to", "please can you", "please could you",
)
_ARABIC_ASKING = (
    "لو سمحت", "لو سمحتي", "من فضلك", "اذا سمحت", "اذا ممكن", "ممكن", "تقدر", "تقدرين", "ابيك", "ابغاك",
    "اريدك ان", "ارجو ان",
)

_ENGLISH_RE = re.compile(r"(?<![\w'])(?:" + "|".join(_ENGLISH) + r")(?![\w'])")
_ARABIC_RE = re.compile(r"(?<!\w)[وف]?(?:" + "|".join(_ARABIC) + r")(?!\w)")

#: Where a clause starts, and ends.
_CLAUSE_START = re.compile(r"[.!?؟;:\n,،؛()\"“”«»\-–—]")
_CLAUSE_END = re.compile(r"[.!?؟;:\n,،؛]")


def is_remember_request(text: str | None) -> bool:
    """True when the user's own words in *text* ask Kazma to remember
    something: never a "remember" inside an attached document, a quote or a
    text the user asked Kazma to translate (``memory.own_words``)."""
    return asks_to_remember(own_words(text))


def asks_to_remember(text: str | None) -> bool:
    """Whether *text*, as it stands, asks Kazma to remember something.
    ``own_words`` asks it of the words before a quote ("remember this:
    "..."": the quote is then the user's own statement); everything else
    asks :func:`is_remember_request`."""
    if not text:
        return False
    lowered = " ".join(text.strip().lower().replace("’", "'").split())
    if _asks(lowered, _ENGLISH_RE, _ENGLISH_OPENERS, _ENGLISH_ASKING):
        return True
    from kazma_core.documents.arabic import fold_for_search

    return _asks(" ".join(fold_for_search(text).split()), _ARABIC_RE, _ARABIC_OPENERS, _ARABIC_ASKING)


def _asks(text: str, phrases: re.Pattern[str], openers: frozenset[str], asking: tuple[str, ...]) -> bool:
    """Whether a phrase of *phrases* in *text* opens its clause, and asks
    there (the module's rule)."""
    for found in phrases.finditer(text):
        starts = [m.end() for m in _CLAUSE_START.finditer(text, 0, found.start())]
        lead = text[starts[-1] if starts else 0:found.start()].split()
        asked = _opens(lead, openers, asking)
        if asked is None:
            continue
        end = _CLAUSE_END.search(text, found.end())
        if end is not None and end.group() in "?؟" and not asked:
            continue  # a question about remembering: "Remember that film?"
        return True
    return False


def _opens(lead: list[str], openers: frozenset[str], asking: tuple[str, ...]) -> bool | None:
    """None when *lead* -- the words before a phrase in its clause -- is
    more than openers; else whether a way to ask is among them."""
    asked = False
    at = 0
    while at < len(lead):
        for way in asking:
            words = way.split()
            if lead[at:at + len(words)] == words:
                at += len(words)
                asked = True
                break
        else:
            word = lead[at].strip(",")
            if word not in openers:
                if at > 0 and lead[at - 1] == "يا":
                    at += 1  # a name called: "يا كاظمه حط ببالك"
                    continue
                return None
            at += 1
    return asked
