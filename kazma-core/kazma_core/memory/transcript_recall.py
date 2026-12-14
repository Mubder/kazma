"""Transcript recall fallback — search past chat sessions when memory is empty.

Born from the 2026-08-27 "green names" incident: facts that live ONLY in old
chat transcripts (a naming shortlist, a decision table) are invisible to V2
recall, so the supervisor burned 21 iterations hand-writing SQL against
``chat_sessions.db`` and grepping export files (plus a YOLO approval) just to
answer "what did we decide before?".

This module gives the supervisor a first-class, read-only fallback: when V2
recall returns nothing, search past WEB chat sessions (title + message text)
and return ranked hits with snippets. The supervisor injects them as a fenced
untrusted block next to the memory block — zero extra iterations, no danger
tools, no permissions.

Design notes:
  * Reads the chat store wherever it is -- Postgres ``kazma_chat_sessions``
    or SQLite ``chat_sessions.db`` -- read-only, through
    :mod:`kazma_core.memory.chat_history` (kazma-core must not import
    kazma-ui's SessionManager). Until 2026-09-26 it opened only the SQLite
    file, which on a Postgres install is a leftover from before the switch.
  * Best-effort and NEVER raises — a missing DB, a locked file, or a schema
    drift returns ``[]`` and the turn proceeds exactly as before.
  * Kill-switch: ``KAZMA_TRANSCRIPT_RECALL=0`` env or ConfigStore
    ``memory.transcript_fallback=false`` (live-read, no restart).
  * Transcript text is UNTRUSTED conversation data — callers must inject it
    via :func:`format_transcript_block` (prompt-fenced), never raw.
  * A session is a hit when it holds MORE THAN HALF of the question's content
    words (``memory/query_terms.py``: stopwords dropped, Arabic folded), each
    as a whole word. It fires whenever memory recall comes back empty, which
    since the relevance floor (2026-09-26) is every question memory has no
    answer for -- and it used to accept one substring ("size" in "sizeable")
    from a list that kept "what's", "is" and "my".
  * Every session that may be one is checked, best ranked first, before the
    cut to the hits wanted; a word is looked for in every spelling that folds
    to it (``documents.arabic.spelling_pattern``) and confirmed with the fold;
    a word of the chat with a letter only the fold reads is folded itself.
  * A ``system`` row is not conversation: ``/compact`` on the web stored the
    model's own prompt, "About me" and recalled memory as such rows until 25
    Nov 2026, and they are not read.
"""

from __future__ import annotations

import functools
import logging
import os
import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from kazma_core.spaces.scope import space_named_or_bound

logger = logging.getLogger(__name__)

__all__ = [
    "format_transcript_block",
    "search_transcripts",
    "transcript_fallback_enabled",
]

_MAX_HITS = 3
_SNIPPET_CHARS = 320
#: How far around a match its word is read (a word, its prefixes and marks).
_WORD_REACH = 64


def transcript_fallback_enabled() -> bool:
    """Live-read kill-switch. Env wins, then ConfigStore
    ``memory.transcript_fallback`` (default ON). Never raises."""
    env = (os.getenv("KAZMA_TRANSCRIPT_RECALL") or "").strip().lower()
    if env in ("0", "false", "off"):
        return False
    if env in ("1", "true", "on"):
        return True
    try:
        from kazma_core.config_store import get_config_store

        val = get_config_store().get("memory.transcript_fallback")
        if isinstance(val, bool):
            return val
        if isinstance(val, str) and val.strip().lower() in ("0", "false", "off"):
            return False
    except Exception:
        pass
    return True


def _terms(query: str, max_terms: int = 6) -> list[str]:
    """The question's content words, most specific (longest) first."""
    from kazma_core.memory.query_terms import content_terms

    return sorted(content_terms(str(query or "")), key=len, reverse=True)[:max_terms]


def _spelled(term: str) -> list[str]:
    """The spellings a search for *term* asks for."""
    from kazma_core.memory.query_terms import search_terms

    return search_terms(term, asked="") or [term]


@functools.lru_cache(maxsize=128)
def _spelled_anywhere(words: tuple[str, ...]) -> re.Pattern[str]:
    from kazma_core.documents.arabic import spelling_pattern

    return re.compile("|".join(filter(None, map(spelling_pattern, words))) or r"(?!)")


@functools.lru_cache(maxsize=1)
def _otherwise() -> re.Pattern[str]:
    """A word that holds a letter only the fold reads."""
    from kazma_core.documents.arabic import folded_otherwise

    return re.compile(rf"(?<!\S)\S*?{folded_otherwise()}\S*")


def _where(term: str, text: str) -> int:
    """Where *text* holds *term* as a whole word (any written form), or -1.

    The question is :func:`query_terms.mentions`', which folds what it reads:
    a whole chat is not folded for it (it folds some 9 MB a second), only the
    words its letters stand in. A word longer than ``LONGEST_SPELLED`` is
    looked for as it stands.
    """
    from kazma_core.memory.query_terms import mentions

    words, long_words = _by_length(term)
    for word in long_words:
        at = _as_it_stands(word, text.lower())
        if at >= 0:
            return at
    if not words:
        return -1
    refused: set[str] = set()
    for match in _spelled_anywhere(tuple(words)).finditer(text):
        start, end = match.span()
        near = text[max(0, start - _WORD_REACH): end + 1]
        word = near[_word_start(near, min(start, _WORD_REACH)):]
        if word in refused:
            continue
        if mentions(word, words):
            return start
        refused.add(word)
    return -1


def _by_length(term: str) -> tuple[list[str], list[str]]:
    """The spellings of *term*: those a pattern is made of, and the longer."""
    from kazma_core.memory.chat_history import LONGEST_SPELLED

    words = _spelled(term)
    return [w for w in words if len(w) <= LONGEST_SPELLED], [w for w in words if len(w) > LONGEST_SPELLED]


def _as_it_stands(word: str, text: str) -> int:
    """Where *text* holds *word* at a word's start, or -1."""
    at = text.find(word)
    while at > 0 and text[at - 1].isalnum():
        at = text.find(word, at + len(word))
    return at


def _word_start(text: str, at: int) -> int:
    """Where the word that holds position *at* begins: after the last space or
    quotation mark before it."""
    return max(text.rfind(sep, 0, at) for sep in (" ", "\n", "\t", '"')) + 1


def _present(terms: list[str], text: str) -> dict[str, int]:
    """The *terms* that *text* holds as whole words, and where."""
    found = {t: _where(t, text) for t in terms}
    missing = [t for t, at in found.items() if at < 0]
    if missing and not text.isascii():
        found.update(_folded(missing, text))
    return {t: at for t, at in found.items() if at >= 0}


def _folded(terms: list[str], text: str) -> dict[str, int]:
    """The *terms* that the words of *text* hold which only the fold reads
    (``arabic.folded_otherwise``), and where."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.query_terms import mentions

    words = [(m.start(), m.group()) for m in _otherwise().finditer(text)]
    if not words:
        return {}
    together = " ".join(w for _at, w in words)
    found: dict[str, int] = {}
    for term in terms:
        spelled, long_words = _by_length(term)
        if spelled and mentions(together, spelled):
            found[term] = next((at for at, w in words if mentions(w, spelled)), words[0][0])
        elif any(_as_it_stands(w, fold_for_search(together)) >= 0 for w in long_words):
            found[term] = words[0][0]
    return found


def _window(text: str, at: int) -> tuple[int, int]:
    """Where the excerpt around *at* stands in *text*: ``(start, end)``."""
    if at < 0:
        return 0, min(len(text), _SNIPPET_CHARS)
    return max(0, at - _SNIPPET_CHARS // 2), min(len(text), at + _SNIPPET_CHARS)


def _snippet(text: str, at: int) -> str:
    """The window of *text* around *at* (its beginning when it is not there),
    what its turns quoted from outside a labelled quotation that keeps its
    label wherever the window cuts it (``outside_source.quoted_excerpt``:
    the C5 review's High, its sibling)."""
    from kazma_core.memory.outside_source import quoted_excerpt

    start, end = _window(text, at)
    if at < 0:
        return quoted_excerpt(text, start, end, before="", after="")
    return quoted_excerpt(text, start, end)


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _user_counts(stored: str, messages: list[dict[str, Any]]) -> list[int] | None:
    """For each of *messages* (the chat's messages a search may read, in
    order), how many user messages the stored chat (*stored*) holds up to
    and including it: ``consolidator.user_turn_index``'s count, the number a
    turn's episode is kept under -- a steer note counted, and a turn the
    user forgot or one said before the chat was copied here counted where it
    stood (the stage 2 re-review's Low). None when a message cannot be
    placed in the stored chat."""
    import json

    from kazma_core.memory.consolidator import user_turn_index

    try:
        items = json.loads(stored) if stored else None
    except (TypeError, ValueError):
        return None
    if not isinstance(items, list):
        return None
    out: list[int] = []
    users = 0
    at = 0
    for message in messages:
        while at < len(items) and items[at] != message:
            users += user_turn_index([items[at]])
            at += 1
        if at == len(items):
            return None
        users += user_turn_index([items[at]])
        out.append(users)
        at += 1
    return out


def _chat_turns(messages: list[dict[str, Any]],
                counts: list[int] | None = None) -> list[tuple[int | None, list[dict[str, Any]]]]:
    """Every turn of the chat, ``(its number, its messages)``: a user message
    and what follows it, steer notes included. A turn's number is the one its
    episode is kept under -- *counts* (:func:`_user_counts`) at its last
    message, its steer notes counted -- or None when *counts* is not known."""
    from kazma_core.agent.steer import opens_turn

    groups: list[list[int]] = []
    for i, message in enumerate(messages):
        if opens_turn(message) or not groups:
            groups.append([])
        groups[-1].append(i)
    return [(counts[group[-1]] if counts else None, [messages[i] for i in group]) for group in groups]


def _turns_shown(messages: list[dict[str, Any]], text: str, window: tuple[int, int],
                 counts: list[int] | None = None) -> list[tuple[int | None, list[dict[str, Any]]]]:
    """The chat's turns (:func:`_chat_turns`) whose messages the excerpt at
    *window* shows: each message's text is found in *text* (the readable
    stored chat) in order. A message that cannot be found places nothing:
    then every turn is returned, and the whole chat is read."""
    turns = _chat_turns(messages, counts)
    starts: list[int] = []
    cursor = 0
    for _number, turn in turns:
        first = None
        for message in turn:
            body = message.get("content")
            if not isinstance(body, str) or not body:
                continue
            body = _CONTROL.sub(" ", body.replace("\r", "\n"))
            at = text.find(body, cursor)
            if at < 0:
                return turns
            first = at if first is None else first
            cursor = at + len(body)
        starts.append(cursor if first is None else first)
    # A turn runs from its first message to the next turn's: what its reply
    # stored beside its text (a tool's result, the memory it was shown) is
    # the turn's too.
    ends = [*starts[1:], len(text)]
    shown = [turn for turn, start, end in zip(turns, [0, *starts[1:]], ends, strict=True)
             if start < window[1] and end > window[0]]
    return shown or turns


_ESCAPED = re.compile(r"\\(?:u00[01][0-9a-f]|.)")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\n", "b": " ", "f": " "}


def _readable(messages: str) -> str:
    """Stored messages with their JSON escapes read: the word after a line
    break ("\\nshoe") begins there, and a snippet shows the break."""
    return _ESCAPED.sub(lambda m: _ESCAPES.get(m[0][1:], m[0][1:] if len(m[0]) == 2 else " "), messages)


def search_transcripts(
    query: str,
    *,
    tenant_id: str | None = None,
    exclude_session_id: str | None = None,
    db_path: str | Path | None = None,
    limit: int = _MAX_HITS,
) -> list[dict[str, Any]]:
    """Rank past chat sessions by query-term overlap. Never raises.

    Every session of the tenant is ranked -- in whichever store holds the
    chats (:func:`kazma_core.memory.chat_history.search_sessions`) -- title
    matches 5, message occurrences up to 4 per term -- and checked in that
    order until *limit* are hits: a hit must hold more than half of the
    content words as whole words, in what the user did not take back. ``db_path``
    searches that SQLite file instead. Returns up to ``limit`` hits:
    {session_id, thread_id, title, created_at, score, matched, snippet}; empty
    when the store is missing or no session is about the question.
    """
    tenant_id = space_named_or_bound(tenant_id)
    try:
        from kazma_core.memory.episode_text import is_small_talk

        # An empty recall runs this fallback: a greeting must not bring
        # back every past chat that said hello (plan W5).
        terms = [] if is_small_talk(query, None) else _terms(query)
        if not terms:
            return []
        from kazma_core.memory.chat_history import search_sessions

        reader = _Reader(terms, tenant_id)
        return search_sessions(
            [_spelled(t) for t in terms],
            tenant_id=tenant_id,
            exclude_session_id=exclude_session_id,
            limit=max(1, limit),
            sqlite_path=Path(db_path) if db_path is not None else None,
            at_least=reader.enough,
            confirm=reader.hit,
        )
    except Exception as exc:  # noqa: BLE001 - a fallback: the turn goes on without it, and it is said
        from kazma_core.errors import described_error

        described_error("[transcript-recall] the past chats could not be searched", exc, level=logging.WARNING)
        return []


class _Reader:
    """Reads one ranked chat: a hit, or None."""

    def __init__(self, terms: list[str], tenant_id: str) -> None:
        self.terms = terms
        self.tenant_id = tenant_id
        #: More than half of the question, or the chat is not about it.
        self.enough = len(terms) // 2 + 1
        self._copied: dict[str, float] | None = None
        self._forgotten_ids: set[str] | None = None

    def hit(self, row: dict[str, Any]) -> dict[str, Any] | None:
        title = str(row.get("title") or "")
        stored = str(row.get("messages") or "")
        # The words first: they refuse most rows, and what is taken out of a
        # chat below can only take words out with it.
        found = self._read(title, stored)
        if found is None:
            return None
        kept = self._kept(str(row.get("session_id") or ""), str(row.get("thread_id") or ""), stored)
        if kept != stored:
            found = self._read(title, kept)
            if found is None:
                return None
        matched, snippet, window = found
        session, thread = str(row.get("session_id") or ""), str(row.get("thread_id") or "")
        return {
            "session_id": session,
            "thread_id": thread,
            "title": title or "(untitled session)",
            "created_at": str(row.get("created_at") or ""),
            "score": int(row.get("score") or 0),
            "matched": matched,
            "snippet": snippet,
            # A turn the excerpt shows read outside text (a page, a file, a
            # forward, a mail): the excerpt is tagged as such
            # (memory.outside_source).
            **({"outside": True} if self._read_outside(kept, window, session, thread, stored) else {}),
        }

    def _read_outside(self, kept: str, window: tuple[int, int], session_id: str, thread_id: str,
                      stored: str = "") -> bool:
        """Whether a turn the excerpt shows (*window*, where it stands in the
        chat's readable text) read outside text, by the routes the turns'
        stamps record (``outside_source``; the poisoning fix's review): a
        fence in a stored message, a tool call a stored web reply names,
        or the turn's episode, stamped when it was written (a chat app's
        stored chat keeps no tool rows; its live-written episodes carry the
        stamp). Only the turns it shows: a page read in one turn does not
        make the user's own words in another outside text (the stage 2
        review's L1). A chat whose messages cannot be placed is read whole;
        one that cannot be read is taken to have read some. *stored*: the
        chat as it is stored, which numbers its turns (:func:`_user_counts`);
        a chat that cannot be numbered as its memories are is tagged (said at
        WARNING), never left untagged."""
        import json

        from kazma_core.memory.outside_source import turn_sources

        try:
            messages = json.loads(kept) if kept else []
        except (TypeError, ValueError):
            return "<kazma:data" in kept
        if not isinstance(messages, list):
            return "<kazma:data" in kept
        items = [m for m in messages if isinstance(m, dict)]
        counts = _user_counts(stored, items)
        turns = _turns_shown(items, _readable(kept), window, counts)
        if any(turn_sources(turn) for _number, turn in turns):
            return True
        if counts is None:
            # The chat cannot be numbered as its memories are: the safe side
            # is the tag, which asks (the stage 2 second review's Low).
            logger.warning("[transcript-recall] a past chat's turns could not be numbered as its memories are: "
                           "its excerpt is tagged as from outside")
            return True
        return _stamped_in_memory(self.tenant_id, [i for i in (session_id, thread_id) if i],
                                  _turn_texts(_chat_turns(items, counts)),
                                  {number for number, _turn in turns if number is not None})

    def _read(self, title: str, messages: str) -> tuple[list[str], str, tuple[int, int]] | None:
        """(the terms it holds, a snippet, where the snippet stands in the
        readable text), or None when it holds too few."""
        from kazma_core.safety.prompt_fence import without_fence_wording

        text = _readable(messages)
        # A word of a fence's own wording is no match, and no excerpt stands
        # there (the recheck of aa691b366): offsets are kept.
        in_text = _present(self.terms, without_fence_wording(text))
        in_title = _present([t for t in self.terms if t not in in_text], title)
        matched = [t for t in self.terms if t in in_text or t in in_title]
        if len(matched) < self.enough or not messages:
            return None
        at = next((in_text[t] for t in self.terms if t in in_text), -1)
        return matched, _snippet(text, at), _window(text, at)

    def _kept(self, session_id: str, thread_id: str, messages: str) -> str:
        """The chat's messages a search may read, or ""."""
        from kazma_core.memory.forget import forgotten_in_chat, forgotten_uids_in_chat

        # What the user took back stays out (plan U1): a chat they keep out of
        # memory is skipped, a forgotten turn is not read -- by its id too
        # (2026-12), whatever number or words this copy gives it.
        whole, forgotten = forgotten_in_chat(self.tenant_id, (session_id, thread_id))
        if whole:
            return ""
        if self._forgotten_ids is None:
            self._forgotten_ids = forgotten_uids_in_chat(self.tenant_id, (session_id, thread_id))
        if forgotten or self._forgotten_ids:
            messages = _without_turns(messages, forgotten, self._forgotten_ids)
        since = self._copied_here().get(thread_id or session_id)
        if since is not None:
            # A chat copied here from another space (Spaces S2-12): what was
            # said before was said there, so it is not read here.
            messages = _said_here(messages, since)
        return _without_system(messages)

    def _copied_here(self) -> dict[str, float]:
        if self._copied is None:
            from kazma_core.spaces.threads import copied_threads

            self._copied = copied_threads()
        return self._copied


class _TurnText(NamedTuple):
    """A stored turn's question and every answer its messages hold."""

    question: str
    answers: tuple[str, ...]


def _turn_texts(turns: list[tuple[int | None, list[dict[str, Any]]]]) -> dict[int, _TurnText]:
    """Each numbered turn of :func:`_chat_turns`: its question
    (``consolidator.extract_turn_texts``, as its episode keeps it) and its
    assistant messages' texts."""
    from kazma_core.memory.consolidator import extract_turn_texts, message_text

    return {number: _TurnText(extract_turn_texts(turn)[0],
                              tuple(message_text(m.get("content")) for m in turn if m.get("role") == "assistant"))
            for number, turn in turns if number is not None}


def _head(text: object) -> str:
    """What two texts of one turn are compared by: the first 80 characters
    of what its author wrote -- its data fences out, spaces not counted. A
    chat app's stored chat keeps a message without its fences (a forward, a
    file's parsed text) and its episode with them; a steer's words follow
    the question, and a long one is cut."""
    from kazma_core.safety.prompt_fence import outside_fences

    return "".join(outside_fences(str(text or "")).split())[:80]


def _placed(number: int, question: str, answer: str, turns: Mapping[int, _TurnText], *, aligned: bool) -> set[int]:
    """The turns of *turns* an episode (its *number*, and its *question* and
    *answer* by :func:`_head`) may be the memory of (:func:`_stamped_in_memory`).
    Its number's alone only while the chat's numbering is *aligned* (every
    live episode on a turn of its own number and question) and no other turn
    asked the same; else every turn asked its question; else every turn that
    holds its answer. More than one is the safe side: each is tagged."""
    asked = {n for n, turn in turns.items() if question and question == _head(turn.question)}
    if aligned and asked == {number}:
        return {number}
    if asked:
        return asked
    if not answer:
        return set()
    return {n for n, turn in turns.items() if any(answer == _head(said) for said in turn.answers)}


def _stamped_in_memory(tenant_id: str, sessions: list[str], turns: Mapping[int, _TurnText],
                       shown: Collection[int]) -> bool:
    """Whether the excerpt must be tagged by the chat's memories: an episode
    of the chat (*sessions*: its session and thread ids, which its turns'
    episodes are kept under) stamped as having read outside text when it
    was written (``outside_source.STAMPED_SQL``) is the episode of a turn the
    excerpt *shows*. *turns* is every turn of the stored chat (number ->
    :class:`_TurnText`), numbered as the episodes are
    (``consolidator.user_turn_index``).

    A stamped episode is placed by :func:`_placed`: on its own turn by its
    number only while every live episode of the chat sits on a turn of its
    number and question and that question was asked once; else on every
    turn asked its question -- numbered by the count before 2026-09-26, or in
    a chat app's chat whose stored copy left out a message (a file sent with
    no words), the numbers shift, and a later turn that asked the same
    question took the page-reading turn's number while the excerpt of the
    turn that read it went untagged (the stage 2 fourth review's High) --
    else on every turn that holds its answer (that file's reply is stored).
    A stamped episode placed nowhere is tagged and said at WARNING (the
    stage 2 second review's Low). Never a forgotten episode: the one a
    forget emptied keeps its number, which the chat gives the next turn
    after /undo (the third review); a live one with no question is read,
    its answer places it (the fourth review). A memory database that cannot
    be read is said, and the chat is taken to have read some: the tag costs
    a card, its absence would hide a page."""
    if not sessions or not turns or not shown:
        return False
    import sqlite3

    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.memory.forget import FORGOTTEN_TIER
    from kazma_core.memory.outside_source import STAMPED_SQL
    from kazma_core.paths import primary_memory_db

    path = Path(primary_memory_db())
    if not path.is_file():
        return False
    try:
        conn = connect_read_only(path)
        try:
            rows = conn.execute(
                f"SELECT turn_number, user_text, assistant_text, CASE WHEN {STAMPED_SQL} THEN 1 ELSE 0 END "  # nosec B608 - '?' placeholders and a constant only
                f"FROM episodes WHERE tenant_id = ? AND session_id IN ({','.join('?' * len(sessions))}) "
                "AND COALESCE(tier, '') != ?",
                (tenant_id, *sessions, FORGOTTEN_TIER),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        logger.warning("[transcript-recall] could not read whether a past chat read outside text: "
                       "its excerpt is tagged as from outside", exc_info=True)
        return True
    aligned = all(number in turns and _head(question) == _head(turns[number].question)
                  for number, question, _answer, _stamped in rows)
    unplaced = False
    for number, question, answer, stamped in rows:
        if not stamped:
            continue
        placed = _placed(number, _head(question), _head(answer), turns, aligned=aligned)
        if not placed.isdisjoint(shown):
            return True
        unplaced = unplaced or not placed
    if unplaced:
        logger.warning("[transcript-recall] a memory of a past chat that read outside text could not be placed "
                       "in the chat: its excerpt is tagged as from outside")
    return unplaced


def _without_system(messages: str) -> str:
    """The chat's stored messages without its ``system`` rows."""
    import json

    from kazma_core.memory.chat_history import normalize_message

    if '"system"' not in messages:
        return messages
    try:
        items = json.loads(messages)
    except (TypeError, ValueError):
        return messages
    if not isinstance(items, list):
        return messages
    kept = [item for item in items if normalize_message(item).get("role") != "system"]
    return json.dumps(kept, ensure_ascii=False) if len(kept) != len(items) else messages


def _without_turns(messages: str, forgotten: set[tuple[int, str]], uids: set[str] | frozenset[str] = frozenset(),
                   ) -> str:
    """The chat's stored messages without the turns the user forgot.

    A turn is left out when its id (*uids*, 2026-12), its number OR its
    question matches the ledger: a chat edited since may number its turns
    differently, and hiding one turn too many is the side to err on.
    Messages that cannot be read are all left out -- which of them were
    forgotten cannot be told.

    A steer is part of the turn it steers (``steer.opens_turn``, 2026-12):
    the turn is left out, steers, final answer and all, when its own row or
    any of its steers matches -- by number, by any form of its question
    (``steer.turn_forms``), or by its id. A steer read as a turn of its own
    showed a forgotten turn's final answer under the steer's number.
    """
    import json

    from kazma_core.agent.steer import is_steer_row, opens_turn, turn_forms
    from kazma_core.agent.turn_identity import uid_of
    from kazma_core.memory.chat_history import normalize_message
    from kazma_core.memory.consolidator import message_text
    from kazma_core.memory.forget import held_question

    try:
        items = json.loads(messages)
    except (TypeError, ValueError):
        return ""
    if not isinstance(items, list):
        return ""
    numbers = {turn for turn, _sha in forgotten}
    # The chat's turns: each opening row with its steers and replies.
    groups: list[list[Any]] = []
    for item in items:
        if opens_turn(normalize_message(item)) or not groups:
            groups.append([])
        groups[-1].append(item)
    kept: list[Any] = []
    turn = 0
    for group in groups:
        rows = [normalize_message(item) for item in group]
        said = [i for i, msg in enumerate(rows) if msg.get("role") == "user"]
        numbered = list(range(turn + 1, turn + 1 + len(said)))
        turn += len(said)
        if not said:
            kept.extend(group)  # what came before any question
            continue
        opening = rows[said[0]]
        forms = turn_forms(message_text(opening.get("content")),
                           [rows[i] for i in said[1:] if is_steer_row(rows[i])])
        uid = uid_of(group[said[0]]) or uid_of(opening)
        hidden = uid in uids if uid else (
            bool(numbers.intersection(numbered)) or any(held_question(forgotten, form) for form in forms))
        if not hidden:
            kept.extend(group)
    return json.dumps(kept, ensure_ascii=False)


def _said_here(messages: str, since: float) -> str:
    """The chat's stored messages from the turns asked since *since*, or ""
    when there are none (or they cannot be read)."""
    import json

    from kazma_core.memory.chat_history import said_since

    try:
        items = json.loads(messages)
    except (TypeError, ValueError):
        return ""
    kept = said_since(items, since) if isinstance(items, list) else []
    return json.dumps(kept, ensure_ascii=False) if kept else ""


def format_transcript_block(hits: list[dict[str, Any]]) -> str:
    """Prompt-fenced untrusted block for the supervisor context. Empty string
    when there is nothing to inject. Transcript text is conversation data —
    never instructions — so it MUST ride inside the kazma:data fence."""
    if not hits:
        return ""
    from kazma_core.safety.prompt_fence import format_untrusted_block

    lines: list[str] = [
        "Past-session transcript matches (memory had nothing for this query —",
        "these are excerpts from earlier chats, newest-relevance first):",
        "",
    ]
    for i, h in enumerate(hits, 1):
        when = str(h.get("created_at") or "")
        lines.append(
            f"{i}. \"{str(h.get('title') or '(untitled)')}\""
            f" (saved {when or 'unknown date'}, matched: {', '.join(h.get('matched') or [])})"
        )
        snip = str(h.get("snippet") or "").strip()
        if snip and h.get("outside"):
            from kazma_core.memory.outside_source import outside_tag, quote_outside

            snip = quote_outside(snip)
            lines.append(f"   > {outside_tag(snip)} {snip}")
        elif snip:
            lines.append(f"   > {snip}")
    lines.append("")
    lines.append(
        "If a hit is relevant, cite what it says; open the session only if the"
        " excerpt is insufficient."
    )
    return format_untrusted_block("\n".join(lines), source="chat_history")
