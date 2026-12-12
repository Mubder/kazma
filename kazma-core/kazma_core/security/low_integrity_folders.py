"""Which folders may be labelled Low for Kazma's tools (``security/low_integrity``).

A folder labelled Low is one every tool process may write; a label on a
folder is inherited by everything under it. So the rule is an allow-list,
and the review of 2 Dec 2026 (M4) found the deny list it replaces passed
Documents (PowerShell profiles), AppData, the Startup folder, WindowsApps (on
PATH), ``.ssh``, ``.docker``, the dev checkout's parent and other Kazma
installs.

:func:`folder_refusal` (``kazma setup integrity``): a folder may be labelled
only when it is the admin's projects folder (``workspace.home``,
``workspace/projects_folder``) or inside it, or the tool home root, and
none of these holds:

- a component of its path is a reparse point (a junction or a link: a label
  does not pass through one, and a link names another folder than it says);
- it is a drive's root, inside Kazma's install, one of its stores;
- it is or holds Kazma's install, its data folder, the interpreter, the
  account's home, a system folder; it is, holds or lies in a shell folder
  (Documents, Desktop, Downloads, AppData, Startup, Programs, OneDrive,
  Program Files, ProgramData, Public);
- it is or holds a folder on PATH (a program there would be found by
  processes at Kazma's own level);
- it is, holds or lies in a git checkout of Kazma (deploys come from one).

:func:`scratch_refusal` (each run's own temporary folder, labelled as the run
starts): a fresh ``kazma_*`` folder directly in the system's temporary
folder, no reparse point on its path, and none of Kazma's own folders.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["folder_refusal", "scratch_refusal"]

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

#: Shell folders, by their KNOWNFOLDERID, and whether a folder that lies in
#: one is refused too (True) or only one that is or holds it (False).
_KNOWN_FOLDERS: dict[str, tuple[str, bool]] = {
    "the account's home": ("{5E6C858F-0E22-4760-9AFE-EA3317B67173}", False),
    "Documents": ("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", True),
    "Desktop": ("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", True),
    "Downloads": ("{374DE290-123F-4565-9164-39C4925E467B}", True),
    "AppData (Roaming)": ("{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}", True),
    "AppData (Local)": ("{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}", True),
    "AppData (LocalLow)": ("{A520A1A4-1780-4FF6-BD18-167343C5AF16}", True),
    "Startup": ("{B97D20BB-F46A-4C97-BA10-5E3608430854}", True),
    "Programs": ("{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}", True),
    "OneDrive": ("{A52BBA46-E9E1-435F-B3D9-28DAA648C0F6}", True),
    "Windows": ("{F38BF404-1D43-42F2-9305-67DE0B28FC23}", True),
    "Program Files": ("{905E63B6-C1BF-494E-B29C-65B732D3D21A}", True),
    "Program Files (x86)": ("{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}", True),
    "ProgramData": ("{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}", True),
    "Public": ("{DFDF76A2-C82A-4D63-906A-5644AC457385}", True),
}

#: How far below a folder a Kazma checkout is looked for, and at most how
#: many folders are read: a folder too large to read is refused.
_CHECKOUT_DEPTH = 4
_CHECKOUT_SCAN_LIMIT = 50_000
_SKIP_WHEN_SCANNING = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".tox",
                                 ".mypy_cache", ".ruff_cache", ".pytest_cache", "site-packages"})


def _resolved(path: str | os.PathLike[str]) -> Path:
    return Path(os.path.abspath(Path(path).expanduser())).resolve()


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _under(path: Path, root: Path) -> bool:
    p, r = _key(path), _key(root)
    return p.startswith(r.rstrip("\\/") + os.sep)


def _same(path: Path, root: Path) -> bool:
    return _key(path) == _key(root)


def _relation(place: Path, root: Path) -> str | None:
    """``is``, ``holds`` (root lies in place) or ``in`` (place lies in root)."""
    if _same(place, root):
        return "is"
    if _under(root, place):
        return "holds"
    if _under(place, root):
        return "in"
    return None


def is_reparse_point(path: str | os.PathLike[str]) -> bool:
    """Whether *path* itself is a junction or a link (not followed). False
    when it does not exist; True when it cannot be read."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT) or os.path.islink(path)


def reparse_on_path(path: str | os.PathLike[str]) -> str | None:
    """The first component of *path* (from its drive down) that is a
    junction or a link, or None. Components that do not exist yet are not
    read."""
    place = Path(os.path.abspath(Path(path).expanduser()))
    parts = [place, *place.parents][::-1]
    for part in parts:
        if not os.path.lexists(part):
            return None
        if is_reparse_point(part):
            return str(part)
    return None


def _known_folders() -> list[tuple[str, Path, bool]]:
    """``(name, folder, lying in it is refused)`` for each shell folder this
    account has (Windows; elsewhere the home only)."""
    if sys.platform != "win32":
        return [("the account's home", Path.home(), False)]
    import ctypes
    import uuid
    from ctypes import wintypes

    shell = ctypes.WinDLL("shell32")
    ole = ctypes.WinDLL("ole32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE,
                                           ctypes.POINTER(ctypes.c_wchar_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    found: list[tuple[str, Path, bool]] = []
    for name, (guid, within) in _KNOWN_FOLDERS.items():
        out = ctypes.c_wchar_p()
        raw = uuid.UUID(guid).bytes_le
        if shell.SHGetKnownFolderPath(raw, 0, None, ctypes.byref(out)) == 0 and out.value:
            found.append((name, Path(out.value), within))
        if out:
            ole.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
    return found


def _path_entries() -> list[Path]:
    out: list[Path] = []
    for raw in (os.environ.get("PATH") or "").split(os.pathsep):
        raw = raw.strip().strip('"')
        if raw and os.path.isabs(raw):
            out.append(Path(raw))
    return out


def _is_kazma_checkout(folder: Path) -> bool:
    return (folder / ".git").exists() and (folder / "kazma-core" / "kazma_core" / "__init__.py").is_file()


def _kazma_checkout_near(place: Path) -> str | None:
    """A git checkout of Kazma that *place* is, lies in or holds (to
    :data:`_CHECKOUT_DEPTH`), or why it could not be told."""
    for folder in (place, *place.parents):
        if _is_kazma_checkout(folder):
            return f"{folder} is a git checkout of Kazma"
    level = [place]
    read = 0
    for _depth in range(_CHECKOUT_DEPTH):
        below: list[Path] = []
        for folder in level:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                read += 1
                if read > _CHECKOUT_SCAN_LIMIT:
                    return f"it holds more than {_CHECKOUT_SCAN_LIMIT} entries to check for a Kazma checkout"
                if entry.name in _SKIP_WHEN_SCANNING:
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                child = Path(entry.path)
                if _is_kazma_checkout(child):
                    return f"it holds {child}, a git checkout of Kazma"
                below.append(child)
        level = below
        if not level:
            break
    return None


def _hidden_home_folder(place: Path) -> Path | None:
    """The account's hidden folder (``~/.ssh``, ``~/.docker``, ``~/.aws`` ...)
    *place* is or lies in, or None."""
    home = Path(os.path.abspath(Path.home()))
    if not _under(place, home):
        return None
    first = Path(os.path.relpath(place, home)).parts[0]
    return home / first if first.startswith(".") else None


def _protected() -> list[tuple[str, Path, bool]]:
    """Kazma's own folders: ``(what, folder, lying in it is refused)``.
    A folder that is or holds one is always refused (a label is inherited)."""
    from kazma_core.paths import data_dir
    from kazma_core.store_registry import _install_code_roots, install_checkout_root

    out: list[tuple[str, Path, bool]] = []
    checkout = install_checkout_root()
    if checkout is not None:
        out.append(("Kazma's install", checkout, True))
    out.extend(("Kazma's code", root, True) for root in _install_code_roots())
    for prefix in {sys.prefix, sys.base_prefix, os.path.dirname(sys.executable)}:
        if prefix:
            out.append(("the interpreter", Path(prefix), True))
    out.append(("Kazma's data folder", data_dir(create=False), False))
    return out


def _deny(place: Path, *, shell_within: bool = True) -> str | None:
    """The deny rules every labelled folder meets."""
    from kazma_core.store_registry import is_in_install_tree, is_kazma_store

    if _same(place, Path(place.anchor)):
        return "it is a drive's root"
    if is_in_install_tree(place):
        return "it is inside Kazma's install"
    if is_kazma_store(place, write=True):
        return "it is one of Kazma's stores"
    for what, root, within in _protected():
        relation = _relation(place, root)
        if relation in ("is", "holds") or (relation == "in" and within):
            return f"it {'is' if relation == 'is' else 'holds' if relation == 'holds' else 'is inside'} {what} ({root})"
    for name, root, within in _known_folders():
        relation = _relation(place, root)
        if relation in ("is", "holds") or (relation == "in" and within and shell_within):
            return f"it {'is' if relation == 'is' else 'holds' if relation == 'holds' else 'is inside'} {name} ({root})"
    hidden = _hidden_home_folder(place)
    if hidden is not None:
        return f"it is or lies in {hidden}, a hidden folder of the account's (keys and tools' settings live there)"
    for entry in _path_entries():
        if _relation(place, entry) in ("is", "holds"):
            return f"it is or holds {entry}, a folder on PATH"
    return None


def folder_refusal(path: str | os.PathLike[str], *, allowed: Iterable[str | os.PathLike[str]] = ()) -> str | None:
    """Why ``kazma setup integrity`` may not label the folder *path* Low, or
    None. *allowed*: the roots a folder must be or lie in (the admin's
    projects folder; the tool home root is always allowed as itself).
    Blocking (the file system, the settings store)."""
    reparse = reparse_on_path(path)
    if reparse is not None:
        return f"{reparse} on its path is a junction or a link"
    try:
        place = _resolved(path)
    except (OSError, RuntimeError, ValueError) as exc:
        return f"it cannot be resolved ({type(exc).__name__})"
    from kazma_core.safety.post_hitl import tool_home_root

    try:
        tool_home = _resolved(tool_home_root())
        roots = [_resolved(root) for root in allowed]
        if _same(place, tool_home):
            return _deny(place, shell_within=False)
        inside = [root for root in roots if _same(place, root) or _under(place, root)]
        if not inside:
            shown = ", ".join(str(r) for r in roots) or "none is set"
            return f"it is outside the admin's projects folder ({shown})"
        for root in inside:  # the projects folder itself meets every rule
            reason = _deny(root)
            if reason is not None:
                return f"the projects folder {root}: {reason}"
        reason = _deny(place)
        if reason is not None:
            return reason
        return _kazma_checkout_near(place)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("[low_integrity] the folder rule could not be read for %s", path, exc_info=True)
        return f"Kazma's own folders could not be found ({type(exc).__name__})"


def scratch_refusal(path: str | os.PathLike[str]) -> str | None:
    """Why a run's own temporary folder may not be labelled Low, or None: it
    must be a ``kazma_*`` folder directly in the system's temporary folder,
    with no junction or link on its path, and none of Kazma's own folders.
    Blocking."""
    reparse = reparse_on_path(path)
    if reparse is not None:
        return f"{reparse} on its path is a junction or a link"
    try:
        place = _resolved(path)
        temp = _resolved(tempfile.gettempdir())
    except (OSError, RuntimeError, ValueError) as exc:
        return f"it cannot be resolved ({type(exc).__name__})"
    if not _same(place.parent, temp) or not place.name.startswith("kazma_"):
        return f"it is not a run's own folder in the system's temporary folder ({temp})"
    try:
        for what, root, within in _protected():
            relation = _relation(place, root)
            if relation in ("is", "holds") or (relation == "in" and within):
                return f"it is or touches {what} ({root})"
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("[low_integrity] Kazma's own folders could not be found", exc_info=True)
        return f"Kazma's own folders could not be found ({type(exc).__name__})"
    return None
