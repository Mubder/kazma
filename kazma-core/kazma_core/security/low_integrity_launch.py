"""Start one program at Windows' Low integrity level, then wait for it.

The runners that start code Kazma did not write (``python_exec`` on the
host, Kazma's pytest runs, ``shell_exec``) start this script in front of
their program when the owner's switch ``security.tool_integrity`` is on
(:func:`kazma_core.security.low_integrity.low_command` builds the line)::

    <base python> -I -S low_integrity_launch.py [--temp DIR] -- PROGRAM ARG...

It runs at the server's own level (Medium), as Kazma's code: stdlib only,
nothing of Kazma's imported, so ``-I -S`` start it with nothing a project
or an environment variable could put first. It

1. duplicates its own token and sets the Low mandatory label on the copy
   (``SetTokenInformation(TokenIntegrityLevel)``, SID ``S-1-16-4096``) --
   no account, no password, no elevation: a process may lower its own
   token;
2. starts PROGRAM with ``CreateProcessAsUserW`` and that token, suspended,
   with the same handles ``subprocess`` gives a child whose three standard
   streams are redirected: this process's stdin, stdout and stderr made
   inheritable, ``STARTF_USESTDHANDLES``, and a
   ``PROC_THREAD_ATTRIBUTE_HANDLE_LIST`` holding exactly those three, so
   no other handle crosses (``close_fds=True``). The environment and the
   working folder are this process's own (the runner set them), with
   ``TEMP``/``TMP``/``TMPDIR`` pointed at ``--temp`` when it is given;
3. reads the child's token back and goes on only when it is Low; puts the
   child in a job that ends it and everything it started when this process
   ends (the runner's timeout kills this process), resumes it and waits;
4. exits with the child's exit code.

Anything that fails before the child runs ends this process with
:data:`NOT_STARTED` and one line on stderr: the program is never started at
the server's level instead. Windows' no-write-up rule then refuses the
child (and every process it starts, native code included) a write to any
file or folder labelled higher than Low -- Kazma's install, its data, the
interpreter -- whatever the child's code does.
"""

from __future__ import annotations

import ctypes
import signal
import subprocess
import sys
from ctypes import wintypes

#: Exit code when the program could not be started at Low integrity.
NOT_STARTED = 126
#: Windows' mandatory label of the Low integrity level.
LOW_SID = "S-1-16-4096"
LOW_RID = 0x1000

_TOKEN_QUERY = 0x0008
_TOKEN_DUPLICATE = 0x0002
_TOKEN_ASSIGN_PRIMARY = 0x0001
_TOKEN_ADJUST_DEFAULT = 0x0080
_SECURITY_IMPERSONATION = 2
_TOKEN_PRIMARY = 1
_TOKEN_INTEGRITY_LEVEL = 25
_SE_GROUP_INTEGRITY = 0x20
_STARTF_USESTDHANDLES = 0x100
_EXTENDED_STARTUPINFO_PRESENT = 0x80000
_CREATE_SUSPENDED = 0x4
_CREATE_UNICODE_ENVIRONMENT = 0x400
#: No console window of its own: it writes to the handles it is given.
_CREATE_NO_WINDOW = 0x08000000
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x20002
_DUPLICATE_SAME_ACCESS = 0x2
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_EXTENDED_LIMIT_INFORMATION = 9
_INFINITE = 0xFFFFFFFF
_STD_HANDLES = (-10, -11, -12)  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
_INVALID_HANDLE = wintypes.HANDLE(-1).value


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _LaunchError(Exception):
    """The program could not be started at Low integrity; nothing ran."""


def _api() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    H, B, D, P = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p
    sig = {
        (k, "GetCurrentProcess"): ([], H),
        (k, "GetStdHandle"): ([D], H),
        (k, "DuplicateHandle"): ([H, H, H, ctypes.POINTER(H), D, B, D], B),
        (k, "CreateFileW"): ([wintypes.LPCWSTR, D, D, P, D, D, H], H),
        (k, "CloseHandle"): ([H], B),
        (k, "InitializeProcThreadAttributeList"): ([P, D, D, ctypes.POINTER(ctypes.c_size_t)], B),
        (k, "UpdateProcThreadAttribute"): ([P, D, ctypes.c_size_t, P, ctypes.c_size_t, P, P], B),
        (k, "DeleteProcThreadAttributeList"): ([P], None),
        (k, "CreateJobObjectW"): ([P, wintypes.LPCWSTR], H),
        (k, "SetInformationJobObject"): ([H, ctypes.c_int, P, D], B),
        (k, "AssignProcessToJobObject"): ([H, H], B),
        (k, "ResumeThread"): ([H], D),
        (k, "TerminateProcess"): ([H, wintypes.UINT], B),
        (k, "WaitForSingleObject"): ([H, D], D),
        (k, "GetExitCodeProcess"): ([H, ctypes.POINTER(D)], B),
        (k, "SetEnvironmentVariableW"): ([wintypes.LPCWSTR, wintypes.LPCWSTR], B),
        (k, "LocalFree"): ([P], P),
        (k, "ExitProcess"): ([wintypes.UINT], None),
        (a, "OpenProcessToken"): ([H, D, ctypes.POINTER(H)], B),
        (a, "DuplicateTokenEx"): ([H, D, P, ctypes.c_int, ctypes.c_int, ctypes.POINTER(H)], B),
        (a, "ConvertStringSidToSidW"): ([wintypes.LPCWSTR, ctypes.POINTER(P)], B),
        (a, "GetLengthSid"): ([P], D),
        (a, "SetTokenInformation"): ([H, ctypes.c_int, P, D], B),
        (a, "GetTokenInformation"): ([H, ctypes.c_int, P, D, ctypes.POINTER(D)], B),
        (a, "GetSidSubAuthorityCount"): ([P], ctypes.POINTER(ctypes.c_ubyte)),
        (a, "GetSidSubAuthority"): ([P, D], ctypes.POINTER(D)),
        (a, "CreateProcessAsUserW"): ([H, wintypes.LPCWSTR, wintypes.LPWSTR, P, P, B, D, P,
                                      wintypes.LPCWSTR, P, P], B),
    }
    for (dll, name), (args, res) in sig.items():
        fn = getattr(dll, name)
        fn.argtypes = args
        fn.restype = res
    return k, a


def _fail(what: str) -> _LaunchError:
    return _LaunchError(f"{what} (WinError {ctypes.get_last_error()})")


def _token_rid(advapi: ctypes.WinDLL, token: int) -> int:
    """The integrity level (the label's RID) of *token*."""
    need = wintypes.DWORD()
    advapi.GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(need))
    buf = ctypes.create_string_buffer(need.value or 64)
    if not advapi.GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, buf, len(buf), ctypes.byref(need)):
        raise _fail("could not read a token's integrity level")
    sid = _TokenMandatoryLabel.from_buffer(buf).Label.Sid
    count = advapi.GetSidSubAuthorityCount(sid).contents.value
    return int(advapi.GetSidSubAuthority(sid, count - 1).contents.value)


def _low_token(kernel: ctypes.WinDLL, advapi: ctypes.WinDLL) -> int:
    """A primary copy of this process's token, labelled Low."""
    own = wintypes.HANDLE()
    access = _TOKEN_DUPLICATE | _TOKEN_QUERY | _TOKEN_ADJUST_DEFAULT | _TOKEN_ASSIGN_PRIMARY
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), access, ctypes.byref(own)):
        raise _fail("could not open this process's token")
    low = wintypes.HANDLE()
    try:
        if not advapi.DuplicateTokenEx(own, 0, None, _SECURITY_IMPERSONATION, _TOKEN_PRIMARY,
                                       ctypes.byref(low)):
            raise _fail("could not copy this process's token")
    finally:
        kernel.CloseHandle(own)
    sid = ctypes.c_void_p()
    if not advapi.ConvertStringSidToSidW(LOW_SID, ctypes.byref(sid)):
        kernel.CloseHandle(low)
        raise _fail("could not build the Low label")
    try:
        label = _TokenMandatoryLabel(_SidAndAttributes(sid, _SE_GROUP_INTEGRITY))
        size = ctypes.sizeof(label) + advapi.GetLengthSid(sid)
        if not advapi.SetTokenInformation(low, _TOKEN_INTEGRITY_LEVEL, ctypes.byref(label), size):
            kernel.CloseHandle(low)
            raise _fail("could not set the Low label on the token")
    finally:
        kernel.LocalFree(sid)
    if _token_rid(advapi, low.value) != LOW_RID:
        kernel.CloseHandle(low)
        raise _LaunchError("the token's label did not read back as Low")
    return int(low.value)


def _inheritable_std_handles(kernel: ctypes.WinDLL) -> list[int]:
    """This process's three standard handles, each duplicated as
    inheritable (the null device for one this process does not have), as
    ``subprocess`` makes a redirected child's handles inheritable."""
    me = kernel.GetCurrentProcess()
    out: list[int] = []
    for which in _STD_HANDLES:
        handle = kernel.GetStdHandle(which)
        opened = None
        if not handle or handle == _INVALID_HANDLE:
            # GENERIC_READ | GENERIC_WRITE, shared read and write, OPEN_EXISTING
            opened = kernel.CreateFileW("NUL", 0xC0000000, 0x3, None, 3, 0, None)
            if not opened or opened == _INVALID_HANDLE:
                raise _fail("could not open the null device")
            handle = opened
        dup = wintypes.HANDLE()
        ok = kernel.DuplicateHandle(me, handle, me, ctypes.byref(dup), 0, True, _DUPLICATE_SAME_ACCESS)
        if opened is not None:
            kernel.CloseHandle(opened)
        if not ok:
            raise _fail("could not pass a standard handle on")
        out.append(int(dup.value))
    return out


def _kill_on_close_job(kernel: ctypes.WinDLL, process: int) -> int:
    """A job that ends *process* and all it starts when this process ends."""
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise _fail("could not create the child's job")
    info = _ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(job, _JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
                                           ctypes.sizeof(info))
            or not kernel.AssignProcessToJobObject(job, process)):
        error = _fail("could not hold the child in a job")
        kernel.CloseHandle(job)
        raise error
    return int(job)


def _start_low(argv: list[str]) -> tuple[int, int]:
    """Start *argv* at Low integrity, with this process's standard handles,
    environment and working folder. Returns ``(process handle, job
    handle)``; the child runs. Raises :class:`_LaunchError` with the child
    ended (or never created) when any step fails."""
    kernel, advapi = _api()
    token = _low_token(kernel, advapi)
    handles = _inheritable_std_handles(kernel)
    size = ctypes.c_size_t()
    kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    listed = (wintypes.HANDLE * 3)(*handles)
    pi = _ProcessInformation()
    created = False
    started = False
    try:
        if not kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
            raise _fail("could not prepare the handle list")
        try:
            if not kernel.UpdateProcThreadAttribute(attributes, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                    listed, ctypes.sizeof(listed), None, None):
                raise _fail("could not limit the handles the child gets")
            info = _StartupInfoEx()
            info.StartupInfo.cb = ctypes.sizeof(info)
            info.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            info.StartupInfo.hStdInput, info.StartupInfo.hStdOutput, info.StartupInfo.hStdError = handles
            info.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            flags = (_EXTENDED_STARTUPINFO_PRESENT | _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT
                     | _CREATE_NO_WINDOW)
            if not advapi.CreateProcessAsUserW(token, None, line, None, None, True, flags, None, None,
                                               ctypes.byref(info), ctypes.byref(pi)):
                raise _fail(f"could not start {argv[0]} at Low integrity")
            created = True
        finally:
            kernel.DeleteProcThreadAttributeList(attributes)
        child_token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(pi.hProcess, _TOKEN_QUERY, ctypes.byref(child_token)):
            raise _fail("could not read the child's token")
        try:
            if _token_rid(advapi, child_token.value) != LOW_RID:
                raise _LaunchError("the child's token is not Low")
        finally:
            kernel.CloseHandle(child_token)
        job = _kill_on_close_job(kernel, pi.hProcess)
        if kernel.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            kernel.CloseHandle(job)
            raise _fail("could not resume the child")
        started = True
        return int(pi.hProcess), job
    finally:
        if created and not started:  # never left running when a step failed
            kernel.TerminateProcess(pi.hProcess, NOT_STARTED)
            kernel.CloseHandle(pi.hProcess)
        if created:
            kernel.CloseHandle(pi.hThread)
        for handle in handles:
            kernel.CloseHandle(handle)
        kernel.CloseHandle(token)


def _parse(args: list[str]) -> tuple[dict[str, str], list[str]]:
    options: dict[str, str] = {}
    while args and args[0] != "--":
        if args[0] in ("--temp", "--home") and len(args) > 1:
            options[args[0][2:]], args = args[1], args[2:]
        else:
            raise _LaunchError(f"unknown option {args[0]!r}")
    if len(args) < 2:
        raise _LaunchError("no program after --")
    return options, args[1:]


def _child_variables(options: dict[str, str]) -> dict[str, str]:
    """What the child's environment gets from ``--home`` (its profile, its
    AppData, its temporary folder and npm's cache, all in that folder) and
    ``--temp`` (its temporary folder, which wins)."""
    import os

    out: dict[str, str] = {}
    home = options.get("home")
    if home:
        local = os.path.join(home, "AppData", "Local")
        out.update({"HOME": home, "USERPROFILE": home, "APPDATA": os.path.join(home, "AppData", "Roaming"),
                    "LOCALAPPDATA": local, "npm_config_cache": os.path.join(local, "npm-cache")})
        for name in ("TEMP", "TMP", "TMPDIR"):
            out[name] = os.path.join(home, "tmp")
    if options.get("temp"):
        for name in ("TEMP", "TMP", "TMPDIR"):
            out[name] = options["temp"]
    return out


def main(args: list[str]) -> int:
    """Run the program in *args* (``[--temp DIR] [--home DIR] -- PROGRAM
    ARG...``) at Low integrity; its exit code, or :data:`NOT_STARTED`."""
    if sys.platform != "win32":
        sys.stderr.write("kazma low-integrity launcher: Windows only\n")
        return NOT_STARTED
    # The child has no console of its own (CREATE_NO_WINDOW); a Ctrl+C at
    # this console ends nothing here: the runner ends this process, and the
    # child's job with it.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        options, argv = _parse(list(args))
        kernel, _advapi = _api()
        for name, value in _child_variables(options).items():
            if not kernel.SetEnvironmentVariableW(name, value):
                raise _fail(f"could not set the child's {name}")
        process, job = _start_low(argv)
    except _LaunchError as exc:
        sys.stderr.write(f"kazma low-integrity launcher: not started: {exc}\n")
        sys.stderr.flush()
        return NOT_STARTED
    kernel.WaitForSingleObject(process, _INFINITE)
    code = wintypes.DWORD()
    if not kernel.GetExitCodeProcess(process, ctypes.byref(code)):
        code.value = 1
    kernel.CloseHandle(process)
    kernel.CloseHandle(job)  # ends what the child left running
    return int(code.value)


if __name__ == "__main__":
    _code = main(sys.argv[1:])
    sys.stderr.flush()
    sys.stdout.flush()
    if sys.platform == "win32":
        # Exit codes are 32-bit unsigned (0xC0000005); sys.exit takes a C long.
        ctypes.WinDLL("kernel32").ExitProcess(ctypes.c_uint(_code & 0xFFFFFFFF))
    raise SystemExit(_code)
