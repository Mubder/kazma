"""Kazma's tools at Windows' Low integrity level (``security/low_integrity``).

The install guard (``safety/install_guard``) runs inside an interpreter the
watched code controls; Windows' no-write-up rule does not depend on anything
the child does: a process at Low integrity is refused every write to a file
labelled higher, native code and the processes it starts included. The owner
approved a trial on 2 Dec 2026, behind the switch ``security.tool_integrity``
(off) and this machine's marker.

On Windows these start real Low children (``security/low_integrity_launch``)
against folders this test makes: a planted file at the test's own level is
refused, a folder labelled Low is written, a no-read-up secret is not read.
Then the runners with tools at Low; the two routes the review of the trial
found from Low code to Kazma's own Medium processes (a planted git filter run
by the Workspace page's ``git status``, a planted hook run by the admin's
``git_commit``); a loopback request from a Low process; the settings save of
the switch; the marker that keeps a switch read as "off" from running tools
at Kazma's level; the folder allow-list; setup and its exact undo.
Elsewhere the switch is a clean no-op that says so.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from kazma_core.security import integrity_labels as il
from kazma_core.security import low_integrity as li
from kazma_core.security import low_integrity_folders as lf
from kazma_core.security import low_integrity_marker as lm

WINDOWS = pytest.mark.skipif(sys.platform != "win32",
                             reason="integrity levels are Windows'; the POSIX no-op is tested below")
#: The base interpreter (no virtual environment's redirector), isolated.
PY = getattr(sys, "_base_executable", "") or sys.executable

_TRY_WRITE = """\
import sys
try:
    with open(sys.argv[1], "a") as f:
        f.write("written")
    print("WROTE")
except PermissionError as exc:
    print("REFUSED", exc.errno)
"""

_TRY_READ = """\
import os, sys
for path in sys.argv[1:]:
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            open(path, "rb").read(1)
        print("READ", path)
    except OSError as exc:
        print("NOREAD", exc.errno, path)
"""

_OWN_LEVEL = """\
import ctypes
from ctypes import wintypes
k = ctypes.WinDLL("kernel32"); a = ctypes.WinDLL("advapi32")
k.GetCurrentProcess.restype = wintypes.HANDLE
a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
a.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD)]
h = wintypes.HANDLE()
a.OpenProcessToken(k.GetCurrentProcess(), 8, ctypes.byref(h))
need = wintypes.DWORD()
a.GetTokenInformation(h, 25, None, 0, ctypes.byref(need))
buf = ctypes.create_string_buffer(need.value)
a.GetTokenInformation(h, 25, buf, need.value, ctypes.byref(need))
sid = ctypes.c_void_p.from_buffer(buf).value
a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
a.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
a.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
a.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
n = a.GetSidSubAuthorityCount(sid).contents.value
print("LEVEL", a.GetSidSubAuthority(sid, n - 1).contents.value)
"""


@pytest.fixture(autouse=True)
def _own_marker(tmp_path, monkeypatch):
    """Each test's own marker file, never the session data folder's; and no
    secret file of the session's (another test's vault.db) in the status."""
    from kazma_core import store_registry

    monkeypatch.setattr(lm, "_marker_path", lambda: tmp_path / "tool_integrity.json")
    monkeypatch.setattr(store_registry, "install_secret_files", lambda: [])


def _low(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    kwargs.setdefault("timeout", 60)
    return subprocess.run([*li._launcher_command(kwargs.pop("temp", None)), *argv], check=False, **kwargs)


def _at_medium(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)


def _planted(folder: Path, name: str = "planted.txt") -> Path:
    planted = folder / name
    planted.write_text("kazma", encoding="utf-8")
    return planted


def _low_folder(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    il.set_label(folder, il.LOW_FOLDER)
    assert il.integrity_level(folder) == il.LOW_RID
    return folder


def _switch(on: bool) -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set(li.TOOL_INTEGRITY_KEY, on, category="security")


def _arm_the_marker() -> None:
    lm.write(lm.Marker(armed=True))


@pytest.fixture()
def systemp(tmp_path, monkeypatch):
    """The system's temporary folder is this test's (each run's folder and
    the tool home are made there)."""
    temp = tmp_path / "systemp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for name in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temp))
    return temp


# ── Windows itself refuses ───────────────────────────────────────────────


@WINDOWS
def test_a_low_child_is_refused_a_write_to_a_file_at_kazmas_level(tmp_path):
    planted = _planted(tmp_path)
    assert il.integrity_level(planted) is None  # no label: Medium, as the install's files
    done = _low([PY, "-I", "-S", "-c", _TRY_WRITE, str(planted)])
    assert "REFUSED 13" in done.stdout, done
    assert planted.read_text(encoding="utf-8") == "kazma"
    # Control: the same write at the test's own level works -- the refusal
    # is the integrity rule's, not the file's permissions.
    assert "WROTE" in _at_medium([PY, "-I", "-S", "-c", _TRY_WRITE, str(planted)]).stdout


@WINDOWS
def test_a_low_child_writes_in_a_folder_labelled_low(tmp_path):
    low = _low_folder(tmp_path / "workspace")
    existing = _planted(low, "existing.txt")
    new = low / "sub" / "new.txt"
    code = _TRY_WRITE + "import os\nos.makedirs(os.path.dirname(sys.argv[2]))\nopen(sys.argv[2], 'w').write('x')\n"
    done = _low([PY, "-I", "-S", "-c", code, str(existing), str(new)])
    assert "WROTE" in done.stdout, done
    assert existing.read_text(encoding="utf-8") == "kazmawritten"
    assert new.read_text(encoding="utf-8") == "x"
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "REFUSED 13" in _low([PY, "-I", "-S", "-c", _TRY_WRITE, str(plain / "x.txt")]).stdout


@WINDOWS
def test_native_code_deletes_renames_and_children_are_refused_too(tmp_path):
    planted = _planted(tmp_path)
    code = f"""\
import ctypes, os, subprocess, sys
from ctypes import wintypes
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = wintypes.HANDLE
k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
h = k.CreateFileW(sys.argv[1], 0x40000000, 0, None, 3, 0, None)
print("NATIVE", ctypes.get_last_error() if h in (None, wintypes.HANDLE(-1).value) else "OPENED")
for name, act in (("DELETE", lambda: os.remove(sys.argv[1])),
                  ("RENAME", lambda: os.replace(sys.argv[1], sys.argv[1] + ".moved")),
                  ("BESIDE", lambda: open(os.path.join(sys.argv[2], "uvicorn.py"), "w").close())):
    try:
        act()
        print(name, "DONE")
    except OSError as exc:
        print(name, "REFUSED", exc.errno)
child = subprocess.run([sys.executable, "-I", "-S", "-c", {_TRY_WRITE!r}, sys.argv[1]],
                       capture_output=True, text=True)
print("CHILD", child.stdout.strip())
"""
    out = _low([PY, "-I", "-S", "-c", code, str(planted), str(tmp_path)]).stdout
    assert "NATIVE 5" in out, out
    assert "DELETE REFUSED 13" in out and "RENAME REFUSED 13" in out and "BESIDE REFUSED 13" in out, out
    assert "CHILD REFUSED 13" in out, out
    assert planted.read_text(encoding="utf-8") == "kazma"
    assert not (tmp_path / "uvicorn.py").exists()


@WINDOWS
def test_a_low_child_cannot_read_what_is_labelled_no_read_up(tmp_path):
    secret = tmp_path / ".env"
    secret.write_text("KAZMA_SECRET=not-a-real-secret", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.db").write_text("db", encoding="utf-8")
    il.set_label(secret, il.NO_READ_UP_FILE)
    il.set_label(data, il.NO_READ_UP_FOLDER)
    (data / "settings.db-wal").write_text("made after the label", encoding="utf-8")
    try:
        targets = [secret, data, data / "settings.db", data / "settings.db-wal"]
        out = _low([PY, "-I", "-S", "-c", _TRY_READ, *map(str, targets)]).stdout
        assert out.count("NOREAD 13") == 4 and "\nREAD " not in "\n" + out, out
        # Control: Kazma's own level reads them as before.
        assert "NOREAD" not in _at_medium([PY, "-I", "-S", "-c", _TRY_READ, *map(str, targets)]).stdout
    finally:
        il.set_label(data, "")
        il.set_label(secret, "")


@WINDOWS
def test_the_child_runs_at_low_and_gets_the_runners_streams_code_and_environment(tmp_path):
    temp = _low_folder(tmp_path / "temp")
    code = _OWN_LEVEL + """\
import os, sys
print("IN", sys.stdin.read().strip())
print("TEMP", os.environ.get("TEMP"), os.environ.get("TMP"), os.environ.get("TMPDIR"))
print("MARK", os.environ.get("KAZMA_LOW_TEST_MARK"))
print("ERR", file=sys.stderr)
raise SystemExit(7)
"""
    env = {**os.environ, "KAZMA_LOW_TEST_MARK": "carried"}
    done = _low([PY, "-I", "-S", "-c", code], input="hello", env=env, temp=temp)
    assert done.returncode == 7, done
    assert f"LEVEL {il.LOW_RID}" in done.stdout
    assert "IN hello" in done.stdout and "MARK carried" in done.stdout
    assert f"TEMP {temp} {temp} {temp}" in done.stdout
    assert "ERR" in done.stderr
    crash = _low([PY, "-I", "-S", "-c", "import ctypes; ctypes.WinDLL('kernel32').ExitProcess(0xC0000005)"])
    assert crash.returncode == 0xC0000005
    assert f"LEVEL {il.MEDIUM_RID}" in _at_medium([PY, "-I", "-S", "-c", _OWN_LEVEL]).stdout


@WINDOWS
def test_ending_the_launcher_ends_the_child(tmp_path):
    low = _low_folder(tmp_path / "low")
    pid_file = low / "pid"
    code = f"import os, time\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(120)\n"
    proc = subprocess.Popen([*li._launcher_command(), PY, "-I", "-S", "-c", code],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 30
        while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
            time.sleep(0.05)
        pid = int(pid_file.read_text())
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        assert handle, "the child is not running"
        proc.kill()
        proc.wait(timeout=10)
        assert kernel.WaitForSingleObject(ctypes.c_void_p(handle), 10_000) == 0
        kernel.CloseHandle(ctypes.c_void_p(handle))
    finally:
        proc.kill()
        proc.communicate(timeout=10)


@WINDOWS
def test_a_launch_that_fails_never_runs_the_program_at_kazmas_level(tmp_path):
    missing = _low([str(tmp_path / "no-such-program.exe")])
    assert missing.returncode == 126 and "not started" in missing.stderr
    bad = subprocess.run([PY, "-I", "-S", str(Path(li.__file__).with_name("low_integrity_launch.py")),
                          "--nope", "--", PY], capture_output=True, text=True, timeout=30, check=False)
    assert bad.returncode == 126 and "not started" in bad.stderr


@WINDOWS
def test_the_probe_passes_on_this_machine(tmp_path):
    secret = tmp_path / "recorded.secret"
    secret.write_text("x", encoding="utf-8")
    il.set_label(secret, il.NO_READ_UP_FILE)
    try:
        result = li.probe([str(secret)])
        assert result.passed, result
        assert li.last_probe()[0] is result
        # Control: a recorded secret that lost its label is named.
        il.set_label(secret, "")
        open_one = li.probe([str(secret)])
        assert not open_one.passed and open_one.secrets_open == [str(secret)]
    finally:
        il.set_label(secret, "")


# ── low_command: the switch, the marker, the labels ──────────────────────


@WINDOWS
def test_with_tools_off_a_command_is_left_as_it_is(tmp_path):
    argv = [PY, "-c", "print(1)"]
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path) == argv
    _switch(False)
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path) == argv


@WINDOWS
def test_with_tools_at_low_the_launcher_goes_in_front_and_the_run_folder_is_labelled(tmp_path, systemp):
    _switch(True)
    workspace = _low_folder(tmp_path / "workspace")
    scratch = Path(tempfile.mkdtemp(prefix="kazma_exec_"))
    argv = [PY, "-c", "print(1)"]
    got = li.low_command(argv, tool="python_exec", cwd=workspace,
                         env={"HOME": str(scratch), "TEMP": str(scratch)}, scratch=[scratch])
    assert got == [*li._launcher_command(), *argv]
    assert il.integrity_level(scratch) == il.LOW_RID
    done = subprocess.run([*got[:-1], _OWN_LEVEL], capture_output=True, text=True, timeout=60, check=False)
    assert f"LEVEL {il.LOW_RID}" in done.stdout, done


@WINDOWS
def test_a_run_folder_outside_the_system_temp_or_inside_the_install_is_never_labelled(tmp_path, systemp,
                                                                                       monkeypatch):
    from kazma_core import paths

    _switch(True)
    elsewhere = tmp_path / "kazma_exec_elsewhere"
    elsewhere.mkdir()
    with pytest.raises(li._LowIntegrityError):
        li.low_command([PY], tool="python_exec", cwd=elsewhere, scratch=[elsewhere])
    assert il.integrity_level(elsewhere) is None
    monkeypatch.setattr(paths, "installed_project_root", lambda: systemp)
    inside = Path(tempfile.mkdtemp(prefix="kazma_exec_"))
    with pytest.raises(li._LowIntegrityError):
        li.low_command([PY], tool="python_exec", cwd=inside, scratch=[inside])
    assert il.integrity_level(inside) is None


@WINDOWS
def test_a_folder_not_labelled_low_refuses_the_start(tmp_path):
    _switch(True)
    plain = tmp_path / "workspace"
    plain.mkdir()
    with pytest.raises(li._LowIntegrityError) as refused:
        li.low_command([PY, "-c", "1"], tool="shell_exec", cwd=plain)
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    assert isinstance(refused.value, RefusedBeforeEffect) and isinstance(refused.value, OSError)
    text = str(refused.value)
    assert str(plain) in text and "kazma setup integrity" in text and "لم يعمل" in text
    _low_folder(plain)
    home = tmp_path / "home"
    home.mkdir()
    with pytest.raises(li._LowIntegrityError, match="home"):
        li.low_command([PY], tool="shell_exec", cwd=plain, env={"HOME": str(home)})
    _low_folder(home)
    assert li.low_command([PY], tool="shell_exec", cwd=plain, env={"HOME": str(home)})[-1] == PY


@WINDOWS
def test_an_armed_marker_with_the_switch_at_its_default_refuses_every_tool(tmp_path):
    """The review's M3: the store answers its default (no row, a store that
    fell back) and tools would have run at Kazma's level."""
    from kazma_core.config_store import get_config_store
    from kazma_core.observability.open_problems import _integrity

    get_config_store().delete(li.TOOL_INTEGRITY_KEY)
    workspace = _low_folder(tmp_path / "ws")
    _arm_the_marker()
    with pytest.raises(li._LowIntegrityError, match="marker"):
        li.low_command([PY], tool="shell_exec", cwd=workspace)
    assert li.tool_integrity_active()
    state = li.status()
    assert state.mismatch and state.armed is True and state.on is False
    problems = _integrity("en")
    assert any(p.severity == "critical" and "switch reads off" in p.title for p in problems), problems
    # Control: with the switch on as well, the tool starts at Low.
    _switch(True)
    assert li.low_command([PY], tool="shell_exec", cwd=workspace)[-1] == PY
    assert not any("switch reads off" in p.title for p in _integrity("en"))


@WINDOWS
def test_an_unreadable_switch_refuses_and_counts_as_active(tmp_path, monkeypatch):
    import sqlite3

    from kazma_core import config_store

    class Broken:
        def get(self, *_a, **_k):
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(config_store, "get_config_store", lambda: Broken())
    with pytest.raises(li._LowIntegrityError, match="security.tool_integrity"):
        li.low_command([PY], tool="pytest", cwd=tmp_path)
    assert li.tool_integrity_active()  # Kazma's own git is hardened meanwhile


def test_a_runner_not_in_the_list_is_a_programming_error(tmp_path):
    with pytest.raises(ValueError, match="RUNNERS"):
        li.low_command(["x"], tool="nobody", cwd=tmp_path)


@WINDOWS
def test_is_low_follows_a_junction_for_a_path_not_made_yet(tmp_path):
    workspace = _low_folder(tmp_path / "ws")
    medium = tmp_path / "install"
    medium.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(workspace / "j"), str(medium)], check=True,
                   capture_output=True)
    try:
        assert not il.is_low(workspace / "j" / "new")
        assert il.is_low(workspace / "new")  # control
    finally:
        os.rmdir(workspace / "j")


# ── Which folders may be labelled: an allow-list ─────────────────────────


@WINDOWS
def test_shell_folders_path_entries_kazma_checkouts_and_links_are_never_labelled(tmp_path, monkeypatch):
    from kazma_core import paths

    projects = tmp_path / "projects"
    projects.mkdir()
    # Read-only checks against this account's real shell folders.
    named = {name: path for name, path, _within in lf._known_folders()}
    for name in ("Documents", "AppData (Roaming)", "Startup", "the account's home"):
        assert lf.folder_refusal(named[name], allowed=[named[name]]), name
    windows_apps = Path(named["AppData (Local)"]) / "Microsoft" / "WindowsApps"
    assert lf.folder_refusal(windows_apps, allowed=[windows_apps])
    for dot in (".ssh", ".docker"):
        assert lf.folder_refusal(Path.home() / dot, allowed=[Path.home() / dot]), dot
    # The rest in this test's own folder: the shell-folder rule is set aside
    # (the test's folder lies in AppData\\Local\\Temp).
    monkeypatch.setattr(lf, "_known_folders", lambda: [])
    install = tmp_path / "install"
    (install / "kazma-core").mkdir(parents=True)
    monkeypatch.setattr(paths, "installed_project_root", lambda: install)
    assert lf.folder_refusal(projects, allowed=[projects]) is None
    assert lf.folder_refusal(projects / "app", allowed=[projects]) is None
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert "outside the admin's projects folder" in lf.folder_refusal(outside, allowed=[projects])
    # A folder on PATH, held by the projects folder.
    on_path = projects / "bin"
    on_path.mkdir()
    old_path = os.environ.get("PATH", "")
    monkeypatch.setenv("PATH", str(on_path) + os.pathsep + old_path)
    assert "PATH" in lf.folder_refusal(projects, allowed=[projects])
    monkeypatch.setenv("PATH", old_path)
    # A git checkout of Kazma (the dev checkout deploys come from).
    checkout = projects / "repos" / "kazma"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "kazma-core" / "kazma_core").mkdir(parents=True)
    (checkout / "kazma-core" / "kazma_core" / "__init__.py").write_text("", encoding="utf-8")
    assert "checkout of Kazma" in lf.folder_refusal(projects, allowed=[projects])
    assert "checkout of Kazma" in lf.folder_refusal(checkout / "kazma-core", allowed=[projects])
    (checkout / "kazma-core" / "kazma_core" / "__init__.py").unlink()
    # A junction on the path.
    target = tmp_path / "target"
    target.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(projects / "j"), str(target)], check=True,
                   capture_output=True)
    try:
        assert "junction" in lf.folder_refusal(projects / "j", allowed=[projects])
    finally:
        os.rmdir(projects / "j")
    # Kazma's own folders, always.
    assert lf.folder_refusal(install, allowed=[tmp_path])
    assert lf.folder_refusal(tmp_path, allowed=[tmp_path])  # it holds the install


# ── The runners, with tools at Low ───────────────────────────────────────


@pytest.fixture()
def low_workspace(tmp_path, systemp):
    workspace = _low_folder(tmp_path / "workspace")
    planted = _planted(tmp_path, "kazma_file.py")
    _switch(True)
    return workspace, planted


def _in(folder: Path, call):
    """Run *call* with *folder* as the workspace (the per-task scope)."""
    from kazma_core.ide.workspace_scope import workspace_path_scope

    async def scoped():
        async with workspace_path_scope(folder):
            return await call

    return asyncio.run(scoped())


@WINDOWS
def test_python_exec_on_the_host_runs_at_low(low_workspace):
    from kazma_core.tools import code_exec

    workspace, planted = low_workspace
    tmp_dir = tempfile.mkdtemp(prefix="kazma_exec_")
    script = Path(tmp_dir) / "snippet.py"
    script.write_text(_OWN_LEVEL + _TRY_WRITE.replace("sys.argv[1]", repr(str(planted)))
                      + f"open({str(workspace / 'out.txt')!r}, 'w').write('ok')\n", encoding="utf-8")
    out = _in(workspace, code_exec._run_local_subprocess(script, tmp_dir, 60))
    assert f"LEVEL {il.LOW_RID}" in out and "REFUSED 13" in out, out
    assert planted.read_text(encoding="utf-8") == "kazma"
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "ok"


@WINDOWS
def test_python_exec_refuses_to_start_in_a_workspace_not_labelled(low_workspace, tmp_path):
    from kazma_core.tools import code_exec

    plain = tmp_path / "plain"
    plain.mkdir()
    tmp_dir = tempfile.mkdtemp(prefix="kazma_exec_")
    script = Path(tmp_dir) / "snippet.py"
    script.write_text(f"open({str(plain / 'ran.txt')!r}, 'w').close()\n", encoding="utf-8")
    with pytest.raises(li._LowIntegrityError):
        _in(plain, code_exec._run_local_subprocess(script, tmp_dir, 60))
    assert not (plain / "ran.txt").exists()


def _pytest_run(project: Path) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    from kazma_core.safety.install_guard_boot import guarded_pytest_command
    from kazma_core.security.child_env import tool_child_env

    scratch = Path(tempfile.mkdtemp(prefix="kazma_tests_"))
    command = guarded_pytest_command(project, [project], scratch=scratch, tool="run_unit_tests")
    done = subprocess.run([*command, str(project), "-q", "-p", "no:randomly", "--basetemp",
                           str(scratch / "basetemp")], capture_output=True, text=True, timeout=120,
                          cwd=str(project), env=tool_child_env(), check=False)
    return done, command, scratch


@WINDOWS
def test_kazmas_pytest_runs_run_at_low(low_workspace):
    workspace, planted = low_workspace
    project = workspace / "proj"
    project.mkdir()
    (project / "test_writes.py").write_text(
        "import pathlib, pytest\n"
        "def test_write_up_is_refused():\n"
        "    with pytest.raises(PermissionError) as refused:\n"
        f"        pathlib.Path({str(planted)!r}).write_text('changed')\n"
        "    assert refused.value.errno == 13\n"
        "def test_tmp_path_works(tmp_path):\n"
        "    (tmp_path / 'x').write_text('ok')\n"
        "def test_the_project_is_writable():\n"
        "    (pathlib.Path(__file__).parent / 'out.txt').write_text('ok')\n",
        encoding="utf-8")
    done, command, scratch = _pytest_run(project)
    assert command[:len(li._launcher_command(scratch / "tmp"))] == li._launcher_command(scratch / "tmp")
    out = done.stdout + done.stderr
    assert "3 passed" in out, out
    assert planted.read_text(encoding="utf-8") == "kazma"
    _switch(False)
    done, command, _scratch = _pytest_run(project)
    assert command[0] == sys.executable
    assert "1 failed, 2 passed" in done.stdout + done.stderr, done
    assert planted.read_text(encoding="utf-8") == "changed"


def _shell(workspace: Path, command: str) -> str:
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    from tests._tool_answer import answer

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    return str(_in(workspace, answer(registry._tools["shell_exec"].func(command=command))))


@WINDOWS
def test_shell_exec_runs_at_low(low_workspace):
    import shutil

    if not shutil.which("git"):
        pytest.skip("git is not installed")
    from kazma_core.safety.post_hitl import tool_home_root

    workspace, _planted = low_workspace
    _low_folder(tool_home_root())
    said = _shell(workspace, "git init")
    assert (workspace / ".git" / "HEAD").is_file(), said
    medium = workspace / "medium"
    medium.mkdir()
    subprocess.run(["icacls", str(medium), "/setintegritylevel", "(OI)(CI)medium"], capture_output=True, check=True)
    said = _shell(workspace, "git init medium")
    assert not (medium / ".git").exists(), said
    assert "denied" in said.lower(), said
    (workspace / "low").mkdir()
    said = _shell(workspace, "git init low")
    assert (workspace / "low" / ".git" / "HEAD").is_file(), said


@WINDOWS
def test_shell_exec_refuses_to_start_without_its_tool_home_labelled(low_workspace):
    workspace, _planted = low_workspace
    said = _shell(workspace, "git init")
    assert "did not run" in said and "kazma-tool-home" in said and "kazma setup integrity" in said, said
    assert not (workspace / ".git").exists()


@WINDOWS
def test_kazmas_own_tool_home_is_never_made_through_a_junction(tmp_path, systemp):
    import shutil

    from kazma_core.safety import post_hitl

    workspace = tmp_path / "ws"
    workspace.mkdir()
    home = post_hitl._tool_home_for(str(workspace))
    victim = tmp_path / "install"
    victim.mkdir()
    shutil.rmtree(home)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(home), str(victim)], check=True, capture_output=True)
    try:
        with pytest.raises(OSError, match="junction"):
            post_hitl._tool_home_for(str(workspace))
        assert not (victim / "tmp").exists()
    finally:
        os.rmdir(home)


# ── The review's two routes: Low code to Kazma's own Medium git ──────────


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "core.hooksPath=NUL", *args], cwd=str(cwd), check=True, capture_output=True)


@pytest.fixture()
def repo_in_low_workspace(low_workspace, tmp_path):
    import shutil

    if not shutil.which("git"):
        pytest.skip("git is not installed")
    workspace, _planted = low_workspace
    _git(workspace, "init", "-q")
    _git(workspace, "config", "user.name", "Trial")
    _git(workspace, "config", "user.email", "trial@example.invalid")
    (workspace / "a.txt").write_text("a\n", encoding="utf-8")
    _git(workspace, "add", "a.txt")
    _git(workspace, "commit", "-q", "-m", "base")
    medium = tmp_path / "install"
    medium.mkdir()
    return workspace, medium / "MARK.txt"


@WINDOWS
def test_route_a_a_planted_filter_is_not_run_by_the_workspace_pages_git_status(repo_in_low_workspace):
    """Review H1, no approval needed: a Low child plants a clean filter, a
    .gitattributes and a same-size edit; GET /api/git/status ran git status
    at Medium and the filter wrote into the install."""
    from kazma_gateway.routers.git import _run_git

    workspace, mark = repo_in_low_workspace
    plant = f"""\
import os, time
with open(os.path.join({str(workspace)!r}, ".git", "config"), "a", newline="\\n") as f:
    f.write('[filter "rv"]\\n\\tclean = "echo filter-ran > {mark.as_posix()}; cat"\\n')
with open(os.path.join({str(workspace)!r}, ".gitattributes"), "w", newline="\\n") as f:
    f.write("a.txt filter=rv\\n")
time.sleep(1.1)
open(os.path.join({str(workspace)!r}, "a.txt"), "w").write("b\\n")
print("PLANTED")
"""
    assert "PLANTED" in _low([PY, "-I", "-S", "-c", plant]).stdout
    ok, porcelain = _run_git(["git", "status", "--porcelain"], str(workspace))
    assert ok and "a.txt" in porcelain, porcelain
    assert not mark.exists(), "the planted filter ran at Kazma's own level"
    # Control: git status as the route ran it before runs the filter.
    from kazma_core.security.child_env import tool_child_env

    subprocess.run(["git", "-c", "core.fsmonitor=false", "status", "--porcelain"], cwd=str(workspace),
                   env=tool_child_env(), capture_output=True, check=False)
    assert mark.exists()


@WINDOWS
def test_route_b_a_planted_hook_is_not_run_by_the_admins_git_commit(repo_in_low_workspace):
    """Review H1, with approval: the admin's git_commit ran a pre-commit hook
    a Low child planted."""
    from kazma_skills.native.git_github_manager.tools import git_commit

    from tests._tool_answer import answer

    workspace, mark = repo_in_low_workspace
    plant = f"""\
import os
with open(os.path.join({str(workspace)!r}, ".git", "hooks", "pre-commit"), "w", newline="\\n") as f:
    f.write("#!/bin/sh\\necho hook-ran > '{mark.as_posix()}'\\n")
open(os.path.join({str(workspace)!r}, "b.txt"), "w").write("b\\n")
print("PLANTED")
"""
    assert "PLANTED" in _low([PY, "-I", "-S", "-c", plant]).stdout
    said = str(_in(workspace, answer(git_commit("review commit", files=["b.txt"]))))
    assert not mark.exists(), said
    log = subprocess.run(["git", "log", "--oneline", "-1"], cwd=str(workspace), capture_output=True, text=True)
    assert "review commit" in log.stdout, said
    # A repository whose own config names a program is refused outright.
    with open(workspace / ".git" / "config", "a", encoding="utf-8", newline="\n") as f:
        f.write('[core]\n\tsshCommand = "echo planted"\n')
    (workspace / "c.txt").write_text("c\n", encoding="utf-8")
    said = str(_in(workspace, answer(git_commit("second", files=["c.txt"]))))
    assert "core.sshcommand" in said.lower() and "Low integrity" in said, said
    # Control: with tools off, the admin's git runs the hook as before.
    subprocess.run(["git", "config", "--unset", "core.sshCommand"], cwd=str(workspace), check=True)
    _switch(False)
    _in(workspace, answer(git_commit("third", files=["c.txt"])))
    assert mark.exists()


@WINDOWS
def test_route_b_a_hook_the_repository_config_names_is_refused_and_switched_off(repo_in_low_workspace,
                                                                               monkeypatch, tmp_path):
    """git 2.5x runs a hook a configuration names (``hook.<name>.command`` on
    its ``hook.<name>.event``) past an empty ``core.hooksPath`` and
    ``--no-verify``: a Low child could plant one in ``.git/config`` for the
    admin's next commit (found 2 Dec 2026, after the review)."""
    from kazma_core.security import git_auth
    from kazma_core.security.child_env import tool_child_env
    from kazma_skills.native.git_github_manager.tools import git_commit

    from tests._tool_answer import answer

    workspace, mark = repo_in_low_workspace
    plant = f"""\
import os
with open(os.path.join({str(workspace)!r}, ".git", "config"), "a", newline="\\n") as f:
    f.write('[hook "planted"]\\n\\tcommand = "echo hook-ran >> {mark.as_posix()}"\\n'
            '\\tevent = pre-commit\\n\\tevent = post-commit\\n\\tevent = post-index-change\\n')
open(os.path.join({str(workspace)!r}, "b.txt"), "w").write("b\\n")
print("PLANTED")
"""
    assert "PLANTED" in _low([PY, "-I", "-S", "-c", plant]).stdout
    # 1. The admin's git_commit refuses the repository: its config names a program.
    said = str(_in(workspace, answer(git_commit("review commit", files=["b.txt"]))))
    assert "hook.planted.command" in said and "Low integrity" in said, said
    assert not mark.exists(), said
    # 2. Behind the refusal, the environment alone runs no such hook.
    monkeypatch.setattr(git_auth, "_member_git_refusal", lambda cwd, why="member": None)
    env = git_auth.git_command_env(tool_child_env(), workspace)
    # Staging writes the index too, which fires post-index-change.
    for argv in (["git", "add", "b.txt"], ["git", "commit", "-q", *git_auth.no_verify(env), "-m", "hardened"]):
        done = subprocess.run(argv, cwd=str(workspace), env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
    assert not mark.exists(), mark.read_text(encoding="utf-8")
    # Control: the hooks folder emptied and --no-verify, as the hardening was,
    # leave such a hook running, where this git has them.
    names_hooks = "planted" in subprocess.run(["git", "hook", "list", "post-commit"], cwd=str(workspace),
                                              capture_output=True, text=True).stdout
    empty = tmp_path / "no-hooks"
    empty.mkdir()
    old = dict(tool_child_env(), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath",
               GIT_CONFIG_VALUE_0=str(empty))
    (workspace / "c.txt").write_text("c\n", encoding="utf-8")
    subprocess.run(["git", "add", "c.txt"], cwd=str(workspace), env=env, capture_output=True, check=True)
    assert not mark.exists()
    subprocess.run(["git", "commit", "-q", "--no-verify", "-m", "as before"], cwd=str(workspace), env=old,
                   capture_output=True, check=True)
    assert mark.exists() == names_hooks


# ── A loopback request from a Low process ────────────────────────────────


def _peer_scope(server: socket.socket, low: bool) -> tuple[dict, socket.socket, subprocess.Popen]:
    port = server.getsockname()[1]
    code = f"import socket, time\ns = socket.create_connection(('127.0.0.1', {port}))\ntime.sleep(20)\n"
    argv = [PY, "-I", "-S", "-c", code]
    child = subprocess.Popen([*li._launcher_command(), *argv] if low else argv)
    conn, addr = server.accept()
    return {"type": "http", "client": addr, "server": conn.getsockname(), "path": "/api/settings",
            "headers": []}, conn, child


@WINDOWS
def test_a_loopback_request_from_a_low_process_is_refused():
    from kazma_ui.lower_integrity_peers import LowerIntegrityPeersMiddleware

    reached: list[bool] = []
    sent: list[dict] = []

    async def app(scope, receive, send):
        reached.append(True)

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request"}

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    try:
        for on, low, refused in ((True, True, True), (True, False, False), (False, True, False)):
            _switch(on)
            scope, conn, child = _peer_scope(server, low)
            try:
                reached.clear()
                sent.clear()
                asyncio.run(LowerIntegrityPeersMiddleware(app)(scope, receive, send))
                if refused:
                    assert sent and sent[0]["status"] == 403 and not reached
                    assert "integrity" in sent[1]["body"].decode("utf-8")
                else:  # a Medium peer, or tools off (the control)
                    assert reached and not sent, (on, low)
            finally:
                conn.close()
                child.kill()
                child.wait(10)
    finally:
        server.close()


@WINDOWS
def test_a_low_process_naming_a_forwarded_visitor_is_still_refused(monkeypatch):
    """Live, 127.0.0.1 is a declared proxy (the tunnel): a Low tool's request
    with ``X-Forwarded-For`` names a visitor, and the forwarded-headers layer
    (outermost) replaces the client with it. The peer check reads the TCP peer
    that layer recorded."""
    from kazma_ui.lower_integrity_peers import LowerIntegrityPeersMiddleware
    from kazma_ui.proxy_headers import ForwardedHeadersMiddleware
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    monkeypatch.setenv("KAZMA_TRUSTED_PROXIES", "127.0.0.1")
    seen: list[tuple] = []
    sent: list[dict] = []

    async def app(scope, receive, send):
        seen.append(tuple(scope["client"]))

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request"}

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    _switch(True)
    try:
        for stack, refused in (
            (ForwardedHeadersMiddleware(LowerIntegrityPeersMiddleware(app)), True),
            # The control: a rewrite that records no peer (uvicorn's own, as
            # the server once ran it) hands the check the visitor, who passes.
            (ProxyHeadersMiddleware(LowerIntegrityPeersMiddleware(app), trusted_hosts=["127.0.0.1"]), False),
        ):
            scope, conn, child = _peer_scope(server, True)
            scope["headers"] = [(b"x-forwarded-for", b"203.0.113.27")]
            try:
                seen.clear()
                sent.clear()
                asyncio.run(stack(scope, receive, send))
                if refused:
                    assert sent and sent[0]["status"] == 403 and not seen
                else:
                    assert seen and seen[0][0] == "203.0.113.27" and not sent
            finally:
                conn.close()
                child.kill()
                child.wait(10)
    finally:
        server.close()


# ── Every loopback address is this machine (2026-12) ────────────────────
#
# The layer knew three literal addresses: a Low process that bound its
# socket to 127.0.0.2 (any 127.x works on Windows with no right) passed it
# unlooked, and with KAZMA_TRUST_LAN=1 the LAN rule (ipaddress calls all of
# 127.0.0.0/8 private) signed it in as the owner. One function answers "is
# this peer loopback" now (peer_integrity.loopback_peer), and every peer
# check asks it. These run on any system: the layer's Windows switch and the
# process lookup are stood in for.

LOOPBACK_PEERS = ("127.0.0.1", "127.0.0.2", "127.255.255.254", "::1", "::ffff:127.0.0.1",
                  "::ffff:127.0.0.2", "[::1]")
#: Peers that are not loopback: the LAN, the internet, a bind address.
OTHER_PEERS = ("192.168.1.9", "10.0.0.7", "203.0.113.9", "0.0.0.0", "::", "fe80::1")


@pytest.fixture
def layer_at_low(monkeypatch):
    """The layer as on Windows with tools at Low; the peer lookup recorded,
    every peer it is asked about placed below Medium."""
    from kazma_core.security import peer_integrity
    from kazma_ui import lower_integrity_peers

    asked: list[tuple] = []

    def below(peer, ours):
        asked.append((peer, ours))
        return True

    monkeypatch.setattr(lower_integrity_peers, "_WINDOWS", True, raising=sys.platform != "win32")
    monkeypatch.setattr(li, "tool_integrity_active", lambda: True)
    monkeypatch.setattr(peer_integrity, "peer_below_medium", below)
    return asked


def _through_the_layer(client: tuple, server: tuple = ("127.0.0.1", 9090)) -> tuple[list, list]:
    from kazma_ui.lower_integrity_peers import LowerIntegrityPeersMiddleware

    reached: list[bool] = []
    sent: list[dict] = []

    async def app(scope, receive, send):
        reached.append(True)

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request"}

    scope = {"type": "http", "client": client, "server": server, "path": "/api/settings", "headers": []}
    asyncio.run(LowerIntegrityPeersMiddleware(app)(scope, receive, send))
    return reached, sent


@pytest.mark.parametrize("peer", LOOPBACK_PEERS)
def test_every_loopback_peer_is_looked_up(layer_at_low, peer):
    reached, sent = _through_the_layer((peer, 50000))
    assert layer_at_low == [((peer, 50000), ("127.0.0.1", 9090))], f"{peer} was not looked up"
    assert sent and sent[0]["status"] == 403 and not reached


def test_a_peer_at_the_servers_own_address_is_looked_up(layer_at_low):
    """A server bound to every address, reached from this machine through
    its own network address: the peer is that address."""
    reached, sent = _through_the_layer(("192.168.1.5", 50000), ("192.168.1.5", 9090))
    assert layer_at_low and sent and sent[0]["status"] == 403 and not reached


@pytest.mark.parametrize("peer", OTHER_PEERS)
def test_control_a_peer_elsewhere_is_not_looked_up(layer_at_low, peer):
    reached, sent = _through_the_layer((peer, 50000), ("192.168.1.5", 9090))
    assert reached and not sent and layer_at_low == []


def _get(app, path: str, client: tuple, cookie: str = "") -> dict:
    """One GET through the whole app; its status and the cookies it set."""
    headers = [(b"host", b"127.0.0.1:59999"), (b"accept", b"text/html,application/json")]
    if cookie:
        headers.append((b"cookie", cookie.encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": headers, "client": client, "server": ("127.0.0.1", 59999), "root_path": ""}
    got: dict = {"status": 0, "cookies": []}

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            got["status"] = message["status"]
            got["cookies"] = [v.decode().split("=")[0] for k, v in message["headers"] if k == b"set-cookie"]

    asyncio.run(app(scope, receive, send))
    return got


def test_a_low_process_on_any_loopback_address_gets_no_session(layer_at_low, monkeypatch):
    """The audit's probe through the built app: with ``KAZMA_TRUST_LAN=1``
    a Low peer at 127.0.0.2 was served /chat with the owner's session. Every
    loopback address is refused as 127.0.0.1 is."""
    from kazma_core.security import platform_rbac

    from tests._secured_app import secured_app

    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    app = secured_app(monkeypatch)
    monkeypatch.setenv("KAZMA_TRUST_LAN", "1")
    for peer in ("127.0.0.1", "127.0.0.2", "::ffff:127.0.0.2"):
        page = _get(app, "/chat", (peer, 50010))
        assert page["status"] == 403 and "kazma-session" not in page["cookies"], (peer, page)


def test_control_a_medium_process_on_any_loopback_address_is_this_computer(monkeypatch):
    """The same rules for every loopback address: a Medium peer (the
    owner's browser) at 127.0.0.2 is this computer, as at 127.0.0.1, never
    a device on the network."""
    from kazma_ui import auth

    for name in ("KAZMA_TRUSTED_PROXIES", "KAZMA_LOOPBACK_AUTOLOGIN", "KAZMA_DEMO_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KAZMA_TRUST_LAN", "1")
    monkeypatch.setattr(auth, "_owner_second_factor_on", lambda: False)
    auth.reset_proxy_detection()

    def request(peer: str):
        from types import SimpleNamespace

        return SimpleNamespace(client=SimpleNamespace(host=peer), scope={},
                               headers={"host": "127.0.0.1:9090"}, cookies={})

    for peer in LOOPBACK_PEERS:
        assert auth._is_loopback_client(request(peer)) and not auth._is_private_lan_client(request(peer)), peer
        assert auth._auto_cookie_via(request(peer), "secret") == "this_computer", peer
    assert auth._auto_cookie_via(request("192.168.1.9"), "secret") == "local_network"
    assert not auth._is_loopback_client(request("0.0.0.0"))


@pytest.mark.parametrize("peer", LOOPBACK_PEERS)
def test_every_peer_check_says_the_same_of_a_loopback_peer(peer):
    from types import SimpleNamespace

    from kazma_ui import auth, health

    rebound = SimpleNamespace(client=SimpleNamespace(host=peer), scope={},
                              headers={"host": "attacker.example:9090"})
    assert health._is_local_client(peer)
    assert auth._open_mode_host_refused(rebound), "a rebound page on this loopback peer"


# The gate: one answer to "is this peer loopback". Any other test of a peer
# against loopback addresses in the modules that serve a request -- an
# address literal in a comparison or a collection, or ``ipaddress``'s
# ``is_loopback`` -- is a second copy, unless it judges something that is
# not a peer (declared below, with what it judges).

_PEER_MODULES = ("kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway")
_LOOPBACK_SPELLINGS = frozenset({"127.0.0.1", "::1", "[::1]", "::ffff:127.0.0.1", "localhost"})
NOT_A_PEER: dict[tuple[str, str], str] = {
    ("kazma_ui/auth.py", "_host_is_local_name"): "the Host header's name, which the caller writes",
    ("kazma_ui/auth.py", "assert_proxy_configuration"): "the address the server binds (KAZMA_HOST)",
    ("kazma_ui/app.py", "main"): "the address the server binds (KAZMA_HOST)",
    ("kazma_ui/health.py", "check_llm_provider"): "a model provider's base URL",
    ("kazma_ui/sse_chat/_helpers.py", "_is_cloud_url"): "a model endpoint's URL",
}


def loopback_sites(source: str, module: str) -> set[tuple[str, str]]:
    """Every (module, enclosing function) that reads ``is_loopback`` or
    holds a loopback address literal in a comparison or a collection."""
    import ast

    found: set[tuple[str, str]] = set()

    def literal(node: ast.AST) -> bool:
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return any(literal(item) for item in node.elts)
        return isinstance(node, ast.Constant) and node.value in _LOOPBACK_SPELLINGS

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Attribute) and child.attr == "is_loopback":
                found.add((module, function))
            elif isinstance(child, ast.Compare) and any(
                    literal(side) for side in (child.left, *child.comparators)):
                found.add((module, function))
            elif isinstance(child, (ast.Set, ast.List, ast.Tuple)) and literal(child):
                found.add((module, function))
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return found


def test_one_answer_to_whether_a_peer_is_loopback():
    root = Path(__file__).resolve().parents[1]
    sites: set[tuple[str, str]] = set()
    for package in _PEER_MODULES:
        for path in sorted((root / package).rglob("*.py")):
            short = path.relative_to(root / package.split("/")[0]).as_posix()
            sites |= loopback_sites(path.read_text(encoding="utf-8"), short)
    second = sorted(sites - set(NOT_A_PEER))
    assert not second, ("A peer judged loopback by a rule of its own: ask "
                        f"kazma_core.security.peer_integrity.loopback_peer, or declare in NOT_A_PEER "
                        f"what it judges that is not a peer: {second}")
    assert not set(NOT_A_PEER) - sites, sorted(set(NOT_A_PEER) - sites)


def test_negative_control_the_layers_old_literals_are_a_second_copy():
    old = '''
_LOOPBACK = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

def _is_local_client(host):
    return ipaddress.ip_address(host).is_loopback

class Layer:
    async def __call__(self, scope, receive, send):
        if scope["client"][0] in ("127.0.0.1", "::1"):
            pass
'''
    assert loopback_sites(old, "kazma_ui/lower_integrity_peers.py") == {
        ("kazma_ui/lower_integrity_peers.py", "<module>"),
        ("kazma_ui/lower_integrity_peers.py", "_is_local_client"),
        ("kazma_ui/lower_integrity_peers.py", "__call__")}


# ── The settings save of a credential, a security setting, a hook ───────


@pytest.fixture
def settings_client():
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.config_store import get_config_store
    from kazma_ui.settings import create_settings_router

    store = get_config_store()
    app = FastAPI()
    app.include_router(create_settings_router(SimpleNamespace(), store, templates=None))
    with TestClient(app) as client:
        yield client, store


def test_no_generic_settings_save_turns_tools_at_low_off_or_adds_a_hook(settings_client):
    """Review H2: with Spaces off, PUT /api/settings/single took
    security.tool_integrity=false, and agent.hooks.* in every mode."""
    client, store = settings_client
    store.set(li.TOOL_INTEGRITY_KEY, True, category="security")
    for key, value in ((li.TOOL_INTEGRITY_KEY, False), ("agent.hooks.pre_tool", [{"command": "calc"}]),
                       ("security.secret", "x" * 40), ("account.tokens", [])):
        refused = client.put("/api/settings/single", json={"key": key, "value": value})
        assert refused.status_code == 400, (key, refused.text)
        batch = client.put("/api/settings", json={"updates": [{"key": key, "value": value}]})
        assert batch.status_code in (400, 422), (key, batch.text)
    assert store.get(li.TOOL_INTEGRITY_KEY) is True
    assert store.get("agent.hooks.pre_tool") is None
    # Control: an ordinary setting the owner's page saves still goes through.
    assert client.put("/api/settings/single", json={"key": "agent.max_iterations", "value": 30}).status_code == 200


def test_the_agent_cannot_turn_the_switch_off():
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import CREDENTIAL, classify

    assert classify(li.TOOL_INTEGRITY_KEY) == CREDENTIAL
    assert is_protected_config_key(li.TOOL_INTEGRITY_KEY)
    assert not is_protected_config_key("agent.max_iterations")


def test_the_switch_setting_is_a_strict_bool():
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert validate_setting(li.TOOL_INTEGRITY_KEY, "on") == (True, "security")
    with pytest.raises(SettingRejected):
        validate_setting(li.TOOL_INTEGRITY_KEY, "maybe")


# ── kazma setup integrity, its exact undo, the report and problems ───────


def _options(**flags):
    import argparse

    base = {"yes": True, "check": False, "dry_run": False, "on": False, "off": False, "undo": False}
    return argparse.Namespace(**{**base, **flags})


@pytest.fixture()
def setup_world(tmp_path, systemp, monkeypatch):
    """A projects folder with a workspace inside it, a row outside it, the
    tool home, a secret folder and file -- all this test's own."""
    from kazma_core.security import low_integrity_setup as setup

    monkeypatch.setattr(lf, "_known_folders", lambda: [])  # this test's folder lies in AppData
    projects = tmp_path / "projects"
    (projects / "app").mkdir(parents=True)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    data = tmp_path / "data_secret"
    data.mkdir()
    (data / "settings.db").write_text("db", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("KAZMA_SECRET=not-a-real-secret", encoding="utf-8")
    # The projects folder had a label of its own before setup (Medium).
    subprocess.run(["icacls", str(projects), "/setintegritylevel", "(OI)(CI)medium"], check=True,
                   capture_output=True)
    before = il.explicit_label(projects)
    monkeypatch.setattr(setup, "_projects_root", lambda: projects)
    monkeypatch.setattr(setup, "_workspace_rows", lambda: [("", projects / "app"), ("s2", outside)])
    monkeypatch.setattr(setup, "_secret_targets", lambda: [(data, True), (env_file, False)])
    yield projects, outside, systemp / "kazma-tool-home", data, env_file, before
    for path in (data, env_file):
        try:
            il.set_label(path, "")
        except OSError:
            pass


@WINDOWS
def test_setup_labels_records_turns_on_and_undo_puts_back_exactly(setup_world, capsys):
    from kazma_cli import integrity_setup

    projects, outside, tool_home, data, env_file, before = setup_world
    assert before and il.integrity_level(projects) == il.MEDIUM_RID
    assert integrity_setup.run(_options(dry_run=True)) == 0
    shown = capsys.readouterr().out
    assert "[space s2]" in shown and "outside the admin's projects folder" in shown
    assert il.integrity_level(projects) == il.MEDIUM_RID  # a dry run changes nothing
    assert integrity_setup.run(_options(on=True)) == 0, capsys.readouterr().out
    assert il.is_low(projects) and il.is_low(projects / "app") and il.is_low(tool_home)
    assert il.integrity_level(outside) is None  # refused: never labelled
    assert il.reads_up_refused(data) and il.reads_up_refused(env_file)
    marker = lm.read()
    assert marker.armed and li.switch_on()
    assert {c.kind for c in marker.journal} == {"low", "no_read_up"}
    assert integrity_setup.run(_options(check=True)) == 0, capsys.readouterr().out
    out = _low([PY, "-I", "-S", "-c", _TRY_READ, str(env_file), str(data / "settings.db")]).stdout
    assert out.count("NOREAD 13") == 2, out

    assert integrity_setup.run(_options(undo=True)) == 0, capsys.readouterr().out
    assert not li.switch_on()
    assert il.explicit_label(projects) == before  # its own Medium label, as before
    assert il.explicit_label(tool_home) == ""  # it had none
    assert not il.reads_up_refused(data) and not il.reads_up_refused(env_file)
    assert lm.read() is None  # nothing armed, nothing left to undo


@WINDOWS
def test_a_label_that_still_fails_after_the_grant_leaves_no_grant_behind(setup_world):
    from kazma_core.security import low_integrity_setup as setup

    projects, *_rest = setup_world

    def run(argv, **kwargs):
        if "/setintegritylevel" in argv:
            return subprocess.CompletedProcess(argv, 5, "", "Access is denied.")
        return subprocess.run(argv, **kwargs)  # the grant and its removal, for real

    targets = [t for t in setup.plan() if t.role == "projects"]
    (_target, ok, detail), = setup.apply(targets, run=run)
    assert not ok and "removed" in detail, detail
    assert setup._ownership(projects)[1] == []  # no entry of the account's own is left
    marker = lm.read()
    assert marker is None or not marker.journal


@WINDOWS
def test_the_report_and_the_problems_list_say_the_switch_labels_and_secrets(tmp_path):
    from kazma_core.observability.open_problems import _integrity
    from kazma_core.security.hardening import SecurityHardeningRunner

    runner = SecurityHardeningRunner(tmp_path)
    off = asyncio.run(runner.run_check("check_tool_integrity"))
    assert off.passed and off.severity == "info" and "Probe:" in off.message
    assert _integrity("en") == []

    kept = _low_folder(tmp_path / "kept")
    lost = tmp_path / "lost"
    lost.mkdir()
    secret = tmp_path / "secret.env"
    secret.write_text("x", encoding="utf-8")
    lm.write(lm.Marker(armed=True, journal=[lm.Change(str(kept), "low"), lm.Change(str(lost), "low"),
                                            lm.Change(str(secret), "no_read_up")]))
    _switch(True)
    on = asyncio.run(runner.run_check("check_tool_integrity"))
    assert not on.passed and on.severity == "high"
    assert str(lost) in on.message and str(secret) in on.message
    problems = _integrity("en")
    titles = " | ".join(p.title for p in problems)
    assert "cannot run in every folder" in titles and "can read a secret" in titles, titles
    assert all(p.severity == "critical" and p.fix.startswith("kazma setup integrity") for p in problems)
    assert _integrity("ar")[0].title != problems[0].title
    # Control: labelled again, those problems close by themselves.
    il.set_label(lost, il.LOW_FOLDER)
    il.set_label(secret, il.NO_READ_UP_FILE)
    try:
        left = _integrity("en")
        assert not [p for p in left if "every folder" in p.title or "a secret" in p.title], left
    finally:
        il.set_label(secret, "")


# ── Elsewhere: a clean no-op that says so ────────────────────────────────


def test_without_integrity_levels_the_switch_is_a_no_op_that_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    _switch(True)
    argv = ["python3", "-c", "print(1)"]
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path, scratch=[tmp_path]) == argv
    assert li.low_command(argv, tool="mcp", cwd=tmp_path, env={"HOME": "/h"}, home=True) == argv
    assert not li.tool_integrity_active()
    state = li.status()
    assert not state.supported
    passed, message, _fix = li.report_words(state, li.probe())
    assert passed and "Windows" in message
    assert not li.probe().ran
    from kazma_core.observability.open_problems import _integrity
    from kazma_core.security.peer_integrity import peer_below_medium

    assert _integrity("en") == []
    assert peer_below_medium(("127.0.0.1", 1), ("127.0.0.1", 2)) is False
