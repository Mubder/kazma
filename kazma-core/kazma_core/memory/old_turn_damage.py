"""What memory kept of three old forgetting bugs, found, counted and -- where
the stores prove it -- repaired (2026-12).

Until chat turns had ids (``agent/turn_identity.py``, 2026-12-10) the forget
ledger named a forgotten turn by its chat, its number and a hash of its
question, and the number was a count of the user messages of whatever list a
writer held: the live writer counted the graph's state, turn reconcile the
stored chat. The two differ after a context trim, a continue message, a fork
or a chat app's message that is only a file. Three kinds of damage followed,
each stopped since, none counted or repaired on an install that already held
it:

1. **Forgotten turns written back** (:data:`WRITTEN_BACK`). A person forgot a
   memory; a later turn reconcile pass counted the stored chat, got another
   number, asked the ledger for (that number, the question), was not refused,
   and wrote the question and its answer back (``source: turn_reconcile``),
   with its vector, its mirror row and its facts learned again. A forget of
   the chat's whole past let back every turn its memory had numbered
   otherwise, and every turn the live writer had missed.
2. **Kept-out turns written back** (:data:`KEPT_OUT`). What a chat said while
   "Don't remember this chat" was on was refused; when the chat was let back
   in the whole-chat row went, and the next reconcile pass wrote those turns.
3. **Facts emptied by number** (:data:`FACTS_EMPTIED`). Forgetting one turn
   emptied every fact of its number in the chat; after a trim two turns can
   share one, so the other turn -- still remembered -- lost its facts (and
   that number's changes, notes, lessons and Time Travel steps, which keep
   nothing to count by).

This maintenance pass ("memory old turn damage", after "memory old file
copies") reads the memory database for candidates and decides each once:

* **Kinds 1 and 2: forgotten through the normal forget, on proof.** A copy
  turn reconcile wrote (no turn id, no file: a turn with a file is "memory
  old file copies"' to decide) is tied to its stored turn exactly -- the
  stored chat's number and the user message's own time, which reconcile
  stamped on it. It is forgotten (``forget.forget_episode``, journaled, so a
  restored older memory loses it again; the vector, the remote index, the
  mirror and its facts with it) when the forget ledger or the forget journal
  proves the person took that turn back after it was said: a forget of the
  chat's past after it; a forget of the same question tied to that stored
  turn (the forgotten copy's tombstone: reconcile's at the turn's number and
  time, or the live writer's written inside the turn); forgets of the
  question that every turn of it said before them must account for, counted
  -- a question asked twice and forgotten once keeps one; a keep-out span of
  the journal (or the ledger's whole-chat row) around the turn's time.
* **Never another turn's.** A forget of a turn from before ids takes its
  facts, notes, changes and lessons by number. A copy whose chat still
  remembers another memory, note or fact of that number is left
  (``number_shared``): forgetting it would reach them.
* **Never a guess.** A copy whose turn the records name but cannot prove
  forgotten (``forget_unverified``), whose chat a keep-out began before the
  journal existed (``keep_out_unproven``), whose stored turn is gone
  (``no_stored_turn``, ``chat_not_stored``) or whose forget failed is left
  as it is, marked with its reason, counted and listed in the log. A copy no
  record names is marked ``kept``.
* **Kind 3: counted.** The data of an emptied fact is gone; nothing invents
  it. A fact emptied by a forget of another turn of its number -- the
  ledger's row of that number names another question, the fact's own memory
  (its session, number and the time it was stated at) is remembered, and no
  forget by text or of the fact itself named it -- is counted on that memory
  (:data:`FACTS_MARK_KEY`), its id listed. With
  ``memory.v2.relearn_emptied_facts`` on (off unless the owner turns it on),
  the deep fact pass is queued again for such a memory, a few a pass, one
  model call each -- only where nothing of that turn was forgotten by text
  or by id, so it cannot learn back what a person took back.
* **Once.** Every candidate is marked (:data:`MARK_KEY`) or forgotten; a
  marked one is never read again, so a second pass changes nothing. A
  restored older memory holds no marks and is swept again.

The chat store and the journal are read before any write; marks are short
write transactions with no slow call inside, and ``forget_episode`` keeps
its own order (§15 D2).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from kazma_core.memory.chat_history import STORE_ERRORS
from kazma_core.memory.config import RELEARN_EMPTIED_FACTS_KEY
from kazma_core.memory.forget import FORGOTTEN_TIER, KNOWLEDGE_PROMOTION_SOURCES, TURN_COPY, TURN_UID
from kazma_core.spaces.row_work import install_statements
from kazma_core.spaces.scope import space_of_record

if TYPE_CHECKING:
    from kazma_core.memory.file_turn_copies import _Memory as FileMemory

logger = logging.getLogger(__name__)

__all__ = [
    "BY_KEPT_OUT",
    "BY_WRITTEN_BACK",
    "CANDIDATE_SQL",
    "FACTS_EMPTIED",
    "FACTS_MARK_KEY",
    "KEPT_OUT",
    "MARK_KEY",
    "RELEARN_KEY",
    "SWEEP_VERSION",
    "WRITTEN_BACK",
    "old_damage_counts",
    "run_old_damage_pass",
    "shares_its_number",
]

SWEEP_VERSION = 2
#: The three kinds, as the report and the marks name them.
WRITTEN_BACK, KEPT_OUT, FACTS_EMPTIED = "written_back", "kept_out", "facts_emptied"
#: A copy's verdict: ``{"version", "kind", "state", "reason", "at"}``; state
#: ``kept`` or ``left`` (a copy forgotten is a tombstone, which keeps none).
MARK_KEY = "old_damage"
#: On a remembered memory whose facts another turn's forget emptied:
#: ``{"version", "facts", "ids", "relearn", "at"}``.
FACTS_MARK_KEY = "facts_emptied_by_number"
#: The tombstone's ``forgotten.by`` of a copy this pass forgot.
BY_WRITTEN_BACK, BY_KEPT_OUT = "old_written_back", "old_kept_out"
#: The setting that queues the deep fact pass again for a memory whose facts
#: another turn's forget emptied (one model call each). Off by default.
RELEARN_KEY = RELEARN_EMPTIED_FACTS_KEY
#: Memories queued for their deep pass again in one pass, at most.
RELEARN_PER_PASS = 10

_RECONCILE = "turn_reconcile"
#: Sources whose rows are no chat turn's copy.
_NOT_A_TURN = ("memory_store_tool", "history_import", "swarm_result", "benchmark", "golden_eval",
               *KNOWLEDGE_PROMOTION_SOURCES)
#: What marks a question as carrying a file: "memory old file copies" decides
#: those turns (``file_turn_copies``).
_FILE_MARKS = ("<kazma:data", "[Attached", "[Full document at")
#: A tombstone that records no forget of its turn: an undo (the turn left the
#: stored chat), a retired duplicate, a retired Knowledge copy.
_NOT_A_FORGET = ("rewind", "duplicate", "knowledge_promotion_retired")
#: Two times of one row, as SQLite gives a REAL back.
_SAME_TIME = 1e-3
#: A member's entry forgotten this close to a fact's forget: the fact may be
#: that entry's, not a turn's (seconds).
_ENTRY_NEAR_S = 120.0
_PAGE = 100

_META = "CASE WHEN json_valid(metadata_json) THEN metadata_json ELSE '{}' END"
_NO_UID_SQL = f"COALESCE(json_extract({_META}, '$.{TURN_UID}'), '') = ''"
_UNMARKED_SQL = f"COALESCE(json_extract({_META}, '$.{MARK_KEY}.version'), 0) < {SWEEP_VERSION}"
_SOURCE_SQL = f"COALESCE(json_extract({_META}, '$.source'), '')"
_NO_FILE_SQL = " AND ".join(f"instr(user_text, {m!r}) = 0" for m in _FILE_MARKS)

#: A copy this pass has still to decide on: turn reconcile's memory of a turn
#: from before ids, not forgotten, with no file, no mark and no other copy's
#: key (``file_turn_copies``' ``copy_of_turn``).
CANDIDATE_SQL = (
    "substr(id, 1, 2) = 'e_' AND tier != 'forgotten' AND COALESCE(user_text, '') != '' "
    f"AND {_SOURCE_SQL} = '{_RECONCILE}' AND {_NO_UID_SQL} AND {_UNMARKED_SQL} AND {_NO_FILE_SQL} "
    f"AND json_extract({_META}, '$.{TURN_COPY}.turn') IS NULL"
)


# ── what the pass reads ───────────────────────────────────────────────────


@dataclass(frozen=True)
class _Memory:
    """One episode of a chat, as the pass reads it."""

    id: str
    tenant: Any
    session: str
    turn: int
    raw: str
    source: str
    created_at: float
    forgotten: bool
    by: str
    uid: str
    marked: bool
    #: Holds ``forget.TURN_COPY``: one of the copies of an old turn with a
    #: file, which "memory old file copies" decided.
    copy: bool

    def candidate(self) -> bool:
        """Whether this pass decides on it: reconcile's memory of a turn from
        before ids, remembered, unmarked, with no file."""
        return (not self.forgotten and not self.uid and not self.marked and not self.copy
                and self.source == _RECONCILE and bool(self.raw)
                and not any(x in self.raw for x in _FILE_MARKS))


@dataclass(frozen=True)
class _Turn:
    """One turn of the stored chat."""

    index: int
    question: str
    when: float | None
    uid: str
    shas: frozenset[str]


@dataclass(frozen=True)
class _Forget:
    """One forget of one turn from before ids: the ledger's rows (one under
    each key of its chat) or the journal's ``turn`` entry."""

    tenant: str
    turn: int
    sha: str
    episode_id: str
    at: float


@dataclass
class _Records:
    """Every record of a forget or a keep-out the pass reads once: the
    ledger's rows from before ids and the journal's entries, by chat key."""

    forgets: dict[str, list[_Forget]] = field(default_factory=dict)
    #: ``key -> [(tenant, at)]``: forgets of a chat's whole past.
    chat_forgets: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    #: ``key -> [(tenant, at, kind)]``: ``keep_out`` / ``remember`` entries,
    #: and ``kept_out_now`` for the ledger's whole-chat row.
    keep_outs: dict[str, list[tuple[str, float, str]]] = field(default_factory=dict)
    #: Facts forgotten by a forget by text or by their own id.
    facts_forgotten_by_id: set[str] = field(default_factory=set)
    #: ``(space, at)`` of every forget by text or of a fact by its id.
    mention_forgets: list[tuple[str, float]] = field(default_factory=list)
    #: ``(space, at)`` of every forget of a member's entry.
    entry_forgets: list[tuple[str, float]] = field(default_factory=list)
    #: Every chat key a record names.
    named: set[str] = field(default_factory=set)


def _meta(raw: Any) -> dict[str, Any]:
    try:
        meta = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _memory(row: Any) -> _Memory:
    meta = _meta(row["metadata_json"])
    forgotten = meta.get("forgotten") if isinstance(meta.get("forgotten"), dict) else {}
    return _Memory(
        id=str(row["id"]), tenant=row["tenant_id"], session=str(row["session_id"] or ""),
        turn=int(row["turn_number"] or 0), raw=str(row["user_text"] or ""), source=str(meta.get("source") or ""),
        created_at=float(row["created_at"] or 0.0), forgotten=row["tier"] == FORGOTTEN_TIER,
        by=str(forgotten.get("by") or ""), uid=str(meta.get(TURN_UID) or ""),
        marked=isinstance(meta.get(MARK_KEY), dict) and int(meta[MARK_KEY].get("version") or 0) >= SWEEP_VERSION,
        copy=isinstance(meta.get(TURN_COPY), dict),
    )


def _same_time(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < _SAME_TIME


def _records(conn: sqlite3.Connection) -> _Records:
    """The ledger's rows of turns from before ids and every journal entry
    the pass needs, read once.

    One forget is one, however many records name it: the ledger writes a
    row under each key of its chat (all at one time), and the journal's
    ``turn`` entry is the same forget again. A forget of a memory is named by
    the memory's id; a row with none (a chat's forget, a remember) by its
    number, question and time."""
    from kazma_core.memory import forget_journal

    out = _Records()
    found: dict[tuple[str, ...], tuple[_Forget, set[str]]] = {}

    def add(ident: tuple[str, ...], keys: Iterable[str], f: _Forget) -> None:
        held = found.get(ident)
        if held is None:
            found[ident] = (f, set(keys))
        else:
            first = held[0] if held[0].at <= f.at else f
            found[ident] = (first, held[1] | set(keys))

    try:
        rows = conn.execute(
            "SELECT tenant_id, session_key, turn_number, question_sha, COALESCE(episode_id, ''), forgotten_at "
            "FROM memory_forgotten WHERE turn_uid = ''").fetchall()
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc).lower():
            raise
        rows = []
    for tenant, key, turn, sha, eid, at in rows:
        tenant, key, turn, sha, eid, at = str(tenant), str(key), int(turn or 0), str(sha or ""), str(eid), float(at)
        if turn == 0 and not sha:
            out.keep_outs.setdefault(key, []).append((tenant, at, "kept_out_now"))
        elif turn > 0 and sha:
            ident = (tenant, eid) if eid else (tenant, f"#{turn}", sha, repr(at))
            add(ident, [key], _Forget(tenant, turn, sha, eid, at))
    for e in forget_journal.entries_of("turn", "chat", "keep_out", "remember", "mentions", "entry"):
        keys = forget_journal.recorded_keys(e)
        tenant = str(e.tenant_id)
        if e.kind == "turn" and not e.turn_uid and int(e.turn_number or 0) > 0 and e.question_sha:
            eid = str(e.episode_id or "")
            ident = (tenant, eid) if eid else (tenant, f"#{e.turn_number}", str(e.question_sha), repr(float(e.at)))
            add(ident, keys, _Forget(tenant, int(e.turn_number), str(e.question_sha), eid, float(e.at)))
        elif e.kind == "chat":
            for k in keys:
                out.chat_forgets.setdefault(k, []).append((tenant, float(e.at)))
        elif e.kind in ("keep_out", "remember"):
            for k in keys:
                out.keep_outs.setdefault(k, []).append((tenant, float(e.at), e.kind))
        elif e.kind == "mentions":
            out.mention_forgets.append((space_of_record(tenant), float(e.at)))
            try:
                detail = json.loads(e.detail or "{}")
            except (TypeError, ValueError):
                detail = {}
            if isinstance(detail, dict):
                for part in ("facts", "archived"):
                    out.facts_forgotten_by_id.update(str(x) for x in detail.get(part) or [])
        elif e.kind == "entry":
            out.entry_forgets.append((space_of_record(tenant), float(e.at)))
    for f, keys in found.values():
        for k in keys:
            out.forgets.setdefault(k, []).append(f)
    out.named = set(out.forgets) | set(out.chat_forgets) | set(out.keep_outs)
    return out


# ── kinds 1 and 2: one chat ───────────────────────────────────────────────


class _Chat:
    """What the pass knows of one chat: its stored turns, its memories, and
    the records of forgets and keep-outs under its keys."""

    def __init__(self, *, owner: str, keys: list[str], turns: list[_Turn], memories: list[_Memory],
                 records: _Records) -> None:
        from kazma_core.memory.tenant_view import ledger_reach

        reach = set(ledger_reach(owner))
        self.owner, self.keys, self.turns, self.memories = owner, keys, turns, memories
        self.tombs = {m.id: m for m in memories if m.forgotten}
        forgets: dict[int, _Forget] = {}
        for k in keys:
            for f in records.forgets.get(k, []):
                if f.tenant in reach:
                    forgets[id(f)] = f
        self.forgets = list(forgets.values())
        self.chat_forgets = sorted({at for k in keys for t, at in records.chat_forgets.get(k, []) if t in reach})
        self.keep_outs = sorted({(at, kind) for k in keys for t, at, kind in records.keep_outs.get(k, [])
                                 if t in reach})
        self.next_when = {t.index: self._next_when(t) for t in turns}
        self._forgotten, self._unverified = self._decide_forgets()

    def _next_when(self, turn: _Turn) -> float | None:
        """When the next stored turn with a time was asked (a slash command
        leaves no turn of its own: the window runs on to the next)."""
        later = [t for t in self.turns if t.index > turn.index and t.when is not None]
        return min(later, key=lambda t: t.index).when if later else None

    def _closed(self, turn: _Turn) -> bool:
        """Whether *turn*'s window has an end, or nothing follows it."""
        return self.next_when.get(turn.index) is not None or not any(t.index > turn.index for t in self.turns)

    def _in_window(self, turn: _Turn, at: float) -> bool:
        """Whether *at* falls inside the turn: from its user message to the
        next one (a live copy is written when the turn closes)."""
        if turn.when is None or not self._closed(turn):
            return False
        end = self.next_when.get(turn.index)
        return turn.when <= at and (end is None or at < end)

    def _tie_live(self, memory: _Memory, of: list[_Turn]) -> _Turn | None:
        found = [t for t in of if self._in_window(t, memory.created_at)]
        return found[0] if len(found) == 1 else None

    def tie(self, memory: _Memory) -> _Turn | None:
        """The stored turn turn reconcile wrote *memory* from: the stored
        chat's number and the user message's own time, and its question."""
        from kazma_core.memory.forget import question_shas

        own = set(question_shas(memory.raw))
        found = [t for t in self.turns if t.index == memory.turn and _same_time(t.when, memory.created_at)
                 and own & t.shas and not t.uid]
        return found[0] if len(found) == 1 else None

    def _decide_forgets(self) -> tuple[set[int], set[int]]:
        """``(stored turns forgotten, stored turns a forget may name)`` by
        their index: each forget tied to the turn it took when its tombstone
        or its row says which; the rest counted against the turns of their
        question said before them that nothing else accounts for."""
        forgotten: set[int] = set()
        loose: dict[str, list[_Forget]] = {}
        for f in self.forgets:
            tomb = self.tombs.get(f.episode_id) if f.episode_id else None
            if tomb is not None and (tomb.by in _NOT_A_FORGET or tomb.uid):
                continue  # an undo, a retired copy: no forget of the turn
            of = [t for t in self.turns if f.sha in t.shas and not t.uid]
            if tomb is not None and tomb.source == _RECONCILE:
                tied = [t for t in of if t.index == tomb.turn and _same_time(t.when, tomb.created_at)]
            elif tomb is not None:
                one = self._tie_live(tomb, of)
                tied = [one] if one is not None else []
            elif not f.episode_id:
                # A row with no memory: written from the stored chat (a
                # chat's forget, a remember), so numbered as it numbers.
                tied = [t for t in of if t.index == f.turn]
            else:
                tied = []  # its memory is not in this copy: counted below
            tied = [t for t in tied if t.when is None or t.when <= f.at]
            if len(tied) == 1:
                forgotten.add(tied[0].index)
            else:
                loose.setdefault(f.sha, []).append(f)
        remembered = self._remembered_live()
        unverified: set[int] = set()
        for sha, fs in loose.items():
            open_turns = sorted((t for t in self.turns if sha in t.shas and not t.uid and t.index not in forgotten
                                 and t.index not in remembered and t.when is not None
                                 and t.when <= max(f.at for f in fs)), key=lambda t: t.when or 0.0)
            if not open_turns:
                continue
            if self._matched(open_turns, sorted(f.at for f in fs)):
                forgotten.update(t.index for t in open_turns)
            else:
                unverified.update(t.index for t in open_turns)
        # A turn said before a forget of its question that no record proves
        # it ahead of another: named, never proven.
        return forgotten, unverified - forgotten

    @staticmethod
    def _matched(turns: list[_Turn], times: list[float]) -> bool:
        """Whether every turn of *turns* (by time) can be the one a forget at
        one of *times* took, each forget one turn said before it."""
        if len(times) < len(turns):
            return False
        free = list(times)
        for t in turns:
            later = [x for x in free if x >= (t.when or 0.0)]
            if not later:
                return False
            free.remove(min(later))
        return True

    def _remembered_live(self) -> set[int]:
        """The stored turns a live copy (not reconcile's) still remembers:
        none of them is the one a forget of their question took."""
        out: set[int] = set()
        for m in self.memories:
            if m.forgotten or m.uid or m.source == _RECONCILE:
                continue
            one = self._tie_live(m, self.turns)
            if one is not None and one.shas & self._shas_of(m):
                out.add(one.index)
        return out

    @staticmethod
    def _shas_of(memory: _Memory) -> frozenset[str]:
        from kazma_core.memory.forget import question_shas

        return frozenset(question_shas(memory.raw))

    def chat_forget_after(self, at: float) -> bool:
        """Whether the chat's whole past was forgotten at or after *at*."""
        return any(when >= at for when in self.chat_forgets)

    def kept_out_at(self, when: float) -> str:
        """``"proven"`` when a keep-out span the records hold covers *when*;
        ``"unproven"`` when a "remember" after *when* has no keep-out the
        journal holds before it (the keep-out began before the journal);
        ``""`` otherwise."""
        start: float | None = None
        for at, kind in self.keep_outs:
            if kind in ("keep_out", "kept_out_now"):
                if start is None:
                    start = at
                if kind == "kept_out_now" and start <= when:
                    return "proven"  # kept out still, since before the turn
            elif kind == "remember":
                if start is not None and start <= when <= at:
                    return "proven"
                if start is None and when <= at:
                    return "unproven"
                start = None
        return "proven" if start is not None and start <= when else ""

    def decide(self, copy: _Memory) -> tuple[str, str]:
        """``(kind, "")`` for a copy to forget, ``("left", reason)`` or
        ``("kept", "")``."""
        turn = self.tie(copy)
        if self.chat_forget_after(copy.created_at):
            # Reconcile stamps the user message's time, or a later one (the
            # chat's) when the message kept none: the turn was said by then.
            return WRITTEN_BACK, ""
        if turn is None:
            if self.keep_outs:
                # The chat update time on a reconcile copy can be later
                # than "remember". It says nothing about the statement.
                return "left", "time_unknown"
            named = self._named(copy)
            if not named:
                return "kept", ""
            return "left", ("chat_not_stored" if not self.turns else "no_stored_turn")
        if turn.index in self._forgotten:
            return WRITTEN_BACK, ""
        kept_out = self.kept_out_at(turn.when) if turn.when is not None else ""
        if kept_out == "proven":
            return KEPT_OUT, ""
        if turn.index in self._unverified:
            return "left", "forget_unverified"
        if kept_out == "unproven":
            return "left", "keep_out_unproven"
        return "kept", ""

    def _named(self, copy: _Memory) -> bool:
        """Whether a record of the chat names the copy's question or a
        keep-out around its time."""
        own = self._shas_of(copy)
        return any(f.sha in own for f in self.forgets) or bool(self.kept_out_at(copy.created_at))


def shares_its_number(conn: sqlite3.Connection, copy: _Memory | FileMemory, keys: list[str]) -> bool:
    """Whether the chat still remembers another memory, note or fact of
    the copy's number: a forget of a turn from before ids takes them by
    number, and they are another turn's."""
    marks = ",".join("?" for _ in keys)
    others = conn.execute(
        f"SELECT 1 FROM episodes WHERE tenant_id = ? AND session_id IN ({marks}) AND turn_number = ? "
        f"AND id != ? AND tier != ? AND {_NO_UID_SQL} LIMIT 1",
        (copy.tenant, *keys, copy.turn, copy.id, FORGOTTEN_TIER)).fetchone()
    if others is not None:
        return True
    notes = conn.execute(
        f"SELECT 1 FROM episodes WHERE tenant_id = ? AND session_id = 'memory_store' AND tier != ? "
        f"AND json_valid(metadata_json) AND json_extract(metadata_json, '$.chat') IN ({marks}) "
        f"AND json_extract(metadata_json, '$.chat_turn') = ? AND {_NO_UID_SQL} LIMIT 1",
        (copy.tenant, FORGOTTEN_TIER, *keys, copy.turn)).fetchone()
    if notes is not None:
        return True
    # A fact the copy's own turn stated is stamped with its time.
    from kazma_core.memory.forget import TURN_SHA, question_shas

    facts = conn.execute(
        f"SELECT json_extract({_META}, '$.{TURN_SHA}') FROM beliefs WHERE tenant_id = ? "
        f"AND source_session IN ({marks}) AND source_turn = ? "
        f"AND object != '' AND {_NO_UID_SQL} AND abs(valid_from - ?) >= ?",
        (copy.tenant, *keys, copy.turn, copy.created_at, _SAME_TIME))
    own = question_shas(copy.raw)
    return any(sha not in own for (sha,) in facts)


def _stored_turns(conversations: list[dict[str, Any]]) -> list[_Turn]:
    """Every turn of every stored copy of the chat, each ``(index,
    question)`` once (the primary store's row and a spooled copy hold the
    same turns)."""
    from kazma_core.memory.forget import question_shas
    from kazma_core.memory.turn_reconcile import stored_turns

    seen: dict[tuple[int, str], _Turn] = {}
    for conv in conversations:
        for index, question, when, uid in stored_turns(conv.get("messages") or []):
            question = str(question or "")
            if not question.strip():
                continue
            held = seen.get((int(index), question))
            seen[(int(index), question)] = _Turn(
                int(index), question, held.when if held and held.when is not None else when,
                held.uid if held and held.uid else str(uid or ""), frozenset(question_shas(question)))
    return sorted(seen.values(), key=lambda t: (t.index, t.question))


def _chat_memories(conn: sqlite3.Connection, tenant: Any, keys: list[str]) -> list[_Memory]:
    marks = ",".join("?" for _ in keys)
    return [_memory(r) for r in conn.execute(
        "SELECT id, tenant_id, session_id, turn_number, user_text, tier, created_at, metadata_json "
        f"FROM episodes WHERE tenant_id IS ? AND session_id IN ({marks}) AND substr(id, 1, 2) = 'e_' "
        f"AND {_SOURCE_SQL} NOT IN ({', '.join('?' for _ in _NOT_A_TURN)}) ORDER BY id",
        (tenant, *keys, *_NOT_A_TURN)).fetchall()]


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


def _mark(conn: sqlite3.Connection, copies: list[_Memory], kind: str, state: str, reason: str = "") -> int:
    """Record the pass's verdict on each copy, once (a copy forgotten or
    changed meanwhile is left for the next pass)."""
    if not copies:
        return 0
    stamp = json.dumps({"version": SWEEP_VERSION, "kind": kind, "state": state,
                        **({"reason": reason} if reason else {}), "at": round(time.time(), 3)})
    marked = 0
    with _write(conn):
        for m in copies:
            marked += conn.execute(
                f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{MARK_KEY}', json(?)) "
                "WHERE id = ? AND tenant_id IS ? AND tier != ? AND user_text = ?",
                (stamp, m.id, m.tenant, FORGOTTEN_TIER, m.raw)).rowcount
        conn.commit()
    return marked


def _forget(copy: _Memory, owner: str, kind: str) -> bool:
    """Forget the copy as forget would, journaled."""
    from kazma_core.memory.forget import forget_episode

    out = forget_episode(copy.id, tenant_id=owner, by=BY_WRITTEN_BACK if kind == WRITTEN_BACK else BY_KEPT_OUT)
    if out.get("ok"):
        return True
    logger.warning("[memory] old turn damage: memory %s (%s) was NOT forgotten (%s); the next pass tries again",
                   copy.id, kind, out.get("error") or "a step failed")
    return False


def _sweep_chat(conn: sqlite3.Connection, first: _Memory, records: _Records, report: dict[str, Any]) -> set[str]:
    """Decide on every candidate of the chat *first* is in. Returns the ids
    it looked at."""
    from kazma_core.memory.chat_history import conversations_for
    from kazma_core.memory.forget import chat_keys

    owner = space_of_record(first.tenant)
    try:
        conversations = conversations_for(first.session, strict=True, tenant_id=owner)
    except STORE_ERRORS:
        report["waiting"] += 1  # the chat store cannot be read now: never a verdict
        return {first.id}
    keys = list(dict.fromkeys(k for k in [first.session, *(str(c.get(n) or "") for c in conversations
                                                           for n in ("session_id", "thread_id"))] if k))
    memories = _chat_memories(conn, first.tenant, keys)
    candidates = [m for m in memories if m.candidate()]
    if first.id not in {m.id for m in candidates}:
        candidates.append(first)
    if not records.named & set(keys):
        report["kept"] += _mark(conn, candidates, "", "kept")
        return {m.id for m in candidates}
    chat = _Chat(owner=owner, keys=keys, turns=_stored_turns(conversations), memories=memories, records=records)
    forget_keys: list[str] | None = None
    for copy in candidates:
        verdict, reason = chat.decide(copy)
        if verdict in (WRITTEN_BACK, KEPT_OUT):
            if forget_keys is None:
                forget_keys = list(dict.fromkeys([*keys, *chat_keys(first.session, tenant_id=owner)]))
            if shares_its_number(conn, copy, forget_keys):
                _left(conn, [copy], verdict, "number_shared", report)
            elif _forget(copy, owner, verdict):
                report[verdict] += 1
                report["forgotten_ids"].append(copy.id)
            else:
                report["failed"] += 1
        elif verdict == "left":
            _left(conn, [copy], KEPT_OUT if reason in ("keep_out_unproven", "time_unknown") else WRITTEN_BACK, reason, report)
        else:
            report["kept"] += _mark(conn, [copy], "", "kept")
    return {m.id for m in candidates}


def _left(conn: sqlite3.Connection, copies: list[_Memory], kind: str, reason: str, report: dict[str, Any]) -> None:
    n = _mark(conn, copies, kind, "left", reason)
    if n:
        report["left"][reason] = report["left"].get(reason, 0) + n
        report["left_ids"].setdefault(reason, []).extend(m.id for m in copies)


# ── kind 3: facts emptied by another turn's forget ────────────────────────

_EMPTIED_SQL = (
    "subject = '' AND predicate = '' AND object = '' AND COALESCE(source_session, '') != '' "
    f"AND COALESCE(source_turn, 0) > 0 AND {_NO_UID_SQL} "
    "AND json_valid(metadata_json) AND json_type(metadata_json, '$.forgotten') = 'object'"
)


@dataclass
class _Own:
    """A remembered memory whose facts another turn's forget emptied."""

    id: str
    tenant: Any
    session: str
    turn: int
    at: float
    question: str
    facts: list[str] = field(default_factory=list)


def _emptied_facts(conn: sqlite3.Connection, records: _Records) -> dict[str, _Own]:
    """``memory id -> its row and [fact ids]``: each emptied fact a forget of
    another turn of its number took, whose own memory is remembered and not
    yet counted."""
    from kazma_core.memory.forget import question_shas

    out: dict[str, _Own] = {}
    own_cache: dict[tuple[Any, str, int, float], Any] = {}
    ledger_cache: dict[tuple[Any, str, int], list[tuple[str, float]]] = {}
    for fid, tenant, session, turn, valid_from, meta in conn.execute(
            f"SELECT id, tenant_id, source_session, source_turn, valid_from, metadata_json FROM beliefs "
            f"WHERE {_EMPTIED_SQL}").fetchall():
        if str(fid) in records.facts_forgotten_by_id:
            continue  # the person forgot the fact itself
        at = float((_meta(meta).get("forgotten") or {}).get("at") or 0.0)
        if not at or any(t == space_of_record(tenant) and abs(at - e) < _ENTRY_NEAR_S
                         for t, e in records.entry_forgets):
            continue  # no time, or a member's entry forgotten then: not by number
        key = (tenant, str(session), int(turn), round(float(valid_from or 0.0), 3))
        if key not in own_cache:
            rows = conn.execute(
                f"SELECT id, tier, user_text, metadata_json, created_at FROM episodes WHERE tenant_id IS ? "
                f"AND session_id = ? "
                f"AND turn_number = ? AND abs(created_at - ?) < ? AND {_NO_UID_SQL}",
                (tenant, str(session), int(turn), float(valid_from or 0.0), _SAME_TIME)).fetchall()
            own_cache[key] = rows[0] if len(rows) == 1 else None
        own = own_cache[key]
        if own is None or own["tier"] == FORGOTTEN_TIER:
            continue  # no one memory states it, or its own turn was forgotten
        if isinstance(_meta(own["metadata_json"]).get(FACTS_MARK_KEY), dict):
            continue  # counted
        lkey = (tenant, str(session), int(turn))
        if lkey not in ledger_cache:
            ledger_cache[lkey] = [(str(r[0]), float(r[1])) for r in conn.execute(
                "SELECT question_sha, forgotten_at FROM memory_forgotten WHERE tenant_id IN (?, ?) "
                "AND session_key = ? AND turn_number = ? AND turn_uid = '' AND question_sha != ''",
                (str(tenant), space_of_record(tenant), str(session), int(turn))).fetchall()]
        # Emptied by a forget of ANOTHER turn of its number, made by the time
        # it was emptied (by that forget, or the convergence pass after it).
        mine = set(question_shas(own["user_text"]))
        if any(sha not in mine and when <= at + _SAME_TIME for sha, when in ledger_cache[lkey]):
            out.setdefault(str(own["id"]), _Own(str(own["id"]), tenant, str(session), int(turn),
                                                float(own["created_at"]), str(own["user_text"] or ""))
                           ).facts.append(str(fid))
    return out


def _count_emptied(conn: sqlite3.Connection, records: _Records, report: dict[str, Any]) -> None:
    from kazma_core.memory.belief_extractor import is_filler_turn
    from kazma_core.memory.task_queue import enqueue_task

    found = _emptied_facts(conn, records)
    if not found:
        return
    relearn = _relearn_on()
    queued = 0
    for eid, own in found.items():
        facts = own.facts
        # Small talk queues no deep pass (consolidator._run_turn_memory's rule).
        again = (relearn and queued < RELEARN_PER_PASS and not is_filler_turn(own.question)
                 and _may_relearn(conn, own, records))
        stamp = json.dumps({"version": SWEEP_VERSION, "facts": len(facts), "ids": facts[:20],
                            "relearn": "queued" if again else ("off" if not relearn else "not_now"),
                            "at": round(time.time(), 3)})
        with _write(conn):
            done = conn.execute(
                f"UPDATE episodes SET metadata_json = json_set({_META}, '$.{FACTS_MARK_KEY}', json(?)) "
                "WHERE id = ? AND tenant_id IS ? AND tier != ?", (stamp, eid, own.tenant, FORGOTTEN_TIER)).rowcount
            if done and again:
                # The deep pass marks a memory it has read; read again, it
                # learns the turn's facts at the turn's own time.
                conn.execute(f"UPDATE episodes SET metadata_json = json_remove({_META}, '$.deep_pass') "
                             "WHERE id = ? AND tenant_id IS ?", (eid, own.tenant))
            conn.commit()
        if not done:
            continue
        report[FACTS_EMPTIED] += len(facts)
        report["facts_turns"] += 1
        report["facts_ids"].extend(facts)
        if again:
            if enqueue_task("micro_consolidation", {"episode_id": eid}, space=space_of_record(own.tenant)):
                queued += 1
                report["relearn_queued"] += 1
            else:
                logger.warning("[memory] old turn damage: the memory queue refused the fact pass of %s", eid)


def _relearn_on() -> bool:
    """``memory.v2.relearn_emptied_facts`` (default off)."""
    from kazma_core.memory.config import read_memory_cfg

    return bool((read_memory_cfg().get("v2") or {}).get("relearn_emptied_facts", False))


def _may_relearn(conn: sqlite3.Connection, own: _Own, records: _Records) -> bool:
    """Whether a fact pass over the memory *own* cannot learn back what a
    person took back: none of its turn's facts was forgotten by text or by
    its id, no fact keep-out names its turn, its chat is remembered and no
    forget by text came after it was said (before 2026-12-03 such a forget
    left no keep-out to hold a fact back)."""
    from kazma_core.memory.forget import chat_remembered

    tenant, session, turn, at = own.tenant, own.session, own.turn, own.at
    owner = space_of_record(tenant)
    stated = {str(r[0]) for r in conn.execute(
        "SELECT id FROM beliefs WHERE tenant_id IS ? AND source_session = ? AND source_turn = ? "
        f"AND abs(valid_from - ?) < ? AND {_NO_UID_SQL}", (tenant, session, turn, at, _SAME_TIME))}
    if stated & records.facts_forgotten_by_id:
        return False
    try:
        # Any keep-out of its number, whatever turn id it names: held back.
        kept = conn.execute("SELECT 1 FROM memory_fact_keepouts WHERE tenant_id = ? AND session_key = ? "
                            "AND turn_number = ? LIMIT 1", (owner, session, turn)).fetchone()
    except sqlite3.OperationalError:
        kept = None
    if kept is not None or not chat_remembered(session, tenant_id=owner, conn=conn):
        return False
    return not any(space == owner and when >= at for space, when in records.mention_forgets)


# ── the pass ──────────────────────────────────────────────────────────────


def _new_report() -> dict[str, Any]:
    return {WRITTEN_BACK: 0, KEPT_OUT: 0, FACTS_EMPTIED: 0, "facts_turns": 0, "relearn_queued": 0, "kept": 0,
            "failed": 0, "waiting": 0, "left": {}, "left_ids": {}, "forgotten_ids": [], "facts_ids": []}


@install_statements("the old turn damage pass reads every space's memories, chats and forget records; each "
                    "memory is decided and forgotten in its own space")
def run_old_damage_pass(*, time_budget_s: float = 60.0) -> dict[str, Any]:
    """One pass over the primary memory database (the 15-minute maintenance
    cadence). Returns what it did: memories forgotten per kind
    (``written_back``, ``kept_out``), facts counted (``facts_emptied`` on
    ``facts_turns`` memories, ``relearn_queued``), copies ``kept``, ``left``
    by reason, ``failed`` and ``waiting`` (the chat store unreadable)."""
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.paths import primary_memory_db

    report = _new_report()
    db = primary_memory_db()
    if not db or not os.path.isfile(db):
        return report
    deadline = time.monotonic() + time_budget_s
    conn = sqlite3.connect(db, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        apply_sqlite_pragmas(conn, busy_timeout=15000)
        records = _records(conn)
        after, seen = "", set()
        while time.monotonic() < deadline:
            rows = conn.execute(
                "SELECT id, tenant_id, session_id, turn_number, user_text, tier, created_at, metadata_json "
                f"FROM episodes WHERE {CANDIDATE_SQL} AND id > ? ORDER BY id LIMIT ?", (after, _PAGE)).fetchall()
            if not rows:
                break
            for row in rows:
                after = str(row["id"])
                if after in seen:
                    continue
                if time.monotonic() >= deadline:
                    break
                seen |= _sweep_chat(conn, _memory(row), records, report)
        if time.monotonic() < deadline:
            _count_emptied(conn, records, report)
    except sqlite3.OperationalError as exc:
        if "no such" not in str(exc).lower():
            raise  # locked or busy: the maintenance runner counts and reports it
        logger.debug("[old_turn_damage] memory database not ready", exc_info=True)
    finally:
        conn.close()
    _log(report)
    return report


def _log(report: dict[str, Any]) -> None:
    """One line a pass: WARNING when it forgot a memory or queued a fact
    pass, INFO otherwise; the ids left for a look by hand."""
    changed = report[WRITTEN_BACK] or report[KEPT_OUT] or report["relearn_queued"]
    left = sum(report["left"].values())
    ids = "; ".join(f"{reason}: {', '.join(v[:20])}" for reason, v in sorted(report["left_ids"].items()))
    logger.log(
        logging.WARNING if changed else logging.INFO,
        "[memory] old turn damage: %d forgotten turn(s) written back forgotten now, %d turn(s) said while "
        "their chat was kept out forgotten now, %d fact(s) of %d remembered turn(s) found emptied by another "
        "turn's forget (%d queued to be learned again; ids: %s), %d left for a look by hand (%s), %d kept, "
        "%d failed, %d waiting for the chat store",
        report[WRITTEN_BACK], report[KEPT_OUT], report[FACTS_EMPTIED], report["facts_turns"],
        report["relearn_queued"], ", ".join(report["facts_ids"][:20]) or "none", left, ids or "none",
        report["kept"], report["failed"], report["waiting"])


def old_damage_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """What this pass has done and found, from the memory database itself:
    ``written_back`` and ``kept_out`` (memories it forgot), ``left:<reason>``,
    ``kept``, ``facts_emptied`` (facts counted) on ``facts_turns`` memories,
    ``relearn_queued``, and ``waiting`` (copies it has still to look at)."""
    out: dict[str, int] = {}
    for by, n in conn.execute(
            f"SELECT json_extract({_META}, '$.forgotten.by'), COUNT(*) FROM episodes WHERE tier = ? "
            f"AND json_extract({_META}, '$.forgotten.by') IN (?, ?) GROUP BY 1",
            (FORGOTTEN_TIER, BY_WRITTEN_BACK, BY_KEPT_OUT)):
        out[WRITTEN_BACK if by == BY_WRITTEN_BACK else KEPT_OUT] = int(n)
    for state, reason, n in conn.execute(
            f"SELECT json_extract({_META}, '$.{MARK_KEY}.state'), json_extract({_META}, '$.{MARK_KEY}.reason'), "
            f"COUNT(*) FROM episodes WHERE json_extract({_META}, '$.{MARK_KEY}.state') IS NOT NULL GROUP BY 1, 2"):
        name = f"left:{reason}" if state == "left" and reason else str(state)
        out[name] = out.get(name, 0) + int(n)
    facts = turns = queued = 0
    for count, relearn in conn.execute(
            f"SELECT json_extract({_META}, '$.{FACTS_MARK_KEY}.facts'), json_extract({_META}, "
            f"'$.{FACTS_MARK_KEY}.relearn') FROM episodes WHERE json_extract({_META}, '$.{FACTS_MARK_KEY}.facts') "
            "IS NOT NULL"):
        facts += int(count or 0)
        turns += 1
        queued += relearn == "queued"
    out.update({FACTS_EMPTIED: facts, "facts_turns": turns, "relearn_queued": queued})
    out["waiting"] = int(conn.execute(f"SELECT COUNT(*) FROM episodes WHERE {CANDIDATE_SQL}").fetchone()[0])
    return out
