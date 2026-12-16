"""Short-lived SQLite connections that commit AND close.

``with sqlite3.connect(path) as conn:`` commits (or rolls back) on exit but
does NOT close the connection, and a ``Connection`` sits in a reference cycle
with its statement cache, so the file stays open until a garbage-collection
pass. On Windows an open file cannot be renamed or deleted: every
``kazma migrate import`` died at its first file swap for exactly this reason
(2026-09-25), and the stores below held one handle per call until the GC
came round.

Stores keep their ``with self._connect() as conn:`` call sites and have
``_connect`` return :func:`committed_and_closed`. ``tests/test_store_registry.py``
fails when a function returns a raw connection that a ``with`` block uses.

A connection a store keeps open is in autocommit mode, or every write on it
runs inside ``with conn:`` (``tests/test_sqlite_kept_connections.py``). On an
autocommit ``aiosqlite`` connection, :func:`write_transaction` groups the
writes that must land together.
"""

from __future__ import annotations

import asyncio
import sqlite3
import weakref
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import aiosqlite

__all__ = ["NotReadableError", "committed_and_closed", "connect_read_only", "write_transaction"]

#: One lock per connection: two groups on one connection wait for each other
#: instead of the second failing with "cannot start a transaction within a
#: transaction". Weak keys: a closed store's entry goes with its connection.
_GROUP_LOCKS: weakref.WeakKeyDictionary[object, asyncio.Lock] = weakref.WeakKeyDictionary()


class NotReadableError(Exception):
    """A store is on disk but cannot be read without changing it.

    Not a :class:`sqlite3.Error`: a reader that treats database errors as
    "nothing stored" must still be able to say the file is not readable.
    """


def connect_read_only(path: Path | str, *, snapshot: bool = False, timeout: float = 5.0,
                      check_same_thread: bool = True,
                      isolation_level: str | None = "") -> sqlite3.Connection:
    """Open *path* for reading. The database file itself never changes, and
    a missing file stays missing.

    By default the read is ``mode=ro``: it takes SQLite's locks and reads a
    writer's log, so a writer that opens, commits and checkpoints while the
    read runs never tears it. Kazma's stores are written through per-call
    connections, so a store with no ``-wal`` at the moment of the open may
    have one a millisecond later (the 7845d0254 review: ``immutable=1``
    chosen by "no -wal now" tore reads of the operations file, the approval
    registry and the effect journal). The cost: on a WAL database that no
    connection holds open, the read leaves ``-wal`` and ``-shm`` beside it
    until the next writer closes last.

    *snapshot* is for a copy no one writes: a restore drill's scratch copy,
    a backup file, a fresh restore before Kazma starts on it. It is read
    ``mode=ro&immutable=1``, which takes no lock and leaves nothing beside
    the file (``immutable=1`` alone opened read-write and created a missing
    database). A ``-wal`` or ``-journal`` beside the copy is read with plain
    ``mode=ro`` (immutable would ignore it), and an immutable open whose
    first read raises ``DatabaseError`` is opened once more plain. Every
    ``snapshot=True`` caller is declared with its reason in
    ``tests/test_read_only_opens.py``, the one gate.

    *timeout*, *check_same_thread* and *isolation_level* are sqlite3's own
    (``""``, sqlite3's default, unless given). The caller closes the
    connection.
    """
    resolved = Path(path).resolve()
    uri = resolved.as_uri()

    def _open(query: str) -> sqlite3.Connection:
        return sqlite3.connect(f"{uri}?{query}", uri=True, timeout=timeout,
                               check_same_thread=check_same_thread, isolation_level=isolation_level)

    busy = any(resolved.with_name(resolved.name + suffix).is_file() for suffix in ("-wal", "-journal"))
    if not snapshot or busy:
        return _open("mode=ro")
    conn = _open("mode=ro&immutable=1")
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.DatabaseError:
        conn.close()
        return _open("mode=ro")
    return conn


@contextmanager
def committed_and_closed(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Yield *conn*; commit on success, roll back on error, close either way."""
    try:
        with conn:
            yield conn
    finally:
        conn.close()


@asynccontextmanager
async def write_transaction(conn: aiosqlite.Connection) -> AsyncIterator[aiosqlite.Connection]:
    """One write transaction on an autocommit ``aiosqlite`` connection.

    ``BEGIN IMMEDIATE`` takes the write lock up front (so the block never
    fails half way to get it), and the block ends in ``COMMIT``, or in
    ``ROLLBACK`` when it raises or is cancelled: the lock is never left held
    and a half-done group of writes never lands. Groups on one connection
    run one at a time.
    """
    async with _GROUP_LOCKS.setdefault(conn, asyncio.Lock()):
        committed = False
        already_open = conn.in_transaction
        try:
            await conn.execute("BEGIN IMMEDIATE")
        except asyncio.CancelledError:
            # Cancelling the wait does not cancel aiosqlite's queued BEGIN.
            # Queue rollback behind it before another group takes this lock.
            if not already_open:
                await conn.rollback()
            raise
        try:
            yield conn
            await conn.commit()
            committed = True
        finally:
            if not committed:
                await conn.rollback()
