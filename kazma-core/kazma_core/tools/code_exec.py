"""Sandboxed Python code execution tool.

Runs user-provided Python snippets with layered isolation:

0. **E2B Firecracker** (opt-in) — when ``KAZMA_E2B_API_KEY`` / ``E2B_API_KEY``
   is set. For untrusted / multi-user code. Kill-switch ``KAZMA_E2B=0``.
1. **Docker jail** (preferred on one trusted box) — ``--network none``, memory
   limit, read-only root, ephemeral tmpfs. Enabled by default when the
   ``docker`` CLI is on PATH, or forced via ``KAZMA_CODE_EXEC_DOCKER=1``.
2. **Local subprocess** fallback — ``python -I``, import blocklist, scrubbed
   env, resource limits (POSIX) / Job Object (Windows).

A person's code (Spaces S4-05, S4-05b, ``spaces.member_code.code_rule``):
anyone but the admin, once Spaces is enforced, runs only in a container --
never the local fallback, never E2B -- with no network unless the admin
allowed it for them where Kazma can hold it to the public internet; allowed,
the jail joins the ``kazma-egress`` network on Kazma's own engine
(``container_engine_setup.EGRESS_NETWORK``, checked as setup's before every
run; never the engine's default network, which reaches this computer, the
local network and cloud metadata) and the snippet may import the network
modules (:data:`_NETWORK_IMPORT_ROOTS`). The admin's code keeps its rules.

Usage::

    from kazma_core.tools.code_exec import python_exec
    result = await python_exec("print('hello')")
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import kazma_core.tools.file_write as _fw
from kazma_core.safety.install_guard import SITE_EXTENSIONS

__all__ = [
    "DEFAULT_DOCKER_IMAGE",
    "DEFAULT_TIMEOUT",
    "MAX_OUTPUT_CHARS",
    "MAX_TIMEOUT",
    "MEMORY_LIMIT_MB",
    "PYTHON_EXEC_DESCRIPTION",
    "docker_available",
    "jail_note_for_tool",
    "python_exec",
    "reset_docker_probe",
    "sandbox_refusal",
    "use_docker_jail",
]

logger = logging.getLogger(__name__)

# The 'resource' module is POSIX-only and does not exist on Windows.
try:
    import resource as _resource_module
except ImportError:
    _resource_module = None  # type: ignore[assignment]

MAX_OUTPUT_CHARS = 4000
DEFAULT_TIMEOUT = 30  # seconds
#: The longest run a call may ask for (2026-11, FA-120: the timeout the model
#: passed was used as it came; the tool call itself is cut at 120 s anyway).
MAX_TIMEOUT = 120  # seconds
MEMORY_LIMIT_MB = 512
DEFAULT_DOCKER_IMAGE = "python:3.12-slim"

# rlimits exist only on POSIX platforms (Unix/Linux/macOS); see _sandbox_argv.
_IS_UNIX = sys.platform != "win32" and _resource_module is not None

# Defense-in-depth for local fallback: block imports that enable network,
# process spawn, or native code escapes.
_BLOCKED_IMPORT_ROOTS: frozenset[str] = frozenset({
    # Network / process / native escapes
    "socket", "ssl", "select", "selectors",
    "subprocess", "multiprocessing", "concurrent",
    "ctypes", "cffi",
    "http", "urllib", "urllib3", "requests", "httpx", "aiohttp",
    "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc",
    "webbrowser", "pty", "fcntl", "resource",
    # Host FS / interpreter escapes (audit H3 — local fallback is not a jail)
    "os", "sys", "pathlib", "shutil", "io", "tempfile",
    "importlib", "runpy", "code", "codeop", "builtins",
    "pickle", "marshal", "shelve", "sqlite3",
    # What those are built on: the same functions under another name
    # (review of the install block, 2026-12-02: ``import nt`` ran
    # nt.system and nt.replace, ``_winapi.CreateProcess`` a program,
    # ``_io.FileIO`` wrote). tests/test_install_edits_refused.py reads every
    # private or system module a blocked module imports and fails on one
    # neither here nor in _BUILT_ON_BUT_HARMLESS.
    "nt", "posix", "_io", "_winapi", "_posixsubprocess", "msvcrt", "winreg", "_ctypes",
    "_cffi_backend", "_imp", "_frozen_importlib", "_frozen_importlib_external", "zipimport",
    "_pickle", "_sqlite3", "_multiprocessing", "_posixshmem", "_socket", "_ssl",
    "_xxsubinterpreters", "_xxinterpchannels", "_interpreters", "_testcapi",
    "_testinternalcapi",
    # Shipped modules that write files or start programs through C with no
    # audit event (Tcl's open and exec, an MSI database), and the one that
    # opens a file by a pipe's door (the guard holds its own copy).
    "tkinter", "_tkinter", "_msi", "_overlapped",
    # The path modules and glob hand out ``os`` itself (``glob.os.system``).
    "posixpath", "ntpath", "genericpath", "glob",
})

#: Private or system modules a blocked module imports that are no escape, and
#: why: the gate over the blocklist reads this register.
_BUILT_ON_BUT_HARMLESS: dict[str, str] = {
    "_collections_abc": "abstract container classes",
    "_weakrefset": "a set of weak references",
    "__future__": "compiler flags",
    "_typeshed": "type hints, never imported at run time",
    "_compat_pickle": "tables of old module names",
    "_warnings": "the warnings machinery",
    "_thread": "threads and locks: no file, process or native call",
    "_dummy_thread": "a stand-in for _thread",
    "_scproxy": "reads the proxy settings of macOS",
}

#: The network modules of the blocklist: importable by a snippet whose person
#: the admin allowed the network (Spaces S4-05b), which only ever runs in a
#: container on the filtered network. Process, native and host escapes stay
#: blocked whatever.
_NETWORK_IMPORT_ROOTS: frozenset[str] = frozenset({
    "socket", "ssl", "select", "selectors",
    "http", "urllib", "urllib3", "requests", "httpx", "aiohttp",
    "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc",
    "_socket", "_ssl",
})


#: What a snippet held to a container may import that the host's runner
#: blocks: ``glob`` hands out ``os``, an escape on the host only; in a
#: container the host's install is out of reach, and it is how a person's
#: code lists its workspace.
_CONTAINER_IMPORT_ROOTS: frozenset[str] = frozenset({"glob"})


def _blocked_roots(network: bool, container: bool = False) -> frozenset[str]:
    blocked = _BLOCKED_IMPORT_ROOTS - _NETWORK_IMPORT_ROOTS if network else _BLOCKED_IMPORT_ROOTS
    return blocked - _CONTAINER_IMPORT_ROOTS if container else blocked


#: Builtins the snippet may not call itself: the import blocklist is worthless
#: while they stay reachable, since a snippet needs no import to run arbitrary
#: logic through them (audit M-P10).
_BLOCKED_BUILTINS: tuple[str, ...] = ("exec", "eval", "compile", "breakpoint")

# The runner the snippet is embedded in. The restrictions apply to the
# SNIPPET'S OWN code -- its builtins are a copy with __import__ guarded and
# exec/eval/compile/breakpoint replaced -- and not to the process.
#
# They used to be applied to the process, by patching the builtins module.
# Python's import system loads every pure-Python module through those same
# builtins, and the standard library imports sys and os internally, so
# `import datetime`, `json`, `re`, `random`, `decimal`, `typing` and most of
# the rest died with "exec() is disabled" or "Import of 'sys' is blocked":
# 17 of 20 ordinary snippets failed (measured 2026-09-26), and an operator
# approved one date calculation three times before the model gave up on
# imports. None of that stopped a determined snippet -- in-process Python
# reaches os through the interpreter's own objects either way; the Docker and
# E2B tiers are the boundary (THREAT_MODEL.md section 2). What it is for is
# the snippet that writes `import os` or `exec(...)` itself, and that is
# still refused.
_SANDBOX_RUNNER = '''\
{guard}
# The output is read as UTF-8 (_format_output). Run with -I, the child
# ignores PYTHONIOENCODING and wrote the console's code page: a refusal's
# Arabic, and a snippet's own non-ASCII output, came back as escapes.
import sys as _sys_io
for _stream in (_sys_io.stdout, _sys_io.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
del _sys_io, _stream

# Auto-injected by kazma code_exec: the snippet runs with its own builtins.
import builtins as _b

def _make_snippet_builtins(_blocked, _blocked_calls, _real_import=_b.__import__):
    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = (name or "").split(".", 1)[0]
        if level == 0 and root in _blocked:
            raise ImportError(
                f"Import of {{name!r}} is blocked in the code_exec sandbox"
            )
        return _real_import(name, globals, locals, fromlist, level)

    def _blocked_builtin(_name):
        def _deny(*_a, **_kw):
            raise RuntimeError(f"{{_name}}() is disabled in the code_exec sandbox")
        return _deny

    table = dict(vars(_b))
    table["__import__"] = _safe_import
    for _name in _blocked_calls:
        table[_name] = _blocked_builtin(_name)
    return table

_snippet_globals = {{
    "__builtins__": _make_snippet_builtins(
        frozenset({blocked!r}), {blocked_calls!r},
    ),
    "__name__": "__main__",
    "__file__": "snippet.py",
}}
_snippet_code = compile({source!r}, "snippet.py", "exec")
del _b, _make_snippet_builtins
exec(_snippet_code, _snippet_globals)
'''


def _build_sandbox_script(code: str, *, network: bool = False, guard: str = "",
                          container: bool = False) -> str:
    """The file ``python_exec`` runs: the runner with *code* embedded.
    *network*: the person's code may use the network (Spaces S4-05b), so the
    network modules are not blocked. *guard*: the install guard's boot
    (``safety/install_guard_boot``), first thing, for a run on the host.
    *container*: the run is held to a container (:data:`_CONTAINER_IMPORT_ROOTS`).

    Tracebacks name ``snippet.py`` with the snippet's own line numbers.
    """
    return _SANDBOX_RUNNER.format(
        guard=guard,
        blocked=sorted(_blocked_roots(network, container)),
        blocked_calls=_BLOCKED_BUILTINS,
        source=code,
    )


def sandbox_refusal(code: str, *, network: bool | None = None,
                    container: bool | None = None) -> str | None:
    """Why the sandbox would refuse *code*, or None. *network*: whether the
    person's code may use the network (Spaces S4-05b; None reads it for the
    work running now -- the identity store, so off the loop).

    Read from the AST, so a comment or a string that merely mentions
    ``import os`` is not a refusal. Only what the snippet itself writes:
    a top-level ``import`` of a blocked module and a direct call to a
    blocked builtin. The commitment layer asks this BEFORE the approval
    card, so the operator is never asked to approve a snippet that cannot
    run (the sandbox refuses the same things at run time regardless).
    """
    import ast

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None  # the run reports the syntax error itself
    if network is None or container is None:
        from kazma_core.spaces.member_code import code_rule

        rule = code_rule()
        network = rule.network if network is None else network
        if container is None:
            container = rule.container_only or use_docker_jail()
    blocked = _blocked_roots(network, container)
    imports: list[str] = []
    calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports += [a.name for a in node.names if a.name.split(".", 1)[0] in blocked]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".", 1)[0] in blocked:
                imports.append(node.module)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _BLOCKED_BUILTINS
        ):
            calls.append(node.func.id + "()")
    if not imports and not calls:
        return None
    named = ", ".join(dict.fromkeys(imports + calls))
    return (
        f"python_exec's sandbox refuses {named}: snippets may not import "
        f"{', '.join(sorted(blocked))} or call "
        f"{', '.join(n + '()' for n in _BLOCKED_BUILTINS)}. The rest of the "
        "standard library (datetime, zoneinfo, json, re, math, statistics, "
        "decimal, collections, ...) works; for files use file_read / "
        "file_write, for commands shell_exec."
    )

# Cached docker availability probe
_docker_available: bool | None = None


def _docker_command(args: list[str], env: dict[str, str] | None = None):
    """How to run ``docker <args>`` (``docker_cli.docker_command``, the one
    decision: Kazma's own engine through wsl.exe, another through the docker
    CLI found on PATH, KAZMA_DOCKER_BIN or Docker's install folders -- a
    Docker Desktop update that dropped the CLI from PATH must not move the
    jail's code onto the host (auto mode) or refuse it (forced mode)). None
    when there is no way to reach a Docker engine."""
    from kazma_core.docker_cli import docker_command

    return docker_command(args, env=env)


#: A jail's container name: the prefix, then a fresh id per run.
JAIL_NAME_PREFIX = "kazma-code-"


def _kill_jail(name: str) -> None:
    """Stop a timed-out jail's container by its name.

    Killing the ``docker run`` client (or the wsl.exe carrying it) does not
    stop the container: it ran on until its own code ended, and on the
    wsl.exe route the distro's client stayed attached to it (review L1,
    2026-11-26). The broker stops its document jobs the same way."""
    import subprocess

    from kazma_core.security.child_env import tool_child_env

    docker = _docker_command(["kill", name], env=tool_child_env())
    if docker is None:
        logger.warning("[code_exec] the timed-out container %s could not be stopped: no way to reach Docker", name)
        return
    try:
        done = subprocess.run(  # nosec B603 - fixed argv through the one docker decision, no shell
            # docker.env is the secret-free environment above plus the
            # route's own entries (WSLENV, WSL_UTF8).
            docker.argv, env=tool_child_env(docker.env), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("[code_exec] the timed-out container %s could not be stopped: %s", name, type(exc).__name__)
        return
    if done.returncode != 0 and "no such container" not in (done.stderr or "").lower():
        logger.warning("[code_exec] the timed-out container %s could not be stopped (exit %s)", name, done.returncode)


def docker_available() -> bool:
    """True if a Docker engine can be reached (does not pull images)."""
    global _docker_available
    if _docker_available is not None:
        return _docker_available
    _docker_available = _docker_command(["version"]) is not None
    return _docker_available


def _production_or_multi_user_read() -> bool:
    """Production or multi-user mode; a failed read of the users raises."""
    from kazma_core.security.boot_guard import env_flag

    if env_flag("KAZMA_PRODUCTION"):
        return True
    from kazma_core.security.platform_rbac import multi_user_enabled

    return bool(multi_user_enabled())


def _production_or_multi_user() -> bool:
    try:
        return _production_or_multi_user_read()
    except Exception:
        logger.warning("[code_exec] execution policy unavailable; refusing host fallback", exc_info=True)
        return True


def _outside_the_owners_space() -> bool:
    """True once Spaces is enforced for work outside the owner's space, work
    bound to no space included. Reads ContextVars only."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID, current_scope, spaces_enforced

    if not spaces_enforced():
        return False
    bound = current_scope()
    return bound is None or bound.space_id != OWNER_SPACE_ID


def _docker_exec_forced() -> bool:
    """True when ``KAZMA_CODE_EXEC_DOCKER`` forces ``python_exec`` into a container.

    The tokens are the ones :func:`local_exec_forbidden` uses. There is no
    second list.
    """
    raw = (os.environ.get("KAZMA_CODE_EXEC_DOCKER") or "").strip().lower()
    return raw in {"force", "required", "1", "true", "on", "yes", "docker"}


def local_exec_forbidden() -> bool:
    """True when host-local python_exec fallback is banned.

    Production / multi-user always ban local fallback. Explicit
    ``KAZMA_CODE_EXEC_DOCKER=force|required`` also bans fallback.
    Lab opt-in: ``KAZMA_CODE_EXEC_ALLOW_LOCAL=1`` re-enables local even in
    production (not recommended). The person's and the space's rules come
    first; the install's are :func:`host_exec_banned_by_install`.
    """
    from kazma_core.spaces.member_code import code_rule

    # A person's code, anyone but the admin's, runs only in a container
    # (Spaces S4-05), wherever it runs and whatever the lab switch says.
    if code_rule().container_only:
        return True
    # Once Spaces is enforced, only the owner's space runs code on the
    # machine itself: every other space -- sandboxed, or a host space with a
    # root of its own (S1-34) -- a container or nothing, whatever the lab
    # switch says, since a computed path there reaches the vault and every
    # other space's files; work bound to no space, nothing. (Readiness, with
    # nothing bound, then asks for a container backend.)
    if _outside_the_owners_space():
        return True
    # A sandboxed space's code never runs on the machine itself (Spaces
    # S1-19, plan 4.8): a container or nothing, whatever the lab switch says.
    # A space whose kind cannot be read counts as sandboxed.
    from kazma_core.spaces.files import SpaceKindUnknown, in_sandboxed_space

    try:
        if in_sandboxed_space():
            return True
    except SpaceKindUnknown:  # fail closed: no host fallback
        logger.warning("[code_exec] the space's kind is unavailable; refusing host fallback", exc_info=True)
        return True
    return host_exec_banned_by_install()


def host_exec_banned_by_install(*, strict: bool = False) -> bool:
    """True when this install bans host-local python_exec for all its work.

    The install-wide half of :func:`local_exec_forbidden`: the strict
    execution profile (``container_required``), ``KAZMA_CODE_EXEC_DOCKER``
    forcing a container, or production / multi-user mode unless the lab
    switch ``KAZMA_CODE_EXEC_ALLOW_LOCAL=1`` re-allows the host. A failed
    settings read counts as banned (fail closed); with ``strict`` it raises
    instead, for a report that must say it could not judge
    (``kazma self-check``'s known-gap rule).
    """
    from kazma_core.safety.deployment_policy import container_required, policy_read_failures

    try:
        if container_required():
            return True
    except policy_read_failures():
        if strict:
            raise
        logger.warning("[code_exec] execution profile unavailable; refusing host fallback", exc_info=True)
        return True
    if _docker_exec_forced():
        return True
    if (os.environ.get("KAZMA_CODE_EXEC_ALLOW_LOCAL") or "").strip().lower() in (
        "1", "true", "on", "yes",
    ):
        return False
    return _production_or_multi_user_read() if strict else _production_or_multi_user()


def jail_note_for_tool(tool: str) -> str:
    """One line for HITL cards: Docker vs host. Empty for non-exec tools."""
    name = (tool or "").strip()
    if name == "shell_exec":
        try:
            from kazma_core.safety.post_hitl import host_shell_allowed

            if not host_shell_allowed():
                return (
                    "BLOCKED: host shell is disabled by the execution policy. "
                    "Use python_exec or the native file/git tools."
                )
        except Exception:
            pass
        return "This command runs on the HOST after Approve (allowlisted binaries)."
    if name not in ("python_exec", "code_exec"):
        return ""
    try:
        from kazma_core.sandbox.e2b import e2b_enabled

        if e2b_enabled():
            return "This attempts E2B after Approve; fallback depends on the execution policy."
        if use_docker_jail():
            if not local_exec_forbidden():
                return "This attempts Docker after Approve (no network); HOST fallback is permitted if Docker fails."
            from kazma_core.spaces.member_code import code_rule

            if code_rule().network:
                return ("This runs in Docker after Approve (the network allowed by the admin, the public "
                        "internet only).")
            return "This runs in Docker after Approve (no network)."
    except Exception:
        logger.debug("[code_exec] jail note probe failed", exc_info=True)
    return "This runs on the HOST after Approve."


def use_docker_jail() -> bool:
    """Whether python_exec should attempt a Docker jail.

    Env ``KAZMA_CODE_EXEC_DOCKER``:
      - ``1`` / ``true`` / ``on`` / ``force`` → force Docker
      - ``0`` / ``false`` / ``off`` → force local subprocess (ignored when
        production/multi-user forbids local)
      - ``auto`` / unset → Docker when CLI present; production still prefers Docker
    """
    if local_exec_forbidden():
        return True
    raw = (os.environ.get("KAZMA_CODE_EXEC_DOCKER") or "auto").strip().lower()
    if raw in ("0", "false", "off", "no", "local"):
        return False
    if raw in ("1", "true", "on", "yes", "docker", "force", "required"):
        return True
    return docker_available()


def reset_docker_probe() -> None:
    """Clear cached docker availability (tests)."""
    global _docker_available
    _docker_available = None


def _sandbox_argv(code_file: Path) -> list[str]:
    """The interpreter command, run under memory/CPU limits on POSIX.

    The limits used to be set by a ``preexec_fn``, which runs Python between
    fork and exec — documented as able to deadlock the child in a
    multi-threaded process, which the server always is (audit 2026-09-22).
    A launcher now sets them on itself and execs this command
    (``kazma_core.security.rlimits``). Best-effort, as before: a limit the
    host refuses does not stop the snippet. Windows uses a Job Object.
    """
    base = [sys.executable, "-I", str(code_file)]
    if not _IS_UNIX:
        return base
    from kazma_core.security.rlimits import limited_command

    return limited_command(
        base,
        memory_bytes=MEMORY_LIMIT_MB * 1024 * 1024,
        cpu_seconds=DEFAULT_TIMEOUT + 5,
        strict=False,
        posix=True,  # _IS_UNIX already made the platform decision
    )


def _assign_to_job_object(proc: Any) -> Any:
    """Windows Job Object memory + kill-on-close limits."""
    if sys.platform != "win32":
        return None

    try:
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
        JobObjectExtendedLimitInformation = 9

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        job_handle = kernel32.CreateJobObjectW(None, None)
        if not job_handle:
            return None

        limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = (
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY
        )
        limits.JobMemoryLimit = MEMORY_LIMIT_MB * 1024 * 1024

        res = kernel32.SetInformationJobObject(
            job_handle,
            JobObjectExtendedLimitInformation,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        )
        if not res:
            kernel32.CloseHandle(job_handle)
            return None

        raw_handle = None
        opened_handle = False

        if hasattr(proc, "pid") and proc.pid:
            # PROCESS_SET_QUOTA (0x0100) | PROCESS_TERMINATE (0x0001)
            raw_handle = kernel32.OpenProcess(0x0100 | 0x0001, False, proc.pid)
            if raw_handle:
                opened_handle = True

        if not raw_handle:
            proc_handle = None
            if (
                hasattr(proc, "_transport")
                and hasattr(proc._transport, "_proc")
                and hasattr(proc._transport._proc, "_handle")
            ):
                proc_handle = proc._transport._proc._handle
            if proc_handle is not None:
                try:
                    raw_handle = int(proc_handle)
                except (ValueError, TypeError):
                    raw_handle = None

        if raw_handle:
            try:
                res = kernel32.AssignProcessToJobObject(job_handle, int(raw_handle))
                if not res:
                    kernel32.CloseHandle(job_handle)
                    return None
                return job_handle
            finally:
                if opened_handle and raw_handle:
                    kernel32.CloseHandle(raw_handle)

        kernel32.CloseHandle(job_handle)
        return None
    except Exception as exc:
        logger.debug("[code_exec] Job Object failed: %s", exc, exc_info=True)
        return None


#: The snippet starts suspended on Windows and runs once its Job Object holds
#: it. ``sys.executable`` is the venv's launcher, which starts the real
#: interpreter at once: a job assigned a moment late holds only the launcher
#: (found in the document sandbox, DOC-A12, 2026-10-13).
_CREATE_SUSPENDED = 0x4


def _resume_process(proc: Any) -> bool:
    """Resume a snippet started suspended; False when it could not be."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        ntdll.NtResumeProcess.restype = wintypes.LONG
        handle = kernel32.OpenProcess(0x0800, False, int(proc.pid))  # PROCESS_SUSPEND_RESUME
        if not handle:
            return False
        try:
            return ntdll.NtResumeProcess(handle) >= 0
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        logger.warning("[code_exec] could not resume the snippet: %s", exc)
        return False


def _format_output(exit_code: int, stdout: bytes, stderr: bytes) -> str:
    out = stdout.decode(errors="replace")
    err = stderr.decode(errors="replace")
    combined = out
    if err:
        combined = (out + "\n" + err).strip() if out else err
    if len(combined) > MAX_OUTPUT_CHARS:
        original_len = len(combined)
        combined = (
            combined[:MAX_OUTPUT_CHARS]
            + f"\n[truncated {original_len - MAX_OUTPUT_CHARS} chars]"
        )
    parts = [f"[Exit code: {exit_code}]"]
    if combined:
        parts.append(combined)
    return "\n".join(parts)


async def _run_local_subprocess(code_file: Path, tmp_dir: str, timeout: int) -> str:
    """Local -I subprocess with import blocklist + resource limits."""
    python_dir = os.path.dirname(sys.executable)
    if sys.platform == "win32":
        sys_root = os.environ.get(
            "SystemRoot", os.path.join(os.environ.get("WINDIR", "C:\\Windows"))
        )
        sys32 = os.path.join(sys_root, "System32")
        path_env = f"{python_dir};{sys32};{sys_root}"
    else:
        path_parts = [python_dir]
        for part in (os.environ.get("PATH") or "").split(os.pathsep):
            p = part.strip()
            if not p:
                continue
            if p.startswith(("/home/", "/Users/", "/tmp", "/var/tmp")):
                continue
            if "/.venv" in p or "/venv" in p or "/site-packages" in p:
                continue
            path_parts.append(p)
        path_env = os.pathsep.join(path_parts) or python_dir

    child_env = {
        "PATH": path_env,
        "HOME": tmp_dir,
        "TMPDIR": tmp_dir,
        "TEMP": tmp_dir,
        "TMP": tmp_dir,
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        # One thread for numpy's BLAS: under the 512 MB job limit OpenBLAS's
        # per-thread buffers failed ("OpenBLAS error: Memory allocation").
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }
    if sys.platform == "win32":
        # Windows' own variables: without them a program expands
        # "%SystemDrive%\ProgramData\..." literally and creates that folder
        # in its working folder (tests/test_child_env_keeps_system_drive.py).
        for key in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR"):
            if os.environ.get(key):
                child_env[key] = os.environ[key]

    try:
        ws = await asyncio.to_thread(_fw._get_workspace)
        exec_cwd = str(ws) if ws and ws.exists() else tmp_dir
    except Exception:
        exec_cwd = tmp_dir

    subprocess_kwargs: dict[str, Any] = {
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "cwd": exec_cwd,
        "env": child_env,
    }
    if sys.platform == "win32":
        subprocess_kwargs["creationflags"] = _CREATE_SUSPENDED
    argv = _sandbox_argv(code_file)
    # At Windows' Low integrity level while the owner's switch is on
    # (security/low_integrity): the snippet's folder is labelled Low, the
    # workspace must be; refused before anything starts otherwise.
    from kazma_core.security.low_integrity import low_command

    argv = await asyncio.to_thread(low_command, argv, tool="python_exec", cwd=exec_cwd,
                                   env=child_env, scratch=[tmp_dir])
    not_started = "[Exit code: 125 — the snippet could not be started]"
    try:
        proc = await asyncio.create_subprocess_exec(*argv, **subprocess_kwargs)

        job_handle = None
        if sys.platform == "win32":
            job_handle = _assign_to_job_object(proc)
            if not _resume_process(proc):
                proc.kill()
                await proc.wait()
                if job_handle:
                    import ctypes

                    ctypes.windll.kernel32.CloseHandle(job_handle)
                return not_started

        try:
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                return f"[Exit code: 124 — timed out after {timeout}s]"
            return _format_output(proc.returncode or 0, stdout, stderr)
        finally:
            if sys.platform == "win32" and job_handle:
                try:
                    import ctypes

                    ctypes.windll.kernel32.CloseHandle(job_handle)
                except Exception:
                    pass
    except NotImplementedError:
        import subprocess

        sync_kwargs = subprocess_kwargs.copy()
        sync_kwargs["stdout"] = subprocess.PIPE
        sync_kwargs["stderr"] = subprocess.PIPE

        def _run_sync() -> str:
            p = subprocess.Popen(argv, **sync_kwargs)
            job = None
            if sys.platform == "win32":
                job = _assign_to_job_object(p)
                if not _resume_process(p):
                    p.kill()
                    p.wait()
                    if job:
                        import ctypes

                        ctypes.windll.kernel32.CloseHandle(job)
                    return not_started

            try:
                out, err = p.communicate(timeout=timeout)
                return _format_output(p.returncode or 0, out, err)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                return f"[Exit code: 124 — timed out after {timeout}s]"
            finally:
                if sys.platform == "win32" and job:
                    try:
                        import ctypes

                        ctypes.windll.kernel32.CloseHandle(job)
                    except Exception:
                        pass

        return await asyncio.to_thread(_run_sync)


def _mount_spec(*fields: str) -> str:
    """One ``--mount`` value. Docker reads it as a CSV record, so a field
    holding a comma or a quote is quoted whole (a path may hold either)."""
    out = []
    for field in fields:
        if "," in field or '"' in field:
            field = '"' + field.replace('"', '""') + '"'
        out.append(field)
    return ",".join(out)


def _workspace_mounts(ws: Path) -> list[str]:
    """The ``--mount`` arguments that show the workspace read-only, with
    Kazma's own folders and secret files inside it shown empty.

    The live workspace is the install folder: mounted whole, a snippet read
    ``/workspace/.env`` (the vault key, the database password), the data
    folder and ``.kazma`` (2026-11 functional audit). A folder is covered by
    an empty read-only tmpfs, a file by ``/dev/null``. Raises when the list
    cannot be worked out; the caller then mounts no workspace.
    """
    from pathlib import PurePosixPath

    from kazma_core.docker_cli import engine_host_path
    from kazma_core.store_registry import kazma_paths_inside
    from kazma_core.workspace.path_policy import sandbox_workspace_target

    host = ws.resolve()
    ws_path = str(host)
    # POSIX hosts mount the workspace at its own path so absolute paths
    # inside a snippet still resolve. A Windows path is not a valid container
    # path at all, so it lands on /workspace there.
    target = sandbox_workspace_target(ws_path)
    # The folder as the engine is told it: Docker Desktop takes a Windows
    # path, Kazma's own engine wants /g/... (2026-11-12). A folder that
    # engine cannot mount (a network share, a mapped or removable drive)
    # gets no workspace, and the reason is logged by the caller.
    src = engine_host_path(ws_path)
    if src is None:
        raise RuntimeError(f"Kazma's container engine cannot mount {ws_path} "
                           "(only fixed local drives can be mounted)")
    folders, files = kazma_paths_inside(host)

    def _inside(path: Path) -> str:
        return str(PurePosixPath(target) / path.relative_to(host).as_posix())

    args = ["--mount", _mount_spec("type=bind", f"src={src}", f"dst={target}", "ro")]
    for folder in folders:
        args += [
            "--mount",
            _mount_spec("type=tmpfs", f"dst={_inside(folder)}", "tmpfs-size=4096", "tmpfs-mode=0555"),
        ]
    for file in files:
        args += ["--mount", _mount_spec("type=bind", "src=/dev/null", f"dst={_inside(file)}", "ro")]
    return args


async def _run_docker_jail(code_file: Path, tmp_dir: str, timeout: int, *, network: bool = False) -> str:
    """Pipe the sandbox runner into a disposable Docker container (network
    none; the ``kazma-egress`` network when *network*: a person the admin
    allowed it, Spaces S4-05b). That network is checked as setup's before the
    run (its bridge the one the distro's rules name); one that is not refuses
    the run: never another network in its place.

    ``tmp_dir`` remains in the call contract shared with the local runner, but
    Docker never mounts it. Windows service-created private temporary folders
    can be unreadable to Docker Desktop even when workspace mounts work.
    """
    # Off the loop: the first lookup of a process applies the engine choice
    # (a settings read).
    if await asyncio.to_thread(_docker_command, ["version"]) is None:
        raise RuntimeError("docker CLI not found")

    image = (os.environ.get("KAZMA_CODE_EXEC_IMAGE") or DEFAULT_DOCKER_IMAGE).strip()
    joined = "none"
    if network:
        from kazma_core import container_engine_setup as engine
        from kazma_core.container_engine_setup import EGRESS_NETWORK

        if not await asyncio.to_thread(engine.egress_network_ok):
            raise RuntimeError(
                f"the filtered network ({EGRESS_NETWORK}) is not set up on Kazma's engine, or the engine "
                "does not answer (it may be starting): try again, then run `kazma setup engine`")
        # The rules themselves, now: a stamp and a network say the filter was
        # put in, not that its rules still hold (never a run on a bridge they
        # no longer filter).
        if not await asyncio.to_thread(engine.egress_rules_in_effect):
            raise RuntimeError(
                f"the filtered network's rules ({EGRESS_NETWORK}) are not in effect on Kazma's engine: "
                "run `kazma setup engine`")
        joined = EGRESS_NETWORK
    script = await asyncio.to_thread(code_file.read_bytes)
    # Mount only the workspace read-only; send source through stdin. No network.
    # --rm cleans up; --user avoids root when possible (numeric nobody).
    # `--mount`, not `-v`. The colon-delimited `-v src:dst:mode` form cannot
    # express a Windows path: `G:\work` contains a colon, so docker reads
    # "too many colons" and the daemon refuses with exit 125. That made the
    # entire Docker jail non-functional on Windows -- every `python_exec` under
    # `KAZMA_CODE_EXEC_DOCKER=force` failed, silently in the sense that it
    # looked like a docker problem rather than a Kazma one. Found 2026-09-12 by
    # running it rather than reading it. `--mount` takes comma-separated
    # key=value pairs and handles drive letters.
    mount_args: list[str] = []
    try:
        ws = await asyncio.to_thread(_fw._get_workspace)
        if ws and ws.exists():
            mount_args = await asyncio.to_thread(_workspace_mounts, ws)
    except Exception as exc:
        # Fail closed: a workspace whose Kazma files cannot be hidden, or
        # that the engine cannot mount, is not mounted at all, and the
        # snippet runs without it.
        logger.warning(
            "[code_exec] Docker jail runs without the workspace: %s", exc,
            exc_info=True,
        )

    import uuid

    jail = f"{JAIL_NAME_PREFIX}{uuid.uuid4().hex[:12]}"
    run_args = [
        "run", "--rm", "-i",
        "--name", jail,
        "--network", joined,
        "--memory", f"{MEMORY_LIMIT_MB}m",
        "--memory-swap", f"{MEMORY_LIMIT_MB}m",
        "--cpus", "1",
        "--pids-limit", "64",
        "--read-only",
        # Drop every capability and forbid regaining any. Docker's default
        # profile already drops most and applies seccomp, so this closes a gap
        # rather than a hole -- but `python -I` as nobody needs no capability at
        # all, so there is nothing to trade away. Named as missing in
        # docs/THREAT_MODEL.md when that page was written; this is it closed.
        # Verified against docker 29.7.2: the container still runs as 65534.
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
        "--tmpfs", "/var/tmp:rw,noexec,nosuid,size=16m",
        *mount_args,
        "-w", "/work",
        "--user", "65534:65534",  # nobody
        image,
        "python", "-I", "-",
    ]
    docker = await asyncio.to_thread(_docker_command, run_args)
    if docker is None:
        raise RuntimeError("docker CLI not found")
    cmd = docker.argv

    logger.info("[code_exec] Docker jail: image=%s timeout=%s network=%s", image, timeout, joined)
    label = f"[sandbox: docker network={joined} image={image}]"
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=docker.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(input=script), timeout=timeout + 15)
        except TimeoutError:
            await asyncio.to_thread(_kill_jail, jail)
            proc.kill()
            await proc.wait()
            return f"[Exit code: 124 — docker timed out after {timeout}s]"

        # Prefix so operators know isolation mode was used
        body = _format_output(proc.returncode or 0, stdout, stderr)
        return f"{label}\n{body}"
    except NotImplementedError:
        import subprocess

        def _run_docker_sync() -> str:
            p = subprocess.Popen(
                cmd, env=docker.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            try:
                out, err = p.communicate(input=script, timeout=timeout + 15)
                body_str = _format_output(p.returncode or 0, out, err)
                return f"{label}\n{body_str}"
            except subprocess.TimeoutExpired:
                _kill_jail(jail)
                p.kill()
                p.wait()
                return f"[Exit code: 124 — docker timed out after {timeout}s]"

        return await asyncio.to_thread(_run_docker_sync)


#: The tool's description, built from this module's limits so the two cannot
#: drift (2026-11, FA-120: it promised a 30 s cap the code did not apply, an
#: "isolated mode (no site-packages)" the venv's packages contradict, and
#: said nothing of the output cut at 4,000 characters).
PYTHON_EXEC_DESCRIPTION = (
    "Execute Python code in a sandboxed subprocess. Returns the exit code, stdout and stderr. "
    f"timeout: default {DEFAULT_TIMEOUT} s, at most {MAX_TIMEOUT} s. Memory: {MEMORY_LIMIT_MB} MB. "
    f"Output past {MAX_OUTPUT_CHARS:,} characters is cut and marked [truncated]. "
    "The install's own Python packages are importable (no user site-packages); no network "
    "in the container sandbox unless the admin allowed it for the person (then the public internet "
    "only). Use for calculations, data processing, prototyping. Run on this machine (no container), "
    "a package's native code loads only for " + ", ".join(sorted(SITE_EXTENSIONS)) + "."
)


async def _refuse_host_install_write(code: str) -> None:
    """Refuse, before a snippet runs on this machine, one that does more
    than read a path in Kazma's own install (``safety/install_edits``, live
    2026-12-01; ``safety/python_writes``). A container mounts the workspace
    read-only and E2B is elsewhere: each is its own boundary, so only the
    host run asks."""
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.install_edits import python_exec_install_refusal

    refused = await asyncio.to_thread(python_exec_install_refusal, code)
    if refused:
        raise RefusedBeforeEffect(refused)


async def _run_on_host(code: str, code_file: Path, tmp_dir: str, timeout: int) -> str:
    """Run *code* on this machine: refused first when its text does more than
    read a path in Kazma's install, then run with the install guard in its
    process (``safety/install_guard``, strict: what the text cannot see -- a
    path built at runtime, a process, a native call -- is refused as it
    happens; review of the install block's follow-ups)."""
    from kazma_core.safety.install_guard_boot import guard_bootstrap, guard_spec

    await _refuse_host_install_write(code)
    spec = await asyncio.to_thread(guard_spec, tool="python_exec", strict=True)
    boot = await asyncio.to_thread(guard_bootstrap, spec)
    await asyncio.to_thread(code_file.write_text, _build_sandbox_script(code, guard=boot),
                            encoding="utf-8")
    return await _run_local_subprocess(code_file, tmp_dir, timeout)


async def python_exec(code: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Execute Python code in a sandboxed environment.

    Order: E2B (if keyed) → Docker (``--network none``) → local subprocess
    with import blocklist. HITL still gates this tool before it runs.

    Args:
        code:    Python source code to execute.
        timeout: Maximum execution time in seconds (default 30, at most
            :data:`MAX_TIMEOUT`).

    Returns:
        Formatted output with exit code, stdout, and stderr.
    """
    try:
        timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    # Refusals before anything runs raise RefusedBeforeEffect: the registry
    # answers them as ordinary errors, never "effects unknown" (agent/tool_refusal).
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    if not code or not code.strip():
        raise RefusedBeforeEffect("No code provided.")

    from kazma_core.store_registry import is_config_file_name, store_refusal
    from kazma_core.workspace.path_policy import code_mentions_control_plane

    # The store list and the policy switches are settings reads (audit 2026-10-26 AUD-111).
    mentioned = await asyncio.to_thread(code_mentions_control_plane, code)
    if mentioned:
        # Normally refused before the approval card (commitment exec
        # resolver); this is the backstop when that layer is off.
        kind = (
            "Kazma configuration file — python_exec may not change it. "
            if is_config_file_name(mentioned)
            else "Kazma control-plane store — python_exec may not open it. "
        )
        raise RefusedBeforeEffect(kind + store_refusal(mentioned, door="python_exec"))

    from kazma_core.safety.deployment_policy import container_required, policy_read_failures

    try:
        strict_container = await asyncio.to_thread(container_required)
    except policy_read_failures():
        logger.warning("[code_exec] execution profile unavailable; refusing execution", exc_info=True)
        raise RefusedBeforeEffect("Execution policy is unavailable; execution refused.") from None
    try:
        from kazma_core.sandbox.e2b import e2b_enabled
        from kazma_core.sandbox.e2b import run_python as _e2b_run

        if not strict_container and await asyncio.to_thread(e2b_enabled):
            try:
                return await _e2b_run(code, timeout)
            except Exception as exc:
                if await asyncio.to_thread(local_exec_forbidden) and not await asyncio.to_thread(docker_available):
                    logger.error("[code_exec] E2B required but failed: %s", exc)
                    return f"[Exit code: 1]\nE2B sandbox failed: {exc}"
                logger.warning(
                    "[code_exec] E2B unavailable (%s) — Docker/local fallback", exc
                )
    except Exception:
        logger.debug("[code_exec] E2B probe failed", exc_info=True)

    from kazma_core.spaces.member_code import code_rule

    # The person's network allowance (Spaces S4-05b): only for code held to a
    # container, so the network modules are never unblocked on the host.
    rule = await asyncio.to_thread(code_rule)
    network = rule.container_only and rule.network
    tmp_dir = tempfile.mkdtemp(prefix="kazma_exec_")
    code_file = Path(tmp_dir) / "snippet.py"

    try:
        # The runner with the snippet embedded (its blocklist applies inside
        # Docker too, where it is belt-and-braces).
        # Built for the container; a fall-back to the host builds its own,
        # with the host's list and the install guard.
        await asyncio.to_thread(code_file.write_text,
                                _build_sandbox_script(code, network=network, container=True),
                                encoding="utf-8")
        no_local = await asyncio.to_thread(local_exec_forbidden)

        if await asyncio.to_thread(use_docker_jail):
            try:
                return await _run_docker_jail(code_file, tmp_dir, timeout, network=network)
            except Exception as exc:
                if no_local:
                    logger.error("[code_exec] Docker jail required but failed: %s", exc)
                    return f"[Exit code: 1]\nDocker jail failed: {exc}"
                logger.warning(
                    "[code_exec] Docker jail unavailable (%s) — local fallback", exc
                )
                local = await _run_on_host(code, code_file, tmp_dir, timeout)
                return f"[sandbox: local-fallback reason={exc}]\n{local}"

        if no_local:
            return (
                "[Exit code: 1]\nDocker jail required "
                "(KAZMA_PRODUCTION / multi-user / KAZMA_CODE_EXEC_DOCKER=force) "
                "but Docker is unavailable. Host-local python_exec is disabled."
            )

        return await _run_on_host(code, code_file, tmp_dir, timeout)

    finally:
        try:
            # A folder walk and its deletes: off the loop (FA-139).
            await asyncio.to_thread(shutil.rmtree, tmp_dir, ignore_errors=True)
        except Exception as exc:
            logger.debug("Temp dir cleanup failed: %s", exc)
