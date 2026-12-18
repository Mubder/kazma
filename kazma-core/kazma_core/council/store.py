"""The council store: the only writer to ``council.db``.

A council is several models discussing one subject for one person, with
the person as the tenth seat ("Me"). Every message is its own row, carrying
the seat, the provider, the model asked for and the model that answered.
Progress is never held only in memory: the driver (``council.engine``)
works out its next step from these rows alone (``council.steps``), so a
restart loses nothing already said.

Every table carries ``tenant_id`` (the space) and ``asker`` (the person who
started the council). Every read and write here names both: a council of
another space, or of another person, answers exactly as an unknown one.

``rev`` is one counter per council. Every change raises it and stamps the
rows it touched, so the page's live stream sends only rows with a higher
``rev``; reload, reconnect and restart are one path.

A council is driven by one driver at a time. ``driver`` holds its token,
``<boot>:<nonce>``: a token no live driver of this process holds is a driver
that died, with its process (a restart) or by a fault. Reads present such a council as paused by the
restart, with its cut turn marked, and write nothing (a GET is write-free,
AGENTS.md §35); the next write on the council settles it
(:func:`settle_orphans`).

Spending is held here too, by one rule: a call's cost is counted the moment
it can have been incurred, at its worst case, and corrected only by a real
usage report. Before a call is sent its worst case is reserved in one
guarded ``UPDATE`` (:data:`_CAP_GUARD`), so nine calls in flight cannot pass
the cap together, and the closing's share is kept back from the start
(``close_reserve_*``). A call settled with a usage report counts what it
reports, past its reservation too; a call settled without one, or cut by a
Stop, a restart, a fault or a move, counts its reservation and is marked an
estimate (``estimated``). When what was counted leaves less than the
closing's share, a limited council pauses (``overrun``) and says so.
With ``cap_unlimited``, both numeric caps are inactive. Reservations and
settlement still use the same updates for every call.

Blocking: async callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

__all__ = [
    "BOOT", "LIVE", "TABLES", "NotDriver", "NotNow", "add_me_message", "ask_to_close", "ask_waiting_again",
    "begin_turn", "cap_reason", "claim_driver", "create_council", "cut_message", "cut_writing", "delete_council",
    "ensure_store",
    "forget_token", "mark_waiting", "next_attempt", "note_stop",
    "finish_council", "finish_turn", "let_go_if_idle", "list_councils", "load_state",
    "new_driver_token", "pause", "release_driver", "resume", "runs_for_supervision", "set_closing",
    "set_round", "set_seat", "settle_orphans",
]

logger = logging.getLogger(__name__)


class _Row(Protocol):
    """A stored row read by column name (``sqlite3.Row`` under ``row_factory``)."""

    def __getitem__(self, key: str, /) -> Any: ...


#: Every table of the store, in the order a delete empties them. A table
#: added to :data:`_SCHEMA` and not here fails ``tests/test_council_store.py``.
TABLES = ("council_positions", "council_points", "council_messages", "council_seats", "councils")
#: A council a driver is working on.
LIVE = ("running", "closing")
#: A message that is settled: its seat's turn is taken.
SETTLED = ("done", "failed", "refused")

#: This process's boot. A driver token of another boot died with its process.
BOOT = uuid.uuid4().hex[:12]

#: The most councils one person keeps listed at a time on the page.
LIST_LIMIT = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS councils (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    asker TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'en',
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'closing', 'paused', 'done', 'cancelled', 'failed')),
    pause_reason TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    closing INTEGER NOT NULL DEFAULT 0,
    round INTEGER NOT NULL DEFAULT 1,
    max_rounds INTEGER NOT NULL DEFAULT 0,
    settings_json TEXT NOT NULL DEFAULT '{}',
    sealed_view TEXT NOT NULL DEFAULT '',
    cap_usd REAL NOT NULL DEFAULT 2.0,
    cap_tokens INTEGER NOT NULL DEFAULT 1000000,
    spent_usd REAL NOT NULL DEFAULT 0,
    spent_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_usd REAL NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    close_reserve_usd REAL NOT NULL DEFAULT 0,
    close_reserve_tokens INTEGER NOT NULL DEFAULT 0,
    unpriced INTEGER NOT NULL DEFAULT 0,
    estimated INTEGER NOT NULL DEFAULT 0,
    parent_id TEXT NOT NULL DEFAULT '',
    branched_at_round INTEGER NOT NULL DEFAULT 0,
    driver TEXT NOT NULL DEFAULT '',
    rev INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL DEFAULT 0,
    progress_at REAL NOT NULL DEFAULT 0,
    ended_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_councils_asker ON councils(tenant_id, asker, created_at);

CREATE TABLE IF NOT EXISTS council_seats (
    council_id TEXT NOT NULL,
    letter TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    asker TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'resting', 'out')),
    out_reason TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'seat',
    misses INTEGER NOT NULL DEFAULT 0,
    rev INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (council_id, letter)
);

CREATE TABLE IF NOT EXISTS council_messages (
    id TEXT PRIMARY KEY,
    council_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    asker TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL DEFAULT 0,
    round INTEGER NOT NULL DEFAULT 1,
    kind TEXT NOT NULL DEFAULT 'full'
        CHECK (kind IN ('opening', 'full', 'short', 'direct', 'me', 'close')),
    seat TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    addressed_to TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    gist TEXT NOT NULL DEFAULT '',
    parts_json TEXT NOT NULL DEFAULT '[]',
    thinking TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'done'
        CHECK (state IN ('writing', 'done', 'cut', 'failed', 'refused')),
    note TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model_asked TEXT NOT NULL DEFAULT '',
    model_answered TEXT NOT NULL DEFAULT '',
    read_up_to INTEGER NOT NULL DEFAULT 0,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    cost_known INTEGER NOT NULL DEFAULT 1,
    estimated INTEGER NOT NULL DEFAULT 0,
    counted_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_usd REAL NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL DEFAULT 0,
    done_at REAL NOT NULL DEFAULT 0,
    rev INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_council_messages_seq ON council_messages(council_id, seq);

CREATE TABLE IF NOT EXISTS council_points (
    council_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    asker TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    statement TEXT NOT NULL DEFAULT '',
    opened_by TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    round INTEGER NOT NULL DEFAULT 1,
    rev INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (council_id, number, version)
);

CREATE TABLE IF NOT EXISTS council_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    council_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    asker TEXT NOT NULL DEFAULT '',
    point INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    seat TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    round INTEGER NOT NULL DEFAULT 1,
    kind TEXT NOT NULL DEFAULT 'open',
    stance TEXT NOT NULL DEFAULT 'unsure' CHECK (stance IN ('agree', 'disagree', 'unsure')),
    why TEXT NOT NULL DEFAULT '',
    changed_because TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    rev INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_council_positions ON council_positions(council_id, point, version);
"""

#: Columns added after the first schema (``db.sqlite_columns``): ``stops``
#: counts the person's Stops, so a Continue admitted across one is refused;
#: ``overran`` is set when a call reported more than it reserved and that
#: ate into the closing's share, until a Continue makes the share whole
#: again (:func:`cap_reason`).
_ADDED_COLUMNS = (("councils", (("stops", "INTEGER NOT NULL DEFAULT 0"),
                                ("overran", "INTEGER NOT NULL DEFAULT 0"),
                                ("cap_unlimited", "INTEGER NOT NULL DEFAULT 0"))),)

#: Dollars below this are float residue, never money (a reservation let go
#: leaves ``2.7e-17``): compared and stored with this tolerance.
USD_EPSILON = 1e-9

#: What of the closing's share is still to be kept back from every other
#: call, in an expression over a ``councils`` row: the share, less what the
#: final views being written or written hold or have counted. Before the
#: closing that is the whole share; once the final views are reserved they
#: hold it themselves, so a direct question during the closing never keeps
#: it back a second time. A final view cut by a Stop is asked again, so the
#: share for it stays kept back.
_CLOSE_USED_USD = ("(SELECT COALESCE(SUM(m.reserved_usd + m.cost_usd), 0) FROM council_messages m "
                   "WHERE m.council_id = councils.id AND m.kind = 'close' AND m.state != 'cut')")
_CLOSE_USED_TOKENS = ("(SELECT COALESCE(SUM(m.reserved_tokens + m.counted_tokens), 0) FROM council_messages m "
                      "WHERE m.council_id = councils.id AND m.kind = 'close' AND m.state != 'cut')")
SHARE_LEFT_USD = f"MAX(0, councils.close_reserve_usd - {_CLOSE_USED_USD})"
SHARE_LEFT_TOKENS = f"MAX(0, councils.close_reserve_tokens - {_CLOSE_USED_TOKENS})"

#: For a limited council, a call is reserved only when what is
#: spent, what is reserved and this call's worst case stay under the cap,
#: less what is still kept back for the closing unless this call is the
#: closing. One ``UPDATE``, so concurrent reservations are serialized by
#: SQLite and cannot pass the cap together (``tests/test_council_spend.py``
#: takes it out as a control).
_CAP_GUARD = (
    "(cap_unlimited = 1 OR (spent_usd + reserved_usd + :usd <= cap_usd"
    f" - (CASE WHEN :closing THEN 0 ELSE {SHARE_LEFT_USD} END) + {USD_EPSILON}"
    " AND spent_tokens + reserved_tokens + :tokens <= cap_tokens"
    f" - (CASE WHEN :closing THEN 0 ELSE {SHARE_LEFT_TOKENS} END)))"
)

#: The council statuses each kind of call is sent in. A round's call is
#: never sent once its council paused (a sibling's refusal at the cap) or
#: turned to its closing; a direct question is answered while paused too.
_SENT_IN = {"opening": ("running",), "full": ("running",), "close": ("closing",),
            "direct": ("running", "closing", "paused")}


class NotDriver(RuntimeError):
    """The council is driven by another token now (a Stop, a delete, or a
    second driver): the caller stops without writing."""


class NotNow(RuntimeError):
    """The council is not in a state for this kind of call (a round's call
    after a pause, or after it turned to its closing): nothing is reserved
    and nothing is sent, and the caller stops without writing."""


def _db_path() -> str:
    from kazma_core.paths import data_dir

    return str(Path(data_dir()) / "council.db")


_schema_lock = threading.Lock()
_schema_ready: set[str] = set()


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    """A short-lived autocommit connection, opened, used and closed by one
    call. Grouped writes go through :func:`_immediate`."""
    from kazma_core.config_store import apply_sqlite_pragmas

    path = _db_path()
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    try:
        apply_sqlite_pragmas(conn)
        conn.row_factory = sqlite3.Row
        if path not in _schema_ready:
            with _schema_lock:
                if path not in _schema_ready:
                    _make_schema(conn)
                    _schema_ready.add(path)
        yield conn
    finally:
        conn.close()


#: The councils this thread's open transaction changed: their pages' bells
#: ring once it commits (``council.live``).
_changed = threading.local()


@contextmanager
def _immediate(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One ``BEGIN IMMEDIATE`` write: committed when the block ends, rolled
    back when it raises or is left by a cancellation. Once committed, the
    bell of every council it changed rings."""
    _changed.ids = set()
    conn.execute("BEGIN IMMEDIATE")
    committed = False
    try:
        yield conn
        conn.execute("COMMIT")
        committed = True
    finally:
        if not committed and conn.in_transaction:
            conn.execute("ROLLBACK")
        ids, _changed.ids = getattr(_changed, "ids", set()), set()
        if committed and ids:
            from kazma_core.council import live

            for council_id in ids:
                live.changed(council_id)


def _ring(council_id: str) -> None:
    ids = getattr(_changed, "ids", None)
    if ids is not None:
        ids.add(council_id)


def _make_schema(conn: sqlite3.Connection) -> None:
    from kazma_core.db.sqlite_columns import add_missing_columns

    conn.executescript(_SCHEMA)
    for table, columns in _ADDED_COLUMNS:
        add_missing_columns(conn, table, columns)


def ensure_store() -> None:
    """Make the tables when they are missing (a moved space lands in them:
    ``spaces.row_stores``)."""
    with _connection() as conn:
        _make_schema(conn)


#: The driver tokens a live driver of this process holds. A token in a row
#: that is not here is a driver that died: with its process (a restart), or
#: by a fault no handler caught.
_held: set[str] = set()
_held_lock = threading.Lock()


def new_driver_token() -> str:
    """A token for a driver about to take a council; it counts as alive until
    :func:`forget_token`."""
    token = f"{BOOT}:{uuid.uuid4().hex[:8]}"
    with _held_lock:
        _held.add(token)
    return token


def forget_token(token: str) -> None:
    """The driver holding *token* has ended (or never started)."""
    with _held_lock:
        _held.discard(token)


def _ours(token: str) -> bool:
    with _held_lock:
        return bool(token) and token in _held


def _alive_now() -> frozenset[str]:
    """The tokens live drivers hold now: a read takes them before its rows
    (:func:`_dead`)."""
    with _held_lock:
        return frozenset(_held)


def _dead(token: str, alive_at_read: frozenset[str]) -> bool:
    """*token* is a dead driver's, as a read judges it: held neither when the
    read began (*alive_at_read*) nor now. A driver that ends while its rows
    are read left them as it ended, never as a dead driver's: its last
    write was read, or rings for the next read (``council.live``)."""
    return bool(token) and token not in alive_at_read and not _ours(token)


def _bump(conn: sqlite3.Connection, council_id: str) -> int:
    """Raise the council's ``rev`` and return it; the caller stamps the rows
    it writes in the same transaction with it."""
    conn.execute("UPDATE councils SET rev = rev + 1, progress_at = ? WHERE id = ?",
                 (time.time(), council_id))
    _ring(council_id)
    row = conn.execute("SELECT rev FROM councils WHERE id = ?", (council_id,)).fetchone()
    return int(row["rev"]) if row is not None else 0


def _owned(conn: sqlite3.Connection, tenant: str, asker: str, council_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM councils WHERE id = ? AND tenant_id = ? AND asker = ?",
                        (council_id, tenant, asker)).fetchone()


def _next_seq(conn: sqlite3.Connection, council_id: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM council_messages WHERE council_id = ?",
                       (council_id,)).fetchone()
    return int(row["s"]) + 1


# ── Making and reading ──────────────────────────────────────────────────


def create_council(*, tenant: str, asker: str, council_id: str, title: str, subject: str,
                   language: str, seats: list[dict[str, str]], max_rounds: int, cap_usd: float,
                   cap_tokens: int, close_reserve_usd: float, close_reserve_tokens: int,
                   sealed_view: str, settings: dict[str, Any], driver: str, cap_unlimited: bool = False) -> None:
    """Write a new council, running and held by *driver*, with its seats."""
    now = time.time()
    with _connection() as conn, _immediate(conn):
        conn.execute(
            "INSERT INTO councils (id, tenant_id, asker, title, subject, language, status, round, "
            "max_rounds, settings_json, sealed_view, cap_usd, cap_tokens, cap_unlimited, close_reserve_usd, "
            "close_reserve_tokens, driver, rev, created_at, progress_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'running', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (council_id, tenant, asker, title, subject, language, int(max_rounds),
             json.dumps(settings, ensure_ascii=False), sealed_view, float(cap_usd), int(cap_tokens), int(cap_unlimited),
             float(close_reserve_usd), int(close_reserve_tokens), driver, now, now))
        conn.executemany(
            "INSERT INTO council_seats (council_id, letter, tenant_id, asker, provider, model, label, rev) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            [(council_id, s["letter"], tenant, asker, s["provider"], s["model"], s.get("label", ""))
             for s in seats])


def _rows(conn: sqlite3.Connection, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _let_go_of(held: float, released: float) -> float:
    """What is still reserved after *released* is let go of *held*: never
    below 0, and never float residue (:data:`USD_EPSILON`)."""
    left = float(held) - float(released)
    return 0.0 if left < USD_EPSILON else round(left, 12)


def _as_read(state: dict[str, Any], alive_at_read: frozenset[str]) -> dict[str, Any]:
    """A council whose driver died with its process, as the page and the
    supervisor read it: paused by the restart, its writing turn cut and
    counted at its worst case, exactly as the next write will count it
    (:func:`settle_orphans`, :func:`_count`). Writes nothing. A driver that
    ended while the rows were read is no dead one (:func:`_dead`)."""
    council = state["council"]
    token = str(council.get("driver") or "")
    if _dead(token, alive_at_read):
        council["orphaned"] = True
        if council["status"] in LIVE:
            council["status"] = "paused"
            council["pause_reason"] = "interrupted"
        for m in state.get("messages", ()):
            if m["state"] == "writing":
                _count_on_read(council, m)
                m["state"] = "cut"
                m["note"] = "cut_restart"
    return state


def _count_on_read(council: dict[str, Any], m: dict[str, Any]) -> None:
    """:func:`_count` of a cut call's reservation, on the rows as read. A cut
    final view no longer uses the closing's share (``SHARE_LEFT_USD``)."""
    usd, tokens = float(m.get("reserved_usd") or 0.0), int(m.get("reserved_tokens") or 0)
    if m.get("kind") == "close" and "close_used_usd" in council:
        council["close_used_usd"] = float(council["close_used_usd"] or 0.0) - usd - float(m.get("cost_usd") or 0.0)
        council["close_used_tokens"] = (int(council["close_used_tokens"] or 0) - tokens
                                        - int(m.get("counted_tokens") or 0))
    flag = 1 if usd > 0 or tokens > 0 else 0
    priced = bool(m.get("cost_known", 1))
    council["reserved_usd"] = _let_go_of(council.get("reserved_usd") or 0.0, usd)
    council["reserved_tokens"] = max(0, int(council.get("reserved_tokens") or 0) - tokens)
    council["spent_usd"] = float(council.get("spent_usd") or 0.0) + usd
    council["spent_tokens"] = int(council.get("spent_tokens") or 0) + tokens
    council["estimated"] = max(int(council.get("estimated") or 0), flag)
    council["unpriced"] = max(int(council.get("unpriced") or 0), 0 if priced or tokens <= 0 else 1)
    m["cost_usd"] = float(m.get("cost_usd") or 0.0) + usd
    m["counted_tokens"] = int(m.get("counted_tokens") or 0) + tokens
    m["estimated"] = max(int(m.get("estimated") or 0), flag)
    m["reserved_usd"], m["reserved_tokens"] = 0.0, 0


def load_state(tenant: str, asker: str, council_id: str, *, after: int = 0) -> dict[str, Any] | None:
    """The council with its seats, points and positions, and its messages
    with ``rev`` above *after* (all of them for 0); None for a council that
    is not this person's in this space, exactly as for an unknown one."""
    alive = _alive_now()
    with _connection() as conn:
        council = conn.execute(
            f"SELECT *, {_CLOSE_USED_USD} AS close_used_usd, {_CLOSE_USED_TOKENS} AS close_used_tokens "  # nosec B608 - fixed subqueries
            "FROM councils WHERE id = ? AND tenant_id = ? AND asker = ?", (council_id, tenant, asker)).fetchone()
        if council is None:
            return None
        state = {
            "council": dict(council),
            "seats": _rows(conn, "SELECT * FROM council_seats WHERE council_id = ? ORDER BY letter",
                           (council_id,)),
            "messages": _rows(conn, "SELECT * FROM council_messages WHERE council_id = ? AND rev > ? "
                                    "ORDER BY seq", (council_id, int(after))),
            "points": _rows(conn, "SELECT * FROM council_points WHERE council_id = ? "
                                  "ORDER BY number, version", (council_id,)),
            "positions": _rows(conn, "SELECT * FROM council_positions WHERE council_id = ? ORDER BY id",
                               (council_id,)),
        }
    state = _as_read(state, alive)
    c = state["council"]
    # What is still kept back for the closing (SHARE_LEFT_*), as read.
    c["share_left_usd"] = max(0.0, float(c["close_reserve_usd"]) - float(c.pop("close_used_usd") or 0.0))
    c["share_left_tokens"] = max(0, int(c["close_reserve_tokens"]) - int(c.pop("close_used_tokens") or 0))
    return state


def list_councils(tenant: str, asker: str) -> list[dict[str, Any]]:
    """This person's councils in this space, newest first, with their seats'
    letters and names (no messages)."""
    alive = _alive_now()
    with _connection() as conn:
        councils = _rows(conn, "SELECT id, title, subject, language, status, pause_reason, stop_reason, "
                               "round, cap_usd, cap_unlimited, spent_usd, spent_tokens, reserved_usd, reserved_tokens, unpriced, "
                               "estimated, driver, created_at, ended_at FROM councils WHERE tenant_id = ? "
                               "AND asker = ? ORDER BY created_at DESC LIMIT ?", (tenant, asker, LIST_LIMIT))
        ids = [c["id"] for c in councils]
        found: dict[str, dict[str, list[dict[str, Any]]]] = {i: {"seats": [], "points": [], "positions": []}
                                                             for i in ids}
        if ids:
            marks = ",".join("?" * len(ids))
            for table, columns, order in (
                    ("council_seats", "council_id, letter, provider, model, label, status", "letter"),
                    ("council_points", "council_id, number, version, name, statement, opened_by, round",
                     "number, version"),
                    ("council_positions", "council_id, point, version, seat, stance, why, round, kind, "
                                          "message_id, changed_because", "id")):
                key = table.replace("council_", "")
                for r in _rows(conn, f"SELECT {columns} FROM {table} "  # nosec B608 - fixed names, placeholders
                                     f"WHERE council_id IN ({marks}) ORDER BY {order}", tuple(ids)):
                    found[r["council_id"]][key].append(r)
    for c in councils:
        token = str(c.pop("driver", "") or "")
        held_usd, held_tokens = float(c.pop("reserved_usd") or 0.0), int(c.pop("reserved_tokens") or 0)
        if _dead(token, alive):
            # Read as the next write settles it (:func:`_as_read`): what its
            # dead driver held is counted at its worst case.
            if c["status"] in LIVE:
                c["status"], c["pause_reason"] = "paused", "interrupted"
            if held_usd >= USD_EPSILON or held_tokens > 0:
                c["spent_usd"] = float(c["spent_usd"] or 0.0) + held_usd
                c["spent_tokens"] = int(c["spent_tokens"] or 0) + held_tokens
                c["estimated"] = 1
        c.update(found.get(c["id"], {"seats": [], "points": [], "positions": []}))
    return councils


# ── Driving ─────────────────────────────────────────────────────────────


def settle_orphans(tenant: str, asker: str, council_id: str) -> bool:
    """Settle a council whose driver died (with its process, or by a fault):
    a running one pauses (``interrupted``), and its writing turn is cut and
    counted at its worst case. Returns True when something was settled."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None:
            return False
        token = str(council["driver"] or "")
        if not token or _ours(token):
            return False
        rev = _bump(conn, council_id)
        _cut(conn, council_id, rev, note="cut_restart")
        conn.execute(
            "UPDATE councils SET driver = '', rev = ?, "
            "pause_reason = CASE WHEN status IN ('running', 'closing') THEN 'interrupted' ELSE pause_reason END, "
            "status = CASE WHEN status IN ('running', 'closing') THEN 'paused' ELSE status END "
            "WHERE id = ?", (rev, council_id))
        return True


def _count_cut(conn: sqlite3.Connection, council_id: str, m: _Row) -> tuple[float, int]:
    """What a call cut before it settled counts: its reservation, the most
    it can have cost (it may have been sent; no usage report came back)."""
    return float(m["reserved_usd"]), int(m["reserved_tokens"])


def _count(conn: sqlite3.Connection, council_id: str, message_id: str, usd: float, tokens: int, *,
           estimated: bool, priced: bool, rev: int) -> None:
    """Count *usd* and *tokens* for a message and its council, and let go of
    the message's reservation."""
    m = conn.execute("SELECT reserved_usd, reserved_tokens FROM council_messages WHERE id = ?",
                     (message_id,)).fetchone()
    held_usd, held_tokens = (float(m["reserved_usd"]), int(m["reserved_tokens"])) if m is not None else (0.0, 0)
    flag = 1 if estimated and (usd > 0 or tokens > 0) else 0
    # What is let go never leaves float residue: below USD_EPSILON it is 0.
    conn.execute(
        "UPDATE councils SET reserved_usd = CASE WHEN reserved_usd - :held < :eps THEN 0 "
        "ELSE ROUND(reserved_usd - :held, 12) END, reserved_tokens = MAX(0, reserved_tokens - :held_tokens), "
        "spent_usd = spent_usd + :usd, spent_tokens = spent_tokens + :tokens, estimated = MAX(estimated, :flag), "
        "unpriced = MAX(unpriced, :unpriced) WHERE id = :id",
        {"held": held_usd, "eps": USD_EPSILON, "held_tokens": held_tokens, "usd": float(usd), "tokens": int(tokens),
         "flag": flag, "unpriced": 0 if priced or tokens <= 0 else 1, "id": council_id})
    conn.execute(
        "UPDATE council_messages SET cost_usd = cost_usd + ?, counted_tokens = counted_tokens + ?, "
        "estimated = MAX(estimated, ?), reserved_usd = 0, reserved_tokens = 0, rev = ? WHERE id = ?",
        (float(usd), int(tokens), flag, rev, message_id))


def _cut(conn: sqlite3.Connection, council_id: str, rev: int, *, note: str) -> int:
    writing = conn.execute("SELECT * FROM council_messages WHERE council_id = ? AND state = 'writing'",
                           (council_id,)).fetchall()
    for m in writing:
        usd, tokens = _count_cut(conn, council_id, m)
        _count(conn, council_id, m["id"], usd, tokens, estimated=True, priced=bool(m["cost_known"]), rev=rev)
        conn.execute("UPDATE council_messages SET state = 'cut', note = ?, done_at = ? WHERE id = ?",
                     (note, time.time(), m["id"]))
    return len(writing)


def cut_writing(tenant: str, asker: str, council_id: str, *, note: str = "cut_stop") -> int:
    """Mark the council's writing turns cut (a Stop): what they had written
    is not kept, and each speaks again when the council continues."""
    with _connection() as conn, _immediate(conn):
        if _owned(conn, tenant, asker, council_id) is None:
            return 0
        rev = _bump(conn, council_id)
        return _cut(conn, council_id, rev, note=note)


def claim_driver(tenant: str, asker: str, council_id: str, token: str) -> bool:
    """Take an undriven council (a paused one answering a direct question).
    A driver taking the council asks every waiting question once more
    (:func:`_unwait`)."""
    with _connection() as conn, _immediate(conn):
        if _owned(conn, tenant, asker, council_id) is None:
            return False
        cur = conn.execute("UPDATE councils SET driver = ? WHERE id = ? AND driver = '' "
                           "AND status NOT IN ('done', 'cancelled', 'failed')", (token, council_id))
        if cur.rowcount == 1:
            _unwait(conn, council_id, _bump(conn, council_id))
            return True
        return False


#: A direct question that a driver could not answer is marked
#: ``waiting_<reason>`` (``limit``: no free place; ``cap``,
#: ``daily_limit``: refused before it was sent; ``error``: the safety
#: valve). Every waiting question is asked again, once, when a driver takes
#: the council anew and when the person asks another direct question; one
#: waiting for room (:data:`FOR_ROOM`) also as soon as room may have freed.
WAITING = "waiting_"
#: What a passing lack of room marks a question with: it is asked again by
#: the driver holding the council when a call settles for less than it
#: reserved (:func:`finish_turn`, :func:`cut_message`) and at each new round
#: (:func:`set_round`), not only when a driver takes the council anew.
FOR_ROOM = ("cap",)


def _unwait(conn: sqlite3.Connection, council_id: str, rev: int, reasons: tuple[str, ...] | None = None) -> int:
    """Ask waiting questions again, once (each is marked again if it is
    refused again): every one, or those waiting for one of *reasons*.
    Returns how many."""
    if reasons is None:
        cur = conn.execute("UPDATE council_messages SET note = '', rev = ? WHERE council_id = ? AND kind = 'me' "
                           "AND note LIKE 'waiting\\_%' ESCAPE '\\'", (rev, council_id))
        return cur.rowcount
    marks = ",".join("?" * len(reasons))
    cur = conn.execute(f"UPDATE council_messages SET note = '', rev = ? WHERE council_id = ? "  # nosec B608 - placeholders only
                       f"AND kind = 'me' AND note IN ({marks})", (rev, council_id, *(WAITING + r for r in reasons)))
    return cur.rowcount


def ask_waiting_again(tenant: str, asker: str, council_id: str) -> bool:
    """The person asked another direct question of a council a live driver
    of this process holds: every waiting question is asked again, once, by
    that driver. False when no live driver holds it: the caller starts one,
    and :func:`claim_driver` asks them again."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None:
            return False
        token = str(council["driver"] or "")
        if not token or not _ours(token):
            return False
        _unwait(conn, council_id, _bump(conn, council_id))
        return True


def cap_reason(council_id: str) -> str:
    """Why a call refused for the cap was refused: ``overrun`` when a call
    reported more than it reserved and that ate into the closing's share
    (since the last Continue), else ``cap``."""
    with _connection() as conn:
        row = conn.execute("SELECT overran FROM councils WHERE id = ?", (council_id,)).fetchone()
    return "overrun" if row is not None and int(row["overran"] or 0) else "cap"


def mark_waiting(council_id: str, message_id: str, reason: str) -> bool:
    """Mark a direct question as waiting for *reason* (:data:`WAITING`):
    kept, said on the page, and not started again by this driver."""
    with _connection() as conn, _immediate(conn):
        rev = _bump(conn, council_id)
        cur = conn.execute("UPDATE council_messages SET note = ?, rev = ? WHERE id = ? AND council_id = ? "
                           "AND kind = 'me'", (WAITING + str(reason or "error")[:40], rev, message_id, council_id))
        return cur.rowcount == 1


def release_driver(council_id: str, token: str, *, pause_reason: str = "error",
                   note: str = "cut_stop") -> None:
    """Let go of the council after a fault or a cancellation. A council left
    running pauses, so a person decides what happens next, and a turn left
    writing is cut: nothing is in flight once its driver is gone."""
    with _connection() as conn, _immediate(conn):
        cur = conn.execute(
            "UPDATE councils SET driver = '', "
            "pause_reason = CASE WHEN status IN ('running', 'closing') THEN ? ELSE pause_reason END, "
            "status = CASE WHEN status IN ('running', 'closing') THEN 'paused' ELSE status END "
            "WHERE id = ? AND driver = ?", (pause_reason, council_id, token))
        if cur.rowcount == 1:
            rev = _bump(conn, council_id)
            _cut(conn, council_id, rev, note=note)


def let_go_if_idle(council_id: str, token: str, seen_rev: int, *,
                   release: Callable[[], None] | None = None) -> bool:
    """The driver's own end: let go of a council that is not running (paused
    or ended) and has not changed since the driver's last look
    (*seen_rev*). False when it runs again (a Continue came in) or changed
    (a direct question saved in between): the driver keeps it and looks
    again. True when it let go, or no longer holds it. *release* gives the
    driver's place among the councils back before the letting go is
    committed: a question saved the moment the row reads undriven finds
    that place free, never held by the driver that is ending."""
    with _connection() as conn, _immediate(conn):
        cur = conn.execute("UPDATE councils SET driver = '' WHERE id = ? AND driver = ? AND rev = ? "
                           "AND status NOT IN ('running', 'closing')", (council_id, token, int(seen_rev)))
        if cur.rowcount == 1:
            _bump(conn, council_id)
            if release is not None:
                release()
            return True
        row = conn.execute("SELECT driver FROM councils WHERE id = ?", (council_id,)).fetchone()
        return row is None or str(row["driver"] or "") != token


def cut_message(council_id: str, message_id: str, *, note: str) -> None:
    """Cut one writing turn whose call counts nothing more: refused before
    it was sent (the person's daily limit), or whose failed attempt is
    counted already and whose next one found no room (``cut_no_room``). It
    is asked again when the council continues. What it held is let go, and
    a question waiting for room is asked again."""
    with _connection() as conn, _immediate(conn):
        m = conn.execute("SELECT * FROM council_messages WHERE id = ? AND council_id = ? AND state = 'writing'",
                         (message_id, council_id)).fetchone()
        if m is None:
            return
        rev = _bump(conn, council_id)
        _count(conn, council_id, message_id, 0.0, 0, estimated=False, priced=bool(m["cost_known"]), rev=rev)
        conn.execute("UPDATE council_messages SET state = 'cut', note = ?, done_at = ? WHERE id = ?",
                     (note, time.time(), message_id))
        if float(m["reserved_usd"]) >= USD_EPSILON or int(m["reserved_tokens"]) > 0:
            _unwait(conn, council_id, rev, FOR_ROOM)


def resume(tenant: str, asker: str, council_id: str, token: str, *, own: str = "",
           cap_usd: float | None = None, cap_tokens: int | None = None, cap_unlimited: bool | None = None,
           closing: bool = False, stops: int | None = None) -> bool:
    """Continue a paused council: one compare-and-set on its status, so two
    tabs pressing Continue together start one driver. With *own*, the token
    of a driver of this process holding it now (a direct answer), only while
    that driver still holds it: one that has let go leaves the council to a
    new driver (without *own*), never to a token nobody holds. *closing*
    turns it to its closing. With *stops*, only when no Stop came in since
    the Continue read it (:func:`note_stop`). The cap it runs under (a new
    one, or its own) must hold what is counted, what is held for calls in
    flight and what is still kept back for the closing; a share an overrun
    ate is never promised again (and, made whole, no refusal says overrun
    any more: :func:`cap_reason`). Every waiting question is asked again."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None:
            return False
        cur = conn.execute(
            "UPDATE councils SET status = CASE WHEN closing = 1 OR :closing THEN 'closing' ELSE 'running' END, "
            "closing = CASE WHEN :closing THEN 1 ELSE closing END, pause_reason = '', driver = :token, overran = 0, "
            "cap_unlimited = COALESCE(:cap_unlimited, cap_unlimited), "
            "cap_usd = COALESCE(:cap_usd, cap_usd), cap_tokens = COALESCE(:cap_tokens, cap_tokens) "
            "WHERE id = :id AND status = 'paused' AND driver = :held AND (:stops IS NULL OR stops = :stops) "
            "AND (COALESCE(:cap_unlimited, cap_unlimited) = 1 OR ("
            f"COALESCE(:cap_usd, cap_usd) >= spent_usd + reserved_usd + {SHARE_LEFT_USD} - :eps "  # nosec B608 - fixed numbers
            f"AND COALESCE(:cap_tokens, cap_tokens) >= spent_tokens + reserved_tokens + {SHARE_LEFT_TOKENS}))",
            {"closing": 1 if closing else 0, "token": token, "held": own or "",
             "cap_usd": cap_usd, "cap_tokens": cap_tokens, "cap_unlimited": cap_unlimited, "id": council_id,
             "stops": None if stops is None else int(stops), "eps": USD_EPSILON})
        if cur.rowcount != 1:
            return False
        _unwait(conn, council_id, _bump(conn, council_id))
        return True


def note_stop(tenant: str, asker: str, council_id: str) -> bool:
    """The person pressed Stop: counted, so a Continue being admitted across
    it is refused (:func:`resume`'s *stops*)."""
    with _connection() as conn, _immediate(conn):
        cur = conn.execute("UPDATE councils SET stops = stops + 1 WHERE id = ? AND tenant_id = ? AND asker = ?",
                           (council_id, tenant, asker))
        if cur.rowcount != 1:
            return False
        _bump(conn, council_id)
        return True


def pause(council_id: str, reason: str, *, token: str | None = None, also_closing: bool = False) -> bool:
    """Pause a running council (the cap, too few seats, the daily limit).
    With *token*, only while that driver holds it. A closing pauses only
    with *also_closing*: the person's Stop, and the closing's own call
    refused (its share eaten by an overrun, or the daily limit); a refusal
    of any other call never pauses a closing paid for from the start."""
    with _connection() as conn, _immediate(conn):
        statuses = "('running', 'closing')" if also_closing else "('running')"
        sql = (f"UPDATE councils SET status = 'paused', pause_reason = ? "  # nosec B608 - fixed text
               f"WHERE id = ? AND status IN {statuses}")
        args: tuple[Any, ...] = (reason, council_id)
        if token is not None:
            sql += " AND driver = ?"
            args += (token,)
        if conn.execute(sql, args).rowcount != 1:
            return False
        _bump(conn, council_id)
        return True


def set_closing(council_id: str, token: str) -> bool:
    """Turn a running council to its closing (the driver's own step)."""
    with _connection() as conn, _immediate(conn):
        cur = conn.execute("UPDATE councils SET status = 'closing', closing = 1 "
                           "WHERE id = ? AND status = 'running' AND driver = ?", (council_id, token))
        if cur.rowcount != 1:
            return False
        _bump(conn, council_id)
        return True


def ask_to_close(tenant: str, asker: str, council_id: str) -> str:
    """The person's Close on a running council: it closes after the turn
    now being written. Returns the council's status after it."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None:
            return ""
        if council["status"] == "running":
            conn.execute("UPDATE councils SET status = 'closing', closing = 1 WHERE id = ?", (council_id,))
            _bump(conn, council_id)
            return "closing"
        return str(council["status"])


def set_round(council_id: str, token: str, round_no: int) -> bool:
    """Move the council to *round_no*, from the round before it. A
    question waiting for room is asked again (:data:`FOR_ROOM`)."""
    with _connection() as conn, _immediate(conn):
        cur = conn.execute("UPDATE councils SET round = ? WHERE id = ? AND round = ? AND driver = ?",
                           (int(round_no), council_id, int(round_no) - 1, token))
        if cur.rowcount != 1:
            return False
        _unwait(conn, council_id, _bump(conn, council_id), FOR_ROOM)
        return True


def finish_council(council_id: str, status: str, reason: str, *, token: str | None = None,
                   tenant: str | None = None, asker: str | None = None) -> bool:
    """End the council: ``done`` (closed), ``cancelled`` (ended without its
    closing) or ``failed``. Its driver is let go."""
    if status not in ("done", "cancelled", "failed"):
        raise ValueError(f"not an end: {status!r}")
    with _connection() as conn, _immediate(conn):
        sql = ("UPDATE councils SET status = ?, stop_reason = ?, pause_reason = '', driver = '', "
               "ended_at = ? WHERE id = ? AND status NOT IN ('done', 'cancelled', 'failed')")
        args: tuple[Any, ...] = (status, reason, time.time(), council_id)
        if token is not None:
            sql += " AND driver = ?"
            args += (token,)
        if tenant is not None:
            sql += " AND tenant_id = ? AND asker = ?"
            args += (tenant, asker or "")
        if conn.execute(sql, args).rowcount != 1:
            return False
        rev = _bump(conn, council_id)
        _cut(conn, council_id, rev, note="cut_stop")
        return True


def begin_turn(council_id: str, token: str, *, kind: str, round_no: int, seat: str, provider: str,
               model: str, reserve_usd: float, reserve_tokens: int, closing: bool = False,
               addressed_to: str = "", priced: bool = True) -> dict[str, Any] | None:
    """Reserve this call's worst case and write its message as ``writing``.

    None when the reservation would pass the cap (:data:`_CAP_GUARD`):
    nothing is written and nothing is sent. :class:`NotDriver` when *token*
    no longer holds the council; :class:`NotNow` when the council is not in
    a state this kind of call is sent in (:data:`_SENT_IN`)."""
    now = time.time()
    statuses = _SENT_IN.get(kind)
    if statuses is None:
        raise ValueError(f"not a kind of call: {kind!r}")
    with _connection() as conn, _immediate(conn):
        held = conn.execute("SELECT driver, status FROM councils WHERE id = ?", (council_id,)).fetchone()
        if held is None or str(held["driver"] or "") != token:
            raise NotDriver(council_id)
        if str(held["status"]) not in statuses:
            raise NotNow(council_id)
        cur = conn.execute(
            "UPDATE councils SET reserved_usd = reserved_usd + :usd, "
            "reserved_tokens = reserved_tokens + :tokens "
            f"WHERE id = :id AND driver = :token AND {_CAP_GUARD}",  # nosec B608 - fixed guard text
            {"usd": float(reserve_usd), "tokens": int(reserve_tokens), "closing": 1 if closing else 0,
             "id": council_id, "token": token})
        if cur.rowcount != 1:
            return None
        rev = _bump(conn, council_id)
        seq = _next_seq(conn, council_id)
        row = conn.execute("SELECT tenant_id, asker FROM councils WHERE id = ?", (council_id,)).fetchone()
        message_id = "m" + uuid.uuid4().hex[:16]
        conn.execute(
            "INSERT INTO council_messages (id, council_id, tenant_id, asker, seq, round, kind, seat, "
            "addressed_to, state, provider, model_asked, read_up_to, reserved_usd, reserved_tokens, "
            "cost_known, created_at, rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'writing', ?, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, council_id, row["tenant_id"], row["asker"], seq, int(round_no), kind, seat,
             addressed_to, provider, model, seq - 1, float(reserve_usd), int(reserve_tokens),
             1 if priced else 0, now, rev))
        return {"id": message_id, "seq": seq, "read_up_to": seq - 1, "rev": rev}


def finish_turn(council_id: str, message_id: str, *, state: str, text: str = "", gist: str = "",
                thinking: str = "", note: str = "", error: str = "", kind: str | None = None,
                model_answered: str = "", tokens_in: int | None = None, tokens_out: int | None = None,
                cost_usd: float | None = None, sent: bool = True, items: list[dict[str, Any]] | None = None,
                seat_outcome: str = "ok", out_after: int = 2) -> bool:
    """Settle a turn: count what it cost, write its words and its positions,
    and count the seat's misses.

    What it counts, by the store's one rule: nothing for a call that was
    not sent (*sent* False: refused before it left); what the provider
    reported (*tokens_in*, *tokens_out* and *cost_usd*), past the
    reservation too, when it reported usage; else the reservation, marked an
    estimate. *cost_usd* None with usage reported is a model with no known
    price: counted by its tokens, and the total reads "at least". *items*
    are the parsed positions (``council.points.parse_positions``); the seat
    on each is the message's own, never one the text names. *seat_outcome*
    is ``ok`` (misses back to 0), ``miss`` (one more; *out_after* in a row
    and the seat is out) or ``out:<reason>``.

    When the provider reported more than this call reserved and that
    leaves less than what is still kept back for the closing, the council
    is marked as overrun (:func:`cap_reason`) and a running or paused one
    pauses for that (``overrun``), whatever paused it before: Continue and
    Close with final views then ask for a raise. A closing is never paused
    here: its own calls are refused if their share is gone. A call counted
    for less than it reserved frees room: a question waiting for room is
    asked again (:data:`FOR_ROOM`). Returns False when the message is no
    longer writing (a Stop cut it): nothing is written."""
    if state not in ("done", "failed", "refused"):
        raise ValueError(f"not a settled state: {state!r}")
    with _connection() as conn, _immediate(conn):
        msg = conn.execute("SELECT * FROM council_messages WHERE id = ? AND council_id = ?",
                           (message_id, council_id)).fetchone()
        if msg is None or msg["state"] != "writing":
            return False
        rev = _bump(conn, council_id)
        priced = bool(msg["cost_known"])
        reported = tokens_in is not None and tokens_out is not None
        held_usd, held_tokens = float(msg["reserved_usd"]), int(msg["reserved_tokens"])
        if not sent:
            usd, tokens, estimated = 0.0, 0, False
        elif reported:
            usd, tokens, estimated = float(cost_usd or 0.0), int(tokens_in) + int(tokens_out), False
            if priced and cost_usd is None:
                usd, estimated = held_usd, True
        else:
            usd, tokens, estimated = held_usd, held_tokens, True
        over = usd > held_usd + USD_EPSILON or tokens > held_tokens
        freed = usd < held_usd - USD_EPSILON or tokens < held_tokens
        _count(conn, council_id, message_id, usd, tokens, estimated=estimated, priced=priced, rev=rev)
        conn.execute(
            "UPDATE council_messages SET state = ?, kind = COALESCE(?, kind), text = ?, gist = ?, "
            "thinking = ?, note = ?, error = ?, model_answered = ?, tokens_in = ?, tokens_out = ?, "
            "done_at = ? WHERE id = ?",
            (state, kind, text, gist, thinking, note, error[:500], model_answered, int(tokens_in or 0),
             int(tokens_out or 0), time.time(), message_id))
        seat = str(msg["seat"])
        if items:
            _apply_positions(conn, council_id, msg, items, rev)
        if seat:
            _seat_outcome(conn, council_id, seat, seat_outcome, out_after, rev)
        if over and not _closing_share_whole(conn, council_id):
            conn.execute("UPDATE councils SET overran = 1 WHERE id = ?", (council_id,))
            conn.execute("UPDATE councils SET status = 'paused', pause_reason = 'overrun' "
                         "WHERE id = ? AND status IN ('running', 'paused')", (council_id,))
        elif freed:
            _unwait(conn, council_id, rev, FOR_ROOM)
        return True


def _closing_share_whole(conn: sqlite3.Connection, council_id: str) -> bool:
    """Whether what is left of the cap still pays for what is kept back for
    the closing: a provider charging past a call's worst case can eat into
    it."""
    row = conn.execute(
        f"SELECT cap_unlimited, cap_usd - spent_usd - reserved_usd >= {SHARE_LEFT_USD} - ? AS usd_ok, "  # nosec B608 - fixed text
        f"cap_tokens - spent_tokens - reserved_tokens >= {SHARE_LEFT_TOKENS} AS tokens_ok "
        "FROM councils WHERE id = ?", (USD_EPSILON, council_id)).fetchone()
    return row is None or row["cap_unlimited"] == 1 or (bool(row["usd_ok"]) and bool(row["tokens_ok"]))


def next_attempt(council_id: str, message_id: str, token: str, *, reserve_usd: float, reserve_tokens: int,
                 sent: bool, closing: bool = False) -> str:
    """Ask a turn's call once more after a failed attempt: the failed
    attempt counts its reservation (an estimate) when it can have been
    *sent*, and the next attempt reserves its own worst case under the cap.
    ``ok`` when it is reserved; else nothing more is reserved and the
    reason is returned: ``cap`` (no room), ``not_now`` (the council paused
    or turned to its closing since: a new send is a new call) or ``gone``
    (the turn is no longer being written)."""
    with _connection() as conn, _immediate(conn):
        msg = conn.execute("SELECT * FROM council_messages WHERE id = ? AND council_id = ? AND state = 'writing'",
                           (message_id, council_id)).fetchone()
        if msg is None:
            return "gone"
        rev = _bump(conn, council_id)
        usd, tokens = _count_cut(conn, council_id, msg) if sent else (0.0, 0)
        _count(conn, council_id, message_id, usd, tokens, estimated=sent, priced=bool(msg["cost_known"]), rev=rev)
        held = conn.execute("SELECT status FROM councils WHERE id = ? AND driver = ?", (council_id, token)).fetchone()
        if held is None or str(held["status"]) not in _SENT_IN.get(str(msg["kind"]), ()):
            return "not_now"
        cur = conn.execute(
            "UPDATE councils SET reserved_usd = reserved_usd + :usd, reserved_tokens = reserved_tokens + :tokens "
            f"WHERE id = :id AND driver = :token AND {_CAP_GUARD}",  # nosec B608 - fixed guard text
            {"usd": float(reserve_usd), "tokens": int(reserve_tokens), "closing": 1 if closing else 0,
             "id": council_id, "token": token})
        if cur.rowcount != 1:
            return "cap"
        conn.execute("UPDATE council_messages SET reserved_usd = ?, reserved_tokens = ? WHERE id = ?",
                     (float(reserve_usd), int(reserve_tokens), message_id))
        return "ok"


def _seat_outcome(conn: sqlite3.Connection, council_id: str, seat: str, outcome: str,
                  out_after: int, rev: int) -> None:
    if outcome == "ok":
        conn.execute("UPDATE council_seats SET misses = 0, rev = ? WHERE council_id = ? AND letter = ? "
                     "AND misses != 0", (rev, council_id, seat))
    elif outcome == "miss":
        conn.execute("UPDATE council_seats SET misses = misses + 1, rev = ? WHERE council_id = ? "
                     "AND letter = ?", (rev, council_id, seat))
        conn.execute("UPDATE council_seats SET status = 'out', out_reason = 'missed' WHERE council_id = ? "
                     "AND letter = ? AND misses >= ? AND status != 'out'", (council_id, seat, int(out_after)))
    elif outcome.startswith("out:"):
        conn.execute("UPDATE council_seats SET status = 'out', out_reason = ?, rev = ? "
                     "WHERE council_id = ? AND letter = ?", (outcome[4:][:40], rev, council_id, seat))


#: The most points a council holds, and a point's name and words.
MAX_POINTS = 40
NAME_CHARS = 32
STATEMENT_CHARS = 300
WHY_CHARS = 300


def _apply_positions(conn: sqlite3.Connection, council_id: str, msg: _Row,
                     items: list[dict[str, Any]], rev: int) -> None:
    """Write a message's positions. The seat is the message's own; a point
    is named only by its number, and a rewording is a new version that
    nobody has agreed to yet."""
    seat, round_no, now = str(msg["seat"]), int(msg["round"]), time.time()
    base = (council_id, msg["tenant_id"], msg["asker"])

    def current(number: int) -> int | None:
        row = conn.execute("SELECT MAX(version) AS v FROM council_points WHERE council_id = ? AND number = ?",
                           (council_id, number)).fetchone()
        return int(row["v"]) if row is not None and row["v"] is not None else None

    def position(number: int, version: int, stance: str, why: str) -> None:
        last = conn.execute("SELECT stance FROM council_positions WHERE council_id = ? AND point = ? "
                            "AND version = ? AND seat = ? ORDER BY id DESC LIMIT 1",
                            (council_id, number, version, seat)).fetchone()
        changed = last is not None and str(last["stance"]) != stance
        conn.execute(
            "INSERT INTO council_positions (council_id, tenant_id, asker, point, version, seat, message_id, "
            "round, kind, stance, why, changed_because, created_at, rev) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)",
            (*base, number, version, seat, msg["id"], round_no, stance, why[:WHY_CHARS],
             (why[:WHY_CHARS] if changed else ""), now, rev))

    for item in items:
        stance, why = str(item.get("stance") or ""), str(item.get("why") or "")
        if stance not in ("agree", "disagree", "unsure"):
            continue
        if item.get("new"):
            count = conn.execute("SELECT COUNT(DISTINCT number) AS n FROM council_points WHERE council_id = ?",
                                 (council_id,)).fetchone()
            if int(count["n"]) >= MAX_POINTS:
                continue
            number = int(conn.execute("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM council_points "
                                      "WHERE council_id = ?", (council_id,)).fetchone()["n"])
            conn.execute(
                "INSERT INTO council_points (council_id, number, version, tenant_id, asker, name, statement, "
                "opened_by, message_id, round, rev) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (council_id, number, msg["tenant_id"], msg["asker"], str(item.get("name") or "")[:NAME_CHARS],
                 str(item.get("statement") or "")[:STATEMENT_CHARS], seat, msg["id"], round_no, rev))
            position(number, 1, stance, why)
            continue
        number = int(item.get("point") or 0)
        version = current(number)
        if version is None:
            continue
        if item.get("reword"):
            old = conn.execute("SELECT name FROM council_points WHERE council_id = ? AND number = ? "
                               "AND version = ?", (council_id, number, version)).fetchone()
            version += 1
            conn.execute(
                "INSERT INTO council_points (council_id, number, version, tenant_id, asker, name, statement, "
                "opened_by, message_id, round, rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (council_id, number, version, msg["tenant_id"], msg["asker"], old["name"],
                 str(item["reword"])[:STATEMENT_CHARS], seat, msg["id"], round_no, rev))
        position(number, version, stance, why)


def add_me_message(tenant: str, asker: str, council_id: str, *, text: str, to: str,
                   author: str) -> dict[str, Any] | None:
    """Save the person's words at once: to everyone (``all``), or to one seat
    (a direct question, answered outside the round). None for a council that
    is not theirs or has ended."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None or council["status"] in ("done", "cancelled", "failed"):
            return None
        rev = _bump(conn, council_id)
        seq = _next_seq(conn, council_id)
        message_id = "m" + uuid.uuid4().hex[:16]
        conn.execute(
            "INSERT INTO council_messages (id, council_id, tenant_id, asker, seq, round, kind, author, "
            "addressed_to, text, state, created_at, done_at, rev) "
            "VALUES (?, ?, ?, ?, ?, ?, 'me', ?, ?, ?, 'done', ?, ?, ?)",
            (message_id, council_id, tenant, asker, seq, int(council["round"]), author, to, text,
             time.time(), time.time(), rev))
        return {"id": message_id, "seq": seq, "rev": rev}


def set_seat(tenant: str, asker: str, council_id: str, letter: str, *, resting: bool) -> bool:
    """Rest a seat, or bring it back. A seat that is out stays out."""
    with _connection() as conn, _immediate(conn):
        council = _owned(conn, tenant, asker, council_id)
        if council is None or council["status"] in ("done", "cancelled", "failed"):
            return False
        want, was = ("resting", "active") if resting else ("active", "resting")
        cur = conn.execute("UPDATE council_seats SET status = ? WHERE council_id = ? AND letter = ? "
                           "AND status = ?", (want, council_id, letter, was))
        if cur.rowcount != 1:
            return False
        rev = _bump(conn, council_id)
        conn.execute("UPDATE council_seats SET rev = ? WHERE council_id = ? AND letter = ?",
                     (rev, council_id, letter))
        return True


def delete_council(tenant: str, asker: str, council_id: str) -> bool:
    """Delete the council and every row of it, in every table."""
    with _connection() as conn, _immediate(conn):
        if _owned(conn, tenant, asker, council_id) is None:
            return False
        _ring(council_id)
        for table in TABLES:
            column = "id" if table == "councils" else "council_id"
            conn.execute(f"DELETE FROM {table} WHERE {column} = ? AND tenant_id = ? AND asker = ?",  # nosec B608 - fixed names
                         (council_id, tenant, asker))
        return True


def runs_for_supervision(now: float, window_s: float) -> list[dict[str, Any]]:
    """The councils the run supervisor lists: those not ended, and those that
    ended within *window_s*. Read only: a supervisor pass never writes."""
    import os

    from kazma_core.db.sqlite_session import connect_read_only

    path = _db_path()
    if not os.path.exists(path):
        return []
    alive = _alive_now()
    conn = connect_read_only(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, tenant_id, asker, title, status, pause_reason, stop_reason, round, driver, "
            "created_at, progress_at, ended_at FROM councils WHERE status IN ('running', 'closing', 'paused') "
            "OR (ended_at > 0 AND ended_at >= ?) ORDER BY created_at DESC LIMIT 100",
            (now - window_s,)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise
    finally:
        conn.close()
    out = []
    for r in rows:
        row = dict(r)
        token = str(row.get("driver") or "")
        row["orphaned"] = _dead(token, alive)
        out.append(row)
    return out
