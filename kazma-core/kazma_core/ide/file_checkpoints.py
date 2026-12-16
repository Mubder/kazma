"""Workspace file checkpoints — undo agent edits, not graph /undo.

DB under kazma-data/ (universal backup). WAL via apply_sqlite_pragmas.
Env ``KAZMA_FILE_CHECKPOINTS_DB`` for tests.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kazma_core.workspace.binding import resolve_active_root, resolve_tool_path
from kazma_core.workspace.path_policy import check_path_access

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "FileCheckpointStore",
    "RestoreStep",
    "StaleRestore",
    "create_checkpoint",
    "get_file_checkpoint_store",
    "reset_file_checkpoint_store",
    "restore_checkpoint",
]

MAX_FILES = 20
MAX_FILE_BYTES = 1_000_000
_KEEP = 20

_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_checkpoints (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL DEFAULT '',
    workspace_root TEXT NOT NULL,
    created_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    files_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_file_ck_ws ON file_checkpoints(workspace_root, created_at);
"""

_store: FileCheckpointStore | None = None
_lock = threading.Lock()


def _db_path() -> Path:
    env = (os.environ.get("KAZMA_FILE_CHECKPOINTS_DB") or "").strip()
    if env:
        return Path(env)
    from kazma_core.paths import data_dir

    return data_dir() / "file_checkpoints.db"


class StaleRestore(ValueError):
    """A file is not as it was when the restore was planned; nothing was written."""


def _digest(path: Path) -> str:
    """The file's SHA-256, ``""`` when there is no file."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


@dataclass(frozen=True)
class RestoreStep:
    """What a restore does to one file."""

    path: Path
    #: The path as a person reads it: from the workspace folder.
    name: str
    #: The file as it is now (its SHA-256, ``""`` when there is none).
    now: str
    #: What it becomes; None: no file.
    data: bytes | None
    #: The one change undone, when it is not the whole file.
    hunk: str = ""

    @property
    def then(self) -> str:
        return "" if self.data is None else hashlib.sha256(self.data).hexdigest()

    @property
    def changes(self) -> bool:
        return self.now != self.then

    def said(self) -> str:
        """The step as an approval card shows it and an approval is held to:
        the file, what happens to it, and which content (the start of each
        SHA-256) it goes from and to."""
        if self.data is None:
            return f"delete {self.name} (now {self.now[:12]})"
        if self.hunk:
            return f"undo one change in {self.name}, {self.hunk} (now {self.now[:12]}, then {self.then[:12]})"
        if not self.now:
            return f"bring back {self.name} (then {self.then[:12]})"
        return f"put back {self.name} (now {self.now[:12]}, then {self.then[:12]})"


class FileCheckpointStore:
    def __init__(self, db_path: str | os.PathLike[str]) -> None:
        self._db_path = str(db_path)
        self._lock = threading.Lock()
        self._ensure_schema()

    def _connect(self) -> AbstractContextManager[sqlite3.Connection]:
        """One short-lived connection that commits AND closes on exit."""
        from kazma_core.config_store import apply_sqlite_pragmas
        from kazma_core.db.sqlite_session import committed_and_closed

        parent = os.path.dirname(self._db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # A database file removed under the store (its folder cleaned away) is
        # made again with its table, never left empty: "no such table" made
        # every patch set refuse to checkpoint (2026-11-14).
        fresh = not os.path.exists(self._db_path)
        conn = sqlite3.connect(self._db_path, timeout=10.0)
        apply_sqlite_pragmas(conn)
        if fresh:
            conn.executescript(_SCHEMA)
        return committed_and_closed(conn)

    def _ensure_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA)

    def create(
        self,
        paths: list[str],
        *,
        reason: str = "",
        thread_id: str = "",
        root: Path | None = None,
    ) -> str:
        ws = Path(root) if root is not None else resolve_active_root()
        files: list[dict[str, Any]] = []
        for raw in paths[:MAX_FILES]:
            access = check_path_access(str(raw), "read")
            if not access.allowed:
                continue
            p = Path(access.resolved)
            if not p.is_file():
                files.append({"path": str(p), "missing": True, "content": "", "sha256": ""})
                continue
            size = p.stat().st_size
            if size > MAX_FILE_BYTES:
                logger.info("[file_checkpoints] skip large file %s (%s bytes)", p, size)
                continue
            data = p.read_bytes()
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            files.append({
                "path": str(p),
                "missing": False,
                "content": text,
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        if not files:
            raise ValueError("no checkpointable files")
        cid = uuid.uuid4().hex
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO file_checkpoints (id, thread_id, workspace_root, created_at, reason, files_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cid, thread_id or "", str(ws), now, reason[:200], json.dumps(files)),
            )
            rows = conn.execute(
                "SELECT id FROM file_checkpoints WHERE workspace_root = ? ORDER BY created_at DESC",
                (str(ws),),
            ).fetchall()
            extra = [r[0] for r in rows[_KEEP:]]
            if extra:
                conn.executemany("DELETE FROM file_checkpoints WHERE id = ?", [(e,) for e in extra])
        return cid

    def get(self, checkpoint_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, thread_id, workspace_root, created_at, reason, files_json "
                "FROM file_checkpoints WHERE id = ?",
                (checkpoint_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "thread_id": row[1],
            "workspace_root": row[2],
            "created_at": row[3],
            "reason": row[4],
            "files": json.loads(row[5]),
        }

    def review(self, checkpoint_id: str) -> dict[str, Any] | None:
        """Each held file's text then and now, for the IDE's review page
        (``GET /api/ide/checkpoints/{id}/review``); None for an unknown
        checkpoint.

        A held path is read again now, so it is asked the path policy now
        (``check_path_access``): a path that names one of Kazma's own files
        today (a folder on its way linked there since) is left out, as
        :meth:`create` leaves out a refused path, and ``not_shown`` counts
        them (the page says some are not shown). A file the checkpoint saw
        as missing and that exists now was created after it: it is a change
        too. Both sides are exact text: a text-mode read turned CRLF into LF
        and an unchanged CRLF file was listed as changed.
        """
        from kazma_core.ide.hunks import file_diff, split_hunks
        from kazma_core.tools.text_newlines import read_exact

        rec = self.get(checkpoint_id)
        if rec is None:
            return None
        files: list[dict[str, Any]] = []
        not_shown = 0
        for item in rec.get("files") or []:
            path = str(item.get("path") or "")
            if not check_path_access(path, "read").allowed:
                not_shown += 1
                continue
            before = str(item.get("content") or "")
            after = ""
            try:
                p = Path(path)
                if p.is_file():
                    after = read_exact(p)
            except (OSError, UnicodeDecodeError):
                after = ""
            lines = file_diff(before, after, Path(path).name).splitlines()
            diff_text = "\n".join(lines[:400])
            files.append({
                "path": path,
                "before": before,
                "after": after,
                "diff": diff_text,
                "hunks": split_hunks(diff_text),
                "changed": before != after,
            })
        if not_shown:
            logger.info("[file_checkpoints] a review leaves out %d held file(s) the path "
                        "policy refuses now", not_shown)
        return {"id": rec["id"], "reason": rec.get("reason") or "", "files": files,
                "not_shown": not_shown}

    def plan(self, checkpoint_id: str, path: str = "", hunk_index: int | None = None) -> list[RestoreStep]:
        """What a restore would do to each file, with nothing done yet.

        Every file the checkpoint holds, or with *path* that one, or with
        *hunk_index* too only that change of it (:func:`hunks.file_diff`'s
        numbering, as the review lists them). Each file must be one the
        checkpoint holds and writable now (``check_path_access``): a whole
        restore leaves out a file that is not, and naming one is a
        ValueError. Blocking.
        """
        rec = self.get(checkpoint_id)
        if rec is None:
            raise ValueError(f"unknown checkpoint {checkpoint_id}")
        if hunk_index is not None and not path:
            raise ValueError("a change to undo needs its file's path")
        want = resolve_tool_path(path) if path else None
        steps: list[RestoreStep] = []
        refused = ""
        for item in rec["files"]:
            raw = str(item.get("path") or "")
            access = check_path_access(raw, "write")
            if not access.allowed:
                if want is not None and resolve_tool_path(raw) == want:
                    from kazma_core.workspace.path_policy import denied_message

                    refused = denied_message(raw, "write", result=access)
                continue
            held = Path(access.resolved)
            if want is not None and held.resolve() != want:
                continue
            steps.append(self._step(item, held, str(rec["workspace_root"]), hunk_index))
        if want is not None and not steps:
            raise ValueError(refused or f"path not in checkpoint: {path}")
        return steps

    @staticmethod
    def _step(item: dict[str, Any], p: Path, root: str, hunk_index: int | None) -> RestoreStep:
        try:
            name = p.relative_to(root).as_posix()
        except ValueError:
            name = str(p)
        now = _digest(p)
        # The stored text is the file's exact text, its own line endings
        # included: it goes back as bytes, never through text mode.
        held = str(item.get("content") or "")
        if hunk_index is None:
            return RestoreStep(p, name, now, None if item.get("missing") else held.encode("utf-8"))

        from kazma_core.ide.hunks import apply_reverse_hunk, file_diff, split_hunks
        from kazma_core.tools.text_newlines import existing_newline, in_newline_style, newline_of, read_exact

        after = read_exact(p) if p.is_file() else ""
        hunks = split_hunks(file_diff(held, after, p.name))
        if not 0 <= hunk_index < len(hunks):
            raise ValueError("hunk_index out of range")
        header = str(hunks[hunk_index].get("header") or "")
        body = str(hunks[hunk_index].get("diff") or "").splitlines()[1:]
        rewritten = apply_reverse_hunk(after, header, body)
        newline = existing_newline(p) or newline_of(held)
        return RestoreStep(p, name, now, in_newline_style(rewritten, newline).encode("utf-8"), header)

    def apply(self, steps: list[RestoreStep]) -> list[str]:
        """Do what :meth:`plan` said, or nothing: a file that is no longer as
        the plan found it raises :class:`StaleRestore` before any is written.
        Returns every planned path. Blocking."""
        for step in steps:
            if _digest(step.path) != step.now:
                raise StaleRestore(f"{step.name} changed since this restore was asked for")
        for step in steps:
            if not step.changes:
                continue
            if step.data is None:
                step.path.unlink(missing_ok=True)
                continue
            step.path.parent.mkdir(parents=True, exist_ok=True)
            step.path.write_bytes(step.data)
        return [str(step.path) for step in steps]

    def restore(self, checkpoint_id: str) -> list[str]:
        """Every held file as it was. For a tool undoing its own change
        (``file_apply_patch_set``): a person's restore asks first, through
        the ``file_restore`` tool."""
        return self.apply(self.plan(checkpoint_id))

    def restore_one(self, checkpoint_id: str, path: str) -> str:
        return self.apply(self.plan(checkpoint_id, path))[0]

    def restore_hunk(self, checkpoint_id: str, path: str, hunk_index: int) -> str:
        """Undo one change (one diff hunk) of a file the checkpoint holds; the
        file keeps its own line endings."""
        return self.apply(self.plan(checkpoint_id, path, hunk_index))[0]

    def list_for_workspace(self, root: Path | None = None) -> list[dict[str, Any]]:
        ws = str(root or resolve_active_root())
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, reason FROM file_checkpoints "
                "WHERE workspace_root = ? ORDER BY created_at DESC LIMIT ?",
                (ws, _KEEP),
            ).fetchall()
        return [{"id": r[0], "created_at": r[1], "reason": r[2]} for r in rows]


def get_file_checkpoint_store() -> FileCheckpointStore:
    global _store
    with _lock:
        # The store follows the data folder: a store kept from another one
        # (KAZMA_DATA_DIR changed, a test's folder) wrote where nobody reads.
        path = str(_db_path())
        if _store is None or _store._db_path != path:
            _store = FileCheckpointStore(path)
        return _store


def reset_file_checkpoint_store() -> None:
    global _store
    with _lock:
        _store = None


def create_checkpoint(paths: list[str], *, reason: str = "", thread_id: str = "") -> str:
    return get_file_checkpoint_store().create(paths, reason=reason, thread_id=thread_id)


def restore_checkpoint(checkpoint_id: str) -> list[str]:
    return get_file_checkpoint_store().restore(checkpoint_id)
