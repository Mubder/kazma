"""A failure at every step of the document store's multi-step operations.

The harness of ``tests/test_document_failure_matrix.py``. Eight rounds of
outside rechecks each found a step of a documents operation that could fail
part way -- a rollback after a file moved, a second read that failed, a copy
that could not be removed -- and each fix closed one step. This counts every
step one operation takes and fails each in turn:

* a FILE step -- any ``os``/``io`` call on a path under the case's folder
  (open, read through open, replace, rename, unlink, mkdir, stat, scandir,
  utime, fsync, ``sqlite3.connect``) -- with an I/O error or a refused
  permission;
* a STATEMENT -- every SQLite or psycopg statement -- with the driver's
  error;
* a COMMIT -- ``commit()``, a ``COMMIT`` statement, or a ``with conn:``
  block's end -- rolled back and raised, or committed and raised (an
  uncertain commit);
* a PROCESS -- ``pg_dump``, ``pg_restore`` -- that could not run.

A step is where it is called from: the innermost ``kazma_core`` frame and the
innermost frame of the operation's own module (``documents/`` or
``migration/``), so a helper called from two places is two steps. Each step
fails at its first call and, when it repeats, at its last. After each
failure the operation's invariants are checked as the failure left the
store, then the operation is run again with no failure and must succeed.

The connections are counted by class, not by reaching into a store:
``sqlite3.connect`` makes :class:`_CountedConnection` while the harness is
installed (every SQLite store a case opens), and psycopg's ``Cursor.execute``
and ``Connection.commit`` are wrapped. Outside a run nothing is failed or
counted.
"""

from __future__ import annotations

import builtins
import errno
import io
import os
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import kazma_core

_KAZMA = os.path.normcase(str(Path(kazma_core.__file__).resolve().parent)) + os.sep
_OWN_MODULES = (os.path.normcase(os.path.join("documents", "")), os.path.normcase(os.path.join("migration", "")))

#: The failures each kind of step is given, in turn.
FAILURES: dict[str, tuple[str, ...]] = {
    "file": ("io_error", "permission"),
    "statement": ("driver_error",),
    "commit": ("rolled_back", "uncertain"),
    "process": ("process_error",),
}
#: A step that only looks (a file's state, a folder's listing) fails one way:
#: code that looks treats every refusal alike.
_LOOKS = ("os.stat", "os.lstat", "os.scandir", "os.listdir")


#: Steps a loop repeats whose failure part way leaves something different
#: from a failure at the first: each is failed at its last call too (a copy,
#: a move or a removal with others done before it).
_PART_WAY = ("open", "os.replace", "os.rename", "os.unlink", "os.remove", "os.rmdir", "os.utime",
             "subprocess.run", "sqlite commit", "postgres commit")


#: Statements that write: also failed AFTER they ran (an autocommit write
#: whose answer was lost, a write inside a transaction then an error).
_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def failures_for(key: tuple[str, str, str]) -> tuple[str, ...]:
    """The failures one step is given."""
    if key[1] in _LOOKS:
        return ("permission",)
    if key[0] == "statement" and key[1].upper().startswith(_WRITES):
        return ("driver_error", "applied_then_error")
    return FAILURES[key[0]]

Key = tuple[str, str, str]  # (kind, what, site)


@dataclass
class Plan:
    """One run: which step fails, how, and every step it took."""

    target: Key | None = None
    occurrence: int = 1
    failure: str = ""
    root: str = ""
    seen: Counter = field(default_factory=Counter)
    fired: str = ""


_LOCK = threading.RLock()
_BUSY = threading.local()
_PLAN: list[Plan] = []  # the active plan, when a run is under way


def _active() -> Plan | None:
    return _PLAN[-1] if _PLAN and not getattr(_BUSY, "on", False) else None


def _site() -> str | None:
    """Where the step is called from: the innermost ``kazma_core`` frame,
    then up to two frames of an operation's own modules (``documents/``,
    ``migration/``) above it -- so one helper called from two places, or a
    store's one commit line serving a read and a write, is two steps. None
    when no ``kazma_core`` frame calls it (the harness, the test, pytest)."""
    frame = sys._getframe(3)
    parts: list[str] = []
    own = 0
    while frame is not None and own < 2:
        name = os.path.normcase(frame.f_code.co_filename)
        if name.startswith(_KAZMA):
            rel = name[len(_KAZMA):]
            mine = rel.startswith(_OWN_MODULES)
            if not parts or mine:
                parts.append(f"{rel.replace(os.sep, '/')}:{frame.f_lineno}")
                own += 1 if mine else 0
        frame = frame.f_back
    return "<".join(parts) if parts else None


def _under(path: Any, root: str) -> bool:
    if isinstance(path, int) or path is None:
        return False
    try:
        text = os.fspath(path)
    except TypeError:
        return False
    if isinstance(text, bytes):
        text = os.fsdecode(text)
    return os.path.normcase(os.path.abspath(text)).startswith(root)


def _step(kind: str, what: str, *, path: Any = None, pathless: bool = False) -> str:
    """Count one step of the running operation; the failure to give it, or
    "" (no run, not the operation's, or not the one that fails)."""
    plan = _active()
    if plan is None:
        return ""
    _BUSY.on = True
    try:
        if not pathless and path is not None and not _under(path, plan.root):
            return ""
        if not pathless and path is None and kind == "file":
            return ""
        site = _site()
    finally:
        _BUSY.on = False
    if site is None:
        return ""
    key = (kind, what, site)
    with _LOCK:
        plan.seen[key] += 1
        if not plan.fired and plan.target == key and plan.seen[key] == plan.occurrence:
            plan.fired = f"{plan.failure}: {what} at {site} #{plan.occurrence}"
            return plan.failure
    return ""


def _file_error(failure: str, what: str) -> BaseException:
    if what == "sqlite3.connect":
        return sqlite3.OperationalError("injected: unable to open database file")
    if failure == "permission":
        return PermissionError(errno.EACCES, f"injected: access refused ({what})")
    return OSError(errno.EIO, f"injected: I/O error ({what})")


# ── file steps ─────────────────────────────────────────────────────────────

_FILE_CALLS = ("replace", "rename", "unlink", "remove", "rmdir", "mkdir", "open", "scandir", "listdir",
               "stat", "lstat", "utime", "chmod")


def _file_hook(real: Callable[..., Any], what: str) -> Callable[..., Any]:
    def hook(*args: Any, **kwargs: Any) -> Any:
        if _PLAN:
            path = args[0] if args else kwargs.get("path", kwargs.get("file"))
            failure = _step("file", what, path=path)
            if failure:
                raise _file_error(failure, what)
        return real(*args, **kwargs)
    hook.__wrapped__ = real  # type: ignore[attr-defined]
    return hook


def _fsync_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    def hook(fd: Any) -> Any:
        if _PLAN:
            failure = _step("file", "os.fsync", pathless=True)
            if failure:
                raise _file_error(failure, "os.fsync")
        return real(fd)
    return hook


def _process_hook(real: Callable[..., Any], what: str) -> Callable[..., Any]:
    def hook(*args: Any, **kwargs: Any) -> Any:
        if _PLAN and _step("process", what, pathless=True):
            raise OSError(errno.EIO, f"injected: {what} could not run")
        return real(*args, **kwargs)
    return hook


# ── SQLite ─────────────────────────────────────────────────────────────────


def _sql_head(sql: Any) -> str:
    text = " ".join(str(sql).split())
    words = text.split(" ")
    return " ".join(words[:4])[:60]


class _CountedCursor(sqlite3.Cursor):
    def execute(self, sql: str, parameters: Any = (), /) -> Any:  # type: ignore[override]
        head = _sql_head(sql)
        if head.upper().startswith(("COMMIT", "END")):
            _sqlite_commit(self.connection, lambda: super(_CountedCursor, self).execute(sql, parameters))
            return self
        failure = _step("statement", head, pathless=True) if _PLAN else ""
        if failure == "driver_error":
            raise sqlite3.OperationalError(f"injected: disk I/O error ({head})")
        result = super().execute(sql, parameters)
        if failure == "applied_then_error":
            raise sqlite3.OperationalError(f"injected: the answer to {head} was lost")
        return result

    def executemany(self, sql: str, seq: Any, /) -> Any:  # type: ignore[override]
        head = _sql_head(sql)
        failure = _step("statement", head, pathless=True) if _PLAN else ""
        if failure == "driver_error":
            raise sqlite3.OperationalError(f"injected: disk I/O error ({head})")
        result = super().executemany(sql, seq)
        if failure == "applied_then_error":
            raise sqlite3.OperationalError(f"injected: the answer to {head} was lost")
        return result


def _sqlite_commit(conn: sqlite3.Connection, commit: Callable[[], Any]) -> None:
    failure = _step("commit", "sqlite commit", pathless=True) if _PLAN else ""
    if failure == "rolled_back":
        sqlite3.Connection.rollback(conn)
        raise sqlite3.OperationalError("injected: disk I/O error at commit; rolled back")
    commit()
    if failure == "uncertain":
        raise sqlite3.OperationalError("injected: the commit's answer was lost")


class _CountedConnection(sqlite3.Connection):
    def cursor(self, factory: Any = None) -> Any:  # type: ignore[override]
        return super().cursor(factory or _CountedCursor)

    def execute(self, sql: str, parameters: Any = (), /) -> Any:  # type: ignore[override]
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql: str, seq: Any, /) -> Any:  # type: ignore[override]
        return self.cursor().executemany(sql, seq)

    def executescript(self, script: str, /) -> Any:  # type: ignore[override]
        head = _sql_head(script)
        if _PLAN and _step("statement", head, pathless=True):
            raise sqlite3.OperationalError(f"injected: disk I/O error ({head})")
        return super().executescript(script)

    def commit(self) -> None:  # type: ignore[override]
        if not self.in_transaction:
            return super().commit()
        _sqlite_commit(self, super().commit)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:  # type: ignore[override]
        if exc_type is None:
            self.commit()
            return False
        return super().__exit__(exc_type, exc, tb)


def _database_path(database: Any) -> str:
    text = os.fsdecode(database) if isinstance(database, (bytes, os.PathLike)) else str(database)
    if text.startswith("file:"):
        from urllib.parse import urlparse
        from urllib.request import url2pathname

        return url2pathname(urlparse(text.split("?")[0]).path)
    return text


def _connect_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    def connect(database: Any, *args: Any, **kwargs: Any) -> Any:
        if _PLAN:
            failure = _step("file", "sqlite3.connect", path=_database_path(database))
            if failure:
                raise _file_error(failure, "sqlite3.connect")
        if "factory" not in kwargs and len(args) < 5:
            kwargs["factory"] = _CountedConnection
        return real(database, *args, **kwargs)
    return connect


# ── psycopg ────────────────────────────────────────────────────────────────


def _psycopg_hooks() -> list[tuple[Any, str, Any]]:
    try:
        import psycopg
    except ImportError:
        return []
    real_execute = psycopg.Cursor.execute
    real_commit = psycopg.Connection.commit

    def execute(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        failure = head = ""
        if _PLAN:
            head = _sql_head(query if isinstance(query, str) else getattr(query, "_obj", query))
            failure = _step("statement", head, pathless=True)
            if failure == "driver_error":
                raise psycopg.OperationalError(f"injected: the server closed the connection ({head})")
        result = real_execute(self, query, *args, **kwargs)
        if failure == "applied_then_error":
            raise psycopg.OperationalError(f"injected: the connection was lost after {head}")
        return result

    def commit(self: Any) -> None:
        failure = _step("commit", "postgres commit", pathless=True) if _PLAN else ""
        if failure == "rolled_back":
            psycopg.Connection.rollback(self)
            raise psycopg.errors.SerializationFailure("injected: could not serialize; rolled back at commit")
        real_commit(self)
        if failure == "uncertain":
            raise psycopg.OperationalError("injected: the connection was lost after the commit")

    return [(psycopg.Cursor, "execute", execute), (psycopg.Connection, "commit", commit)]


@contextmanager
def installed(monkeypatch: Any) -> Iterator[None]:
    """Every hook in place for one test (inert outside a run)."""
    for name in _FILE_CALLS:
        monkeypatch.setattr(os, name, _file_hook(getattr(os, name), f"os.{name}"))
    monkeypatch.setattr(os, "fsync", _fsync_hook(os.fsync))
    opener = _file_hook(io.open, "open")
    monkeypatch.setattr(io, "open", opener)
    monkeypatch.setattr(builtins, "open", opener)
    monkeypatch.setattr(sqlite3, "connect", _connect_hook(sqlite3.connect))
    monkeypatch.setattr(subprocess, "run", _process_hook(subprocess.run, "subprocess.run"))
    for owner, name, hook in _psycopg_hooks():
        monkeypatch.setattr(owner, name, hook)
    try:
        yield
    finally:
        _PLAN.clear()


@contextmanager
def running(plan: Plan) -> Iterator[Plan]:
    _PLAN.append(plan)
    try:
        yield plan
    finally:
        _PLAN.remove(plan)


# ── the matrix ─────────────────────────────────────────────────────────────


@dataclass
class Row:
    """One cell: the operation, the step, the failure, and what was found."""

    op: str
    backend: str
    step: str
    failure: str
    fired: bool
    error: str
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems


class Operation:
    """One multi-step operation: a fresh case, the operation, the
    invariants as a failure left the store, and success on the next run."""

    name = ""

    def case(self, folder: Path) -> Any:  # a fresh case, under *folder*
        raise NotImplementedError

    def run(self, case: Any) -> Any:  # the operation (failures injected)
        raise NotImplementedError

    def after_failure(self, case: Any, outcome: Any, error: BaseException | None) -> list[str]:
        """Invariant violations as the failure left it (no failure now)."""
        raise NotImplementedError

    def after_retry(self, case: Any) -> list[str]:
        """Run again with no failure; what is wrong once it has."""
        raise NotImplementedError

    def close(self, case: Any) -> None:
        return None

    def prepare(self, base: Path) -> None:
        """What every case starts from, made once (no failure)."""
        return None

    def finish(self) -> None:
        return None


def run_matrix(
    op: Operation, base: Path, *, backend: str, limit: int = 400,
    only: Callable[[Key], bool] | None = None,
) -> list[Row]:
    """Every step of *op* failed in turn, by each failure of its kind
    (*only*: the steps a control narrows it to)."""
    try:
        op.prepare(base)
        return _matrix_rows(op, base, backend=backend, limit=limit, only=only)
    finally:
        op.finish()


def _matrix_rows(
    op: Operation, base: Path, *, backend: str, limit: int, only: Callable[[Key], bool] | None,
) -> list[Row]:
    root = os.path.normcase(str(base.resolve())) + os.sep
    rows: list[Row] = []
    dry = Plan(root=root)
    case = op.case(base / "dry")
    try:
        with running(dry):
            outcome = op.run(case)
        problems = op.after_failure(case, outcome, None) + op.after_retry(case)
        rows.append(Row(op.name, backend, "(no failure)", "", True, "", problems))
    finally:
        op.close(case)
    targets: list[tuple[Key, int]] = []
    for key, count in sorted(dry.seen.items()):
        if only is not None and not only(key):
            continue
        targets.append((key, 1))
        if count > 1 and key[1] in _PART_WAY:
            targets.append((key, count))
    n = 0
    for key, occurrence in targets:
        for failure in failures_for(key):
            n += 1
            if n > limit:
                rows.append(Row(op.name, backend, f"... {len(targets)} steps, limit {limit}", "", False, "",
                                ["the matrix was cut at its limit"]))
                return rows
            plan = Plan(target=key, occurrence=occurrence, failure=failure, root=root)
            case = op.case(base / f"c{n}")
            try:
                error: BaseException | None = None
                outcome = None
                with running(plan):
                    try:
                        outcome = op.run(case)
                    except Exception as exc:  # noqa: BLE001 - the invariants judge it
                        error = exc
                problems = op.after_failure(case, outcome, error)
                try:
                    problems += op.after_retry(case)
                except Exception as exc:  # noqa: BLE001 - a retry that raises is a finding
                    problems.append(f"the retry raised {type(exc).__name__}: {exc}")
            finally:
                op.close(case)
            step = f"{key[0]} {key[1]} @ {key[2]}" + (f" #{occurrence}" if occurrence > 1 else "")
            rows.append(Row(op.name, backend, step, failure, bool(plan.fired),
                            "" if error is None else f"{type(error).__name__}", problems))
    return rows


def table(rows: list[Row]) -> str:
    """The matrix as text: one line per cell."""
    lines = []
    for row in rows:
        mark = "ok  " if row.ok else "FAIL"
        reached = "" if row.fired else " (not reached)"
        error = f" -> {row.error}" if row.error else ""
        found = "" if row.ok else "  " + "; ".join(row.problems)
        lines.append(f"{mark} {row.op}/{row.backend} {row.step} [{row.failure}]{reached}{error}{found}")
    return "\n".join(lines)
