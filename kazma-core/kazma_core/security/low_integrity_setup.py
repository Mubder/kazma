"""``kazma setup integrity``: label the folders tools write in Low, and undo it.

Tools run at Windows' Low integrity level while ``security.tool_integrity``
is on (:mod:`kazma_core.security.low_integrity`); Windows then lets them
write only in folders labelled Low. This step labels, with ``icacls <folder>
/setintegritylevel (OI)(CI)low`` (inherited by what each holds and what is
made in it):

- every configured workspace folder (each space's rows and the active one);
- the tool home (``<temp>/kazma-tool-home``: each workspace's HOME, caches
  and TEMP for ``shell_exec``).

Each run's own temporary folder is made later, directly in the system's
temporary folder: the runner labels it as the run starts
(``low_integrity.low_command``'s *scratch*), and the system's temporary
folder itself is never labelled (every other program's files are there).

A folder :func:`low_integrity.folder_refusal` names is never labelled: one
inside Kazma's install, a store, or one that holds the install, the data
folder, the interpreter, the account's home or a system folder (a label is
inherited downward). The labelled list is recorded under
``security.tool_integrity_folders`` so the undo and the security report
know it. The undo turns the switch off first, then restores Medium on each
recorded folder (``(OI)(CI)medium``); a file a Low process made keeps its own
Low label, which only leaves it as writable as it was. No account, service,
policy or registry setting is made, so nothing else needs removing.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kazma_core.security import low_integrity as li
from kazma_core.security.low_integrity import TOOL_INTEGRITY_FOLDERS_KEY, TOOL_INTEGRITY_KEY

logger = logging.getLogger(__name__)

__all__ = ["FolderPlan", "label_folders", "plan", "set_switch", "undo"]


@dataclass
class FolderPlan:
    """One folder setup would label: why it may not be, and whether it is Low now."""

    path: Path
    role: str  # workspace | tool_home
    refusal: str | None
    low_now: bool


def _workspace_roots() -> list[Path]:
    """Every configured workspace folder: each space's rows and the one in
    use. Blocking (the workspace store)."""
    from kazma_core.stores.workspaces import get_workspace_store
    from kazma_core.workspace.binding import resolve_active_root

    roots: list[Path] = []
    for _space, root in get_workspace_store().roots_by_space():
        if root:
            roots.append(Path(root))
    roots.append(Path(resolve_active_root()))
    return roots


def plan() -> list[FolderPlan]:
    """The folders setup labels, each with its refusal (None: it may be
    labelled) and its label now. Blocking."""
    from kazma_core.safety.post_hitl import tool_home_root

    wanted: list[tuple[Path, str]] = [(root, "workspace") for root in _workspace_roots()]
    wanted.append((tool_home_root(), "tool_home"))
    seen: set[str] = set()
    out: list[FolderPlan] = []
    for path, role in wanted:
        try:
            place = Path(os.path.abspath(path)).resolve()
        except (OSError, RuntimeError, ValueError):
            place = Path(os.path.abspath(path))
        key = os.path.normcase(str(place))
        if key in seen:
            continue
        seen.add(key)
        refusal = li.folder_refusal(place)
        if refusal is None and role == "workspace" and not place.is_dir():
            refusal = "it does not exist"
        out.append(FolderPlan(place, role, refusal, li.is_low(place) if place.exists() else False))
    return out


Run = Callable[..., subprocess.CompletedProcess]


def _icacls(folder: Path, level: str, run: Run) -> tuple[bool, str]:
    done = run(["icacls", str(folder), "/setintegritylevel", f"(OI)(CI){level}"],
               capture_output=True, text=True, timeout=600, check=False)
    return done.returncode == 0, _last_line(done)


def _last_line(done: subprocess.CompletedProcess) -> str:
    detail = ((done.stdout or "") + (done.stderr or "")).strip().splitlines()
    return detail[-1] if detail else f"exit {done.returncode}"


# Setting a label needs WRITE_OWNER on the folder. In the profile the account
# has Full control; on another drive whose root keeps Windows' default ACL
# (Authenticated Users: Modify) the folder's owner has only READ_CONTROL and
# WRITE_DAC (the trial on G:, 2 Dec 2026: icacls answered "Access is denied").
# As its owner the account may grant itself WRITE_OWNER there: setup does,
# only on a folder the account owns where it holds no explicit entry of its
# own, and the undo removes exactly that entry.
_WRITE_OWNER = 0x00080000
_OI_CI = 0x01 | 0x02
_INHERITED_ACE = 0x10


def _account_sid() -> str:
    """This process's account as a string SID (Windows only)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        need = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(need))  # TokenUser
        buf = ctypes.create_string_buffer(need.value)
        if not advapi.GetTokenInformation(token, 1, buf, need.value, ctypes.byref(need)):
            raise ctypes.WinError(ctypes.get_last_error())
        text = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(buf).value, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return str(text.value)
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.CloseHandle(token)


def _ownership(folder: Path) -> tuple[str, list[tuple[int, int]]]:
    """``(owner SID, [(mask, flags)] of the account's own explicit allow
    entries)`` of *folder*. Raises OSError."""
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]

    def text(sid: int) -> str:
        out = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return str(out.value)
        finally:
            kernel.LocalFree(out)

    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    error = advapi.GetNamedSecurityInfoW(str(folder), 1, 0x1 | 0x4, ctypes.byref(owner), None,
                                         ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if error:
        raise OSError(error, f"could not read who owns {folder}", str(folder))
    try:
        me = _account_sid()
        own: list[tuple[int, int]] = []
        count = ctypes.cast(dacl.value + 4, ctypes.POINTER(ctypes.c_ushort)).contents.value if dacl.value else 0
        for index in range(count):
            ace = ctypes.c_void_p()
            if not advapi.GetAce(dacl, index, ctypes.byref(ace)):
                continue
            kind, flags = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte * 2)).contents
            if kind != 0 or flags & _INHERITED_ACE:  # ACCESS_ALLOWED_ACE_TYPE, explicit only
                continue
            if text(ace.value + 8) == me:
                mask = ctypes.cast(ace.value + 4, ctypes.POINTER(wintypes.DWORD)).contents.value
                own.append((int(mask), int(flags)))
        return text(owner.value), own
    finally:
        kernel.LocalFree(descriptor)


def _grant_write_owner(folder: Path, run: Run) -> str | None:
    """Grant this account WRITE_OWNER on *folder* and what it holds, when it
    owns the folder and has no explicit entry there. None when granted, or
    why not."""
    try:
        owner, own = _ownership(folder)
        me = _account_sid()
    except OSError as exc:
        return f"its owner could not be read ({exc})"
    if owner != me:
        return "it is not this account's folder; ask its owner to label it"
    if own:
        return "this account has its own entry there; give it Full control, then run setup again"
    done = run(["icacls", str(folder), "/grant", f"*{me}:(OI)(CI)(WO)"],
               capture_output=True, text=True, timeout=600, check=False)
    return None if done.returncode == 0 else f"the right to label it could not be added ({_last_line(done)})"


def _drop_write_owner(folder: Path, run: Run) -> str:
    """Remove the entry :func:`_grant_write_owner` added, when it is still
    the account's only explicit entry there; what was done."""
    try:
        _owner, own = _ownership(folder)
        me = _account_sid()
    except OSError as exc:
        return f"the right to label it was left (its entries could not be read: {exc})"
    if own != [(_WRITE_OWNER, _OI_CI)]:
        return ""
    done = run(["icacls", str(folder), "/remove:g", f"*{me}"],
               capture_output=True, text=True, timeout=600, check=False)
    return ("the right to label it was removed" if done.returncode == 0
            else f"the right to label it could not be removed ({_last_line(done)})")


def _record(update: Callable[[list[str]], list[str]]) -> list[str]:
    from kazma_core.config_store import get_config_store

    def change(current: object) -> list[str]:
        held = [str(v) for v in current if isinstance(v, str)] if isinstance(current, list) else []
        return li.validate_folders(update(held))

    return get_config_store().atomic_update(TOOL_INTEGRITY_FOLDERS_KEY, change, category="security")


def label_folders(folders: list[FolderPlan], *, run: Run = subprocess.run) -> list[tuple[Path, bool, str]]:
    """Label each folder *folders* allows Low (the tool home is made when
    missing), check the label reads back, and record those that do.
    ``(folder, labelled, detail)`` per folder. Blocking; Windows only."""
    if not li.supported():
        raise OSError("integrity labels exist on Windows only")
    results: list[tuple[Path, bool, str]] = []
    for item in folders:
        if item.refusal is not None:
            results.append((item.path, False, item.refusal))
            continue
        if item.role == "tool_home":
            item.path.mkdir(parents=True, exist_ok=True)
        refusal = li.folder_refusal(item.path)  # asked again right before the change
        if refusal is not None:
            results.append((item.path, False, refusal))
            continue
        ok, detail = _icacls(item.path, "low", run)
        if not ok:
            refused = _grant_write_owner(item.path, run)
            if refused is None:
                ok, detail = _icacls(item.path, "low", run)
                detail = f"{detail} (this account was given the right to label it: WRITE_OWNER)"
            else:
                detail = f"{detail}; {refused}"
        ok = ok and li.is_low(item.path)
        results.append((item.path, ok, detail if ok else f"not labelled: {detail}"))
    done = [str(path) for path, ok, _ in results if ok]
    if done:
        _record(lambda held: held + [p for p in done if p not in held])
    return results


def set_switch(on: bool) -> None:
    """Turn ``security.tool_integrity`` on or off (blocking). The server
    reads it within its settings cache's time (15 s)."""
    from kazma_core.config_store import get_config_store

    get_config_store().set(TOOL_INTEGRITY_KEY, bool(on), category="security")


def undo(*, run: Run = subprocess.run) -> list[tuple[Path, bool, str]]:
    """Turn the switch off, then restore Medium on every recorded folder
    and drop it from the record. ``(folder, restored, detail)`` per folder;
    one that is gone is dropped too. Blocking; Windows only."""
    if not li.supported():
        raise OSError("integrity labels exist on Windows only")
    set_switch(False)
    results: list[tuple[Path, bool, str]] = []
    for raw in li.recorded_folders():
        folder = Path(raw)
        if not folder.exists():
            results.append((folder, True, "gone"))
            continue
        ok, detail = _icacls(folder, "medium", run)
        level = li.integrity_level(folder)
        ok = ok and level is not None and level >= li.MEDIUM_RID
        if ok:
            dropped = _drop_write_owner(folder, run)
            detail = f"{detail}; {dropped}" if dropped else detail
        results.append((folder, ok, detail))
    restored = {str(path) for path, ok, _ in results if ok}
    _record(lambda held: [p for p in held if p not in restored])
    return results
