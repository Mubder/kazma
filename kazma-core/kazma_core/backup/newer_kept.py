"""Stores an older copy never takes back (2026-12).

A universal restore lays a backup's stores out as an install, and a migration
import swaps a bundle's stores over the ones in place. Both put an OLDER copy
of every store in place, which is what a restore is for -- except for a store
whose whole purpose is to outlive older copies. The forget journal is one:
it is replayed over a restored older memory database so that a restore does
not undo the forgets made since (AGENTS.md §15 I). Brought back as the
backup had it, it lost those forgets too, and the memory restored with it
held the forgotten turns whole, with nothing said.

``store_registry.Store.newer_kept`` names those stores, and every path that
puts an older copy of the stores in place asks :func:`keep_newer` for each
before the copy is used: what the copy in place holds beyond the older one
is kept in it. ``tests/test_forget_journal_outlives_restores.py`` holds
both registers to each other and every such path to this call.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["KEEPERS", "KEEP_ERRORS", "DamagedCopy", "damaged_advice", "keep_newer"]

#: What keeping can raise: a copy that cannot be read or written, a row of an
#: unexpected shape. The callers catch these, say so and install nothing.
KEEP_ERRORS: tuple[type[Exception], ...] = (sqlite3.Error, OSError, ValueError, TypeError)


def _forget_journal(installed: Path, current: Path) -> int:
    from kazma_core.memory.forget_journal import keep_later_forgets

    return keep_later_forgets(installed, current)


def _x_protections(installed: Path, current: Path) -> int:
    from kazma_core.x_api.reply_store import keep_reply_protections

    return keep_reply_protections(installed, current)


#: How each store of ``store_registry.newer_kept_stores()`` keeps what the
#: copy in place holds beyond an older one: ``(older copy being put in place,
#: the copy in place now) -> how many entries were kept``.
KEEPERS: dict[str, Callable[[Path, Path], int]] = {
    "memory_forget_journal.db": _forget_journal,
    "x_replies.db": _x_protections,
}


#: What to do about a damaged copy, and what that loses: the user decides.
_DAMAGED = {
    "memory_forget_journal.db": "settings.migrate.damaged_forgets",
    "x_replies.db": "settings.migrate.damaged_opt_outs",
}


class DamagedCopy(ValueError):
    """The copy in place cannot be read, so nothing says what it holds beyond
    the older one. Its text names the file, the way on and what that loses."""


def _is_damaged(path: Path) -> bool:
    """Whether the file itself is broken, not locked, missing or out of reach."""
    from contextlib import closing

    from kazma_core.db.sqlite_session import connect_read_only

    try:
        with closing(connect_read_only(path)) as conn:
            return conn.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        return True


def damaged_advice(name: str, path: Path | str, *, known: bool = False) -> str:
    """What to do about a damaged copy of the store *name* at *path*; "" when
    the file is not damaged (and not *known* to be) and the failure is another one."""
    from kazma_core.language_lock import operator_message

    if not known and not _is_damaged(Path(path)):
        return ""
    return operator_message(_DAMAGED.get(name, "settings.migrate.damaged"), path=path)


def keep_newer(name: str, installed: Path | str, current: Path | str) -> int:
    """Keep in *installed* -- an older copy of the store *name* a restore or
    an import is putting in place -- what *current*, the copy in place now,
    holds beyond it. How many entries were kept (0: none, or no current
    copy). *current* is only read; the same file twice keeps nothing.

    Raises when the store cannot be kept so: the caller installs nothing
    rather than an older copy that undoes what the user decided.
    :class:`DamagedCopy` when that is because *current* is damaged."""
    installed, current = Path(installed), Path(current)
    if not current.is_file():
        return 0
    try:
        if installed.resolve() == current.resolve():
            return 0
    except OSError:
        pass
    try:
        return KEEPERS[name](installed, current)
    except KEEP_ERRORS as exc:
        # A keeper's ValueError: *current* holds a row Kazma never writes.
        advice = damaged_advice(name, current, known=isinstance(exc, ValueError))
        if advice:
            raise DamagedCopy(advice) from exc
        raise
