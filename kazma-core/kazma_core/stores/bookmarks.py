"""Bookmark Store — SQLite-backed project bookmark persistence.

All bookmarks are stored in the same ``kazma-data/settings.db`` database
used by :class:`~kazma_core.config_store.ConfigStore`.  A separate table
(``bookmarks``) is created on first access so the two stores never
interfere with each other.

Concurrency model
-----------------
- WAL + ``busy_timeout=5000`` identical to ConfigStore.
- The process-wide singleton :func:`get_bookmark_store` ensures all
  components share a single connection and threading.Lock.
- Multi-row mutations use explicit ``BEGIN`` / ``COMMIT`` transactions
  with a ``ROLLBACK`` on failure.

Schema
------
  bookmarks(
      id       INTEGER PRIMARY KEY AUTOINCREMENT,
      name     TEXT NOT NULL,
      type     TEXT NOT NULL CHECK(type IN ('file', 'url')),
      target   TEXT NOT NULL,
      space_id TEXT NOT NULL DEFAULT 'default'
  )

A bookmark is its space's (2026-12), as a workspace is
(``WorkspaceStore``): once Spaces is enforced each call lists, reads, makes
and deletes the bound space's bookmarks only -- work with no space bound
reads and writes none -- and a bookmark made before is the owner's. Until then the
Workspace page of a shared space listed and deleted the owner's. While
Spaces is not enforced there is one list, as before.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas

__all__ = ["BookmarkStore", "get_bookmark_store", "reset_bookmark_store"]

logger = logging.getLogger(__name__)

def _default_db() -> str:
    """The same file ``ConfigStore`` and ``KnowledgeStore`` use, resolved the
    same way.

    Was the literal ``"kazma-data/settings.db"``, relative to the process CWD
    and blind to ``KAZMA_DATA_DIR``. Three stores share this one file; two of
    them now resolve it through ``paths.settings_db()``, and leaving the third
    on a different rule is worse than the original bug — the file each one
    opens would depend on which module you asked.

    Lazy, not import-time: ``data_dir()`` reads the environment.
    """
    from kazma_core.paths import settings_db

    return settings_db()

_SCHEMA = """\
CREATE TABLE IF NOT EXISTS bookmarks (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name   TEXT    NOT NULL,
    type   TEXT    NOT NULL DEFAULT 'file',
    target TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookmarks_type ON bookmarks(type);
"""


class BookmarkStore:
    """SQLite-backed store for project bookmarks.

    Use :func:`get_bookmark_store` to obtain the process-wide singleton
    instead of constructing this class directly.
    """

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = Path(db_path or _default_db())
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._init_db()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
                isolation_level=None,
            )
            self._conn.row_factory = sqlite3.Row
            apply_sqlite_pragmas(self._conn)
        return self._conn

    def _init_db(self) -> None:
        from kazma_core.db.sqlite_columns import add_missing_columns

        with self._lock:
            conn = self._get_conn()
            conn.executescript(_SCHEMA)
            # The space a bookmark belongs to; every older row is the owner's.
            add_missing_columns(conn, "bookmarks", (("space_id", "TEXT NOT NULL DEFAULT 'default'"),))

    @staticmethod
    def _space() -> str | None:
        """The space whose bookmarks a call reads and changes: None while
        Spaces is not enforced (one list, as before); once it is, the bound
        space's -- work with no space bound is refused (``NoSpaceBound``),
        never the owner's."""
        from kazma_core.spaces.scope import require_space_id, spaces_enforced

        if not spaces_enforced():
            return None
        return require_space_id()

    @staticmethod
    def _where_space(space: str | None) -> tuple[str, tuple[Any, ...]]:
        return ("", ()) if space is None else (" AND space_id = ?", (space,))

    # ------------------------------------------------------------------
    # CRUD helpers
    # ------------------------------------------------------------------

    def list_bookmarks(self) -> list[dict[str, Any]]:
        """Return the space's bookmarks (:meth:`_space`) ordered by id."""
        where, args = self._where_space(self._space())
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"SELECT id, name, type, target FROM bookmarks WHERE 1 = 1{where} ORDER BY id", args
            ).fetchall()
        return [dict(row) for row in rows]

    def get_bookmark(self, bookmark_id: int) -> dict[str, Any] | None:
        """Return a single bookmark of the space by *bookmark_id*, or ``None``
        if the space has none of that id."""
        where, args = self._where_space(self._space())
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                f"SELECT id, name, type, target FROM bookmarks WHERE id = ?{where}",
                (bookmark_id, *args),
            ).fetchone()
        return dict(row) if row else None

    def create_bookmark(self, name: str, type_str: str, target: str) -> dict[str, Any]:
        """Insert a new bookmark and return the created record.

        Args:
            name: Human-readable label.
            type_str: One of ``"file"`` or ``"url"``.
            target: Absolute file path or full URL.

        Returns:
            A dict with ``id``, ``name``, ``type``, and ``target`` keys.

        Raises:
            ValueError: When *type_str* is not ``"file"`` or ``"url"``.
        """
        if type_str not in ("file", "url"):
            raise ValueError(f"Invalid bookmark type: {type_str!r}. Must be 'file' or 'url'.")

        from kazma_core.spaces.scope import OWNER_SPACE_ID

        space = self._space() or OWNER_SPACE_ID
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                cursor = conn.execute(
                    "INSERT INTO bookmarks (name, type, target, space_id) VALUES (?, ?, ?, ?)",
                    (name.strip(), type_str, target.strip(), space),
                )
                new_id = cursor.lastrowid
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        record = self.get_bookmark(new_id)
        if record is None:
            raise RuntimeError("Bookmark insert succeeded but record not found — internal error.")
        logger.debug("[BookmarkStore] Created bookmark id=%s name=%r", new_id, name)
        return record

    def delete_bookmark(self, bookmark_id: int) -> bool:
        """Delete a bookmark of the space by *bookmark_id*.

        Returns:
            ``True`` if a row was deleted, ``False`` if the space has none
            of that id (another space's is never deleted).
        """
        where, args = self._where_space(self._space())
        with self._lock:
            conn = self._get_conn()
            try:
                conn.execute("BEGIN")
                cursor = conn.execute(
                    f"DELETE FROM bookmarks WHERE id = ?{where}", (bookmark_id, *args)
                )
                conn.execute("COMMIT")
                deleted = cursor.rowcount > 0
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if deleted:
            logger.debug("[BookmarkStore] Deleted bookmark id=%s", bookmark_id)
        return deleted

    def close(self) -> None:
        """Close the underlying database connection.

        Holds ``self._lock``, as every statement does: closing without it
        freed sqlite's native handle under a thread still inside
        ``sqlite3_step`` -- the use-after-free AGENTS.md §8 records for
        ConfigStore, a bare access violation on Windows (audit 2026-10-26
        AUD-118). A call after a close reopens lazily (``_get_conn``).
        """
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


# ══════════════════════════════════════════════════════════════════════════
# Process-wide singleton
# ══════════════════════════════════════════════════════════════════════════

_bookmark_store: BookmarkStore | None = None
#: One builder of the singleton: two first callers each built a store (two
#: connections, two locks), and the one that lost the assignment kept using
#: its own (audit 2026-10-26 AUD-118).
_singleton_lock = threading.Lock()


def get_bookmark_store() -> BookmarkStore:
    """Return the shared :class:`BookmarkStore` singleton.

    Lazily creates a default instance on first call.  All components must
    use this instead of constructing ``BookmarkStore()`` directly, so they
    share one SQLite connection and one ``threading.Lock``.
    """
    global _bookmark_store
    store = _bookmark_store
    if store is not None:
        return store
    with _singleton_lock:
        if _bookmark_store is None:
            _bookmark_store = BookmarkStore()
        return _bookmark_store


def reset_bookmark_store() -> None:
    """Drop the singleton reference (used by test teardown)."""
    global _bookmark_store
    with _singleton_lock:
        if _bookmark_store is not None:
            _bookmark_store.close()
        _bookmark_store = None
