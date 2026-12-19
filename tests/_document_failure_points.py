"""A failure at every step of the document store's multi-step operations.

The harness of ``tests/test_document_failure_matrix.py``. Eight rounds of
outside rechecks each found a step of a documents operation that could fail
part way -- a rollback after a file moved, a second read that failed, a copy
that could not be removed -- and each fix closed one step. This counts every
step one operation takes and fails each in turn. The families:

* ``file`` -- an ``os`` call on a path under the case's folder (open, replace,
  rename, unlink, mkdir, rmdir, stat, scandir, listdir, utime, chmod,
  ``os.open``, ``sqlite3.connect``) and ``os.fsync``/``os.fstat`` -- an I/O
  error or a refused permission;
* ``stream`` -- a read, write, flush or close on a file opened under the
  folder, AFTER its open succeeded (a write may also take part of its bytes
  and answer the short count without raising);
* ``iterator`` -- a folder listing that fails part way, after it opened;
* ``statement`` -- every SQLite or psycopg statement: the driver's error;
  a write also after it ran (its answer lost); on Postgres a statement in a
  transaction also loses its connection for real (the server ends it);
* ``commit`` -- rolled back, uncertain (committed, answer lost), and on
  Postgres the connection lost for real at the commit;
* ``rollback`` -- a rollback that fails after it rolled back;
* ``backup`` -- SQLite's online backup, refused or stopped part way;
* ``connect`` -- a Postgres sign-in or a pool checkout refused;
* ``process`` -- ``pg_dump``/``pg_restore``: not started, started and
  ending nonzero, timed out (the real ``TimeoutExpired``), or cut short
  part way (its output truncated, or its input) and ending nonzero.

A step is where it is called from: the innermost ``kazma_core`` frame and up
to two frames of the operation's own modules (``documents/``,
``migration/``) above it, so a helper called from two places is two steps.

**Every occurrence** of a repeated step is failed when it repeats at most
:data:`ALL_UP_TO` times; past that a bounded sample that includes the middle
ones (:func:`occurrences`: first, second, quartiles, median, second to last,
last). Discovery runs again on the error path: a step first seen after a
fault fired (an undo) is failed in a second cell beside the first fault, and
a step first seen in the run after a failure (a recovery) is failed there.
Every planned fault must fire: a cell whose fault never fired is a finding,
never a pass (:func:`summary`).

The connections are counted by class, not by reaching into a store:
``sqlite3.connect`` makes :class:`_CountedConnection` while the harness is
installed (every SQLite store a case opens), and psycopg's ``Cursor.execute``,
``Connection.commit``/``rollback``/``connect`` and the pool's checkout are
wrapped. Outside a run nothing is failed or counted.
"""

from __future__ import annotations

import builtins
import errno
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import kazma_core
import pytest

_KAZMA = os.path.normcase(str(Path(kazma_core.__file__).resolve().parent)) + os.sep
_OWN_MODULES = (os.path.normcase(os.path.join("documents", "")), os.path.normcase(os.path.join("migration", "")))

#: The failures each family of step is given, in turn.
FAILURES: dict[str, tuple[str, ...]] = {
    "file": ("io_error", "permission"),
    "stream": ("io_error",),
    "iterator": ("io_error",),
    "statement": ("driver_error",),
    "commit": ("rolled_back", "uncertain"),
    "rollback": ("rollback_error",),
    "backup": ("driver_error", "part_way"),
    "connect": ("refused",),
    "process": ("not_started", "nonzero_exit", "timeout", "partial_output"),
}
#: A step that only looks (a file's state, a folder's listing) fails one way:
#: code that looks treats every refusal alike.
_LOOKS = ("os.stat", "os.lstat", "os.scandir", "os.listdir", "os.fstat")
#: Statements that write: also failed AFTER they ran.
_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")
#: A step repeated at most this often is failed at every occurrence; one
#: repeated more often, at this many of them (:func:`occurrences`).
ALL_UP_TO = 7

Key = tuple[str, str, str]  # (family, what, site)


def failures_for(key: Key, *, in_transaction: bool = False) -> tuple[str, ...]:
    """The failures one step is given."""
    family, what, _site = key
    if family == "file" and what in _LOOKS:
        return ("permission",)
    if family == "stream" and what == "write":
        return ("io_error", "short_write")
    if family == "statement":
        postgres = what.startswith("pg:")
        out = ["driver_error"]
        if what.removeprefix("pg:").upper().startswith(_WRITES):
            out.append("applied_then_lost" if postgres else "applied_then_error")
        if postgres and in_transaction:
            out.append("connection_lost")
        return tuple(out)
    if family == "commit" and what == "postgres commit":
        # A commit with no transaction open never reaches the server: a loss
        # there is never delivered (recheck 10, R10-Q1), so none is planned.
        return ("rolled_back", "uncertain", "connection_lost") if in_transaction else ("rolled_back", "uncertain")
    return FAILURES[family]


#: A connection a pool makes again after one was lost -- its sign-in, and
#: with the second lock armed the session's set-up, run with no frame of the
#: operation's own: whichever thread asks first makes it, so whether a
#: cell's error path reaches these is timing, not the operation's path.
#: Failed wherever a run with no failure reaches them; never planned as an
#: error path's own step.
def remade_by_the_pool(key: Key) -> bool:
    family, _what, site = key
    if family == "connect" and site.startswith("db/postgres_pool.py:"):
        return True
    own = any(part.split(":")[0].startswith(("documents/", "migration/")) for part in site.split("<"))
    return site.startswith("db/row_security.py:") and not own


def occurrences(count: int) -> list[int]:
    """Which occurrences of a step repeated *count* times are failed: every
    one up to :data:`ALL_UP_TO`, else exactly that many -- first, second,
    second to last and last, and the ones nearest the first quartile, the
    median and the third quartile, each a different one (the middle ones a
    loop reaches with work done before and after them; recheck 10, R10-Q2:
    the quartiles fell together for 7 to 11 calls and six were failed)."""
    if count <= ALL_UP_TO:
        return list(range(1, count + 1))
    picks = {1, 2, count - 1, count}
    for target in (count / 4, count / 2, 3 * count / 4):
        nearest = min((n for n in range(3, count - 1) if n not in picks), key=lambda n: (abs(n - target), n))
        picks.add(nearest)
    return sorted(picks)


@dataclass
class Fault:
    """One planned failure: in the ``run`` or the ``retry`` (the run again
    after the failure), at one occurrence of one step."""

    phase: str
    key: Key
    occurrence: int
    failure: str
    #: Reached: the step came at its occurrence and the failure was given.
    fired: str = ""
    #: Delivered: the failure happened as planned (recheck 10, R10-Q1: a
    #: connection loss whose termination the server refused, and whose
    #: statement then ran, was counted). Most are delivered by being given;
    #: a connection loss only once the session is seen to be gone.
    delivered: bool = False
    undelivered: str = ""

    def label(self) -> str:
        where = f"{self.key[0]} {self.key[1]} @ {self.key[2]}"
        nth = f" #{self.occurrence}" if self.occurrence > 1 else ""
        return f"{'' if self.phase == 'run' else 'retry: '}{where}{nth}"


@dataclass
class Plan:
    """One cell: the faults it plans, and every step each phase took."""

    faults: list[Fault] = field(default_factory=list)
    root: str = ""
    phase: str = "run"
    seen: dict[str, Counter] = field(default_factory=lambda: {"run": Counter(), "retry": Counter()})
    #: Steps first seen in a phase after one of its faults fired (the error path).
    after: dict[str, Counter] = field(default_factory=lambda: {"run": Counter(), "retry": Counter()})
    #: Steps seen at least once inside a Postgres transaction, and at which
    #: of their occurrences, by phase (a connection loss is planned there only).
    in_transaction: set[Key] = field(default_factory=set)
    in_tx_at: dict[str, dict[Key, set[int]]] = field(default_factory=lambda: {"run": {}, "retry": {}})
    #: Every step of the run phase in order, with its occurrence.
    events: list[tuple[Key, int]] = field(default_factory=list)
    #: The process ends at the fault (a restart sequence's crash).
    crash_code: int = 0
    #: Before a crash: where to say which steps of *crash_counts* already ran.
    crash_note: str = ""
    crash_counts: Callable[[Key], bool] | None = None
    #: The fault given last, until its delivery is known.
    pending: Fault | None = None

    @property
    def reached(self) -> bool:
        return bool(self.faults) and all(f.fired for f in self.faults)

    @property
    def fired(self) -> bool:
        """Every planned fault reached its step and was delivered."""
        return self.reached and all(f.delivered for f in self.faults)


_LOCK = threading.RLock()
_BUSY = threading.local()
_PLAN: list[Plan] = []  # the active plan, when a run is under way
#: Files opened under a case's folder by descriptor (``os.open``), by fd.
_FD_PATHS: dict[int, str] = {}
#: How a connection-loss fault reaches the server (set by the Postgres child).
_ADMIN: dict[str, Any] = {}


def _active() -> Plan | None:
    return _PLAN[-1] if _PLAN and not getattr(_BUSY, "on", False) else None


@contextmanager
def checking() -> Iterator[None]:
    """What the matrix itself does -- an invariant's reads, a round trip of
    what the operation made -- is neither counted nor failed."""
    was = getattr(_BUSY, "on", False)
    _BUSY.on = True
    try:
        yield
    finally:
        _BUSY.on = was


def _site() -> str | None:
    """Where the step is called from: the innermost ``kazma_core`` frame,
    then up to two frames of an operation's own modules (``documents/``,
    ``migration/``) above it. None when no ``kazma_core`` frame calls it."""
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
    if path is None or isinstance(path, bool):
        return False
    if isinstance(path, int):
        path = _FD_PATHS.get(path)
        if path is None:
            return False
    try:
        text = os.fspath(path)
    except TypeError:
        return False
    if isinstance(text, bytes):
        text = os.fsdecode(text)
    return os.path.normcase(os.path.abspath(text)).startswith(root)


def _step(family: str, what: str, *, path: Any = None, pathless: bool = False, in_transaction: bool = False) -> str:
    """Count one step of the running operation; the failure to give it, or
    "" (no run, not the operation's, or not a planned one)."""
    plan = _active()
    if plan is None:
        return ""
    _BUSY.on = True
    try:
        if not pathless and not _under(path, plan.root):
            return ""
        site = _site()
    finally:
        _BUSY.on = False
    if site is None:
        return ""
    key = (family, what, site)
    with _LOCK:
        phase = plan.phase
        seen = plan.seen[phase]
        seen[key] += 1
        if phase == "run":
            plan.events.append((key, seen[key]))
        if in_transaction:
            plan.in_transaction.add(key)
            plan.in_tx_at[phase].setdefault(key, set()).add(seen[key])
        if any(f.fired and f.phase == phase for f in plan.faults):
            plan.after[phase][key] += 1
        for fault in plan.faults:
            if not fault.fired and fault.phase == phase and fault.key == key and seen[key] == fault.occurrence:
                fault.fired = f"{fault.failure}: {what} at {site} #{fault.occurrence}"
                fault.delivered = fault.failure not in _CONFIRMED
                plan.pending = fault
                if plan.crash_code:
                    _say_crash(plan, key)
                    os._exit(plan.crash_code)  # the process dies here: nothing after it runs
                return fault.failure
    return ""


#: Failures delivered only once their effect is seen (:func:`_lose`).
_CONFIRMED = frozenset({"connection_lost", "applied_then_lost"})


def _delivery(delivered: bool, why: str = "") -> None:
    """Say whether the fault given last happened (a connection loss)."""
    plan = _PLAN[-1] if _PLAN else None
    fault = plan.pending if plan is not None else None
    if fault is None or fault.delivered:
        return
    if not delivered:
        fault.undelivered = "; ".join(part for part in (fault.undelivered, why) if part)
    elif not fault.undelivered:  # a refused termination is never made good by a later error
        fault.delivered = True


def _say_crash(plan: Plan, key: Key) -> None:
    """Before the process ends at its fault: which of the steps the restart
    sequence counts had already run (the crashing one has not)."""
    if not plan.crash_note or plan.crash_counts is None:
        return
    ran = [f"{k[0]} {k[1]} @ {k[2]} x{n - (k == key)}" for k, n in plan.seen["run"].items()
           if plan.crash_counts(k) and n - (k == key) > 0]
    Path(plan.crash_note).write_text(json.dumps(ran), encoding="utf-8")


def _file_error(failure: str, what: str) -> BaseException:
    if what == "sqlite3.connect":
        return sqlite3.OperationalError("injected: unable to open database file")
    if failure == "permission":
        return PermissionError(errno.EACCES, f"injected: access refused ({what})")
    return OSError(errno.EIO, f"injected: I/O error ({what})")


# ── file steps ─────────────────────────────────────────────────────────────

_FILE_CALLS = ("replace", "rename", "unlink", "remove", "rmdir", "mkdir", "listdir", "stat", "lstat", "utime",
               "chmod")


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


def _os_open_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    """``os.open`` (``tempfile.mkstemp``, a lock file): a file step, and the
    descriptor remembered so a stream opened on it is counted too."""
    def hook(path: Any, *args: Any, **kwargs: Any) -> Any:
        if _PLAN:
            failure = _step("file", "os.open", path=path)
            if failure:
                raise _file_error(failure, "os.open")
        fd = real(path, *args, **kwargs)
        _FD_PATHS.pop(fd, None)
        if _PLAN and _active() is not None and _under(path, _active().root):
            _FD_PATHS[fd] = os.fsdecode(os.fspath(path))
        return fd
    return hook


def _os_close_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    """Retire the name before close makes its number available to another thread.

    On Linux an atomic write fsyncs a directory and closes its descriptor.
    A subprocess pipe may receive that number next. Its close is not a
    second close of a file under the operation's root.
    """
    def hook(fd: int) -> None:
        _FD_PATHS.pop(fd, None)
        real(fd)
    return hook


def _fd_hook(real: Callable[..., Any], what: str) -> Callable[..., Any]:
    def hook(fd: Any, *args: Any) -> Any:
        if _PLAN:
            failure = _step("file", what, pathless=True)
            if failure:
                raise _file_error(failure, what)
        return real(fd, *args)
    return hook


# ── streams: what is done with a file once it is open ───────────────────


def _writable(mode: Any) -> bool:
    return isinstance(mode, str) and any(flag in mode for flag in "wax+")


class _Stream:
    """A file opened under a case's folder: each read, write, flush and
    close a step of its own (the open's site is where it was opened). A
    flush and a close carry the handle's mode (``:w`` / ``:r``): closing a
    file that was only read changes nothing stored (recheck 10, R10-Q3)."""

    def __init__(self, real: Any, writable: bool) -> None:
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_mode", "w" if writable else "r")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._real, name, value)

    def __enter__(self) -> _Stream:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __iter__(self) -> _Stream:
        return self

    def __next__(self) -> Any:
        self._fail("read")
        return next(self._real)

    def _fail(self, what: str) -> str:
        if not _PLAN:
            return ""
        failure = _step("stream", what, pathless=True)
        if failure == "io_error" and not what.startswith("close"):
            raise OSError(errno.EIO, f"injected: I/O error ({what})")
        return failure

    def read(self, *args: Any) -> Any:
        self._fail("read")
        return self._real.read(*args)

    def readinto(self, buffer: Any) -> Any:
        self._fail("read")
        return self._real.readinto(buffer)

    def readline(self, *args: Any) -> Any:
        self._fail("read")
        return self._real.readline(*args)

    def readlines(self, *args: Any) -> Any:
        self._fail("read")
        return self._real.readlines(*args)

    def write(self, data: Any) -> Any:
        if self._fail("write") == "short_write":
            # Part of the bytes taken, the short count answered, nothing raised.
            return self._real.write(data[: len(data) // 2])
        return self._real.write(data)

    def writelines(self, lines: Any) -> Any:
        for line in lines:
            self.write(line)

    def flush(self) -> Any:
        self._fail(f"flush:{self._mode}")
        return self._real.flush()

    def close(self) -> Any:
        failure = self._fail(f"close:{self._mode}")
        self._real.close()  # a close that fails still lets the descriptor go
        if failure == "io_error":
            raise OSError(errno.EIO, "injected: I/O error (close)")


def _open_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    def hook(*args: Any, **kwargs: Any) -> Any:
        if not _PLAN:
            return real(*args, **kwargs)
        path = args[0] if args else kwargs.get("file")
        mode = args[1] if len(args) > 1 else kwargs.get("mode", "r")
        what = f"open:{'w' if _writable(mode) else 'r'}"  # the access, as a step (R10-Q3)
        if not isinstance(path, int):  # a descriptor's open was its os.open step
            failure = _step("file", what, path=path)
            if failure:
                raise _file_error(failure, what)
        handle = real(*args, **kwargs)
        plan = _active()
        if plan is not None and _under(path, plan.root):
            if isinstance(path, int):
                _FD_PATHS.pop(path, None)
            return _Stream(handle, _writable(mode))
        return handle
    hook.__wrapped__ = real  # type: ignore[attr-defined]
    return hook


# ── folder listings that fail part way ───────────────────────────────────


class _Listing:
    """``os.scandir``'s iterator: each entry taken a step of its own."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __iter__(self) -> _Listing:
        return self

    def __next__(self) -> Any:
        if _PLAN and _step("iterator", "os.scandir next", pathless=True):
            raise OSError(errno.EIO, "injected: I/O error while listing a folder")
        return next(self._real)

    def __enter__(self) -> _Listing:
        return self

    def __exit__(self, *exc: Any) -> None:
        self._real.close()

    def close(self) -> None:
        self._real.close()


def _scandir_hook(real: Callable[..., Any]) -> Callable[..., Any]:
    def hook(*args: Any, **kwargs: Any) -> Any:
        if not _PLAN:
            return real(*args, **kwargs)
        path = args[0] if args else kwargs.get("path", ".")
        failure = _step("file", "os.scandir", path=path)
        if failure:
            raise _file_error(failure, "os.scandir")
        listing = real(*args, **kwargs)
        plan = _active()
        return _Listing(listing) if plan is not None and _under(path, plan.root) else listing
    return hook


# ── processes ─────────────────────────────────────────────────────────────


def _process_hook(real: Callable[..., Any], what: str) -> Callable[..., Any]:
    """``subprocess.run``: not started; started and ending nonzero (a stand-in
    tool that says why); timed out (the real ``TimeoutExpired``, the child
    killed); or cut short part way -- the real tool run with half its input,
    or its output truncated -- ending nonzero."""
    def hook(*args: Any, **kwargs: Any) -> Any:
        failure = _step("process", what, pathless=True) if _PLAN else ""
        if not failure:
            return real(*args, **kwargs)
        _BUSY.on = True  # what the harness does here is not the operation's
        try:
            return _failed_process(real, failure, what, args, kwargs)
        finally:
            _BUSY.on = False
    return hook


def _failed_process(real: Callable[..., Any], failure: str, what: str, args: tuple, kwargs: dict) -> Any:
    """One process failure (``_process_hook``), the harness's own work uncounted."""
    cmd = list(args[0] if args else kwargs.pop("args"))
    kwargs.pop("args", None)
    if failure == "not_started":
        raise OSError(errno.ENOENT, f"injected: {what} could not start")
    plain = {k: v for k, v in kwargs.items() if k != "env"}
    if failure == "nonzero_exit":
        tool = [sys.executable, "-c", "import sys; sys.stderr.write('injected: the tool failed\\n'); sys.exit(3)"]
        return real(tool, **plain)
    if failure == "timeout":
        return real([sys.executable, "-c", "import time; time.sleep(120)"], **{**plain, "timeout": 1})
    # partial_output: the real tool, cut short part way.
    stdin, stdout = kwargs.get("stdin"), kwargs.get("stdout")
    if hasattr(stdin, "fileno") and hasattr(stdin, "name"):
        data = Path(stdin.name).read_bytes()
        with tempfile.TemporaryFile() as half:
            half.write(data[: len(data) // 2])
            half.seek(0)
            done = real(cmd, **{**kwargs, "stdin": half})
        return subprocess.CompletedProcess(cmd, done.returncode or 1, done.stdout,
                                           (done.stderr or b"") + b"injected: input cut short")
    done = real(cmd, **kwargs)
    if hasattr(stdout, "fileno"):
        stdout.flush()
        os.ftruncate(stdout.fileno(), os.fstat(stdout.fileno()).st_size // 2)
    return subprocess.CompletedProcess(cmd, 1, done.stdout, (done.stderr or b"") + b"injected: output cut short")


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
        if head.upper().startswith("ROLLBACK") and not head.upper().startswith("ROLLBACK TO"):
            _sqlite_rollback(self.connection, lambda: super(_CountedCursor, self).execute(sql, parameters))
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


def _sqlite_rollback(conn: sqlite3.Connection, rollback: Callable[[], Any]) -> None:
    failure = _step("rollback", "sqlite rollback", pathless=True) if _PLAN and conn.in_transaction else ""
    rollback()
    if failure == "rollback_error":
        raise sqlite3.OperationalError("injected: disk I/O error after the rollback")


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

    def rollback(self) -> None:  # type: ignore[override]
        _sqlite_rollback(self, super().rollback)

    def backup(self, target: Any, *, pages: int = -1, progress: Any = None, name: str = "main",
               sleep: float = 0.250) -> None:  # type: ignore[override]
        failure = _step("backup", "sqlite backup", pathless=True) if _PLAN else ""
        if failure == "driver_error":
            raise sqlite3.OperationalError("injected: disk I/O error (online backup)")
        if failure == "part_way":
            def stop(_status: int, _remaining: int, _total: int) -> None:
                raise sqlite3.OperationalError("injected: the online backup stopped part way")

            return super().backup(target, pages=1, progress=stop, name=name, sleep=0)
        return super().backup(target, pages=pages, progress=progress, name=name, sleep=sleep)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:  # type: ignore[override]
        if exc_type is None:
            self.commit()
            return False
        if self.in_transaction:
            self.rollback()
        return False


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


def _lose(conn: Any) -> bool:
    """End the server's side of *conn* for real (``pg_terminate_backend``
    from a session of the harness's own): the next statement meets a
    connection that is gone, as a crash or a network cut leaves it. Whether
    the server said it ended the session; a refusal leaves the fault
    undelivered (recheck 10, R10-Q1)."""
    pid = conn.info.backend_pid
    _BUSY.on = True
    try:
        admin = _ADMIN.get("conn")
        if admin is None or admin.closed:
            admin = _ADMIN["conn"] = _ADMIN["connect"](_ADMIN["dsn"], autocommit=True)
        # Waits (up to 10 s) until the session has ended.
        answer = _ADMIN["execute"](admin.cursor(), "SELECT pg_catalog.pg_terminate_backend(%s, 10000)", (pid,))
        row = answer.fetchone() if answer is not None else None
    finally:
        _BUSY.on = False
    ended = bool(row and row[0])
    if not ended:
        _delivery(False, "the server did not end the session")
    return ended


def _gone(call: Callable[[], Any], lost: type[BaseException], what: str) -> Any:
    """Run *call* on a connection whose session was ended: it must fail as a
    lost connection does -- the evidence the loss was delivered. One that
    succeeds leaves the fault undelivered, whatever the operation does next."""
    try:
        result = call()
    except lost:
        _delivery(True)
        raise
    _delivery(False, f"{what} ran on a session that should have ended")
    return result


def _psycopg_hooks() -> list[tuple[Any, str, Any]]:
    psycopg = pytest.importorskip("psycopg")
    pq = psycopg.pq
    real_execute = psycopg.Cursor.execute
    real_commit = psycopg.Connection.commit
    real_rollback = psycopg.Connection.rollback
    real_connect = psycopg.Connection.connect
    _ADMIN.setdefault("connect", real_connect)
    _ADMIN.setdefault("execute", real_execute)
    busy = (pq.TransactionStatus.INTRANS, pq.TransactionStatus.INERROR)

    def execute(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        failure = head = ""
        if _PLAN:
            head = "pg:" + _sql_head(query if isinstance(query, str) else getattr(query, "_obj", query))
            in_tx = self.connection.info.transaction_status in busy
            failure = _step("statement", head, pathless=True, in_transaction=in_tx)
            if failure == "driver_error":
                raise psycopg.OperationalError(f"injected: the server refused ({head})")
            if failure == "connection_lost":
                _lose(self.connection)
                return _gone(lambda: real_execute(self, query, *args, **kwargs), psycopg.OperationalError,
                             "the statement")
        result = real_execute(self, query, *args, **kwargs)
        if failure == "applied_then_lost":
            _lose(self.connection)
            # Meets the connection gone: the answer is lost.
            _gone(lambda: real_execute(self, "SELECT 1"), psycopg.OperationalError, "the next statement")
        return result

    def commit(self: Any) -> None:
        failure = ""
        if _PLAN:
            failure = _step("commit", "postgres commit", pathless=True,
                            in_transaction=self.info.transaction_status in busy)
        if failure == "rolled_back":
            real_rollback(self)
            raise psycopg.errors.SerializationFailure("injected: could not serialize; rolled back at commit")
        if failure == "connection_lost":
            _lose(self)
            return _gone(lambda: real_commit(self), psycopg.OperationalError, "the commit")
        real_commit(self)
        if failure == "uncertain":
            raise psycopg.OperationalError("injected: the connection was lost after the commit")

    def rollback(self: Any) -> None:
        failure = ""
        if _PLAN and self.info.transaction_status in busy:
            failure = _step("rollback", "postgres rollback", pathless=True)
        real_rollback(self)
        if failure == "rollback_error":
            raise psycopg.OperationalError("injected: the rollback's answer was lost")

    def connect(cls: Any, *args: Any, **kwargs: Any) -> Any:
        if _PLAN and _step("connect", "postgres connect", pathless=True):
            raise psycopg.OperationalError("injected: the server refused the connection")
        return real_connect.__func__(cls, *args, **kwargs)

    def module_connect(*args: Any, **kwargs: Any) -> Any:
        return connect(psycopg.Connection, *args, **kwargs)

    hooks: list[tuple[Any, str, Any]] = [
        (psycopg.Cursor, "execute", execute), (psycopg.Connection, "commit", commit),
        (psycopg.Connection, "rollback", rollback), (psycopg.Connection, "connect", classmethod(connect)),
        (psycopg, "connect", module_connect),
    ]
    try:
        import psycopg_pool
    except ImportError:
        return hooks
    real_getconn = psycopg_pool.ConnectionPool.getconn

    def getconn(self: Any, *args: Any, **kwargs: Any) -> Any:
        if _PLAN and _step("connect", "pool checkout", pathless=True):
            raise psycopg_pool.PoolTimeout("injected: no connection could be checked out")
        return real_getconn(self, *args, **kwargs)

    return [*hooks, (psycopg_pool.ConnectionPool, "getconn", getconn)]


@contextmanager
def installed(monkeypatch: Any, *, admin_dsn: str = "") -> Iterator[None]:
    """Every hook in place for one test (inert outside a run). *admin_dsn*:
    the database a connection-loss fault ends sessions through."""
    for name in _FILE_CALLS:
        monkeypatch.setattr(os, name, _file_hook(getattr(os, name), f"os.{name}"))
    monkeypatch.setattr(os, "open", _os_open_hook(os.open))
    monkeypatch.setattr(os, "close", _os_close_hook(os.close))
    monkeypatch.setattr(os, "scandir", _scandir_hook(os.scandir))
    monkeypatch.setattr(os, "fsync", _fd_hook(os.fsync, "os.fsync"))
    monkeypatch.setattr(os, "fstat", _fd_hook(os.fstat, "os.fstat"))
    opener = _open_hook(io.open)
    monkeypatch.setattr(io, "open", opener)
    monkeypatch.setattr(builtins, "open", opener)
    monkeypatch.setattr(sqlite3, "connect", _connect_hook(sqlite3.connect))
    monkeypatch.setattr(subprocess, "run", _process_hook(subprocess.run, "subprocess.run"))
    if admin_dsn:
        for owner, name, hook in _psycopg_hooks():
            monkeypatch.setattr(owner, name, hook)
    _ADMIN["dsn"] = admin_dsn
    try:
        yield
    finally:
        _PLAN.clear()
        _FD_PATHS.clear()
        admin = _ADMIN.pop("conn", None)
        if admin is not None:
            admin.close()


@contextmanager
def running(plan: Plan, phase: str = "run") -> Iterator[Plan]:
    _PLAN.append(plan)
    plan.phase = phase
    try:
        yield plan
    finally:
        _PLAN.remove(plan)


# ── the matrix ─────────────────────────────────────────────────────────────


@dataclass
class Row:
    """One cell: the operation, the faults, and what was found."""

    op: str
    backend: str
    step: str
    failure: str
    fired: bool
    error: str
    problems: list[str]
    kind: str = "injected"  # "baseline", "injected" (first fault), "after_error", "recovery"
    families: list[str] = field(default_factory=list)
    #: Reached its steps (``fired`` is reached AND delivered); and why a
    #: reached fault was not delivered.
    reached: bool | None = None
    undelivered: str = ""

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
    op: Operation, base: Path, *, backend: str, limit: int = 3000,
    only: Callable[[Key], bool] | None = None, first: Callable[[Key], bool] | None = None,
    prepared: Callable[[], None] | None = None,
) -> list[Row]:
    """Every step of *op* failed in turn, by each failure of its family.
    *only*: the steps a control narrows the whole matrix to; *first*: the
    steps this test fails first (a share of them; the undo and recovery
    steps each fault leads to are failed whatever their family);
    *prepared*: called once what every case starts from is made (a control
    plants its regression in the operation, not in the fixture)."""
    try:
        op.prepare(base)
        if prepared is not None:
            prepared()
        return _matrix_rows(op, base, backend=backend, limit=limit, only=only, first_only=first)
    finally:
        op.finish()


@contextmanager
def same_ids(seed: int) -> Iterator[None]:
    """Every ``uuid.uuid4()`` in one cell made in order, from *seed*: the
    case's rows and files are made, listed and paged in the same order in
    every cell, so a step first seen in one cell's error path is reached
    again in the cell that fails it (ids are unique: the seed is the cell's)."""
    import uuid

    real = uuid.uuid4
    counter = iter(range(1, 1 << 24))

    def made_in_order() -> uuid.UUID:
        # The cell's seed first, then the order made: every prefix of ten or
        # more hex digits (a tenant's, a database's, a backup's name) is unique.
        return uuid.UUID(int=((seed & 0xFFFF) << 112) | (next(counter) << 88) | 0x1234, version=4)

    uuid.uuid4 = made_in_order
    try:
        yield
    finally:
        uuid.uuid4 = real


def _cell(op: Operation, base: Path, root: str, n: int, faults: list[Fault]) -> tuple[Plan, Any, str, list[str]]:
    with same_ids(n):
        return _cell_run(op, base, root, n, faults)


def _cell_run(op: Operation, base: Path, root: str, n: int, faults: list[Fault]) -> tuple[Plan, Any, str, list[str]]:
    """Run one cell: the run (its faults), the invariants as it left the
    store, the retry. A retry fault fails the retry; the store must then
    still be safe, and a retry with no fault must succeed."""
    plan = Plan(faults=faults, root=root)
    case = op.case(base / f"c{n}")
    try:
        error: BaseException | None = None
        outcome = None
        with running(plan, "run"):
            try:
                outcome = op.run(case)
            except Exception as exc:  # noqa: BLE001 - the invariants judge it
                error = exc
        with checking():
            problems = op.after_failure(case, outcome, error)
        retry_faults = any(f.phase == "retry" for f in faults)
        with running(plan, "retry"):
            try:
                found = op.after_retry(case)
            except Exception as exc:  # noqa: BLE001 - a retry that raises is a finding
                found = [f"the retry raised {type(exc).__name__}: {exc}"]
        if retry_faults:
            # The retry itself was failed: what it says is expected; the store
            # it left must be safe, and the next retry must succeed.
            with checking():
                problems += [f"after a failed retry: {p}" for p in op.after_failure(case, None, None)]
            try:
                problems += op.after_retry(case)
            except Exception as exc:  # noqa: BLE001 - a retry that raises is a finding
                problems.append(f"the retry after a failed retry raised {type(exc).__name__}: {exc}")
        else:
            problems += found
    finally:
        op.close(case)
    return plan, outcome, "" if error is None else type(error).__name__, problems


def _planned(key: Key, count: int, in_tx: set[int]) -> list[tuple[int, str]]:
    """``(occurrence, failure)`` of every fault one step is given: a
    connection loss only at occurrences inside a transaction (sampled among
    them), every other failure at the sampled occurrences of all."""
    out: list[tuple[int, str]] = []
    inside = sorted(in_tx)
    for failure in failures_for(key, in_transaction=bool(inside)):
        if failure == "connection_lost":
            out += [(inside[n - 1], failure) for n in occurrences(len(inside))]
        else:
            out += [(nth, failure) for nth in occurrences(count)]
    return out


def _matrix_rows(
    op: Operation, base: Path, *, backend: str, limit: int, only: Callable[[Key], bool] | None,
    first_only: Callable[[Key], bool] | None = None,
) -> list[Row]:
    root = os.path.normcase(str(base.resolve())) + os.sep
    rows: list[Row] = []
    dry = Plan(root=root)
    with same_ids(0):
        case = op.case(base / "dry")
        try:
            with running(dry, "run"):
                outcome = op.run(case)
            with checking():
                problems = op.after_failure(case, outcome, None)
            with running(dry, "retry"):
                problems += op.after_retry(case)
            rows.append(Row(op.name, backend, "(no failure)", "", True, "", problems, kind="baseline"))
        finally:
            op.close(case)
    known = set(dry.seen["run"]) | set(dry.seen["retry"])

    def wanted(key: Key) -> bool:
        return only is None or only(key)

    first: list[Fault] = [
        Fault("run", key, nth, failure)
        for key, count in sorted(dry.seen["run"].items()) if wanted(key) and (first_only is None or first_only(key))
        for nth, failure in _planned(key, count, dry.in_tx_at["run"].get(key, set()))
    ]
    n = 0
    #: A step first seen on an error path -> the fault that led there, and how often it ran.
    undo: dict[Key, tuple[Fault, int, bool]] = {}
    recovery: dict[Key, tuple[Fault, int, bool]] = {}

    def over_limit(planned: int) -> bool:
        if n <= limit:
            return False
        rows.append(Row(op.name, backend, f"... {planned} cells planned, limit {limit}", "", False, "",
                        ["the matrix was cut at its limit"]))
        return True

    for fault in first:
        n += 1
        if over_limit(len(first)):
            return rows
        plan, _outcome, error, problems = _cell(op, base, root, n, [fault])
        rows.append(Row(op.name, backend, fault.label(), fault.failure, plan.fired, error, problems,
                        families=[fault.key[0]], reached=plan.reached, undelivered=_undelivered(plan)))
        for phase, found in (("run", undo), ("retry", recovery)):
            source = plan.after["run"] if phase == "run" else plan.seen["retry"]
            for key, count in source.items():
                if key not in known and key not in found and wanted(key) and not remade_by_the_pool(key):
                    found[key] = (fault, count, plan.in_tx_at[phase].get(key, set()))
    for phase, found, kind in (("run", undo, "after_error"), ("retry", recovery, "recovery")):
        for key, (cause, count, in_tx) in sorted(found.items()):
            for nth, failure in _planned(key, count, in_tx):
                n += 1
                if over_limit(n):
                    return rows
                lead = Fault(cause.phase, cause.key, cause.occurrence, cause.failure)
                second = Fault(phase, key, nth, failure)
                plan, _outcome, error, problems = _cell(op, base, root, n, [lead, second])
                rows.append(Row(op.name, backend, f"{lead.label()} [{lead.failure}], then {second.label()}",
                                failure, plan.fired, error, problems, kind=kind,
                                families=[lead.key[0], key[0]], reached=plan.reached,
                                undelivered=_undelivered(plan)))
    return rows


def _undelivered(plan: Plan) -> str:
    return "; ".join(f.undelivered or "not delivered" for f in plan.faults if f.fired and not f.delivered)


def summary(rows: list[Row]) -> dict[str, Any]:
    """What a matrix did, said apart: baseline runs; cells scheduled; cells
    whose faults all reached their step and were delivered (injected);
    cells whose fault never reached its step (unreachable) or reached it
    and was not delivered (undelivered) -- each of the last two a finding;
    and the families of step that got a real injection."""
    baseline = [r for r in rows if r.kind == "baseline"]
    planned = [r for r in rows if r.kind != "baseline"]
    injected = [r for r in planned if r.fired]
    unreachable = [r for r in planned if not r.fired and not r.reached]
    undelivered = [r for r in planned if not r.fired and r.reached]
    families = Counter(r.families[0] for r in injected if r.kind == "injected" and r.families)
    later = Counter(r.families[-1] for r in injected if r.kind != "injected" and r.families)
    return {
        "baseline": len(baseline), "scheduled": len(planned), "injected": len(injected),
        "unreachable": len(unreachable), "undelivered": len(undelivered),
        "after_error": sum(1 for r in injected if r.kind == "after_error"),
        "recovery": sum(1 for r in injected if r.kind == "recovery"),
        "families": dict(sorted(families.items())),
        "error_path_families": dict(sorted(later.items())),
    }


def table(rows: list[Row]) -> str:
    """The matrix as text: one line per cell."""
    lines = []
    for row in rows:
        mark = "ok  " if row.ok else "FAIL"
        reached = "" if row.fired else (f" (NOT DELIVERED: {row.undelivered})" if row.reached else " (NEVER FIRED)")
        error = f" -> {row.error}" if row.error else ""
        found = "" if row.ok else "  " + "; ".join(row.problems)
        lines.append(f"{mark} {row.op}/{row.backend} {row.step} [{row.failure}]{reached}{error}{found}")
    return "\n".join(lines)
