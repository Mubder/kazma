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

**Who said it** (finding 23 of the memory plan, step C1 of
``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``, 2026-12-02). A line is labelled
by where its turn came from (:func:`speakers`, from the episode's
``metadata_json["source"]``), never by whether it has two sides: a chat
turn with no answer (a reply that failed or was cut, one of many messages
in a busy group) shows "User: <text>" -- or its member's name -- and one
with no question "Assistant: <text>". Until then one side alone was shown
bare, so in a shared space the model could not tell who said it. A swarm
result (kept whole in ``user_text``), a lesson, the model's own note and a
V1 memory keep their bare line: none of them is something a person said.
:func:`labelled` is the one place a line is labelled; every renderer of a
memory passes it the episode's ``who``
(``tests/test_memory_one_sided_turn_author.py`` reads them from the source).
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
    "ASSISTANT",
    "BARE_SOURCES",
    "CHAT_SOURCES",
    "USER",
    "clip",
    "display_at",
    "display_parts",
    "display_text",
    "focused",
    "embed_text",
    "is_small_talk",
    "is_small_talk_words",
    "is_two_sided",
    "labelled",
    "match_text",
    "more_note",
    "read_metadata",
    "speakers",
    "users_line",
]


# ── Who said it: the one place a line is labelled (C1, finding 23) ─────────

#: The label of the person's side, and of Kazma's. In a shared space another
#: member's side carries their name instead (``speakers.Room.shown_author``).
USER = "User"
ASSISTANT = "Assistant"
#: Where an episode came from (``metadata_json["source"]``, the writers'
#: ``source=``) when it is a chat turn: a person's message and Kazma's
#: answer. ``dual_write_mirror`` is the live turn's (the writer's default).
CHAT_SOURCES = frozenset({"dual_write_mirror", "turn_reconcile", "history_import", "benchmark", "golden_eval"})
#: Shown bare: what no person said in a chat. A swarm result keeps its
#: whole text in ``user_text`` (``swarm_bridge``) and must not read as the
#: user's; a lesson (``soul_evolution``); the model's own note
#: (``memory_store_tool``: the model's words, never the user's, §15 H); a V1
#: memory brought over (``backfill_*``), whose text carries its own labels.
BARE_SOURCES = frozenset({
    "swarm_result", "swarm_worker", "soul_evolution", "memory_store_tool",
    "backfill_memories", "backfill_memory_chunk", "backfill_kg_nodes", "backfill_kg_edges",
})


def read_metadata(metadata: object) -> dict:
    """An episode's metadata as a dict, from a dict or its JSON; {} for
    anything else."""
    if isinstance(metadata, (str, bytes)):
        import json

        try:
            metadata = json.loads(metadata or "{}")
        except (TypeError, ValueError):
            return {}
    return metadata if isinstance(metadata, dict) else {}


def speakers(metadata: object, author: str | None = None) -> tuple[str, str] | None:
    """Who each side of an episode is shown as -- ``(question's label,
    answer's label)`` -- or None for a line shown bare. *metadata* is the
    episode's (a dict or its JSON); *author* the name another member's turn
    is shown under (``speakers.Room.shown_author``), None for the asker's
    own and for a personal space. A source this module does not declare is
    shown bare, as every one-sided line was before C1."""
    source = str(read_metadata(metadata).get("source") or "")
    if source not in CHAT_SOURCES:
        return None
    return (author or USER, ASSISTANT)


def labelled(question: str, answer: str, who: tuple[str, str] | None, *, between: str = " / ") -> str:
    """The line of an episode whose shown sides are *question* and *answer*
    (either may be empty): both sides as "<who>: question / Assistant:
    answer" -- labelled whatever the source, as always --, one side alone
    labelled only for a chat turn (*who* from :func:`speakers`), else bare.
    *between*: what stands between the sides (``memory_read``'s whole text
    puts a blank line). The one place a memory's line is labelled."""
    asker = who[0] if who else USER
    if question and answer:
        return f"{asker}: {question}{between}{ASSISTANT}: {answer}"
    if who is None:
        return question or answer
    return f"{who[0]}: {question}" if question else f"{who[1]}: {answer}"


def users_line(line: str) -> bool:
    """Whether a shown line reads as the asker's own turn ("User: ...")."""
    return line.startswith(f"{USER}: ")


def is_two_sided(line: str) -> bool:
    """Whether a shown line holds both sides of its turn."""
    return f" / {ASSISTANT}: " in line


#: The whole message is small talk (plan W5) -- the words themselves, never a
#: length: "Pixel's age?" is short and a question. Arabic is matched folded
#: (documents.arabic.fold_for_search). Two kinds, told apart by what follows:
#: a greeting, thanks or goodbye is answered in kind -- on the live install
#: such replies ran to 531 characters (median 141, 2026-09-27) -- while "ok",
#: "yes" or "تمام" is often the go-ahead for a report.
_TAIL = r"(?:\W+(?:kazma|there|you|all|a lot|so much|very much|again|جزيلا))*\W*$"
_GREETING_RE = re.compile(
    r"^\W*(?:and\s)?(?:hi|hello|hey|hiya|yo|thanks|thank you|thx|bye|goodbye"
    r"|good (?:morning|afternoon|evening|night)|god bless(?: you)?|have a (?:good|nice|great) (?:day|night)"
    r"|sleep well|sweet dreams|much appreciated|(?:i )?appreciate it|cheers|see you later"
    r"|مرحبا|اهلا|هلا|هلا والله|السلام عليكم|وعليكم السلام|صباح الخير|مساء الخير"
    r"|شكرا|مشكور|يعطيك العافيه|مع السلامه|جزاك الله خيرا?|جزاكم الله خيرا?|بارك الله فيك"
    r"|تصبح(?:ين|ون)? علي خير|في امان الله|ما قصرت|الله يخليك|الله يحفظك)" + _TAIL,
    re.IGNORECASE,
)
_ACKNOWLEDGEMENT_RE = re.compile(
    r"^\W*(?:and\s)?(?:ok|okay|got it|noted|sure|yes|yep|no|nope|cool|nice|great|perfect|lol|haha"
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
    # Blessings, good nights and thanks, both languages (2026-12: "جزاك
    # الله خير", "بارك الله فيك", "تصبح على خير" and "God bless you",
    # "Have a good day" were statements to remember).
    "god bless", "god bless you", "bless you", "have a good day", "have a nice day", "have a great day",
    "have a good night", "have a nice weekend", "sleep well", "sweet dreams", "much appreciated",
    "appreciate it", "i appreciate it", "cheers", "see you later", "talk to you later", "talk later",
    "good bye", "جزاك الله خير", "جزاك الله خيرا", "جزاكم الله خير", "جزاكم الله خيرا", "الله يجزاك خير",
    "بارك الله فيك", "الله يبارك فيك", "تصبح علي خير", "تصبحين علي خير", "تصبحون علي خير", "وانت من اهله",
    "الله يخليك", "الله يحفظك", "الله يسعدك", "الله يسلمك", "يسلمك", "في امان الله", "ما قصرت", "ما قصرتي",
    "ما تقصر", "اشوفك علي خير", "نشوفك علي خير", "ليله سعيده", "نهارك سعيد", "يومك سعيد", "تحياتي",
})
#: Every word of the phrases, folded: what the one prefix reader reads behind
#: "and" or "so" ("وشكرا" is "and thanks", as English writes it apart).
_SMALL_TALK_WORDS = frozenset(word for phrase in _SMALL_TALK_PHRASES for word in phrase.split())
#: Words that may follow a phrase, never stand alone: "thanks man", "thank
#: you so much", "شكرا حبيبي". Alone, "man" or "you" says something.
_SMALL_TALK_TAILS = frozenset({
    "kazma", "there", "you", "all", "a lot", "so much", "very much", "again", "bro", "man", "buddy",
    "dude", "so", "very", "too", "then", "now", "حبيبي", "جزيلا", "والله", "كثير", "مره", "يالغالي",
})
_PHRASE_WORDS = 4  # the longest phrase or tail, in words
_LAUGH_OR_PAUSE_RE = re.compile(r"(?:ha){2,}+|(?:he){2,}+|lo+l|hm+|uh+|um+|ه{2,}+")
_WORD_RE = re.compile(r"\w+")


def _without_and(folded: str) -> str:
    """*folded* with "and" or "so" taken off each small-talk word written
    onto it ("وشكرا", "فمع السلامه"), by the one prefix reader
    (``query_terms.closed_word``); a word the phrases hold as written
    ("والله", "وعليكم") stays itself."""
    from kazma_core.memory.query_terms import closed_word

    def one(m: re.Match[str]) -> str:
        before, word = closed_word(m.group(0), _SMALL_TALK_WORDS)
        return word if word and before in ("و", "ف") else m.group(0)

    return _WORD_RE.sub(one, folded)


def is_small_talk_words(user_text: str | None) -> bool:
    """Whether *user_text* is nothing but small talk ("ok thanks", "thank you
    so much", "شكراً", "hmm"), or has no word at all ("👍"): such a message
    teaches nothing. Read phrase by phrase, the longest first, a tail only
    after a phrase; never by its length ("I'm vegan" and "عندي سكري" are short
    and are statements) and never word by word ("I am a man")."""
    from kazma_core.documents.arabic import fold_for_search

    words = _WORD_RE.findall(_without_and(fold_for_search(user_text or "").lower()))
    i, after_phrase = 0, False
    while i < len(words):
        if _LAUGH_OR_PAUSE_RE.fullmatch(words[i]):
            i += 1
            continue
        if words[i] == "and" and i + 1 < len(words):
            i += 1  # "and thanks", "thanks and good night", as "وشكرا", "شكرا وتصبح على خير"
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

    said = _without_and(fold_for_search(user_text or ""))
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


def clip(text: str, limit: int) -> str:
    """*text*'s first ``limit - 1`` characters and an ellipsis when it is
    longer than *limit*: a summary's or a list line's bound, cut as every
    memory display is (:func:`_cut`). Never longer than *limit*: a cut
    ending inside a quotation closes it ("…»]", two characters more than an
    ellipsis) and is drawn in to make the room (:func:`_within`; it was 1-2
    over: the recheck of 25b85517d)."""
    return _clipped(text, limit)[0]


def _clipped(text: str, limit: int) -> tuple[str, int, int]:
    """:func:`clip`'s text, and where its cut stands in *text*."""
    if len(text) <= limit:
        return text, 0, len(text)
    return _within(text, limit - 1, limit)


def _clip_hidden(text: str, limit: int) -> tuple[str, int]:
    """:func:`clip`'s text, and how many of *text*'s characters it leaves
    out, counted from where its cut stands."""
    shown, start, stop = _clipped(text, limit)
    return shown, len(text) - (stop - start)


_clip = clip


def _cut(text: str, start: int, stop: int, *, before: str = "…", after: str = "…", more: bool = False) -> str:
    """:func:`_cut_span`'s text."""
    return _cut_span(text, start, stop, before=before, after=after, more=more)[0]


def _cut_span(text: str, start: int, stop: int, *, before: str = "…", after: str = "…",
              more: bool = False) -> tuple[str, int, int]:
    """*text* from *start* to *stop* as a display shows it, stripped: *before*
    when it starts past the text's start, *after* when it ends before the
    text's end or *more* says the memory holds more past it.

    A labelled quotation of outside text (``outside_source.quote_outside``)
    is never cut from its label: a cut starting inside one shows its label
    first ("[from a web page: «…"), one ending inside it closes it ("…»]"),
    and a label is never cut in two -- shown whole, or not at all. Cut from
    its label, a page's words read as the person's own: "How many concerts
    did I go to?" showed a page's line-up as the person's concerts (section
    15 H2; the C5 review's High). Every cut of a memory's display goes
    through here (``tests/test_memory_quotation_cut.py``). Also returns
    where the cut stands in *text*, once a quotation moved it: what it
    leaves out is counted from there (the recheck of f88e5ac7a)."""
    from kazma_core.memory.outside_source import QUOTE_CLOSE, quotation_spans

    start, stop = max(0, start), min(len(text), stop)
    lead = tail = ""
    for open_at, body_at, end_at in quotation_spans(text):
        closes = len(QUOTE_CLOSE) if text.endswith(QUOTE_CLOSE, 0, end_at) else 0
        if open_at < start < end_at:
            if start <= body_at:
                start = open_at  # inside its label: the label is shown whole
            elif start >= end_at - closes:
                start = end_at  # on its closing marks
            else:
                lead = text[open_at:body_at] + "…"
        if open_at < stop < end_at or (stop == end_at and not closes and stop > body_at):
            if stop <= body_at:
                stop = open_at  # a label is never cut in two
            elif stop >= end_at - closes and closes:
                stop = end_at
            else:
                tail = "…" + QUOTE_CLOSE
    core = text[start:stop].strip()
    lead = lead or (before if start > 0 else "")
    tail = tail or (after if stop < len(text) or more else "")
    return lead + core + tail, start, stop


def _fitted(text: str, best_at: int, best_end: int, room: int, lead_in: int, limit: int, *, floor: int = 0,
            before: str = "…", more: bool = False,
            spans: tuple[tuple[int, int, str], ...] = ()) -> tuple[str, int, int]:
    """The stretch from *best_at* to *best_end* cut (:func:`_cut_span`) in
    *limit* characters, and never more. A quotation's label the cut opens
    with stands in the room: the window narrows by what it overshot (the
    recheck of f88e5ac7a), the lead-in last (aa691b366). At the stretch, the
    stretch is chosen again from *spans* (where the question's words stand)
    in the room less what it overshot. When no stretch holding one of the
    words fits beside its labels, the text is clipped from its start
    (:func:`clip`); past a kept opening (*floor*), the cut is left as it is,
    longer than *limit*, and the caller shows the stretch alone (the recheck
    of 25b85517d: such lines stayed over by up to a label's length). Text
    with no quotation is cut as before: it never overshoots."""
    start, stop = _window(text, best_at, best_end, room, lead_in, floor)
    shown, start, stop = _cut_span(text, start, stop, before=before, more=more)
    stretch = best_end - best_at
    for _ in range(_FIT_TRIES):  # a window ends at a word: it can shrink by less than asked
        over = len(shown) - limit
        if over <= 0:
            return shown, start, stop
        if room <= stretch and lead_in == 0:
            # The stretch alone overshoots with its labels: the stretch in
            # less room holding the most of the words.
            best = 0
            if stretch - over > 0:
                best, at, end = _best_stretch(spans, stretch - over)
            if best == 0:
                break
            best_at, best_end = at, end
            room = stretch = best_end - best_at
        else:
            # Less room, and less before the stretch: a window at the text's
            # end shrinks only from its start. Never less than the stretch;
            # at the stretch, nothing before it.
            room, lead_in = max(stretch, room - over), max(0, lead_in - over)
            if room == stretch:
                lead_in = 0
        start, stop = _window(text, best_at, best_end, room, lead_in, floor)
        shown, start, stop = _cut_span(text, start, stop, before=before, more=more)
    if len(shown) <= limit or floor:
        return shown, start, stop
    return _clipped(text, limit)


def _within(text: str, stop: int, limit: int, **how: str | bool) -> tuple[str, int, int]:
    """:func:`_cut_span` of *text* from its start to *stop* (*how*: its
    marks), its end drawn in until the cut is at most *limit* characters: a
    cut ending inside a quotation closes it ("…»]"), two characters more
    than an ellipsis alone. Empty under a limit of nothing."""
    if limit < 1:
        return "", 0, 0
    shown, start, end = _cut_span(text, 0, stop, **how)
    for _ in range(_FIT_TRIES):
        over = len(shown) - limit
        if over <= 0:
            return shown, start, end
        stop = max(0, min(stop - 1, end - over))
        shown, start, end = _cut_span(text, 0, stop, **how)
    if len(shown) > limit:
        shown, start, end = _cut_span(text, 0, 0, **how)  # its marks alone: at most an ellipsis
    return shown, start, end


#: How often :func:`_fitted` narrows a window that overshot (it ends at a
#: word, so a step can take less than asked), and :func:`_within` draws a
#: cut's end in.
_FIT_TRIES = 16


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
                  answer_max: int = RECALL_SHOW_ANSWER, one_max: int = RECALL_SHOW_ONE,
                  who: tuple[str, str] | None = None, terms: frozenset[str] = frozenset(),
                  forms: _Forms = ()) -> tuple[str, int]:
    """What a list shows of an episode, and how many of its characters it
    leaves out: who said what, each side bounded (the recall block's bounds
    unless given; ``memory_search`` and the probe pass ``limits.MEMORY_SHOW_*``).

    Labelled by :func:`labelled`: both sides always; one side alone only for
    a chat turn (*who*, from :func:`speakers`) -- a swarm result keeps its
    whole text in one field and must not read as something the user said.
    *who* None (no source known) is how every line read before C1. Labels
    stand outside the bounds. What the question quotes from outside (a page,
    a file, a forward) is shown as a labelled quotation
    (``outside_source.quote_outside``).

    *terms* (the asked words, ``query_terms.content_terms``; *forms* as
    :func:`focused`'s): a side cut short today is cut around them instead,
    in no more room than its start would have, when its start holds fewer of
    them (2026-12, a model consult's step 5: ``memory_list`` found a memory
    by a word past its first 160 characters and showed its opening). A side
    whose start holds them reads as without *terms*.
    """
    question, answer = _flat(_quoted(user_text)), _flat(assistant_text)

    def side(text: str, limit: int) -> tuple[str, int]:
        shown, hidden = _clip_hidden(text, limit)
        if not terms or not hidden:
            return shown, hidden
        cut = _focus(text, min(limit, len(shown)), frozenset(terms), forms=forms)
        if len(cut[0]) <= len(shown) and _held(cut[0], terms, forms) > _held(shown, terms, forms):
            return cut
        return shown, hidden

    if question and answer:
        (shown_q, hidden_q), (shown_a, hidden_a) = side(question, question_max), side(answer, answer_max)
        return labelled(shown_q, shown_a, who), hidden_q + hidden_a
    if question or answer:
        shown, hidden = side(question or answer, one_max)
        return labelled(shown if question else "", "" if question else shown, who), hidden
    return side(_flat(summary_text), one_max)


def _held(shown: str, terms: frozenset[str] | set[str], forms: _Forms) -> int:
    """How many distinct asked words *shown* holds."""
    return len({span[2] for span in _spans_of(shown, frozenset(terms), forms)}) if terms else 0


#: Each form a question's word was asked with and that word
#: (``query_terms.asked_forms``, C3): a memory's word holding the form holds
#: the question's word, counted once.
_Forms = tuple[tuple[str, str], ...]


def focused(text: str, limit: int, terms: frozenset[str] | set[str], forms: _Forms = ()) -> str:
    """*text* cut to *limit* characters around the stretch that holds the most
    of *terms* (the question's content words, ``query_terms.content_terms``),
    a word holding a term by ``query_terms.word_term``; its start when none
    of them is there. Whole words; an ellipsis where text was left out. Only
    the first ``limits.RECALL_FOCUS_READ`` characters are searched for the
    words (the memory's start is shown when they are past it). *forms*: the
    forms among *terms* and the question's word each stands for."""
    return _focus(text, limit, frozenset(terms), forms=forms)[0]


@functools.lru_cache(maxsize=64)
def _spans_of(head: str, terms: frozenset[str], forms: _Forms = ()) -> tuple[tuple[int, int, str], ...]:
    """Where *head* holds the question's words: read once per memory and
    question, though the block tries several rooms (W1a)."""
    from kazma_core.memory.query_terms import word_spans

    return tuple(word_spans(head, terms, dict(forms)))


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
    after_head = tuple(s for s in spans if s[0] >= len(head))
    best, best_at, best_end = _best_stretch(after_head, rest)
    if best == 0:
        return None
    start, stop = _window(text, best_at, best_end, rest, limit // 5, floor=len(head))
    if start <= len(head) + len(_JOIN):
        return None  # the stretch follows the opening: the start is shown whole
    opening = _cut(text, 0, len(head), after="")
    if not opening:
        return None  # the opening was a quotation's label alone
    room_left = limit - len(opening) - len(_JOIN)
    cut, start, stop = _fitted(text, best_at, best_end, rest, limit // 5, room_left,
                               floor=len(head), before="", more=bool(beyond), spans=after_head)
    if not cut or len(cut) > room_left:
        return None  # the stretch and its label do not fit beside the opening: shown alone
    return opening + _JOIN + cut, max(0, len(text) - len(head) - len(text[start:stop].strip())) + beyond


def _focus(text: str, limit: int, terms: frozenset[str], beyond: int = 0,
           anchor: tuple[int, int] | None = None, forms: _Forms = ()) -> tuple[str, int]:
    """:func:`focused`'s text and how many characters it leaves out. *beyond*:
    how many more characters the memory holds past *text* (the part of it
    that was read, ``limits.RECALL_FOCUS_READ``); they are left out.
    *anchor*: the stretch ``(start, stop)`` of the passage that matched the
    question by meaning (the memory plan's W1b): shown, around the question's
    words inside it when it holds any."""
    if not beyond and len(text) <= limit:
        return text, 0
    if len(text) < limit:  # only what lies past the part read is left out
        shown, start, stop = _within(text, len(text), limit, more=True)
        return shown, max(0, len(text) - len(text[start:stop].strip())) + beyond
    if anchor is not None and 0 <= anchor[0] < min(len(text), anchor[1]) and limit >= 3:
        return _at_anchor(text, limit, terms, beyond, anchor, forms)
    if not terms or limit < 3:
        shown, hidden = _clip_hidden(text, limit)
        return shown, hidden + beyond
    room = limit - 2  # the two ellipses
    spans = _spans_of(text[:RECALL_FOCUS_READ], terms, forms)
    best, best_at, best_end = _best_stretch(spans, room)
    if best == 0:
        shown, hidden = _clip_hidden(text, limit)
        return shown, hidden + beyond
    # A little before the stretch, so its sentence reads, as far as the room
    # after its last word allows; never into a word.
    start, stop = _window(text, best_at, best_end, room, limit // 5)
    if start > 0 and RECALL_KEEP_OPENING:
        kept = _with_opening(text, spans, room, limit, beyond, start)
        if kept is not None:
            return kept
    shown, start, stop = _fitted(text, best_at, best_end, room, limit // 5, limit, more=bool(beyond), spans=spans)
    return shown, max(0, len(text) - len(text[start:stop].strip())) + beyond


def _at_anchor(text: str, limit: int, terms: frozenset[str], beyond: int,
               anchor: tuple[int, int], forms: _Forms = ()) -> tuple[str, int]:
    """*text* in *limit* characters around the passage at *anchor*: the
    stretch of it holding the most of the question's words when it holds
    any, else its start (W1b)."""
    room = limit - 2  # the two ellipses
    start_at, stop_at = anchor[0], min(len(text), anchor[1])
    inside = (tuple(s for s in _spans_of(text[:RECALL_FOCUS_READ], terms, forms) if start_at <= s[0] < stop_at)
              if terms else ())
    best, best_at, best_end = _best_stretch(inside, room)
    if best == 0:
        best_at, best_end = start_at, min(stop_at, start_at + room)
    shown, start, stop = _fitted(text, best_at, best_end, room, limit // 5 if best else 0, limit,
                                 more=bool(beyond), spans=inside)
    return shown, max(0, len(text) - len(text[start:stop].strip())) + beyond


def display_at(user_text: str | None, assistant_text: str | None, summary_text: str | None,
               room: int, terms: frozenset[str] | set[str],
               beyond: tuple[int, int, int] = (0, 0, 0),
               anchor: tuple[str, int, int] | None = None,
               who: tuple[str, str] | None = None, forms: _Forms = ()) -> tuple[str, int]:
    """An episode's display in *room* characters, and how many of its
    characters it leaves out (the memory plan's W1a): each side cut around
    the question's words (:func:`focused`); a short side gives its room to
    the other, the question keeping at least two fifths when both are long.
    Labelled as :func:`display_parts` labels (*who*). *beyond*: how many characters
    each side (question, answer, summary) holds past the text given (recall
    reads ``limits.RECALL_FOCUS_READ`` of each). *anchor*: ``(side, start,
    stop)`` of the passage that matched the question by meaning (W1b): that
    side shows that stretch. *forms*: :func:`focused`'s."""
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
            _focus(question, q_room, terms, beyond[0], marks["question"], forms),
            _focus(answer, a_room, terms, beyond[1], marks["answer"], forms))
        return labelled(shown_q, shown_a, who), hidden_q + hidden_a
    if question or answer:
        shown, hidden = _focus(question or answer, room, terms, beyond[0] if question else beyond[1],
                               marks["question" if question else "answer"], forms)
        return labelled(shown if question else "", "" if question else shown, who), hidden
    return _focus(_flat(summary_text), room, terms, beyond[2], forms=forms)


def display_text(user_text: str | None, assistant_text: str | None,
                 summary_text: str | None = "", *, who: tuple[str, str] | None = None) -> str:
    """What recall shows of an episode: :func:`display_parts`' text."""
    return display_parts(user_text, assistant_text, summary_text, who=who)[0]


def _hidden(text: str, limit: int) -> int:
    """Characters a plain :func:`_clip` leaves out of *text* (it keeps
    limit - 1). A clip a quotation drew in counts from where it stands
    (:func:`_clip_hidden`)."""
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

