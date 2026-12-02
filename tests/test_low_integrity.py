"""Kazma's tools at Windows' Low integrity level (``security/low_integrity``).

The install guard (``safety/install_guard``) runs inside an interpreter the
watched code controls; four review rounds found ways around it from inside.
Windows' no-write-up rule does not depend on anything the child does: a
process at Low integrity is refused every write to a file labelled higher,
native code and the processes it starts included. The owner approved a trial
on 2 Dec 2026, behind the switch ``security.tool_integrity`` (off).

On Windows these start real Low children (the launcher,
``security/low_integrity_launch.py``) against files in this test's own
temporary folder: a planted file at the test's own level is refused, a
folder the test labels Low is written; each refusal has its control (the
same write at Medium works). Then the three runners -- host
``python_exec``, Kazma's pytest runs, ``shell_exec`` -- with the switch on.
Elsewhere the switch is a clean no-op that says so.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from kazma_core.security import low_integrity as li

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
    li._set_low_label(folder)
    assert li.integrity_level(folder) == li.LOW_RID
    return folder


# ── Windows itself refuses ───────────────────────────────────────────────


@WINDOWS
def test_a_low_child_is_refused_a_write_to_a_file_at_kazmas_level(tmp_path):
    planted = _planted(tmp_path)
    assert li.integrity_level(planted) is None  # no label: Medium, as the install's files

    done = _low([PY, "-I", "-S", "-c", _TRY_WRITE, str(planted)])
    assert "REFUSED 13" in done.stdout, done  # EACCES: Windows refused it
    assert planted.read_text(encoding="utf-8") == "kazma"

    # Control: the same write at the test's own level works -- the refusal
    # is the integrity rule's, not the file's permissions.
    assert "WROTE" in _at_medium([PY, "-I", "-S", "-c", _TRY_WRITE, str(planted)]).stdout


@WINDOWS
def test_a_low_child_writes_in_a_folder_labelled_low(tmp_path):
    low = _low_folder(tmp_path / "workspace")
    existing = _planted(low, "existing.txt")  # made before: inherits the label
    new = low / "sub" / "new.txt"
    code = _TRY_WRITE + "import os\nos.makedirs(os.path.dirname(sys.argv[2]))\nopen(sys.argv[2], 'w').write('x')\n"
    done = _low([PY, "-I", "-S", "-c", code, str(existing), str(new)])
    assert "WROTE" in done.stdout, done
    assert existing.read_text(encoding="utf-8") == "kazmawritten"
    assert new.read_text(encoding="utf-8") == "x"
    # Control: a sibling folder without the label is refused.
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "REFUSED 13" in _low([PY, "-I", "-S", "-c", _TRY_WRITE, str(plain / "x.txt")]).stdout


@WINDOWS
def test_native_code_deletes_renames_and_children_are_refused_too(tmp_path):
    """What the in-process guard could not hold: a native call, a delete or
    rename, a file made beside Kazma's, a child process. Each is refused."""
    planted = _planted(tmp_path)
    medium_folder = tmp_path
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
    done = _low([PY, "-I", "-S", "-c", code, str(planted), str(medium_folder)])
    out = done.stdout
    assert "NATIVE 5" in out, done
    assert "DELETE REFUSED 13" in out and "RENAME REFUSED 13" in out and "BESIDE REFUSED 13" in out, out
    assert "CHILD REFUSED 13" in out, out
    assert planted.read_text(encoding="utf-8") == "kazma"
    assert not (medium_folder / "uvicorn.py").exists()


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
    assert f"LEVEL {li.LOW_RID}" in done.stdout
    assert "IN hello" in done.stdout and "MARK carried" in done.stdout
    assert f"TEMP {temp} {temp} {temp}" in done.stdout
    assert "ERR" in done.stderr
    # Exit codes are 32-bit (an access violation's 0xC0000005 passes intact).
    crash = _low([PY, "-I", "-S", "-c", "import ctypes; ctypes.WinDLL('kernel32').ExitProcess(0xC0000005)"])
    assert crash.returncode == 0xC0000005
    # Control: without the launcher the same child reads its level as Medium.
    assert f"LEVEL {li.MEDIUM_RID}" in _at_medium([PY, "-I", "-S", "-c", _OWN_LEVEL]).stdout


@WINDOWS
def test_ending_the_launcher_ends_the_child(tmp_path):
    """A runner's timeout kills the process it started: the launcher. The
    child (and what it started) must go with it."""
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
        assert kernel.WaitForSingleObject(ctypes.c_void_p(handle), 10_000) == 0  # it ended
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
def test_the_probe_passes_on_this_machine():
    result = li.probe()
    assert result.passed, result
    assert li.last_probe()[0] is result


# ── low_command: the switch, the labels, the refusal ─────────────────────


def _switch(on: bool) -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set(li.TOOL_INTEGRITY_KEY, on, category="security")


@WINDOWS
def test_with_the_switch_off_a_command_is_left_as_it_is(tmp_path):
    argv = [PY, "-c", "print(1)"]
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path) == argv
    _switch(False)
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path) == argv


@WINDOWS
def test_with_the_switch_on_the_launcher_goes_in_front_and_the_scratch_is_labelled(tmp_path):
    _switch(True)
    workspace = _low_folder(tmp_path / "workspace")
    scratch = tmp_path / "kazma_exec_x"
    scratch.mkdir()
    argv = [PY, "-c", "print(1)"]
    got = li.low_command(argv, tool="python_exec", cwd=workspace,
                         env={"HOME": str(scratch), "TEMP": str(scratch)}, scratch=[scratch])
    assert got == [*li._launcher_command(), *argv]
    assert li.integrity_level(scratch) == li.LOW_RID
    done = subprocess.run([*got[:-1], _OWN_LEVEL], capture_output=True, text=True, timeout=60,
                          check=False)
    assert f"LEVEL {li.LOW_RID}" in done.stdout, done


@WINDOWS
def test_with_the_switch_on_a_folder_not_labelled_low_refuses_the_start(tmp_path):
    _switch(True)
    plain = tmp_path / "workspace"
    plain.mkdir()
    with pytest.raises(li._LowIntegrityError) as refused:
        li.low_command([PY, "-c", "1"], tool="shell_exec", cwd=plain)
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    assert isinstance(refused.value, RefusedBeforeEffect) and isinstance(refused.value, OSError)
    text = str(refused.value)
    assert str(plain) in text and "kazma setup integrity" in text and "لم يعمل" in text
    # A home or temporary folder the child is told to use is held to the same rule.
    _low_folder(plain)
    home = tmp_path / "home"
    home.mkdir()
    with pytest.raises(li._LowIntegrityError, match="home"):
        li.low_command([PY], tool="shell_exec", cwd=plain, env={"HOME": str(home)})
    # Control: labelled, it starts.
    _low_folder(home)
    assert li.low_command([PY], tool="shell_exec", cwd=plain, env={"HOME": str(home)})[-1] == PY


@WINDOWS
def test_an_unreadable_switch_refuses(tmp_path, monkeypatch):
    import sqlite3

    def broken() -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(li, "switch_on", broken)
    with pytest.raises(li._LowIntegrityError, match="security.tool_integrity"):
        li.low_command([PY], tool="pytest", cwd=tmp_path)


@WINDOWS
def test_a_scratch_folder_inside_the_install_is_never_labelled(tmp_path, monkeypatch):
    from kazma_core import paths

    install = tmp_path / "install"
    (install / "kazma-core").mkdir(parents=True)
    (install / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.setattr(paths, "installed_project_root", lambda: install)
    _switch(True)
    inside = install / "kazma-core" / "tmp"
    inside.mkdir()
    with pytest.raises(li._LowIntegrityError):
        li.low_command([PY], tool="python_exec", cwd=inside, scratch=[inside])
    assert li.integrity_level(inside) is None
    with pytest.raises(li._LowIntegrityError):
        li.low_command([PY], tool="python_exec", cwd=install, scratch=[install])
    assert li.integrity_level(install) is None


def test_a_runner_not_in_the_list_is_a_programming_error(tmp_path):
    with pytest.raises(ValueError, match="RUNNERS"):
        li.low_command(["x"], tool="nobody", cwd=tmp_path)


@WINDOWS
def test_no_folder_a_label_would_carry_into_kazma_or_the_system_is_labelled(tmp_path, monkeypatch):
    from kazma_core import paths

    install = tmp_path / "apps" / "install"
    (install / "kazma-core").mkdir(parents=True)
    monkeypatch.setattr(paths, "installed_project_root", lambda: install)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    refused = {
        "drive root": Path(tmp_path.anchor),
        "above the install": tmp_path / "apps",
        "the install": install,
        "inside the install": install / "kazma-core",
        "the data folder": data,
        "above the data folder": tmp_path,
        "the interpreter": Path(sys.base_prefix),
        "inside the interpreter": Path(sys.base_prefix) / "Lib",
        "the account's home": Path.home(),
        "the system": Path(os.environ.get("SystemRoot", r"C:\Windows")),
    }
    for why, folder in refused.items():
        assert li.folder_refusal(folder), why
    ok = tmp_path / "projects"
    ok.mkdir()
    assert li.folder_refusal(ok) is None
    assert li.folder_refusal(data / "workspace") is None  # the default workspace may be labelled


def test_the_folders_setting_takes_absolute_paths_only(tmp_path):
    folder = str(tmp_path)
    assert li.validate_folders([folder, folder]) == [folder]
    for bad in (folder, ["relative"], [""], [1], [folder + "\x00"]):
        with pytest.raises(ValueError):
            li.validate_folders(bad)
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert validate_setting(li.TOOL_INTEGRITY_KEY, "on") == (True, "security")
    with pytest.raises(SettingRejected):
        validate_setting(li.TOOL_INTEGRITY_KEY, "maybe")


def test_the_agent_cannot_turn_the_switch_off():
    """A credential-class key: ``config_save`` refuses it (safety.protected_config)
    and a restore never writes it (settings_restore)."""
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import CREDENTIAL, classify

    for key in (li.TOOL_INTEGRITY_KEY, li.TOOL_INTEGRITY_FOLDERS_KEY):
        assert classify(key) == CREDENTIAL, key
        assert is_protected_config_key(key), key
    # Control: an ordinary setting is the agent's to change.
    assert not is_protected_config_key("agent.max_iterations")


# ── The three runners, with the switch on ────────────────────────────────


@pytest.fixture()
def low_workspace(tmp_path, monkeypatch):
    """The switch on, a workspace labelled Low and a planted file beside it
    at the test's own level; the system's temporary folder is this test's,
    so the tool home and each run's folder are made (and labelled) here."""
    from kazma_core.tools.file_write import configure_workspace

    temp = tmp_path / "systemp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for name in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temp))
    workspace = _low_folder(tmp_path / "workspace")
    planted = _planted(tmp_path, "kazma_file.py")
    configure_workspace(workspace=str(workspace), allow_absolute=True)
    _switch(True)
    yield workspace, planted
    configure_workspace(workspace=None, allow_absolute=False)


def _in(folder: Path, call):
    """Run *call* with *folder* as the workspace (the per-task scope, which
    outranks the test session's pinned workspace)."""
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
    assert f"LEVEL {li.LOW_RID}" in out and "REFUSED 13" in out, out
    assert planted.read_text(encoding="utf-8") == "kazma"
    assert (workspace / "out.txt").read_text(encoding="utf-8") == "ok"


@WINDOWS
def test_python_exec_refuses_to_start_in_a_workspace_not_labelled(low_workspace, tmp_path):
    from kazma_core.tools import code_exec
    from kazma_core.tools.file_write import configure_workspace

    plain = tmp_path / "plain"
    plain.mkdir()
    configure_workspace(workspace=str(plain), allow_absolute=True)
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
    done = subprocess.run([*command, str(project), "-q", "-p", "no:randomly",
                           "--basetemp", str(scratch / "basetemp")],
                          capture_output=True, text=True, timeout=120, cwd=str(project),
                          env=tool_child_env(), check=False)
    return done, command, scratch


@WINDOWS
def test_kazmas_pytest_runs_run_at_low(low_workspace):
    """The tests run with the install guard in their process too, which
    refuses native calls there: the level shows by what Windows refuses."""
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
    # Control: with the switch off the same run is at the test's own level
    # and writes the planted file.
    _switch(False)
    done, command, _scratch = _pytest_run(project)
    assert command[0] == sys.executable
    assert "1 failed, 2 passed" in done.stdout + done.stderr, done
    assert planted.read_text(encoding="utf-8") == "changed"


def _shell(workspace: Path, command: str) -> str:
    """shell_exec's answer (a refusal as its text, as the model reads it)."""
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
    # A folder inside the workspace labelled Medium stands for Kazma's code:
    # the path checks pass it (it is in the workspace), Windows refuses git.
    medium = workspace / "medium"
    medium.mkdir()
    subprocess.run(["icacls", str(medium), "/setintegritylevel", "(OI)(CI)medium"],
                   capture_output=True, check=True)
    assert li.integrity_level(medium) == li.MEDIUM_RID
    said = _shell(workspace, "git init medium")
    assert not (medium / ".git").exists(), said
    assert "Permission denied" in said or "denied" in said.lower(), said
    # Control: a folder that keeps the workspace's Low label is git's.
    (workspace / "low").mkdir()
    said = _shell(workspace, "git init low")
    assert (workspace / "low" / ".git" / "HEAD").is_file(), said


@WINDOWS
def test_shell_exec_refuses_to_start_without_its_tool_home_labelled(low_workspace):
    workspace, _planted = low_workspace
    said = _shell(workspace, "git init")
    assert "did not run" in said and "kazma-tool-home" in said and "kazma setup integrity" in said, said
    assert not (workspace / ".git").exists()


# ── Elsewhere: a clean no-op that says so ────────────────────────────────


def test_without_integrity_levels_the_switch_is_a_no_op_that_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    _switch(True)
    argv = ["python3", "-c", "print(1)"]
    assert li.low_command(argv, tool="shell_exec", cwd=tmp_path, scratch=[tmp_path]) == argv
    state = li.status()
    assert not state.supported
    passed, message, _fix = li.report_words(state, li.probe())
    assert passed and "Windows" in message
    assert not li.probe().ran
    from kazma_core.observability.open_problems import _integrity

    assert _integrity("en") == []


# ── kazma setup integrity, the security report, the problems list ────────


def _options(**flags):
    import argparse

    base = {"yes": True, "check": False, "dry_run": False, "on": False, "off": False, "undo": False}
    return argparse.Namespace(**{**base, **flags})


@pytest.fixture()
def setup_folders(tmp_path, monkeypatch):
    """A workspace and the tool home in this test's own folder (the system's
    temporary folder is this test's)."""
    from kazma_core.security import low_integrity_setup

    temp = tmp_path / "systemp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    workspace = tmp_path / "projects"
    workspace.mkdir()
    roots = [workspace]
    monkeypatch.setattr(low_integrity_setup, "_workspace_roots", lambda: list(roots))
    return workspace, temp / "kazma-tool-home", roots


@WINDOWS
def test_setup_labels_the_folders_turns_on_and_undo_restores_medium(setup_folders, capsys):
    from kazma_cli import integrity_setup

    workspace, tool_home, _roots = setup_folders
    assert integrity_setup.run(_options(dry_run=True)) == 0
    assert li.integrity_level(workspace) is None  # a dry run changes nothing
    assert integrity_setup.run(_options(on=True)) == 0
    for folder in (workspace, tool_home):
        assert li.integrity_level(folder) == li.LOW_RID, folder
    assert set(li.recorded_folders()) == {str(workspace.resolve()), str(tool_home.resolve())}
    assert li.switch_on()
    assert integrity_setup.run(_options(check=True)) == 0
    assert "probe" in capsys.readouterr().out

    assert integrity_setup.run(_options(undo=True)) == 0
    assert not li.switch_on()
    for folder in (workspace, tool_home):
        assert li.integrity_level(folder) == li.MEDIUM_RID, folder
    assert li.recorded_folders() == []


@WINDOWS
def test_setup_refuses_a_workspace_inside_the_install_and_keeps_the_switch_off(setup_folders, tmp_path,
                                                                                monkeypatch, capsys):
    from kazma_cli import integrity_setup
    from kazma_core import paths

    _workspace, _tool_home, roots = setup_folders
    install = tmp_path / "install"
    (install / "kazma-core").mkdir(parents=True)
    monkeypatch.setattr(paths, "installed_project_root", lambda: install)
    roots[:] = [install]  # live's layout: the workspace is the install's folder
    assert integrity_setup.run(_options(on=True)) == 1
    out = capsys.readouterr().out
    assert "inside Kazma's install" in out and "stays off" in out
    assert li.integrity_level(install) is None
    assert not li.switch_on()


@WINDOWS
def test_the_security_report_and_the_problems_list_say_the_switch_and_the_labels(tmp_path):
    from kazma_core.config_store import get_config_store
    from kazma_core.observability.open_problems import _integrity
    from kazma_core.security.hardening import SecurityHardeningRunner

    runner = SecurityHardeningRunner(tmp_path)
    off = asyncio.run(runner.run_check("check_tool_integrity"))
    assert off.passed and off.severity == "info" and "off" in off.message
    assert "Probe:" in off.message  # the probe ran and passed
    assert _integrity("en") == []

    kept = _low_folder(tmp_path / "kept")
    lost = tmp_path / "lost"  # recorded, but no longer Low
    lost.mkdir()
    get_config_store().set(li.TOOL_INTEGRITY_FOLDERS_KEY, [str(kept), str(lost)], category="security")
    _switch(True)
    on = asyncio.run(runner.run_check("check_tool_integrity"))
    assert not on.passed and on.severity == "high"
    assert str(lost) in on.message and "kazma setup integrity" in on.recommendation
    problems = _integrity("en")
    assert [p.source for p in problems] == ["integrity"] and str(lost) in problems[0].detail
    assert problems[0].fix == "kazma setup integrity"
    arabic = _integrity("ar")[0]
    assert "المجلدات" in arabic.detail and arabic.title != problems[0].title
    # Control: labelled again, the problem closes by itself.
    li._set_low_label(lost)
    assert _integrity("en") == []
    assert asyncio.run(runner.run_check("check_tool_integrity")).passed
