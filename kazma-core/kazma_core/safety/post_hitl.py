"""Post-HITL host-power posture helpers.

After a human approves a danger tool, the agent still runs with significant
host capability by design (trusted-operator model).  These helpers tighten
the residual surface without removing operator power entirely.

Env:
  ``KAZMA_PRODUCTION=1``          — enables strict defaults
  ``KAZMA_SHELL_STRICT=1|0``      — force on/off restricted PATH + binary resolve
  ``KAZMA_SHELL_ALLOW_ARCHIVE=1`` — keep tar/zip/unzip in production allowlist
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from pathlib import Path

__all__ = [
    "host_shell_allowed",
    "is_production",
    "resolve_shell_binary",
    "restricted_child_env",
    "shell_strict_mode",
    "system_path_dirs",
]

logger = logging.getLogger(__name__)

def host_shell_allowed() -> bool:
    """Host shell requires an explicit grant in production or multi-user mode.

    ``KAZMA_CODE_EXEC_DOCKER=force|required`` means python_exec is containerized.
    Host ``shell_exec`` is then an escape hatch: opt in with ``KAZMA_HOST_SHELL=1``.
    """
    from kazma_core.safety.deployment_policy import container_required, policy_read_failures

    try:
        if container_required():
            return False
    except policy_read_failures():
        logger.warning("[post_hitl] execution profile unavailable; refusing host shell", exc_info=True)
        return False
    raw = (os.environ.get("KAZMA_HOST_SHELL") or "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    if raw in ("0", "false", "off", "no"):
        return False
    docker = (os.environ.get("KAZMA_CODE_EXEC_DOCKER") or "").strip().lower()
    if docker in ("force", "required", "1", "true", "on", "yes", "docker"):
        return False
    from kazma_core.tools.code_exec import _production_or_multi_user

    return not _production_or_multi_user()


def is_production() -> bool:
    from kazma_core.security.boot_guard import env_flag

    return env_flag("KAZMA_PRODUCTION")


def shell_strict_mode() -> bool:
    """True when shell_exec should use restricted PATH + which-only binaries."""
    raw = (os.environ.get("KAZMA_SHELL_STRICT") or "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    if raw in ("0", "false", "off", "no"):
        return False
    return is_production()


def interpreter_script_dirs() -> list[str]:
    """Directories holding console scripts for the running interpreter.

    Without these the shell allowlist promises tools the PATH cannot deliver.
    ``pytest``, ``ruff``, ``mypy`` and ``uv`` are all allowlisted build tools,
    and in any venv-based install they live in ``<venv>/Scripts`` (Windows) or
    ``<venv>/bin`` — which is NOT on the process PATH, because Kazma is
    normally launched as ``.venv/Scripts/python.exe -m ...`` rather than
    through an activated venv. So an approved ``pytest`` came back "Command
    not found" *after* the human had already said yes: the worst shape of
    refusal, because the operator has been told the thing was allowed.
    Measured on the reference install — ``pytest.exe``, ``ruff.exe`` and
    ``mypy.exe`` all present in ``.venv/Scripts``, all three unreachable.

    This does not widen the trust boundary. Anyone who can plant a binary in
    the interpreter's own script directory already controls the interpreter
    running Kazma. Nor does it un-block interpreters: ``python`` is rejected
    by NAME in the ``shell_exec`` allowlist, before PATH resolution is ever
    consulted. PATH decides where an already-permitted name resolves — never
    which names are permitted.
    """
    out: list[str] = []
    try:
        import sys

        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir, exe_dir / "Scripts", exe_dir / "bin"):
            d = str(cand)
            if cand.is_dir() and d not in out:
                out.append(d)
    except Exception:  # pragma: no cover - defensive
        pass
    return out


def system_path_dirs() -> list[str]:
    """Minimal PATH entries for the post-HITL shell.

    System directories, plus the directories that actually contain the
    allowlisted build tools.

    This docstring used to read "no user home, no project node_modules, no
    secrets dir", and the first clause was not true: the ``shutil.which(tool)``
    loop at the bottom has always added whatever directory ``uv`` resolves
    from, which on this reference box is ``C:\\Users\\<user>\\.local\\bin`` —
    a user-writable directory under the home the sentence said was excluded.
    The ``interpreter_script_dirs()`` entries are the same category.

    That is not a meaningful escalation on a single-operator install: anyone
    who can write to the operator's home or the venv can already replace the
    interpreter that runs Kazma. It is recorded accurately because a comment
    that overstates a boundary is worse than no comment — the next reader
    reasons from it, and this list is the boundary.

    What this list is NOT is the thing that decides which commands may run.
    That is the ``_SAFE_BINARIES`` allowlist in ``shell_exec``, which matches
    by NAME before PATH is consulted. PATH only resolves a name that has
    already been permitted.
    """
    if os.name == "nt":
        windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
        candidates = [
            str(Path(windir) / "System32"),
            str(Path(windir) / "System32" / "WindowsPowerShell" / "v1.0"),
            r"C:\Program Files\Git\cmd",
            r"C:\Program Files\Git\bin",
        ]
    else:
        candidates = [
            "/usr/bin",
            "/bin",
            "/usr/local/bin",
            "/opt/homebrew/bin",
        ]
    # Preserve only existing dirs
    out: list[str] = []
    for d in candidates:
        if d and os.path.isdir(d) and d not in out:
            out.append(d)

    for d in interpreter_script_dirs():
        if d not in out:
            out.append(d)

    # Also include directories of known allowlisted tools if present on PATH
    for tool in ("git", "uv", "pytest", "ruff", "mypy"):
        found = shutil.which(tool)
        if found:
            parent = str(Path(found).resolve().parent)
            if parent not in out:
                out.append(parent)
    return out or (os.environ.get("PATH") or "").split(os.pathsep)


def tool_home_root() -> Path:
    """The folder that holds every workspace's tool home (``kazma setup
    integrity`` labels it Low: security/low_integrity_setup)."""
    return Path(tempfile.gettempdir()) / "kazma-tool-home"


def _tool_home_for(cwd: str) -> Path:
    """The private home a shell child gets for workspace *cwd*.

    Outside the workspace and not the operator's own home: one folder per
    workspace under the system temp folder (``kazma-tool-home/<hash>``),
    kept between commands so tool caches still work. Until 2026-10-02 HOME,
    USERPROFILE and TEMP were the workspace itself, so every tool a command
    ran kept its user-level files in the repository the agent was working
    in -- uv's whole cache (143 MB, ``AppData/Local/uv``) sat in the live
    install folder, which is its workspace, where ``git add -A`` takes it.
    """
    resolved = os.path.normcase(os.path.abspath(cwd or "."))
    key = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    root = tool_home_root()
    home = root / key
    # Made here at Kazma's own level, inside a folder Kazma's Low-integrity
    # tools can write: never through a junction or a link one of them put
    # in its place (review of the Low-integrity trial, 2 Dec 2026). Each
    # level is made, then read back as a real folder.
    from kazma_core.security.low_integrity_folders import is_reparse_point

    for place in (root, home, home / "tmp"):
        try:
            os.mkdir(place)
        except FileExistsError:
            pass
        if is_reparse_point(place) or not place.is_dir():
            raise OSError(f"{place} is a junction, a link or not a folder")
    return home


def restricted_child_env(*, cwd: str) -> dict[str, str]:
    """Build scrubbed child env; in strict mode PATH is system-only.

    Both modes get :func:`interpreter_script_dirs` appended. Strict mode picks
    them up through ``system_path_dirs``; non-strict mode inherits the process
    PATH, which does not contain the venv's script directory either — so an
    allowlisted ``pytest`` was unreachable in BOTH modes, for the same reason,
    and fixing only the strict path would have left the default broken.
    """
    if shell_strict_mode():
        path = os.pathsep.join(system_path_dirs())
    else:
        parts = [p for p in (os.environ.get("PATH") or "").split(os.pathsep) if p]
        for d in interpreter_script_dirs():
            if d not in parts:
                parts.append(d)
        path = os.pathsep.join(parts)
    try:
        home = _tool_home_for(cwd)
    except OSError:
        # The system temp folder cannot be written: the command still runs,
        # with its files in the workspace as before.
        logger.warning("[post_hitl] no private tool home for %s; using the workspace", cwd, exc_info=True)
        home = Path(cwd)
    private = home != Path(cwd)
    tmp = str(home / "tmp") if private else cwd
    env: dict[str, str] = {
        "PATH": path,
        "LANG": os.environ.get("LANG") or "C.UTF-8",
        "LC_ALL": os.environ.get("LC_ALL") or "C.UTF-8",
        "HOME": str(home),
        "USERPROFILE": str(home),
        # Windows tools find their caches and settings here, not from HOME.
        "APPDATA": str(home / "AppData" / "Roaming") if private and os.name == "nt" else "",
        "LOCALAPPDATA": str(home / "AppData" / "Local") if private and os.name == "nt" else "",
        "TMPDIR": tmp,
        "TEMP": tmp,
        "TMP": tmp,
        "SYSTEMROOT": os.environ.get("SYSTEMROOT") or "",
        "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE") or "",
        "COMSPEC": os.environ.get("COMSPEC") or "",
        "PATHEXT": os.environ.get("PATHEXT") or "",
        "WINDIR": os.environ.get("WINDIR") or "",
    }
    env = {k: v for k, v in env.items() if v}
    # git started in the default workspace inside the checkout never climbs
    # into Kazma's own repository (safety/install_edits).
    from kazma_core.safety.install_edits import with_git_ceiling

    env = with_git_ceiling(env)
    # Nothing a repository or a package brings runs unasked (review of the
    # install block): git finds no hook file (core.hooksPath is the null
    # device, which holds none and into which nothing can be written) and
    # fires no hook its configuration names (hook.<name>.command, git 2.54+:
    # every event switched off), and uv builds no source distribution (a
    # local project's or an sdist's build backend runs its own code, outside
    # every check and the install guard): UV_NO_BUILD for its project
    # commands; its pip commands read only --no-build, put in their words
    # (shell_arguments.shell_uv_argv), and `uv build` is refused by its words.
    # The events are git_read's one list (HOOK_EVENTS, held to git's own
    # githooks(5)); the hooks path stays the null device here, where a shell
    # child can see it: an empty folder of Kazma's it could write into.
    from kazma_core.safety.git_read import hook_events_off
    from kazma_core.security.git_auth import _add_config

    _add_config(env, "core.hooksPath", os.devnull)
    for key, value in hook_events_off():
        _add_config(env, key, value)
    env["UV_NO_BUILD"] = "1"
    # Outside the owner's space a shell's git signs in with none of the
    # machine's credentials (S2-12 review, finding 2): ssh reads its keys
    # from the account's own home whatever HOME says, Windows' agent needs no
    # variable, and Git for Windows' own configuration names a helper.
    from kazma_core.security import git_auth

    if not git_auth.machine_credentials_kept():
        git_auth.drop_machine_credentials(env)
    return env


def _root_owned(target: Path) -> bool:
    """True when *target* and every folder above it belong to root and no one
    else may write them (POSIX): a program only the system could have put
    there. Ubuntu 26.04 links every coreutils program from /usr/bin into
    /usr/lib/cargo/bin/coreutils/, outside the tool path's folders."""
    if os.name == "nt":
        return False
    try:
        for path in (target, *target.parents):
            st = path.stat()
            if st.st_uid != 0 or st.st_mode & 0o022:
                return False
    except OSError:
        return False
    return True


def resolve_shell_binary(argv0: str, *, restricted_path: str) -> str | None:
    """Resolve *argv0* to an executable under *restricted_path*.

    Absolute paths are only accepted if their basename is allowlisted *and*
    the file resolves under a restricted PATH directory, or (POSIX) into a
    root-owned folder no one else may write (no /tmp/evil/git). On Ubuntu
    26.04 every coreutils program is a link from /usr/bin into
    /usr/lib/cargo/bin/coreutils/: refused, shell_exec ran no `ls`, `cat` or
    `sleep` there (CI's runner moved to 26.04 on 2026-11-16).
    """
    name = Path(argv0).name
    if os.name == "nt" and name.lower().endswith(".exe"):
        name = name[:-4]

    # Enumerate explicit absolute directories. shutil.which may implicitly
    # search the current directory on Windows, even with a supplied PATH.
    # Resolve symlinks before accepting a candidate from a trusted directory.
    suffixes = (".exe", ".com") if os.name == "nt" else ("",)
    for directory in restricted_path.split(os.pathsep):
        if not directory or not Path(directory).is_absolute():
            continue
        try:
            root = Path(directory).resolve()
            for suffix in suffixes:
                candidate = (root / (name + suffix)).resolve()
                if (candidate.is_file() and os.access(candidate, os.X_OK)
                        and (candidate.is_relative_to(root) or _root_owned(candidate))):
                    return str(candidate)
        except (OSError, RuntimeError):
            continue
    return None


def production_archive_allowed() -> bool:
    raw = (os.environ.get("KAZMA_SHELL_ALLOW_ARCHIVE") or "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    if is_production() and shell_strict_mode():
        return False
    return True


def shell_mutate_allowed() -> bool:
    """Whether shell_exec may run mkdir/cp/mv/touch after HITL.

    Multi-user/production defaults to read-only shell (use file_write tool).
    Opt in with ``KAZMA_SHELL_ALLOW_MUTATE=1``.
    """
    raw = (os.environ.get("KAZMA_SHELL_ALLOW_MUTATE") or "").strip().lower()
    if raw in ("1", "true", "on", "yes"):
        return True
    try:
        from kazma_core.tenant_isolation import multi_user_or_production

        if multi_user_or_production():
            return False
    except Exception:
        if is_production():
            return False
    return True
