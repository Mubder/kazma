"""``kazma setup integrity``: label what Kazma's Low tools may write and what
they may not read, and undo exactly that.

Tools run at Windows' Low integrity level while ``security.tool_integrity``
is on and this machine's marker is armed
(:mod:`kazma_core.security.low_integrity`). This step:

- labels Low, with ``icacls <folder> /setintegritylevel (OI)(CI)low``
  (inherited by what each holds and what is made in it), the admin's
  projects folder (``workspace.home``) and the tool home
  (``<temp>/kazma-tool-home``). A workspace row inside the projects folder is
  covered by it; one outside it is refused and shown with its space. The
  allow-list is :func:`low_integrity_folders.folder_refusal`;
- labels no-read-up (Medium, ``NR NW NX``: a Low process may not open it)
  Kazma's data folder, each secret file the store registry names
  (``store_registry.install_secret_files``: ``.env``, tokens, the restic
  password) and the container engine's client keys. Kazma's own processes,
  at Medium, read them as before;
- records each change in the marker (``security/low_integrity_marker``)
  with what the path held before, written after each one, so ``--undo``
  restores exactly that, even after a stop part way.

On a drive whose root keeps Windows' default access list the folder's owner
has no WRITE_OWNER, which a label needs (the trial on G:, 2 Dec 2026): setup
grants it on a path the account owns where the account has no entry of its
own, records the grant, and removes it at once when the label still fails;
the undo removes exactly the grants it recorded.

Each run's own temporary folder is labelled by the runner as it starts; the
system's temporary folder itself is never labelled. No account, service,
policy or registry setting is made.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kazma_core.security import integrity_labels as il
from kazma_core.security import low_integrity as li
from kazma_core.security import low_integrity_marker as lm
from kazma_core.security.low_integrity import TOOL_INTEGRITY_KEY
from kazma_core.security.low_integrity_folders import folder_refusal, reparse_on_path

logger = logging.getLogger(__name__)

__all__ = ["Target", "apply", "plan", "set_switch", "undo"]

Run = Callable[..., subprocess.CompletedProcess]


@dataclass
class Target:
    """One path setup would label: its role, its space (``""``: the
    install's own), why it may not be labelled, and its state now."""

    path: Path
    role: str  # projects | workspace | tool_home | secret_folder | secret_file
    space: str
    refusal: str | None
    state: str

    @property
    def labels(self) -> bool:
        """Whether setup changes this path (a workspace row inside the
        projects folder is covered by the folder's own label)."""
        return self.refusal is None and self.state in ("to label", "to protect")

    @property
    def secret(self) -> bool:
        return self.role.startswith("secret")


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _inside(path: Path, root: Path) -> bool:
    p, r = _key(path), _key(root)
    return p == r or p.startswith(r.rstrip("\\/") + os.sep)


def _projects_root() -> Path:
    from kazma_core.workspace.projects_folder import projects_folder

    return Path(projects_folder(space=False))


def _workspace_rows() -> list[tuple[str, Path]]:
    """``(space, folder)`` of every workspace row and the one in use.
    Blocking (the workspace store)."""
    from kazma_core.stores.workspaces import get_workspace_store
    from kazma_core.workspace.binding import resolve_active_root

    rows = [(space or "", Path(root)) for space, root in get_workspace_store().roots_by_space() if root]
    rows.append(("", Path(resolve_active_root())))
    return rows


def _secret_targets() -> list[tuple[Path, bool]]:
    """``(path, is a folder)`` of what Low tools must not read: the data
    folder, every secret file the registry names outside it, and the
    container engine's client keys. Only paths that exist."""
    from kazma_core.paths import data_dir
    from kazma_core.store_registry import install_secret_files

    out: list[tuple[Path, bool]] = []
    data = Path(os.path.abspath(data_dir(create=False)))
    if data.is_dir():
        out.append((data, True))
    for path in install_secret_files():
        path = Path(os.path.abspath(path))
        if path.is_file() and not _inside(path, data):
            out.append((path, False))
    try:
        from kazma_core.container_engine_setup import _client_dir

        client = Path(os.path.abspath(_client_dir()))
        if client.is_dir():
            out.append((client, True))
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("[low_integrity] no container engine client folder here", exc_info=True)
    return out


def _secret_refusal(path: Path) -> str | None:
    """Why a secret path may not be labelled no-read-up: a junction or link
    on its path, or it is Kazma's install folder itself (its code must stay
    readable to the tools' interpreter)."""
    reparse = reparse_on_path(path)
    if reparse is not None:
        return f"{reparse} on its path is a junction or a link"
    from kazma_core.store_registry import install_checkout_root

    checkout = install_checkout_root()
    if checkout is not None and _key(path) == _key(checkout):
        return "it is Kazma's install folder: its code must stay readable"
    return None


def plan() -> list[Target]:
    """What setup labels, each with its refusal (None: it may be labelled)
    and its state now. Blocking."""
    from kazma_core.safety.post_hitl import tool_home_root

    root = _projects_root()
    out: list[Target] = []
    seen: set[str] = set()

    def add(path: Path, role: str, space: str, refusal: str | None, state: str) -> None:
        key = _key(path)
        if key in seen:
            return
        seen.add(key)
        out.append(Target(Path(os.path.abspath(path)), role, space, refusal, state))

    root_refusal = folder_refusal(root, allowed=[root])
    if root_refusal is None and not root.is_dir():
        root_refusal = "it does not exist (choose it with kazma setup workspace)"
    add(root, "projects", "", root_refusal,
        "Low already" if root_refusal is None and li.is_low(root) else "to label")
    for space, folder in _workspace_rows():
        if _inside(folder, root):
            add(folder, "workspace", space, root_refusal, "covered by the projects folder")
        else:
            add(folder, "workspace", space, folder_refusal(folder, allowed=[root]), "to label")
    home = tool_home_root()
    home_refusal = folder_refusal(home, allowed=[root])
    add(home, "tool_home", "", home_refusal,
        "Low already" if home_refusal is None and home.is_dir() and li.is_low(home) else "to label")
    for path, folder in _secret_targets():
        refusal = _secret_refusal(path)
        done = refusal is None and il.reads_up_refused(path)
        add(path, "secret_folder" if folder else "secret_file", "", refusal,
            "protected already" if done else "to protect")
    return out


# ── Labelling, with the grant a label needs ─────────────────────────────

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
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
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


def _ownership(path: Path) -> tuple[str, list[tuple[int, int]]]:
    """``(owner SID, [(mask, flags)] of the account's own explicit allow
    entries)`` of *path*. Raises OSError."""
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
    error = advapi.GetNamedSecurityInfoW(str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None,
                                         ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if error:
        raise OSError(error, f"could not read who owns {path}", str(path))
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


def _last_line(done: subprocess.CompletedProcess) -> str:
    detail = ((done.stdout or "") + (done.stderr or "")).strip().splitlines()
    return detail[-1] if detail else f"exit {done.returncode}"


def _record(marker: lm.Marker, change: lm.Change) -> None:
    marker.journal.append(change)
    lm.write(marker)


def _forget(marker: lm.Marker, change: lm.Change) -> None:
    marker.journal = [c for c in marker.journal if c is not change]
    lm.write(marker)


def _grant_write_owner(path: Path, marker: lm.Marker, run: Run) -> lm.Change | str:
    """Grant this account WRITE_OWNER on *path* (and what a folder holds),
    when it owns the path and has no entry of its own there; the recorded
    change, or why not."""
    try:
        owner, own = _ownership(path)
        me = _account_sid()
    except OSError as exc:
        return f"its owner could not be read ({exc})"
    if owner != me:
        return "it is not this account's; ask its owner to label it"
    if own:
        return "this account has its own entry there; give it Full control, then run setup again"
    rights = "(OI)(CI)(WO)" if path.is_dir() else "(WO)"
    change = lm.Change(str(path), "grant", before="")
    _record(marker, change)  # recorded before it is made: an interrupted run still undoes it
    done = run(["icacls", str(path), "/grant", f"*{me}:{rights}"],
               capture_output=True, text=True, timeout=600, check=False)
    if done.returncode != 0:
        _forget(marker, change)
        return f"the right to label it could not be added ({_last_line(done)})"
    return change


def _drop_grant(change: lm.Change, run: Run) -> tuple[bool, str]:
    """Remove the grant *change* recorded, when it is still the account's
    only entry of its own there and exactly what setup added."""
    path = Path(change.path)
    if not path.exists():
        return True, "gone"
    try:
        _owner, own = _ownership(path)
        me = _account_sid()
    except OSError as exc:
        return False, f"the right to label it was left (its entries could not be read: {exc})"
    if not own:
        return True, "the right to label it was already gone"
    expected = (_WRITE_OWNER, _OI_CI if path.is_dir() else 0)
    if own != [expected]:
        return False, "the right to label it was left: the account's entry there changed since setup"
    done = run(["icacls", str(path), "/remove:g", f"*{me}"],
               capture_output=True, text=True, timeout=600, check=False)
    if done.returncode != 0:
        return False, f"the right to label it could not be removed ({_last_line(done)})"
    return True, "the right to label it was removed"


def _label_once(target: Target, run: Run) -> tuple[bool, str]:
    if target.secret:
        try:
            il.set_label(target.path, il.NO_READ_UP_FOLDER if target.role == "secret_folder"
                         else il.NO_READ_UP_FILE)
        except OSError as exc:
            return False, str(exc)
        return il.reads_up_refused(target.path), "protected: Low tools cannot read it"
    done = run(["icacls", str(target.path), "/setintegritylevel", "(OI)(CI)low"],
               capture_output=True, text=True, timeout=600, check=False)
    return done.returncode == 0 and li.is_low(target.path), _last_line(done)


def apply(targets: list[Target], *, run: Run = subprocess.run) -> list[tuple[Target, bool, str]]:
    """Label each target setup may change, recording each change (and any
    grant it needed) in the marker as it is made. ``(target, done,
    detail)`` per target. Blocking; Windows only."""
    if not li.supported():
        raise OSError("integrity labels exist on Windows only")
    from kazma_core.safety.post_hitl import tool_home_root

    marker = lm.read() or lm.Marker()
    results: list[tuple[Target, bool, str]] = []
    for target in targets:
        if not target.labels:
            results.append((target, target.refusal is None, target.refusal or target.state))
            continue
        if target.role == "tool_home" and not target.path.exists():
            target.path.mkdir(parents=True, exist_ok=True)
        refusal = (folder_refusal(target.path, allowed=[_projects_root()])
                   if not target.secret else _secret_refusal(target.path))  # asked again right before
        if target.role == "tool_home" and refusal is None:
            refusal = None if _key(target.path) == _key(tool_home_root()) else "it moved"
        if refusal is not None:
            results.append((target, False, refusal))
            continue
        change = lm.Change(str(target.path), "no_read_up" if target.secret else "low",
                           before=il.explicit_label(target.path))
        _record(marker, change)  # before the label: an interrupted run still restores it
        ok, detail = _label_once(target, run)
        if not ok:
            granted = _grant_write_owner(target.path, marker, run)
            if isinstance(granted, lm.Change):
                ok, detail = _label_once(target, run)
                if ok:
                    detail += " (your account was given the right to label it: WRITE_OWNER)"
                else:
                    dropped, said = _drop_grant(granted, run)
                    if dropped:
                        _forget(marker, granted)
                    detail = f"{detail}; {said}"
            else:
                detail = f"{detail}; {granted}"
        if not ok:
            _forget(marker, change)  # nothing to undo: the label did not change
        results.append((target, ok, detail))
    return results


def set_switch(on: bool) -> None:
    """Turn tools at Low on or off: the settings switch and this machine's
    marker together (the marker keeps its record of changes for ``--undo``).
    The server reads the switch within its settings cache's time (15 s)."""
    from kazma_core.config_store import get_config_store

    marker = lm.read() or lm.Marker()
    if on:
        marker.armed = True
        lm.write(marker)
        get_config_store().set(TOOL_INTEGRITY_KEY, True, category="security")
        return
    get_config_store().set(TOOL_INTEGRITY_KEY, False, category="security")
    marker.armed = False
    lm.write(marker)


def undo(*, run: Run = subprocess.run) -> list[tuple[Path, bool, str]]:
    """Turn tools at Low off, then put back exactly what setup changed, last
    change first: each label as it was (none, if it had none of its own),
    each grant removed. ``(path, restored, detail)`` per change; a path that
    is gone counts as restored. Blocking; Windows only."""
    if not li.supported():
        raise OSError("integrity labels exist on Windows only")
    set_switch(False)
    marker = lm.read() or lm.Marker()
    results: list[tuple[Path, bool, str]] = []
    # Labels first (putting one back needs the grant), then the grants.
    ordered = [c for c in reversed(marker.journal) if c.kind != "grant"] + \
        [c for c in reversed(marker.journal) if c.kind == "grant"]
    for change in ordered:
        path = Path(change.path)
        if change.kind == "grant":
            ok, detail = _drop_grant(change, run)
        elif not path.exists():
            ok, detail = True, "gone"
        else:
            try:
                il.set_label(path, change.before)
                ok = il.explicit_label(path) == change.before
                detail = "its label is as it was before setup"
            except OSError as exc:
                ok, detail = False, str(exc)
        if ok:
            _forget(marker, change)
        results.append((path, ok, detail))
    return results
