"""The other names of a file: a hard link is the same file under a second name.

Resolving a path follows symbolic links and junctions, never a hard link: a
hard link IS the file, with a second name in another folder. Until 2026-12
"is this one of Kazma's own files?" (``store_registry``) judged a file by
the one name it was asked about, so a hard link made in the workspace to
``vault.db``, the install's ``.env`` or a store opened through ``file_read``
as an ordinary file (a probe proved the read). A file with more than one
name is judged by every name it has.

Windows lists a file's names itself (``FindFirstFileNameW``). Elsewhere the
names are found by an index of the multiply-linked files under the folders
the caller names, on the asked file's device (a hard link never crosses one),
kept for a minute. An index cut short by its budget says so: the caller
decides what an unknown means.

Standard library only: ``store_registry`` imports this.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Iterable, Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["LinkRoot", "forget_indexes", "link_count", "other_names"]

#: A folder to look in for the other names (POSIX), and whether to look
#: below its own files.
LinkRoot = tuple[Path, bool]

#: How many entries one index may look at before it stops, incomplete.
INDEX_BUDGET = 200_000

#: How long an index is reused (seconds).
_INDEX_TTL_S = 60.0

_lock = threading.Lock()
_indexes: dict[tuple[tuple[str, bool], ...], tuple[float, dict[tuple[int, int], list[Path]], bool]] = {}


def link_count(path: str | os.PathLike[str]) -> int:
    """How many names the file at *path* has (1 for an ordinary file, 0 when
    it cannot be read: no file, a folder, no access)."""
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return 0
    if not os.path.isfile(path):
        return 0
    return int(info.st_nlink)


def other_names(path: Path, roots: Sequence[LinkRoot] = ()) -> tuple[list[Path], bool]:
    """``(names, complete)``: the file's names other than *path*, and whether
    that is all of them. An ordinary file (one name) is ``([], True)``.

    On Windows every name, from the file system. Elsewhere the names under
    *roots* only (the caller names the folders whose files it asks about), and
    ``complete`` is False when the index stopped at its budget before it had
    seen every folder on the file's device.
    """
    count = link_count(path)
    if count <= 1:
        return [], True
    if sys.platform == "win32":
        names = _windows_names(path)
        if names is not None:
            mine = os.path.normcase(str(path))
            return [n for n in names if os.path.normcase(str(n)) != mine], True
    return _names_from_index(path, roots, count)


# ── Windows ────────────────────────────────────────────────────────────────


def _windows_names(path: Path) -> list[Path] | None:
    """Every name of *path* (``FindFirstFileNameW``), or None when the file
    system cannot list them (the index is used instead)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    find_first = kernel32.FindFirstFileNameW
    find_first.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR]
    find_first.restype = wintypes.HANDLE
    find_next = kernel32.FindNextFileNameW
    find_next.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR]
    find_next.restype = wintypes.BOOL
    find_close = kernel32.FindClose
    find_close.argtypes = [wintypes.HANDLE]
    volume_of = kernel32.GetVolumePathNameW
    volume_of.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    volume_of.restype = wintypes.BOOL

    size = 32_768
    volume = ctypes.create_unicode_buffer(size)
    if not volume_of(str(path), volume, size):
        return None
    base = volume.value.rstrip("\\/")
    buffer = ctypes.create_unicode_buffer(size)
    length = wintypes.DWORD(size)
    invalid = wintypes.HANDLE(-1).value
    handle = find_first(str(path), 0, ctypes.byref(length), buffer)
    if handle is None or handle == invalid:
        return None
    names: list[Path] = []
    try:
        while True:
            names.append(Path(base + buffer.value))
            length = wintypes.DWORD(size)
            if not find_next(handle, ctypes.byref(length), buffer):
                break
    finally:
        find_close(handle)
    return names


# ── elsewhere: an index of the multiply-linked files under the roots ───────


def _names_from_index(path: Path, roots: Sequence[LinkRoot], count: int) -> tuple[list[Path], bool]:
    try:
        info = os.stat(path)
    except OSError:
        return [], True
    here = [(root, deep) for root, deep in roots if _device_of(root) == info.st_dev]
    if not here:
        return [], True  # a hard link never leaves its device
    index, complete = _index(here)
    mine = os.path.normcase(os.path.abspath(path))
    names = [n for n in index.get((info.st_dev, info.st_ino), [])
             if os.path.normcase(os.path.abspath(n)) != mine]
    # Every other name seen: complete whatever the budget did.
    return names, complete or len(names) >= count - 1


def _device_of(root: Path) -> int | None:
    try:
        return os.stat(root).st_dev
    except OSError:
        return None


def _index(roots: Iterable[LinkRoot]) -> tuple[dict[tuple[int, int], list[Path]], bool]:
    key = tuple(sorted((str(root), deep) for root, deep in roots))
    now = time.monotonic()
    with _lock:
        kept = _indexes.get(key)
        if kept is not None and now - kept[0] < _INDEX_TTL_S:
            return kept[1], kept[2]
    index: dict[tuple[int, int], list[Path]] = {}
    seen = 0
    complete = True
    for root, deep in key:
        seen, finished = _add_root(Path(root), deep, index, seen)
        if not finished:
            complete = False
            logger.warning(
                "[hard_links] stopped indexing %s after %d entries: a multiply-linked file on its "
                "device is judged as Kazma's own", root, seen,
            )
            break
    with _lock:
        _indexes[key] = (now, index, complete)
    return index, complete


def _add_root(root: Path, deep: bool, index: dict[tuple[int, int], list[Path]], seen: int) -> tuple[int, bool]:
    """Add the multiply-linked files under *root* to *index*; ``(seen, finished)``."""
    if root.is_file():
        _add_file(root, index)
        return seen + 1, True
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            seen += 1
            _add_file(Path(dirpath) / name, index)
        if not deep:
            dirnames[:] = []
        else:
            # Never through a symbolic link: its files are another tree's.
            dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
            seen += len(dirnames)
        if seen >= INDEX_BUDGET:
            return seen, False
    return seen, True


def _add_file(path: Path, index: dict[tuple[int, int], list[Path]]) -> None:
    try:
        info = os.lstat(path)
    except OSError:
        return
    if info.st_nlink > 1 and not os.path.islink(path):
        index.setdefault((info.st_dev, info.st_ino), []).append(path)


def forget_indexes() -> None:
    """Drop every kept index (tests; a fresh look after a folder changed)."""
    with _lock:
        _indexes.clear()
