"""What an episode says: the text its meaning vector is made from, and what recall shows.

One home for both, used by every episode writer (``dual_write.episode_row``,
which the golden eval and the retrieval benchmark build their rows with, and
``swarm_bridge``), the vector repair and rebuild (``reembed``), and recall's
display.

**Shown: the question AND the answer.** Recall showed "the summary, else the
question, else the answer" -- with a question present, the model saw what the
user had asked and never what it had answered, so a recalled "what did you
suggest?" came back without the suggestion (plan R3, 2026-09-27).

**Embedded: the question** (the summary, else the question, else the
answer), as before. Embedding the answer too was measured on the retrieval
benchmark before it was adopted, and not adopted: with every threshold
re-swept, precision fell in four categories (fact 0.71 -> 0.65, multi 0.89 ->
0.78, noise 0.61 -> 0.57, paraphrase 0.66 -> 0.65) and the questions answered
only in the assistant text gained nothing -- their words are in the answer,
which keyword search and word coverage already read. Live answers run to
thousands of characters and would pull a vector further from what the turn
was about than the benchmark's short ones. Word coverage and the keyword
index read all three fields.

**Stored whole, shown bounded** (2026-11-19, ``memory/limits.py``). A
memory keeps all of its text; the vector is made from its first
``EMBED_TEXT_CHARS`` characters (what it always was), and what a list of
memories shows of one is bounded and says how much more there is
(:func:`display_parts`), so the model knows to read the rest with
``memory_read``.
"""

from __future__ import annotations

import functools
import re

from kazma_core.memory.limits import (
    MATCH_TEXT_CHARS,
    RECALL_FOCUS_READ,
    RECALL_KEEP_OPENING,
    RECALL_SHOW_ANSWER,
    RECALL_SHOW_ONE,
    RECALL_SHOW_QUESTION,
    embed_input,
)

__all__ = [
    "display_at",
    "display_parts",
    "display_text",
    "focused",
    "embed_text",
    "is_small_talk",
    "is_small_talk_words",
    "match_text",
    "more_note",
]


#: The whole message is small talk (plan W5) -- the words themselves, never a
#: length: "Pixel's age?" is short and a question. Arabic is matched folded
#: (documents.arabic.fold_for_search). Two kinds, told apart by what follows:
#: a greeting, thanks or goodbye is answered in kind -- on the live install
#: such replies ran to 531 characters (median 141, 2026-09-27) -- while "ok",
#: "yes" or "تمام" is often the go-ahead for a report.
_TAIL = r"(?:\W+(?:kazma|there|you|all|a lot|so much|very much|again|جزيلا))*\W*$"
_GREETING_RE = re.compile(
    r"^\W*(?:hi|hello|hey|hiya|yo|thanks|thank you|thx|bye|goodbye"
    r"|good (?:morning|afternoon|evening|night)"
    r"|مرحبا|اهلا|هلا|هلا والله|السلام عليكم|وعليكم السلام|صباح الخير|مساء الخير"
    r"|شكرا|مشكور|يعطيك العافيه|مع السلامه)" + _TAIL,
    re.IGNORECASE,
)
_ACKNOWLEDGEMENT_RE = re.compile(
    r"^\W*(?:ok|okay|got it|noted|sure|yes|yep|no|nope|cool|nice|great|perfect|lol|haha"
    r"|تمام|طيب|اوك|اوكي|ممتاز|حلو|زين)" + _TAIL,
    re.IGNORECASE,
)
#: A reply at least this long says something, whatever the user said.
_GREETING_REPLY = 1000
_ACKNOWLEDGEMENT_REPLY = 200


#: The phrases small talk is made of, folded, each WHOLE: greetings, thanks,
#: goodbyes, acknowledgements, the go-aheads and answers a person replies
#: with ("thank you", "صباح الخير", "يعطيك العافية", "go ahead", "ان شاء
#: الله", "I'm good"). A message is small talk only when it is nothing but
#: these, the words that may follow one (``_SMALL_TALK_TAILS``), laughter and
#: pauses. Judged by whole phrases, never by single words: made of small-talk
#: WORDS, "I am a man", "I am Sure", "I'm Kazma" and "no it will do" were
#: filler, and their facts never reached the deep pass (the security review
#: of F1's second half, 2026-11-18).
_SMALL_TALK_PHRASES = frozenset({
    "hi", "hello", "hey", "hiya", "yo", "thanks", "thank you", "thx", "ty", "bye", "goodbye", "bye bye",
    "good morning", "good afternoon", "good evening", "good night", "gm", "gn", "see you", "see ya",
    "take care", "ok", "okay", "k", "kk", "ok then", "got it", "noted", "sure", "sure thing", "of course",
    "for sure", "yes", "yes please", "yep", "yup", "yeah", "no", "no thanks", "no thank you", "nope", "nah",
    "np", "no problem", "no worries", "cool", "nice", "great", "perfect", "awesome", "fine", "all good",
    "good", "very good", "very nice", "good job", "well done", "lol", "lmao", "brb", "nvm", "please",
    "go ahead", "go on", "go for it", "proceed", "continue", "done", "do it", "will do", "sounds good",
    "sounds great", "that s it", "thats it", "that s all", "thats all", "i m good", "im good", "i am good",
    "i m fine", "im fine", "i am fine", "i m ok", "im ok", "i am ok", "i m okay", "i am okay",
    "mrhba", "مرحبا", "اهلا", "اهلا وسهلا", "هلا", "هلا والله", "السلام عليكم", "وعليكم السلام",
    "صباح الخير", "مساء الخير", "صباح النور", "مساء النور", "شكرا", "شكرا جزيلا", "مشكور", "مشكوره",
    "يعطيك العافيه", "الله يعطيك العافيه", "الله يعافيك", "يعافيك", "مع السلامه", "تمام", "طيب", "اوك",
    "اوكي", "ممتاز", "حلو", "زين", "يسلمو", "تسلم", "تسلم ايدك", "نعم", "لا", "لا شكرا", "اي", "ايوه",
    "ايه", "كمل", "كملي", "يلا", "خلاص", "تم", "ماشي", "صح", "الحمدلله", "الحمد لله", "ان شاء الله",
    "حياك", "حياك الله", "ابشر", "انا زين", "انا بخير", "بخير", "اي والله", "والله",
})
#: Words that may follow a phrase, never stand alone: "thanks man", "thank
#: you so much", "شكرا حبيبي". Alone, "man" or "you" says something.
_SMALL_TALK_TAILS = frozenset({
    "kazma", "there", "you", "all", "a lot", "so much", "very much", "again", "bro", "man", "buddy",
    "dude", "so", "very", "too", "then", "now", "حبيبي", "جزيلا", "والله", "كثير", "مره", "يالغالي",
})
_PHRASE_WORDS = 4  # the longest phrase or tail, in words
_LAUGH_OR_PAUSE_RE = re.compile(r"(?:ha){2,}+|(?:he){2,}+|lo+l|hm+|uh+|um+|ه{2,}+")
_WORD_RE = re.compile(r"\w+")


def is_small_talk_words(user_text: str | None) -> bool:
    """Whether *user_text* is nothing but small talk ("ok thanks", "thank you
    so much", "شكراً", "hmm"), or has no word at all ("👍"): such a message
    teaches nothing. Read phrase by phrase, the longest first, a tail only
    after a phrase; never by its length ("I'm vegan" and "عندي سكري" are short
    and are statements) and never word by word ("I am a man")."""
    from kazma_core.documents.arabic import fold_for_search

    words = _WORD_RE.findall(fold_for_search(user_text or "").lower())
    i, after_phrase = 0, False
    while i < len(words):
        if _LAUGH_OR_PAUSE_RE.fullmatch(words[i]):
            i += 1
            continue
        for size in range(min(_PHRASE_WORDS, len(words) - i), 0, -1):
            piece = " ".join(words[i:i + size])
            if piece in _SMALL_TALK_PHRASES or (after_phrase and piece in _SMALL_TALK_TAILS):
                i += size
                after_phrase = True
                break
        else:
            return False
    return True


def is_small_talk(user_text: str | None, assistant_text: str | None) -> bool:
    """A turn with nothing to recall: small talk and a reply in kind.

    Kept in memory (plan W5 -- nothing is deleted); recall leaves it out of
    the history it shows. "ok" followed by a report is not small talk.
    """
    from kazma_core.documents.arabic import fold_for_search

    said = fold_for_search(user_text or "")
    reply = len(_flat(assistant_text))
    if _GREETING_RE.match(said):
        return reply < _GREETING_REPLY
    return bool(_ACKNOWLEDGEMENT_RE.match(said)) and reply < _ACKNOWLEDGEMENT_REPLY


def _flat(text: str | None) -> str:
    return " ".join((text or "").split())


def _flat_at(text: str, pos: int) -> int:
    """Where *text*'s offset *pos* falls in :func:`_flat` (*text*)."""
    head = text[: max(0, pos)]
    flat = len(_flat(head))
    return flat + 1 if flat and head[-1:].isspace() and _flat(text[pos:]) else flat


def _quoted(user_text: str | None) -> str:
    """The question with what it quotes from outside as a labelled
    quotation, never a fence's preamble (``memory.outside_source``)."""
    if not user_text or "<kazma:data" not in user_text:
        return user_text or ""
    from kazma_core.memory.outside_source import quote_outside

    return quote_outside(user_text)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def embed_text(user_text: str | None, assistant_text: str | None,
               summary_text: str | None = "") -> str:
    """The text an episode's meaning vector is made from: the first of the
    summary, the question and the answer that is not blank -- its first
    ``limits.EMBED_TEXT_CHARS`` characters (a memory is stored whole; the
    vector covers its start, as it always did)."""
    return embed_input(next((t.strip() for t in (summary_text, user_text, assistant_text)
                             if t and t.strip()), "")).strip()


def match_text(user_text: str | None, assistant_text: str | None,
               summary_text: str | None = "") -> str:
    """What recall compares an episode by -- de-duplication, graph-walk seeds:
    the summary, else the question, else the answer, as before R3.

    The two-sided :func:`display_text` is only shown. Used for these too, it
    changed which memories recall kept -- one question asked twice with two
    answers stopped counting as one -- and precision fell on the benchmark.
    """
    return str(summary_text or user_text or assistant_text or "")[:MATCH_TEXT_CHARS]


def display_parts(user_text: str | None, assistant_text: str | None,
                  summary_text: str | None = "", *, question_max: int = RECALL_SHOW_QUESTION,
                  answer_max: int = RECALL_SHOW_ANSWER, one_max: int = RECALL_SHOW_ONE) -> tuple[str, int]:
    """What a list shows of an episode, and how many of its characters it
    leaves out: who said what, each side bounded (the recall block's bounds
    unless given; ``memory_search`` and the probe pass ``limits.MEMORY_SHOW_*``).

    Labelled only when both sides are there -- a swarm result keeps its
    whole text in one field and must not read as something the user said.
    What the question quotes from outside (a page, a file, a forward) is
    shown as a labelled quotation (``outside_source.quote_outside``).
    """
    question, answer = _flat(_quoted(user_text)), _flat(assistant_text)
    if question and answer:
        shown_q, shown_a = _clip(question, question_max), _clip(answer, answer_max)
        hidden = _hidden(question, question_max) + _hidden(answer, answer_max)
        return f"User: {shown_q} / Assistant: {shown_a}", hidden
    text = question or answer or _flat(summary_text)
    return _clip(text, one_max), _hidden(text, one_max)


def focused(text: str, limit: int, terms: frozenset[str] | set[str]) -> str:
    """*text* cut to *limit* characters around the stretch that holds the most
    of *terms* (the question's content words, ``query_terms.content_terms``),
    a word holding a term by ``query_terms.word_term``; its start when none
    of them is there. Whole words; an ellipsis where text was left out. Only
    the first ``limits.RECALL_FOCUS_READ`` characters are searched for the
    words (the memory's start is shown when they are past it)."""
    return _focus(text, limit, frozenset(terms))[0]


@functools.lru_cache(maxsize=64)
def _spans_of(head: str, terms: frozenset[str]) -> tuple[tuple[int, int, str], ...]:
    """Where *head* holds the question's words: read once per memory and
    question, though the block tries several rooms (W1a)."""
    from kazma_core.memory.query_terms import word_spans

    return tuple(word_spans(head, terms))


def _best_stretch(spans: tuple[tuple[int, int, str], ...], room: int) -> tuple[int, int, int]:
    """(how many of the words, where it starts, where it ends) for the
    stretch of at most *room* characters holding the most distinct question
    words, the first on a tie. One pass: each stretch starts at a word that
    holds one, and runs to the last such word inside the room."""
    best, best_at, best_end = 0, 0, 0
    held: dict[str, int] = {}
    j = 0
    for i, (first, _end, term) in enumerate(spans):
        if j < i:
            j = i
        while j < len(spans) and spans[j][1] - first <= room:
            held[spans[j][2]] = held.get(spans[j][2], 0) + 1
            j += 1
        if j > i:
            if len(held) > best:
                best, best_at, best_end = len(held), first, spans[j - 1][1]
            held[term] -= 1
            if not held[term]:
                del held[term]
    return best, best_at, best_end


#: Between a side's opening and the stretch after it.
_JOIN = " … "
#: The least room a stretch keeps beside the opening; less, and the stretch
#: is shown alone.
_LEAST_STRETCH = 60
_SENTENCE_END = re.compile(r"[.!?؟](?=\s)")


def _opening(text: str, cap: int) -> str:
    """*text*'s first sentence when it ends within *cap* characters, else its
    first whole words within *cap*."""
    end = _SENTENCE_END.search(text, 0, cap + 1)
    if end is not None:
        return text[: end.end()].strip()
    cut = text.rfind(" ", 0, cap)
    return text[:cut].strip() if cut > 0 else ""


def _window(text: str, best_at: int, best_end: int, room: int, lead_in: int, floor: int = 0) -> tuple[int, int]:
    """Where the stretch from *best_at* to *best_end* is shown in *room*
    characters: a little before it (*lead_in*, as the room after it allows),
    never before *floor* nor into a word; to a word's end."""
    start = max(floor, best_at - min(lead_in, room - (best_end - best_at)))
    if start > floor and not text[start - 1].isspace():
        space = text.find(" ", start, best_at)
        start = space + 1 if space != -1 else best_at
    stop = min(len(text), start + room)
    if stop < len(text):
        space = text.rfind(" ", best_end, stop)
        if space != -1:
            stop = space
    return start, stop


def _with_opening(text: str, spans: tuple[tuple[int, int, str], ...], room: int, limit: int,
                  beyond: int, alone_at: int) -> tuple[str, int] | None:
    """The side's opening, " … ", and the stretch after it holding the most of
    the question's words, in *room*; None when the stretch shown alone
    (from *alone_at*) would begin inside the opening (it shows most of it
    already), the room left is too small, or no stretch after the opening
    holds one of the words."""
    head = _opening(text, min(RECALL_KEEP_OPENING, room // 2))
    rest = room - len(head) - len(_JOIN)
    if not head or alone_at <= len(head) or rest < _LEAST_STRETCH:
        return None
    best, best_at, best_end = _best_stretch(tuple(s for s in spans if s[0] >= len(head)), rest)
    if best == 0:
        return None
    start, stop = _window(text, best_at, best_end, rest, limit // 5, floor=len(head))
    if start <= len(head) + len(_JOIN):
        return None  # the stretch follows the opening: the start is shown whole
    core = text[start:stop].strip()
    shown = head + _JOIN + core + ("…" if stop < len(text) or beyond else "")
    return shown, max(0, len(text) - len(head) - len(core)) + beyond


def _focus(text: str, limit: int, terms: frozenset[str], beyond: int = 0,
           anchor: tuple[int, int] | None = None) -> tuple[str, int]:
    """:func:`focused`'s text and how many characters it leaves out. *beyond*:
    how many more characters the memory holds past *text* (the part of it
    that was read, ``limits.RECALL_FOCUS_READ``); they are left out.
    *anchor*: the stretch ``(start, stop)`` of the passage that matched the
    question by meaning (the memory plan's W1b): shown, around the question's
    words inside it when it holds any."""
    if not beyond and len(text) <= limit:
        return text, 0
    if len(text) < limit:  # only what lies past the part read is left out
        return text + "…", beyond
    if anchor is not None and 0 <= anchor[0] < min(len(text), anchor[1]) and limit >= 3:
        return _at_anchor(text, limit, terms, beyond, anchor)
    if not terms or limit < 3:
        return _clip(text, limit), _hidden(text, limit) + beyond
    room = limit - 2  # the two ellipses
    spans = _spans_of(text[:RECALL_FOCUS_READ], terms)
    best, best_at, best_end = _best_stretch(spans, room)
    if best == 0:
        return _clip(text, limit), _hidden(text, limit) + beyond
    # A little before the stretch, so its sentence reads, as far as the room
    # after its last word allows; never into a word.
    start, stop = _window(text, best_at, best_end, room, limit // 5)
    if start > 0 and RECALL_KEEP_OPENING:
        kept = _with_opening(text, spans, room, limit, beyond, start)
        if kept is not None:
            return kept
    core = text[start:stop].strip()
    shown = ("…" if start > 0 else "") + core + ("…" if stop < len(text) or beyond else "")
    return shown, max(0, len(text) - len(core)) + beyond


def _at_anchor(text: str, limit: int, terms: frozenset[str], beyond: int,
               anchor: tuple[int, int]) -> tuple[str, int]:
    """*text* in *limit* characters around the passage at *anchor*: the
    stretch of it holding the most of the question's words when it holds
    any, else its start (W1b)."""
    room = limit - 2  # the two ellipses
    start_at, stop_at = anchor[0], min(len(text), anchor[1])
    inside = (tuple(s for s in _spans_of(text[:RECALL_FOCUS_READ], terms) if start_at <= s[0] < stop_at)
              if terms else ())
    best, best_at, best_end = _best_stretch(inside, room)
    if best == 0:
        best_at, best_end = start_at, min(stop_at, start_at + room)
    start, stop = _window(text, best_at, best_end, room, limit // 5 if best else 0)
    core = text[start:stop].strip()
    shown = ("…" if start > 0 else "") + core + ("…" if stop < len(text) or beyond else "")
    return shown, max(0, len(text) - len(core)) + beyond


def display_at(user_text: str | None, assistant_text: str | None, summary_text: str | None,
               room: int, terms: frozenset[str] | set[str],
               beyond: tuple[int, int, int] = (0, 0, 0),
               anchor: tuple[str, int, int] | None = None) -> tuple[str, int]:
    """An episode's display in *room* characters, and how many of its
    characters it leaves out (the memory plan's W1a): each side cut around
    the question's words (:func:`focused`); a short side gives its room to
    the other, the question keeping at least two fifths when both are long.
    Labelled as :func:`display_parts` labels. *beyond*: how many characters
    each side (question, answer, summary) holds past the text given (recall
    reads ``limits.RECALL_FOCUS_READ`` of each). *anchor*: ``(side, start,
    stop)`` of the passage that matched the question by meaning (W1b): that
    side shows that stretch."""
    terms = frozenset(terms)
    question, answer = _flat(_quoted(user_text)), _flat(assistant_text)
    marks: dict[str, tuple[int, int] | None] = {"question": None, "answer": None}
    if anchor is not None and anchor[0] == "question" and question != _flat(user_text):
        # The passage's offsets are the stored text's; a quoted question's
        # are not: its words still focus it.
        anchor = None
    if anchor is not None and anchor[0] in marks:
        # The passage's offsets are the stored text's; the side is shown flattened.
        side = (user_text if anchor[0] == "question" else assistant_text) or ""
        marks[anchor[0]] = (_flat_at(side, int(anchor[1])), _flat_at(side, int(anchor[2])))
    if question and answer:
        whole_q, whole_a = len(question) + beyond[0], len(answer) + beyond[1]
        q_room = max(1, min(whole_q, max(room * 2 // 5, room - whole_a)))
        a_room = max(1, room - q_room)
        (shown_q, hidden_q), (shown_a, hidden_a) = (
            _focus(question, q_room, terms, beyond[0], marks["question"]),
            _focus(answer, a_room, terms, beyond[1], marks["answer"]))
        return f"User: {shown_q} / Assistant: {shown_a}", hidden_q + hidden_a
    if question or answer:
        return _focus(question or answer, room, terms, beyond[0] if question else beyond[1],
                      marks["question" if question else "answer"])
    return _focus(_flat(summary_text), room, terms, beyond[2])


def display_text(user_text: str | None, assistant_text: str | None,
                 summary_text: str | None = "") -> str:
    """What recall shows of an episode: :func:`display_parts`' text."""
    return display_parts(user_text, assistant_text, summary_text)[0]


def _hidden(text: str, limit: int) -> int:
    """Characters :func:`_clip` leaves out of *text* (it keeps limit - 1)."""
    return 0 if len(text) <= limit else len(text) - (limit - 1)


#: The note after a memory a list cut short: how much more there is, and the
#: tool that reads it whole. In the memory's own language (the model reads
#: it beside that text); the Arabic says "{n} of the characters were not
#: shown", right for any number.
_MORE_EN = "[{more} not shown: memory_read(\"{id}\") reads the whole memory]"
_MORE_AR = "[لم يُعرض {n} من الأحرف: memory_read(\"{id}\") يقرأ الذاكرة كاملة]"


def more_note(hidden: int, memory_id: str, sample: str = "") -> str:
    """The note a cut memory ends with, or nothing when nothing was left out."""
    if hidden <= 0 or not memory_id:
        return ""
    from kazma_core.documents.arabic import is_rtl_dominant

    if is_rtl_dominant(sample or ""):
        return _MORE_AR.format(n=f"{hidden:,}", id=memory_id)
    from kazma_core.english_count import count_noun

    return _MORE_EN.format(more=count_noun(hidden, "character"), id=memory_id)

