"""Windows' mandatory integrity labels on files and folders.

The primitives ``security/low_integrity`` and its setup step use: read a
path's level, read its own (explicit) label as SDDL so an undo can put it
back exactly, set or remove a label. Two labels are written:

- :data:`LOW_FOLDER` -- a folder Kazma's Low tool processes may write (and
  all it holds and all made in it);
- :data:`NO_READ_UP_FOLDER` / :data:`NO_READ_UP_FILE` -- Medium with the
  no-read-up policy: a Low process may neither read nor write it (Kazma's
  secrets: ``.env``, the vault, its data folder, the container engine's
  client keys). Without it a Low process of the same account reads anything
  its account may (review of 2 Dec 2026, H2: the files are owner-only, and
  the owner is the same account).

Setting a label needs WRITE_OWNER on the path; lowering one needs no
privilege. Windows only; elsewhere every reader answers "no label".
"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "LOW_FOLDER",
    "LOW_RID",
    "MEDIUM_RID",
    "NO_READ_UP_FILE",
    "NO_READ_UP_FOLDER",
    "explicit_label",
    "integrity_level",
    "is_low",
    "reads_up_refused",
    "set_label",
]

LOW_RID = 0x1000
MEDIUM_RID = 0x2000
#: Low, inherited by files and folders, no write up (``icacls
#: /setintegritylevel (OI)(CI)low`` writes the same).
LOW_FOLDER = "S:(ML;OICI;NW;;;LW)"
#: Medium, no read up, no write up, no execute up: a Low process may not
#: open it at all. Inherited (a folder) or not (a file).
NO_READ_UP_FOLDER = "S:(ML;OICI;NRNWNX;;;ME)"
NO_READ_UP_FILE = "S:(ML;;NRNWNX;;;ME)"

_SE_FILE_OBJECT = 1
_LABEL_SECURITY_INFORMATION = 0x10
_SYSTEM_MANDATORY_LABEL_ACE_TYPE = 0x11
_CONTAINER_INHERIT_ACE = 0x02
_INHERIT_ONLY_ACE = 0x08
_NO_READ_UP = 0x2
#: ``[^()]``, not ``[^)]``: linear on a run of "(" (the regex sweep, §69).
_ACE = re.compile(r"\(([^()]*)\)")


def _supported() -> bool:
    return sys.platform == "win32"


def _api():  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p]
    advapi.SetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetAce.restype = wintypes.BOOL
    advapi.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    advapi.GetSecurityDescriptorSacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL)]
    advapi.GetSecurityDescriptorSacl.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return ctypes, advapi, kernel


def _read(path: str | os.PathLike[str]):
    """``(ctypes, advapi, kernel, sacl, descriptor)``; the caller frees the
    descriptor. Raises OSError."""
    ctypes, advapi, kernel = _api()
    sacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    error = advapi.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _LABEL_SECURITY_INFORMATION,
                                         None, None, None, ctypes.byref(sacl), ctypes.byref(descriptor))
    if error:
        raise OSError(error, f"could not read the integrity label of {path}", str(path))
    return ctypes, advapi, kernel, sacl, descriptor


def _label_of(path: str | os.PathLike[str]) -> tuple[int | None, bool, int]:
    """``(level, inherited by new folders, policy)`` of the label that
    applies to *path*: level None when it has none (read as Medium)."""
    ctypes, advapi, kernel, sacl, descriptor = _read(path)
    try:
        if not sacl.value:
            return None, False, 0
        count = ctypes.cast(sacl.value + 4, ctypes.POINTER(ctypes.c_ushort)).contents.value
        for index in range(count):
            ace = ctypes.c_void_p()
            if not advapi.GetAce(sacl, index, ctypes.byref(ace)):
                continue
            kind, flags = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte * 2)).contents
            if kind != _SYSTEM_MANDATORY_LABEL_ACE_TYPE or flags & _INHERIT_ONLY_ACE:
                continue
            mask = ctypes.cast(ace.value + 4, ctypes.POINTER(ctypes.c_uint32)).contents.value
            sid = ace.value + 8  # ACE_HEADER (4) + ACCESS_MASK (4)
            subs = advapi.GetSidSubAuthorityCount(sid).contents.value
            rid = int(advapi.GetSidSubAuthority(sid, subs - 1).contents.value)
            return rid, bool(flags & _CONTAINER_INHERIT_ACE), int(mask)
        return None, False, 0
    finally:
        kernel.LocalFree(descriptor)


def integrity_level(path: str | os.PathLike[str]) -> int | None:
    """The level of the label that applies to *path* (None: none, which
    Windows reads as Medium). Raises OSError. None elsewhere than Windows."""
    if not _supported():
        return None
    return _label_of(path)[0]


def is_low(path: str | os.PathLike[str]) -> bool:
    """Whether a Low process may write in *path*: the folder (resolved: a
    junction or link names its target) is labelled Low or lower, or it does
    not exist yet and the nearest existing folder above it passes its Low
    label on to new folders. False when a label cannot be read."""
    if not _supported():
        return False
    from kazma_core.workspace.remote_paths import remote_path_reason

    if remote_path_reason(path):
        return False
    place = Path(os.path.realpath(os.path.abspath(path)))
    try:
        if place.exists():
            rid = _label_of(place)[0]
            return rid is not None and rid <= LOW_RID
        for above in place.parents:
            if above.exists():
                rid, inherits, _policy = _label_of(above)
                return rid is not None and rid <= LOW_RID and inherits
    except OSError:
        logger.warning("[integrity-labels] could not read the integrity label")
    return False


def reads_up_refused(path: str | os.PathLike[str]) -> bool:
    """Whether a Low process is refused a read of *path*: its label is above
    Low and carries the no-read-up policy. False when it cannot be read."""
    if not _supported():
        return False
    try:
        rid, _inherits, policy = _label_of(path)
    except OSError:
        logger.warning("[integrity-labels] could not read the integrity label")
        return False
    return rid is not None and rid > LOW_RID and bool(policy & _NO_READ_UP)


def explicit_label(path: str | os.PathLike[str]) -> str:
    """*path*'s own label (not one it inherits) as SDDL, ``""`` for none:
    what an undo puts back. Raises OSError."""
    if not _supported():
        return ""
    ctypes, advapi, kernel, _sacl, descriptor = _read(path)
    from ctypes import wintypes

    text = wintypes.LPWSTR()
    try:
        if not advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, _LABEL_SECURITY_INFORMATION, ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        sddl = str(text.value or "")
    finally:
        if text:
            kernel.LocalFree(text)
        kernel.LocalFree(descriptor)
    own = [ace for ace in _ACE.findall(sddl) if "ID" not in ace.split(";")[1]]
    return "S:" + "".join(f"({ace})" for ace in own) if own else ""


def set_label(path: str | os.PathLike[str], sddl: str) -> None:
    """Give *path* the label *sddl* (``""``: no label of its own, so it
    inherits its parent's). Propagates to what a folder holds. Raises OSError
    (Access is denied without WRITE_OWNER)."""
    if not _supported():
        raise OSError("integrity labels exist on Windows only")
    ctypes, advapi, kernel = _api()
    descriptor = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl or "S:", 1,
                                                                       ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        present = ctypes.c_int()
        defaulted = ctypes.c_int()
        sacl = ctypes.c_void_p()
        if not advapi.GetSecurityDescriptorSacl(descriptor, ctypes.byref(present), ctypes.byref(sacl),
                                                ctypes.byref(defaulted)):
            raise ctypes.WinError(ctypes.get_last_error())
        error = advapi.SetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _LABEL_SECURITY_INFORMATION,
                                             None, None, None, sacl)
        if error:
            raise OSError(error, f"could not set the integrity label of {path}", str(path))
    finally:
        kernel.LocalFree(descriptor)
