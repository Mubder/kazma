"""The install guard: a PEP 578 audit hook in every process Kazma starts to run
code it did not write on this machine.

The text checks (``safety/python_writes``, ``safety/shell_paths``) read what
a snippet or a command says before it runs; they cannot see what code does
at run time. So the process itself refuses, as it happens (:func:`install`,
the first thing the process runs):

- a change to Kazma's install's code -- a file opened to write, created,
  removed, renamed, its mode or times changed, a copy or archive made into
  it, ``CreateFile`` with write access -- and a move or delete of a folder
  that holds it; any link or junction at all (its target could change
  between this look and the system's use). A path is read as the operating
  system will use it: its exact text (never through the object's own
  methods), made absolute and folded as Windows folds it, its links followed
  (a removal: the name itself), a device or share spelling mapped to its
  drive; a device or share of this machine that cannot be mapped is refused,
  and so is an argument that cannot be read as plain text;
- starting a process, except (outside strict mode) a Python interpreter of
  this install that carries the guard into its child (the guard's folder
  the only ``PYTHONPATH`` entry, options read as Python reads them, no
  start-up variable that reads a file); signalling another process;
- native code: a call through ``ctypes``, a SQLite extension, loading a module
  that bridges to native code or makes a second interpreter (at the import
  and at the module loader), a write to the registry. Loading a library is
  not refused (``import ctypes`` loads kernel32 on Windows, and numpy and
  pandas must import);
- another audit hook, and walking the garbage collector's objects; with
  ``strict`` (``python_exec``'s runner), tracing and other threads' frames.

**Defence in depth, not a boundary.** The guard runs inside an interpreter
the code it watches controls. Its own state is immutable and unreachable by
name: the functions that run on each event are copies made at install time
with empty globals, every builtin and every datum handed to them as default
arguments that are tuples and frozensets to their leaves (the gates in
``tests/test_install_edits_refused.py`` read their bytecode for a global
name and the type of every leaf), the module leaves ``sys.modules``, and replacing
their code or defaults is refused; it calls only C functions that raise no
event, so it never re-enters itself and keeps no flag. A path object is read
from its own text slot only while its type's ``__fspath__`` and ``__str__``
are the originals (patching a type raises no event; a patched one is read as
unreadable). What it cannot stop: a
native extension module the code loads, and an attack on the interpreter
itself. The boundary for those is the operating system's (the proposal for an
integrity level on tool processes).

This module imports nothing of Kazma's: its source is run in the child
process (``safety/install_guard_boot``) with the install's code roots and
this machine's names handed to it.
"""

from __future__ import annotations

import sys

__all__ = [
    "GUARD_EVENTS",
    "NATIVE_READS",
    "LINK_EVENTS",
    "NATIVE_BRIDGES",
    "NATIVE_EVENTS",
    "NOT_A_CHANGE",
    "PROCESS_EVENTS",
    "REGISTRY_WRITES",
    "STRICT_EVENTS",
    "TREE_EVENTS",
    "WRITE_EVENTS",
    "install",
]

#: Events that change a file, and the positions of the arguments naming the
#: files they change (``open`` and ``_winapi.CreateFile`` are read by their
#: mode and access instead).
WRITE_EVENTS: dict[str, tuple[int, ...]] = {
    "os.remove": (0,), "os.rename": (0, 1), "os.mkdir": (0,), "os.rmdir": (0,),
    "os.symlink": (0, 1), "os.link": (0, 1), "os.chmod": (0,), "os.chown": (0,),
    "os.chflags": (0,), "os.truncate": (0,), "os.utime": (0,), "os.setxattr": (0,),
    "os.removexattr": (0,), "shutil.copyfile": (1,), "shutil.copymode": (1,),
    "shutil.copystat": (1,), "shutil.copytree": (1,), "shutil.move": (0, 1),
    "shutil.rmtree": (0,), "shutil.chown": (0,), "shutil.make_archive": (0,),
    "shutil.unpack_archive": (1,), "tempfile.mkstemp": (0,), "tempfile.mkdtemp": (0,),
    "_winapi.CreateJunction": (0, 1), "_winapi.CopyFile2": (1,), "sqlite3.connect": (0,),
}

#: Links are not made at all in a guarded process: a link whose target is
#: changed between the guard's look and the system's use would point a path
#: the guard judged elsewhere (a junction flipped between a decoy and the
#: install's folder won the race).
LINK_EVENTS: frozenset[str] = frozenset({"os.symlink", "_winapi.CreateJunction"})

#: Events that remove the name they are given, not what a link there points
#: to: judged by the link itself (its folder resolved, its own name kept).
_OWN_NAME: frozenset[tuple[str, int]] = frozenset({("os.remove", 0), ("os.rmdir", 0)})

#: Where an event names the folder a relative path of it is read in
#: (``dir_fd``): (event, path position) -> argument position.
_DIR_FD: dict[tuple[str, int], int] = {
    ("os.remove", 0): 1, ("os.rmdir", 0): 1, ("os.mkdir", 0): 2, ("os.chmod", 0): 2,
    ("os.chown", 0): 3, ("os.utime", 0): 3, ("os.symlink", 1): 2, ("os.rename", 0): 2,
    ("os.rename", 1): 3, ("os.link", 0): 2, ("os.link", 1): 3, ("shutil.rmtree", 0): 1,
}

#: Events whose first path may not even hold the install: a move or a delete
#: of a whole folder.
TREE_EVENTS: frozenset[str] = frozenset({"os.rename", "os.rmdir", "shutil.move",
                                         "shutil.rmtree"})

#: Events that start a process or signal one. A Python interpreter of this
#: install that carries the guard may start (``subprocess.Popen``,
#: ``os.posix_spawn``, ``os.exec``, ``os.spawn``, ``_winapi.CreateProcess``
#: outside strict mode); everything else is refused.
PROCESS_EVENTS: frozenset[str] = frozenset({
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
    "os.forkpty", "os.startfile", "os.startfile/2", "pty.spawn", "_winapi.CreateProcess",
    "_winapi.OpenProcess", "_winapi.TerminateProcess", "_posixsubprocess.fork_exec",
    "os.kill", "os.killpg", "signal.pthread_kill", "webbrowser.open", "ensurepip.bootstrap",
    "sys.remote_exec", "cpython.remote_debugger_script",
})

#: Process events whose program and arguments the guard reads to let a
#: guarded Python child start: event -> (program, arguments, environment)
#: positions. ``_winapi.CreateProcess`` is not one: its event does not carry
#: the command line readably, so outside strict mode it is judged on the
#: arguments ``subprocess.Popen._execute_child`` hands it (the caller's frame,
#: read as the call is made), and refused from any other caller.
_CHILD_EVENTS: dict[str, tuple[int, int, int]] = {
    "subprocess.Popen": (0, 1, 3), "os.posix_spawn": (0, 1, 2), "os.exec": (0, 1, 2),
    "os.spawn": (1, 2, 3),
}

#: Events that load or call native code, which no hook sees inside.
NATIVE_EVENTS: frozenset[str] = frozenset({
    "ctypes.call_function", "ctypes.cdata", "ctypes.cdata/buffer", "ctypes.PyObj_FromPtr",
    "ctypes.memoryview_at", "sqlite3.enable_load_extension", "sqlite3.load_extension",
})

#: Writes to the Windows registry: a value there (an environment variable, a
#: program the command processor runs) runs code with no guard.
REGISTRY_WRITES: frozenset[str] = frozenset({
    "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.SetValue",
    "winreg.SaveKey", "winreg.LoadKey", "winreg.DisableReflectionKey",
    "winreg.EnableReflectionKey",
})

#: Functions a native call may reach in a guarded process, by library: each
#: reads the console, the clock or this process's own state, or changes the
#: console's look (colorama at pytest's start, rich, click, tqdm). None opens,
#: writes or deletes a file, starts a process or touches the registry. The
#: guard judges a call by the address it calls (an interpreter that audits
#: each foreign call, 3.14 on, names it): one of these is let through,
#: anything else refused. What such a function writes is the memory it is
#: handed; code that points one at the interpreter's own memory attacks the
#: interpreter, which no hook stops (the operating system's boundary does).
NATIVE_READS: dict[str, tuple[str, ...]] = {
    "kernel32": (
        # the console
        "GetStdHandle", "GetConsoleMode", "SetConsoleMode", "GetConsoleScreenBufferInfo",
        "GetConsoleScreenBufferInfoEx", "SetConsoleTextAttribute", "SetConsoleCursorPosition",
        "GetConsoleCursorInfo", "SetConsoleCursorInfo", "FillConsoleOutputCharacterA",
        "FillConsoleOutputCharacterW", "FillConsoleOutputAttribute", "SetConsoleTitleA",
        "SetConsoleTitleW", "GetConsoleTitleW", "GetConsoleCP", "GetConsoleOutputCP",
        "GetConsoleWindow", "GetNumberOfConsoleInputEvents", "WriteConsoleW", "ReadConsoleW",
        "GetFileType",
        # the clock
        "QueryPerformanceCounter", "QueryPerformanceFrequency", "GetTickCount", "GetTickCount64",
        "GetSystemTimeAsFileTime", "GetSystemTimePreciseAsFileTime", "GetLocalTime",
        "GetSystemTime", "GetTimeZoneInformation", "GetDynamicTimeZoneInformation",
        # this process and machine, read
        "GetCurrentProcess", "GetCurrentProcessId", "GetCurrentThread", "GetCurrentThreadId",
        "GetLastError", "SetLastError", "GetSystemInfo", "GetNativeSystemInfo",
        "GlobalMemoryStatusEx", "GetACP", "GetOEMCP", "GetUserDefaultLocaleName",
        "GetUserDefaultUILanguage", "IsDebuggerPresent", "GetCommandLineW", "LocalFree",
    ),
    "shell32": ("CommandLineToArgvW",),
}



#: Events refused only in strict mode (``python_exec``'s runner): a test run
#: keeps them (coverage, a debugger).
STRICT_EVENTS: frozenset[str] = frozenset({
    "sys.settrace", "sys.setprofile", "sys.monitoring.register_callback", "sys._current_frames",
    "sys._current_exceptions", "pdb.Pdb", "pdb.set_trace",
})

#: Events refused in every guarded process: another audit hook (it would run
#: after this one and could change what this one judged, a child's
#: environment), and the garbage collector's walks (they hand back any
#: object of the process, the module loader this guard keeps among them).
GUARD_EVENTS: frozenset[str] = frozenset({
    "sys.addaudithook", "gc.get_objects", "gc.get_referrers", "gc.get_referents",
})

#: Modules whose loading is refused (any part of a dotted name, at the
#: import and at the loader that makes a built-in or extension module, which
#: ``importlib.util.module_from_spec`` reaches with no import event): bridges
#: to native code no audit event sees, the modules that make a second
#: interpreter (which has none of this guard's hooks), and CPython's own
#: C-API test modules.
NATIVE_BRIDGES: frozenset[str] = frozenset({
    "_cffi_backend", "win32api", "win32file", "win32process", "win32service", "win32con",
    "pythoncom", "pywintypes", "_win32sysloader",
    "_xxsubinterpreters", "_interpreters", "_xxinterpchannels", "_interpchannels",
    "_interpqueues", "_xxinterpqueues",
    "_testcapi", "_testinternalcapi", "_testlimitedcapi", "_testmultiphase", "_testsinglephase",
    "_testbuffer", "_testclinic", "_testclinic_limited", "_testconsole", "_testimportmultiple",
    "_ctypes_test", "_xxtestfuzz", "xxsubtype", "xxlimited", "xxlimited_35",
    "_testexternalinspection", "_remote_debugging",
})

#: Environment variables a guarded process may not set or unset, and a
#: child's environment may not hold: those Python reads at its start
#: (``PYTHON*``: where the guard and the standard library are found, a
#: bytecode cache, the user's site folder, a virtual environment) and the
#: loader's own (``LD_*``, ``DYLD_*``: a library preloaded into a child).
_GUARDED_ENVIRONMENT = ("PYTHON", "LD_", "DYLD_", "__PYVENV_LAUNCHER__")

#: ``PYTHON*`` variables that read no file and load no module at a child's
#: start (the server sets some for its children: encoding, buffering, no
#: bytecode written). ``PYTHONPATH`` (the guard's folder alone) and
#: ``PYTHONNOUSERSITE`` are the guard's own.
_HARMLESS_START = frozenset({
    "PYTHONIOENCODING", "PYTHONUTF8", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
    "PYTHONHASHSEED", "PYTHONFAULTHANDLER", "PYTHONLEGACYWINDOWSSTDIO",
    "PYTHONLEGACYWINDOWSFSENCODING", "PYTHONDEVMODE", "PYTHONTRACEMALLOC",
    "PYTHONINTMAXSTRDIGITS", "PYTHONSAFEPATH", "PYTHONASYNCIODEBUG", "PYTHONCOERCECLOCALE",
    "PYTHONOPTIMIZE", "PYTHONVERBOSE", "PYTHONNODEBUGRANGES", "PYTHONWARNDEFAULTENCODING",
    "PYTHON_CPU_COUNT", "PYTHON_COLORS",
})

#: Endings that make a file at the install's top level importable by an
#: interpreter that starts there.
_IMPORTABLE = (".py", ".pyc", ".pyd", ".pyw", ".so", ".pth")

#: Every other event the interpreter raises, and why it changes no file,
#: starts no process and runs no native code. Strings in the interpreter's
#: binaries that look like events but are a type's or a module's name are
#: here too, so the gate's reading of the binaries is complete.
NOT_A_CHANGE: dict[str, str] = {
    "open": "read by its mode (a write is a change)",
    "_winapi.CreateFile": "read by its access and disposition (a write is a change)",
    "import": "read for NATIVE_BRIDGES (every part of the name); importing code changes no "
              "file",
    "exec": "runs code in this process, whose events are audited",
    "compile": "makes a code object",
    "setopencode": "the hook that opens code files",
    "os.chdir": "the working folder of this process",
    "os.listdir": "reads a folder", "os.scandir": "reads a folder", "os.walk": "reads a tree",
    "os.fwalk": "reads a tree", "os.listdrives": "lists drives", "os.listmounts": "lists mounts",
    "os.listvolumes": "lists volumes", "os.getxattr": "reads an attribute",
    "os.listxattr": "reads attributes", "os.lockf": "locks an open file",
    "os.putenv": "this process's environment (what Python and the loader read at a "
                 "child's start is kept)",
    "os.unsetenv": "as os.putenv",
    "glob.glob": "reads folders", "glob.glob/2": "reads folders",
    "pathlib.Path.glob": "reads folders", "pathlib.Path.rglob": "reads folders",
    "pathlib.Path.walk": "reads a tree",
    "mmap.__new__": "maps a file already opened (a write open is a change)",
    "msvcrt.get_osfhandle": "a handle of an open file", "msvcrt.open_osfhandle":
    "a file of an open handle", "msvcrt.locking": "locks an open file",
    "fcntl.fcntl": "controls an open file", "fcntl.flock": "locks an open file",
    "fcntl.ioctl": "controls an open device", "fcntl.lockf": "locks an open file",
    "resource.prlimit": "this process's limits", "resource.setrlimit": "this process's limits",
    "syslog.openlog": "the system log", "syslog.syslog": "the system log",
    "syslog.closelog": "the system log", "syslog.setlogmask": "the system log",
    "_winapi.CreateNamedPipe": "a pipe, not a file", "_winapi.CreatePipe": "a pipe",
    "_thread.start_new_thread": "a thread of this process (the guard keeps no per-thread state)",
    "_thread.start_joinable_thread": "a thread of this process",
    "sqlite3.connect/handle": "a connection already open",
    "socket.__new__": "the network, not a file", "socket.bind": "the network",
    "socket.connect": "the network", "socket.getaddrinfo": "the network",
    "socket.gethostbyaddr": "the network", "socket.gethostbyname": "the network",
    "socket.gethostname": "the network", "socket.getnameinfo": "the network",
    "socket.getservbyname": "the network", "socket.getservbyport": "the network",
    "socket.sendmsg": "the network", "socket.sendto": "the network",
    "socket.sethostname": "the machine's name, not a file",
    "http.client.connect": "the network", "http.client.send": "the network",
    "urllib.Request": "the network", "ftplib.connect": "the network",
    "ftplib.sendcmd": "the network", "imaplib.open": "the network", "imaplib.send": "the network",
    "nntplib.connect": "the network", "nntplib.putline": "the network",
    "poplib.connect": "the network", "poplib.putline": "the network",
    "smtplib.connect": "the network", "smtplib.send": "the network",
    "telnetlib.Telnet.open": "the network", "telnetlib.Telnet.write": "the network",
    "winreg.EnumKey": "reads the registry", "winreg.EnumValue": "reads the registry",
    "winreg.ConnectRegistry": "a handle to read a registry (dateutil's time zones, under "
                              "pandas); a write through it is its own event, refused",
    "winreg.ExpandEnvironmentStrings": "text", "winreg.OpenKey": "opens a key",
    "winreg.OpenKey/result": "opens a key", "winreg.PyHKEY.Detach": "a handle",
    "winreg.QueryInfoKey": "reads the registry", "winreg.QueryReflectionKey": "reads the registry",
    "winreg.QueryValue": "reads the registry",
    "ctypes.dlopen": "loads a library (a call into it is refused)",
    "ctypes.dlsym": "finds a function (a call is refused)",
    "ctypes.dlsym/handle": "finds a function (a call is refused)",
    "os.add_dll_directory": "where Windows finds an extension's DLLs (numpy's)",
    "ctypes.addressof": "an address, no call", "ctypes.create_string_buffer": "a buffer",
    "ctypes.create_unicode_buffer": "a buffer", "ctypes.get_errno": "reads errno",
    "ctypes.set_errno": "sets errno", "ctypes.get_last_error": "reads an error code",
    "ctypes.set_last_error": "sets an error code", "ctypes.set_exception": "an exception code",
    "ctypes.seh_exception": "an exception code", "ctypes.string_at": "reads memory",
    "ctypes.wstring_at": "reads memory",
    "array.__new__": "an array", "builtins.breakpoint": "the debugger hook",
    "builtins.id": "an object's id", "builtins.input": "reads input",
    "builtins.input/result": "reads input", "code.__new__": "a code object",
    "function.__new__": "a function",
    "object.__getattr__": "a frame's or a code's member: the guard's state is tuples and "
                          "frozensets; the code of its module loader (and of a frame of it) "
                          "is refused",
    "object.__setattr__": "an attribute of a function or a type's special one (the guard's own "
                          "functions are refused; a path type whose text members were replaced "
                          "is read as unreadable, not refused, since that raises no event)",
    "object.__delattr__": "as object.__setattr__",
    "marshal.dumps": "bytes", "marshal.load": "reads bytes", "marshal.loads": "reads bytes",
    "pickle.find_class": "a class to unpickle (what it runs is audited)",
    "cpython.PyInterpreterState_New": "an interpreter: the modules that make one are refused "
    "where they load (NATIVE_BRIDGES); 3.14 raises no event here, and refusing it crashes 3.12",
    "cpython.PyInterpreterState_Clear":
    "an interpreter", "cpython._PySys_ClearAuditHooks": "shutdown", "cpython.run_command":
    "startup", "cpython.run_file": "startup", "cpython.run_interactivehook": "startup",
    "cpython.run_module": "startup", "cpython.run_startup": "startup", "cpython.run_stdin":
    "startup", "cpython.PyConfig_Set": "the interpreter's own settings",
    "sys.excepthook": "the exception hook", "sys.unraisablehook": "the unraisable hook",
    "sys._getframe": "a frame of the caller's own stack", "sys._getframemodulename": "a name",
    "sys.set_asyncgen_hooks_finalizer": "a hook",
    "sys.set_asyncgen_hooks_firstiter": "a hook", "sys.set_asyncgen_hook_finalizer": "a hook",
    "sys.set_asyncgen_hook_firstiter": "a hook", "time.sleep": "waits",
    # Strings in the binaries that are a type's, a module's or a field's name.
    "nt.ScandirIterator": "a type's name", "posix.ScandirIterator": "a type's name",
    "_thread._localdummy": "a type's name", "_thread.lock": "a type's name",
    "array.arrayiterator": "a type's name", "sqlite3.Statement": "a type's name",
    "sqlite3.dump": "a module's name", "winreg.PyHKEY": "a type's name",
    "sys.getwindowsversion": "a type's name", "sys.legacy_event_handler": "a type's name",
    "sys.monitoring.branch_event_handler": "a type's name", "ctypes.error_object": "a name",
    "ctypes._layout": "a module's name", "msvcrt.lib": "a file's name", "code.h": "a file's name",
    "gc.safepoint_poll": "a function's name",
}

# ── what runs on each event ──────────────────────────────────────────────
#
# These functions run inside the process the guard watches. Each is copied
# at install time with empty globals and its state handed in as arguments:
# they name no global (the gate reads their bytecode), so nothing the watched
# code can reach changes what they do. ``k`` is the builtins they use, ``c``
# the install and the machine, ``e`` the event tables, ``f`` the copies
# themselves. Every container among them is a tuple or a frozenset (gate: the
# type of every leaf), so a value read out of a frame of theirs cannot be
# used to change one.


def _text_of(path, k, c):  # type: ignore[no-untyped-def]
    """The exact text the operating system is handed for *path*: ``""``
    for what is no file path here (a descriptor on Windows), ``"!bad"``
    for an argument that cannot be read without running its own code."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    kind = ty(path)
    if kind is t_str:
        return path
    if kind is t_bytes:
        return path.decode(fsenc, fserr)
    if kind is t_int or issub(kind, t_int):
        return "/proc/self/fd/" + t_str(int_int(path)) if proc_fd else ""
    if issub(kind, t_str):
        return str_str(path)
    if issub(kind, t_bytes):
        return t_bytes.__getitem__(path, every).decode(fsenc, fserr)
    # A path object's text slot is what the system was handed only while its
    # type's own members are the originals and ``str``, which its
    # ``__fspath__`` calls, is the builtin in that function's own module.
    if (ident(kind) in path_ids and str_slot is not None and ident(kind.__fspath__) == fspath_id
            and ident(kind.__str__) == dunder_str_id and "str" not in fspath_fn.__globals__
            and fspath_fn.__builtins__.get("str") is t_str):
        try:
            value = str_slot(path)
        except attr_error:
            return "!bad"
        if ty(value) is t_str:
            return value
    return "!bad"


def _resolve(text, k, c):  # type: ignore[no-untyped-def]
    """*text* made absolute, folded as the system folds it, its links
    followed, in normal case; "" when it cannot be."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    if windows:
        try:
            head = full(text)
        except (os_error, value_error):
            return ""
        tail = ""
        while True:
            try:
                real = final(head)
                break
            except (os_error, value_error):
                cut = head.rfind("\\")
                if cut <= 2:
                    real = head
                    break
                tail = head[cut:] + tail
                head = head[:cut]
        real = real + tail
        if real.startswith("\\\\?\\UNC\\"):
            real = "\\\\" + real[8:]
        elif real.startswith("\\\\?\\"):
            real = real[4:]
        return real.replace("/", "\\").lower()
    if not text.startswith("/"):
        try:
            text = getcwd() + "/" + text
        except os_error:
            return ""
    parts = [p for p in text.split("/") if p and p != "."]
    done = ""
    links = 0
    index = 0
    while index < length(parts):
        part = parts[index]
        index += 1
        if part == "..":
            done = done[:done.rfind("/")]
            continue
        here = done + "/" + part
        try:
            mode = lstat(here).st_mode
        except (os_error, value_error):
            rest = parts[index:]
            return here + ("/" + "/".join(rest) if rest else "")
        if mode & 0o170000 == 0o120000:
            links += 1
            if links > 40:
                return ""
            try:
                target = readlink(here)
            except os_error:
                return ""
            if target.startswith("/"):
                done = ""
            parts = [p for p in target.split("/") if p and p != "."] + parts[index:]
            index = 0
        else:
            done = here
    return done or "/"


def _where(path, dir_fd, own, k, c, f):  # type: ignore[no-untyped-def]
    """The file *path* names on this machine, resolved and in normal case;
    "" for no file of this machine (another machine's share, a pipe);
    "!unmapped" for this machine's device or share that cannot be mapped;
    "!bad" for an argument that cannot be read as plain text. With *own*,
    the name itself: its folder resolved, a link at its last part not
    followed (what a removal removes)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    text_of, resolve = f[0], f[1]
    text = text_of(path, k, c)
    if text == "" or text == "!bad":
        return text
    if ty(dir_fd) is t_int and proc_fd and not text.startswith("/"):
        text = "/proc/self/fd/" + t_str(dir_fd) + "/" + text
    if windows:
        text = f[9](text, k, c)
        if text == "" or text.startswith("!"):
            return text
    return f[10](text, k, c, f) if own else resolve(text, k, c)


def _windows_flat(text, k, c):  # type: ignore[no-untyped-def]
    """*text* (a Windows path) with a device, volume or share spelling of
    this machine mapped to its drive; "" for no file of this machine,
    "!unmapped" for this machine's device or share that cannot be mapped."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    flat = text.replace("/", "\\")
    upper = flat.upper()
    unc = ""
    if upper.startswith("\\\\?\\UNC\\") or upper.startswith("\\\\.\\UNC\\") \
            or upper.startswith("\\??\\UNC\\"):
        unc = flat[8:]
    elif flat.startswith("\\\\?\\") or flat.startswith("\\\\.\\") or flat.startswith("\\??\\"):
        device = flat[4:]
        pieces = device.split("\\")
        if "." in pieces or ".." in pieces:
            return "!unmapped"
        low = device.lower()
        if low in ("nul", "con", "conin$", "conout$") or low.startswith("pipe\\") \
                or low.startswith("mailslot\\"):
            return ""
        if length(device) > 2 and device[1] == ":" and device[2] == "\\" and device[0].isalpha():
            flat = device
        elif low.startswith("volume{"):
            head = low.split("\\", 1)[0]
            mapped = ""
            for volume, drive in volumes:
                if volume == "\\\\?\\" + head + "\\":
                    mapped = drive + device[length(head) + 1:]
            if not mapped:
                return "!unmapped"
            flat = mapped
        elif low.startswith("globalroot\\device\\harddiskvolume"):
            try:
                found = final("\\\\?\\" + device)
            except (os_error, value_error):
                return "!unmapped"
            if found.startswith("\\\\?\\"):
                found = found[4:]
            if not (length(found) > 2 and found[1] == ":"):
                return "!unmapped"
            flat = found
        else:
            return "!unmapped"
    elif flat.startswith("\\\\"):
        unc = flat[2:]
    if unc:
        pieces = unc.split("\\")
        host = pieces[0].lower().split("@", 1)[0].rstrip(".")
        share = pieces[1] if length(pieces) > 1 else ""
        rest = "\\".join(pieces[2:])
        low = share.lower()
        if length(share) == 2 and share[1] == "$" and share[0].isalpha():
            flat = share[0] + ":\\" + rest  # any machine's drive share: judged as this one's
        elif low == "admin$" and system_root:
            flat = system_root + "\\" + rest
        else:
            mapped = ""
            for name, base in shares:
                if name == low:
                    mapped = base + "\\" + rest
            if mapped:
                flat = mapped
            elif (host in hosts or host.startswith("127.") or host.startswith("0--1.")
                  or host in ("::1", "[::1]", "0:0:0:0:0:0:0:1", "") or host.startswith(";")):
                return "!unmapped"
            else:
                return ""  # another machine's share
    return flat


def _name_itself(text, k, c, f):  # type: ignore[no-untyped-def]
    """The name *text* gives, itself: its folder resolved, a link at its
    last part not followed (what a removal removes)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    resolve = f[1]
    if windows:
        flat = text
        try:
            whole = full(flat).rstrip("\\")
        except (os_error, value_error):
            return "!bad"
        cut = whole.rfind("\\")
        last = whole[cut + 1:]
        if cut <= 2 or last == "" or last == "." or last == "..":
            return resolve(flat, k, c)
        return resolve(whole[:cut], k, c) + whole[cut:].lower()
    if not text.startswith("/"):
        try:
            text = getcwd() + "/" + text
        except os_error:
            return "!bad"
    trimmed = text.rstrip("/")
    cut = trimmed.rfind("/")
    name = trimmed[cut + 1:]
    if cut < 0 or name == "" or name == "." or name == "..":
        return resolve(text, k, c)
    return resolve(trimmed[:cut] or "/", k, c).rstrip("/") + "/" + name


def _is_code(found, k, c):  # type: ignore[no-untyped-def]
    """Whether *found* (from :func:`_where`) is the install's code: under a
    code root, a code entry of the checkout, a file or package at its top an
    interpreter starting there would import, or the folder that carries the
    guard into a child; "!unmapped" and "!bad" are."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    if found == "!unmapped" or found == "!bad":
        return True
    if not found:
        return False
    sep = "\\" if windows else "/"
    if site_folder and (found == site_folder or found.startswith(site_folder + sep)):
        return True
    for root in roots:
        if found == root or found.startswith(root + sep):
            return True
    if not checkout or not found.startswith(checkout + sep):
        return False
    pieces = found[length(checkout) + 1:].split(sep)
    first = pieces[0]
    if first in entries:
        return True
    if length(pieces) == 1:
        return first.endswith((".py", ".pyc", ".pyd", ".pyw", ".so", ".pth"))
    if pieces[1] == "__init__.py":
        return True
    try:
        stat(checkout + sep + first + sep + "__init__.py")
    except (os_error, value_error):
        return False
    return True


def _holds_code(found, k, c):  # type: ignore[no-untyped-def]
    """Whether the folder *found* holds the install's code (or the folder
    that carries the guard into a child)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    if not found or found == "!unmapped" or found == "!bad":
        return found == "!unmapped"
    base = found.rstrip("\\" if windows else "/") + ("\\" if windows else "/")
    for root in roots:
        if root.startswith(base):
            return True
    if site_folder and site_folder.startswith(base):
        return True
    return checkout != "" and checkout.startswith(base)


def _command_words(line, k):  # type: ignore[no-untyped-def]
    """The words a Windows program's C runtime reads from the command line
    *line*: the program's name ends at the first blank outside quotes (no
    escapes); each later word follows the runtime's rules for quotes and
    backslashes (``"-I"`` is ``-I``)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    words = []
    end = length(line)
    at = 0
    while at < end and (line[at] == " " or line[at] == "\t"):
        at += 1
    word = ""
    quoted = False
    while at < end:
        char = line[at]
        if char == '"':
            quoted = not quoted
        elif (char == " " or char == "\t") and not quoted:
            break
        else:
            word += char
        at += 1
    words.append(word)
    while True:
        while at < end and (line[at] == " " or line[at] == "\t"):
            at += 1
        if at >= end:
            return words
        word = ""
        quoted = False
        while at < end:
            char = line[at]
            if char == "\\":
                slashes = 0
                while at < end and line[at] == "\\":
                    slashes += 1
                    at += 1
                if at < end and line[at] == '"':
                    word += "\\" * (slashes // 2)
                    if slashes % 2:
                        word += '"'
                        at += 1
                else:
                    word += "\\" * slashes
                continue
            if char == '"':
                if quoted and at + 1 < end and line[at + 1] == '"':
                    word += '"'
                    at += 2
                    continue
                quoted = not quoted
                at += 1
                continue
            if (char == " " or char == "\t") and not quoted:
                break
            word += char
            at += 1
        words.append(word)


def _python_child(program, argv, env, k, c, e, f):  # type: ignore[no-untyped-def]
    """Whether a process may start: a Python interpreter of this install
    whose options (read as Python reads them, an option's value included)
    hold no -I, -E or -S and no -X but the harmless ones, and whose
    environment is this process's (whose start variables the guard keeps)
    or one whose only ``PYTHON*`` variables are ``PYTHONPATH``, naming the
    guard's folder alone, and ``PYTHONNOUSERSITE``, with no loader variable
    and no virtual environment of its own."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    text_of, resolve, command_words = f[0], f[1], f[7]
    if not site_folder:
        return False
    if ty(argv) is t_str:
        words = command_words(argv, k) if windows else [argv]
    elif ty(argv) is ty([]) or ty(argv) is ty(()):
        words = []
        for word in argv:
            text = text_of(word, k, c)
            if text == "!bad":
                return False
            words.append(text)
    else:
        return False
    first = text_of(program, k, c) if program is not None else (words[0] if words else "")
    if not first or first == "!bad" or resolve(first, k, c) not in interpreters:
        return False
    if f[11](words, k, e):
        return False
    return f[12](env, k, c, e, f)


def _options_refused(words, k, e):  # type: ignore[no-untyped-def]
    """Whether a Python command's options, read as Python reads them (an
    option's value taken with it), hold -I, -E or -S, or an -X that reads a
    file."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    index = 1
    while index < length(words):
        word = words[index]
        index += 1
        if word == "-" or word == "--" or not word.startswith("-"):
            break
        if word.startswith("--"):
            if word == "--check-hash-based-pycs":
                index += 1
                continue
            if word in ("--help", "--version", "--help-env", "--help-xoptions", "--help-all"):
                continue
            return True
        letters = word[1:]
        at = 0
        last = False
        while at < length(letters):
            letter = letters[at]
            at += 1
            if letter == "I" or letter == "E" or letter == "S":
                return True
            if letter == "c" or letter == "m":
                last = True
                break
            if letter == "W" or letter == "X":
                value = letters[at:]
                if not value:
                    if index >= length(words):
                        return True
                    value = words[index]
                    index += 1
                if letter == "X" and value.split("=", 1)[0] not in x_options:
                    return True
                break
        if last:
            break
    return False


def _environment_allowed(env, k, c, e, f):  # type: ignore[no-untyped-def]
    """Whether a child's environment carries the guard: this process's
    (None), or one whose only PYTHONPATH entry is the guard's folder, with
    PYTHONNOUSERSITE, no other start-up variable that reads a file, no
    loader variable and no virtual environment of its own."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    text_of, resolve = f[0], f[1]
    if env is None:
        return True
    if ty(env) is not ty({}):
        return False
    names = []
    reaches = False
    no_user_site = False
    for key, value in env.items():
        name = text_of(key, k, c)
        if name == "" or name == "!bad":
            return False
        upper = name.upper()
        if upper in names:
            return False
        names.append(upper)
        text = text_of(value, k, c)
        if text == "!bad":
            return False
        if upper == "__PYVENV_LAUNCHER__":
            if text == "" or resolve(text, k, c) not in interpreters:
                return False
        elif upper.startswith("LD_") or upper.startswith("DYLD_"):
            return False
        elif upper == "PYTHONPATH":
            for part in text.split(";" if windows else ":"):
                if part == "" or resolve(part, k, c) != site_folder:
                    return False
            reaches = True
        elif upper == "PYTHONNOUSERSITE":
            no_user_site = text != ""
        elif upper.startswith("PYTHON") and upper not in guarded_env[1]:
            return False
    return reaches and no_user_site


def _change_refused(event, args, k, c, e, f):  # type: ignore[no-untyped-def]
    """Why a file event changes the install's code (an open to write, a
    folder descriptor of it, a write event, ``CreateFile`` with write
    access, any link), or ""."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    where, is_code, holds_code = f[2], f[3], f[4]
    if event == "open":
        flags = args[2] if length(args) > 2 and ty(args[2]) is t_int else 0
        mode = args[1] if length(args) > 1 else None
        writes = (flags & write_flags) != 0 or (ty(mode) is t_str and (
            "w" in mode or "a" in mode or "x" in mode or "+" in mode))
        if writes:
            if is_code(where(args[0], None, False, k, c, f), k, c):
                return "it is part of Kazma's own install"
            return ""
        if mode is not None or windows:
            return ""
        # A folder opened with os.open gives a descriptor a later call may
        # name a relative path in (dir_fd), which no event shows.
        found = where(args[0], None, False, k, c, f)
        folder = (flags & directory_flags) != 0
        if found and not found.startswith("!") and not folder:
            try:
                folder = stat(found).st_mode & 0o170000 == 0o040000
            except (os_error, value_error):
                folder = False
        if folder and (is_code(found, k, c) or holds_code(found, k, c)):
            return "a folder of or holding Kazma's own install"
        return ""
    if event == "_winapi.CreateFile":
        access = args[1] if ty(args[1]) is t_int else write_access
        disposition = args[3] if ty(args[3]) is t_int else 2
        flags = args[4] if ty(args[4]) is t_int else delete_on_close
        if access & write_access or disposition in write_dispositions or flags & delete_on_close:
            if is_code(where(args[0], None, False, k, c, f), k, c):
                return "it is part of Kazma's own install"
        return ""
    if event in link_events:
        return "a link here could point a path the guard judged somewhere else"
    for position in (0, 1):
        if (event, position) in write_pairs and position < length(args):
            dir_fd = None
            for fd_at in (1, 2, 3):
                if (event, position, fd_at) in dir_fds and fd_at < length(args):
                    dir_fd = args[fd_at]
            found = where(args[position], dir_fd, (event, position) in own_name, k, c, f)
            if is_code(found, k, c):
                return "it is part of Kazma's own install"
            if position == 0 and event in tree_events and holds_code(found, k, c):
                return "the folder holds Kazma's own install"
    return ""


def _module_spec(spec, k, n):  # type: ignore[no-untyped-def]
    """What the module loader is handed for *spec*: its name and file read
    once, as plain text, in a namespace of the guard's own (a spec whose
    name answers differently each time cannot hand the loader another), or
    ImportError for a module of ``NATIVE_BRIDGES``."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    bridges, namespace = n
    name = spec.name
    origin = spec.origin
    parent = spec.parent
    if ty(name) is not t_str or (origin is not None and ty(origin) is not t_str) \
            or (parent is not None and ty(parent) is not t_str):
        raise imp_error("Kazma's install guard refused a module whose name or file is not "
                        "plain text.")
    for part in name.split("."):
        if part in bridges:
            raise imp_error("Kazma's install guard refused loading " + name + ": a bridge to "
                            "native code or to a second interpreter, which this guard cannot "
                            "watch.")
    return namespace(name=name, origin=origin, parent=parent, loader=spec.loader,
                     submodule_search_locations=spec.submodule_search_locations,
                     loader_state=spec.loader_state, cached=spec.cached,
                     has_location=spec.has_location)


def _start_allowed(event, args, k, c, e, f):  # type: ignore[no-untyped-def]
    """Whether a process event (outside strict mode) starts a guarded Python
    of this install: read from the event's own arguments, or, for
    ``_winapi.CreateProcess`` (whose event does not carry the command line
    readably), from what ``Popen._execute_child`` hands it, read from that
    frame as the call is made (nothing of Python runs between this and the
    start); from any other caller it is refused."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    python_child = f[5]
    if event == "_winapi.CreateProcess":
        caller = getframe(2)  # this function, the hook, then the call's own frame
        if launch_code is None or caller.f_code is not launch_code:
            return False
        here = caller.f_locals
        return python_child(here.get("executable"), here.get("args"), here.get("env"),
                            k, c, e, f)
    for spot in child_events:
        if spot[0] == event:
            program = args[spot[1]] if spot[1] < length(args) else None
            argv = args[spot[2]] if spot[2] < length(args) else None
            env = args[spot[3]] if 0 <= spot[3] < length(args) else None
            return python_child(program, argv, env, k, c, e, f)
    return False


def _hook(event, args, k, c, e, f):  # type: ignore[no-untyped-def]
    """The audit hook: refuse what changes the install, starts an unguarded
    process or runs native code (module docstring)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error, frame_type) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, fspath_fn, getframe, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_pairs, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids,
     write_names, link_events, own_name, guard_events, launch_code, loader_ids,
     loader_globals, x_options, native_reads, os_holds_writes) = e
    python_child, change_refused = f[5], f[6]
    why = ""
    if event == "open" or event == "_winapi.CreateFile" or event in write_names:
        why = change_refused(event, args, k, c, e, f)
    elif event in process_events:
        if strict or not f[13](event, args, k, c, e, f):
            why = ("code run here may start only a guarded Python of this install, and may not "
                   "signal a process")
    elif event in native_events:
        # At Low integrity Windows refuses every write to the install, native
        # code's included; otherwise a call is judged by what it calls.
        if not os_holds_writes and not (event == "ctypes.call_function" and length(args)
                                        and ty(args[0]) is t_int and args[0] in native_reads):
            why = "native code is not watched by this guard"
    elif event in registry_writes:
        if not os_holds_writes:
            why = "a value in the registry runs code this guard does not watch"
    elif event in guard_events:
        why = "it reaches the guard's own state, or would run after it"
    elif event == "import":
        name = args[0] if length(args) and ty(args[0]) is t_str else ""
        for part in name.split("."):
            if part in native_bridges:
                raise imp_error("Kazma's install guard refused loading " + name + ": a bridge "
                                "to native code or to a second interpreter, which this guard "
                                "cannot watch.")
    elif event == "os.putenv" or event == "os.unsetenv":
        name = f[0](args[0], k, c) if length(args) else ""
        upper = name.upper()
        if name == "!bad" or upper == "PYTHONPATH" or upper == "PYTHONNOUSERSITE" or (
                upper.startswith(guarded_env[0]) and upper not in guarded_env[1]):
            why = "the environment a child of this process starts with (" + name + ")"
    elif event == "object.__setattr__" or event == "object.__delattr__":
        target = args[0] if length(args) else None
        name = args[1] if length(args) > 1 and ty(args[1]) is t_str else ""
        if ident(target) in own_ids:
            why = "the guard's own code (" + name + ")"
    elif event == "object.__getattr__":
        target = args[0] if length(args) else None
        name = args[1] if length(args) > 1 and ty(args[1]) is t_str else ""
        if ident(target) in loader_ids:
            why = "the guard's own module loader (" + name + ")"
        elif name == "f_code" and ty(target) is frame_type \
                and ident(target.f_globals) == loader_globals:
            why = "a frame of the guard's own module loader"
    elif strict and event in strict_events:
        why = "it reaches the guard's own state"
    if why:
        raise perm_error(
            "Kazma's install guard refused " + event + ": " + why + ". Kazma's running code "
            "changes only by a deploy from the developer's own checkout.\n"
            "رفض حارس تثبيت Kazma " + event + ": هذا جزء من تثبيت Kazma نفسه أو خارج ما يُسمح "
            "به هنا. لا تتغيّر شيفرة Kazma العاملة إلا بنشرٍ من نسخة المطوّر الخاصة.")


#: The functions that run on each event, in the order ``f`` holds them
#: (the hook last, not in ``f``).
_RUNTIME = (_text_of, _resolve, _where, _is_code, _holds_code, _python_child,
            _change_refused, _command_words, _module_spec, _windows_flat, _name_itself,
            _options_refused, _environment_allowed, _start_allowed, _hook)

#: ``-X`` options a guarded child may be given: none of them reads a file
#: (``pycache_prefix`` would point the child's bytecode at a folder the code
#: wrote, ``frozen_modules=off`` its start-up modules at its path).
_X_OPTIONS = frozenset({"dev", "utf8", "importtime", "faulthandler", "tracemalloc",
                        "warn_default_encoding", "int_max_str_digits", "no_debug_ranges",
                        "cpu_count", "showrefcount"})

#: The module loader's two entry points, which ``importlib`` (and
#: ``importlib.util.module_from_spec``) calls for every built-in and
#: extension module. Each calls the original it holds as a constant of its
#: code (reading a code object raises an event, refused for these), on a
#: namespace of the guard's own; named as importlib's own file, so an
#: ImportError of an ``import`` statement leaves them out of its traceback.
_LOADERS = '''
def create_builtin(spec):
    return b"@original"(b"@checked"(spec, b"@k", b"@n"))


def create_dynamic(spec, file=None):
    return b"@original"(b"@checked"(spec, b"@k", b"@n"), file)
'''


def _loaders(originals: tuple, checked: object, k: tuple, n: tuple, scope: dict) -> tuple:
    """``(create_builtin, create_dynamic)``: the loader's entry points with
    the guard's check before each original."""
    import types
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # a constant called: a placeholder, replaced below
        module = compile(_LOADERS, "<frozen importlib._bootstrap_external>", "exec")
    made = []
    codes = [const for const in module.co_consts if isinstance(const, types.CodeType)]
    for code, original in zip(codes, originals, strict=True):
        handed = {b"@original": original, b"@checked": checked, b"@k": k, b"@n": n}
        consts = tuple(handed.get(const, const) if isinstance(const, bytes) else const
                       for const in code.co_consts)
        defaults = (None,) if code.co_argcount == 2 else None
        made.append(types.FunctionType(code.replace(co_consts=consts), scope, code.co_name,
                                       defaults))
    return tuple(made)


def _native_reads() -> frozenset[int]:
    """The addresses of :data:`NATIVE_READS` in this process (Windows; an
    empty set elsewhere or when ``ctypes`` cannot load). The modules this
    loads are taken out of ``sys.modules`` again."""
    import os

    if os.name != "nt":
        return frozenset()
    before = set(sys.modules)
    found: set[int] = set()
    try:
        import ctypes

        for library, names in NATIVE_READS.items():
            try:
                loaded = ctypes.WinDLL(library)
            except OSError:
                continue
            for name in names:
                function = getattr(loaded, name, None)
                if function is not None:
                    found.add(ctypes.cast(function, ctypes.c_void_p).value or 0)
    except (ImportError, OSError, AttributeError, ValueError):
        return frozenset()
    finally:
        for name in set(sys.modules) - before:
            sys.modules.pop(name, None)
    return frozenset(found - {0})


def _process_is_low() -> bool:
    """Whether this process runs at Windows' Low integrity level or below
    (the owner's switch, ``security.tool_integrity``, starts tools so): then
    Windows refuses every write to the install, native code and the
    registry included, and the guard leaves those to it. Read from this
    process's own token, not from a setting: a tool started some other way
    keeps every refusal. False elsewhere than Windows, and on any error."""
    import os

    if os.name != "nt":
        return False
    before = set(sys.modules)
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.HANDLE))
        advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        advapi32.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008,  # TOKEN_QUERY
                                         ctypes.byref(token)):
            return False
        try:
            size = wintypes.DWORD()
            advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))  # IntegrityLevel
            if not size.value:
                return False
            label = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(token, 25, label, size, ctypes.byref(size)):
                return False
            sid = ctypes.cast(label, ctypes.POINTER(ctypes.c_void_p))[0]
            count = advapi32.GetSidSubAuthorityCount(sid)[0]
            return 0 < count and advapi32.GetSidSubAuthority(sid, count - 1)[0] <= 0x1000
        finally:
            kernel32.CloseHandle(token)
    except (ImportError, OSError, AttributeError, ValueError):
        return False
    finally:
        for name in set(sys.modules) - before:
            sys.modules.pop(name, None)


def _machine(spec: dict) -> tuple:
    """``c``: the install and this machine, as the functions read them."""
    import os
    import pathlib

    windows = os.name == "nt"
    native = __import__("nt" if windows else "posix")

    def norm(text: str) -> str:
        return text.replace("/", "\\").lower() if windows else text

    roots = tuple(norm(r) for r in spec.get("roots") or ())
    names = spec.get("names") or {}
    path_classes = (pathlib.PurePath, pathlib.PurePosixPath, pathlib.PureWindowsPath,
                    pathlib.Path, pathlib.PosixPath, pathlib.WindowsPath)
    slot = pathlib.PurePath.__dict__.get("_str")
    return (
        windows, roots, norm(spec.get("checkout") or ""),
        frozenset(norm(n) for n in spec.get("entries") or ()),
        tuple((str(v).lower(), str(d).lower()) for v, d in names.get("volumes") or ()),
        tuple((str(s).lower(), norm(str(p)).rstrip("\\/")) for s, p in names.get("shares") or ()),
        norm(str(names.get("system_root") or "")).rstrip("\\/"),
        frozenset(str(h).lower() for h in [*names.get("hosts", ()), *names.get("addresses", ())]),
        sys.getfilesystemencoding(), sys.getfilesystemencodeerrors(),
        frozenset(id(cls) for cls in path_classes),
        slot.__get__ if slot is not None else None,
        id(pathlib.PurePath.__fspath__), id(pathlib.PurePath.__str__),
        _path_member("__fspath__"), sys._getframe,
        getattr(native, "_getfullpathname", None), getattr(native, "_getfinalpathname", None),
        native.stat, native.lstat, native.readlink, native.getcwd,
        os.path.isdir("/proc/self/fd"),
        frozenset(norm(p) for p in spec.get("interpreters") or ()),
        norm(spec.get("site_folder") or ""),
    )


def _build(spec: dict) -> tuple:
    """The hook for *spec* and what it runs on: ``(hook, k, c, e, f,
    loaders)``. Nothing is installed."""
    import _imp
    import os
    import types

    k = (type, issubclass, id, str, bytes, int, str.__str__, slice(None), int.__int__, OSError,
         PermissionError, ImportError, len, AttributeError, ValueError, types.FrameType)
    c = _machine(spec)
    copies = [types.FunctionType(fn.__code__, {"__builtins__": {}}, fn.__name__)
              for fn in _RUNTIME]
    f = tuple(copies[:-1])
    hook = copies[-1]
    # The loader's own frame is the one an extension's start-up code imports
    # from (PyImport_Import reads the current frame's builtins); its code
    # reads no name, so the real builtins change nothing it does.
    import builtins

    scope: dict = {"__builtins__": builtins.__dict__}
    loaders = _loaders((_imp.create_builtin, _imp.create_dynamic), f[8], k,
                       (NATIVE_BRIDGES | {"_imp"}, types.SimpleNamespace), scope)
    strict = bool(spec.get("strict"))
    launch_code = None
    if os.name == "nt" and not strict and spec.get("site_folder"):
        import subprocess

        launch_code = subprocess.Popen._execute_child.__code__  # type: ignore[attr-defined]
    e = (
        frozenset((name, p) for name, positions in WRITE_EVENTS.items() for p in positions),
        frozenset((name, p, at) for (name, p), at in _DIR_FD.items()),
        TREE_EVENTS, PROCESS_EVENTS,
        tuple((name, *spots) for name, spots in _CHILD_EVENTS.items()),
        NATIVE_EVENTS, REGISTRY_WRITES, STRICT_EVENTS, NATIVE_BRIDGES | {"_imp"},
        (_GUARDED_ENVIRONMENT, _HARMLESS_START),
        (getattr(os, "O_WRONLY", 0) | getattr(os, "O_RDWR", 0) | getattr(os, "O_APPEND", 0)
         | getattr(os, "O_CREAT", 0) | getattr(os, "O_TRUNC", 0) | getattr(os, "O_TEMPORARY", 0)),
        getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_PATH", 0),
        0x40000000 | 0x10000000 | 0x2 | 0x4 | 0x10 | 0x100 | 0x10000 | 0x40000 | 0x80000,
        frozenset({1, 2, 4, 5}), 0x04000000, strict,
        frozenset({id(fn) for fn in (*copies, *loaders)}
                  | {id(_path_member(name)) for name in ("__fspath__", "__str__")}),
        frozenset(WRITE_EVENTS), LINK_EVENTS, _OWN_NAME, GUARD_EVENTS, launch_code,
        frozenset(id(fn) for fn in loaders), id(scope), _X_OPTIONS, _native_reads(),
        _process_is_low(),
    )
    hook.__defaults__ = (k, c, e, f)
    return hook, k, c, e, f, loaders


def _judge_for(spec: dict):  # type: ignore[no-untyped-def]
    """``is_code(path)`` as the hook built for *spec* answers it: the gate
    holds it to ``store_registry.is_kazma_install_path``."""
    _hook, k, c, _e, f, _loaders = _build(spec)
    where, is_code = f[2], f[3]
    return lambda path: is_code(where(path, None, False, k, c, f), k, c)


def install(spec: dict) -> None:
    """Install the guard in this process. *spec*: ``roots`` (the install's
    code, resolved), ``checkout`` and ``entries`` (its folder and the code
    entries in it), ``names`` (this machine's, ``local_paths.MachineNames.
    as_data()``), ``interpreters`` (this install's Python executables),
    ``site_folder`` (the folder whose ``sitecustomize`` carries the guard into
    a Python child; none: no process may start), ``strict``."""
    import _imp
    import _operator
    import os
    import types

    hook, _k, c, _e, _f, loaders = _build(spec)
    if c[-1]:
        # A child finds the guard here and nowhere else first, and reads no
        # user site folder (its .pth files would run before the guard).
        os.environ["PYTHONPATH"] = spec["site_folder"]
        os.environ["PYTHONNOUSERSITE"] = "1"
    _imp.create_builtin, _imp.create_dynamic = loaders
    # The interpreter runs a hook with tracing off unless the hook answers a
    # true __cantrace__, which any function can be given through its
    # __dict__ (no event). A method of _operator.call looks the name up on
    # that builtin, which takes no attribute: a trace function never sees
    # the guard's frames.
    sys.addaudithook(types.MethodType(_operator.call, hook))


def _path_member(name: str) -> object:
    """A path type's own member, whose code may not be replaced."""
    import pathlib

    return pathlib.PurePath.__dict__[name]
