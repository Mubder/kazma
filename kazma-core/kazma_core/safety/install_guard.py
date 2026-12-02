"""The install guard: a PEP 578 audit hook in every process Kazma starts to run
code it did not write on this machine.

The text checks (``safety/python_writes``, ``safety/shell_paths``) read what
a snippet or a command says before it runs. They cannot see what code does
at run time: a path built from parts, a test the model wrote that pytest
imports, a package script, a file the snippet writes and then imports. Every
runner of such code on the host went past them (review of the install
block's follow-ups, 2026-12-02, H4: ``run_unit_tests``, the patch set's test
run, pytest through ``shell_exec``, host ``python_exec``).

So the process itself refuses, as it happens (:func:`install`, the first
thing the process runs):

- a change to Kazma's install's code -- a file opened to write, created,
  removed, renamed, linked (either end), its mode or times changed, a copy or
  archive made into it, ``CreateFile`` with write access, a junction -- by
  any spelling the process resolves (``safety/local_paths`` maps a device or
  local share spelling; a device or share of this machine it cannot map is
  refused too), and a move or delete of a folder that holds it;
- starting a process (``subprocess``, ``os.system``, ``os.exec*``,
  ``os.spawn*``, ``os.posix_spawn``, ``os.fork``, ``os.startfile``,
  ``_winapi.CreateProcess``, ``_posixsubprocess.fork_exec``, a browser) or
  sending another process a signal: a child would run without this hook;
- native code: a call through ``ctypes``, a SQLite extension, and loading a
  bridge to native code (``_cffi_backend``, pywin32), whose calls are not
  audited. Loading a library is not refused: on Windows ``import ctypes``
  loads kernel32 and numpy adds its DLL folder, and a snippet's or a test's
  numpy and pandas must import;
- with ``strict`` (``python_exec``'s runner), tracing and walking the
  garbage collector's objects, which reach the hook's own state.

Every event the interpreter can raise is classified in this module (the gate
in ``tests/test_install_edits_refused.py`` reads them from the standard
library's source and the interpreter's binaries). What it does not stop: a
native extension module the code loads (it is not audited), and a deliberate
attack on the interpreter that gets past the strict refusals. The text checks
stay the first line, for a clear refusal before the approval card.

This module imports nothing of Kazma's: its source is run in the child
process (``safety/install_guard_boot``) with the install's code roots and
this machine's names handed to it.
"""

from __future__ import annotations

import os
import sys

__all__ = [
    "NATIVE_BRIDGES",
    "NATIVE_EVENTS",
    "NOT_A_CHANGE",
    "PROCESS_EVENTS",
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
    "winreg.SaveKey": (1,),
}

#: Where an event names the folder a relative path of it is read in
#: (``dir_fd``): (event, path position) -> argument position.
_DIR_FD: dict[tuple[str, int], int] = {
    ("os.remove", 0): 1, ("os.rmdir", 0): 1, ("os.mkdir", 0): 2, ("os.chmod", 0): 2,
    ("os.chown", 0): 3, ("os.utime", 0): 3, ("os.symlink", 1): 2, ("os.rename", 0): 2,
    ("os.rename", 1): 3, ("os.link", 0): 2, ("os.link", 1): 3, ("shutil.rmtree", 0): 1,
}

#: Events whose first path may not even hold the install: a move or a delete
#: of a whole folder (``shutil.rmtree('.')`` in the install's folder).
TREE_EVENTS: frozenset[str] = frozenset({"os.rename", "os.rmdir", "shutil.move",
                                         "shutil.rmtree"})

#: Events that start a process or signal one: refused whatever they name.
PROCESS_EVENTS: frozenset[str] = frozenset({
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
    "os.forkpty", "os.startfile", "os.startfile/2", "pty.spawn", "_winapi.CreateProcess",
    "_winapi.OpenProcess", "_winapi.TerminateProcess", "_posixsubprocess.fork_exec",
    "os.kill", "os.killpg", "signal.pthread_kill", "webbrowser.open", "ensurepip.bootstrap",
    "sys.remote_exec", "cpython.remote_debugger_script",
})

#: Events that load or call native code, which no hook sees inside.
NATIVE_EVENTS: frozenset[str] = frozenset({
    "ctypes.call_function", "ctypes.cdata", "ctypes.cdata/buffer", "ctypes.PyObj_FromPtr",
    "ctypes.memoryview_at", "sqlite3.enable_load_extension", "sqlite3.load_extension",
})

#: Events refused only in strict mode (``python_exec``'s runner): they reach
#: the hook's own frames and state. A test run keeps them (coverage, a
#: debugger, a leak check).
STRICT_EVENTS: frozenset[str] = frozenset({
    "sys.settrace", "sys.setprofile", "sys.monitoring.register_callback", "gc.get_objects",
    "gc.get_referrers", "gc.get_referents", "sys._current_frames", "pdb.Pdb", "pdb.set_trace",
})

#: Modules whose loading is refused: bridges to native code that no audit
#: event sees (an import of one already loaded is not an event).
NATIVE_BRIDGES: frozenset[str] = frozenset({
    "_cffi_backend", "win32api", "win32file", "win32process", "win32service", "win32con",
    "pythoncom", "pywintypes", "_win32sysloader",
})

#: Every other event the interpreter raises, and why it changes no file,
#: starts no process and runs no native code. Strings in the interpreter's
#: binaries that look like events but are a type's or a module's name are
#: here too, so the gate's reading of the binaries is complete.
NOT_A_CHANGE: dict[str, str] = {
    "open": "read by its mode (a write is a change)",
    "_winapi.CreateFile": "read by its access and disposition (a write is a change)",
    "import": "read for NATIVE_BRIDGES; importing code changes no file",
    "exec": "runs code in this process, whose events are audited",
    "compile": "makes a code object",
    "setopencode": "the hook that opens code files",
    "os.chdir": "the working folder of this process",
    "os.listdir": "reads a folder", "os.scandir": "reads a folder", "os.walk": "reads a tree",
    "os.fwalk": "reads a tree", "os.listdrives": "lists drives", "os.listmounts": "lists mounts",
    "os.listvolumes": "lists volumes", "os.getxattr": "reads an attribute",
    "os.listxattr": "reads attributes", "os.lockf": "locks an open file",
    "os.putenv": "this process's environment", "os.unsetenv": "this process's environment",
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
    "_thread.start_new_thread": "a thread of this process",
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
    "winreg.ConnectRegistry": "the registry, not a file", "winreg.CreateKey": "the registry",
    "winreg.DeleteKey": "the registry", "winreg.DeleteValue": "the registry",
    "winreg.DisableReflectionKey": "the registry", "winreg.EnableReflectionKey": "the registry",
    "winreg.EnumKey": "the registry", "winreg.EnumValue": "the registry",
    "winreg.ExpandEnvironmentStrings": "text", "winreg.LoadKey": "reads a file into the registry",
    "winreg.OpenKey": "the registry", "winreg.OpenKey/result": "the registry",
    "winreg.PyHKEY.Detach": "the registry", "winreg.QueryInfoKey": "the registry",
    "winreg.QueryReflectionKey": "the registry", "winreg.QueryValue": "the registry",
    "winreg.SetValue": "the registry",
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
    "function.__new__": "a function", "object.__getattr__": "an attribute",
    "object.__setattr__": "an attribute of a type", "object.__delattr__": "an attribute of a type",
    "marshal.dumps": "bytes", "marshal.load": "reads bytes", "marshal.loads": "reads bytes",
    "pickle.find_class": "a class to unpickle (what it runs is audited)",
    "cpython.PyInterpreterState_New": "an interpreter", "cpython.PyInterpreterState_Clear":
    "an interpreter", "cpython._PySys_ClearAuditHooks": "shutdown", "cpython.run_command":
    "startup", "cpython.run_file": "startup", "cpython.run_interactivehook": "startup",
    "cpython.run_module": "startup", "cpython.run_startup": "startup", "cpython.run_stdin":
    "startup", "cpython.PyConfig_Set": "the interpreter's own settings",
    "sys.addaudithook": "another hook (this one cannot be removed)",
    "sys.excepthook": "the exception hook", "sys.unraisablehook": "the unraisable hook",
    "sys._getframe": "a frame (tracing it is strict)", "sys._getframemodulename": "a name",
    "sys._current_exceptions": "exceptions", "sys.set_asyncgen_hooks_finalizer": "a hook",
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

_WRITE_FLAGS = (getattr(os, "O_WRONLY", 0) | getattr(os, "O_RDWR", 0) | getattr(os, "O_APPEND", 0)
                | getattr(os, "O_CREAT", 0) | getattr(os, "O_TRUNC", 0)
                | getattr(os, "O_TEMPORARY", 0))
_DIRECTORY_FLAG = getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_PATH", 0)
#: CreateFile access rights that write, and dispositions that create or cut.
_WRITE_ACCESS = 0x40000000 | 0x10000000 | 0x2 | 0x4 | 0x10 | 0x100 | 0x10000 | 0x40000 | 0x80000
_WRITE_DISPOSITIONS = frozenset({1, 2, 4, 5})
_DELETE_ON_CLOSE = 0x04000000


class _PathJudge:
    """Where a path a process names lands, and whether that is the install's
    code: the same rule as ``store_registry.is_kazma_install_path`` (under a
    code root, or a code entry of the checkout), on the roots it hands the
    child (the gate in ``tests/test_install_edits_refused.py`` holds the two
    to the same answers)."""

    __slots__ = ("checkout", "entries", "local_form", "names", "not_a_file", "remote", "roots",
                 "unmapped")

    def __init__(self, spec: dict, local_paths: object) -> None:
        norm = os.path.normcase
        self.roots = tuple(norm(r) for r in spec.get("roots") or ())
        self.checkout = norm(spec.get("checkout") or "")
        self.entries = frozenset(norm(e) for e in spec.get("entries") or ())
        self.names = local_paths.MachineNames.from_data(spec.get("names") or {})  # type: ignore[attr-defined]
        self.local_form = local_paths.local_form  # type: ignore[attr-defined]
        self.remote = local_paths.REMOTE  # type: ignore[attr-defined]
        self.not_a_file = local_paths.NOT_A_FILE  # type: ignore[attr-defined]
        self.unmapped = local_paths.UNMAPPED  # type: ignore[attr-defined]

    def where(self, path: object, dir_fd: object = None) -> str | None:
        """The file *path* names, resolved and in normal case; ``unmapped``
        for this machine's device or share that cannot be mapped; None for
        another machine's, or what cannot be read as a path."""
        proc = os.path.isdir("/proc/self/fd")
        if isinstance(path, int):
            if not proc:
                return None
            path = f"/proc/self/fd/{path}"
        try:
            text = os.fsdecode(os.fspath(path))  # type: ignore[arg-type]
        except TypeError:
            return None
        if isinstance(dir_fd, int) and proc and not os.path.isabs(text):
            text = f"/proc/self/fd/{dir_fd}/{text}"
        local = self.local_form(text, self.names)
        if local in (self.remote, self.not_a_file):
            return None
        if local == self.unmapped:
            return self.unmapped
        try:
            return os.path.normcase(os.path.realpath(local or text))
        except (OSError, ValueError):
            return None

    def is_code(self, found: str) -> bool:
        if found == self.unmapped:
            return True
        sep = os.sep
        if any(found == r or found.startswith(r + sep) for r in self.roots):
            return True
        if self.checkout and found.startswith(self.checkout + sep):
            return found[len(self.checkout) + 1:].split(sep, 1)[0] in self.entries
        return False

    def holds_code(self, found: str) -> bool:
        if found == self.unmapped:
            return False
        base = found.rstrip(os.sep) + os.sep
        return any(r.startswith(base) for r in self.roots)


def install(spec: dict, local_paths: object) -> None:
    """Install the guard in this process. *spec*: ``roots`` (the install's
    code, resolved), ``checkout`` and ``entries`` (its folder and the code
    entries in it), ``names`` (``local_paths.MachineNames.as_data()``),
    ``processes`` (refuse starting one), ``strict``. *local_paths*: the
    ``safety/local_paths`` module (in a child, its source run by the boot)."""
    judge = _PathJudge(spec, local_paths)
    processes = bool(spec.get("processes", True))
    strict = bool(spec.get("strict"))
    busy = [False]

    def refuse(event: str, shown: object, why: str) -> None:
        raise PermissionError(
            f"Kazma's install guard refused {event} on {shown!s}: {why}. Kazma's running code "
            "changes only by a deploy from the developer's own checkout.\n"
            f"رفض حارس تثبيت Kazma {event} على {shown!s}: هذا جزء من تثبيت Kazma نفسه أو "
            "خارج ما يُسمح به هنا. لا تتغيّر شيفرة Kazma العاملة إلا بنشرٍ من نسخة المطوّر الخاصة."
        )

    def check_write(event: str, path: object, dir_fd: object = None, tree: bool = False) -> None:
        found = judge.where(path, dir_fd)
        if found is None:
            return
        if judge.is_code(found):
            refuse(event, path, "it is part of Kazma's own install")
        if tree and judge.holds_code(found):
            refuse(event, path, "the folder holds Kazma's own install")

    def hook(event: str, args: tuple) -> None:
        if busy[0]:
            return
        mode = None
        directory = False
        if event == "open":
            path, mode, flags = (tuple(args) + (None, None, 0))[:3]
            writes = isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
            writes = writes or (isinstance(mode, str) and any(c in mode for c in "wax+"))
            directory = mode is None and isinstance(flags, int) and (
                bool(flags & _DIRECTORY_FLAG) or (isinstance(path, str) and os.path.isdir(path)))
            if not writes and not directory:
                return
        elif event == "_winapi.CreateFile":
            access, _share, disposition, flags = (tuple(args[1:5]) + (0, 0, 0, 0))[:4]
            if not (access & _WRITE_ACCESS or disposition in _WRITE_DISPOSITIONS
                    or flags & _DELETE_ON_CLOSE):
                return
        elif event in PROCESS_EVENTS:
            if processes:
                refuse(event, args[0] if args else "", "code run here may not start or signal "
                       "a process (it would run without this guard)")
            return
        elif event in NATIVE_EVENTS:
            refuse(event, args[0] if args else "", "native code is not watched by this guard")
        elif event == "import":
            if args and str(args[0]).split(".", 1)[0] in NATIVE_BRIDGES:
                raise ImportError(f"Kazma's install guard refused loading {args[0]}: a bridge to "
                                  "native code, which this guard cannot watch.")
            return
        elif strict and event in STRICT_EVENTS:
            refuse(event, "", "it reaches the guard's own state")
        elif event not in WRITE_EVENTS:
            return
        busy[0] = True
        try:
            if event == "open":
                if directory:
                    found = judge.where(args[0])
                    if found is not None and (judge.is_code(found) or judge.holds_code(found)):
                        refuse(event, args[0], "a folder of or holding Kazma's own install")
                else:
                    check_write(event, args[0])
            elif event == "_winapi.CreateFile":
                check_write(event, args[0])
            else:
                for position in WRITE_EVENTS[event]:
                    if position < len(args):
                        fd_at = _DIR_FD.get((event, position))
                        dir_fd = args[fd_at] if fd_at is not None and fd_at < len(args) else None
                        check_write(event, args[position], dir_fd,
                                    tree=position == 0 and event in TREE_EVENTS)
        finally:
            busy[0] = False

    sys.addaudithook(hook)
