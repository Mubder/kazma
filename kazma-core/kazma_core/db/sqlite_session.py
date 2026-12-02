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


def connect_read_only(path: Path | str, *, live: bool = False, timeout: float = 5.0,
                      check_same_thread: bool = True) -> sqlite3.Connection:
    """Open *path* for reading. The database file itself never changes.

    A ``-wal`` file that is already there is read with ``mode=ro``, so rows
    committed into that log are visible. ``mode=ro`` with no ``-wal`` would
    create ``-wal`` and ``-shm``, so that case stays ``immutable=1``.

    The read can still leave a sidecar. A crashed writer leaves ``-wal`` and
    no ``-shm``: this open creates ``-shm`` and leaves it. If ``-wal``
    disappears between the check and the open, ``mode=ro`` creates both
    ``-wal`` and ``-shm`` and leaves them. Neither case changes the database
    file. There is no schema step, and the connection cannot insert, create
    a table or checkpoint. On a read-only folder the crashed-writer case
    fails to open; the caller reports that as not readable. The caller
    closes the connection.

    *live* is for a store Kazma writes while it reads, where the read decides
    what is sent next (the GitHub follow receipts): always ``mode=ro``. A
    writer that opens after the ``-wal`` check commits into a log that
    ``immutable=1`` never reads, so that open could miss a committed row.
    ``mode=ro`` sees it, and creates ``-wal`` and ``-shm`` when they are
    missing; the store's own writer removes them when it closes last.

    ``immutable=1`` goes with ``mode=ro``: alone it opened read-write and
    created an empty database where none was (the 947b806b0 review moved
    every ``mode=ro`` read of the packages here, and a missing file must
    stay missing). *timeout* and *check_same_thread* are sqlite3's own.
    The one gate: ``tests/test_read_only_opens.py``.

    A ``-journal`` beside the file (a rollback-mode writer mid-transaction,
    or one that crashed) is treated like ``-wal``: ``immutable=1`` would
    ignore it and read a half-written file. An immutable open is checked
    with one read of the schema; when that raises ``DatabaseError`` (a writer
    that opened after the check and changed the file), it is opened once
    more with plain ``mode=ro`` (the ea9bc5f1b review).
    """
    resolved = Path(path).resolve()
    uri = resolved.as_uri()
    busy = any(resolved.with_name(resolved.name + suffix).is_file() for suffix in ("-wal", "-journal"))
    if live or busy:
        return sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=timeout, check_same_thread=check_same_thread)
    conn = sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True, timeout=timeout,
                           check_same_thread=check_same_thread)
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.DatabaseError:
        conn.close()
        return sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=timeout, check_same_thread=check_same_thread)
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
        await conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            await conn.commit()
            committed = True
        finally:
            if not committed:
                await conn.rollback()
