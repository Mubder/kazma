"""The copies memory holds of an old turn with a file, named as one turn (2026-12).

A web chat turn with an attached file, a web upload, or a chat app's file
with a caption, said before chat turns had ids (``agent/turn_identity.py``),
was written to memory twice:

* **the live copy**: the graph's message -- the user's words, the file's name
  and its text in a data fence (``attached_text.model_text``; an upload's
  ``[Attached: ...]`` lines, ``build_user_content``; a chat app's
  ``[Attached: ...]`` with the parsed excerpt fenced), numbered by the
  graph's state, under the chat key the post-turn writer held;
* **turn reconcile's copy** (``source: turn_reconcile``): the stored message
  -- the words and ``[Attached file: name]`` (``attached_text.display_text``),
  an upload's bare words, a chat app's row with its fences taken out --
  numbered by the stored chat, under its thread id, with no outside stamp.
  Until the one turn key (``limits.turn_key``, 2026-12) the two had two
  question hashes as well, so reconcile did not see the live copy.

Neither copy, nor the stored chat's row, carries a turn id: a forget of one
copy takes by its own number and question (``forget._forget_turn``), and
the other -- another number, and before the one key another hash -- stayed
in memory, recallable, after the user forgot the turn. Forgetting is final
(AGENTS.md section 15 I2), so this maintenance pass ("memory old file
copies") does once what forget could not:

* **Tie.** Each copy is tied to its stored turn by its text alone: the
  reconcile copy holds exactly the stored message (a row cut at 4,000
  characters, its start); the live copy holds it followed by the file -- with
  its fences taken out it is the stored message, or it is the stored message
  and then only attachment lines and fences. A copy that two stored turns
  hold is tied by a reconcile copy's own number alone, or not at all.
* **The user's word first.** A turn the ledger or the forget journal shows
  forgotten -- after the turn was said: a forget naming one of its copies,
  the exact text of its file copy, its reconcile copy's tombstone (number,
  time and question), or a live copy's tombstone written inside the turn with
  the turn's words -- has every copy still held forgotten as forget would
  (``forget.forget_episode``, journaled: a restored older memory loses them
  again).
* **One key.** The copies of a turn not forgotten are stamped with one key of
  their stored turn (``forget.TURN_COPY``): a later forget of either takes
  every copy, each by its own number and question, and the convergence pass
  finishes one cut short. Not the turn id itself: a forget by id takes only
  rows carrying the id, and the facts, notes and changes of an old turn carry
  none (they go by number).
* **Never a guess.** A copy whose chat is no longer stored, that no stored
  turn holds, that two stored turns hold, or whose turn's other copy was
  forgotten in a way the pass cannot check, is left as it is -- marked with
  its reason and counted. Nothing else is changed.
* **Once.** Each copy it decides on is marked in its metadata
  (:data:`MARK_KEY`), and a marked copy is never read again: a second pass
  changes nothing, and a pass cut by its budget goes on where it stopped. A
  restored older memory holds no marks, and is swept again.

**A steered turn** (2026-12) was kept the same way: its live copy held the
question with the steers' words (or, before 2026-12-01, a steer's note),
reconcile's the question alone (with no answer: the stored steer closed the
turn there), and in a chat app reconcile's copy of the steer read as a turn
of its own (``turn_reconcile.stored_steers``). Those copies are tied to the
stored turn their steers belong to, by the turn's forms
(``agent.steer.turn_forms``), and decided as above.

No embedding: no text changes. The chat store and the journal are read
before the write; the Postgres mirror is told after the commit (§15 D2).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from kazma_core.memory.chat_history import STORE_ERRORS
from kazma_core.memory.forget import FORGOTTEN_TIER, KNOWLEDGE_PROMOTION_SOURCES, TURN_COPY, TURN_UID, turn_copy_of
from kazma_core.memory.limits import LEGACY_TEXT_CUT
from kazma_core.spaces.row_work import install_statements
from kazma_core.spaces.scope import space_of_record

logger = logging.getLogger(__name__)

__all__ = ["CANDIDATE_SQL", "MARK_KEY", "STAMP_KEY", "STAMP_SQL", "SWEEP_VERSION", "file_copy_counts",
           "run_file_copy_pass"]

SWEEP_VERSION = 1
#: The metadata key a copy this pass decided on is marked with:
#: ``{"version", "state", "reason", "at"}``; state ``linked``, ``single``,
#: ``left`` or ``unrelated`` (a copy with no answer of a turn neither steered
#: nor carrying a file); a purged copy is a tombstone, which keeps no mark.
MARK_KEY = "file_copy"

#: What marks a message as carrying a file: a data fence, or an attachment
#: line (``own_words.holds_file_stub``'s two, the web's and the chat apps').
_FILE_MARKS = ("<kazma:data", "[Attached", "[Full document at")
#: What only the model's message adds after the user's words: a fence, an
#: upload's or a chat app's attachment line. Never the web's ``[Attached
#: file: name]``, which the stored message holds itself.
_MODEL_ONLY = ("<kazma:data", "[Attached:", "[Full document at")
#: Sources whose rows are no chat turn's copy: an agent's note, an imported
#: history, a swarm result, a benchmark's or an evaluation's seed, a
#: Knowledge Library excerpt.
_NOT_A_TURN = ("memory_store_tool", "history_import", "swarm_result", "benchmark", "golden_eval",
               *KNOWLEDGE_PROMOTION_SOURCES)
_RECONCILE = "turn_reconcile"
#: A tombstone that records no forget of its turn: an undo (the turn left
#: the stored chat), a retired duplicate, a retired Knowledge copy.
_NO_FORGET_OF_THE_TURN = ("rewind", "duplicate", "knowledge_promotion_retired")

_META = "CASE WHEN json_valid(metadata_json) THEN metadata_json ELSE '{}' END"
_NO_UID_SQL = f"COALESCE(json_extract({_META}, '$.{TURN_UID}'), '') = ''"
_UNMARKED_SQL = f"COALESCE(json_extract({_META}, '$.{MARK_KEY}.version'), 0) < {SWEEP_VERSION}"
_NO_COPY_KEY_SQL = f"COALESCE(json_extract({_META}, '$.{TURN_COPY}.turn'), '') = ''"
_SOURCE_SQL = f"COALESCE(json_extract({_META}, '$.source'), '')"

#: What marks a copy of a steered turn (2026-12): the live writer's
#: question before 2026-12-01 was the steer's note (``agent.steer``).
_STEER_MARKS = ("[KAZMA STEER] ", "[KAZMA STEER!] ")
#: A copy this pass has still to decide on: a turn's memory, not forgotten,
#: with no turn id, no key and no mark, whose question carries a file -- or
#: that may be a steered turn's copy: a steer's note, or turn reconcile's copy
#: with no answer (a steer stored before the answer closed the turn there).
CANDIDATE_SQL = (
    "substr(id, 1, 2) = 'e_' AND tier != 'forgotten' AND COALESCE(user_text, '') != '' "
    "AND session_id != 'memory_store' AND session_id NOT LIKE 'swarm:%' "
    f"AND {_NO_UID_SQL} AND {_NO_COPY_KEY_SQL} AND {_UNMARKED_SQL} "
    f"AND {_SOURCE_SQL} NOT IN ({', '.join(repr(s) for s in _NOT_A_TURN)}) "
    f"AND ({' OR '.join(f'instr(user_text, {m!r}) > 0' for m in _FILE_MARKS)} "
    f"OR {' OR '.join(f'instr(user_text, {m!r}) = 1' for m in _STEER_MARKS)} "
    f"OR ({_SOURCE_SQL} = 'turn_reconcile' AND COALESCE(assistant_text, '') = ''))"
)
_PAGE = 50

#: The metadata key a reconcile copy of a file turn is marked with once its
#: missing ``file`` stamp is decided: ``{"version", "state", "facts", "reason",
#: "at"}``; state ``stamped`` (``facts``: how many of its facts were
#: relabelled) or ``left`` (with its reason).
STAMP_KEY = "file_stamp"
#: Turn reconcile's copies of a stored message that carried a file, written
#: before it stamped them (2026-12-09): no ``file`` in their outside stamp,
#: so their facts were filed as the user's own statements.
STAMP_SQL = (
    "substr(id, 1, 2) = 'e_' AND tier != 'forgotten' AND COALESCE(user_text, '') != '' "
    f"AND {_SOURCE_SQL} = 'turn_reconcile' AND {_NO_UID_SQL} "
    "AND instr(user_text, '<kazma:data') = 0 "
    "AND (instr(user_text, '[Attached') > 0 OR instr(user_text, '[Full document at') > 0) "
    f"AND COALESCE(json_extract({_META}, '$.{STAMP_KEY}.version'), 0) < 2 "
    f"AND NOT EXISTS (SELECT 1 FROM json_each(CASE WHEN json_type({_META}, '$.outside') = 'array' "
    f"THEN json_extract({_META}, '$.outside') ELSE '[]' END) WHERE value = 'file')"
)


@dataclass(frozen=True)
class _Memory:
    """One episode of the chat, as the pass reads it."""

    id: str
    tenant: Any
    session: str
    turn: int
    #: The question as stored (compare-and-set, hashes) and stripped (ties).
    raw: str
    text: str
    source: str
    created_at: float
    forgotten: bool
    by: str
    uid: str
    copy: str
    marked: bool
    #: Its answer is not empty.
    answered: bool = True

    def candidate(self) -> bool:
        """Whether this pass decides on it (:data:`CANDIDATE_SQL`): a
        question with a file, or a steered turn's possible copy."""
        return (not self.marked and not self.copy
                and (any(x in self.text for x in _FILE_MARKS) or self.text.startswith(_STEER_MARKS)
                     or (self.source == _RECONCILE and not self.answered)))


@dataclass(frozen=True)
class _Turn:
    """One turn of the stored chat."""

    index: int
    question: str
    when: float | None
    uid: str
    #: Every question a memory of the turn may hold (``steer.turn_forms``):
    #: the question alone for a turn with no steer.
    forms: tuple[str, ...] = ()
    #: Its steers: ``(steer index, words, when, the row's text)``
    #: (``turn_reconcile.stored_steers``).
    steers: tuple[tuple[int, str, float | None, str], ...] = ()


@dataclass(frozen=True)
class _Forget:
    """A forget of one turn from before ids: a ledger row or a journal entry."""

    episode_id: str
    sha: str
    at: float
    turn: int


def _copy_key(owner: str, keys: list[str], index: int, question: str) -> str:
    """The key every copy of the stored turn *index* (its *question*) of the
    chat *keys* in the space *owner* is stamped with (``forget.TURN_COPY``).
    The same for the same turn whenever it is made: a restored older memory
    swept again names the turn as before."""
    from kazma_core.memory.forget import question_sha

    body = "\x1f".join([str(owner), *sorted(set(keys)), str(int(index)), question_sha(question)])
    return "t" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:31]


def _meta(raw: Any) -> dict[str, Any]:
    try:
        meta = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _memory(row: Any) -> _Memory:
    meta = _meta(row["metadata_json"])
    forgotten = meta.get("forgotten") if isinstance(meta.get("forgotten"), dict) else {}
    raw = str(row["user_text"] or "")
    return _Memory(
        id=str(row["id"]), tenant=row["tenant_id"], session=str(row["session_id"] or ""),
        turn=int(row["turn_number"] or 0), raw=raw, text=raw.strip(),
        source=str(meta.get("source") or ""), created_at=float(row["created_at"] or 0.0),
        forgotten=row["tier"] == FORGOTTEN_TIER, by=str(forgotten.get("by") or ""),
        uid=str(meta.get(TURN_UID) or ""), copy=turn_copy_of(meta)[0],
        marked=isinstance(meta.get(MARK_KEY), dict),
        answered=bool(str(row["assistant_text"] or "").strip()),
    )


#: How a copy's text holds a stored message, closest first: exactly (a row
#: the old cut left at 4,000 characters: its start); with its fences taken
#: out (the web's text file, a chat app's document); the message, then only
#: what the model's message adds (a web upload's lines).
_EXACT, _UNFENCED, _FOLLOWED = 0, 1, 2
#: A steered turn's copy (2026-12): the live writer's question with the
#: steers' words or a steer's note, or reconcile's copy of a steer read as a
#: turn of its own (its words, at the steer row's number and time).
_STEERED = 3


def _holds(text: str, question: str) -> int | None:
    """How *text* (a copy's question, stripped) holds the stored message
    *question*; None when it does not."""
    from kazma_core.safety.prompt_fence import without_fences

    if not question:
        return None
    if text == question or (len(question) > LEGACY_TEXT_CUT and question[:LEGACY_TEXT_CUT].strip() == text):
        return _EXACT
    if "<kazma:data" in text and without_fences(text).strip() == question:
        return _UNFENCED
    rest = text[len(question):] if text.startswith(question) else ""
    if rest and rest[0].isspace() and rest.lstrip().startswith(_MODEL_ONLY):
        return _FOLLOWED
    return None


def _file_form(text: str, question: str) -> bool:
    """Whether *text* is the stored message *question* with a file the
    stored message does not hold (the live copy's form)."""
    return _holds(text, question) in (_UNFENCED, _FOLLOWED)


def _steered(memory: _Memory, turn: _Turn) -> bool:
    """Whether *memory* is a copy of the steered *turn* other than its
    question alone: the live writer's (a form of the question with its
    steers, never reconcile's), or reconcile's copy of one of its steers read
    as a turn (the steer's words at its number and time)."""
    if not turn.steers:
        return False
    if memory.source != _RECONCILE:
        return memory.text in turn.forms[1:]
    return any(memory.text == words and memory.turn == index and when is not None
               and abs(memory.created_at - when) < 1e-3 for index, words, when, _row in turn.steers)


def _ties(memory: _Memory, turns: list[_Turn]) -> list[_Turn]:
    """The stored turns *memory* is a copy of, by its text, at the closest
    way any holds it: exactly the stored message, or -- a live copy -- the
    message with its file, or a steered turn's other copies."""
    ranked: dict[int, list[_Turn]] = {}
    for t in turns:
        how = _holds(memory.text, t.question)
        if how is None and _steered(memory, t):
            how = _STEERED
        if how is not None and (how in (_EXACT, _STEERED) or memory.source != _RECONCILE):
            ranked.setdefault(how, []).append(t)
    found = ranked[min(ranked)] if ranked else []
    if len(found) > 1 and memory.source == _RECONCILE:
        # Reconcile numbered its copy as the stored chat does: of two turns
        # holding the same message, the one at its number.
        own = [t for t in found if t.index == memory.turn]
        found = own if len(own) == 1 else found
    return found


def _is_file_turn(turn: _Turn, copies: list[_Memory]) -> bool:
    """Whether the turn is one memory kept twice: it carried a file, or a
    steer and one of its copies is a steered form."""
    from kazma_core.memory.own_words import holds_file_stub

    return holds_file_stub(turn.question) or "<kazma:data" in turn.question or any(
        _file_form(m.text, turn.question) or _steered(m, turn) for m in copies)


def _stored_turns(conversations: list[dict[str, Any]]) -> list[_Turn]:
    """Every turn of every stored copy of the chat, each ``(index,
    question)`` once (the primary store's row and a spooled copy hold the
    same turns)."""
    from kazma_core.agent.steer import turn_forms
    from kazma_core.memory.turn_reconcile import stored_steers, stored_turns

    seen: dict[tuple[int, str], _Turn] = {}
    for conv in conversations:
        messages = conv.get("messages") or []
        steered = stored_steers(messages)
        for index, question, when, uid in stored_turns(messages):
            question = str(question or "").strip()
            if not question:
                continue
            held = seen.get((int(index), question))
            steers = tuple(steered.get(int(index)) or ()) or (held.steers if held else ())
            forms = turn_forms(question, [{"role": "user", "content": row} for _i, _w, _t, row in steers])
            seen[(int(index), question)] = _Turn(
                int(index), question, held.when if held and held.when is not None else when,
                held.uid if held and held.uid else str(uid or ""), forms, steers)
    return sorted(seen.values(), key=lambda t: (t.index, t.question))


def _forgets(conn: sqlite3.Connection, owner: str, keys: list[str]) -> list[_Forget]:
    """The forgets of single turns from before ids in the chat *keys*: the
    ledger's rows with no turn id, and the forget journal's ``turn`` entries
    with none (a restored older ledger lacks a later row the journal keeps).
    A whole-chat row names no turn."""
    from kazma_core.memory import forget_journal
    from kazma_core.memory.tenant_view import ledger_reach

    marks = ",".join("?" for _ in keys)
    out: dict[tuple[str, str], _Forget] = {}
    try:
        rows = conn.execute(
            "SELECT episode_id, question_sha, forgotten_at, turn_number FROM memory_forgotten "
            f"WHERE tenant_id IN (?, ?) AND session_key IN ({marks}) AND turn_number > 0 AND turn_uid = ''",
            (*ledger_reach(owner), *keys)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc).lower():
            raise
        rows = []
    for eid, sha, at, turn in rows:
        out.setdefault((str(eid or ""), str(sha or "")),
                       _Forget(str(eid or ""), str(sha or ""), float(at or 0.0), int(turn or 0)))
    for entry in forget_journal.chat_entries("turn", tenant_id=owner, keys=keys):
        if entry.turn_uid or int(entry.turn_number or 0) <= 0:
            continue  # a turn with an id: the forget takes by it
        out.setdefault((entry.episode_id, entry.question_sha),
                       _Forget(entry.episode_id, entry.question_sha, float(entry.at), int(entry.turn_number)))
    return list(out.values())


class _Chat:
    """What the pass knows of one chat: its stored turns, its memories and
    the forgets of its turns from before ids."""

    def __init__(self, turns: list[_Turn], memories: list[_Memory], forgets: list[_Forget]) -> None:
        self.turns = turns
        self.memories = memories
        self.forgets = forgets
        self.tombs = {m.id: m for m in memories if m.forgotten}
        self.next_when = {t.index: self._next_when(t) for t in turns}

    def alone(self, turn: _Turn) -> bool:
        """Whether no other stored turn of the chat asks what *turn* asks
        (by any of its question hashes)."""
        from kazma_core.memory.forget import question_shas

        own = set(question_shas(turn.question))
        return not any(t is not turn and own.intersection(question_shas(t.question)) for t in self.turns)

    def _next_when(self, turn: _Turn) -> float | None:
        """When the next stored turn with a time was asked: a steer or a slash
        command is no turn of its own, and leaves a gap in the numbers."""
        later = [t for t in self.turns if t.index > turn.index and t.when is not None]
        return min(later, key=lambda t: t.index).when if later else None

    def forgotten(self, turn: _Turn, copies: list[_Memory], *, unproven: list[_Forget]) -> bool:
        """Whether the user forgot *turn*: a forget after it was said that
        names one of its *copies*, the exact text of its file copy, the turn
        itself by the stored chat's number (a turn said while the chat was
        kept out), its reconcile copy's tombstone, or a live copy's tombstone
        written inside the turn with its words. A forget that names the
        turn's question but proves nothing goes to *unproven*."""
        from kazma_core.memory.forget import question_shas

        ids = {m.id for m in copies}
        files = {question_shas(m.raw)[-1] for m in copies if _file_form(m.text, turn.question)}
        # A steered turn's copies hold its other forms, and reconcile's copy
        # of a steer its words: a forget of any of them named the turn.
        names = [*(turn.forms or (turn.question,)), *(words for _i, words, _w, _r in turn.steers)]
        own = {sha for name in names for sha in question_shas(name)}
        for f in self.forgets:
            if turn.when is not None and f.at < turn.when:
                continue  # forgotten before the turn was said: another turn's
            if f.episode_id in ids or (f.sha and f.sha in files):
                return True
            tomb = self.tombs.get(f.episode_id)
            if tomb is not None and tomb.by in _NO_FORGET_OF_THE_TURN:
                continue
            if f.sha not in own:
                continue
            if not f.episode_id and f.turn == turn.index and self.alone(turn):
                return True  # the ledger names the stored turn, by its number and question
            if tomb is not None and self._copy_of(tomb, turn):
                return True
            unproven.append(f)
        return False

    def _copy_of(self, tomb: _Memory, turn: _Turn) -> bool:
        """Whether the forgotten memory *tomb* (its question is the turn's,
        by the forget's hash) was a copy of *turn*: turn reconcile's, at the
        turn's number and time; or the live writer's, the one live memory of
        the chat written while the turn was the chat's newest, whose words no
        other stored turn has."""
        if tomb.uid:
            return False  # a turn with an id is another turn
        if tomb.source == _RECONCILE:
            # Its question, at the turn's number and time; or one of its
            # steers, read as a turn of its own at that steer's.
            return (tomb.turn == turn.index and (turn.when is None or abs(tomb.created_at - turn.when) < 1e-3)) or any(
                tomb.turn == index and when is not None and abs(tomb.created_at - when) < 1e-3
                for index, _words, when, _row in turn.steers)
        if turn.when is None or not self.alone(turn):
            return False
        end = self.next_when.get(turn.index)
        if end is None and any(t.index > turn.index for t in self.turns):
            return False  # a later turn with no time: the window cannot be closed
        inside = [m for m in self.memories if m.source != _RECONCILE and not m.uid
                  and turn.when <= m.created_at and (end is None or m.created_at < end)]
        return [m.id for m in inside] == [tomb.id]


@contextmanager
def _write(conn: sqlite3.Connection) -> Iterator[None]:
    """One write transaction on the pass's autocommit connection; what the
    body does not commit is rolled back on the way out."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.rollback()


def _mark_json(state: str, reason: str = "") -> str:
    return json.dumps({"version": SWEEP_VERSION, "state": state, **({"reason": reason} if reason else {}),
                       "at": round(time.time(), 3)})


def _mark(conn: sqlite3.Connection, memories: list[_Memory], state: str, reason: str = "") -> int:
    """Record the pass's verdict on each copy, once (a copy forgotten or
    changed meanwhile is left for the next pass)."""
    if not memories:
        return 0
    marked = 0
    with _write(conn):
        for m in memories:
            marked += conn.execute(
                f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{MARK_KEY}', json(?)) "
                "WHERE id = ? AND tenant_id IS ? AND tier != ? AND user_text = ?",
                (_mark_json(state, reason), m.id, m.tenant, FORGOTTEN_TIER, m.raw)).rowcount
        conn.commit()
    return marked


def _link(conn: sqlite3.Connection, memories: list[_Memory], key: str, keys: list[str]) -> bool:
    """Stamp every copy of one turn with its key and the chat's ids
    (``forget.TURN_COPY``), all or none: a copy forgotten, given an id or
    changed meanwhile leaves the turn to the next pass."""
    stamp = json.dumps({"turn": key, "chat": sorted(set(keys))}, ensure_ascii=False)
    with _write(conn):
        for m in memories:
            done = conn.execute(
                f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{TURN_COPY}', json(?), "
                f"'$.{MARK_KEY}', json(?)) WHERE id = ? AND tenant_id IS ? AND tier != ? AND user_text = ? "
                f"AND {_NO_UID_SQL}",
                (stamp, _mark_json("linked"), m.id, m.tenant, FORGOTTEN_TIER, m.raw)).rowcount
            if done != 1:
                return False  # rolled back by _write
        conn.commit()
    return True


def _purge(memories: list[_Memory], owner: str) -> int:
    """Forget each copy of a forgotten turn as forget would, journaled.
    Returns how many were forgotten."""
    from kazma_core.memory.forget import forget_episode

    done = 0
    for m in memories:
        out = forget_episode(m.id, tenant_id=owner, by="ledger")
        if out.get("ok"):
            done += 1
        else:
            logger.warning("[memory] old file copies: copy %s of a forgotten turn was NOT forgotten (%s); "
                           "the next pass tries again", m.id, out.get("error") or "a step failed")
    return done


def _chat_memories(conn: sqlite3.Connection, tenant: Any, keys: list[str]) -> list[_Memory]:
    marks = ",".join("?" for _ in keys)
    return [_memory(r) for r in conn.execute(
        "SELECT id, tenant_id, session_id, turn_number, user_text, assistant_text, tier, created_at, metadata_json "
        f"FROM episodes WHERE tenant_id IS ? AND session_id IN ({marks}) AND substr(id, 1, 2) = 'e_' "
        f"AND {_SOURCE_SQL} NOT IN ({', '.join('?' for _ in _NOT_A_TURN)}) ORDER BY id",
        (tenant, *keys, *_NOT_A_TURN)).fetchall()]


def _sweep_chat(conn: sqlite3.Connection, first: _Memory, report: dict[str, Any]) -> set[str]:
    """Decide on every copy of the chat *first* is in. Returns the ids of the
    candidates it looked at (decided, or left to the next pass)."""
    from kazma_core.memory.chat_history import conversations_for

    owner = space_of_record(first.tenant)
    try:
        conversations = conversations_for(first.session, strict=True, tenant_id=owner)
    except STORE_ERRORS:
        report["waiting"] += 1  # the chat store cannot be read now: never a verdict
        return {first.id}
    keys = list(dict.fromkeys([first.session, *(str(c.get(k) or "") for c in conversations
                                                for k in ("session_id", "thread_id"))]))
    keys = [k for k in keys if k]
    memories = _chat_memories(conn, first.tenant, keys)
    alive = [m for m in memories if not m.forgotten and not m.uid]
    candidates = [m for m in alive if m.candidate()]
    if not conversations:
        _left(conn, candidates, "chat_not_stored", report)
        return {m.id for m in candidates} | {first.id}
    turns = _stored_turns(conversations)
    chat = _Chat(turns, memories, _forgets(conn, owner, keys))
    groups: dict[tuple[int, str], list[_Memory]] = {}
    for m in alive:
        if m.copy:
            continue  # linked already
        found = _ties(m, turns)
        if len(found) == 1 and not found[0].uid:
            groups.setdefault((found[0].index, found[0].question), []).append(m)
        elif m in candidates:
            _left(conn, [m], "asked_more_than_once" if len(found) > 1 else "no_stored_turn", report)
    for turn in turns:
        copies = groups.get((turn.index, turn.question)) or []
        if not copies:
            continue
        if not _is_file_turn(turn, copies):
            # A copy with no answer of a turn that neither carried a file nor
            # was steered: one memory, nothing to tie. Decided, once.
            report["unrelated"] += _mark(conn, [m for m in copies if m in candidates], "unrelated")
            continue
        unproven: list[_Forget] = []
        if chat.forgotten(turn, copies, unproven=unproven):
            from kazma_core.memory.old_turn_damage import shares_its_number

            shared = [m for m in copies if shares_its_number(conn, m, keys)]
            if shared:
                _left(conn, shared, "number_shared", report)
            report["purged"] += _purge([m for m in copies if m not in shared], owner)
        elif len(copies) > 1:
            if _link(conn, copies, _copy_key(owner, keys, turn.index, turn.question), keys):
                report["linked"] += len(copies)
                report["turns_linked"] += 1
                from kazma_core.memory.state_backend import remirror_episodes

                remirror_episodes(conn, [m.id for m in copies])
            else:
                report["changed"] += len(copies)
        else:
            lone = [m for m in copies if not m.marked]
            if unproven or _orphan_forget(chat, turn, copies):
                _left(conn, lone, "forget_unverified", report)
            else:
                report["single"] += _mark(conn, lone, "single")
    return {m.id for m in candidates} | {first.id}


def _orphan_forget(chat: _Chat, turn: _Turn, copies: list[_Memory]) -> bool:
    """Whether the turn's live copy is missing while the chat holds a forget
    after the turn whose question no stored turn has -- what a forgotten live
    copy, its file's text in its question, leaves: the copy may be that
    turn's, and the pass cannot tell."""
    from kazma_core.memory.forget import question_shas

    if any(m.source != _RECONCILE for m in copies):
        return False
    named = {sha for t in chat.turns for sha in question_shas(t.question)}
    named |= {sha for m in chat.memories if not m.forgotten for sha in question_shas(m.raw)}
    held = {m.id for m in chat.memories if not m.forgotten}
    return any(f.sha and f.sha not in named and f.episode_id not in held
               and (turn.when is None or f.at >= turn.when)
               and chat.tombs.get(f.episode_id, None) is not None
               and chat.tombs[f.episode_id].by not in _NO_FORGET_OF_THE_TURN
               for f in chat.forgets)


def _left(conn: sqlite3.Connection, memories: list[_Memory], reason: str, report: dict[str, Any]) -> None:
    fresh = [m for m in memories if not m.marked]
    n = _mark(conn, fresh, "left", reason)
    if n:
        report["left"][reason] = report["left"].get(reason, 0) + n
        logger.info("[memory] old file copies: %d copie(s) left as they are (%s): %s", n, reason,
                    ", ".join(m.id for m in fresh[:20]))


@install_statements("the old file copies pass reads every space's chats and memories; each copy is decided "
                    "in its own space")
def run_file_copy_pass(*, time_budget_s: float = 60.0) -> dict[str, Any]:
    """One pass over the primary memory database (the 15-minute maintenance
    cadence). Returns what it did: copies ``linked`` (and ``turns_linked``),
    ``purged``, ``single``, ``left`` by reason, ``changed`` (decided next
    pass), ``waiting`` (the chat store could not be read)."""
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.paths import primary_memory_db

    report: dict[str, Any] = {"linked": 0, "turns_linked": 0, "purged": 0, "single": 0, "changed": 0,
                              "waiting": 0, "unrelated": 0, "left": {}, "stamped": 0, "facts_relabelled": 0,
                              "relabelled_ids": [], "stamp_left": 0, "stamp_left_ids": []}
    db = primary_memory_db()
    if not db or not os.path.isfile(db):
        return report
    deadline = time.monotonic() + time_budget_s
    conn = sqlite3.connect(db, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        apply_sqlite_pragmas(conn, busy_timeout=15000)
        after, seen = "", set()
        while time.monotonic() < deadline:
            rows = conn.execute(
                "SELECT id, tenant_id, session_id, turn_number, user_text, assistant_text, tier, created_at, "
                f"metadata_json FROM episodes WHERE {CANDIDATE_SQL} AND id > ? ORDER BY id LIMIT ?",
                (after, _PAGE)).fetchall()
            if not rows:
                break
            for row in rows:
                after = str(row["id"])
                if after in seen:
                    continue
                if time.monotonic() >= deadline:
                    break
                seen |= _sweep_chat(conn, _memory(row), report)
        if time.monotonic() < deadline:
            _stamp_file_copies(conn, report, deadline)
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc).lower():
            raise  # locked or busy: the maintenance runner counts and reports it (Memory audit M20)
        logger.debug("[file_turn_copies] memory database not ready", exc_info=True)
    finally:
        conn.close()
    if report["stamped"] or report["stamp_left"]:
        logger.log(logging.WARNING if report["facts_relabelled"] else logging.INFO,
                   "[memory] old file copies: %d reconcile copie(s) of a turn with a file stamped as one, %d of "
                   "their fact(s) relabelled as read from outside text (%s), %d left unstamped (the stored turn "
                   "does not prove it: %s)", report["stamped"], report["facts_relabelled"],
                   ", ".join(report["relabelled_ids"][:20]) or "none", report["stamp_left"],
                   ", ".join(report["stamp_left_ids"][:20]) or "none")
    left = sum(report["left"].values())
    if report["purged"] or report["linked"] or left or report["unrelated"]:
        logger.log(logging.WARNING if report["purged"] else logging.INFO,
                   "[memory] old file copies: %d copie(s) of %d turn(s) re-keyed so a forget takes them all, "
                   "%d copie(s) of turns already forgotten forgotten now, %d left as they are (%s), %d the "
                   "only copy of their turn, %d with no answer of a turn neither steered nor with a file",
                   report["linked"], report["turns_linked"], report["purged"], left,
                   ", ".join(f"{k}: {v}" for k, v in sorted(report["left"].items())) or "none", report["single"],
                   report["unrelated"])
    return report


def _stamp_file_copies(conn: sqlite3.Connection, report: dict[str, Any], deadline: float) -> None:
    """Stamp ``file`` on turn reconcile's copies of a stored message that
    carried a file, written before reconcile stamped them, and relabel their
    facts as read from outside text where the user's own words do not hold
    them (``outside_relabel.relabel_turn_facts``) -- what the stored turn
    proves: the same message, at the copy's number and time, holding a file's
    stub. A copy whose chat is gone or no longer holds that message is left,
    marked, and counted. Each copy is decided once."""
    after = ""
    while time.monotonic() < deadline:
        rows = conn.execute(
            "SELECT id, tenant_id, session_id, turn_number, user_text, assistant_text, tier, created_at, "
            f"metadata_json FROM episodes WHERE {STAMP_SQL} AND id > ? ORDER BY id LIMIT ?", (after, _PAGE)).fetchall()
        if not rows:
            return
        for row in rows:
            after = str(row["id"])
            if time.monotonic() >= deadline:
                return
            _stamp_one(conn, _memory(row), report)


def _stamp_one(conn: sqlite3.Connection, copy: _Memory, report: dict[str, Any]) -> None:
    from kazma_core.memory.chat_history import conversations_for
    from kazma_core.memory.own_words import holds_file_stub
    from kazma_core.memory.schema_v2 import ensure_ops_schema

    owner = space_of_record(copy.tenant)
    try:
        conversations = conversations_for(copy.session, strict=True, tenant_id=owner)
    except STORE_ERRORS:
        report["waiting"] += 1  # never a verdict without the stored chat
        return
    turns = _stored_turns(conversations)
    # Some chat exports omit timestamps. Require an unambiguous stored
    # question at that index and keep the episode time for fact matching.
    same_index = [t for t in turns if t.index == copy.turn]
    proven = any((len(same_index) == 1 if t.when is None else abs(t.when - copy.created_at) < 1e-3)
                 and t.question == copy.text and holds_file_stub(t.question) and "<kazma:data" not in t.question
                 for t in same_index)
    if not proven:
        if _stamp(conn, copy, {"state": "left", "reason": "chat_not_stored" if not conversations else
                               "no_stored_turn"}, add_file=False):
            report["stamp_left"] += 1
            report["stamp_left_ids"].append(copy.id)
        return
    if not _stamp(conn, copy, {"state": "stamped"}, add_file=True):
        report["changed"] += 1
        return
    report["stamped"] += 1
    from kazma_core.memory.outside_relabel import relabel_turn_facts
    from kazma_core.paths import memory_ops_db

    ops = sqlite3.connect(memory_ops_db(), timeout=15)
    try:
        ensure_ops_schema(ops)
        out = relabel_turn_facts(conn, ops, tenant=copy.tenant, session=copy.session, turn=copy.turn,
                                 at=copy.created_at, user_text=copy.raw, actor="maintenance:memory old file copies",
                                 reason="its turn carried a file: a reconcile copy written before the file stamp")
    finally:
        ops.close()
    if out["relabelled"]:
        with _write(conn):
            conn.execute(f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{STAMP_KEY}.facts', ?) "
                         "WHERE id = ? AND tenant_id IS ?", (out["relabelled"], copy.id, copy.tenant))
            conn.commit()
        from kazma_core.memory.state_backend import remirror_belief_by_id

        for bid in out["ids"]:
            remirror_belief_by_id(conn, bid)
    report["facts_relabelled"] += out["relabelled"]
    report["relabelled_ids"].extend(out["ids"])


def _stamp(conn: sqlite3.Connection, copy: _Memory, mark: dict[str, Any], *, add_file: bool) -> bool:
    """Mark the copy's verdict, and with *add_file* add ``file`` to its
    outside stamp, in one write: a copy forgotten or changed meanwhile is
    left for the next pass."""
    stamp = json.dumps({"version": 2, **mark, "at": round(time.time(), 3)})
    outside = "json_set(json_set({m}, '$.{k}', json(?)), '$.outside', json(?))"
    with _write(conn):
        meta = _meta(conn.execute("SELECT metadata_json FROM episodes WHERE id = ? AND tenant_id IS ?",
                                  (copy.id, copy.tenant)).fetchone()[0])
        kinds = sorted({*(str(k) for k in (meta.get("outside") or []) if k), "file"})
        if add_file:
            done = conn.execute(
                f"UPDATE episodes SET metadata_json = {outside.format(m=_META, k=STAMP_KEY)} "
                "WHERE id = ? AND tenant_id IS ? AND tier != ? AND user_text = ?",
                (stamp, json.dumps(kinds), copy.id, copy.tenant, FORGOTTEN_TIER, copy.raw)).rowcount
        else:
            done = conn.execute(
                f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{STAMP_KEY}', json(?)) "
                "WHERE id = ? AND tenant_id IS ? AND tier != ? AND user_text = ?",
                (stamp, copy.id, copy.tenant, FORGOTTEN_TIER, copy.raw)).rowcount
        conn.commit()
    return done == 1


def file_copy_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """The copies this pass has decided on, by verdict (``linked``,
    ``single``, ``left:<reason>``), and those it has still to look at
    (``waiting``)."""
    out: dict[str, int] = {}
    for state, reason, n in conn.execute(
            f"SELECT json_extract({_META}, '$.{MARK_KEY}.state'), json_extract({_META}, '$.{MARK_KEY}.reason'), "
            f"COUNT(*) FROM episodes WHERE json_extract({_META}, '$.{MARK_KEY}.state') IS NOT NULL GROUP BY 1, 2"):
        name = f"left:{reason}" if state == "left" and reason else str(state)
        out[name] = out.get(name, 0) + int(n)
    out["waiting"] = int(conn.execute(f"SELECT COUNT(*) FROM episodes WHERE {CANDIDATE_SQL}").fetchone()[0])
    # The file stamps decided on reconcile's copies, and their facts relabelled.
    for state, reason, n, facts in conn.execute(
            f"SELECT json_extract({_META}, '$.{STAMP_KEY}.state'), json_extract({_META}, '$.{STAMP_KEY}.reason'), "
            f"COUNT(*), SUM(COALESCE(json_extract({_META}, '$.{STAMP_KEY}.facts'), 0)) FROM episodes "
            f"WHERE json_extract({_META}, '$.{STAMP_KEY}.state') IS NOT NULL GROUP BY 1, 2"):
        name = f"stamp_left:{reason}" if state == "left" else "stamped"
        out[name] = out.get(name, 0) + int(n)
        out["facts_relabelled"] = out.get("facts_relabelled", 0) + int(facts or 0)
    out["stamp_waiting"] = int(conn.execute(f"SELECT COUNT(*) FROM episodes WHERE {STAMP_SQL}").fetchone()[0])
    return out
