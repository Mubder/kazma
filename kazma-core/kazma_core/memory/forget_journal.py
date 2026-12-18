"""The forget journal: every forget, in order, outside the memory database.

Memory audits M08 and M10 (2026-10-13). Forget wrote straight into
``memory_state.db`` -- the ledger, the tombstones, then facts, summaries,
mirrors and remote vectors, with a commit in the middle (``invalidate_belief``
commits as it goes). Two things followed:

- **A forget cut short was reported done.** Asking again finished the facts
  only; summaries stayed active, remote vectors and mirror tombstones were
  never retried, and nothing applied the ledger to rows written afterwards.
- **A restore undid every forget since its backup.** The ledger lives in the
  same file as the memories, so yesterday's ``memory_state.db`` brought back
  every turn forgotten since, and turn reconcile rebuilt the rest from the
  chat store.

So each forget -- a turn, a chat's past, a keep-out, letting a chat back in, a
weekly summary -- is first appended here, in its own file
(``paths.memory_forget_journal_db``; backed up with the data directory, never
with the memory database's own backups). The memory database records which
entries it has applied (``memory_forget_applied``, inside it on purpose: an
older copy lacks the marks of later forgets). :func:`apply_pending` applies,
in order, every entry the database in place has not -- at boot, and on the
15-minute maintenance cadence ("forget convergence"), which also retries remote
deletes and applies the ledger to rows a race let through
(:func:`forget.enforce_ledger`). An entry is applied when its local steps are
done; a remote delete that fails waits in :func:`retry_remote_deletes`.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kazma_core.spaces.scope import space_named_or_bound

logger = logging.getLogger(__name__)

__all__ = [
    "Entry",
    "append",
    "apply_pending",
    "chat_entries",
    "chat_forget_pending",
    "entries_of",
    "entry_keys",
    "forgotten_since",
    "health",
    "keys_detail",
    "keep_out_before",
    "keep_out_detail",
    "journaled_seqs",
    "keep_later_forgets",
    "mark_applied",
    "pending",
    "queue_remote_delete",
    "recent_chat_forgets",
    "recorded_keys",
    "retry_remote_deletes",
    "state",
]

#: ``entry``: every fact filed under a member's entry in a shared space
#: (Spaces S1-11, N36); the entry's id is the ``session_key``.
#: ``mentions``: "forget everything that mentions X" (the memory framework
#: audit's F5, part D): the ids it forgot, never the text (``detail``).
KINDS = ("turn", "chat", "keep_out", "remember", "summary", "rewind", "entry", "mentions")

#: The kinds whose ``detail`` records the chat's keys when it was forgotten
#: (``{"keys": [...]}``): a chat deleted since has no copy in the chat store
#: to name its other key, and a restore brought the memory back under it
#: (the memory framework audit's F11).
_KEYED_KINDS = ("turn", "chat", "keep_out", "remember")

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS forget_journal (
      seq           INTEGER PRIMARY KEY AUTOINCREMENT,
      at            REAL NOT NULL,
      kind          TEXT NOT NULL,
      tenant_id     TEXT NOT NULL DEFAULT 'default',
      session_key   TEXT NOT NULL DEFAULT '',
      turn_number   INTEGER NOT NULL DEFAULT 0,
      question_sha  TEXT NOT NULL DEFAULT '',
      episode_id    TEXT NOT NULL DEFAULT '',
      summary_id    TEXT NOT NULL DEFAULT ''
    )""",
    # A remote vector a forget could not delete (the index unreachable):
    # retried every pass until it is gone. Here, not in the memory database,
    # so a restore does not lose the retry either.
    """CREATE TABLE IF NOT EXISTS forget_remote_pending (
      item_id    TEXT PRIMARY KEY,
      tenant_id  TEXT NOT NULL DEFAULT 'default',
      added_at   REAL NOT NULL,
      attempts   INTEGER NOT NULL DEFAULT 0
    )""",
)


@dataclass(frozen=True, slots=True)
class Entry:
    seq: int
    at: float
    kind: str
    tenant_id: str
    session_key: str
    turn_number: int
    question_sha: str
    episode_id: str
    summary_id: str
    #: A ``rewind``'s questions: JSON ``{turn: question_sha}`` (FA-102), or
    #: ``{turn: [question_sha, turn_uid]}`` since 2026-12.
    detail: str = ""
    #: The forgotten turn's id (``agent/turn_identity.py``, 2026-12); ""
    #: for a turn from before ids, or an entry from before.
    turn_uid: str = ""


def _connect() -> sqlite3.Connection:
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.paths import memory_forget_journal_db

    # Autocommit: every statement is its own transaction (AGENTS.md section 35).
    conn = sqlite3.connect(memory_forget_journal_db(), timeout=30, isolation_level=None,
                           check_same_thread=False)
    apply_sqlite_pragmas(conn)
    for ddl in _SCHEMA:
        conn.execute(ddl)
    from kazma_core.db.sqlite_columns import add_missing_columns

    add_missing_columns(conn, "forget_journal", [("detail", "TEXT NOT NULL DEFAULT ''"),
                                                 ("turn_uid", "TEXT NOT NULL DEFAULT ''")])
    return conn


def append(
    kind: str, *, tenant_id: str, session_key: str = "", turn_number: int = 0,
    question_sha: str = "", episode_id: str = "", summary_id: str = "", detail: str = "",
    turn_uid: str = "",
) -> int:
    """Record a forget before it changes anything; its sequence number.

    Raises when it cannot: a forget that starts without its entry is one a
    restore can undo."""
    if kind not in KINDS:
        raise ValueError(f"unknown forget kind {kind!r}")
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO forget_journal (at, kind, tenant_id, session_key, turn_number, question_sha, "
            "episode_id, summary_id, detail, turn_uid) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), kind, space_named_or_bound(tenant_id), session_key or "", int(turn_number or 0),
             question_sha or "", episode_id or "", summary_id or "", detail or "", turn_uid or ""),
        )
        return int(cur.lastrowid)
    finally:
        conn.close()


def keys_detail(keys: list[str]) -> str:
    """The ``detail`` of an entry of :data:`_KEYED_KINDS`: the chat's keys."""
    return json.dumps({"keys": [k for k in dict.fromkeys(keys) if k]})


def chat_detail(keys: list[str], turns: list[tuple[int, str, str]]) -> str:
    """The ``detail`` of a ``chat`` entry: the chat's keys (:func:`keys_detail`)
    and every turn the chat had said by then (turn number, question hash,
    turn id), which its replay ledgers whether or not the restored copy holds
    them (2026-12)."""
    try:
        data = json.loads(keys_detail(keys) or "{}")
    except (TypeError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    data["turns"] = [[int(t), str(sha), str(uid)] for t, sha, uid in turns]
    return json.dumps(data)


def keep_out_detail(keys: list[str], before: set[str], since: float) -> str:
    """Only stable ids, never words. A fork inherits the same boundary."""
    return json.dumps({"keys": keys, "before": sorted(before), "since": since})


def keep_out_before(tenant_id: str, keys: list[str]) -> set[str] | None:
    """Ids already in the chat when it was excluded. None for older entries."""
    conn = _connect()
    try:
        marks = ",".join("?" for _ in keys)
        row = conn.execute(
            "SELECT detail FROM forget_journal WHERE kind = 'keep_out' AND tenant_id = ? "
            f"AND session_key IN ({marks}) ORDER BY seq DESC LIMIT 1", (tenant_id, *keys)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    data = json.loads(row[0] or "{}")
    return set(data["before"]) if isinstance(data, dict) and "before" in data else None


def _entry_turns(e: Entry) -> list[tuple[int, str, str]]:
    """The turns a ``chat`` entry recorded (:func:`chat_detail`); [] for an
    entry from before 2026-12."""
    try:
        data = json.loads(e.detail or "{}")
    except (TypeError, ValueError):
        return []
    turns = data.get("turns") if isinstance(data, dict) else None
    return [(int(t[0]), str(t[1]), str(t[2])) for t in turns or []
            if isinstance(t, list) and len(t) == 3]


def _detail_keys(e: Entry) -> list[str]:
    """The keys an entry of :data:`_KEYED_KINDS` recorded (:func:`keys_detail`)."""
    if e.kind not in _KEYED_KINDS or not e.detail:
        return []
    try:
        data = json.loads(e.detail)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict) and isinstance(data.get("keys"), list):
        return [str(k) for k in data["keys"] if k]
    return []


def recorded_keys(e: Entry) -> list[str]:
    """The keys the entry's chat was stored under when it was forgotten and
    the entry's own, without asking the chat store (a pass reading many
    chats' records). [] for an entry that names no chat."""
    if not e.session_key:
        return []
    return list(dict.fromkeys([*_detail_keys(e), e.session_key]))


def entry_keys(e: Entry) -> list[str]:
    """Every key the entry's chat is stored under: those recorded when it was
    forgotten (:func:`keys_detail`), those the chat store knows now, and the
    entry's own. [] for an entry that names no chat."""
    if not e.session_key:
        return []
    from kazma_core.memory.forget import chat_keys
    from kazma_core.spaces.scope import space_of_record

    # The entry's own space's copies (2026-12): another space's chat under
    # the same id is not this forget's.
    return list(dict.fromkeys([*_detail_keys(e), *chat_keys(e.session_key, tenant_id=space_of_record(e.tenant_id)),
                               e.session_key]))


def entries_of(*kinds: str) -> list[Entry]:
    """Every entry of *kinds* (all kinds when none), in order: a pass that
    reads many chats' records reads the journal once. Blocking."""
    return _entries(kinds=tuple(kinds) or KINDS)


def _entries(*, kinds: tuple[str, ...] = KINDS, since: float = 0.0) -> list[Entry]:
    conn = _connect()
    try:
        marks = ",".join("?" for _ in kinds)
        rows = conn.execute(
            "SELECT seq, at, kind, tenant_id, session_key, turn_number, question_sha, episode_id, summary_id, "
            f"detail, turn_uid FROM forget_journal WHERE kind IN ({marks}) AND at >= ? ORDER BY seq",
            (*kinds, float(since)),
        ).fetchall()
    finally:
        conn.close()
    return [Entry(int(r[0]), float(r[1]), str(r[2]), str(r[3]), str(r[4]), int(r[5]), str(r[6]),
                  str(r[7]), str(r[8]), str(r[9] or ""), str(r[10] or "")) for r in rows]


def forgotten_summaries(tenant_id: str) -> set[str]:
    """The summaries (weekly or roll-up) the ledger holds forgotten for
    *tenant_id*: a forget of one (``summary``) and those a forget of
    everything that mentions a name took with it (``mentions``, its
    ``summaries``), journaled by the tenants ``tenant_view.ledger_reach``
    names: its own, and the owner's while Spaces is not enforced. Never by id
    alone: a member of another space could otherwise hold back the owner's
    summary by naming its id (the fifth follow-up review's N2). A planner
    asks it before writing one again, so a restored database that lost the
    tombstone does not bring it back."""
    from kazma_core.memory.tenant_view import ledger_reach

    reach = set(ledger_reach(tenant_id))
    out: set[str] = set()
    for e in _entries(kinds=("summary", "mentions")):
        if e.tenant_id not in reach:
            continue
        if e.kind == "summary" and e.summary_id:
            out.add(e.summary_id)
        elif e.kind == "mentions" and e.detail:
            try:
                out.update(str(s) for s in (json.loads(e.detail).get("summaries") or []))
            except (ValueError, TypeError, AttributeError):
                logger.warning("[forget] a mentions entry's summaries could not be read (seq %s)", e.seq)
    return out


def _project_parts_in(e: Entry) -> dict[str, list[str]]:
    """The forgotten PROJECTS' parts an entry journaled: a ``summary``
    entry's own (``{"level": "project", "parts": [...]}``), a ``mentions``
    entry's ``project_parts``. A month's never: its tombstone stays a
    month's (the seventh follow-up review's M-a)."""
    if not e.detail:
        return {}
    try:
        detail = json.loads(e.detail)
    except (ValueError, TypeError):
        logger.warning("[forget] an entry's detail could not be read (seq %s)", e.seq)
        return {}
    if not isinstance(detail, dict):
        return {}
    if e.kind == "summary":
        parts = detail.get("parts") if detail.get("level") == "project" else None
        return {e.summary_id: [str(p) for p in parts]} if parts and e.summary_id else {}
    found = detail.get("project_parts") or {}
    if not isinstance(found, dict):
        return {}
    # a malformed project's parts are skipped, never blocking the rest
    return {str(k): [str(p) for p in v] for k, v in found.items() if isinstance(v, list) and v}


def forgotten_rollup_parts(tenant_id: str) -> dict[str, set[str]]:
    """The parts (weekly summary ids) each forgotten project roll-up had when
    it was forgotten, by a ``summary`` or a ``mentions`` entry, for
    *tenant_id* by ``tenant_view.ledger_reach``: after a memory restore that
    lost the project's row, the planner still knows it (the sixth follow-up
    review's M1; the seventh's M-b)."""
    from kazma_core.memory.tenant_view import ledger_reach

    reach = set(ledger_reach(tenant_id))
    out: dict[str, set[str]] = {}
    for e in _entries(kinds=("summary", "mentions")):
        if e.tenant_id in reach:
            for rid, parts in _project_parts_in(e).items():
                out.setdefault(rid, set()).update(parts)
    return out


def backfill_project_parts(memory_conn: sqlite3.Connection) -> int:
    """Fill the entries journaled before a forget recorded its projects'
    parts (``summary`` and ``mentions`` entries), from the memory database
    while it still holds those rows: so a restore that later loses them
    still knows each project. Idempotent; said in the log when it fills any.
    The number of entries filled."""
    from kazma_core.memory.topic_rollups import project_parts_of

    filled = 0
    conn = _connect()
    try:
        for e in _entries(kinds=("summary", "mentions")):
            have = _project_parts_in(e)
            try:
                detail = json.loads(e.detail) if e.detail else {}
            except (ValueError, TypeError):
                continue
            if not isinstance(detail, dict):
                continue
            ids = [e.summary_id] if e.kind == "summary" else [str(s) for s in detail.get("summaries") or []]
            missing = [i for i in ids if i and i not in have]
            found = project_parts_of(memory_conn, missing, e.tenant_id) if missing else {}
            if not found:
                continue
            if e.kind == "summary":
                detail.update(level="project", parts=found[e.summary_id])
            else:
                held = detail.get("project_parts")
                detail["project_parts"] = {**(held if isinstance(held, dict) else {}), **found}
            with conn:
                conn.execute("UPDATE forget_journal SET detail = ? WHERE seq = ?", (json.dumps(detail), e.seq))
            filled += 1
    finally:
        conn.close()
    if filled:
        logger.info("[forget] %d older forget entries now hold their projects' parts", filled)
    return filled


def journaled_seqs() -> list[int]:
    """Every entry's sequence number, read without writing (the restore
    drill: it never writes into the live data directory). Empty when there
    is no journal yet."""
    import os

    from kazma_core.paths import memory_forget_journal_db

    path = memory_forget_journal_db()
    if not os.path.exists(path):
        return []
    from kazma_core.db.sqlite_session import connect_read_only
    conn = connect_read_only(path)
    try:
        return [int(r[0]) for r in conn.execute("SELECT seq FROM forget_journal ORDER BY seq")]
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise
    finally:
        conn.close()


#: What an entry says, never its sequence number: two copies of the journal
#: number their entries alike only while one is the other's beginning.
_ENTRY_COLUMNS = ("at", "kind", "tenant_id", "session_key", "turn_number", "question_sha", "episode_id",
                  "summary_id", "detail", "turn_uid")


def _journal_rows(conn: sqlite3.Connection) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """``(entries as (seq, *_ENTRY_COLUMNS), remote deletes waiting)`` of a
    journal file, whatever its age (a column it lacks reads as '')."""
    have = {str(r[1]) for r in conn.execute("PRAGMA table_info(forget_journal)")}
    if not have:
        return [], []
    picked = ", ".join(c if c in have else "''" for c in _ENTRY_COLUMNS)
    rows = [tuple(r) for r in conn.execute(f"SELECT seq, {picked} FROM forget_journal ORDER BY seq")]  # nosec B608 - column names from the constant tuple
    try:
        remote = [tuple(r) for r in conn.execute(
            "SELECT item_id, tenant_id, added_at, attempts FROM forget_remote_pending")]
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        remote = []
    return rows, remote


def keep_later_forgets(installed: str | Path, current: str | Path) -> int:
    """Carry into the journal *installed* -- an older copy a restore or an
    import puts in place: a backup's, a bundle's -- every forget the journal
    *current* (the one in place now) holds and it lacks, in order, and the
    remote deletes still waiting. How many forgets were carried.

    A universal restore or a migration bundle brought back the journal as it
    was when the copy was taken (2026-12): every forget made since was gone
    from it, the memory restored with it held those turns whole, and nothing
    said so. Carried, each is pending for the memory database restored with
    the journal (its applied marks end where the copy does) and is applied
    when Kazma starts on it. A carried entry keeps its number when that is
    past every number of *installed*, as it is when the copy is this
    journal's own beginning; otherwise it and every one after it are
    numbered on, so the order holds.

    *current* is only read. Raises when either cannot be read or written:
    the caller says the forgets were not carried and installs nothing."""
    from kazma_core.db.sqlite_session import connect_read_only

    if not Path(current).is_file():
        return 0
    src = connect_read_only(str(current))
    try:
        rows, remote = _journal_rows(src)
    finally:
        src.close()
    if not rows and not remote:
        return 0
    dst = sqlite3.connect(str(installed), timeout=30)
    try:
        for ddl in _SCHEMA:
            dst.execute(ddl)
        from kazma_core.db.sqlite_columns import add_missing_columns

        add_missing_columns(dst, "forget_journal", [("detail", "TEXT NOT NULL DEFAULT ''"),
                                                    ("turn_uid", "TEXT NOT NULL DEFAULT ''")])
        dst.commit()
        held_rows, _held_remote = _journal_rows(dst)
        held = {r[1:] for r in held_rows}
        top = max((int(r[0]) for r in held_rows), default=0)
        marks = ", ".join("?" for _ in _ENTRY_COLUMNS)
        carried = 0
        numbered_on = False
        with dst:
            for row in rows:
                if row[1:] in held:
                    continue
                seq = int(row[0])
                if numbered_on or seq <= top:
                    numbered_on = True
                    dst.execute(f"INSERT INTO forget_journal ({', '.join(_ENTRY_COLUMNS)}) VALUES ({marks})",  # nosec B608 - constants only
                                row[1:])
                else:
                    dst.execute(f"INSERT INTO forget_journal (seq, {', '.join(_ENTRY_COLUMNS)}) "  # nosec B608 - constants only
                                f"VALUES (?, {marks})", row)
                    top = seq
                held.add(row[1:])
                carried += 1
            dst.executemany("INSERT OR IGNORE INTO forget_remote_pending (item_id, tenant_id, added_at, attempts) "
                            "VALUES (?, ?, ?, ?)", remote)
    finally:
        dst.close()
    if carried:
        logger.warning("[forget_journal] %d forget(s) made after the copy being put in place were kept in it; "
                       "they are applied to the memory it brings", carried)
    return carried


def mark_applied(conn: sqlite3.Connection, seq: int | None) -> None:
    """Record in the memory database that it holds *seq*'s effect (the
    caller commits).

    Every journaled forget passes here, on its own path and replayed over a
    restored older copy: the forgetting space's open tidy-up proposals go in
    the same transaction (``tidy_store.drop_after_forget``) -- the model
    wrote their reasons from the memory as it was before the forget."""
    if seq is None:
        return
    from kazma_core.memory.tidy_store import drop_after_forget

    drop_after_forget(conn, seq)
    conn.execute("INSERT OR IGNORE INTO memory_forget_applied (seq, applied_at) VALUES (?, ?)",
                 (int(seq), time.time()))


def pending(conn: sqlite3.Connection) -> list[Entry]:
    """The entries the memory database *conn* has not applied, in order."""
    applied = {int(r[0]) for r in conn.execute("SELECT seq FROM memory_forget_applied")}
    return [e for e in _entries() if e.seq not in applied]


def _apply(conn: sqlite3.Connection, e: Entry) -> None:
    """One entry's local effect on *conn* (idempotent); raises when it fails."""
    from kazma_core.memory import forget

    if e.kind == "turn":
        forget.replay_turn(conn, e)
    elif e.kind == "rewind":
        forget.replay_rewind(conn, e)
    elif e.kind == "chat":
        out = forget.forget_chat(e.session_key, tenant_id=e.tenant_id, conn=conn, journal=False,
                                 keys=entry_keys(e), turns=_entry_turns(e), at=e.at)
        if not out.get("ok") and out.get("error") != "chat required":
            raise RuntimeError(f"forget of chat {e.session_key} failed: {out}")
    elif e.kind in ("keep_out", "remember"):
        detail = json.loads(e.detail or "{}")
        detail = detail if isinstance(detail, dict) else {}
        forget.set_chat_remembered(e.session_key, e.kind == "remember", tenant_id=e.tenant_id,
                                   conn=conn, journal=False, keys=entry_keys(e), at=detail.get("since", e.at),
                                   turns=_entry_turns(e) if "turns" in detail else None)
    elif e.kind == "mentions":
        forget.replay_mentions(conn, e)
    elif e.kind == "entry":
        if _still_a_member(e):
            # Journaled before a membership change that did not happen (it
            # was refused, or the store went away), or the person is back:
            # a current member's facts are theirs (the S2-12 review).
            return
        out = forget.forget_entry(e.session_key, tenant_id=e.tenant_id, conn=conn, journal=False)
        if not out.get("ok"):
            raise RuntimeError(f"forget of entry {e.session_key} failed: {out}")
    elif e.kind == "summary":
        from kazma_core.memory.topic_summaries import forget_summary

        out = forget_summary(e.summary_id, tenant_id=e.tenant_id, conn=conn, journal=False)
        if not out.get("ok") and out.get("error") != "not_found":
            raise RuntimeError(f"forget of summary {e.summary_id} failed: {out}")


def _still_a_member(e: Entry) -> bool:
    """Whether the account of the entry *e* forgets is a member of its space
    now. Raises when accounts cannot be read: the entry stays pending."""
    from kazma_core.memory.speakers import account_of_entry
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import spaces_enforced

    account = account_of_entry(e.session_key)
    if account is None or not spaces_enforced():
        return False
    return identity.is_member(account, e.tenant_id)


#: This process's last failure of each entry still pending: its sequence
#: number -> (the exception's class, when). Memory health reads it; the class
#: only, never the message (it can quote a row).
_FAILURES: dict[int, tuple[str, float]] = {}


def apply_pending(conn: sqlite3.Connection | None = None, *, limit: int | None = None) -> dict[str, Any]:
    """Apply, in order, the entries the memory database has not.

    An entry that fails stays pending, and so does every later entry of the
    same chat (order matters there: a keep-out and the "remember" after it);
    the entries of other chats are applied (the memory framework audit's F11:
    one failing entry held every forget behind it, and nothing said so).

    Every pending entry is tried in one pass (2026-12): 200 a pass left a
    restored older copy answering with what the user had taken back for a
    15-minute pass per 200 forgets after the first, while recall read it.
    *limit* bounds a caller that wants fewer; what is left is in
    :func:`health`.
    """
    from kazma_core.memory.forget import _open

    own = conn is None
    conn = conn or _open()
    applied = 0
    failed: list[int] = []
    waiting: set[str] = set()
    try:
        todo = pending(conn)
        tried = 0
        for e in todo:
            if limit is not None and tried >= limit:
                break
            keys = set(entry_keys(e))
            if keys & waiting:
                continue
            tried += 1
            try:
                _apply(conn, e)
                mark_applied(conn, e.seq)
                conn.commit()
                applied += 1
                _FAILURES.pop(e.seq, None)
            except Exception as exc:
                if conn.in_transaction:
                    conn.rollback()
                logger.warning("[forget_journal] entry %d (%s) not applied yet; retried next pass",
                               e.seq, e.kind, exc_info=True)
                _FAILURES[e.seq] = (type(exc).__name__, time.time())
                failed.append(e.seq)
                waiting |= keys
        left = len(todo) - applied
        if applied:
            logger.info("[forget_journal] applied %d forget(s); %d pending", applied, left)
        return {"applied": applied, "pending": left, "failed": failed}
    finally:
        if own:
            conn.close()


def queue_remote_delete(item_id: str, tenant_id: str) -> None:
    """A remote vector a forget could not delete: retried every pass."""
    try:
        conn = _connect()
    except sqlite3.Error:
        logger.warning("[forget_journal] cannot record remote delete of %s", item_id, exc_info=True)
        return
    try:
        conn.execute(
            "INSERT OR IGNORE INTO forget_remote_pending (item_id, tenant_id, added_at) VALUES (?, ?, ?)",
            (item_id, space_named_or_bound(tenant_id), time.time()),
        )
    finally:
        conn.close()


def retry_remote_deletes(memory_conn: sqlite3.Connection, *, limit: int = 200) -> dict[str, int]:
    """Delete from the remote vector index what a forget could not."""
    from kazma_core.memory.backends import get_remote_vector_backend

    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT item_id, tenant_id FROM forget_remote_pending ORDER BY added_at LIMIT ?", (int(limit),)
        ).fetchall()
        if not rows:
            return {"deleted": 0, "pending": 0}
        del memory_conn
        backend = get_remote_vector_backend()
        if backend is None:
            # No remote index any more: nothing holds these vectors.
            conn.execute("DELETE FROM forget_remote_pending")
            return {"deleted": 0, "pending": 0}
        deleted = 0
        for item_id, tenant_id in rows:
            if backend.delete(item_id, tenant_id=tenant_id):
                conn.execute("DELETE FROM forget_remote_pending WHERE item_id = ?", (item_id,))
                deleted += 1
            else:
                conn.execute("UPDATE forget_remote_pending SET attempts = attempts + 1 WHERE item_id = ?",
                             (item_id,))
        left = conn.execute("SELECT COUNT(*) FROM forget_remote_pending").fetchone()[0]
        if left:
            logger.warning("[forget_journal] %d remote vector(s) of forgotten memories still to delete", left)
        return {"deleted": deleted, "pending": int(left)}
    finally:
        conn.close()


def state() -> dict[str, Any]:
    """For memory health: entries, and remote deletes waiting."""
    conn = _connect()
    try:
        return {
            "entries": int(conn.execute("SELECT COUNT(*) FROM forget_journal").fetchone()[0]),
            "remote_deletes_waiting": int(conn.execute(
                "SELECT COUNT(*) FROM forget_remote_pending").fetchone()[0]),
        }
    finally:
        conn.close()


def health(memory_db: str | None = None) -> dict[str, Any]:
    """For memory health: the forgets the memory database has not applied
    (how many, how old the oldest), the ones that failed in this process, and
    the remote deletes waiting. Read-only on both files. Raises when the
    journal or the memory database cannot be read."""
    import os

    from kazma_core.paths import memory_forget_journal_db, primary_memory_db

    path = memory_forget_journal_db()
    out: dict[str, Any] = {"entries": 0, "pending": 0, "oldest_pending_s": None, "failing": [],
                           "remote_deletes_waiting": 0, "oldest_remote_delete_s": None}
    if not os.path.exists(path):
        return out
    now = time.time()
    from kazma_core.db.sqlite_session import connect_read_only
    jconn = connect_read_only(path)
    try:
        rows = jconn.execute("SELECT seq, at, kind FROM forget_journal ORDER BY seq").fetchall()
        remote = jconn.execute("SELECT COUNT(*), MIN(added_at) FROM forget_remote_pending").fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return out
        raise
    finally:
        jconn.close()
    out["entries"] = len(rows)
    out["remote_deletes_waiting"] = int(remote[0] or 0)
    if remote[1] is not None:
        out["oldest_remote_delete_s"] = round(now - float(remote[1]), 1)
    mpath = memory_db or str(primary_memory_db())
    applied: set[int] = set()
    if os.path.exists(mpath):
        from kazma_core.db.sqlite_session import connect_read_only
        mconn = connect_read_only(mpath)
        try:
            applied = {int(r[0]) for r in mconn.execute("SELECT seq FROM memory_forget_applied")}
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
        finally:
            mconn.close()
    waiting = [(int(seq), float(at), str(kind)) for seq, at, kind in rows if int(seq) not in applied]
    out["pending"] = len(waiting)
    if waiting:
        out["oldest_pending_s"] = round(now - min(at for _s, at, _k in waiting), 1)
    out["failing"] = [
        {"seq": seq, "kind": kind, "error": _FAILURES[seq][0], "at": _FAILURES[seq][1]}
        for seq, _at, kind in waiting if seq in _FAILURES
    ]
    return out


def chat_entries(kind: str, *, tenant_id: str, keys: list[str], since: float = 0.0) -> list[Entry]:
    """The entries of *kind* of one chat (under any of *keys*) in one space,
    since *since*. Blocking."""
    return [e for e in _entries(kinds=(kind,), since=since) if e.tenant_id == tenant_id and e.session_key in keys]


def chat_forget_pending(tenant_id: str, keys: list[str]) -> bool:
    """Whether a forget of the chat, under any of *keys*, waits to be
    finished. Blocking."""
    from kazma_core.memory.forget import _open

    conn = _open()
    try:
        return any(e.kind == "chat" and e.tenant_id == tenant_id and e.session_key in keys for e in pending(conn))
    finally:
        conn.close()


def forgotten_since(thread_id: str, *, since: float, turn_uid: str = "") -> bool:
    """Whether the chat of *thread_id* was forgotten at or after *since* --
    a ``chat`` entry naming the thread among its keys -- or its turn
    *turn_uid* was (a ``turn`` entry): a turn a restart cut whose chat or
    turn was forgotten since is closed, never continued, so Continue cannot
    replay a send whose receipt the forget took (``kazma_ui.turn_resume``;
    the review-6 finding L1). Raises when the journal cannot be read.
    Blocking."""
    for e in _entries(kinds=("chat", "turn"), since=float(since)):
        if e.kind == "turn" and not (turn_uid and e.turn_uid == turn_uid):
            continue
        if thread_id in recorded_keys(e) or thread_id in entry_keys(e):
            return True
    return False


def recent_chat_forgets(*, within_s: float = 86400.0) -> list[Entry]:
    """Forgets of a chat's past in the last *within_s* (for the race sweep)."""
    return _entries(kinds=("chat",), since=time.time() - within_s)
