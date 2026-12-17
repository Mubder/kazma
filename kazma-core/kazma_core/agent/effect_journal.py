"""Durable invocation receipts for graph tool effects.

The receipt is written before dispatch and the returned result before the
graph checkpoints it. A replay returns that result; an interrupted dispatch
is held for reconciliation. This cannot make an external API atomic and
does not authorize whole-agent retries or repeat an unknown effect.

A call that acts outside (``side_effects.reach``) is never repeated by itself
under another call id (:class:`Fence`, :meth:`_EffectJournal._standing`):
an earlier receipt of the same request (``outside_request.request_key``) in
the thread stands for it. One whose outcome is unknown holds it until the
person answers the unknown-outcome question (:func:`record_unknown_answer`).
A done one is not run again without the person's yes on a card that says
when it ran (``graph_tool_worker``, :func:`done_before`); a scheduled fire's
retry of the same occurrence is held with no one to ask. Within one turn a
call is its own unless the state the model works from lost the earlier one
(a restart), and then the same destination makes it the same request.
Local writes and commands always run again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import closing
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
"""

#: This process, kept on each receipt: a delegated job started by another
#: process may have died with it (:func:`_job_stands`).
_PROCESS = uuid.uuid4().hex

#: The longest piece of an earlier result a card shows.
_BRIEF_CHARS = 100

#: A person's answers to an unknown outcome (``task_parking.effect_answer``).
ANSWERS = frozenset({"retry", "done", "skip"})


@dataclass(frozen=True)
class Fence:
    """What an outside call is read against: the turn it runs in (its
    ``created_at``), its process and scheduled occurrence, where it goes
    (``outside_request.destination_key``), the receipts the state the model
    works from holds (:func:`_seen_receipts`), and whether the person said yes
    on the card that asked to do it again."""

    turn_at: str
    process: str
    occurrence: str = ""
    destination: str = ""
    seen: frozenset[str] = frozenset()
    again: bool = False
    turn_uid: str = ""

    def counts(self, effect_id: str, request_hash: str, own_request: str, turn_at: str, occurrence: str,
               destination: str) -> bool:
        """Whether an earlier receipt of the same tool is this call's request.

        * A receipt the model's state holds is one it saw: a second call is
          its own (two sends asked in one turn).
        * A scheduled fire: only an attempt of the same occurrence.
        * The same turn, lost from the state (a restart): the same request,
          or the same destination when the model wrote the body again.
        * An earlier turn: the same request.
        """
        if effect_id in self.seen:
            return False
        if self.occurrence and occurrence != self.occurrence:
            return False
        if turn_at and turn_at == self.turn_at and not self.occurrence:
            return request_hash == own_request or bool(self.destination and destination == self.destination)
        return request_hash == own_request


@dataclass(frozen=True)
class Standing:
    """An earlier done receipt that stands for a call: when it ran, a brief
    of what it returned (for the card), and whether it is a scheduled fire's
    (held with no one to ask)."""

    effect_id: str
    done_at: float
    brief: str
    scheduled: bool = False


def _when(done_at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(done_at)) if done_at else ""


def _not_run_again(tool: str, standing: Standing, *, declined: bool = False) -> dict[str, Any]:
    """The tool result of a call an earlier done one stands for. It refers to
    the earlier call by its receipt and time; it never copies what that call
    returned (a forgotten turn's words stay forgotten)."""
    why = ("the person said no to doing it again" if declined else
           "a scheduled job's retry never repeats what an earlier attempt did" if standing.scheduled else
           "an action outside Kazma is never repeated without the person's yes")
    note = (
        f"Not run again: this same {tool} call already ran at {_when(standing.done_at) or 'an earlier time'} "
        f"(receipt {standing.effect_id[:12]}), and {why}. Treat it as done; its result is the earlier call's."
    )
    return {"content": note, "not_run_again": True, "earlier": standing.effect_id}


def _brief(result: dict[str, Any]) -> str:
    line = " ".join(str(result.get("content") or "").split())
    return line[:_BRIEF_CHARS] + ("..." if len(line) > _BRIEF_CHARS else "")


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


class _EffectJournal:
    """Short-lived connections; atomic insert admits exactly one caller."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_CONNECT_TIMEOUT_S)
        ready = False
        try:
            apply_sqlite_pragmas(conn)
            # The admission/result fence must survive a power loss after commit,
            # not only a process crash. Reject a volume that cannot provide WAL.
            if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
                raise sqlite3.OperationalError("Effect receipts require WAL support")
            conn.execute("PRAGMA synchronous=FULL")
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
                # The person's answer to an unknown outcome (:data:`ANSWERS`).
                ("answer", "TEXT NOT NULL DEFAULT ''"),
            ))
            ready = True
            return conn
        finally:
            if not ready:
                conn.close()

    def prune_completed(self, *, days: int, now: float | None = None) -> int:
        """Remove completed receipts past *days* (2026-11, FA-141). A started
        receipt -- an effect whose outcome is unknown -- is never removed."""
        cutoff = (now if now is not None else time.time()) - days * 86400
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "DELETE FROM tool_effects WHERE state = 'completed' AND completed_at < ?", (cutoff,)
                )
                return int(cur.rowcount or 0)

    def forget_thread(self, thread_id: str, *, turn_uid: str = "") -> int:
        """Remove the completed receipts -- each holds what its call returned
        -- of a thread that never runs again, or of its turn *turn_uid* when
        given. A started one holds no words, only that an outcome is unknown,
        and stays."""
        if not self.path.exists():
            return 0
        where, args = "state = 'completed' AND thread_id = ?", [thread_id]
        if turn_uid:
            where += " AND turn_uid = ?"
            args.append(turn_uid)
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute("DELETE FROM tool_effects WHERE " + where, args)
                return int(cur.rowcount or 0)

    def answer(self, thread_id: str, space: str, decision: str) -> int:
        """Keep the person's *decision* (:data:`ANSWERS`) on every receipt of
        the thread whose outcome is unknown and not yet answered."""
        if decision not in ANSWERS or not self.path.exists():
            return 0
        from kazma_core.spaces.scope import OWNER_SPACE_ID

        spaces = ("", OWNER_SPACE_ID) if space in ("", OWNER_SPACE_ID) else (space,)
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE tool_effects SET answer = ? WHERE thread_id = ? AND answer = '' AND space IN ("
                    + ", ".join("?" for _ in spaces) + ") AND (state = 'started' OR "
                    "json_extract(result_json, '$.effect_uncertain'))",
                    (decision, thread_id, *spaces),
                )
                return int(cur.rowcount or 0)

    def begin(
        self, effect_id: str, request_hash: str, thread_id: str, tool: str,
        *, turn_id: str = "", space: str = "", fence: Fence | None = None, outside: bool = False,
    ) -> dict[str, Any] | None:
        """Admit the call (None), or answer it without dispatch.

        A call seen before is answered by its own receipt. A call that acts
        *outside* is also answered by an earlier receipt that stands for it
        (:meth:`_standing`): done, with a "not run again" note recorded as
        this call's result; outcome unknown and not yet answered, it raises.
        *fence* is the call's turn, process, occurrence and destination, kept
        on its receipt.
        """
        with closing(self._connect()) as conn:
            with conn:
                # One write transaction: the read of the earlier receipts and
                # this call's own receipt are one step for every process.
                conn.execute("BEGIN IMMEDIATE")
                own = conn.execute("SELECT 1 FROM tool_effects WHERE effect_id = ?", (effect_id,)).fetchone()
                now = time.time()
                context = (fence.turn_at, fence.process, fence.occurrence, fence.destination,
                           fence.turn_uid) if fence else ("", _PROCESS, "", "", "")
                if own is None and outside and fence is not None:
                    standing = self._standing(conn, request_hash, thread_id, tool, space, fence)
                    if standing is not None:
                        note = _not_run_again(tool, standing)
                        conn.execute(
                            "INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, "
                            "result_json, started_at, completed_at, turn_id, space, turn_at, process, "
                            "occurrence, destination, turn_uid) "
                            "VALUES (?, ?, ?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (effect_id, request_hash, thread_id, tool, json.dumps(note, ensure_ascii=False),
                             now, now, turn_id or "", space or "", *context),
                        )
                        return note
                cur = conn.execute(
                    "INSERT OR IGNORE INTO tool_effects "
                    "(effect_id, request_hash, thread_id, tool, state, started_at, turn_id, space, "
                    "turn_at, process, occurrence, destination, turn_uid) "
                    "VALUES (?, ?, ?, ?, 'started', ?, ?, ?, ?, ?, ?, ?, ?)",
                    (effect_id, request_hash, thread_id, tool, now, turn_id or "", space or "", *context),
                )
                if cur.rowcount == 1:
                    return None
                row = conn.execute(
                    "SELECT request_hash, state, result_json FROM tool_effects WHERE effect_id = ?",
                    (effect_id,),
                ).fetchone()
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

    @staticmethod
    def _standing(
        conn: sqlite3.Connection, request_hash: str, thread_id: str, tool: str, space: str, fence: Fence,
        *, ask: bool = True,
    ) -> Standing | None:
        """The earlier done receipt that stands for an outside call, or None
        when the call may run. The newest receipt that is this call's
        request (:meth:`Fence.counts`) decides:

        * outcome unknown: the person's answer decides -- "retry" runs it,
          "done" or "skip" stands; with no answer it raises (§30 G): never
          dispatched again by itself, the person is asked;
        * done: it stands, unless the person said yes on the card
          (``fence.again``) or it started a delegated job that is gone
          (:func:`_job_stands`); a scheduled fire's stands with no one to ask;
        * a known failure, or an earlier "not run again" note, decides nothing.

        With *ask* False (a read before any card) an unanswered unknown
        outcome is None: the dispatch raises it.
        """
        from kazma_core.spaces.scope import OWNER_SPACE_ID

        spaces = ("", OWNER_SPACE_ID) if space in ("", OWNER_SPACE_ID) else (space,)
        rows = conn.execute(
            "SELECT effect_id, request_hash, state, result_json, started_at, completed_at, turn_at, process, "
            "occurrence, destination, answer FROM tool_effects WHERE thread_id = ? AND tool = ? AND space IN ("
            + ", ".join("?" for _ in spaces) + ") ORDER BY started_at DESC",
            (thread_id, tool, *spaces),
        ).fetchall()
        for (effect_id, row_request, state, result_json, started_at, completed_at, turn_at, process,
             occurrence, destination, answer) in rows:
            if not fence.counts(str(effect_id), str(row_request), request_hash, str(turn_at or ""),
                                str(occurrence or ""), str(destination or "")):
                continue
            result: Any = None
            if state == "completed" and result_json is not None:
                try:
                    result = json.loads(result_json)
                except ValueError:
                    result = None
            if not isinstance(result, dict) or result.get("effect_uncertain"):
                if answer == "retry":
                    return None
                if answer not in ("done", "skip"):
                    if not ask:
                        return None
                    raise EffectUncertain(unknown_effect_note("replay"), kind="replay")
                result = {}
            elif result.get("is_error") or result.get("refused") or result.get("not_run_again"):
                continue  # a known failure may be tried again; a note ran nothing
            elif str(process or "") != fence.process and _job_stands(tool, result) is False:
                return None  # the job it started died with its process: done again
            standing = Standing(str(effect_id), float(completed_at or started_at or 0.0), _brief(result),
                                scheduled=bool(fence.occurrence))
            return None if fence.again and not standing.scheduled else standing
        return None

    def finish(self, effect_id: str, result: dict[str, Any]) -> None:
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE tool_effects SET state = 'completed', result_json = ?, completed_at = ? "
                    "WHERE effect_id = ? AND state = 'started'",
                    (encoded, time.time(), effect_id),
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


#: The state of :func:`execute_operation`: no earlier receipt stands for its call.
_NAMED_OPERATION = "_named_operation"


#: The flag the tool worker sets on a call the person said yes to doing
#: again (the ``already_done`` card): :class:`Fence` lets it run once.
AGAIN = "_approved_again"


def _running_step_kind(state: dict[str, Any]) -> str:
    """The kind of the plan step running now, when this turn drives a plan;
    "" otherwise. Blocking (the plan's record)."""
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.agent.turn_tasks import live_this_turn

    live = live_this_turn(state)
    if not live:
        return ""
    ledger = get_ledger_store().active_for(str(state.get("thread_id") or ""))
    if ledger is None or ledger.task_id not in live:
        return ""
    step = next((s for s in ledger.steps if s.status == "running"), None)
    return str(step.kind or "") if step is not None else ""


def _acts_outside(state: dict[str, Any], name: str, arguments: Any) -> bool:
    """Whether the call may act outside (``side_effects.reach``). A command
    is judged by its words and by the plan step it serves. Blocking (the
    plan's record)."""
    from kazma_core.safety.side_effects import Reach, reach

    if state.get(_NAMED_OPERATION):
        return False
    # Only a command's reach depends on its step: read the plan for it alone.
    step_kind = "" if reach(name, arguments=arguments) == reach(
        name, step_kind="external", arguments=arguments) else _running_step_kind(state)
    return reach(name, step_kind=step_kind, arguments=arguments) == Reach.OUTSIDE


def _seen_receipts(state: dict[str, Any]) -> frozenset[str]:
    """The receipts of the calls the state the model works from holds --
    pending, or with their result: calls the model saw (:class:`Fence`)."""
    seen: set[str] = set()
    for call in state.get("tool_calls_pending") or ():
        if isinstance(call, dict) and call.get("id"):
            seen.add(_effect_identity(state, call))
    for cid, result in (state.get("tool_results") or {}).items():
        if isinstance(result, dict) and cid:
            seen.add(_effect_identity({**state, "iteration": result.get("iteration")},
                                      {"id": cid, "name": result.get("name")}))
    seen.discard("")
    return frozenset(seen)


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


def _fence_of(state: dict[str, Any], call: dict[str, Any], name: str, arguments: Any) -> Fence:
    from kazma_core.agent.outside_request import destination_key

    return Fence(
        turn_at=str(state.get("created_at") or ""), process=_PROCESS,
        occurrence=str(state.get("scheduled_occurrence") or ""),
        destination=destination_key(name, arguments), seen=_seen_receipts(state),
        again=bool(call.get(AGAIN)), turn_uid=str(state.get("turn_uid") or ""),
    )


def done_before(state: dict[str, Any], call: dict[str, Any], arguments: dict[str, Any]) -> dict[str, str] | None:
    """For the tool worker, before any card: ``{"when", "said"}`` when an
    earlier done outside call of the same request stands for *call* and the
    person must say yes before it runs again (the ``already_done`` card);
    None otherwise -- a scheduled fire's retry is held with no one to ask,
    and an unknown outcome raises at dispatch, where the person is asked.
    Changes nothing. Blocking."""
    name = str(call.get("name") or "")
    from kazma_core.safety.side_effects import is_read_only

    if is_read_only(name) or call.get(AGAIN) or not call.get("id") or not _acts_outside(state, name, arguments):
        return None
    identity = _effect_identity(state, call)
    from kazma_core.paths import tool_effects_db

    path = Path(tool_effects_db(create=False))
    if not identity or not path.exists():
        return None
    fence = _fence_of(state, call, name, arguments)
    if fence.occurrence:
        return None
    journal = _EffectJournal(path)
    try:
        with closing(journal._connect()) as conn:
            if conn.execute("SELECT 1 FROM tool_effects WHERE effect_id = ?", (identity,)).fetchone():
                return None
            standing = journal._standing(conn, _request_of(state, name, arguments, outside=True),
                                         str(state.get("thread_id") or ""), name, space_of_state(state), fence,
                                         ask=False)
    except (sqlite3.Error, OSError):
        logger.warning("[effects] whether %s ran before could not be read; the call is checked at dispatch",
                       name, exc_info=True)
        return None
    if standing is None:
        return None
    return {"when": _when(standing.done_at), "said": standing.brief, "receipt": standing.effect_id}


def declined_again(tool: str, earlier: dict[str, str]) -> dict[str, Any]:
    """The tool result when the person said no to doing it again."""
    standing = Standing(str(earlier.get("receipt") or ""), 0.0, "")
    out = _not_run_again(tool, standing, declined=True)
    if earlier.get("when"):
        out["content"] = out["content"].replace("at an earlier time", "at " + earlier["when"], 1)
    return out


#: Statuses of a delegated job that still stands: running, waiting or done.
_JOB_STANDS = frozenset({"pending", "running", "paused", "completed", "cancelling", "partial", "done"})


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


def _job_stands(tool: str, result: dict[str, Any]) -> bool | None:
    """Whether the background job an earlier *tool* call started still stands
    (running, waiting or done in its own store); False when it was
    interrupted, failed or is gone; None for a call that starts no job.
    Blocking (the job's store)."""
    if tool not in ("dispatch_swarm", "start_deep_research"):
        return None
    job = _job_of(result)
    if not job:
        return False
    try:
        if tool == "dispatch_swarm":
            from kazma_core.swarm.task_store import TaskStore

            task = TaskStore().get_task(job)
            status = getattr(getattr(task, "status", None), "value", getattr(task, "status", "")) if task else ""
        else:
            from kazma_core.tools.research_session import get_session

            session = get_session(job)
            status = getattr(session, "status", "") if session else ""
    except (sqlite3.Error, OSError, RuntimeError, ValueError, LookupError):
        logger.warning("[effects] the job %s started cannot be read; it is not taken as done", tool, exc_info=True)
        return False
    return str(status or "").lower() in _JOB_STANDS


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
    """Dispatch reads normally; fence checkpoint replays of mutating tools."""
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
        fence = _fence_of(state, call, name, arguments)
        cached = await asyncio.to_thread(
            journal.begin, identity, request_hash,
            str(state.get("thread_id") or ""), name,
            turn_id=turn_id, space=space_of_state(state), fence=fence, outside=outside,
        )
    except EffectUncertain as exc:
        raise exc.for_call(name, arguments)
    except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError) as exc:
        raise EffectUncertain("The effect receipt is unavailable; dispatch was withheld.",
                              kind="withheld").for_call(name, arguments) from exc
    watched = watched_effects.get()
    if watched is not None:
        watched[str(state["thread_id"])] = (identity, name)
    if cached is not None:
        if cached.get("not_run_again"):
            logger.warning("[effects] not run again: an earlier %s with the same request stands for it (effect=%s)",
                           name, identity[:12])
        else:
            logger.info("[effects] using recorded result tool=%s effect=%s", name, identity[:12])
        if cached.get("effect_uncertain"):
            raise EffectUncertain(unknown_effect_note(
                "recorded", reason=tool_safe_reason(cached),
            ), kind="recorded", reason=tool_safe_reason(cached)).for_call(name, arguments)
        return cached
    # Exceptions, cancellation and process death deliberately leave 'started'.
    try:
        result = await executor.execute(name, arguments)
    except Exception:
        # The tool raised after admission. The receipt stays 'started'. The
        # note does not carry the exception's text.
        raise EffectUncertain(unknown_effect_note("dispatch"), kind="dispatch").for_call(name, arguments) from None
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
    """Remove the completed receipts of a chat that ended (its thread never
    runs again). Blocking."""
    from kazma_core.paths import tool_effects_db

    return _EffectJournal(tool_effects_db(create=False)).forget_thread(thread_id)


def forget_turn_receipts(thread_ids: list[str], turn_uid: str) -> int:
    """Remove the completed receipts of the forgotten turn *turn_uid* under
    each of its chat's *thread_ids* (§15 I): what its calls returned goes
    with it. Blocking."""
    if not turn_uid:
        return 0
    from kazma_core.paths import tool_effects_db

    journal = _EffectJournal(tool_effects_db(create=False))
    return sum(journal.forget_thread(t, turn_uid=turn_uid) for t in dict.fromkeys(thread_ids) if t)


def record_unknown_answer(thread_id: str, space: str, text: str) -> str | None:
    """The person's answer to the unknown-outcome question -- retry, done or
    skip, in either language (``task_parking.effect_answer``, the one reading
    of it) -- kept on the thread's unanswered unknown receipts. Only this
    answer lets the same outside action run again ("retry") or stand as done;
    anything else the person says leaves it held, and the question is asked
    again when the action is. Returns the answer kept, or None. Blocking."""
    from kazma_core.agent.task_parking import effect_answer

    decision = effect_answer(text)
    if decision is None or not thread_id:
        return None
    from kazma_core.paths import tool_effects_db

    kept = _EffectJournal(tool_effects_db(create=False)).answer(thread_id, space, decision)
    if kept:
        logger.info("[effects] thread=%s: the person answered %s for %d unknown outcome(s)",
                    thread_id[:12], decision, kept)
    return decision if kept else None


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
