"""The install guard: a PEP 578 audit hook in every process Kazma starts to run
code it did not write on this machine.

The text checks (``safety/python_writes``, ``safety/shell_paths``) read what
a snippet or a command says before it runs; they cannot see what code does
at run time. So the process itself refuses, as it happens (:func:`install`,
the first thing the process runs):

- a change to Kazma's install's code -- a file opened to write, created,
  removed, renamed, linked (either end), its mode or times changed, a copy or
  archive made into it, ``CreateFile`` with write access, a junction -- and a
  move or delete of a folder that holds it. A path is read as the operating
  system will use it: its exact text (never through the object's own
  methods), made absolute and folded as Windows folds it, its links followed,
  a device or share spelling mapped to its drive; a device or share of this
  machine that cannot be mapped is refused, and so is an argument that cannot
  be read as plain text;
- starting a process, except (outside strict mode) a Python interpreter of
  this install that carries the guard into its child (``site_folder`` on
  ``PYTHONPATH``, no ``-I``, ``-E`` or ``-S``, judged on
  ``subprocess.Popen``'s event); signalling another process;
- native code: a call through ``ctypes``, a SQLite extension, loading a bridge
  to native code (``_cffi_backend``, pywin32), a write to the registry. Loading
  a library is not refused (``import ctypes`` loads kernel32 on Windows, and
  numpy and pandas must import);
- with ``strict`` (``python_exec``'s runner), tracing and walking the garbage
  collector's objects.

**Defence in depth, not a boundary.** The guard runs inside an interpreter
the code it watches controls. Its own state is immutable and unreachable by
name: the functions that run on each event are copies made at install time
with empty globals, every builtin and every datum handed to them as default
arguments (the gate in ``tests/test_install_edits_refused.py`` reads their
bytecode for a global name), the module leaves ``sys.modules``, and replacing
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
#: positions. ``_winapi.CreateProcess`` is not one: on Windows it follows
#: ``subprocess.Popen``'s event, and its own does not carry the command line
#: readably, so outside strict mode it is let through after Popen's judgement
#: (a program started through ``_winapi`` directly is not judged in a test
#: run; strict mode refuses every process).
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
    "winreg.SaveKey", "winreg.LoadKey", "winreg.ConnectRegistry", "winreg.DisableReflectionKey",
    "winreg.EnableReflectionKey",
})

#: Events refused only in strict mode (``python_exec``'s runner): a test run
#: keeps them (coverage, a debugger, a leak check).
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

#: Environment variables a guarded process may not change: its children find
#: the guard through PYTHONPATH and their standard library through PYTHONHOME.
_GUARDED_ENVIRONMENT = frozenset({"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"})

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
    "import": "read for NATIVE_BRIDGES; importing code changes no file",
    "exec": "runs code in this process, whose events are audited",
    "compile": "makes a code object",
    "setopencode": "the hook that opens code files",
    "os.chdir": "the working folder of this process",
    "os.listdir": "reads a folder", "os.scandir": "reads a folder", "os.walk": "reads a tree",
    "os.fwalk": "reads a tree", "os.listdrives": "lists drives", "os.listmounts": "lists mounts",
    "os.listvolumes": "lists volumes", "os.getxattr": "reads an attribute",
    "os.listxattr": "reads attributes", "os.lockf": "locks an open file",
    "os.putenv": "this process's environment (PYTHONPATH and PYTHONHOME are kept)",
    "os.unsetenv": "this process's environment (PYTHONPATH and PYTHONHOME are kept)",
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
    "object.__getattr__": "a frame's or a code's member: the guard's frames hold only "
                          "immutable values",
    "object.__setattr__": "an attribute of a function or a type's special one (the guard's own "
                          "functions are refused; a path type whose text members were replaced "
                          "is read as unreadable, not refused, since that raises no event)",
    "object.__delattr__": "as object.__setattr__",
    "marshal.dumps": "bytes", "marshal.load": "reads bytes", "marshal.loads": "reads bytes",
    "pickle.find_class": "a class to unpickle (what it runs is audited)",
    "cpython.PyInterpreterState_New": "an interpreter", "cpython.PyInterpreterState_Clear":
    "an interpreter", "cpython._PySys_ClearAuditHooks": "shutdown", "cpython.run_command":
    "startup", "cpython.run_file": "startup", "cpython.run_interactivehook": "startup",
    "cpython.run_module": "startup", "cpython.run_startup": "startup", "cpython.run_stdin":
    "startup", "cpython.PyConfig_Set": "the interpreter's own settings",
    "sys.addaudithook": "another hook (this one cannot be removed)",
    "sys.excepthook": "the exception hook", "sys.unraisablehook": "the unraisable hook",
    "sys._getframe": "a frame of the caller's own stack", "sys._getframemodulename": "a name",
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

# ── what runs on each event ──────────────────────────────────────────────
#
# These functions run inside the process the guard watches. Each is copied
# at install time with empty globals and its state handed in as arguments:
# they name no global (the gate reads their bytecode), so nothing the watched
# code can reach changes what they do. ``k`` is the builtins they use, ``c``
# the install and the machine, ``f`` the copies themselves.


def _text_of(path, k, c):  # type: ignore[no-untyped-def]
    """The exact text the operating system is handed for *path*: ``""``
    for what is no file path here (a descriptor on Windows), ``"!bad"``
    for an argument that cannot be read without running its own code."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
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
    if (ident(kind) in path_ids and str_slot is not None and ident(kind.__fspath__) == fspath_id
            and ident(kind.__str__) == dunder_str_id and "str" not in pathlib_names
            and builtin_names.get("str") is t_str):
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
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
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


def _where(path, dir_fd, k, c, f):  # type: ignore[no-untyped-def]
    """The file *path* names on this machine, resolved and in normal case;
    "" for no file of this machine (another machine's share, a pipe);
    "!unmapped" for this machine's device or share that cannot be mapped;
    "!bad" for an argument that cannot be read as plain text."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    text_of, resolve = f[0], f[1]
    text = text_of(path, k, c)
    if text == "" or text == "!bad":
        return text
    if ty(dir_fd) is t_int and proc_fd and not text.startswith("/"):
        text = "/proc/self/fd/" + t_str(dir_fd) + "/" + text
    if not windows:
        return resolve(text, k, c)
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
    return resolve(flat, k, c)


def _is_code(found, k, c):  # type: ignore[no-untyped-def]
    """Whether *found* (from :func:`_where`) is the install's code: under a
    code root, a code entry of the checkout, or a file or package at its top
    an interpreter starting there would import; "!unmapped" and "!bad" are."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    if found == "!unmapped" or found == "!bad":
        return True
    if not found:
        return False
    sep = "\\" if windows else "/"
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
    """Whether the folder *found* holds the install's code."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    if not found or found == "!unmapped" or found == "!bad":
        return found == "!unmapped"
    base = found.rstrip("\\" if windows else "/") + ("\\" if windows else "/")
    for root in roots:
        if root.startswith(base):
            return True
    return checkout != "" and checkout.startswith(base)


def _python_child(program, argv, env, k, c, f):  # type: ignore[no-untyped-def]
    """Whether a process may start: a Python interpreter of this install,
    without -I, -E or -S, whose environment carries the guard's folder on
    PYTHONPATH and no PYTHONHOME of its own (an environment not given is
    this process's, whose PYTHONPATH the guard keeps)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    text_of, resolve = f[0], f[1]
    if not site_folder:
        return False
    words = []
    if ty(argv) is t_str:
        line = argv.strip()
        if line.startswith('"'):
            close = line.find('"', 1)
            if close < 0:
                return False
            words = [line[1:close]] + line[close + 1:].split()
        else:
            words = line.split()
    elif ty(argv) is ty([]) or ty(argv) is ty(()):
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
    for word in words[1:]:
        if word in ("-c", "-m") or not word.startswith("-") or word == "-":
            break
        if word.startswith("--"):
            continue
        if "I" in word[1:] or "E" in word[1:] or "S" in word[1:]:
            return False
    if env is None:
        return True
    if ty(env) is not ty({}):
        return False
    for key, value in env.items():
        name = text_of(key, k, c).upper()
        if name == "PYTHONHOME":
            return False
        if name == "PYTHONPATH":
            entries_here = text_of(value, k, c).split(";" if windows else ":")
            return site_folder in [resolve(e, k, c) for e in entries_here if e]
    return False


def _change_refused(event, args, k, c, e, f):  # type: ignore[no-untyped-def]
    """Why a file event changes the install's code (an open to write, a
    folder descriptor of it, a write event, ``CreateFile`` with write
    access), or ""."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_events, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids) = e
    where, is_code, holds_code = f[2], f[3], f[4]
    if event == "open":
        flags = args[2] if length(args) > 2 and ty(args[2]) is t_int else 0
        mode = args[1] if length(args) > 1 else None
        writes = (flags & write_flags) != 0 or (ty(mode) is t_str and (
            "w" in mode or "a" in mode or "x" in mode or "+" in mode))
        if writes:
            if is_code(where(args[0], None, k, c, f), k, c):
                return "it is part of Kazma's own install"
            return ""
        if mode is not None or windows:
            return ""
        # A folder opened with os.open gives a descriptor a later call may
        # name a relative path in (dir_fd), which no event shows.
        found = where(args[0], None, k, c, f)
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
            if is_code(where(args[0], None, k, c, f), k, c):
                return "it is part of Kazma's own install"
        return ""
    for position in write_events[event]:
        if position < length(args):
            fd_at = dir_fds.get((event, position), -1)
            dir_fd = args[fd_at] if 0 <= fd_at < length(args) else None
            found = where(args[position], dir_fd, k, c, f)
            if is_code(found, k, c):
                return "it is part of Kazma's own install"
            if position == 0 and event in tree_events and holds_code(found, k, c):
                return "the folder holds Kazma's own install"
    return ""


def _hook(event, args, k, c, e, f):  # type: ignore[no-untyped-def]
    """The audit hook: refuse what changes the install, starts an unguarded
    process or runs native code (module docstring)."""
    (ty, issub, ident, t_str, t_bytes, t_int, str_str, every, int_int, os_error, perm_error,
     imp_error, length, attr_error, value_error) = k
    (windows, roots, checkout, entries, volumes, shares, system_root, hosts, fsenc, fserr,
     path_ids, str_slot, fspath_id, dunder_str_id, pathlib_names, builtin_names, full, final,
     stat, lstat, readlink, getcwd, proc_fd, interpreters, site_folder) = c
    (write_events, dir_fds, tree_events, process_events, child_events, native_events,
     registry_writes, strict_events, native_bridges, guarded_env, write_flags,
     directory_flags, write_access, write_dispositions, delete_on_close, strict, own_ids) = e
    python_child, change_refused = f[5], f[6]
    why = ""
    if event == "open" or event == "_winapi.CreateFile" or event in write_events:
        why = change_refused(event, args, k, c, e, f)
    elif event in process_events:
        spot = child_events.get(event)
        allowed = event == "_winapi.CreateProcess" and not strict and site_folder != ""
        if spot is not None and not strict:
            program = args[spot[0]] if spot[0] < length(args) else None
            argv = args[spot[1]] if spot[1] < length(args) else None
            env = args[spot[2]] if 0 <= spot[2] < length(args) else None
            allowed = python_child(program, argv, env, k, c, f)
        if not allowed:
            why = ("code run here may start only a guarded Python of this install, and may not "
                   "signal a process")
    elif event in native_events:
        why = "native code is not watched by this guard"
    elif event in registry_writes:
        why = "a value in the registry runs code this guard does not watch"
    elif event == "import":
        name = args[0] if length(args) and ty(args[0]) is t_str else ""
        if name.split(".", 1)[0] in native_bridges:
            raise imp_error("Kazma's install guard refused loading " + name + ": a bridge to "
                            "native code, which this guard cannot watch.")
    elif event == "os.putenv" or event == "os.unsetenv":
        name = f[0](args[0], k, c) if length(args) else ""
        if name.upper() in guarded_env:
            why = "the guard's own environment (" + name + ")"
    elif event == "object.__setattr__" or event == "object.__delattr__":
        target = args[0] if length(args) else None
        name = args[1] if length(args) > 1 and ty(args[1]) is t_str else ""
        if ident(target) in own_ids:
            why = "the guard's own code (" + name + ")"
    elif strict and event in strict_events:
        why = "it reaches the guard's own state"
    if why:
        raise perm_error(
            "Kazma's install guard refused " + event + ": " + why + ". Kazma's running code "
            "changes only by a deploy from the developer's own checkout.\n"
            "رفض حارس تثبيت Kazma " + event + ": هذا جزء من تثبيت Kazma نفسه أو خارج ما يُسمح "
            "به هنا. لا تتغيّر شيفرة Kazma العاملة إلا بنشرٍ من نسخة المطوّر الخاصة.")


#: The functions that run on each event, in the order ``f`` holds them.
_RUNTIME = (_text_of, _resolve, _where, _is_code, _holds_code, _python_child,
            _change_refused, _hook)


def _machine(spec: dict) -> tuple:
    """``c``: the install and this machine, as the functions read them."""
    import builtins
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
        _read_only(vars(pathlib)), _read_only(vars(builtins)),
        getattr(native, "_getfullpathname", None), getattr(native, "_getfinalpathname", None),
        native.stat, native.lstat, native.readlink, native.getcwd,
        os.path.isdir("/proc/self/fd"),
        frozenset(norm(p) for p in spec.get("interpreters") or ()),
        norm(spec.get("site_folder") or ""),
    )


def _read_only(namespace: dict) -> object:
    """A read-only view of a module's names (the guard reads whether
    ``str`` is shadowed there; the view cannot be written through)."""
    import types

    return types.MappingProxyType(namespace)


def _build(spec: dict) -> tuple:
    """The hook for *spec* and what it runs on: ``(hook, k, c, e, f)``."""
    import os
    import types

    k = (type, issubclass, id, str, bytes, int, str.__str__, slice(None), int.__int__, OSError,
         PermissionError, ImportError, len, AttributeError, ValueError)
    c = _machine(spec)
    copies = [types.FunctionType(fn.__code__, {"__builtins__": {}}, fn.__name__)
              for fn in _RUNTIME]
    f = tuple(copies[:-1])
    hook = copies[-1]
    e = (
        types.MappingProxyType(dict(WRITE_EVENTS)), types.MappingProxyType(dict(_DIR_FD)),
        TREE_EVENTS, PROCESS_EVENTS, types.MappingProxyType(dict(_CHILD_EVENTS)), NATIVE_EVENTS,
        REGISTRY_WRITES, STRICT_EVENTS, NATIVE_BRIDGES, _GUARDED_ENVIRONMENT,
        (getattr(os, "O_WRONLY", 0) | getattr(os, "O_RDWR", 0) | getattr(os, "O_APPEND", 0)
         | getattr(os, "O_CREAT", 0) | getattr(os, "O_TRUNC", 0) | getattr(os, "O_TEMPORARY", 0)),
        getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_PATH", 0),
        0x40000000 | 0x10000000 | 0x2 | 0x4 | 0x10 | 0x100 | 0x10000 | 0x40000 | 0x80000,
        frozenset({1, 2, 4, 5}), 0x04000000, bool(spec.get("strict")),
        frozenset({id(fn) for fn in copies} | {id(_path_member(name)) for name in
                                                ("__fspath__", "__str__")}),
    )
    hook.__defaults__ = (k, c, e, f)
    return hook, k, c, e, f


def _judge_for(spec: dict):  # type: ignore[no-untyped-def]
    """``is_code(path)`` as the hook built for *spec* answers it: the gate
    holds it to ``store_registry.is_kazma_install_path``."""
    _hook, k, c, _e, f = _build(spec)
    where, is_code = f[2], f[3]
    return lambda path: is_code(where(path, None, k, c, f), k, c)


def install(spec: dict) -> None:
    """Install the guard in this process. *spec*: ``roots`` (the install's
    code, resolved), ``checkout`` and ``entries`` (its folder and the code
    entries in it), ``names`` (this machine's, ``local_paths.MachineNames.
    as_data()``), ``interpreters`` (this install's Python executables),
    ``site_folder`` (the folder whose ``sitecustomize`` carries the guard into
    a Python child; none: no process may start), ``strict``."""
    import _operator
    import os
    import types

    hook, _k, c, _e, _f = _build(spec)
    if c[-1]:
        current = os.environ.get("PYTHONPATH", "")
        os.environ["PYTHONPATH"] = spec["site_folder"] + (os.pathsep + current if current else "")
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
