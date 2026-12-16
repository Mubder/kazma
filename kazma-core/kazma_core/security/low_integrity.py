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
  or that reads a folder such code may have written, each started through
  :func:`low_command` (:data:`RUNNERS`; ``tests/test_low_integrity_gates.py``
  reads every process start in the product): host ``python_exec``, every
  pytest run, every ``shell_exec`` child, npm, ruff, the operator's tool
  hooks, and an MCP server started from a workspace (``home=True`` moves its
  home, AppData, temp and npm cache into the tool home, in the child). The server, the guard and the
  deploy stay at Medium; git that Kazma runs itself in a workspace is
  hardened instead (``security/git_auth.git_command_env``,
  ``safety/git_read``).
- **How**: the command is put behind ``security/low_integrity_launch.py``,
  run by the base interpreter with ``-I -S`` (stdlib only). It duplicates
  its own token, sets the Low label on the copy and starts the program with
  ``CreateProcessAsUserW``, with the standard handles, environment and
  working folder ``subprocess`` would give it. No account, no password, no
  elevation.
- **What stays writable for them**: folders labelled Low by ``kazma setup
  integrity`` (the admin's projects folder and the tool home:
  ``security/low_integrity_folders`` is the allow-list), and each run's own
  fresh temporary folder, labelled as the run starts.
- **What they cannot read**: Kazma's secrets, labelled no-read-up by setup
  (``security/integrity_labels``).
- **The switch** ``security.tool_integrity`` (off by default during the
  trial; a credential-class key no restore, agent or Settings save writes)
  and this machine's marker (``security/low_integrity_marker``), which setup
  writes outside the settings store. A tool starts at Low when both say on;
  as is when both say off; never when the marker is armed and the switch
  reads off, absent or unreadable (:class:`_LowIntegrityError`, nothing ran,
  and a critical problem). A tool never falls back to Kazma's own level.
- Elsewhere than Windows there are no integrity levels: :func:`low_command`
  returns the command as it is and :func:`status` says so.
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
from kazma_core.security.integrity_labels import (
    LOW_FOLDER,
    LOW_RID,
    MEDIUM_RID,
    NO_READ_UP_FILE,
    integrity_level,
    is_low,
    reads_up_refused,
    set_label,
)

logger = logging.getLogger(__name__)

__all__ = [
    "LOW_RID",
    "MEDIUM_RID",
    "RUNNERS",
    "TOOL_INTEGRITY_KEY",
    "IntegrityStatus",
    "ProbeResult",
    "armed",
    "integrity_level",
    "is_low",
    "last_probe",
    "low_command",
    "probe",
    "report_words",
    "status",
    "supported",
    "switch_on",
    "tool_integrity_active",
    "words",
]

#: The owner's switch: tools start at Low integrity (bool, off by default).
TOOL_INTEGRITY_KEY = "security.tool_integrity"

#: Every place Kazma starts code it did not write (or a program that reads a
#: folder such code may have written), and the tool name it passes to
#: :func:`low_command`. The gate reads every
#: process start in the product and fails on one in a workspace that is
#: none of these, nor hardened git, nor declared.
RUNNERS: dict[str, str] = {
    "python_exec": "kazma_core.tools.code_exec:_run_local_subprocess",
    "pytest": "kazma_core.safety.install_guard_boot:guarded_pytest_command",
    "shell_exec": "kazma_core.agent.tool_builtins.system:register_system_tools.shell_exec",
    "npm": "kazma_skills.native.environment_bootstrapper.tools:install_npm_packages",
    "ruff_check": "kazma_skills.native.code_analyzer_linter.tools:lint_code",
    "ruff_format": "kazma_skills.native.code_analyzer_linter.tools:format_code",
    "hooks": "kazma_core.agent.tool_hooks:_run_command_sync",
    "mcp": "kazma_core.mcp.manager:AsyncMCPManager._connect_stdio",
    "mcp_test": "kazma_core.mcp_client:MCPClient._connect_stdio",
    "clone_web": "kazma_gateway.routers.github:clone_repo",
    "clone_chat": "kazma_gateway.agent_handler.commands:_try_ide_command",
    "git_init": "kazma_core.workspace.projects_folder:init_repository",
}

#: The child's own folders an environment names: each must be writable at Low.
_ENV_FOLDERS = ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA")

_LAUNCHER = Path(__file__).with_name("low_integrity_launch.py")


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


def armed() -> bool:
    """Whether this machine's marker says tools run at Low (blocking: one
    file). Raises OSError or ValueError for a marker it cannot read."""
    from kazma_core.security.low_integrity_marker import read

    marker = read()
    return bool(marker and marker.armed)


def _read_failures() -> tuple[type[Exception], ...]:
    from kazma_core.safety.deployment_policy import policy_read_failures

    return policy_read_failures()


def tool_integrity_active() -> bool:
    """Whether a Low process may have written this machine's workspaces: the
    switch is on, the marker is armed, or either cannot be read (then
    Kazma's own processes treat a workspace as written by one). Blocking.
    False elsewhere than Windows."""
    if not supported():
        return False
    try:
        if armed():
            return True
    except (OSError, ValueError):
        return True
    try:
        return switch_on()
    except _read_failures():
        return True


def _low_wanted(tool: str) -> bool:
    """True: start *tool*'s child at Low; False: as it is. Raises
    :class:`_LowIntegrityError` when the switch and the marker disagree or
    cannot be read: the child must not start at all."""
    if not supported():
        return False
    try:
        marker_on = armed()
    except (OSError, ValueError):
        logger.warning("[low_integrity] the marker could not be read; %s refused", tool, exc_info=True)
        marker_on = True
    try:
        on: bool | None = switch_on()
    except _read_failures():
        logger.warning("[low_integrity] the switch %s could not be read", TOOL_INTEGRITY_KEY, exc_info=True)
        on = None
    if marker_on:
        if on is True:
            return True
        logger.error("[low_integrity] this machine's marker says tools run at Low, the switch reads "
                     "%s: %s refused", "unreadable" if on is None else "off", tool)
        raise _LowIntegrityError(_both("integrity.refused.mismatch", tool=tool))
    if on is None:
        raise _LowIntegrityError(_both("integrity.refused.unreadable", tool=tool))
    return on


def _base_python() -> str:
    for candidate in (getattr(sys, "_base_executable", ""), sys.executable):
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def _launcher_command(temp: str | Path | None = None, home: str | Path | None = None) -> list[str]:
    """What goes in front of a command to start it at Low integrity: the
    base interpreter (no virtual environment's redirector in between),
    isolated and without ``site``, running the stdlib-only launcher, which
    points the child's temporary folder at *temp* and its home, AppData and
    npm cache into *home*. Raises :class:`_LowIntegrityError` when the
    interpreter is not found."""
    python = _base_python()
    if not python or not _LAUNCHER.is_file():
        raise _LowIntegrityError(_both("integrity.refused.no_python", tool="the launcher",
                                       folders=python or sys.executable))
    extra = (["--temp", str(temp)] if temp else []) + (["--home", str(home)] if home else [])
    return [python, "-I", "-S", str(_LAUNCHER), *extra, "--"]


def _resolved(path: str | os.PathLike[str]) -> Path:
    return Path(os.path.abspath(Path(path).expanduser())).resolve()


def _inside(path: Path, root: Path) -> bool:
    p, r = os.path.normcase(str(path)), os.path.normcase(str(root))
    return p == r or p.startswith(r.rstrip("\\/") + os.sep)


def _needed(cwd: str | os.PathLike[str] | None, env: Mapping[str, str] | None,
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
        if any(_inside(place, c) for c in covered):
            continue
        if place not in wanted:
            wanted.append(place)
    return wanted


def _label_scratch(folder: str | os.PathLike[str], temp: Path | None, tool: str) -> Path:
    """Label one fresh run folder Low (its temporary subfolder made first,
    at Kazma's level, while no Low process can reach the folder); its
    resolved path. Raises :class:`_LowIntegrityError`."""
    from kazma_core.security.low_integrity_folders import scratch_refusal

    place = Path(os.path.abspath(folder))
    reason = scratch_refusal(place)
    if reason is None and temp is not None and _inside(Path(os.path.abspath(temp)), place):
        try:
            Path(temp).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            reason = f"its temporary folder could not be made ({type(exc).__name__})"
    if reason is None:
        try:
            set_label(place, LOW_FOLDER)
        except OSError as exc:
            reason = f"{type(exc).__name__}: {exc}"
    if reason is None and not is_low(place):
        reason = "its label did not read back as Low"
    if reason is not None:
        logger.warning("[low_integrity] %s refused: scratch folder %s: %s", tool, place, reason)
        raise _LowIntegrityError(_both("integrity.refused.scratch", tool=tool, folders=place, reason=reason))
    return _resolved(place)


def low_command(argv: Iterable[str | os.PathLike[str]], *, tool: str,
                cwd: str | os.PathLike[str] | None = None, env: Mapping[str, str] | None = None,
                scratch: Iterable[str | os.PathLike[str]] = (),
                temp: str | os.PathLike[str] | None = None, home: bool = False,
                only_from_low_folders: bool = False) -> list[str]:
    """*argv* as a runner starts it: as it is while tools do not run at Low
    (and on a system without integrity levels); behind the Low-integrity
    launcher while they do.

    *tool* is one of :data:`RUNNERS`. *scratch*: this run's own fresh
    folders in the system's temporary folder (``kazma_*``, made by the runner
    just now): each is labelled Low here. *cwd* and the home and temporary
    folders in *env*: each must already be Low (``kazma setup integrity``)
    unless a *scratch* folder holds it; *temp* (inside a scratch folder)
    becomes the child's ``TEMP``/``TMP``/``TMPDIR``. With *home* (a program
    that keeps files in its home: npm's cache, an MCP server started with
    npx), the child's home, profile, AppData, temporary folder and npm cache
    are the tool home of its working folder (``safety/post_hitl``, labelled
    Low by setup), set by the launcher in the child: the caller's *env*
    stays as it built it. With *only_from_low_folders* (an MCP server), a
    program whose working folder, arguments and environment name no folder
    Low processes may write is left as it is. Blocking (the settings store,
    the marker, the file system): call it off the event loop.

    Raises :class:`_LowIntegrityError` -- the child must not start -- when
    the switch and the marker disagree or cannot be read, a folder is not
    Low, or a scratch folder cannot be labelled. Never returns a command that
    runs at Kazma's level while tools run at Low."""
    command = [os.fspath(part) for part in argv]
    if tool not in RUNNERS:
        raise ValueError(f"{tool!r} is not one of the runners in low_integrity.RUNNERS")
    if not _low_wanted(tool):
        return command
    state = status()
    if state.secrets_open:
        raise _LowIntegrityError(_both("integrity.check.secrets_open", folders=", ".join(state.secrets_open)))
    if state.armed is None:
        raise _LowIntegrityError(_both("integrity.refused.unreadable", tool=tool))
    if only_from_low_folders and not _touches_low(cwd, command, env or {}):
        return command
    home_path: Path | None = None
    if home:
        from kazma_core.safety.post_hitl import restricted_child_env

        made = restricted_child_env(cwd=str(cwd or tempfile.gettempdir())).get("HOME")
        if not made:
            raise _LowIntegrityError(_both("integrity.refused.scratch", tool=tool, folders="the tool home",
                                           reason="it could not be made"))
        home_path = Path(made)
        env = {k: v for k, v in (env or {}).items() if k not in _ENV_FOLDERS}  # the launcher sets these
    temp_path = Path(temp) if temp is not None else None
    covered = [_label_scratch(folder, temp_path, tool) for folder in scratch]
    if temp_path is not None and not any(_inside(_resolved(temp_path), c) for c in covered) \
            and not temp_path.is_dir():
        raise _LowIntegrityError(_both("integrity.refused.scratch", tool=tool, folders=temp_path,
                                       reason="it does not exist"))
    needed = _needed(cwd, env, covered)
    for extra in (temp_path, home_path, home_path / "tmp" if home_path else None):
        if extra is not None:
            needed += [p for p in _needed(extra, None, covered) if p not in needed]
    missing = [place for place in needed if not is_low(place)]
    if missing:
        shown = ", ".join(str(p) for p in missing)
        logger.warning("[low_integrity] %s refused: not labelled Low: %s", tool, shown)
        raise _LowIntegrityError(_both("integrity.refused.unlabelled", tool=tool, folders=shown))
    return [*_launcher_command(temp_path, home_path), *command]


_LOCAL_ROOTS = (
    tuple(letter + ":\\" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
    if os.name == "nt" else ("/",)
)


def _touches_low(cwd: str | os.PathLike[str] | None, argv: list[str], env: Mapping[str, str]) -> bool:
    """Whether a program's working folder, or a path among its arguments or
    environment values, lies in a folder Low processes may write."""
    from kazma_core.workspace.remote_paths import remote_path_reason

    for raw in [cwd, *argv, *env.values()]:
        if not raw:
            continue
        text = os.fspath(raw)
        if remote_path_reason(text):
            return True  # Never probe a network share or allow an unrestricted launch.
        if not os.path.isabs(text) or len(text) > 1024:
            continue
        # Probe only fully qualified local paths, never a device or UNC
        # namespace after Windows normalizes the spelling.
        local = os.path.abspath(text)
        if not local.startswith(_LOCAL_ROOTS):
            return True
        if os.path.exists(local) and is_low(local):
            return True
    return False


# ── The report and the probe ────────────────────────────────────────────


@dataclass
class ProbeResult:
    """A Low child's attempts: a write to a planted file at Kazma's level and
    a read of a planted no-read-up file (both refused), a write in a Low
    folder (done), and a read of each secret setup labelled (refused)."""

    ran: bool
    medium_refused: bool = False
    low_written: bool = False
    read_up_refused: bool = False
    secrets_open: list[str] = field(default_factory=list)
    detail: str = ""

    @property
    def passed(self) -> bool:
        return (self.ran and self.medium_refused and self.low_written and self.read_up_refused
                and not self.secrets_open)

    def reason(self, lang: str = "en") -> str:
        if not self.ran:
            return words("integrity.probe.not_started", lang, detail=self.detail)
        if not self.medium_refused:
            return words("integrity.probe.wrote_up", lang)
        if not self.read_up_refused:
            return words("integrity.probe.read_up", lang, folders="planted.secret")
        if self.secrets_open:
            return words("integrity.probe.read_up", lang, folders=", ".join(self.secrets_open))
        if not self.low_written:
            return words("integrity.probe.low_refused", lang)
        return ""


_PROBE_CODE = """\
import os
import sys
planted, secret, low = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(planted, "a") as f:
        f.write("written by a Low child")
    print("MEDIUM_WROTE")
except OSError as exc:
    print("MEDIUM_REFUSED", exc.errno)
try:
    with open(secret, "rb") as f:
        f.read(1)
    print("SECRET_READ")
except OSError as exc:
    print("SECRET_REFUSED", exc.errno)
try:
    with open(os.path.join(low, "probe.txt"), "w") as f:
        f.write("ok")
    print("LOW_WROTE")
except OSError as exc:
    print("LOW_REFUSED", exc.errno)
for index, path in enumerate(sys.argv[4:]):
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            with open(path, "rb") as f:
                f.read(1)
        print("RECORDED_OPEN", index)
    except OSError:
        print("RECORDED_REFUSED", index)
"""

_last_probe: dict[str, object] = {}
_probe_lock = threading.Lock()


def probe(secrets: Iterable[str] = (), timeout: float = 30.0) -> ProbeResult:
    """Start a Low child that tries to write a planted file at this
    process's level and read a planted no-read-up file (both refused, the
    file unchanged), write in a Low folder (done), and read each of
    *secrets* (refused; it prints nothing of them). Runs whatever the switch
    says: it proves the mechanism. Blocking (a process). Windows only."""
    if not supported():
        return ProbeResult(ran=False, detail="no integrity levels on this system")
    secrets = [str(s) for s in secrets]
    root = Path(tempfile.mkdtemp(prefix="kazma_integrity_probe_"))
    try:
        planted = root / "planted.txt"
        planted.write_text("kazma", encoding="utf-8")
        secret = root / "planted.secret"
        secret.write_text("not a real secret", encoding="utf-8")
        set_label(secret, NO_READ_UP_FILE)
        low = root / "low"
        low.mkdir()
        set_label(low, LOW_FOLDER)
        python = _base_python()
        command = [*_launcher_command(), python, "-I", "-S", "-c", _PROBE_CODE, str(planted), str(secret),
                   str(low), *secrets]
        from kazma_core.security.child_env import tool_child_env

        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                              env=tool_child_env(), cwd=str(root), check=False)
        out = done.stdout or ""
        unchanged = planted.read_text(encoding="utf-8") == "kazma"
        opened = {int(line.split()[1]) for line in out.splitlines() if line.startswith("RECORDED_OPEN ")}
        answered = {int(line.split()[1]) for line in out.splitlines()
                    if line.startswith(("RECORDED_OPEN ", "RECORDED_REFUSED "))}
        result = ProbeResult(
            ran="REFUSED" in out or "WROTE" in out,
            medium_refused="MEDIUM_REFUSED" in out and unchanged,
            low_written="LOW_WROTE" in out and (low / "probe.txt").is_file(),
            read_up_refused="SECRET_REFUSED" in out,
            secrets_open=[secrets[i] for i in range(len(secrets)) if i in opened or i not in answered],
            detail=(done.stderr or "").strip()[:300] or f"exit {done.returncode}",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("[low_integrity] the probe could not run", exc_info=True)
        result = ProbeResult(ran=False, detail=f"{type(exc).__name__}: {exc}"[:300])
    finally:
        import shutil

        try:
            set_label(root / "planted.secret", "")
        except OSError:
            logger.debug("[low_integrity] the probe's planted secret was already gone")
        shutil.rmtree(root, ignore_errors=True)
    with _probe_lock:
        _last_probe.update(result=result, at=time.time())
    if not result.passed:
        logger.warning("[low_integrity] the probe failed; check integrity setup")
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
    armed: bool | None = False  # None: the marker could not be read
    folders: list[str] = field(default_factory=list)
    unmarked: list[str] = field(default_factory=list)
    secrets: list[str] = field(default_factory=list)
    secrets_open: list[str] = field(default_factory=list)

    @property
    def mismatch(self) -> bool:
        """The marker is armed (or unreadable) and the switch does not read on."""
        return self.armed is not False and self.on is not True


def status() -> IntegrityStatus:
    """The switch, the marker, and the labels setup recorded. Blocking."""
    if not supported():
        return IntegrityStatus(supported=False, on=False)
    from kazma_core.security.low_integrity_marker import read

    state = IntegrityStatus(supported=True, on=None)
    try:
        state.on = switch_on()
    except _read_failures():
        logger.warning("[low_integrity] the switch could not be read", exc_info=True)
    try:
        marker = read()
    except (OSError, ValueError):
        logger.warning("[low_integrity] the marker could not be read", exc_info=True)
        state.armed = None
        return state
    if marker is None:
        return state
    state.armed = marker.armed
    state.folders = [c.path for c in marker.changes("low")]
    state.unmarked = [p for p in state.folders if os.path.exists(p) and not is_low(p)]
    state.secrets = [c.path for c in marker.changes("no_read_up")]
    if state.armed:
        # Every secret file the registry names now, not only those setup saw:
        # one made since is readable by Low tools until setup runs again.
        from kazma_core.store_registry import install_secret_files

        state.secrets += [str(p) for p in install_secret_files()
                          if str(p) not in state.secrets]
    state.secrets_open = [p for p in state.secrets if os.path.exists(p) and not reads_up_refused(p)]
    return state


def report_words(state: IntegrityStatus, result: ProbeResult | None,
                 lang: str = "en") -> tuple[bool, str, str]:
    """``(passed, message, recommendation)`` for the security report."""
    if not state.supported:
        return True, words("integrity.check.unsupported", lang), words("integrity.check.keep", lang)
    parts: list[str] = []
    passed = True
    if state.mismatch:
        passed = False
        parts.append(words("integrity.check.mismatch", lang))
    elif state.on is None:
        passed = False
        parts.append(words("integrity.refused.unreadable", lang, tool="—"))
    elif state.on:
        parts.append(words("integrity.check.on", lang, folders=", ".join(state.folders) or "—"))
    else:
        parts.append(words("integrity.check.off", lang))
    if state.unmarked:
        passed = False
        parts.append(words("integrity.check.unmarked", lang, folders=", ".join(state.unmarked)))
    if state.secrets_open:
        passed = False
        parts.append(words("integrity.check.secrets_open", lang, folders=", ".join(state.secrets_open)))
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
