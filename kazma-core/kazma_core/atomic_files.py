"""Write a file whole or not at all (2026-11, FA-144).

A backup's or a bundle's ``manifest.json`` is what says what it holds and
what it checks against: a restore, ``verify`` and retention read it. It was
written in place with ``write_text``, so a crash or a full disk during the
write left a truncated manifest -- a backup that no longer verifies, or one
that reads as something else. :func:`atomic_write_text` writes a temporary
file beside the target, flushes it to disk and renames it over the target,
so a reader finds the old file or the new one. ``tests/test_atomic_manifests.py``
holds every manifest write to it.

The other side (2026-12-05, §39): on Windows, a reader that opens the file
while another process renames a new one over it gets ``PermissionError``
(the sharing violation of a rename in flight). :func:`read_shared_text`
waits that out, a few tries over about a second, as the guard's writer
retries its rename. A file that stays locked, or is missing, still fails.
``tests/test_guard_files_read_through_replace.py`` holds every reader of
the guard's files to it.

And the writer's side (2026-12-06, §39): the rename itself fails at once
with ``PermissionError`` while a reader holds the target open.
:func:`replace_shared` retries it as the guard's own ``_write_json_atomic``
does (20 tries, 50 ms apart); :func:`atomic_write_bytes` renames through it,
and so does every writer of a guard file (the same test file's gate).
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

__all__ = ["atomic_write_bytes", "atomic_write_text", "read_shared_text", "replace_shared"]

#: Tries, and the wait between them, for a read that meets a rename in flight.
_SHARED_READ_TRIES = 20
_SHARED_READ_WAIT_S = 0.05


def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> None:
    """Replace *path* with *text*: the old content or the new, never a part."""
    atomic_write_bytes(path, text.encode(encoding))


def atomic_write_bytes(path: Path | str, data: bytes) -> None:
    """Replace *path* with *data*: the old content or the new, never a part.
    A write that took part of the bytes without raising is a failure, never
    renamed into place (recheck 9 of the documents audit)."""
    target = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            if fh.write(data) != len(data):
                raise OSError(f"a write of {target.name} took part of its bytes")
            fh.flush()
            os.fsync(fh.fileno())
        if os.stat(tmp).st_size != len(data):
            raise OSError(f"the new {target.name} does not hold what was written")
        replace_shared(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if os.name != "nt":
        # The rename itself reaches the disk with its folder's entry.
        try:
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)


def replace_shared(src: Path | str, dst: Path | str, *, wait_s: float | None = None) -> None:
    """Rename *src* over *dst*, waiting out a reader that holds *dst* open.

    Only ``PermissionError`` is retried (Windows' answer while another
    process has the target open); any other error is raised at once, and a
    target still held after the last try raises its ``PermissionError``.
    *src* is the caller's to remove on failure.
    """
    pause = _SHARED_READ_WAIT_S if wait_s is None else wait_s
    for attempt in range(_SHARED_READ_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _SHARED_READ_TRIES - 1:
                raise
            time.sleep(pause)


def read_shared_text(path: Path | str, *, encoding: str = "utf-8", wait_s: float | None = None) -> str:
    """*path*'s text, waiting out another process's rename over it.

    Only ``PermissionError`` is retried (Windows' answer while a replace is in
    flight); a missing file or any other error is raised at once, and a file
    still locked after the last try raises its ``PermissionError``.
    """
    pause = _SHARED_READ_WAIT_S if wait_s is None else wait_s
    target = Path(path)
    for attempt in range(_SHARED_READ_TRIES):
        try:
            return target.read_text(encoding=encoding)
        except PermissionError:
            if attempt == _SHARED_READ_TRIES - 1:
                raise
            time.sleep(pause)
    raise AssertionError("unreachable")  # the loop returns or raises
