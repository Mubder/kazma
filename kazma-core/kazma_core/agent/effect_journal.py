"""Durable invocation receipts for graph tool effects.

The receipt is written before dispatch and the returned result before the
graph checkpoints it. A replay returns that result; an interrupted dispatch
is held for reconciliation. This cannot make an external API atomic and
does not authorize whole-agent retries or repeat an unknown effect.

A call that acts outside (``side_effects.reach``) and might repeat something
earlier is never decided here (:meth:`_EffectJournal._earlier`, the rule of
:meth:`Fence.asks`); the person is asked on one card, always shown, bound to
exactly the earlier receipts (:func:`repeat_of`, ``graph_tool_worker``):

* **Unknown outcome** -- a started receipt, a result its tool reported
  unknown, a delegated job a restart cut: every later OUTSIDE call of the
  same tool in the thread and space asks, wherever it goes and however it is
  worded, until the card is answered ("again" once that call ran, or "it went
  out"; "skip" answers that one call). Forgetting its turn and the retention
  prune leave it as a receipt with no words (:data:`_TOMBSTONE`). While one
  is unsettled the chat is not moved or forked away from its receipts; the
  refusal offers its own settle card (:func:`settle_card`,
  :func:`settle_unknown`: "it went out" or "skip" -- seen and decided), and
  "skip" on either card clears that guard (the review-7 findings R7-2, R7-2b).
* **Done** -- asked only where a call can replay the same work: its own turn
  (resumed after a restart too), the same plan task and step, a re-run of the
  same delegated job, to a place sharing a mark
  (``outside_request.same_destination``): "again" or "no". A new turn that
  continues no plan asks nothing: the model sees the earlier result.

Each receipt keeps how far its call reached (``reach``: a local command's
unknown outcome asks nothing of a later push) and, once Spaces is enforced,
whose call it was (``person``, an account id): a writer's call in a shared
chat is asked about their own receipts only, and only that person -- or the
space's owner (``spaces.approvals.answer_refusal``) -- answers about them.

The person's answer is recorded on those receipts for that call
(:func:`record_card_answer`), and only it lets the call run; nothing the
person writes in the chat is read as one. Where no card can be shown the
call is held, unrun and unsettled. A scheduled fire's retry of the same
occurrence is held with no one to ask. Two calls the model made in one turn
with the first's result in front of it are its own (:data:`SEEN_KEY`);
local writes and commands always run again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.spaces.scope import require_space_id, space_of_state

logger = logging.getLogger(__name__)

#: ``sqlite3.connect``'s wait for the write lock. A follow still inside its
#: request is younger than the pinned-request timeout plus this.
_CONNECT_TIMEOUT_S = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_effects (
    effect_id TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('started', 'completed')),
    result_json TEXT,
    started_at REAL NOT NULL,
    completed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_tool_effects_thread ON tool_effects(thread_id);
CREATE INDEX IF NOT EXISTS idx_tool_effects_request ON tool_effects(thread_id, request_hash);
CREATE TABLE IF NOT EXISTS tool_effect_answers (
    effect_id TEXT NOT NULL,
    for_call TEXT NOT NULL,
    answer TEXT NOT NULL,
    answered_by TEXT NOT NULL DEFAULT '',
    answered_at REAL NOT NULL,
    space TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (effect_id, for_call)
);
"""

#: The result an unknown outcome keeps once its turn is forgotten or it
#: outlives the retention prune: that its outcome is unknown, and no word of
#: what it was asked or returned (:meth:`_EffectJournal._tombstone`). It
#: keeps its tool, its times, its space and its thread: the same tool still
#: asks until the card is answered.
_TOMBSTONE = json.dumps({"effect_uncertain": True, "forgotten": True})
#: What a tombstoned call that finishes after all keeps: done, no words.
_FORGOTTEN_DONE = json.dumps({"forgotten": True})
#: What a call keeps when the person decided not to run it while what its
#: card named was forgotten (:meth:`_EffectJournal.decide`): run nothing, and
#: no word of the earlier one -- not when, not where, not what was answered.
_DECIDED = json.dumps({"content": "Not run: the person decided this call should not run.", "not_run": True,
                       "forgotten": True})


def _decision_of(state: Any, result_json: Any) -> dict[str, Any] | None:
    """A receipt with no request that keeps the person's decision
    (:data:`_DECIDED`): its result; None for any other (a tombstone)."""
    if state != "completed" or result_json is None:
        return None
    try:
        result = json.loads(result_json)
    except ValueError:
        return None
    if isinstance(result, dict) and result.get("not_run") and not result.get("effect_uncertain"):
        return result
    return None

#: Files whose schema this process made (:meth:`_EffectJournal._connect`),
#: by their path and SQLite schema version: a file whose schema is not the
#: one made here (new, deleted, restored older) is made again. Made once,
#: under :data:`_MAKING`: two first calls at once both asked for WAL on a
#: new file, and one was refused ("database is locked").
_MADE: set[tuple[str, int]] = set()
_MAKING = threading.Lock()
#: How often a new file's WAL is asked for while another process holds it.
_WAL_TRIES = 20

#: This process, kept on each receipt: a delegated job started by another
#: process may have died with it (:func:`_job_stands`).
_PROCESS = uuid.uuid4().hex

#: The state keys of a delegated job's worker (``swarm.worker``): the
#: dispatch its calls are keyed by (:func:`delegation_scope`; its receipts'
#: plan task) and the swarm job it runs in. A re-run of the same dispatch
#: reads what an earlier run did as the same work.
EFFECT_SCOPE_KEY = "effect_scope"
EFFECT_JOB_KEY = "effect_job"

#: The dispatch a delegation call now running is keyed by (:func:`delegation_scope`).
_DELEGATION_SCOPE: ContextVar[str] = ContextVar("kazma_delegation_scope", default="")

#: A turn a restart cut, now continued (:func:`resumed_cut_turn`): ``(thread,
#: since, turn uid)``.
_RESUMED: ContextVar[tuple[str, float, str] | None] = ContextVar("kazma_resumed_cut_turn", default=None)

#: What a person answers on a repeat card (``graph_tool_worker``): about an
#: earlier action whose outcome is unknown, "again" (run this call once),
#: "went_out" (it happened: it stands as done) or "skip"; about one done,
#: "again" or "no". Recorded on the earlier receipts the card named, for the
#: call it asked about (:func:`record_card_answer`): nothing else lets that
#: call run, and nothing the person writes in the chat is read as one.
UNKNOWN_ANSWERS = ("again", "went_out", "skip")
DONE_ANSWERS = ("again", "no")
CARD_ANSWERS = frozenset({*UNKNOWN_ANSWERS, *DONE_ANSWERS})
#: What the settle card of a chat's unknown outcomes offers (:func:`settle_unknown`):
#: no call waits on it, so there is nothing to send again.
SETTLE_ANSWERS = ("went_out", "skip")
#: The ``for_call`` a settle card's answer is kept under: no call's receipt
#: (a receipt is a SHA-256), so it never admits or covers one.
SETTLE_CARD = "settle-card"
#: What an answer leaves on an unknown outcome's own row, by the row's
#: answer before it: "went_out" makes it done (over a "skip" too), "skip"
#: marks it seen and decided -- the move / fork guard is cleared
#: (:func:`unanswered_unknown`) and a later call of its tool still asks
#: (:meth:`_EffectJournal._earlier`; the review-7 finding R7-2b).
_SETTLES: dict[str, tuple[str, ...]] = {"went_out": ("", "skip"), "skip": ("",)}

#: The state key of the outside calls whose results the state the model works
#: from holds in this turn (:func:`_note_seen`): ``{"turn": created_at,
#: "ids": [receipt, ...]}``. Not ``tool_results``' newest 200, keyed by a
#: provider's call id: a long turn's first send stays seen.
SEEN_KEY = "outside_seen"

#: The tools that start a job of their own: an earlier one of another process
#: whose job is gone (failed, interrupted, never there) left nothing lasting,
#: and is done again (:func:`_job_stands`).
_DELEGATIONS = frozenset({"dispatch_swarm", "start_deep_research"})

#: A receipt's ``reach``: its call acted outside (``side_effects.reach``), or
#: only on this machine. Only an outside receipt makes a later call ask; one
#: from before (``""``) is read as outside.
_REACH_OUTSIDE = "outside"
_REACH_LOCAL = "local"


@dataclass(frozen=True)
class Fence:
    """What an outside call is read against: the turn it runs in (its
    ``created_at``), its process, its scheduled occurrence, where it goes
    (``outside_request.destination_key``), the plan task and step the turn
    drives (for a delegated job's worker: the dispatch it runs for, and its
    swarm job), the receipts the state the model works from holds
    (:func:`_seen_receipts`: *seen*, the step's pending calls with them;
    *held*, only the calls whose results it holds -- :data:`SEEN_KEY`), and
    whose call it is (*person*, stamped on its receipt; *mine_only* once
    Spaces is enforced: only that person's earlier receipts, and those that
    name nobody, are read against it -- and every receipt against a call that
    names nobody)."""

    turn_at: str
    process: str
    occurrence: str = ""
    destination: str = ""
    seen: frozenset[str] = frozenset()
    held: frozenset[str] = frozenset()
    task: str = ""
    turn_uid: str = ""
    step: str = ""
    job: str = ""
    person: str = ""
    mine_only: bool = False

    def theirs(self, person: str) -> bool:
        """Whether an earlier receipt of *person* is another writer's: read
        only against that writer's own calls (a shared chat or group). A
        call that names nobody is read against every receipt."""
        return self.mine_only and bool(self.person) and bool(person) and person != self.person

    def asks(self, *, unknown: bool, turn_at: str, occurrence: str, destination: str, task: str, step: str,
             job: str) -> bool:
        """Whether this call might repeat an earlier receipt of its tool in
        the thread and space -- the one rule of when the card asks.

        * A scheduled fire: only an attempt of the same occurrence; one done
          to a place sharing a mark (a reworded retry goes to the same
          place; a call naming none: the same tool), one of unknown outcome
          wherever it went.
        * A person's turn, an earlier outcome unknown: always -- wherever
          either goes, in any turn.
        * A person's turn, an earlier one done: only the same work -- the
          same turn (resumed after a restart too), or the same plan task and
          step (a re-run of the same delegated job) -- to a place sharing a
          mark; a call that names none is compared by its tool.
        """
        from kazma_core.agent.outside_request import same_destination

        if self.occurrence:
            return occurrence == self.occurrence and (
                unknown or not self.destination or same_destination(self.destination, destination))
        if occurrence:
            return False
        if unknown:
            return True
        same_work = turn_at == self.turn_at or self._same_task(task, step, job)
        return same_work and same_destination(self.destination, destination)

    def _same_task(self, task: str, step: str, job: str) -> bool:
        """The same plan task and step; for a delegated job's worker
        (:attr:`job`), an earlier run of the same dispatch -- never the job's
        own other workers (a handoff carries the work on)."""
        if not self.task or task != self.task:
            return False
        if self.job:
            return job != self.job
        return not self.step or not step or step == self.step


@dataclass(frozen=True)
class Earlier:
    """An earlier receipt a call might repeat: when it ran, whether its
    outcome is unknown, and (a delegation's) the dispatch its job's calls
    were keyed by."""

    effect_id: str
    at: float
    unknown: bool
    scope: str = ""
    destination: str = ""


@dataclass(frozen=True)
class Repeat:
    """A call that might repeat earlier receipts, for its card
    (:func:`repeat_of`): the person is asked, bound to exactly these
    receipts. It holds the time, the tool and the destination -- never what
    an earlier call returned."""

    kind: str                   # "unknown" or "done"
    receipts: tuple[str, ...]
    when: str
    tool: str
    destination: str
    call: str                   # this call's receipt identity

    @property
    def answers(self) -> tuple[str, ...]:
        """What the card offers (:data:`UNKNOWN_ANSWERS`, :data:`DONE_ANSWERS`)."""
        return UNKNOWN_ANSWERS if self.kind == "unknown" else DONE_ANSWERS

    def note(self) -> dict[str, str]:
        """The card's note (``safety.card_notes``): when, which tool, where."""
        return {"code": "repeat_unknown" if self.kind == "unknown" else "already_done",
                "when": self.when, "tool": self.tool, "destination": self.destination}


def _when(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(at)) if at else ""


def _spaces(space: str) -> tuple[str, ...]:
    """The space values a receipt of *space* carries ("" before Spaces)."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return ("", OWNER_SPACE_ID) if space in ("", OWNER_SPACE_ID) else (space,)


def _scheduled_note(tool: str, earlier: Earlier) -> dict[str, Any]:
    """A scheduled fire's retry of what an earlier attempt of the same
    occurrence did: held, with no person to ask."""
    return {"content": (f"Not run again: {tool} already ran at {_when(earlier.at) or 'an earlier time'} in an "
                        f"earlier attempt of this scheduled run (receipt {earlier.effect_id[:12]}). A scheduled "
                        "job's retry never repeats what an earlier attempt did; treat it as done."),
            "not_run": True, "scheduled": True}


#: What a call is told when the person's answer on its card was not "again".
_ANSWERED = {
    "went_out": "Not run: the person said the earlier {tool} at {when} went out. Treat it as done.",
    "skip": "Not run: the person chose to skip {tool}; the earlier one at {when} is left as it is.",
    "no": "Not run again: the person said no to doing {tool} again; it was done at {when}.",
}


def answered_note(tool: str, answer: str, when: str) -> dict[str, Any]:
    """The result of a call whose card the person answered other than
    "again": it ran nothing. It names when the earlier one ran, never what
    that one returned."""
    text = _ANSWERED.get(answer, _ANSWERED["skip"]).format(tool=tool, when=when or "an earlier time")
    return {"content": text, "not_run": True, "answer": answer}


def _held_note(tool: str, earlier: list[Earlier]) -> dict[str, Any]:
    """A call that might repeat an earlier done one, asked on no card (a
    graph that cannot pause, a receipt that came after the card): it is not
    run and nothing is settled -- the person is asked when it is called again
    in their chat."""
    when = _when(max(e.at for e in earlier))
    return {"content": (f"Not run: this {tool} call may repeat one done at {when or 'an earlier time'}, and "
                        "only the person decides that, on a card in their chat. Nothing was done; call it "
                        "again in the chat and they will be asked."),
            "not_run": True, "refused": True, "is_error": True}


def _uncertain(result_json: Any) -> bool:
    """Whether a receipt's stored result leaves its outcome unknown."""
    try:
        result = json.loads(result_json) if result_json is not None else None
    except ValueError:
        return True
    return not isinstance(result, dict) or bool(result.get("effect_uncertain"))


#: Why an effect is uncertain, as the person is told it
#: (``agent.unknown_outcome``): ``withheld`` -- not dispatched at all, nothing
#: was done; the others -- dispatched, outcome unknown.
OUTCOME_KINDS = frozenset({
    "withheld", "replay", "recorded", "dispatch", "receipt", "reported", "timeout",
})


class EffectUncertain(RuntimeError):
    """An effect cannot be safely dispatched or repeated.

    *kind* is why (:data:`OUTCOME_KINDS`); :meth:`for_call` names the call,
    so whoever ends the turn on it can tell the person what was tried
    (``agent.unknown_outcome.unknown_outcome_answer``, 2026-12)."""

    def __init__(self, message: str = "", *, kind: str = "dispatch", reason: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind if kind in OUTCOME_KINDS else "dispatch"
        #: The tool's own safe error line (``tool_safe_reason``), never an
        #: exception's text.
        self.reason = " ".join(str(reason or "").split())[:300]
        self.tool = ""
        self.arguments: dict[str, Any] = {}

    def for_call(self, tool: str, arguments: Any) -> EffectUncertain:
        """This exception, naming the call it is about (kept when already named)."""
        if not self.tool:
            self.tool = str(tool or "")
            self.arguments = dict(arguments) if isinstance(arguments, dict) else {}
        return self


def unknown_effect_note(kind: str, *, reason: str | None = None) -> str:
    """The warning a turn ends with when a tool's effects are unknown.

    Every product string that says "must not be repeated" lives here, so a
    sibling cannot write a shorter note. The receipt still blocks a replay
    of this call. The turn stops on this warning; it is not a note the model
    continues from. ``reason`` is a described_error / safe_error line, never
    an exception's text.
    """
    kinds = {
        "replay": (
            "A previous dispatch has no durable result. Its effects are unknown; "
            "verify the target before starting new work. This call must not be repeated."
        ),
        "recorded": (
            "The recorded tool failure does not confirm its effects. "
            "Verify the target before starting new work; this call must not be repeated."
        ),
        "dispatch": (
            "The dispatch failed without a durable result. Its effects are unknown; "
            "verify the target before starting new work. This call must not be repeated."
        ),
        "receipt": (
            "The tool returned but its result receipt was not committed. "
            "Its effects need reconciliation; this call must not be repeated."
        ),
        "reported": (
            "The tool reported a failure after invocation. Its effects are unknown; "
            "verify the target before starting new work. The failure was recorded "
            "and this call must not be repeated."
        ),
        "timeout": (
            "The tool timed out. Its effects are unknown; verify the target before "
            "starting new work. The call must not be repeated."
        ),
        "swarm_timeout": (
            "A mutating tool timed out. Its effects are unknown; inspect the target. "
            "The call must not be repeated."
        ),
    }
    text = kinds[kind]
    if reason:
        line = " ".join(str(reason).split())[:300]
        if line:
            text += " Reason: " + line
    return text


def tool_safe_reason(result: Any) -> str | None:
    """One line of a tool's own safe error, or None.

    Only an :class:`~kazma_core.errors.ErrorInfo` (``described_error`` /
    ``safe_error``) counts. A plain string is exception text or the tool's
    own wording, and it does not go in the note.
    """
    from kazma_core.errors import ErrorInfo

    if not isinstance(result, dict):
        return None
    for key in ("safe_error", "described_error", "content"):
        value = result.get(key)
        if isinstance(value, ErrorInfo):
            line = " ".join(str(value).split())
            return line[:300] or None
    return None


def _effect_identity(state: dict[str, Any], call: dict[str, Any]) -> str:
    """Stable across checkpoint resumes, distinct across turns/iterations.

    Production entry points initialize ``created_at`` for every new turn.
    A legacy/direct node invocation without that scope has no replay receipt;
    it must not fabricate an identity from model arguments alone.
    """
    scope = str(state.get("created_at") or "")
    thread = str(state.get("thread_id") or "")
    if not (scope and thread):
        return ""
    call_id = str(call.get("id") or "")
    if not call_id:
        raise EffectUncertain("The effect has no tool-call identity; dispatch was withheld.", kind="withheld")
    parts = [space_of_state(state), thread, scope,
             int(state.get("iteration") or 0), call_id, str(call.get("name") or "")]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _schema_mark(conn: sqlite3.Connection, path: Path) -> tuple[str, int]:
    """*path* and the schema of the file it names now (:data:`_MADE`)."""
    return str(path), int(conn.execute("PRAGMA schema_version").fetchone()[0])


class _EffectJournal:
    """Short-lived connections; atomic insert admits exactly one caller."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_CONNECT_TIMEOUT_S)
        ready = False
        try:
            if _schema_mark(conn, self.path) not in _MADE:
                with _MAKING:
                    if _schema_mark(conn, self.path) not in _MADE:
                        self._make(conn)
                        _MADE.add(_schema_mark(conn, self.path))
            apply_sqlite_pragmas(conn)
            # The admission/result fence must survive a power loss after commit,
            # not only a process crash. Reject a volume that cannot provide WAL.
            if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
                raise sqlite3.OperationalError("Effect receipts require WAL support")
            conn.execute("PRAGMA synchronous=FULL")
            ready = True
            return conn
        finally:
            if not ready:
                conn.close()

    @staticmethod
    def _make(conn: sqlite3.Connection) -> None:
        """The file's WAL, tables and columns, once per file in this process
        (:data:`_MADE`). Another process may hold a new file while it asks
        for WAL itself: asked again, briefly, before it is refused."""
        for attempt in range(_WAL_TRIES):
            try:
                mode = str(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
            except sqlite3.OperationalError:
                mode = ""
            if mode == "wal":
                break
            time.sleep(0.02 * (attempt + 1))
        conn.executescript(_SCHEMA)
        from kazma_core.db.sqlite_columns import add_missing_columns

        # The turn and the space are stamped on the write. A read never
        # adds them: a file that lacks them is not readable as one turn.
        add_missing_columns(conn, "tool_effects", (
            ("turn_id", "TEXT NOT NULL DEFAULT ''"),
            ("space", "TEXT NOT NULL DEFAULT ''"),
            # The turn's start, the process and the scheduled occurrence
            # of the call (:class:`Fence`). A receipt from before has none.
            ("turn_at", "TEXT NOT NULL DEFAULT ''"),
            ("process", "TEXT NOT NULL DEFAULT ''"),
            ("occurrence", "TEXT NOT NULL DEFAULT ''"),
            ("destination", "TEXT NOT NULL DEFAULT ''"),
            # The chat turn (``turn_uid``): a forgotten turn's results go
            # with it (:func:`forget_turn_receipts`).
            ("turn_uid", "TEXT NOT NULL DEFAULT ''"),
            # An unknown outcome the person settled on its card: "went_out"
            # (done from then on), or "again" once the call they said it
            # for ran.
            ("answer", "TEXT NOT NULL DEFAULT ''"),
            # The plan task and step the turn drove (:class:`Fence`); for a
            # delegated job's worker, the dispatch it runs for.
            ("task", "TEXT NOT NULL DEFAULT ''"),
            ("step", "TEXT NOT NULL DEFAULT ''"),
            # A worker's call: the swarm job it ran in. A delegation's: the
            # dispatch its job's calls are keyed by (:func:`delegation_scope`).
            ("job", "TEXT NOT NULL DEFAULT ''"),
            ("scope", "TEXT NOT NULL DEFAULT ''"),
            # How far the call reached (:data:`_REACH_OUTSIDE` or
            # :data:`_REACH_LOCAL`): only an outside one asks a later call.
            # "" -- a receipt from before -- is read as outside.
            ("reach", "TEXT NOT NULL DEFAULT ''"),
            # Whose call it was (the bound asker's account id; no words): a
            # writer is asked about their own receipts only, and only they or
            # the space's owner answer about them (:func:`record_card_answer`).
            ("person", "TEXT NOT NULL DEFAULT ''"),
        ))
        # A repeat card's answers are its space's (Spaces S1-27: a space's
        # count, export and erase find them by it).
        add_missing_columns(conn, "tool_effect_answers", (("space", "TEXT NOT NULL DEFAULT ''"),))

    def ensure(self) -> None:
        """Make the file's tables, as the first call does. Blocking."""
        with closing(self._connect()):
            pass

    def prune_completed(self, *, days: int, now: float | None = None) -> int:
        """Remove receipts past *days* (2026-11, FA-141) and the answers given
        about them; returns how many went. An unknown outcome no card has
        answered is never removed: it stays, its words taken
        (:meth:`_tombstone`), and the same tool still asks."""
        cutoff = (now if now is not None else time.time()) - days * 86400
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute(
                    "SELECT effect_id, state, result_json, answer FROM tool_effects "
                    "WHERE COALESCE(completed_at, started_at) < ?", (cutoff,)).fetchall()
                return self._take(conn, rows)

    def forget_thread(self, thread_id: str, *, turn_uid: str = "") -> int:
        """Remove the receipts -- each holds what its call returned, when,
        and where it went -- of a thread that never runs again or whose past
        was forgotten, or of its turn *turn_uid* when given, with the answers
        given about them; returns how many went. An unknown outcome no card
        has answered stays with no words (:meth:`_tombstone`): the same tool
        still asks first."""
        if not self.path.exists():
            return 0
        where, args = "thread_id = ?", [thread_id]
        if turn_uid:
            where += " AND turn_uid = ?"
            args.append(turn_uid)
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute("SELECT effect_id, state, result_json, answer FROM tool_effects WHERE "
                                    + where, args).fetchall()
                return self._take(conn, rows)

    @staticmethod
    def _take(conn: sqlite3.Connection, rows: list[Any]) -> int:
        """Delete *rows* (``effect_id, state, result_json, answer``) and the
        answers about them; an unknown outcome no card answered is kept as a
        tombstone instead. Inside the caller's write transaction."""
        gone: list[str] = []
        kept: list[str] = []
        for effect_id, state, result_json, answer in rows:
            unknown = state != "completed" or _uncertain(result_json)
            (kept if unknown and answer not in ("again", "went_out") else gone).append(str(effect_id))
        for part in (gone[i:i + 400] for i in range(0, len(gone), 400)):
            marks = ", ".join("?" for _ in part)
            conn.execute("DELETE FROM tool_effect_answers WHERE effect_id IN (" + marks + ")", part)
            conn.execute("DELETE FROM tool_effects WHERE effect_id IN (" + marks + ")", part)
        _EffectJournal._tombstone(conn, kept)
        return len(gone)

    @staticmethod
    def _tombstone(conn: sqlite3.Connection, receipts: list[str]) -> None:
        """Take every word from the unknown outcomes *receipts*: what was
        asked (its request and destination), what came back, and the turn it
        was asked in. Kept: the tool, the times, the space, the thread, and
        how it is read against a later call -- the same tool asks until the
        card is answered (§15 I: forgetting takes the words; the guard stays)."""
        for part in (receipts[i:i + 400] for i in range(0, len(receipts), 400)):
            marks = ", ".join("?" for _ in part)
            conn.execute("DELETE FROM tool_effect_answers WHERE effect_id IN (" + marks + ")", part)
            conn.execute(
                "UPDATE tool_effects SET request_hash = '', destination = '', turn_uid = '', turn_id = '', "
                "result_json = CASE WHEN state = 'completed' THEN ? ELSE NULL END WHERE effect_id IN ("
                + marks + ")", (_TOMBSTONE, *part))

    def begin(
        self, effect_id: str, request_hash: str, thread_id: str, tool: str,
        *, turn_id: str = "", space: str = "", fence: Fence | None = None, outside: bool = False,
        jobs: dict[str, str] | None = None, admitted: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        """Admit the call (None), or answer it without dispatch.

        A call seen before is answered by its own receipt. A call that acts
        *outside* and might repeat earlier receipts (:meth:`_earlier`) runs
        only on the person's answer, recorded on every one of them for this
        call (:func:`record_card_answer`): "again" admits it, another answer
        is its result and runs nothing. Unanswered, it never runs and nothing
        is settled: an unknown outcome raises, a done one is held
        (:func:`_held_note`). A scheduled fire's retry of the same occurrence
        is held with no one to ask. *fence* is the call's turn, process,
        occurrence, plan task and step and destination, kept on its receipt;
        *jobs* the delegated jobs read before this transaction
        (:func:`_job_states`). A delegation admitted puts in *admitted* the
        dispatch its job's calls are keyed by (``scope``): its own receipt,
        or -- run again over an unknown outcome -- the earlier one's.
        """
        with closing(self._connect()) as conn:
            with conn:
                # One write transaction: the read of the earlier receipts and
                # this call's own receipt are one step for every process.
                conn.execute("BEGIN IMMEDIATE")
                own = conn.execute("SELECT 1 FROM tool_effects WHERE effect_id = ?", (effect_id,)).fetchone()
                if own is None and _forgotten_while_resumed(thread_id):
                    raise EffectUncertain("The chat was forgotten while its cut turn was continued; dispatch was "
                                          "withheld.", kind="withheld")
                now = time.time()
                context = (fence.turn_at, fence.process, fence.occurrence, fence.destination,
                           fence.turn_uid, fence.task, fence.step, fence.job, fence.person) if fence else (
                    "", _PROCESS, "", "", "", "", "", "", "")
                reach = _REACH_OUTSIDE if outside else _REACH_LOCAL
                earlier: list[Earlier] = []
                if own is None and outside and fence is not None:
                    earlier = self._earlier(conn, thread_id, tool, space, fence, own=effect_id, jobs=jobs or {})
                if earlier:
                    note = self._without_yes(conn, effect_id, tool, earlier, scheduled=bool(fence and fence.occurrence))
                    if note is not None:
                        if note.get("refused"):
                            return note    # held: nothing recorded, the person is asked
                        conn.execute(
                            "INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, "
                            "result_json, started_at, completed_at, turn_id, space, turn_at, process, "
                            "occurrence, destination, turn_uid, task, step, job, person, reach) "
                            "VALUES (?, ?, ?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (effect_id, request_hash, thread_id, tool, json.dumps(note, ensure_ascii=False),
                             now, now, turn_id or "", space or "", *context, reach),
                        )
                        return note
                    # The person said "again" for this call: an unknown outcome
                    # it repeats is settled by it, in the step that runs it.
                    conn.executemany(
                        "UPDATE tool_effects SET answer = 'again' WHERE effect_id = ? AND answer IN ('', 'skip')",
                        [(e.effect_id,) for e in earlier if e.unknown],
                    )
                # A delegation run again over a job whose outcome is unknown
                # keys its job's calls by the first dispatch: its worker reads
                # what the first one did as the same work.
                rerun = next((e for e in earlier if e.unknown), None)
                scope = (rerun.scope or rerun.effect_id) if rerun is not None else effect_id
                cur = conn.execute(
                    "INSERT OR IGNORE INTO tool_effects "
                    "(effect_id, request_hash, thread_id, tool, state, started_at, turn_id, space, "
                    "turn_at, process, occurrence, destination, turn_uid, task, step, job, person, scope, reach) "
                    "VALUES (?, ?, ?, ?, 'started', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (effect_id, request_hash, thread_id, tool, now, turn_id or "", space or "", *context,
                     scope if tool in _DELEGATIONS else "", reach),
                )
                if cur.rowcount == 1:
                    if admitted is not None and tool in _DELEGATIONS:
                        admitted["scope"] = scope
                    return None
                row = conn.execute(
                    "SELECT request_hash, state, result_json FROM tool_effects WHERE effect_id = ?",
                    (effect_id,),
                ).fetchone()
                if row is not None and not row[0]:
                    # The person's decision kept while what its card named was
                    # forgotten (:meth:`decide`) is its answer; anything else
                    # with no request is a forgotten turn's (_tombstone).
                    decided = _decision_of(row[1], row[2])
                    if decided is not None:
                        return decided
                    raise EffectUncertain(unknown_effect_note("replay"), kind="replay")
                if row is None or row[0] != request_hash:
                    raise EffectUncertain(
                        "The tool-call identity is bound to a different request; dispatch was withheld.",
                        kind="withheld",
                    )
                if row[1] != "completed" or row[2] is None:
                    raise EffectUncertain(unknown_effect_note("replay"), kind="replay")
                result = json.loads(row[2])
                if not isinstance(result, dict):
                    raise EffectUncertain("The saved effect result is invalid; dispatch was withheld.", kind="recorded")
                return result

    def _without_yes(self, conn: sqlite3.Connection, effect_id: str, tool: str, earlier: list[Earlier], *,
                     scheduled: bool) -> dict[str, Any] | None:
        """What a call that might repeat *earlier* gets instead of running:
        None when the person said "again" on every receipt for it."""
        if scheduled:
            if any(e.unknown for e in earlier):
                raise EffectUncertain(unknown_effect_note("replay"), kind="replay")
            return _scheduled_note(tool, earlier[0])
        given = self._answers(conn, [e.effect_id for e in earlier], effect_id)
        answers = [given.get(e.effect_id, "") for e in earlier]
        if all(a == "again" for a in answers):
            return None
        decided = next((a for a in answers if a and a != "again"), "")
        if decided:
            return answered_note(tool, decided, _when(max(e.at for e in earlier)))
        if any(e.unknown for e in earlier):
            raise EffectUncertain(unknown_effect_note("replay"), kind="replay")
        return _held_note(tool, earlier)

    @staticmethod
    def _earlier(
        conn: sqlite3.Connection, thread_id: str, tool: str, space: str, fence: Fence, *,
        own: str, jobs: dict[str, str],
    ) -> list[Earlier]:
        """The earlier receipts of *tool* in the thread and space an outside
        call might repeat, newest first (:meth:`Fence.asks`), that the state
        the model works from holds none of.

        * Its outcome unknown -- started, a result its tool reported unknown,
          or a delegated job a restart cut (*jobs*: ``unknown``): it might
          have happened. "went_out" made it done; "again" settled it once the
          call it was said for ran. A "skip" answered one call: the next one
          is asked again.
        * Done: it stands, unless it started a delegated job of another
          process that is gone (*jobs*: ``gone``), or the person already said
          "again" about it for a call this state holds.
        * A known failure, or a call that ran nothing, is no earlier action.
        * A call that only acted on this machine (``reach`` local) is no
          earlier outside action, whatever became of it.
        * Another writer's receipt (:meth:`Fence.theirs`) is read against
          that writer's calls only.
        * A receipt from before this was recorded (no turn, no process): only
          an unknown outcome asks.
        """
        spaces = _spaces(space)
        rows = conn.execute(
            "SELECT effect_id, state, result_json, started_at, completed_at, turn_at, process, occurrence, "
            "destination, answer, task, step, job, scope, reach, person FROM tool_effects WHERE thread_id = ? "
            "AND tool = ? AND effect_id != ? AND space IN (" + ", ".join("?" for _ in spaces) + ") "
            "AND reach != ? ORDER BY started_at DESC",
            (thread_id, tool, own, *spaces, _REACH_LOCAL),
        ).fetchall()
        found: list[Earlier] = []
        for (effect_id, state, result_json, started_at, completed_at, turn_at, process, occurrence,
             destination, answer, task, step, job, scope, _reach, person) in rows:
            eid = str(effect_id)
            if eid in fence.seen or fence.theirs(str(person or "")):
                continue
            old = not turn_at and not process
            if old and fence.occurrence:
                continue
            result: Any = None
            if state == "completed" and result_json is not None:
                try:
                    result = json.loads(result_json)
                except ValueError:
                    result = None
            job_state = jobs.get(eid)
            unknown = not isinstance(result, dict) or bool(result.get("effect_uncertain")) or job_state == "unknown"
            if unknown:
                if answer == "again":
                    continue
                unknown = answer != "went_out"
            elif result.get("is_error") or result.get("refused") or result.get("not_run"):
                continue
            elif job_state == "gone":
                continue  # the job it started died with its process: done again
            if old and not unknown:
                continue
            if not old and not fence.asks(unknown=unknown, turn_at=str(turn_at or ""),
                                          occurrence=str(occurrence or ""), destination=str(destination or ""),
                                          task=str(task or ""), step=str(step or ""), job=str(job or "")):
                continue
            found.append(Earlier(eid, float(completed_at or started_at or 0.0), unknown, str(scope or ""),
                                 str(destination or "")))
        coverers = fence.held - {own}
        if found and coverers:
            # Covered: the person said "again" about it for ANOTHER call whose
            # result this state holds (:data:`SEEN_KEY`) -- one that ran. Never
            # for a call merely pending in the step (``tool_calls_pending``:
            # it may be withheld and never run; the review-7 finding R7-1),
            # and never for the call now running (*own*): the answer given
            # for this very call is what admits it -- and settles an unknown
            # outcome, and keys a re-run by the first dispatch (:meth:`begin`;
            # the review-6 finding H1).
            marks = ", ".join("?" for _ in found)
            covered = {str(r[0]) for r in conn.execute(
                "SELECT effect_id, for_call FROM tool_effect_answers WHERE answer = 'again' AND effect_id IN ("
                + marks + ")", [e.effect_id for e in found]).fetchall() if str(r[1]) in coverers}
            found = [e for e in found if e.effect_id not in covered]
        return found

    @staticmethod
    def _answers(conn: sqlite3.Connection, receipts: list[str], for_call: str) -> dict[str, str]:
        """The person's answers about *for_call* on each of *receipts*."""
        if not receipts:
            return {}
        rows = conn.execute(
            "SELECT effect_id, answer FROM tool_effect_answers WHERE for_call = ? AND effect_id IN ("
            + ", ".join("?" for _ in receipts) + ")", (for_call, *receipts)).fetchall()
        return {str(r[0]): str(r[1]) for r in rows}

    def named(self, thread_id: str, space: str, receipts: list[str]) -> dict[str, str]:
        """Whose call each of *receipts* of the thread (in its space) was, by
        receipt (``person``; "" for one that names nobody); a receipt that is
        gone is not among them. Blocking."""
        spaces = _spaces(space)
        wanted = list(dict.fromkeys(str(r) for r in receipts if r))
        if not wanted or not self.path.exists():
            return {}
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT effect_id, person FROM tool_effects WHERE thread_id = ? AND space IN ("
                + ", ".join("?" for _ in spaces) + ") AND effect_id IN (" + ", ".join("?" for _ in wanted) + ")",
                (thread_id, *spaces, *wanted)).fetchall()
        return {str(r[0]): str(r[1] or "") for r in rows}

    def decide(self, effect_id: str, thread_id: str, tool: str, *, space: str, fence: Fence) -> bool:
        """Keep the person's decision not to run the call *effect_id* as its
        own receipt -- done, run nothing, :data:`_DECIDED` its result -- when
        the receipts its card named are gone (forgotten while it waited): its
        replay answers with the decision and never runs. It keeps no word of
        what was forgotten (§15 I): no request, no destination, no turn, and
        a note that names nothing earlier -- what a tombstone keeps
        (:meth:`_tombstone`). False when the call has a receipt already.
        Blocking."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                now = time.time()
                cur = conn.execute(
                    "INSERT OR IGNORE INTO tool_effects (effect_id, request_hash, thread_id, tool, state, "
                    "result_json, started_at, completed_at, turn_id, space, turn_at, process, occurrence, "
                    "destination, turn_uid, task, step, job, person, reach) VALUES (?, '', ?, ?, 'completed', ?, "
                    "?, ?, '', ?, ?, ?, ?, '', '', ?, ?, ?, ?, ?)",
                    (effect_id, thread_id, tool, _DECIDED, now, now, space or "", fence.turn_at, fence.process,
                     fence.occurrence, fence.task, fence.step, fence.job, fence.person, _REACH_OUTSIDE))
                return int(cur.rowcount or 0) == 1

    def record_answer(self, thread_id: str, space: str, receipts: list[str], for_call: str, answer: str,
                      by: str) -> int:
        """Keep *answer* about the call *for_call* on each of *receipts* of
        the thread (in its space, which the answer carries too); an unknown
        outcome answered "went_out" is done from then on. Returns how many
        receipts took it."""
        spaces = _spaces(space)
        kept = 0
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                now = time.time()
                for eid in dict.fromkeys(str(r) for r in receipts if r):
                    row = conn.execute(
                        "SELECT answer, space FROM tool_effects WHERE effect_id = ? AND thread_id = ? "
                        "AND space IN (" + ", ".join("?" for _ in spaces) + ")", (eid, thread_id, *spaces),
                    ).fetchone()
                    if row is None:
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO tool_effect_answers (effect_id, for_call, answer, answered_by, "
                        "answered_at, space) VALUES (?, ?, ?, ?, ?, ?)",
                        (eid, for_call, answer, by or "", now, str(row[1] or "")))
                    # Only an unknown outcome's card offers them: a started
                    # receipt, a result reported unknown, a job a restart cut.
                    # "went_out" makes it done; "skip" -- the person saw it
                    # and decided -- clears the chat's move / fork guard, and a
                    # later call of its tool still asks (:data:`_SETTLES`).
                    if str(row[0] or "") in _SETTLES.get(answer, ()):
                        conn.execute("UPDATE tool_effects SET answer = ? WHERE effect_id = ?", (answer, eid))
                    kept += 1
        return kept

    def finish(self, effect_id: str, result: dict[str, Any]) -> None:
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        # A call whose turn was forgotten while it ran keeps no words (_tombstone).
        forgotten = _TOMBSTONE if result.get("effect_uncertain") else _FORGOTTEN_DONE
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE tool_effects SET state = 'completed', completed_at = ?, "
                    "result_json = CASE WHEN request_hash = '' THEN ? ELSE ? END "
                    "WHERE effect_id = ? AND state = 'started'",
                    (time.time(), forgotten, encoded, effect_id),
                )
                if cur.rowcount != 1:
                    raise EffectUncertain(
                        "The effect result could not be committed; verify its target before retrying.",
                        kind="receipt",
                    )

    def release_known(self, effect_id: str) -> bool:
        """Drop a completed receipt so a later deliberate act can run.

        A started row is an unknown outcome and is never deleted. Returns
        whether a completed row was removed.
        """
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "DELETE FROM tool_effects WHERE effect_id = ? AND state = 'completed'",
                    (effect_id,),
                )
                return int(cur.rowcount or 0) == 1

    def inspect(
        self, thread_id: str, *, limit: int = 200,
        turn_ids: list[str] | None = None, space: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read receipt metadata without exposing results or changing state.

        No schema step. The database file itself does not change. The read
        is live (``sqlite_session.connect_read_only``, ``mode=ro``): a row
        committed into the write-ahead log counts, and a writer that
        checkpoints during the read never tears it. With no ``-wal`` beside
        the file it can leave an empty ``-wal`` and a ``-shm``; on a
        read-only data folder the file then reads as not readable. *turn_ids*
        or *space* on a file that has no such column raises
        :class:`~kazma_core.db.sqlite_session.NotReadableError`. With neither, an
        older file is read as it stands.
        """
        if not self.path.exists():
            return []
        from kazma_core.db.sqlite_session import NotReadableError, connect_read_only
        from kazma_core.spaces.scope import OWNER_SPACE_ID

        conn = connect_read_only(self.path)
        try:
            conn.row_factory = sqlite3.Row
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(tool_effects)")}
            if "effect_id" not in columns:
                raise NotReadableError("tool_effects")
            where = "thread_id = ?"
            args: list[Any] = [thread_id]
            if turn_ids is not None:
                if "turn_id" not in columns:
                    raise NotReadableError("tool_effects")
                if not turn_ids:
                    return []
                where += " AND turn_id IN (" + ", ".join("?" for _ in turn_ids) + ")"
                args.extend(turn_ids)
            if space is not None:
                if "space" not in columns:
                    raise NotReadableError("tool_effects")
                if space == OWNER_SPACE_ID:
                    where += " AND (space = ? OR space = '' OR space IS NULL)"
                else:
                    where += " AND space = ?"
                args.append(space)
            args.append(min(1000, max(1, limit)))
            rows = conn.execute(
                "SELECT effect_id, thread_id, tool, state, started_at, completed_at, "
                "json_extract(result_json, '$.effect_uncertain') AS result_uncertain "
                "FROM tool_effects WHERE " + where + " ORDER BY started_at DESC LIMIT ?",
                args,
            ).fetchall()
            return [dict(row) for row in rows]
        except NotReadableError:
            raise
        except sqlite3.Error as exc:
            raise NotReadableError("tool_effects") from exc
        finally:
            conn.close()


async def execute_operation(
    namespace: str, operation_id: str, tool: str, arguments: dict[str, Any],
    dispatch: Callable[[], Awaitable[dict[str, Any]]], *, actor: str = "operator",
) -> dict[str, Any]:
    """Fence a non-graph operation; callers keep its ID for retries of that operation.

    A new deliberate operation needs a new ID. Neither this receipt nor a
    completed replay grants permission to execute a new action.
    """

    class Executor:
        async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
            return await dispatch()

    state = {
        "thread_id": namespace + ":" + actor,
        "tenant_id": require_space_id(),
        "created_at": namespace, "iteration": 0,
        # Its caller names each operation: a new id is a new deliberate act.
        _NAMED_OPERATION: True,
    }
    return await execute_effect(Executor(), state, {"id": operation_id, "name": tool}, arguments)


#: The state of :func:`execute_operation`: its caller names each operation,
#: and no earlier receipt asks about it.
_NAMED_OPERATION = "_named_operation"


def _plan_of(state: dict[str, Any], *, strict: bool = True) -> tuple[str, str, str]:
    """``(task id, running step id, running step kind)`` of the plan this
    turn drives; ``("", "", "")`` when it drives none. *strict*: a plan store
    that cannot be read raises (a call is never read as driving no plan on
    a failed read: the review-6 finding L3). Blocking (the plan's record)."""
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.agent.turn_tasks import live_this_turn

    live = live_this_turn(state)
    if not live:
        return "", "", ""
    thread = str(state.get("thread_id") or "")
    store = get_ledger_store()
    ledger = store.active_for(thread, strict=True) if strict else store.active_for(thread)
    if ledger is None or ledger.task_id not in live:
        return "", "", ""
    step = next((s for s in ledger.steps if s.status == "running"), None)
    if step is None:
        return str(ledger.task_id or ""), "", ""
    return str(ledger.task_id or ""), str(step.id or ""), str(step.kind or "")


def running_step_kind(state: dict[str, Any]) -> str:
    """The kind of the plan step running now, when this turn drives a plan;
    "" otherwise (or when the plan cannot be read: for words only, never a
    decision): a command run for an ``external`` step acts outside
    (``side_effects.reach``). Blocking (the plan's record)."""
    return _plan_of(state, strict=False)[2]


def _acts_outside(state: dict[str, Any], name: str, arguments: Any) -> bool:
    """Whether the call may act outside (``side_effects.reach``). A command
    is judged by its words and by the plan step it serves. Blocking (the
    plan's record, read strictly: a store that cannot be read raises)."""
    from kazma_core.safety.side_effects import Reach, reach

    if state.get(_NAMED_OPERATION):
        return False
    # Only a command's reach depends on its step: read the plan for it alone.
    step_kind = "" if reach(name, arguments=arguments) == reach(
        name, step_kind="external", arguments=arguments) else _plan_of(state)[2]
    return reach(name, step_kind=step_kind, arguments=arguments) == Reach.OUTSIDE


def _seen_receipts(state: dict[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """The receipts of the calls the state the model works from holds this
    turn (:class:`Fence`), keyed by receipt -- not by a provider's call id --
    and never cut to a window: ``(seen, held)``. *seen*: the step's calls
    pending now and the outside calls whose results it holds -- calls the
    model made itself, never read as repeating one another. *held*: only the
    latter (:data:`SEEN_KEY`), the calls that ran -- the only ones whose
    card answer may cover an earlier receipt (the review-7 finding R7-1)."""
    pending: set[str] = set()
    for call in state.get("tool_calls_pending") or ():
        if isinstance(call, dict) and call.get("id"):
            pending.add(_effect_identity(state, call))
    held: set[str] = set()
    kept = state.get(SEEN_KEY)
    if isinstance(kept, dict) and str(kept.get("turn") or "") == str(state.get("created_at") or ""):
        held.update(str(i) for i in kept.get("ids") or () if i)
    held.discard("")
    pending.discard("")
    return frozenset(pending | held), frozenset(held)


def _note_seen(state: dict[str, Any], identity: str) -> None:
    """The state now holds the result of the outside call *identity*: a
    later call of this turn to the same place is the model's own, asked or
    not (two sends asked for in one turn both run). Kept in the state the
    turn checkpoints (:data:`SEEN_KEY`), a new turn's list started afresh."""
    turn = str(state.get("created_at") or "")
    held = state.get(SEEN_KEY)
    if not isinstance(held, dict) or str(held.get("turn") or "") != turn:
        held = {"turn": turn, "ids": []}
        state[SEEN_KEY] = held
    ids = held.setdefault("ids", [])
    if identity not in ids:
        ids.append(identity)


def _request_of(state: dict[str, Any], name: str, arguments: dict[str, Any], *, outside: bool) -> str:
    """The receipt's request hash. An outside call's is its normalised request
    with no workspace (``outside_request.request_key``): it reaches outside
    whatever folder is open. Blocking (the workspace binding)."""
    if outside:
        from kazma_core.agent.outside_request import request_key

        return request_key(name, arguments)
    from kazma_core.workspace.binding import resolve_active_root

    root = resolve_active_root()
    return hashlib.sha256(json.dumps(
        {"arguments": arguments, "workspace": str(root)},
        sort_keys=True, ensure_ascii=False, allow_nan=False,
    ).encode()).hexdigest()


def _fence_of(state: dict[str, Any], name: str, arguments: Any, *, outside: bool) -> Fence:
    """The call's :class:`Fence`: for an outside call, where it goes and the
    plan task and step this turn drives -- for a delegated job's worker, the
    dispatch it runs for and its swarm job (:data:`EFFECT_SCOPE_KEY`) -- and
    whose call it is (the bound asker). Blocking (the plan's record, a git
    remote's address in the repository's config: ``destination_key``)."""
    from kazma_core.agent.outside_request import destination_key
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    destination = destination_key(name, arguments) if outside else ""
    scope = str(state.get(EFFECT_SCOPE_KEY) or "")
    task, step = "", ""
    if scope:
        task = scope
    elif outside:
        task, step, _kind = _plan_of(state)
    seen, held = _seen_receipts(state)
    return Fence(
        turn_at=str(state.get("created_at") or ""), process=_PROCESS,
        occurrence=str(state.get("scheduled_occurrence") or ""), destination=destination,
        seen=seen, held=held, task=task, turn_uid=str(state.get("turn_uid") or ""),
        step=step, job=str(state.get(EFFECT_JOB_KEY) or "") if scope else "",
        person=str(bound_asker() or ""), mine_only=spaces_enforced(),
    )


class RepeatUnread(RuntimeError):
    """Whether a call might repeat an earlier one could not be read
    (:func:`repeat_of`): it is neither run nor carded as an ordinary call --
    the tool worker asks again once it can be read (``graph_tool_worker``)."""


def repeat_of(state: dict[str, Any], call: dict[str, Any], arguments: dict[str, Any]) -> Repeat | None:
    """For the tool worker, before any card: the earlier receipts *call*
    might repeat and the person has not answered about it -- it is asked on a
    card bound to them (:class:`Repeat`), approvals on or off, YOLO or not.
    None when nothing earlier asks (:meth:`Fence.asks`), when every receipt
    holds an answer for it (its dispatch follows the answer), and for a
    scheduled fire (no person to ask: its retry is held at dispatch). Changes
    nothing. Raises :class:`RepeatUnread` when the receipts or a delegated
    job cannot be read -- and the plan it serves, which says whether a
    command acts outside and which step it does (the review-6 finding L3): a
    card that does not say what it repeats is never shown in its place.
    Blocking."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.safety.side_effects import is_read_only

    name = str(call.get("name") or "")
    if is_read_only(name) or not call.get("id"):
        return None
    try:
        if not _acts_outside(state, name, arguments):
            return None
        identity = _effect_identity(state, call)
        from kazma_core.paths import tool_effects_db

        path = Path(tool_effects_db(create=False))
        if not identity or not path.exists():
            return None
        fence = _fence_of(state, name, arguments, outside=True)
        if fence.occurrence:
            return None
        thread, space = str(state.get("thread_id") or ""), space_of_state(state)
        journal = _EffectJournal(path)
        jobs = _job_states(path, thread, name, space)
        with closing(journal._connect()) as conn:
            if conn.execute("SELECT 1 FROM tool_effects WHERE effect_id = ?", (identity,)).fetchone():
                return None
            earlier = journal._earlier(conn, thread, name, space, fence, own=identity, jobs=jobs)
            answered = journal._answers(conn, [e.effect_id for e in earlier], identity)
    except (*store_errors(), LookupError) as exc:
        logger.warning("[effects] whether %s might repeat an earlier one could not be read; it is asked again "
                       "once it can be", name, exc_info=True)
        raise RepeatUnread(name) from exc
    asked = [e for e in earlier if e.effect_id not in answered]
    if not asked:
        return None
    from kazma_core.agent.outside_request import destination_text, same_destination

    # Where the earlier one went is said only when it is where this one goes:
    # an unknown outcome asks a call to any place, and a receipt keeps no
    # address it could show.
    same = all(same_destination(fence.destination, e.destination) for e in asked)
    return Repeat(kind="unknown" if any(e.unknown for e in asked) else "done",
                  receipts=tuple(e.effect_id for e in asked), when=_when(max(e.at for e in asked)),
                  tool=name, destination=destination_text(name, arguments) if same else "", call=identity)


def _answer_refusal(space: str, person: str, tool: str, by: str, *, asker_of_call: bool = True) -> str:
    """Why *by* -- who pressed the card -- may not answer it about a receipt
    of *person*, or "" when they may. A receipt that names nobody is the
    turn's asker's on a repeat card (*asker_of_call*), the space owners' on
    a settle card (no call, no asker). The one rule of who answers a repeat
    card (``spaces.approvals.answer_refusal``, *own*: that person or the
    space's owners); an answer that names nobody is nobody's once Spaces is
    enforced. Blocking (the identity store)."""
    from kazma_core.spaces.approvals import NOT_YOURS, answer_refusal
    from kazma_core.spaces.scope import OWNER_SPACE_ID, bound_asker, spaces_enforced

    if not spaces_enforced():
        return ""
    if not by:
        return NOT_YOURS
    asker = person or (bound_asker() if asker_of_call else "") or ""
    return answer_refusal(str(space or "") or OWNER_SPACE_ID, asker, [tool], caller=by, own=True) or ""


@dataclass(frozen=True)
class CardAnswer:
    """What became of an answer to a repeat card (:func:`record_card_answer`):
    *kept* receipts took it; *why* says why none did (``not_yours``,
    ``identity_unavailable``, ``gone`` -- what it named was forgotten while
    it waited -- or ``not_an_answer``), or, with *decided*, that it was kept
    as the call's own decision since what it named is gone. True when the
    answer was taken."""

    kept: int = 0
    why: str = ""
    decided: bool = False

    def __bool__(self) -> bool:
        return self.kept > 0 or self.decided


#: :attr:`CardAnswer.why` when the receipts the card named are gone: their
#: turn or chat was forgotten while the card waited.
ANSWER_GONE = "gone"


def record_card_answer(state: dict[str, Any], call: dict[str, Any], receipts: Any, answer: str, *,
                       by: str = "") -> CardAnswer:
    """Keep the person's *answer* to the repeat card about *call*
    (:data:`CARD_ANSWERS`) on the earlier *receipts* that card named -- those
    and no others, so a receipt that came after it still asks. Only the
    person whose call each receipt was, or an owner of its space, answers
    (:func:`_answer_refusal`): another member's answer is refused and nothing
    is kept.

    When every receipt it named is gone (forgotten while the card waited), a
    "no", "skip" or "went_out" is kept as the call's own decision -- its own
    receipt, done and run nothing (:meth:`_EffectJournal.decide`), so its
    replay never runs either (the review-6 finding L2); an "again" has
    nothing left to apply to (``why`` :data:`ANSWER_GONE`). Raises
    :class:`RepeatUnread` when the receipts cannot be read or written.
    Blocking."""
    if answer not in CARD_ANSWERS:
        return CardAnswer(why="not_an_answer")
    named = [str(r) for r in (receipts or ()) if r]
    if not named:
        return CardAnswer(why="not_an_answer")
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.paths import tool_effects_db

    name = str(call.get("name") or "")
    space, thread = space_of_state(state), str(state.get("thread_id") or "")
    try:
        identity = _effect_identity(state, call)
        journal = _EffectJournal(tool_effects_db())
        held = journal.named(thread, space, named)
    except (*store_errors(), LookupError) as exc:
        logger.warning("[effects] the receipts a repeat card named could not be read; its answer is not kept",
                       exc_info=True)
        raise RepeatUnread(name) from exc
    for person in sorted(set(held.values())) or [""]:
        refusal = _answer_refusal(space, person, name, by)
        if refusal:
            logger.warning("[effects] an answer to a repeat card from someone whose call it is not was refused "
                           "(thread=%s, %s)", thread[:12], refusal)
            return CardAnswer(why=refusal)
    try:
        if not held:
            if answer == "again":
                return CardAnswer(why=ANSWER_GONE)
            arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
            decided = journal.decide(identity, thread, name, space=space,
                                     fence=_fence_of(state, name, arguments, outside=True))
            logger.info("[effects] thread=%s: the receipts a repeat card named were forgotten while it waited; "
                        "%s is kept as %s's own decision", thread[:12], answer, name)
            return CardAnswer(why=ANSWER_GONE, decided=decided)
        kept = journal.record_answer(thread, space, named, identity, answer, by)
    except (*store_errors(), LookupError) as exc:
        logger.warning("[effects] an answer to a repeat card could not be kept; nothing runs on it", exc_info=True)
        raise RepeatUnread(name) from exc
    logger.info("[effects] thread=%s: the person answered %s about %s on %d receipt(s)", thread[:12], answer,
                name, kept)
    return CardAnswer(kept=kept, why="" if kept else ANSWER_GONE)


#: Statuses of a delegated job that still stands: running, waiting, done, or
#: ended by the person or its time limit -- never done again by itself.
_JOB_STANDS = frozenset({"pending", "running", "paused", "completed", "cancelling", "partial", "done",
                         "cancelled", "timeout"})


def _job_of(result: dict[str, Any]) -> str:
    """The job an earlier delegation started, by its own words: a swarm
    task's ``(id: ...)``, a research session's ``id``."""
    content = str(result.get("content") or "")
    try:
        data = json.loads(content)
    except ValueError:
        data = None
    if isinstance(data, dict) and (data.get("id") or data.get("session_id")):
        return str(data.get("id") or data.get("session_id"))
    head, sep, tail = content.partition("(id: ")
    return tail.split(")", 1)[0].strip() if sep else ""


def _job_stands(tool: str, result: dict[str, Any]) -> str | None:
    """What became of the background job an earlier *tool* call started:
    ``stands`` (:data:`_JOB_STANDS`: running, waiting, done, or ended by the
    person or its time limit), ``unknown`` (a restart cut it after it may
    have acted: ``TaskStore.requeue_orphaned_running`` marks it failed with
    ``execution_outcome: unknown`` -- its dispatch's outcome is unknown),
    ``gone`` (failed having done nothing outside, interrupted, never there);
    None for a call that starts no job. A store that cannot be read stands:
    the person is asked. Blocking (the job's store)."""
    if tool not in _DELEGATIONS:
        return None
    job = _job_of(result)
    if not job:
        return "gone"
    metadata: Any = {}
    try:
        if tool == "dispatch_swarm":
            from kazma_core.swarm.task_store import TaskStore

            task = TaskStore().get_task(job)
            status = getattr(getattr(task, "status", None), "value", getattr(task, "status", "")) if task else ""
            metadata = getattr(task, "metadata", None) if task else {}
        else:
            from kazma_core.tools.research_session import get_session

            session = get_session(job)
            status = getattr(session, "status", "") if session else ""
    except (sqlite3.Error, OSError, RuntimeError, ValueError, LookupError):
        logger.warning("[effects] the job %s started cannot be read; the person is asked before it runs again",
                       tool, exc_info=True)
        return "stands"
    if str(status or "").lower() in _JOB_STANDS:
        return "stands"
    if isinstance(metadata, dict) and metadata.get("execution_outcome") == "unknown":
        return "unknown"
    return "gone"


def _job_states(path: Path, thread_id: str, tool: str, space: str) -> dict[str, str]:
    """What became of each delegated job an earlier *tool* receipt of
    another process started (:func:`_job_stands`), by receipt. Read before
    the receipts' write transaction, never inside it: a slow job store would
    hold every other call's receipt behind it. Blocking."""
    if tool not in _DELEGATIONS or not path.exists():
        return {}
    spaces = _spaces(space)
    with closing(_EffectJournal(path)._connect()) as conn:
        rows = conn.execute(
            "SELECT effect_id, result_json FROM tool_effects WHERE thread_id = ? AND tool = ? AND state = "
            "'completed' AND process != ? AND space IN (" + ", ".join("?" for _ in spaces) + ")",
            (thread_id, tool, _PROCESS, *spaces),
        ).fetchall()
    out: dict[str, str] = {}
    for effect_id, result_json in rows:
        try:
            result = json.loads(result_json)
        except (TypeError, ValueError):
            continue
        if isinstance(result, dict) and not result.get("effect_uncertain") and not result.get("not_run"):
            out[str(effect_id)] = _job_stands(tool, result) or "stands"
    return out


@contextmanager
def resumed_cut_turn(thread_id: str, *, since: float, turn_uid: str = "") -> Iterator[None]:
    """The block continues a turn of *thread_id* a restart cut
    (``kazma_ui.turn_resume``); a task started in it carries it. Each new
    receipt it admits asks first, inside the receipts' write lock -- the lock
    a forget takes the chat's receipts under -- whether the chat or the turn
    *turn_uid* was forgotten since *since* (``forget_journal.forgotten_since``):
    a forget that lands after Continue's own check and before a replay never
    lets the replay send again, its receipt gone (the review-7 finding L1).
    A replay its receipt answers is not asked."""
    token = _RESUMED.set((str(thread_id or ""), float(since or 0.0), str(turn_uid or "")))
    try:
        yield
    finally:
        _RESUMED.reset(token)


def _forgotten_while_resumed(thread_id: str) -> bool:
    """Whether a call of a continued cut turn (:func:`resumed_cut_turn`) of
    *thread_id* comes after its chat or turn was forgotten -- also when that
    cannot be read: never admitted on a guess. Blocking (the forget
    journal)."""
    resumed = _RESUMED.get()
    if resumed is None or resumed[0] != thread_id:
        return False
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.memory.forget_journal import forgotten_since

    try:
        return forgotten_since(thread_id, since=resumed[1], turn_uid=resumed[2])
    except (*store_errors(), LookupError):
        logger.warning("[effects] whether thread=%s's chat was forgotten cannot be read; its continued turn's "
                       "call is withheld", thread_id[:12], exc_info=True)
        return True


def delegation_scope() -> str:
    """The dispatch the delegation call running now is keyed by: its own
    receipt, or -- run again over a job a restart cut -- the first one's
    (:meth:`_EffectJournal.begin`). ``dispatch_swarm`` stamps it on the job
    it starts, and the job's worker keys its calls by it
    (:data:`EFFECT_SCOPE_KEY`): a re-run's sends read the first run's as the
    same work. "" outside a delegation call."""
    return _DELEGATION_SCOPE.get()


def _note_host_change(name: str) -> None:
    """A tool that may have written on this machine finished: the install is
    looked at soon (``safety/install_drift``). Never fails the tool: a look
    that cannot be started is a WARNING, and the maintenance pass looks
    anyway."""
    try:
        from kazma_core.safety.install_drift import note_host_change

        note_host_change(name)
    except (ImportError, RuntimeError, OSError):
        logger.warning("[effects] could not start a look at the install after %s", name,
                       exc_info=True)


# The watchdog may lose the checkpoint just after dispatch. Capture the
# actual receipt at the fence, even for a graph with no UI turn id. The
# attempt's child tasks inherit the same mapping, scoped by thread.
watched_effects: ContextVar[dict[str, tuple[str, str]] | None] = ContextVar("watched_effects", default=None)


def checkpoint_has_effect(values: dict[str, Any], receipt: str) -> bool:
    """The same call is pending for fenced replay, or has a durable result."""
    for call in values.get("tool_calls_pending") or ():
        if _effect_identity(values, call) == receipt:
            return True
    for cid, result in (values.get("tool_results") or {}).items():
        state = {**values, "iteration": result.get("iteration")}
        if _effect_identity(state, {"id": cid, "name": result.get("name")}) == receipt:
            return True
    return False


async def execute_effect(
    executor: Any, state: dict[str, Any], call: dict[str, Any], arguments: dict[str, Any],
) -> dict[str, Any]:
    """Dispatch reads normally; fence checkpoint replays of mutating tools.

    Whatever a store can raise before admission (``store_errors``, and a
    lookup that finds nothing) -- the receipts, the plan read strictly for a
    command's reach and step -- withholds the call: :class:`EffectUncertain`
    ``withheld``, never an untyped crash of the tool node (the review-7
    finding R7-3)."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.safety.side_effects import is_read_only

    name = str(call.get("name") or "")
    read_only = is_read_only(name)
    if read_only:
        return await executor.execute(name, arguments)
    try:
        identity = _effect_identity(state, call)
    except EffectUncertain as exc:
        raise exc.for_call(name, arguments)
    if not identity:
        result = await executor.execute(name, arguments)
        _note_host_change(name)
        return result
    try:
        from kazma_core.observability.correlation import current_turn_id
        from kazma_core.paths import tool_effects_db

        journal = _EffectJournal(await asyncio.to_thread(tool_effects_db))
        # The turn id is a ContextVar: read it here, not in the worker thread.
        turn_id = current_turn_id()
        outside = await asyncio.to_thread(_acts_outside, state, name, arguments)
        request_hash = await asyncio.to_thread(_request_of, state, name, arguments, outside=outside)
        fence = await asyncio.to_thread(_fence_of, state, name, arguments, outside=outside)
        thread, space = str(state.get("thread_id") or ""), space_of_state(state)
        # A delegated job's store is read before the receipts' write lock.
        jobs = await asyncio.to_thread(_job_states, journal.path, thread, name, space) if outside else {}
        admitted: dict[str, str] = {}
        cached = await asyncio.to_thread(
            journal.begin, identity, request_hash, thread, name,
            turn_id=turn_id, space=space, fence=fence, outside=outside, jobs=jobs, admitted=admitted,
        )
    except EffectUncertain as exc:
        raise exc.for_call(name, arguments)
    except (*store_errors(), LookupError, OverflowError) as exc:
        logger.warning("[effects] %s withheld: its receipt or the plan it serves could not be read", name,
                       exc_info=True)
        raise EffectUncertain("The effect receipt is unavailable; dispatch was withheld.",
                              kind="withheld").for_call(name, arguments) from exc
    watched = watched_effects.get()
    if watched is not None:
        watched[str(state["thread_id"])] = (identity, name)
    if cached is not None:
        if cached.get("not_run"):
            logger.warning("[effects] %s not run: it might repeat an earlier one, and %s (effect=%s)", name,
                           "a scheduled retry never does" if cached.get("scheduled") else
                           "the person answered so" if cached.get("answer") else "the person was not asked",
                           identity[:12])
        else:
            logger.info("[effects] using recorded result tool=%s effect=%s", name, identity[:12])
        if cached.get("effect_uncertain"):
            raise EffectUncertain(unknown_effect_note(
                "recorded", reason=tool_safe_reason(cached),
            ), kind="recorded", reason=tool_safe_reason(cached)).for_call(name, arguments)
        if outside and not cached.get("not_run"):
            _note_seen(state, identity)
        return cached
    # Exceptions, cancellation and process death deliberately leave 'started'.
    # A delegation runs keyed by its dispatch (delegation_scope).
    scoped = _DELEGATION_SCOPE.set(admitted.get("scope", "")) if name in _DELEGATIONS else None
    try:
        result = await executor.execute(name, arguments)
    except Exception:
        # The tool raised after admission. The receipt stays 'started'. The
        # note does not carry the exception's text.
        raise EffectUncertain(unknown_effect_note("dispatch"), kind="dispatch").for_call(name, arguments) from None
    finally:
        if scoped is not None:
            _DELEGATION_SCOPE.reset(scoped)
    _note_host_change(name)
    try:
        await asyncio.to_thread(journal.finish, identity, result)
    except EffectUncertain as exc:
        raise exc.for_call(name, arguments) from None
    except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
        raise EffectUncertain(unknown_effect_note("receipt"), kind="receipt").for_call(name, arguments) from None
    if result.get("effect_uncertain"):
        raise EffectUncertain(unknown_effect_note(
            "reported", reason=tool_safe_reason(result),
        ), kind="reported", reason=tool_safe_reason(result)).for_call(name, arguments) from None
    if outside:
        _note_seen(state, identity)
    return result


#: How long a completed receipt is kept (2026-11, FA-141): a resume replays
#: a receipt only for a turn its checkpoint still holds, and an idle chat's
#: checkpoints are thinned after ``checkpoints.retention_days`` (30).
COMPLETED_RETENTION_DAYS = 90


def prune_completed_receipts(*, days: int = COMPLETED_RETENTION_DAYS) -> int:
    """The maintenance sweep's prune of the install's receipts."""
    from pathlib import Path

    from kazma_core.paths import tool_effects_db

    path = Path(tool_effects_db(create=False))
    if not path.exists():
        return 0
    return _EffectJournal(path).prune_completed(days=days)


def forget_thread_receipts(thread_id: str) -> int:
    """Remove the receipts of a chat that ended (its thread never runs
    again); an unknown outcome no card answered stays with no words
    (:meth:`_EffectJournal._tombstone`). Blocking."""
    from kazma_core.paths import tool_effects_db

    return _EffectJournal(tool_effects_db(create=False)).forget_thread(thread_id)


def forget_turn_receipts(thread_ids: list[str], turn_uid: str) -> int:
    """Remove the receipts of the forgotten turn *turn_uid* under each of its
    chat's *thread_ids* (§15 I): what its calls were asked and returned goes
    with it. An unknown outcome no card answered stays with no words
    (:meth:`_EffectJournal._tombstone`): the same tool still asks. Blocking."""
    if not turn_uid:
        return 0
    from kazma_core.paths import tool_effects_db

    journal = _EffectJournal(tool_effects_db(create=False))
    return sum(journal.forget_thread(t, turn_uid=turn_uid) for t in dict.fromkeys(thread_ids) if t)


@dataclass(frozen=True)
class Unsettled:
    """An outside call of a chat whose outcome is unknown and that no card
    has settled (:func:`_unsettled_outcomes`): its receipt, its tool, when it
    ran and whose call it was (an account id; "" for one that names nobody).
    Never what it was asked or where it went."""

    effect_id: str
    tool: str
    at: float
    person: str = ""

    @property
    def when(self) -> str:
        return _when(self.at)


def _unsettled_outcomes(thread_id: str, *, space: str) -> list[Unsettled]:
    """The chat's outside calls (in *space*) whose outcome is unknown and
    that no card has settled -- "again" once run, "went_out", or "skip" (the
    person saw it and decided: R7-2b) -- newest first. A delegated job a
    restart cut counts too. The guard a later call of the same tool asks by
    lives on this thread's receipts, so a chat holding one is not moved or
    forked away from them (the review-6 finding L6) until its settle card is
    answered (:func:`settle_unknown`). Raises when the receipts cannot be
    read (the caller refuses: never guessed). Blocking."""
    from kazma_core.paths import tool_effects_db

    path = Path(tool_effects_db(create=False))
    if not path.exists():
        return []
    spaces = _spaces(space)
    with closing(_EffectJournal(path)._connect()) as conn:
        rows = conn.execute(
            "SELECT effect_id, tool, state, result_json, COALESCE(completed_at, started_at), person FROM tool_effects "
            "WHERE thread_id = ? AND space IN (" + ", ".join("?" for _ in spaces) + ") AND reach != ? AND answer "
            "NOT IN ('again', 'went_out', 'skip') ORDER BY started_at DESC",
            (thread_id, *spaces, _REACH_LOCAL)).fetchall()
    found: list[Unsettled] = []
    jobs: dict[str, dict[str, str]] = {}
    for effect_id, tool, state, result_json, at, person in rows:
        name = str(tool)
        if state == "completed" and not _uncertain(result_json):
            if name not in _DELEGATIONS:
                continue
            if name not in jobs:
                jobs[name] = _job_states(path, thread_id, name, space)
            if jobs[name].get(str(effect_id)) != "unknown":
                continue
        found.append(Unsettled(str(effect_id), name, float(at or 0.0), str(person or "")))
    return found


def unanswered_unknown(thread_id: str, *, space: str) -> list[str]:
    """The tools of the chat's unsettled unknown outcomes
    (:func:`_unsettled_outcomes`), each once. Blocking."""
    return list(dict.fromkeys(u.tool for u in _unsettled_outcomes(thread_id, space=space)))


def settle_card(thread_id: str, *, space: str, by: str) -> dict[str, Any]:
    """What the settle card of the chat's unknown outcomes shows *by*: each
    one (:func:`_unsettled_outcomes`) -- its receipt, its tool, when it ran
    (UTC, and as an ISO time for the page to word) -- whether *by* may
    answer it and who may (``spaces.approvals.card_fields``, *own*: names).
    Never what it was asked, where it went or what came back. Raises when the
    receipts cannot be read. Blocking (the receipts, the identity store)."""
    from datetime import UTC, datetime

    from kazma_core.spaces.approvals import card_fields
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    items: list[dict[str, Any]] = []
    for unsettled in _unsettled_outcomes(thread_id, space=space):
        who = card_fields(str(space or "") or OWNER_SPACE_ID, unsettled.person, [unsettled.tool], own=True)
        items.append({
            "receipt": unsettled.effect_id, "tool": unsettled.tool, "when": unsettled.when,
            "at": datetime.fromtimestamp(unsettled.at, tz=UTC).isoformat() if unsettled.at else "",
            "may_answer": not _answer_refusal(space, unsettled.person, unsettled.tool, by, asker_of_call=False),
            "answered_by_names": [str(n) for n in who.get("answered_by_names") or () if n],
        })
    return {"kind": "settle", "answers": list(SETTLE_ANSWERS), "items": items}


def settle_unknown(thread_id: str, *, space: str, receipts: Any, answer: str, by: str) -> CardAnswer:
    """The answer to the settle card of a chat's unknown outcomes -- what
    the move and fork refusals offer (the review-7 finding R7-2): *answer*
    (:data:`SETTLE_ANSWERS`) on exactly the *receipts* the card named that
    are still unsettled -- one settled or gone meanwhile is left, one that
    came after the card is not named. Who answers is the one rule of a
    repeat card (``spaces.approvals.answer_refusal``, *own*): the person
    whose call it was, or the space's owners -- the only ones when that
    person can no longer act in the space; for a receipt that names nobody,
    the owners. A refusal for any of them keeps nothing. Raises
    :class:`RepeatUnread` when the receipts cannot be read or written.
    Blocking."""
    if answer not in SETTLE_ANSWERS:
        return CardAnswer(why="not_an_answer")
    named = [str(r) for r in (receipts if isinstance(receipts, (list, tuple)) else ()) if r]
    if not named:
        return CardAnswer(why="not_an_answer")
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.paths import tool_effects_db

    try:
        open_ = {u.effect_id: u for u in _unsettled_outcomes(thread_id, space=space)}
        bound = [open_[r] for r in dict.fromkeys(named) if r in open_]
        if not bound:
            return CardAnswer(why=ANSWER_GONE)
        for unsettled in bound:
            refusal = _answer_refusal(space, unsettled.person, unsettled.tool, by, asker_of_call=False)
            if refusal:
                logger.warning("[effects] a settle card's answer from someone who may not give it was refused "
                               "(thread=%s, %s)", thread_id[:12], refusal)
                return CardAnswer(why=refusal)
        kept = _EffectJournal(tool_effects_db()).record_answer(
            thread_id, space, [u.effect_id for u in bound], SETTLE_CARD, answer, by)
    except (*store_errors(), LookupError) as exc:
        logger.warning("[effects] a settle card's answer could not be kept", exc_info=True)
        raise RepeatUnread("settle") from exc
    logger.info("[effects] thread=%s: %s settled %d unknown outcome(s) as %s", thread_id[:12], by[:12] or "the owner",
                kept, answer)
    return CardAnswer(kept=kept, why="" if kept else ANSWER_GONE)


def inspect_effects(
    thread_id: str, *, limit: int = 200,
    turn_ids: list[str] | None = None, space: str | None = None,
) -> list[dict[str, Any]]:
    """Receipt metadata for one thread: no tool results, and no change of state.

    The same read :meth:`_EffectJournal.inspect` does. An absent journal file
    is an empty list (the file is created by the first effect, not by a read).
    *turn_ids* and *space* narrow that read; a file that cannot be narrowed
    without a migration raises ``NotReadableError``.
    """
    from kazma_core.paths import tool_effects_db

    return _EffectJournal(tool_effects_db(create=False)).inspect(
        thread_id, limit=limit, turn_ids=turn_ids, space=space,
    )


def main() -> int:
    """Operator inspection only; unknown effects are never reset or replayed."""
    import argparse

    from kazma_core.env_files import load_env_files

    parser = argparse.ArgumentParser(description="Inspect graph tool receipt metadata without replaying effects.")
    parser.add_argument("--thread", required=True)
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    load_env_files()
    print(json.dumps(inspect_effects(args.thread, limit=args.limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
