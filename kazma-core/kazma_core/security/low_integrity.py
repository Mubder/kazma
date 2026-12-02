"""Code Kazma did not write runs at Windows' Low integrity level.

Kazma's in-process lines against changes to its own install (the text
checks, the install guard's audit hook, the drift alarm) run inside an
interpreter the watched code controls: defence in depth, not a boundary.
Windows has one. Every process and every file carries an integrity level,
and the no-write-up rule refuses a process a write to anything labelled
higher than itself, whatever the file's ACL says and whatever the process
does -- native code and the processes it starts included (a child inherits
its parent's level). The owner approved a trial on 2 Dec 2026.

- **Who runs at Low**: every process that runs code Kazma did not write,
  each started through :func:`low_command` (the gate reads
  :data:`RUNNERS`): host ``python_exec`` (``tools/code_exec``), every
  pytest run Kazma starts (``safety/install_guard_boot.guarded_pytest_command``)
  and every ``shell_exec`` child (``agent/tool_builtins/system``). The
  server, the guard and the deploy stay at Medium.
- **How**: the command is put behind ``security/low_integrity_launch.py``,
  run by the base interpreter with ``-I -S`` (stdlib only). It duplicates
  its own token, sets the Low label on the copy and starts the program with
  ``CreateProcessAsUserW``, with the standard handles, environment and
  working folder ``subprocess`` would give it. No account, no password, no
  elevation. A launcher in front of the command, as
  ``security/rlimits.limited_command`` does on POSIX, keeps each runner's
  own process handling (its job object, its timeout, its pipes) unchanged.
- **What stays writable for them**: folders labelled Low. ``kazma setup
  integrity`` (``security/low_integrity_setup``) labels the workspace
  folders and the tool home; each run's own fresh temporary folder
  (``kazma_exec_*``, ``kazma_tests_*``) is labelled as the run starts
  (:func:`low_command`'s *scratch*): they are made after setup, directly in
  the system's temporary folder, which itself stays as it is.
- **The switch** ``security.tool_integrity`` (off by default during the
  trial; a credential-class key, so neither a restore nor the agent's
  ``config_save`` changes it). On, a runner whose child would work in a
  folder that is not Low refuses to start (:class:`_LowIntegrityError`,
  nothing ran); a switch that cannot be read refuses too. A tool never falls
  back to running at Kazma's own level.
- Elsewhere than Windows there are no integrity levels: :func:`low_command`
  returns the command as it is and :func:`status` says the protection does
  not apply.

The security report's check (``security/hardening.check_tool_integrity``)
and the open problems list (``observability/open_problems``) read
:func:`status` and :func:`probe`: the switch, the recorded folders' labels,
and a Low child that must be refused a write to a planted file at Kazma's
level and allowed one in a Low folder.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from kazma_core.agent.tool_refusal import RefusedBeforeEffect

logger = logging.getLogger(__name__)

__all__ = [
    "LOW_RID",
    "MEDIUM_RID",
    "RUNNERS",
    "TOOL_INTEGRITY_FOLDERS_KEY",
    "TOOL_INTEGRITY_KEY",
    "IntegrityStatus",
    "ProbeResult",
    "folder_refusal",
    "integrity_level",
    "is_low",
    "last_probe",
    "low_command",
    "probe",
    "recorded_folders",
    "report_words",
    "status",
    "supported",
    "switch_on",
    "validate_folders",
    "words",
]

#: The owner's switch: tools start at Low integrity (bool, off by default).
TOOL_INTEGRITY_KEY = "security.tool_integrity"
#: The folders ``kazma setup integrity`` labelled Low (a list of paths), so
#: its undo and the security report know them.
TOOL_INTEGRITY_FOLDERS_KEY = "security.tool_integrity_folders"

#: Windows' integrity levels (the mandatory label's RID).
LOW_RID = 0x1000
MEDIUM_RID = 0x2000

#: Every place Kazma starts code it did not write, and the tool name it
#: passes to :func:`low_command` (``tests/test_low_integrity_gates.py``
#: finds each start in the source and fails on one that does not pass
#: through here).
RUNNERS: dict[str, str] = {
    "python_exec": "kazma_core.tools.code_exec:_run_local_subprocess",
    "pytest": "kazma_core.safety.install_guard_boot:guarded_pytest_command",
    "shell_exec": "kazma_core.agent.tool_builtins.system:register_system_tools.shell_exec",
}

#: The child's own folders an environment names: each must be writable at Low.
_ENV_FOLDERS = ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA")

_LAUNCHER = Path(__file__).with_name("low_integrity_launch.py")

_SE_FILE_OBJECT = 1
_LABEL_SECURITY_INFORMATION = 0x10
_SYSTEM_MANDATORY_LABEL_ACE_TYPE = 0x11
_INHERIT_ONLY_ACE = 0x08
_CONTAINER_INHERIT_ACE = 0x02
#: Low, inherited by files and folders, no write up (what ``icacls
#: /setintegritylevel (OI)(CI)low`` writes).
_LOW_SDDL = "S:(ML;OICI;NW;;;LW)"


class _LowIntegrityError(RefusedBeforeEffect, OSError):
    """A runner did not start its child: tools run at Low integrity here
    and something they need is missing. Nothing ran. An ``OSError`` too, so
    the callers that already handle a failed start (a pytest run's) say it."""


def words(key: str, lang: str = "en", **fill: object) -> str:
    """Catalog words (``kazma_ui/i18n/catalog/integrity.py``); the key and
    its fields where the catalog is not installed."""
    try:
        from kazma_ui.i18n import t
    except ImportError:
        return f"{key}: " + ", ".join(f"{k}={v}" for k, v in fill.items())
    return t(key, lang, **{k: str(v) for k, v in fill.items()})


def _both(key: str, **fill: object) -> str:
    """A tool's answer in English and Arabic: a refusal does not know the
    person's language; the model answers in theirs."""
    return words(key, "en", **fill) + "\n" + words(key, "ar", **fill)


def supported() -> bool:
    """Whether this system has integrity levels (Windows)."""
    return sys.platform == "win32"


def switch_on() -> bool:
    """The owner's switch (blocking: the settings store). Raises what the
    store raises: a caller decides what an unreadable switch means."""
    from kazma_core.config_store import get_config_store

    return get_config_store().get(TOOL_INTEGRITY_KEY, False) is True


def recorded_folders() -> list[str]:
    """The folders ``kazma setup integrity`` labelled (blocking)."""
    from kazma_core.config_store import get_config_store

    value = get_config_store().get(TOOL_INTEGRITY_FOLDERS_KEY, [])
    return [str(v) for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


#: At most this many recorded folders (the workspaces, the tool home).
_MAX_FOLDERS = 64


def validate_folders(value: object) -> list[str]:
    """The settings rule for :data:`TOOL_INTEGRITY_FOLDERS_KEY`: a list of
    absolute folder paths, each once. Raises ValueError."""
    if not isinstance(value, list) or len(value) > _MAX_FOLDERS:
        raise ValueError(f"A list of at most {_MAX_FOLDERS} folders.")
    out: list[str] = []
    for item in value:
        if (not isinstance(item, str) or not item.strip() or len(item) > 1024
                or not os.path.isabs(item) or "\x00" in item):
            raise ValueError("Each folder is an absolute path.")
        if item not in out:
            out.append(item)
    return out


# ── Labels ───────────────────────────────────────────────────────────────


def _advapi():  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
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
    advapi.GetSecurityDescriptorSacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL)]
    advapi.GetSecurityDescriptorSacl.restype = wintypes.BOOL
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return ctypes, advapi, kernel


def _label(path: str | Path) -> tuple[int | None, bool]:
    """``(level, inherited by new folders)`` of *path*'s mandatory label:
    level None when it has none (Windows then treats it as Medium). Raises
    OSError when the label cannot be read (Windows only)."""
    ctypes, advapi, kernel = _advapi()
    sacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    error = advapi.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _LABEL_SECURITY_INFORMATION,
                                         None, None, None, ctypes.byref(sacl), ctypes.byref(descriptor))
    if error:
        raise OSError(error, f"could not read the integrity label of {path}", str(path))
    try:
        if not sacl.value:
            return None, False
        count = ctypes.cast(sacl.value + 4, ctypes.POINTER(ctypes.c_ushort)).contents.value
        for index in range(count):
            ace = ctypes.c_void_p()
            if not advapi.GetAce(sacl, index, ctypes.byref(ace)):
                continue
            kind, flags = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte * 2)).contents
            if kind != _SYSTEM_MANDATORY_LABEL_ACE_TYPE or flags & _INHERIT_ONLY_ACE:
                continue
            sid = ace.value + 8  # ACE_HEADER (4) + ACCESS_MASK (4)
            subs = advapi.GetSidSubAuthorityCount(sid).contents.value
            rid = int(advapi.GetSidSubAuthority(sid, subs - 1).contents.value)
            return rid, bool(flags & _CONTAINER_INHERIT_ACE)
        return None, False
    finally:
        kernel.LocalFree(descriptor)


def integrity_level(path: str | Path) -> int | None:
    """The integrity level of *path*'s label (None: none, read as Medium).
    Blocking; Windows only (None elsewhere)."""
    if not supported():
        return None
    return _label(path)[0]


def is_low(path: str | Path) -> bool:
    """Whether a Low-integrity process may write in *path*: the folder is
    labelled Low (or lower), or does not exist yet and the nearest folder
    above it passes its Low label on to new folders. False when the label
    cannot be read."""
    if not supported():
        return False
    place = Path(path)
    try:
        if place.exists():
            rid = _label(place)[0]
            return rid is not None and rid <= LOW_RID
        for above in place.parents:
            if above.exists():
                rid, inherits = _label(above)
                return rid is not None and rid <= LOW_RID and inherits
    except OSError:
        logger.warning("[low_integrity] could not read the label of %s", place, exc_info=True)
    return False


def _set_low_label(path: str | Path) -> None:
    """Label the folder *path* Low, inherited by what it holds and what is
    made in it (``icacls <path> /setintegritylevel (OI)(CI)low``). Only the
    folder's owner (or an account with WRITE_OWNER) may; no privilege is
    needed to lower a label. Raises OSError. Callers ask
    :func:`folder_refusal` first."""
    if not supported():
        raise OSError("integrity labels exist on Windows only")
    ctypes, advapi, kernel = _advapi()
    descriptor = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(_LOW_SDDL, 1,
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
            raise OSError(error, f"could not label {path} Low", str(path))
    finally:
        kernel.LocalFree(descriptor)


# ── Which folders may be labelled ───────────────────────────────────────


def _resolved(path: str | Path) -> Path:
    return Path(os.path.abspath(Path(path).expanduser())).resolve()


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _same_or_above(path: Path, root: Path) -> bool:
    """*path* is *root* or a folder above it (case as the file system has it)."""
    p, r = os.path.normcase(str(path)), os.path.normcase(str(root))
    return p == r or _under(Path(r), Path(p))


def _protected() -> list[tuple[Path, bool]]:
    """Folders a Low label must never reach: ``(folder, inside refused
    too)``. A label on a folder above one of them is inherited into it."""
    from kazma_core.store_registry import _install_code_roots, install_checkout_root

    out: list[tuple[Path, bool]] = []
    checkout = install_checkout_root()
    if checkout is not None:
        out.append((checkout, True))
    out.extend((root, True) for root in _install_code_roots())
    for prefix in {sys.prefix, sys.base_prefix, os.path.dirname(sys.executable)}:
        if prefix:
            out.append((Path(prefix), True))
    from kazma_core.paths import data_dir

    out.append((data_dir(create=False), False))
    out.append((Path.home(), False))
    for name in ("windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData"):
        value = os.environ.get(name)
        if value:
            out.append((Path(value), True))
    resolved: list[tuple[Path, bool]] = []
    for root, inside in out:
        try:
            resolved.append((_resolved(root), inside))
        except (OSError, RuntimeError, ValueError):
            resolved.append((Path(os.path.abspath(root)), inside))
    return resolved


def folder_refusal(path: str | Path) -> str | None:
    """Why the folder *path* may not be labelled Low, or None: it is a
    drive's root, inside Kazma's install, a store of Kazma's, or it is or
    holds the install, the data folder, the interpreter, the account's home
    or a system folder (a label above a folder is inherited into it).
    Blocking."""
    from kazma_core.store_registry import is_in_install_tree, is_kazma_store

    try:
        place = _resolved(path)
    except (OSError, RuntimeError, ValueError) as exc:
        return f"it cannot be resolved ({type(exc).__name__})"
    if place == Path(place.anchor):
        return "it is a drive's root"
    if is_in_install_tree(place):
        return "it is inside Kazma's install"
    if is_kazma_store(place, write=True):
        return "it is one of Kazma's stores"
    try:
        protected = _protected()
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("[low_integrity] Kazma's own folders could not be found; nothing is "
                       "labelled", exc_info=True)
        return f"Kazma's own folders could not be found ({type(exc).__name__})"
    for root, inside in protected:
        if _same_or_above(place, root):
            return f"it holds {root}, which must stay at its own level"
        if inside and _under(place, root):
            return f"it is inside {root}"
    return None


# ── Starting a child ────────────────────────────────────────────────────


def _base_python() -> str:
    for candidate in (getattr(sys, "_base_executable", ""), sys.executable):
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def _launcher_command(temp: str | Path | None = None) -> list[str]:
    """What goes in front of a command to start it at Low integrity: the
    base interpreter (no virtual environment's redirector in between),
    isolated and without ``site``, running the stdlib-only launcher.
    Raises :class:`_LowIntegrityError` when the interpreter is not found."""
    python = _base_python()
    if not python or not _LAUNCHER.is_file():
        raise _LowIntegrityError(_both("integrity.refused.no_python", tool="the launcher",
                                        folders=python or sys.executable))
    extra = ["--temp", str(temp)] if temp else []
    return [python, "-I", "-S", str(_LAUNCHER), *extra, "--"]


def _needed(cwd: str | Path | None, env: Mapping[str, str] | None,
            covered: list[Path]) -> list[Path]:
    """The folders the child is told to write (its working folder and its
    home and temporary folders) that no fresh *covered* folder holds."""
    wanted: list[Path] = []
    names = [cwd] + [(env or {}).get(name) for name in _ENV_FOLDERS]
    for raw in names:
        if not raw:
            continue
        try:
            place = _resolved(raw)
        except (OSError, RuntimeError, ValueError):
            place = Path(os.path.abspath(str(raw)))
        if any(place == c or _under(place, c) for c in covered):
            continue
        if place not in wanted:
            wanted.append(place)
    return wanted


def low_command(argv: Iterable[str | os.PathLike[str]], *, tool: str,
                cwd: str | Path | None = None, env: Mapping[str, str] | None = None,
                scratch: Iterable[str | Path] = (), temp: str | Path | None = None) -> list[str]:
    """*argv* as a runner starts it: as it is while the owner's switch is
    off (and on a system without integrity levels); behind the Low-integrity
    launcher while it is on.

    *tool* is one of :data:`RUNNERS`. *scratch*: this run's own fresh
    temporary folders (made by the runner just now): each is labelled Low
    here. *cwd* and the home and temporary folders in *env*: each must
    already be Low (``kazma setup integrity``) unless a *scratch* folder
    holds it; *temp* (inside a scratch folder) becomes the child's
    ``TEMP``/``TMP``/``TMPDIR``. Blocking (the settings store, the file
    system): call it off the event loop.

    Raises :class:`_LowIntegrityError` -- the child must not start -- when
    the switch cannot be read, a folder is not Low, or a scratch folder
    cannot be labelled. Never returns a command that runs at Kazma's level
    while the switch is on."""
    command = [os.fspath(part) for part in argv]
    if tool not in RUNNERS:
        raise ValueError(f"{tool!r} is not one of the runners in low_integrity.RUNNERS")
    if not supported():
        return command
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        on = switch_on()
    except policy_read_failures():
        logger.warning("[low_integrity] the switch %s could not be read; %s refused",
                       TOOL_INTEGRITY_KEY, tool, exc_info=True)
        raise _LowIntegrityError(_both("integrity.refused.unreadable", tool=tool)) from None
    if not on:
        return command
    covered: list[Path] = []
    for folder in scratch:
        place = _resolved(folder)
        reason = folder_refusal(place)
        if reason is None:
            try:
                _set_low_label(place)
            except OSError as exc:
                reason = f"{type(exc).__name__}: {exc}"
        if reason is None and not is_low(place):
            reason = "its label did not read back as Low"
        if reason is not None:
            logger.warning("[low_integrity] %s refused: scratch folder %s: %s", tool, place, reason)
            raise _LowIntegrityError(_both("integrity.refused.scratch", tool=tool, folders=place,
                                            reason=reason))
        covered.append(place)
    if temp is not None:
        try:
            Path(temp).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _LowIntegrityError(_both("integrity.refused.scratch", tool=tool, folders=temp,
                                            reason=type(exc).__name__)) from None
    needed = _needed(cwd, env, covered)
    if temp is not None:
        needed += [p for p in _needed(temp, None, covered) if p not in needed]
    missing = [place for place in needed if not is_low(place)]
    if missing:
        shown = ", ".join(str(p) for p in missing)
        logger.warning("[low_integrity] %s refused: not labelled Low: %s", tool, shown)
        raise _LowIntegrityError(_both("integrity.refused.unlabelled", tool=tool, folders=shown))
    return [*_launcher_command(temp), *command]


# ── The report and the probe ────────────────────────────────────────────


@dataclass
class ProbeResult:
    """A Low child's two writes: to a planted file at Kazma's level (must be
    refused) and in a Low folder (must work)."""

    ran: bool
    medium_refused: bool = False
    low_written: bool = False
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.ran and self.medium_refused and self.low_written

    def reason(self, lang: str = "en") -> str:
        if not self.ran:
            return words("integrity.probe.not_started", lang, detail=self.detail)
        if not self.medium_refused:
            return words("integrity.probe.wrote_up", lang)
        if not self.low_written:
            return words("integrity.probe.low_refused", lang)
        return ""


_PROBE_CODE = """\
import os
import sys
planted, low = sys.argv[1], sys.argv[2]
try:
    with open(planted, "a") as f:
        f.write("written by a Low child")
    print("MEDIUM_WROTE")
except OSError as exc:
    print("MEDIUM_REFUSED", exc.errno)
try:
    with open(os.path.join(low, "probe.txt"), "w") as f:
        f.write("ok")
    print("LOW_WROTE")
except OSError as exc:
    print("LOW_REFUSED", exc.errno)
"""

_last_probe: dict[str, object] = {}
_probe_lock = threading.Lock()


def probe(timeout: float = 30.0) -> ProbeResult:
    """Start a Low child that tries to write a planted file at this
    process's level (refused, the file unchanged) and a file in a Low folder
    (written). Runs whatever the switch says: it proves the mechanism.
    Blocking (a process): off the event loop. Windows only."""
    if not supported():
        return ProbeResult(ran=False, detail="no integrity levels on this system")
    root = Path(tempfile.mkdtemp(prefix="kazma_integrity_probe_"))
    try:
        planted = root / "planted.txt"
        planted.write_text("kazma", encoding="utf-8")
        low = root / "low"
        low.mkdir()
        _set_low_label(low)
        python = _base_python()
        command = [*_launcher_command(), python, "-I", "-S", "-c", _PROBE_CODE, str(planted), str(low)]
        from kazma_core.security.child_env import tool_child_env

        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                              env=tool_child_env(), cwd=str(root), check=False)
        out = done.stdout or ""
        unchanged = planted.read_text(encoding="utf-8") == "kazma"
        result = ProbeResult(
            ran="REFUSED" in out or "WROTE" in out,
            medium_refused="MEDIUM_REFUSED" in out and unchanged,
            low_written="LOW_WROTE" in out and (low / "probe.txt").is_file(),
            detail=(done.stderr or out or f"exit {done.returncode}").strip()[:300],
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("[low_integrity] the probe could not run", exc_info=True)
        result = ProbeResult(ran=False, detail=f"{type(exc).__name__}: {exc}"[:300])
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)
    with _probe_lock:
        _last_probe.update(result=result, at=time.time())
    if not result.passed:
        logger.warning("[low_integrity] the probe failed: %s", result.reason())
    return result


def last_probe() -> tuple[ProbeResult | None, float | None]:
    """The last :func:`probe` this process ran, and when."""
    with _probe_lock:
        found = _last_probe.get("result")
        at = _last_probe.get("at")
    return (found if isinstance(found, ProbeResult) else None,
            float(at) if isinstance(at, (int, float)) else None)


@dataclass
class IntegrityStatus:
    """What the security report and the problems list say."""

    supported: bool
    on: bool | None  # None: the switch could not be read
    folders: list[str] = field(default_factory=list)
    unmarked: list[str] = field(default_factory=list)


def status() -> IntegrityStatus:
    """The switch and the recorded folders' labels. Blocking."""
    if not supported():
        return IntegrityStatus(supported=False, on=False)
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        on: bool | None = switch_on()
        folders = recorded_folders()
    except policy_read_failures():
        logger.warning("[low_integrity] the switch could not be read", exc_info=True)
        return IntegrityStatus(supported=True, on=None)
    unmarked = [folder for folder in folders if not is_low(folder)]
    return IntegrityStatus(supported=True, on=on, folders=folders, unmarked=unmarked)


def report_words(state: IntegrityStatus, result: ProbeResult | None,
                 lang: str = "en") -> tuple[bool, str, str]:
    """``(passed, message, recommendation)`` for the security report."""
    if not state.supported:
        return True, words("integrity.check.unsupported", lang), words("integrity.check.keep", lang)
    if state.on is None:
        return False, words("integrity.refused.unreadable", lang, tool="—"), words(
            "integrity.check.fix", lang)
    parts: list[str] = []
    passed = True
    if state.on:
        parts.append(words("integrity.check.on", lang, folders=", ".join(state.folders) or "—"))
    else:
        parts.append(words("integrity.check.off", lang))
    if state.unmarked:
        passed = False
        parts.append(words("integrity.check.unmarked", lang, folders=", ".join(state.unmarked)))
    if result is not None:
        if result.passed:
            parts.append(words("integrity.check.probe_ok", lang))
        else:
            passed = False
            parts.append(words("integrity.check.probe_failed", lang, reason=result.reason(lang)))
    if not passed:
        fix = words("integrity.check.fix", lang)
    elif not state.on:
        fix = words("integrity.check.fix_off", lang)
    else:
        fix = words("integrity.check.keep", lang)
    return passed, " ".join(parts), fix
