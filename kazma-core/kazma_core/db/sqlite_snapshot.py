"""The one way to copy a live SQLite database: a single-step online backup.

SQLite's Online Backup API restarts a batched copy (``pages=N``) every time
another connection writes the source, so under continuous writes it never
finishes -- the universal backup lost two thirds of its data that way on
2026-09-13, and the native memory backup (the declared restore source) did
the same until 2026-10-13 (Memory audit M19: 778 restarts in two seconds).
One step takes a single read transaction with no restart window; in WAL mode
readers do not block writers, so the cost is a longer-held read lock.

``tests/test_sqlite_snapshot.py`` holds every copier to this helper.
"""

from __future__ import annotations

import errno
import os
import sqlite3
from contextlib import closing
from pathlib import Path

__all__ = ["snapshot_copy", "snapshot_into", "snapshot_to_new_file"]


def _open_source(src: str | Path, timeout_s: float, read_only: bool) -> sqlite3.Connection:
    """The source connection of a copy. A source that is a link leading
    nowhere (its disk is away) is refused: SQLite made a new, empty database
    where it leads, and the copy of that was a success."""
    if Path(src).is_symlink() and not Path(src).exists():
        raise FileNotFoundError(errno.ENOENT, "the link leads nowhere", str(src))
    if read_only:
        return sqlite3.connect(Path(src).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout_s)
    return sqlite3.connect(str(src), timeout=timeout_s)


def snapshot_copy(
    src: str | Path, dest: str | Path, *, timeout_s: float = 30.0, read_only: bool = False,
) -> None:
    """Copy the database *src* into *dest* in one step; raises on failure.

    *read_only* opens the source with ``mode=ro`` (a store this process must
    not write). ``closing()``, never a bare ``with sqlite3.connect()``: that
    commits and does not close, and on Windows an open file cannot be renamed
    or removed. The source is opened first, so a refused source leaves no
    *dest* file behind.
    """
    with closing(_open_source(src, timeout_s, read_only)) as s, \
            closing(sqlite3.connect(str(dest), timeout=timeout_s)) as d:
        s.backup(d)  # pages=-1: the whole database, one read transaction
        d.commit()


def snapshot_to_new_file(
    src: str | Path, dest: str | Path, *, timeout_s: float = 30.0, read_only: bool = False,
) -> None:
    """Copy *src* into a new file *dest* that appears only when whole: the
    copy is written to ``<dest>.tmp`` beside it and renamed into place, so a
    reader of backups (``memory.rehydrate``, a restore) never meets one
    mid-write (the 294a3cf02 review). A failed copy leaves no ``.tmp``.
    For a new backup file only: a database something holds open is copied
    over with :func:`snapshot_copy`."""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".tmp")
    whole = False
    try:
        snapshot_copy(src, tmp, timeout_s=timeout_s, read_only=read_only)
        os.replace(tmp, dest)
        whole = True
    finally:
        if not whole:  # the failure itself goes on to the caller
            tmp.unlink(missing_ok=True)


def snapshot_into(
    src: str | Path, dest: sqlite3.Connection, *, timeout_s: float = 30.0, read_only: bool = True,
) -> None:
    """Copy the database *src* into the open connection *dest* in one step.

    The same single-step backup as :func:`snapshot_copy`, for a caller that
    holds its destination open (a private in-memory database, as the memory
    benchmark seeds each question's). *read_only* defaults to True: such a
    caller only reads *src*. Raises on failure; *dest* stays open.
    """
    with closing(_open_source(src, timeout_s, read_only)) as s:
        s.backup(dest)  # pages=-1: the whole database, one read transaction
