"""Durable invocation receipts for graph tool effects.

The receipt is written before dispatch and the returned result before the
graph checkpoints it. A replay returns that result; an interrupted dispatch
is held for reconciliation. This cannot make an external API atomic and
does not authorize whole-agent retries or repeat an unknown effect.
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
from pathlib import Path
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.spaces.scope import require_space_id, space_of_state

logger = logging.getLogger(__name__)

#: ``sqlite3.connect``'s wait for the write lock. A follow still inside its
#: request is younger than the pinned-request timeout plus this.
_CONNECT_TIMEOUT_S = 5
_PROCESS = uuid.uuid4().hex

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
"""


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
    if state.get("scheduled_occurrence"):
        parts.append(state["scheduled_occurrence"])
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
                ("operation", "TEXT NOT NULL DEFAULT ''"),
                ("attempt", "TEXT NOT NULL DEFAULT ''"),
                ("replay_id", "TEXT NOT NULL DEFAULT ''"),
                ("task_id", "TEXT NOT NULL DEFAULT ''"),
                ("step_id", "TEXT NOT NULL DEFAULT ''"),
            ))
            conn.execute("CREATE INDEX IF NOT EXISTS effect_operation ON tool_effects(operation)")
            conn.execute("CREATE INDEX IF NOT EXISTS effect_replay ON tool_effects(replay_id) WHERE replay_id != ''")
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

    def forget_thread(self, thread_id: str) -> int:
        """Remove the completed receipts of a thread that never runs again.
        A started one -- an effect whose outcome is unknown -- stays."""
        if not self.path.exists():
            return 0
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "DELETE FROM tool_effects WHERE state = 'completed' AND thread_id = ?", (thread_id,))
                return int(cur.rowcount or 0)

    def begin(
        self, effect_id: str, request_hash: str, thread_id: str, tool: str,
        *, turn_id: str = "", space: str = "", operation: str = "",
        proof: dict[str, str] | None = None, task_id: str = "", step_id: str = "",
        retries: frozenset[str] = frozenset(), attempt: str = "", recover: bool = False,
    ) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                if operation:
                    effect_id = self._reserve_operation(
                        conn, effect_id, operation, step_id, retries, attempt, recover,
                    )
                if proof is not None:
                    proof["effect_id"] = effect_id
                cur = conn.execute(
                    "INSERT OR IGNORE INTO tool_effects "
                    "(effect_id, request_hash, thread_id, tool, state, started_at, turn_id, space, operation, task_id, step_id, attempt) "
                    "VALUES (?, ?, ?, ?, 'started', ?, ?, ?, ?, ?, ?, ?)",
                    (effect_id, request_hash, thread_id, tool, time.time(), turn_id or "", space or "", operation, task_id, step_id, attempt),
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
    def _reserve_operation(
        conn: sqlite3.Connection, effect_id: str, operation: str, step_id: str,
        retries: frozenset[str], attempt: str, recover: bool,
    ) -> str:
        """Under the admission lock, replay each prior write once per recovery.

        Uncertainty fences the whole request even if its step is ambiguous.
        Success belongs to a step (or a scheduled occurrence). A new call in
        the same attempt is deliberate. Remember a recovery call's own ID
        too, in case its checkpoint is replayed before the next call.
        """
        exact = conn.execute(
            "SELECT effect_id FROM tool_effects WHERE effect_id = ? OR (replay_id != '' AND replay_id = ?)",
            (effect_id, effect_id),
        ).fetchone()
        if exact:
            # An exact replay also consumes this receipt for the new
            # attempt. Don't give it to a later deliberate call again.
            if recover:
                conn.execute("UPDATE tool_effects SET attempt = ? WHERE effect_id = ?", (attempt, exact[0]))
            return exact[0]
        previous = conn.execute(
            "SELECT effect_id FROM tool_effects WHERE operation = ? AND "
            "(state = 'started' OR json_extract(result_json, '$.effect_uncertain')) LIMIT 1",
            (operation,),
        ).fetchone()
        if previous:
            if previous[0] not in retries:
                return previous[0]
            # A human approved a new attempt. Keep the original receipt.
            conn.execute("UPDATE tool_effects SET operation = '' WHERE effect_id = ?", (previous[0],))
            return effect_id
        if recover:
            prior = conn.execute(
                "SELECT effect_id FROM tool_effects WHERE operation = ? AND step_id = ? AND attempt != ? "
                "AND state = 'completed' AND NOT coalesce(json_extract(result_json, '$.is_error'), 0) "
                "AND NOT coalesce(json_extract(result_json, '$.refused'), 0) "
                "ORDER BY rowid LIMIT 1", (operation, step_id, attempt),
            ).fetchone()
            if prior:
                conn.execute("UPDATE tool_effects SET attempt = ?, replay_id = ? WHERE effect_id = ?",
                             (attempt, effect_id, prior[0]))
                return prior[0]
        return effect_id

    def finish(self, effect_id: str, result: dict[str, Any]) -> None:
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        release = bool(result.get("refused") or result.get("is_error")) and not result.get("effect_uncertain")
        with closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE tool_effects SET state = 'completed', result_json = ?, completed_at = ?, "
                    "operation = CASE WHEN ? THEN '' ELSE operation END "
                    "WHERE effect_id = ? AND state = 'started'",
                    (encoded, time.time(), release, effect_id),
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
        turn_ids: list[str] | None = None, space: str | None = None, unresolved: bool = False,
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
            extra = ""
            tail = " ORDER BY started_at DESC LIMIT ?"
            if unresolved:
                where += " AND (state != 'completed' OR json_extract(result_json, '$.effect_uncertain'))"
                tail = " ORDER BY started_at, effect_id"
                if {"task_id", "step_id"} <= columns:
                    extra = "task_id, step_id, "
            else:
                args.append(min(1000, max(1, limit)))
            rows = conn.execute(
                "SELECT effect_id, thread_id, tool, state, started_at, completed_at, " + extra +
                "json_extract(result_json, '$.effect_uncertain') AS result_uncertain "
                "FROM tool_effects WHERE " + where + tail,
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
        "created_at": namespace, "iteration": 0, "_explicit_operation": True,
    }
    return await execute_effect(Executor(), state, {"id": operation_id, "name": tool}, arguments)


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
    for cid, result in {**(values.get("task_proofs") or {}), **(values.get("tool_results") or {})}.items():
        state = {**values, "iteration": result.get("iteration")}
        if _effect_identity(state, {"id": cid, "name": result.get("name")}) == receipt:
            return True
    return False


def pending_receipts(ledger: Any, since: float) -> list[dict[str, Any]]:
    """Recovery is independent of the history page size. Legacy rows use the task clock."""
    from kazma_core.paths import tool_effects_db

    rows = _EffectJournal(tool_effects_db()).inspect(ledger.thread_id, unresolved=True, space=ledger.tenant_id)
    decided = ledger.counters.get("effect_answers") or {}
    return [row for row in rows if row["effect_id"] not in decided and (
        row["task_id"] == ledger.task_id if row.get("task_id") else row["started_at"] >= since - 1
    )]


def _binding(state: dict[str, Any], name: str, arguments: dict[str, Any]) -> tuple[str, str, frozenset[str]]:
    from kazma_core.agent.task_check import _matches_step
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.agent.turn_tasks import live_this_turn

    live = live_this_turn(state)
    if not live:
        return "", "", frozenset()
    ledger = get_ledger_store().active_for(state["thread_id"], strict=True)
    if not ledger or ledger.task_id not in live:
        return sorted(live)[-1], "", frozenset()
    eligible = [s for s in ledger.steps if s.status in ("running", "pending") and s.kind != "synthesis"
                and _matches_step(s, {"name": name, "arguments": arguments})]
    running = [s for s in eligible if s.status == "running"]
    matches = running or eligible
    answers = ledger.counters.get("effect_answers") or {}
    return (ledger.task_id, matches[0].id if len(matches) == 1 else "",
            frozenset(ref for ref, answer in answers.items() if answer == "retry"))


def _operation(state: dict[str, Any], tool: str, request_hash: str, task_id: str) -> str:
    """Group identical requests for uncertainty checks across call IDs."""
    if state.get("_explicit_operation"):
        return ""  # execute_operation has its own deliberate operation id
    scope = ["plan", task_id] if task_id else ["turn", str(state["created_at"])]
    if state.get("scheduled_occurrence"):
        scope = ["scheduled", state["scheduled_occurrence"]]
    parts = [space_of_state(state), state["thread_id"], scope, tool, request_hash]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


async def execute_effect(
    executor: Any, state: dict[str, Any], call: dict[str, Any], arguments: dict[str, Any],
    *, proof: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Dispatch reads normally; fence checkpoint replays of mutating tools."""
    from kazma_core.safety.side_effects import requires_receipt

    name = str(call.get("name") or "")
    if not requires_receipt(name):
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
        from kazma_core.workspace.binding import resolve_active_root

        root = await asyncio.to_thread(resolve_active_root)
        request_hash = hashlib.sha256(json.dumps(
            {"arguments": arguments, "workspace": str(root)},
            sort_keys=True, ensure_ascii=False, allow_nan=False,
        ).encode()).hexdigest()
        # The turn id is a ContextVar: read it here, not in the worker thread.
        turn_id = current_turn_id()
        task_id, step_id, retries = await asyncio.to_thread(_binding, state, name, arguments)
        attempt = hashlib.sha256(json.dumps(
            [_PROCESS, state["created_at"], state.get("turn_uid")], default=str,
        ).encode()).hexdigest()
        cached = await asyncio.to_thread(
            journal.begin, identity, request_hash,
            str(state.get("thread_id") or ""), name,
            turn_id=turn_id, space=space_of_state(state),
            operation=_operation(state, name, request_hash, task_id), proof=proof,
            task_id=task_id, step_id=step_id, retries=retries, attempt=attempt,
            recover=bool(step_id or state.get("scheduled_occurrence")),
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
