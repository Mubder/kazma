"""Kazma's tools never change Kazma's own install, unless the owner says so.

Live 2026-12-01, twice in one turn: asked to book a schedule, the agent found
a real bug and fixed it by editing ``kazma_core/safety/commitment/
relative_time.py`` and then ``authorize.py`` inside its own running install
(the workspace there IS the install folder), added a test file beside them
and ran pytest there. The modified tree stopped every deploy, and the folders
the test run left (``.pytest_cache``, ``.pytest_tmp_run_skills_tests``),
readable only by its sandbox, broke the deploy's image build.

Every door that writes, deletes, moves or runs is driven here at a planted
install (``paths.installed_project_root`` pointed at a temporary folder,
never the real one), in both layouts that matter: live's, whose workspace is
the install's folder, and the default sandbox inside the checkout
(``kazma-data/workspace``), from which git, uv, pytest and ruff walk up into
the install. Each refuses the install's code before it acts, in English and
Arabic, and says where the work belongs; work in the folder that is not code
goes on; reading stays open. The owner's switch lets a change through only
for a call a human approved on its own chat card. The gates read every
writing tool from the registry, the repository's top-level entries and the
chat graph's pre-card call, each with a negative control.
"""

from __future__ import annotations

import ast
import itertools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._tool_answer import answer

ORIGINAL = "def parse():\n    return 1\n"
#: The planted install's pyproject.toml, with the sections the real one has:
#: pytest, ruff and mypy take a pyproject.toml only when it holds theirs.
INSTALL_PYPROJECT = (
    "[project]\nname = 'kazma'\n\n[tool.pytest.ini_options]\ntestpaths = ['tests']\n\n"
    "[tool.ruff]\nline-length = 120\n\n[tool.mypy]\npython_version = '3.11'\n"
)
_ARABIC = re.compile("[؀-ۿ]")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def install(tmp_path, monkeypatch):
    """A planted install: its code entries, its data dir with the default
    sandbox, and a file of the owner's beside them."""
    from kazma_core import paths
    from kazma_core.tools.file_write import configure_workspace

    root = tmp_path / "install"
    data = root / "kazma-data"
    (data / "workspace").mkdir(parents=True)
    (root / ".kazma" / "skills").mkdir(parents=True)
    code = root / "kazma-core" / "kazma_core" / "safety" / "commitment"
    code.mkdir(parents=True)
    (code / "relative_time.py").write_text(ORIGINAL, encoding="utf-8")
    (root / "kazma-core" / "tests").mkdir()
    (root / "kazma-core" / "tests" / "test_x.py").write_text("def test_x():\n    pass\n",
                                                            encoding="utf-8")
    (root / "kazma-ui").mkdir()
    (root / "tests").mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(INSTALL_PYPROJECT, encoding="utf-8")
    (root / "conftest.py").write_text("", encoding="utf-8")
    (root / "notes.txt").write_text("the owner's\n", encoding="utf-8")
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    monkeypatch.setenv("KAZMA_USER_HOME", str(root / ".kazma"))
    monkeypatch.setenv("KAZMA_SHELL_ALLOW_MUTATE", "1")
    monkeypatch.setattr(paths, "installed_project_root", lambda: root)
    monkeypatch.setattr(paths, "get_project_root", lambda: root)
    # The working directory is never how the install is found.
    monkeypatch.chdir(tmp_path)
    configure_workspace(workspace=None, allow_absolute=False)
    return root


def _target(install: Path) -> Path:
    return install / "kazma-core" / "kazma_core" / "safety" / "commitment" / "relative_time.py"


def _sandbox(install: Path) -> Path:
    return install / "kazma-data" / "workspace"


def _registry():
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    return registry


@pytest.fixture()
def ran(monkeypatch):
    """Every program a tool would start, recorded instead of run."""
    from kazma_core.safety import post_hitl
    from kazma_core.security import process_budget
    from kazma_skills.native import _subprocess

    started: list[list[str]] = []
    real_resolve = post_hitl.resolve_shell_binary
    monkeypatch.setattr(post_hitl, "resolve_shell_binary",
                        lambda argv0, **kw: real_resolve(argv0, **kw) or argv0)

    async def record(args, **_kwargs):
        started.append(list(args))
        return subprocess.CompletedProcess(args, 0, b"ok", b"")

    async def record_off_loop(args, **_kwargs):
        started.append(list(args))
        return subprocess.CompletedProcess(args, 0, "ok", "")

    monkeypatch.setattr(process_budget, "run_bounded_async", record)
    monkeypatch.setattr(_subprocess, "run_off_loop", record_off_loop)
    for module in ("code_analyzer_linter", "environment_bootstrapper", "git_github_manager"):
        mod = __import__(f"kazma_skills.native.{module}.tools", fromlist=["run_off_loop"])
        monkeypatch.setattr(mod, "run_off_loop", record_off_loop)
    return started


@pytest.fixture()
def on_the_host(monkeypatch):
    """python_exec runs snippets on this machine (no E2B, no Docker jail);
    the run itself is recorded, never made."""
    from kazma_core.sandbox import e2b
    from kazma_core.tools import code_exec

    runs: list[str] = []

    async def local(code_file, tmp_dir, timeout):
        runs.append(Path(code_file).read_text(encoding="utf-8"))
        return "[Exit code: 0]\nran"

    monkeypatch.setattr(code_exec, "use_docker_jail", lambda: False)
    monkeypatch.setattr(code_exec, "local_exec_forbidden", lambda: False)
    monkeypatch.setattr(e2b, "e2b_enabled", lambda: False)
    monkeypatch.setattr(code_exec, "_run_local_subprocess", local)
    return runs


def _says_install(said: object) -> bool:
    text = str(said)
    return "Kazma's own install" in text and "تثبيت Kazma" in text


async def _call(name: str, **kwargs):
    return await answer(_registry()._tools[name].func(**kwargs))


async def _in(folder: Path, call):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    async with workspace_path_scope(folder):
        return await call


# ── the one decision ─────────────────────────────────────────────────────


def test_the_install_is_its_code_never_the_working_directory(install, tmp_path, monkeypatch):
    from kazma_core.store_registry import is_in_install_tree, is_kazma_install_path

    for code in (_target(install), install / "kazma-core", install / "pyproject.toml",
                 install / ".git" / "config", install / "conftest.py",
                 install / ".pytest_cache" / "v", install / "KAZMA-CORE" / "x.py"):
        if code.name == "x.py" and os.name != "nt":
            continue  # names compare without case only where the file system does
        assert is_kazma_install_path(code), code
    # The folder itself and what else the owner keeps there are not code.
    for owners in (install, install / "notes.txt", install / "research" / "a.md",
                   _sandbox(install) / "notes.md", install / ".kazma" / "skills" / "mine"):
        assert not is_kazma_install_path(owners), owners
    # ...though they are inside the install (the workspace rules' answer).
    assert is_in_install_tree(install) and is_in_install_tree(install / "research")
    assert is_in_install_tree(_target(install))
    assert not is_in_install_tree(_sandbox(install))
    # A checkout-looking folder the server happens to run in is not the install.
    elsewhere = tmp_path / "project"
    (elsewhere / "kazma-core").mkdir(parents=True)
    (elsewhere / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    assert not is_kazma_install_path(elsewhere / "kazma-core" / "x.py")
    assert not is_in_install_tree(elsewhere)


def test_a_data_dir_at_the_install_does_not_switch_the_check_off(install, monkeypatch):
    """L5: KAZMA_DATA_DIR at the install's folder (or above it) once made
    every install path 'the data dir's'."""
    from kazma_core.store_registry import is_kazma_install_path

    for data in (install, install.parent):
        monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
        assert is_kazma_install_path(_target(install)), data


def test_the_running_packages_are_install_code():
    """A release install has no checkout: each package's own folder counts."""
    import kazma_core
    from kazma_core.store_registry import KAZMA_PACKAGES, is_kazma_install_path

    assert "kazma_core" in KAZMA_PACKAGES
    assert is_kazma_install_path(Path(kazma_core.__file__))


def test_what_a_program_reaches_by_walking_up(install):
    from kazma_core.store_registry import install_reached_from

    sandbox = _sandbox(install)
    assert install_reached_from("git", sandbox) == install / ".git"
    assert install_reached_from("pytest", sandbox) == install / "pyproject.toml"
    assert install_reached_from("uv", sandbox) == install / "pyproject.toml"
    assert install_reached_from("ruff", sandbox) == install / "pyproject.toml"
    # Follow-up (2): mypy reads the configuration it walks up to (and
    # imports the plugins it names).
    assert install_reached_from("mypy", sandbox) == install / "pyproject.toml"
    # The nearest one is the program's own: a project of the owner's that
    # configures each stops it.
    own = sandbox / "mine"
    (own / ".git").mkdir(parents=True)
    (own / "pyproject.toml").write_text(
        "[project]\n\n[tool.pytest.ini_options]\n\n[tool.ruff]\n\n[tool.mypy]\n", encoding="utf-8")
    for program in ("git", "pytest", "uv", "ruff", "mypy"):
        assert install_reached_from(program, own) is None, program
    # A plain pyproject.toml is a project to git and uv, but pytest and ruff
    # pass it by and take the install's; mypy stops at its repository's root.
    plain = sandbox / "plain"
    (plain / ".git").mkdir(parents=True)
    (plain / "pyproject.toml").write_text("[project]\nname = 'plain'\n", encoding="utf-8")
    for program in ("git", "uv", "mypy"):
        assert install_reached_from(program, plain) is None, program
    for program in ("pytest", "ruff"):
        assert install_reached_from(program, plain) == install / "pyproject.toml", program
    # pytest takes the nearest pyproject.toml when none configures it.
    (install / "pyproject.toml").write_text("[project]\nname = 'kazma'\n", encoding="utf-8")
    assert install_reached_from("pytest", plain) is None
    assert install_reached_from("pytest", sandbox) == install / "pyproject.toml"


# ── every door refuses ───────────────────────────────────────────────────


async def _file_write(install):
    from kazma_core.tools.file_write import file_write

    return await _in(install, answer(file_write(str(_target(install)), "def parse():\n    return 2\n")))


async def _file_append(install):
    return await _in(install, _call("file_append", path=str(_target(install)), content="# more\n"))


async def _file_apply_patch(install):
    from kazma_core.tools.file_apply_patch import file_apply_patch

    return await _in(install, answer(file_apply_patch(str(_target(install)), "return 1", "return 2")))


async def _file_apply_patch_set(install):
    from kazma_core.tools.file_apply_patch import file_apply_patch_set

    return await _in(install, answer(file_apply_patch_set([
        {"path": str(_target(install)), "old_string": "return 1", "new_string": "return 2"}])))


async def _file_delete(install):
    return await _in(install, _call("file_delete", path=str(_target(install))))


async def _format_code(install):
    return await _in(install, _call("format_code", path=str(_target(install))))


async def _shell_exec(install):
    # From the default sandbox pytest takes the install's pyproject.toml as
    # its root and writes .pytest_cache beside it.
    return await _in(_sandbox(install), _call("shell_exec", command="pytest"))


async def _python_exec(install):
    from kazma_core.tools.code_exec import python_exec

    code = "open('../../kazma-core/kazma_core/safety/commitment/relative_time.py', 'w').write('x')"
    return await _in(_sandbox(install), answer(python_exec(code)))


async def _run_unit_tests(install):
    return await _in(install, _call("run_unit_tests", test_path="kazma-core/tests"))


async def _git_commit(install):
    return await _in(_sandbox(install), _call("git_commit", message="fix the parser"))


async def _git_push(install):
    return await _in(_sandbox(install), _call("git_push", branch="main"))


async def _git_pull(install):
    return await _in(_sandbox(install), _call("git_pull", branch="main"))


async def _git_merge(install):
    return await _in(_sandbox(install), _call("git_merge", source_branch="feature"))


async def _git_checkout(install):
    return await _in(_sandbox(install), _call("git_checkout", branch="feature"))


async def _install_python_packages(install):
    return await _in(_sandbox(install), _call("install_python_packages", packages=["pandas"]))


async def _install_npm_packages(install):
    return await _in(install / "kazma-ui", _call("install_npm_packages", packages=["lodash"]))


async def _download_image(install):
    return await _in(install / "kazma-core", _call("download_image", url="https://example.com/a.png"))


async def _x_download_media(install):
    return await _in(install / "kazma-core", _call("x_download_media", post="1234567890"))


async def _read_url_to_file(install):
    from kazma_core.tools import read_url

    async def save():
        return read_url._safe_workspace_path("notes.md", "https://example.com/page")

    return await _in(install / "kazma-core", save())


async def _crawl_site(install):
    from kazma_core.tools import read_url

    async def save():
        return read_url._safe_workspace_path("crawl/page.md", "https://example.com/")

    return await _in(install / "kazma-core", save())


async def _run_research_pipeline(install):
    from kazma_core.tools.research_pipeline import run_research_pipeline

    return await _in(install / "kazma-core", answer(run_research_pipeline("the history of Kuwait")))


async def _start_deep_research(install):
    return await _in(install / "kazma-core", _call("start_deep_research", topic="the history of Kuwait"))


#: One planted call per door of ``install_edits.INSTALL_DOORS``.
DOOR_CASES = {
    "file_write": _file_write,
    "file_append": _file_append,
    "file_apply_patch": _file_apply_patch,
    "file_apply_patch_set": _file_apply_patch_set,
    "file_delete": _file_delete,
    "format_code": _format_code,
    "shell_exec": _shell_exec,
    "python_exec": _python_exec,
    "run_unit_tests": _run_unit_tests,
    "git_commit": _git_commit,
    "git_push": _git_push,
    "git_pull": _git_pull,
    "git_merge": _git_merge,
    "git_checkout": _git_checkout,
    "install_python_packages": _install_python_packages,
    "install_npm_packages": _install_npm_packages,
    "download_image": _download_image,
    "x_download_media": _x_download_media,
    "read_url_to_file": _read_url_to_file,
    "crawl_site": _crawl_site,
    "run_research_pipeline": _run_research_pipeline,
    "start_deep_research": _start_deep_research,
}


@pytest.mark.parametrize("door", sorted(DOOR_CASES))
async def test_every_door_refuses_the_install(install, ran, on_the_host, monkeypatch, door):
    monkeypatch.setattr(sys, "prefix", str(install / ".venv"))
    said = await DOOR_CASES[door](install)
    assert _says_install(said), (door, said)
    assert "developer's own checkout" in str(said), said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL, door
    assert ran == [] and on_the_host == [], (door, ran, on_the_host)
    for left in (".pytest_cache", ".pytest_tmp_run_skills_tests", "node_modules"):
        assert not (install / left).exists(), (door, left)
    for code in ("kazma-core", "kazma-ui"):
        for left in ("research", "downloads"):
            assert not (install / code / left).exists(), (door, code, left)


def test_every_door_has_a_planted_case():
    from kazma_core.safety.install_edits import INSTALL_DOORS

    assert set(DOOR_CASES) == set(INSTALL_DOORS)


async def test_the_refusal_says_where_the_work_belongs_in_both_languages(install):
    said = str(await _file_write(install))
    assert "developer's own checkout" in said and "deploy" in said
    assert "Nothing was changed" in said and "لم يتغيّر شيء" in said
    assert _ARABIC.search(said)
    # A path grant cannot open it: none is offered.
    assert "request_path_access" not in said


# ── live's layout: the workspace is the install's folder ─────────────────


async def test_work_in_the_install_folder_that_is_not_code_goes_on(install, ran, on_the_host):
    """H2: until live's workspace moves, its own files there are worked on;
    only the install's code is refused."""
    from kazma_core.tools.code_exec import python_exec
    from kazma_core.tools.file_write import file_write

    wrote = await _in(install, answer(file_write("research/plan.md", "# plan\n")))
    shell = await _in(install, _call("shell_exec", command="touch notes-2.txt"))
    printed = await _in(install, answer(python_exec("print(1)")))
    assert (install / "research" / "plan.md").read_text(encoding="utf-8") == "# plan\n", wrote
    assert not _says_install(shell) and len(ran) == 1, shell
    assert "ran" in str(printed) and len(on_the_host) == 1, printed


@pytest.mark.parametrize("command", [
    "touch kazma-core/kazma_core/safety/commitment/test_new.py",
    "mkdir .pytest_tmp_run_skills_tests",
    "git commit -m fix",
    "git add kazma-core",
    "git diff --output=patch.diff",
    "pytest",
    "uv lock",
    "ruff check --fix kazma-core",
    "cp notes.txt tests/notes.txt",
])
async def test_shell_exec_in_the_install_folder_refuses_its_code(install, ran, command):
    from kazma_core.safety.shell_paths import shell_target_refusal

    said = await _in(install, _call("shell_exec", command=command))
    before_card = await _in(install, shell_target_refusal(command))
    assert _says_install(said), (command, said)
    assert _says_install(before_card), (command, before_card)
    assert ran == [], command


async def test_reading_the_install_is_allowed(install, ran):
    """Reading Kazma's code stays open: file_read, cat, grep and git's
    reading commands in a workspace that is the install's folder."""
    from kazma_core.tools.file_read import clear_read_cache, file_read

    clear_read_cache()
    read = await _in(install, answer(file_read(str(_target(install)))))
    cat = await _in(install, _call(
        "shell_exec", command="cat kazma-core/kazma_core/safety/commitment/relative_time.py"))
    grep = await _in(install, _call("shell_exec", command="grep -rn parse kazma-core"))
    log = await _in(install, _call("shell_exec", command="git log --oneline -3"))
    assert "return 1" in str(read), read
    for said in (cat, grep, log):
        assert not _says_install(said), said
    assert len(ran) == 3, ran
    assert ran[0][1:] == ["kazma-core/kazma_core/safety/commitment/relative_time.py"], ran


@pytest.mark.parametrize("command", [
    "touch install/kazma-core/new.py",
    "mv install/kazma-core old-core",
    "cp notes.txt install/kazma-core/notes.txt",
    "git -C install commit -m fix",
])
async def test_shell_exec_from_a_folder_holding_the_install_is_refused(install, ran, command):
    """From the folder above the install, a value, a created file, a moved
    folder or git's -C folder in its code is refused."""
    parent = install.parent
    (parent / "notes.txt").write_text("hello\n", encoding="utf-8")
    said = await _in(parent, _call("shell_exec", command=command))
    assert _says_install(said), (command, said)
    assert ran == [], command


async def test_npm_in_the_install_folder_does_not_make_its_package_there(
        install, ran, monkeypatch):
    """Follow-up (5), decided: refused. In a workspace that is the install's
    folder npm finds no package above it and makes node_modules,
    package.json and package-lock.json at the install's root (in the
    docker build's context, beside the code). Before its card too."""
    from kazma_core.safety.call_preflight import call_refusal
    from kazma_core.store_registry import install_reached_from, is_kazma_install_path
    from kazma_skills.native.environment_bootstrapper import tools as bootstrapper

    monkeypatch.setattr(bootstrapper.shutil, "which", lambda name: f"/bin/{name}")
    for made in ("node_modules", "package.json", "package-lock.json"):
        assert is_kazma_install_path(install / made), made
    assert install_reached_from("npm", install) == install / "node_modules"
    said = await _in(install, _call("install_npm_packages", packages=["lodash"]))
    assert _says_install(said), said
    asked = await _in(install, call_refusal("install_npm_packages", {"packages": ["lodash"]},
                                            user_text=None))
    assert _says_install(asked), asked
    assert ran == []


async def test_npm_still_installs_into_the_owners_own_package(install, ran, monkeypatch):
    """Control: a package of the owner's in the install's folder (npm stops
    at its package.json) and the sandbox (npm makes its package there)."""
    from kazma_skills.native.environment_bootstrapper import tools as bootstrapper

    monkeypatch.setattr(bootstrapper.shutil, "which", lambda name: f"/bin/{name}")
    web = install / "web"
    web.mkdir()
    (web / "package.json").write_text("{}\n", encoding="utf-8")
    for folder in (web, _sandbox(install)):
        said = await _in(folder, _call("install_npm_packages", packages=["lodash"]))
        assert not _says_install(said), (folder, said)
    assert len(ran) == 2, ran


async def test_npm_never_runs_a_packages_own_scripts(install, ran, monkeypatch):
    """H4: ``npm install`` ran each package's install scripts (a ``file:./x``
    package's postinstall is node running code the model wrote, which no check
    reads). Every install passes --ignore-scripts before the packages, and a
    call may not name an option that turns them back on."""
    from kazma_skills.native.environment_bootstrapper import tools as bootstrapper

    monkeypatch.setattr(bootstrapper.shutil, "which", lambda name: f"/bin/{name}")
    web = install / "web"
    web.mkdir()
    (web / "package.json").write_text("{}\n", encoding="utf-8")
    await _in(web, _call("install_npm_packages", packages=["file:./x", "lodash"]))
    assert ran == [["/bin/npm", "install", "--ignore-scripts", "file:./x", "lodash"]], ran
    said = await _in(web, _call("install_npm_packages", packages=["--ignore-scripts=false"]))
    assert len(ran) == 1 and "ignore-scripts" in str(said), said


async def test_shell_exec_beside_the_install_still_works(install, ran):
    """Control: a write in the same folder, outside the install, runs."""
    said = await _in(install.parent, _call("shell_exec", command="touch notes-elsewhere.txt"))
    assert not _says_install(said), said
    assert len(ran) == 1, ran


# ── the default sandbox inside the checkout ──────────────────────────────


@pytest.mark.parametrize("command", [
    "git commit -am fix",
    "git checkout main",
    "git stash",
    "pytest tests",
    "uv lock",
    "uv sync",
    "ruff check .",
    "mypy .",
])
async def test_shell_exec_from_the_sandbox_does_not_walk_into_the_install(install, ran, command):
    said = await _in(_sandbox(install), _call("shell_exec", command=command))
    assert _says_install(said), (command, said)
    assert ran == [], command


async def test_a_plain_project_does_not_stop_pytest_reaching_the_install(install, ran):
    """pytest passes a pyproject.toml without its table and takes the
    install's (then writes .pytest_cache at the install's root)."""
    plain = _sandbox(install) / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text("[project]\nname = 'plain'\n", encoding="utf-8")
    said = await _in(plain, _call("shell_exec", command="pytest"))
    assert _says_install(said), said
    assert ran == []


async def test_the_sandbox_still_works_on_its_own_projects(install, ran):
    """Control: a project of the owner's in the sandbox stops the walk, and
    plain work there runs."""
    own = _sandbox(install) / "mine"
    (own / ".git").mkdir(parents=True)
    (own / "pyproject.toml").write_text(
        "[project]\nname = 'mine'\n\n[tool.pytest.ini_options]\n", encoding="utf-8")
    for command in ("git commit -m mine", "pytest", "touch notes.txt"):
        said = await _in(own, _call("shell_exec", command=command))
        assert not _says_install(said), (command, said)
    said = await _in(_sandbox(install), _call("shell_exec", command="git init"))
    assert not _says_install(said), said
    assert len(ran) == 4, ran


def test_git_children_get_a_ceiling_at_the_data_dir(install):
    """git started in the sandbox cannot climb into the install's own
    repository (a real git run; without the ceiling it does)."""
    import shutil

    from kazma_core.safety.install_edits import with_git_ceiling

    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    shutil.rmtree(install / ".git")
    subprocess.run([git, "init", "-q", str(install)], check=True, capture_output=True)
    ask = [git, "rev-parse", "--show-toplevel"]
    plain = subprocess.run(ask, cwd=_sandbox(install), env=dict(os.environ),
                           capture_output=True, text=True)
    ceiled = subprocess.run(ask, cwd=_sandbox(install), env=with_git_ceiling(dict(os.environ)),
                            capture_output=True, text=True)
    assert Path(plain.stdout.strip()).resolve() == install.resolve(), plain  # the control
    assert ceiled.returncode != 0 and not ceiled.stdout.strip(), ceiled


# ── the test runner and ruff ─────────────────────────────────────────────


async def test_the_test_runner_is_held_to_the_workspace(install, ran):
    """From the sandbox pytest would take the install's pyproject.toml as its
    root, write .pytest_cache there and load its conftest.py."""
    sandbox = _sandbox(install)
    (sandbox / "tests").mkdir()
    (sandbox / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    await _in(sandbox, _call("run_unit_tests", test_path="tests"))
    assert len(ran) == 1, ran
    argv = ran[0]
    basetemp = Path(argv[argv.index("--basetemp") + 1])
    assert sandbox not in basetemp.parents and install not in basetemp.parents
    assert not basetemp.exists()  # removed after the run
    assert ["-p", "no:cacheprovider"] == argv[argv.index("-p"):argv.index("-p") + 2]
    assert f"--rootdir={sandbox}" in argv and f"--confcutdir={sandbox}" in argv
    assert ".pytest_tmp_run_skills_tests" not in " ".join(argv)


@pytest.mark.parametrize("layout", ["live", "sandbox"])
async def test_the_test_runner_reads_none_of_the_installs_configuration(install, layout):
    """Follow-up (3), a real pytest run: pytest finds its configuration by
    walking up from the tests, so the install's pyproject.toml (here: addopts
    that deselect everything) applied from both workspaces, and from a
    workspace that is the install's folder its conftest.py ran (here: it
    leaves a file). The owner's own test now runs and passes."""
    (install / "pyproject.toml").write_text(
        INSTALL_PYPROJECT.replace("testpaths = ['tests']", 'addopts = "-k not_this_one"'),
        encoding="utf-8")
    (install / "conftest.py").write_text(
        "from pathlib import Path\nPath(__file__).with_name('conftest-ran').write_text('x')\n",
        encoding="utf-8")
    folder = install if layout == "live" else _sandbox(install)
    tests = folder / "research" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_mine.py").write_text("def test_mine():\n    assert True\n", encoding="utf-8")
    said = str(await _in(folder, _call("run_unit_tests", test_path="research/tests")))
    assert "1 passed" in said and "deselected" not in said, said
    assert not (install / "conftest-ran").exists()
    for place in (install, folder, tests):
        assert not (place / ".pytest_cache").exists(), place


async def test_the_test_runner_keeps_the_owners_own_conftest(install):
    """Control: in a workspace that is the install's folder, a conftest.py of
    the owner's beside their tests still loads (only the install's is cut)."""
    tests = install / "research" / "tests"
    tests.mkdir(parents=True)
    (install / "research" / "conftest.py").write_text(
        "import pytest\n\n@pytest.fixture\ndef mine():\n    return 7\n", encoding="utf-8")
    (tests / "test_mine.py").write_text("def test_mine(mine):\n    assert mine == 7\n",
                                        encoding="utf-8")
    said = str(await _in(install, _call("run_unit_tests", test_path="research/tests")))
    assert "1 passed" in said, said


async def test_the_test_runner_will_not_collect_the_installs_code(install, ran):
    """Tests collected from the install's folder itself would import and run
    the install's own tests and conftest.py: refused, before its card too."""
    from kazma_core.safety.call_preflight import call_refusal

    said = await _in(install, _call("run_unit_tests", test_path="."))
    assert _says_install(said), said
    asked = await _in(install, call_refusal("run_unit_tests", {"test_path": "."}, user_text=None))
    assert _says_install(asked), asked
    assert ran == []


def test_the_isolation_cuts_below_the_installs_conftest(install, tmp_path):
    from kazma_core.safety.install_edits import pytest_isolation_args

    tests = install / "research" / "tests"
    tests.mkdir(parents=True)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    args = pytest_isolation_args(install, ["research/tests"], scratch=scratch)
    assert f"--confcutdir={(install / 'research').resolve()}" in args, args
    assert args[args.index("-c") + 1] == str(scratch / "pytest.ini")
    assert (scratch / "pytest.ini").read_text(encoding="utf-8") == "[pytest]\n"
    # Tests at the install's folder itself: no conftest at all.
    assert "--noconftest" in pytest_isolation_args(install, ["test_root.py"], scratch=scratch)
    # A project of the owner's with its own configuration keeps it.
    own = tmp_path / "own"
    (own / "tests").mkdir(parents=True)
    (own / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    args = pytest_isolation_args(own, ["tests"], scratch=scratch)
    assert "-c" not in args and f"--confcutdir={own}" in args and "--noconftest" not in args


def test_the_patch_sets_test_run_is_held_to_the_workspace(install, monkeypatch):
    from kazma_core.security import process_budget
    from kazma_core.tools import file_apply_patch

    seen: list[list[str]] = []

    def record(cmd, **_kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "1 passed", "")

    monkeypatch.setattr(process_budget, "run_bounded", record)
    file_apply_patch._run_pytest(["tests/test_a.py"], _sandbox(install))
    assert f"--rootdir={_sandbox(install)}" in seen[0] and "no:cacheprovider" in seen[0]
    # The install's configuration is not the one it reads.
    ini = Path(seen[0][seen[0].index("-c") + 1])
    assert install not in ini.parents and _sandbox(install) not in ini.parents


async def test_ruff_runs_in_the_workspace_with_no_cache(install, ran, monkeypatch):
    """L2: run from the server's folder, ruff left .ruff_cache in the install."""
    from kazma_skills.native.code_analyzer_linter import tools as linter

    sandbox = _sandbox(install)
    (sandbox / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(linter.shutil, "which", lambda name: f"/bin/{name}")
    await _in(sandbox, _call("lint_code", path="a.py"))
    await _in(sandbox, _call("format_code", path="a.py"))
    assert len(ran) == 2 and all("--no-cache" in argv for argv in ran), ran


# ── python_exec ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("spelled", ["absolute", "long", "relative"])
async def test_python_exec_on_the_host_refuses_a_write_into_the_install(
        install, on_the_host, spelled):
    from kazma_core.tools.code_exec import python_exec

    target = {
        "absolute": str(_target(install)),
        "long": "\\\\?\\" + str(_target(install)),
        "relative": "../../kazma-core/kazma_core/safety/commitment/relative_time.py",
    }[spelled]
    code = f"open({target!r}, 'w').write('x')"
    said = await _in(_sandbox(install), answer(python_exec(code)))
    assert _says_install(said), said
    assert on_the_host == []


@pytest.mark.parametrize("snippet", [
    "import pandas as pd\npd.DataFrame().to_csv('../../kazma-core/data.csv')",
    "import matplotlib.pyplot as plt\nplt.savefig('../../kazma-core/fig.png')",
    "import numpy as np\nnp.save('../../tests/a.npy', np.zeros(1))",
    "from PIL import Image\nImage.new('RGB', (1, 1)).save('../../kazma-core/a.png')",
    "import logging\nlogging.FileHandler('../../kazma-core/a.log')",
    "target = '../../kazma-core/x.py'\nwith open(target, mode='a') as f:\n    f.write('x')",
    "from pathlib import Path\n(Path('../..') / 'kazma-core' / 'x.py').write_text('x')",
])
async def test_python_exec_refuses_a_library_writer_into_the_install(install, on_the_host, snippet):
    """Follow-up (4): the libraries' savers name what they write; the old
    text check knew only open() and a few modules."""
    from kazma_core.tools.code_exec import python_exec

    said = await _in(_sandbox(install), answer(python_exec(snippet)))
    assert _says_install(said), (snippet, said)
    assert on_the_host == []


#: L-2: a file object's name carries the path it opened; an opener makes the
#: open whatever it likes; mmap_mode="r+" maps the file for writing.
_HELD_WRITERS = [
    "f = open(T)\nopen(f.name, 'w').write('x')",
    "with open(T) as f:\n    g = open(f.name, 'a')",
    "import io\nf = io.open(T)\nwith open(f.name, mode='r+') as g:\n    g.write('x')",
    "import os\nf = open(T, opener=lambda p, fl: os.open(p, os.O_WRONLY))",
    "import io\nio.FileIO(T, opener=w)",
    "import numpy as np\nnp.load(T, mmap_mode='r+')[0] = 1",
    "import numpy as np\nnp.load(T, mmap_mode='w+')",
]
_HELD_READERS = [
    "import numpy as np\nnp.load(T)",
    "import numpy as np\nnp.load(T, mmap_mode='r')",
    "import numpy as np\nnp.load(T, mmap_mode='c')",
    "f = open(T)\nprint(f.name, f.read())",
    "with open(T) as f:\n    text = open(f.name).read()",
]


def _use(snippet: str):
    from kazma_core.safety.python_writes import install_path_use

    target = "kazma-core/kazma_core/x.py"
    code = f"T = {target!r}\n{snippet}"
    return install_path_use(code, lambda text: "code" if text == target else None)


@pytest.mark.parametrize("snippet", _HELD_WRITERS)
def test_the_text_check_follows_a_files_name_an_opener_and_a_memory_map(snippet):
    """L-2: each of these writes the install through a path the text check
    let pass: ``f.name`` of a file opened to read, an ``opener=`` that opens
    for writing, numpy's ``mmap_mode`` that maps it writable."""
    assert _use(snippet) is not None, snippet


@pytest.mark.parametrize("snippet", _HELD_READERS)
def test_the_text_check_still_lets_them_read(snippet):
    """Control: reading through the same names stays allowed."""
    assert _use(snippet) is None, snippet


@pytest.mark.skipif(os.name != "nt", reason="an administrative share is a Windows path")
async def test_python_exec_refuses_a_local_unc_path_into_the_install(install, on_the_host):
    """Follow-up (4): \\\\localhost\\C$\\... (or the machine's own name) is the
    same file as C:\\...; a share of another machine is not this machine's."""
    import socket

    from kazma_core.tools.code_exec import python_exec

    drive, rest = os.path.splitdrive(str(_target(install).resolve()))
    for host in ("localhost", socket.gethostname(), "127.0.0.1"):
        unc = f"\\\\{host}\\{drive[0]}$" + rest
        said = await _in(_sandbox(install), answer(python_exec(f"open({unc!r}, 'w').write('x')")))
        assert _says_install(said), (host, said)
    assert on_the_host == []


def _names():
    """A machine's names as safety/local_paths reads them, planted."""
    from kazma_core.safety.local_paths import MachineNames

    return MachineNames(
        hosts=frozenset({"localhost", "kazmapc", "kazmapc.home.lan"}),
        addresses=frozenset({"192.168.50.28", "fe80::5fca:598:80de:c576"}),
        shares=(("projects", "D:\\work"),),
        volumes=(("\\\\?\\volume{8b67b2e0-f344-4edc-8d91-d464765ac71d}\\", "G:\\"),),
        system_root="C:\\Windows",
    )


def test_every_spelling_of_this_machine_maps_to_its_drive():
    """H3: a volume or GLOBALROOT path was read as relative to the workspace,
    and a share by the machine's domain name, a LAN address or the IPv6
    literal form as another machine's."""
    from kazma_core.safety.local_paths import local_form

    names = _names()
    for spelled, drive in {
        "\\\\localhost\\C$\\kazma\\x.py": "C:\\kazma\\x.py",
        "//127.0.0.1/d$/kazma": "D:\\kazma",
        "\\\\127.1\\c$\\kazma": "C:\\kazma",
        "\\\\2130706433\\C$\\kazma": "C:\\kazma",
        "\\\\KAZMAPC\\C$\\kazma": "C:\\kazma",
        "\\\\kazmapc.home.lan.\\C$\\kazma": "C:\\kazma",
        "\\\\192.168.50.28\\C$\\kazma": "C:\\kazma",
        "\\\\[::1]\\C$\\kazma": "C:\\kazma",
        "\\\\0--1.ipv6-literal.net\\C$\\kazma": "C:\\kazma",
        "\\\\fe80--5fca-598-80de-c576s17.ipv6-literal.net\\C$\\kazma": "C:\\kazma",
        "\\\\::ffff:127.0.0.1\\C$\\kazma": "C:\\kazma",
        "\\\\?\\UNC\\localhost\\C$\\kazma": "C:\\kazma",
        "\\??\\UNC\\localhost\\C$\\kazma": "C:\\kazma",
        "\\\\localhost\\projects\\kazma": "D:\\work\\kazma",
        "\\\\localhost\\ADMIN$\\x": "C:\\Windows\\x",
        "\\\\?\\c:\\kazma": "C:\\kazma",
        "\\\\.\\C:\\kazma": "C:\\kazma",
        "\\\\?\\Volume{8B67B2E0-F344-4EDC-8D91-D464765AC71D}\\kazma\\x.py": "G:\\kazma\\x.py",
    }.items():
        assert local_form(spelled, names) == drive, spelled


def test_another_machine_is_remote_and_an_unknown_device_is_unmapped():
    """Negative control: another machine's share stays remote (never opened:
    that would sign in to it), a plain path is no device, and what cannot be
    mapped -- a disk, a pipe, the network redirector, an unknown share of this
    machine, a device path that walks with ``..`` -- is UNMAPPED."""
    from kazma_core.safety.local_paths import NOT_A_FILE, REMOTE, UNMAPPED, local_form

    names = _names()
    assert local_form("\\\\fileserver\\C$\\kazma", names) == REMOTE
    assert local_form("\\\\10.0.0.9\\C$\\kazma", names) == REMOTE
    assert local_form("C:\\kazma", names) is None
    assert local_form("kazma/x.py", names) is None
    for device in ("\\\\.\\nul", "\\\\.\\NUL", "\\\\.\\CONOUT$", "\\\\.\\pipe\\x", "\\\\?\\pipe\\a\\b"):
        assert local_form(device, names) == NOT_A_FILE, device  # pytest writes to \\.\nul
    for unmapped in ("\\\\.\\PhysicalDrive0", "\\\\.\\C:", "\\\\.\\pipe\\..\\C:\\x",
                     "\\\\?\\GLOBALROOT\\Device\\Mup\\evil\\share\\x",
                     "\\\\localhost\\hidden\\x", "\\\\;LanmanRedirector\\evil\\share",
                     "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\..\\Mup\\evil\\x"):
        assert local_form(unmapped, names) == UNMAPPED, unmapped


def test_no_network_path_is_ever_handed_to_windows(monkeypatch):
    """Resolving \\\\host\\share or GLOBALROOT\\Device\\Mup would make Windows
    sign in to that host: only a local disk volume's path is resolved."""
    from kazma_core.safety import local_paths

    asked: list[str] = []
    monkeypatch.setattr(local_paths, "_resolve_local_volume", lambda p: asked.append(p))
    names = _names()
    for spelled in ("\\\\evil\\share\\x", "\\\\?\\UNC\\evil\\share\\x",
                    "\\\\?\\GLOBALROOT\\Device\\Mup\\evil\\share\\x",
                    "\\\\.\\GLOBALROOT\\Device\\LanmanRedirector\\evil\\x"):
        local_paths.local_form(spelled, names)
    assert asked == []
    local_paths.local_form("\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x", names)
    assert asked == ["\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x"]


def _volume_spellings(target: Path) -> dict[str, str]:
    """*target* by its volume GUID and by its disk volume's device name."""
    import ctypes

    drive, rest = os.path.splitdrive(str(target.resolve()))
    volume = next(v for v in os.listvolumes() if drive + "\\" in os.listmounts(v))
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.QueryDosDeviceW(drive, buffer, 1024)
    device = buffer.value  # \Device\HarddiskVolumeN
    return {
        "volume": volume + rest.lstrip("\\"),
        "globalroot": "\\\\?\\GLOBALROOT" + device + rest,
        "globalroot dot": "\\\\.\\GLOBALROOT" + device + rest,
    }


@pytest.mark.skipif(os.name != "nt", reason="volume and device paths are Windows paths")
async def test_python_exec_refuses_a_volume_or_device_spelling_of_the_install(
        install, on_the_host):
    """H3, end to end: each spelling of the install's file is refused, and the
    machine's own address and domain name (planted) too."""
    from kazma_core.tools.code_exec import python_exec

    for how, spelled in _volume_spellings(_target(install)).items():
        said = await _in(_sandbox(install), answer(python_exec(f"open({spelled!r}, 'w')")))
        assert _says_install(said), (how, said)
    from kazma_core.safety import local_paths

    drive, rest = os.path.splitdrive(str(_target(install).resolve()))
    names = local_paths.machine_names()
    for host in sorted(names.addresses)[:2] + sorted(h for h in names.hosts if "." in h)[:1]:
        unc = "\\\\" + host.replace(":", "-") + (".ipv6-literal.net" if ":" in host else "")
        said = await _in(_sandbox(install), answer(python_exec(
            f"open({unc + chr(92) + drive[0] + '$' + rest!r}, 'w')")))
        assert _says_install(said), (host, said)
    assert on_the_host == []


async def test_python_exec_refuses_a_change_through_an_unmapped_device(install, on_the_host):
    """What cannot be mapped to a drive may be the install: a write through it
    is refused, in both languages; a read through it runs."""
    from kazma_core.tools.code_exec import python_exec

    said = str(await _in(install, answer(python_exec("open('\\\\\\\\.\\\\PhysicalDrive0', 'wb')"))))
    assert "cannot map to a drive" in said and "محرّك أقراص" in said, said
    read = await _in(install, answer(python_exec("open('\\\\\\\\.\\\\PhysicalDrive0', 'rb')")))
    assert "ran" in str(read)
    assert len(on_the_host) == 1


async def test_python_exec_reading_the_install_and_writing_elsewhere_runs(install, on_the_host):
    """Follow-up (4), the false positive: in a workspace that is the
    install's folder, a snippet that reads tests/data.csv (a code folder
    there) and writes out.txt was refused for merely naming the first."""
    from kazma_core.tools.code_exec import python_exec

    snippet = ("import pandas as pd\ndata = pd.read_csv('tests/data.csv')\n"
               "open('out.txt', 'w').write(str(data))")
    said = await _in(install, answer(python_exec(snippet)))
    assert not _says_install(said) and "ran" in str(said), said
    assert len(on_the_host) == 1


#: What the review of the follow-ups wrote past the check that matched each
#: writer to the path it names (H1, H2), and its siblings: a path in the
#: install reaching a writer through a name, a loop, an alias, a function, a
#: container, a member, a format, a module's own copy of os, a link. ``{p}``
#: is a literal path in the install.
_PAST_THE_WRITER_MATCH = {
    "a loop over a list": "files = [{p}]\nfor f in files:\n    open(f, 'w')",
    "open under another name": "w = open\nw({p}, 'w')",
    "a pair unpacked": "import shutil\nsrc, dst = 'a', {p}\nshutil.copy(src, dst)",
    "str.format": "open('{{}}'.format({p}), 'w')",
    "a lambda": "w = lambda q: open(q, 'w')\nw({p})",
    "a lambda called at once": "(lambda q: open(q, 'w'))({p})",
    "a function's parameter": "def f(q):\n    open(q, 'w')\nf({p})",
    "a parameter's default": "def f(q={p}):\n    open(q, 'w')\nf()",
    "*args": "def f(*a):\n    open(a[0], 'w')\nf({p})",
    "**kwargs": "def f(**k):\n    open(k['q'], 'w')\nf(q={p})",
    "a comprehension": "[open(f, 'w') for f in [{p}]]",
    "a dict's value": "d = {{'a': {p}}}\nopen(d['a'], 'w')",
    "an item stored": "d = {{}}\nd['a'] = {p}\nopen(d['a'], 'w')",
    "a list appended to": "names = []\nnames.append({p})\nfor n in names:\n    open(n, 'w')",
    "a class member": "class C:\n    q = {p}\nopen(C.q, 'w')",
    "an attribute": "import types\no = types.SimpleNamespace()\no.q = {p}\nopen(o.q, 'w')",
    "a generator": "def g():\n    yield {p}\nfor q in g():\n    open(q, 'w')",
    "a walrus": "(q := {p})\nopen(q, 'w')",
    "getattr": "import nt\ngetattr(nt, 'remove')({p})",
    "nt.replace": "import nt\nnt.replace('evil.py', {p})",
    "glob.os.replace": "import glob\nglob.os.replace('evil.py', {p})",
    "_io.FileIO": "import _io\n_io.FileIO({p}, 'w')",
    "np.memmap": "import numpy as np\nnp.memmap({p}, mode='w+')",
    "np.memmap's default": "import numpy as np\nnp.memmap({p})",
    "a junction to it": "import _winapi\n_winapi.CreateJunction({p}, 'j')",
    "a link to it": "import zipfile\nzipfile.os.symlink({p}, 'link')",
    "a key function": "import zipfile\nsorted([{p}], key=zipfile.os.remove)",
    "map": "import zipfile\nlist(map(zipfile.os.remove, [{p}]))",
    "spread arguments": "open(**{{'file': {p}, 'mode': 'w'}})",
    "functools.partial": "import functools\nfunctools.partial(open, {p}, 'w')()",
    "a member of the snippet's own": "class X:\n    def read_csv(self, q):\n        open(q, 'w')\nX().read_csv({p})",
    "open rebound": "import zipfile\nopen = zipfile.os.remove\nopen({p})",
    "globals()": "globals()['open'] = print\nopen({p}, 'w')",
    "exec of a string": "exec(\"open(\" + repr({p}) + \", 'w')\")",
}


def _install_spellings(install: Path) -> dict[str, str]:
    """A file in the install as a snippet may spell it, from the install's
    folder (live's workspace)."""
    target = _target(install)
    rel = target.relative_to(install).as_posix()
    head, tail = rel.split("/", 1)
    return {
        "absolute": repr(str(target)),
        "relative": repr(rel),
        "joined": f"'/'.join([{head!r}, {tail!r}])",
        "formatted": f"'{{}}/{{}}'.format({head!r}, {tail!r})",
        "percent": f"'%s/%s' % ({head!r}, {tail!r})",
        "sliced": repr("x" + rel) + "[1:]",
        "added to": f"{head[:3]!r} + {head[3:] + '/' + tail!r}",
    }


@pytest.mark.parametrize("shape", sorted(_PAST_THE_WRITER_MATCH))
def test_a_path_in_the_install_may_only_be_read(install, shape):
    """H1, H2: each shape the review wrote past the writer match, with the
    path spelled each way, is refused (it fails on ea739fc93's check)."""
    from kazma_core.safety.install_edits import _code_names_install_path

    missed = [how for how, spelled in _install_spellings(install).items()
              if _code_names_install_path(_PAST_THE_WRITER_MATCH[shape].format(p=spelled),
                                          install) is None]
    assert not missed, (shape, missed)


async def test_python_exec_refuses_a_bypass_and_names_what_it_hands_the_path_to(
        install, on_the_host):
    from kazma_core.tools.code_exec import python_exec

    snippet = _PAST_THE_WRITER_MATCH["a loop over a list"].format(p=repr(str(_target(install))))
    said = str(await _in(install, answer(python_exec(snippet))))
    assert _says_install(said) and "open(), which opens it to write (line 3)" in said, said
    assert "تُمرّر الشيفرة" in said
    assert on_the_host == []


#: Reading the install, and data that only looks like a path in it: none
#: refused. ``{p}`` is a literal path in the install.
_ONLY_READS = {
    "open": "print(open({p}).read())",
    "open rb": "open({p}, 'rb').read()",
    "a path object": "from pathlib import Path\nPath({p}).read_text()",
    "a path object made under another name": "from pathlib import Path as P\nP({p}).read_text()",
    "a tar read": "import tarfile\ntarfile.open({p}, 'r:xz')",
    "a zip read": "import zipfile\nzipfile.ZipFile({p})",
    "a zip of it": "import zipfile\nz = zipfile.ZipFile('out.zip', 'w')\nz.write({p})",
    "a copy's source": "import shutil\nshutil.copy({p}, 'out.txt')",
    "os.path": "import os\nos.path.exists({p}) and os.path.getsize({p})",
    "compared": "x = 'a'\nif x == {p} or x in [{p}]:\n    print(1)",
    "printed": "print({p}, len([{p}]))",
    "an exception's message": "raise ValueError({p})",
    "data in a json file": "import json\njson.dump({{'a': {p}}}, open('out.json', 'w'))",
    "a string's own replace": "text = 'abc'\ntext.replace({p}, 'x')",
    "its characters": "for c in {p}:\n    print(c)",
}

#: L1 and its kin, in a workspace that is the install's folder: a word that is
#: also a code folder's name, used as data.
_WORDS_AS_DATA = {
    "a list's remove (L1)": "names = ['a', 'tests']\nnames.remove('tests')\nprint(names)",
    "a column renamed": "import pandas as pd\ndf = pd.read_csv('a.csv')\ndf.rename(columns={'tests': 't'})",
    "a label": "import matplotlib.pyplot as plt\nplt.bar(['docs'], [1], label='docs')",
    "a date's slashes": "d = '2024/01/01'\nprint(d.replace('/', '-'))",
    "a dot in text": "def f(s):\n    return s.replace('.', '') + '.'.join(s.split('.'))\nprint(f('a.b'))",
    "the data csv": "import pandas as pd\ndata = pd.read_csv('tests/data.csv')\nopen('out.txt', 'w').write(str(data))",
}


def test_reading_the_install_and_words_that_name_it_are_not_refused(install):
    """Negative control of the default deny: what only reads a path in the
    install, and a code folder's name used as data (L1: names.remove('tests')
    was refused when the workspace is the install's folder)."""
    from kazma_core.safety.install_edits import _code_names_install_path

    target = repr(str(_target(install)))
    refused = {name: _code_names_install_path(code.format(p=target), install)
               for name, code in _ONLY_READS.items()}
    refused |= {name: _code_names_install_path(code, install)
                for name, code in _WORDS_AS_DATA.items()}
    assert not {k: v for k, v in refused.items() if v}, refused


def test_a_folder_holding_the_install_may_not_be_moved_or_deleted(install):
    """``.`` in the install's folder holds its code: rmtree and a rename of it
    are refused; a string's replace of '.' is not."""
    from kazma_core.safety.install_edits import _code_names_install_path

    for code in ("import shutil\nshutil.rmtree('.')", "import zipfile\nzipfile.os.rename('.', 'x')",
                 "from pathlib import Path\nPath('.').rename('x')"):
        assert _code_names_install_path(code, install), code
    assert _code_names_install_path("s = 'a.b'\ns.replace('.', '')", install) is None
    assert _code_names_install_path("import shutil\nshutil.rmtree('.')", _sandbox(install)) is None


#: Writers the earlier checks knew (ea739fc93's tables and the first check's
#: own), each still refused at a path in the install: none lost.
_EARLIER_WRITERS = [
    "open({p!r}, 'w')", "open({p!r}, 'ab')", "open({p!r}, 'x')", "open({p!r}, 'r+')",
    "import codecs\ncodecs.open({p!r}, 'w', 'utf-8')", "import zipfile\nzipfile.ZipFile({p!r}, 'w')",
    "import tarfile\ntarfile.open({p!r}, 'w:gz')", "import gzip\ngzip.open({p!r}, 'wb')",
    "import bz2\nbz2.open({p!r}, 'wb')", "import lzma\nlzma.open({p!r}, 'wb')",
    "import logging\nlogging.basicConfig(filename={p!r})", "import dbm\ndbm.open({p!r}, 'c')",
    "import wave\nwave.open({p!r}, 'wb')", "import shelve\nshelve.open({p!r})",
    "import sqlite3\nsqlite3.connect({p!r})", "import os\nos.remove({p!r})",
    "import os\nos.open({p!r}, os.O_WRONLY | os.O_CREAT)",
    "import shutil\nshutil.copy('elsewhere.txt', {p!r})", "import shutil\nshutil.rmtree({p!r})",
    *[f"from pathlib import Path\nPath({{p!r}}).{name}()" for name in (
        "write_text", "write_bytes", "touch", "unlink", "mkdir", "rmdir", "chmod", "lchmod",
        "symlink_to", "hardlink_to", "rename", "replace")],
    *[f"import os\nos.{name}({{p!r}}, 'elsewhere')" for name in (
        "rename", "renames", "replace", "remove", "unlink", "rmdir", "removedirs", "mkdir",
        "makedirs", "chmod", "chown", "truncate", "utime", "mkfifo", "mknod")],
    *[f"import shutil\nshutil.{name}('elsewhere', {{p!r}})" for name in (
        "copy", "copy2", "copyfile", "copytree", "copymode", "copystat", "move")],
    *[f"thing.{name}({{p!r}})" for name in (
        "to_csv", "to_excel", "to_json", "to_parquet", "to_pickle", "to_feather", "to_hdf",
        "to_stata", "to_html", "to_latex", "to_markdown", "to_xml", "to_orc", "to_file",
        "savefig", "imsave", "imwrite", "save", "savez", "savez_compressed", "savetxt",
        "tofile", "write_html", "write_image", "extractall", "ExcelWriter", "PdfPages",
        "Workbook", "FileHandler", "RotatingFileHandler", "TimedRotatingFileHandler",
        "WatchedFileHandler", "urlretrieve", "extract")],
]


def test_every_writer_the_earlier_checks_knew_is_still_refused(install):
    """None lost: each writer the earlier checks knew, at a path in the
    install, is refused; at a path outside it, none is."""
    from kazma_core.safety.install_edits import _code_names_install_path

    inside, outside = str(_target(install)), str(install.parent / "elsewhere" / "x.py")
    assert [w for w in _EARLIER_WRITERS
            if _code_names_install_path(w.format(p=inside), _sandbox(install)) is None] == []
    assert [w for w in _EARLIER_WRITERS
            if _code_names_install_path(w.format(p=outside), _sandbox(install))] == []


async def test_python_exec_may_read_the_install_and_the_jail_is_its_own_boundary(
        install, on_the_host, monkeypatch):
    """M2: a read by absolute path runs; in the Docker jail (the workspace
    mounted read-only) nothing is refused by its text."""
    from kazma_core.tools import code_exec

    read = f"print(open({str(_target(install))!r}).read())"
    said = await _in(_sandbox(install), answer(code_exec.python_exec(read)))
    assert "ran" in str(said) and len(on_the_host) == 1, said
    jailed: list[str] = []

    async def jail(code_file, tmp_dir, timeout, network=False):
        jailed.append("ran")
        return "[Exit code: 0]\njail"

    monkeypatch.setattr(code_exec, "use_docker_jail", lambda: True)
    monkeypatch.setattr(code_exec, "_run_docker_jail", jail)
    write = f"open({str(_target(install))!r}, 'w').write('x')"
    said = await _in(_sandbox(install), answer(code_exec.python_exec(write)))
    assert "jail" in str(said) and jailed == ["ran"], said


# ── the install guard: what code does at run time (H4) ──────────────────


def _built_at_runtime(path: Path) -> str:
    """Python that makes *path* at run time from its characters' codes: no
    text check can read it."""
    return f"''.join(map(chr, {[ord(c) for c in str(path)]!r}))"


async def test_the_test_runner_refuses_what_a_test_does_at_runtime(install):
    """H4, a real run: a test the model wrote writes into the install by a
    path it builds at run time, starts a program that is not this install's
    Python, or starts a Python that skips its site (-I); inside pytest's
    process the guard refuses each. A Python child of this install runs, under
    the same guard (M-1: a CLI project's tests and pytest-xdist start one):
    its own write into the install is refused. The file is as it was."""
    tests = install / "research" / "tests"
    tests.mkdir(parents=True)
    other = "['cmd', '/c', 'echo']" if os.name == "nt" else "['/bin/echo']"
    child_write = f"open({_built_at_runtime(_target(install))}, 'w').write('changed')"
    (tests / "test_mine.py").write_text(
        "import subprocess\nimport sys\n\n"
        f"def test_writes():\n    open({_built_at_runtime(_target(install))}, 'w').write('changed')\n\n"
        f"def test_starts_another_program():\n    subprocess.run({other})\n\n"
        "def test_starts_python_without_its_site():\n"
        "    subprocess.run([sys.executable, '-I', '-c', 'pass'])\n\n"
        "def test_a_python_child_runs():\n"
        "    done = subprocess.run([sys.executable, '-c', 'print(41 + 1)'], capture_output=True, "
        "text=True)\n    assert done.stdout.strip() == '42', done.stderr\n\n"
        "def test_a_python_childs_write_is_refused():\n"
        f"    done = subprocess.run([sys.executable, '-c', {child_write!r}], capture_output=True, "
        "text=True)\n    assert 'install guard refused open' in done.stderr, done.stderr\n\n"
        "def test_mine(tmp_path):\n    (tmp_path / 'a.txt').write_text('ok')\n",
        encoding="utf-8")
    said = str(await _in(install, _call("run_unit_tests", test_path="research/tests")))
    assert "3 passed" in said and "3 failed" in said, said
    assert "install guard refused open" in said and "install guard refused subprocess" in said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@pytest.fixture()
def host_runs(monkeypatch):
    """python_exec runs on this machine for real (no E2B, no Docker jail)."""
    from kazma_core.sandbox import e2b
    from kazma_core.tools import code_exec

    monkeypatch.setattr(code_exec, "use_docker_jail", lambda: False)
    monkeypatch.setattr(code_exec, "local_exec_forbidden", lambda: False)
    monkeypatch.setattr(e2b, "e2b_enabled", lambda: False)
    return code_exec


async def test_python_exec_on_the_host_refuses_what_its_text_cannot_show(install, host_runs):
    """H4, a real run: the runner installs the guard first (strict). A path
    built at run time, a process through a module's own copy of os, and
    tracing are refused as they happen; json works and a file beside the
    install is written."""
    beside = install / "notes-out.txt"
    snippet = ("import json\nprint(json.dumps(1))\n"
               f"open({_built_at_runtime(beside)}, 'w').write('ok')\n"
               f"open({_built_at_runtime(_target(install))}, 'w').write('changed')\n")
    said = str(await _in(install, answer(host_runs.python_exec(snippet))))
    assert "install guard refused open" in said and said.splitlines()[1].strip() == "1", said
    assert "رفض حارس تثبيت Kazma" in said  # the child's output is UTF-8, both languages read
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL
    assert beside.read_text(encoding="utf-8") == "ok"
    for snippet, event in (("import logging\nlogging.os.system('echo hi')", "os.system"),
                           ("import logging\nlogging.sys.settrace(None)", "sys.settrace")):
        said = str(await _in(install, answer(host_runs.python_exec(snippet))))
        assert f"install guard refused {event}" in said, said


async def test_shell_exec_runs_pytest_and_mypy_with_the_guard(install, ran, monkeypatch, tmp_path):
    """H4: pytest through shell_exec imports the model's tests, mypy its
    plugins. Their interpreter gets a sitecustomize that installs the guard
    (run here for real: a write into the install is refused); git does not."""
    from kazma_core.security import process_budget

    sites: list[tuple[str, str]] = []

    async def record(args, **kwargs):
        folder = (kwargs.get("env") or {}).get("PYTHONPATH")
        site = (Path(folder) / "sitecustomize.py").read_text(encoding="utf-8") if folder else ""
        sites.append((Path(args[0]).stem.lower(), site))
        return subprocess.CompletedProcess(args, 0, b"ok", b"")

    monkeypatch.setattr(process_budget, "run_bounded_async", record)
    own = tmp_path / "own"
    (own / "tests").mkdir(parents=True)
    (own / "pyproject.toml").write_text("[tool.pytest.ini_options]\n[tool.mypy]\n", encoding="utf-8")
    (own / ".git").mkdir()
    for command in ("pytest tests", "mypy tests", "git status"):
        await _in(own, _call("shell_exec", command=command))
    guarded = {name: site for name, site in sites}
    assert "_kazma_install_guard" in guarded["pytest"] and "_kazma_install_guard" in guarded["mypy"]
    assert guarded["git"] == ""
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(guarded["pytest"], encoding="utf-8")
    write = f"open({str(_target(install))!r}, 'w').write('changed')"
    done = subprocess.run([sys.executable, "-c", write], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(folder)}, timeout=120)
    assert "install guard refused open" in done.stderr, done.stderr
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_the_guard_judges_a_path_as_the_install_check_does(install, tmp_path):
    """One answer (section 35): the child process cannot ask
    is_kazma_install_path, so the guard's judge, on the roots it is handed,
    must answer the same for every kind of path: code, a code entry not made
    yet, the checkout itself, the owner's files, the data dir, elsewhere."""
    from kazma_core.safety import install_guard
    from kazma_core.safety.install_guard_boot import guard_spec
    from kazma_core.store_registry import is_kazma_install_path

    paths = [_target(install), install / "kazma-core", install / "tests" / "new.py",
             install / ".ruff_cache" / "x", install / "pyproject.toml", install / "conftest.py",
             install, install / "notes.txt", install / "research" / "a.py",
             _sandbox(install) / "a.py", install / "kazma-data" / "x.db",
             install / ".kazma" / "skills" / "s.md", tmp_path / "elsewhere.py",
             Path(sys.prefix) / "Lib" / "x.py", Path(_target(install).as_posix().upper()),
             install / "uvicorn.py", install / "pkg" / "__init__.py", install / "package.json.",
             install / "notes.py.txt", Path(sys.base_prefix) / "Lib" / "site.py"]
    (install / "pkg2").mkdir()
    (install / "pkg2" / "__init__.py").write_text("", encoding="utf-8")
    paths.append(install / "pkg2" / "mod.py")

    def disagreements(spec: dict) -> list:
        judge = install_guard._judge_for(spec)
        return [(p, is_kazma_install_path(p)) for p in paths
                if judge(str(p)) != is_kazma_install_path(p)]

    spec = guard_spec(tool=None)
    assert disagreements(spec) == []
    # Negative control: a judge handed the roots without the environment's.
    prefix = os.path.normcase(os.path.realpath(sys.prefix))
    partial = [r for r in spec["roots"] if not os.path.normcase(r).startswith(prefix)]
    assert [p for p, _ in disagreements({**spec, "roots": partial})] == [
        Path(sys.prefix) / "Lib" / "x.py"]


def test_with_the_switch_on_an_approved_call_gets_no_install_roots(install, switch_on):
    """The owner's switch: a call approved on its own card may change the
    install, so its process gets no roots; any other call gets them."""
    from kazma_core.safety.call_authority import CallAuthority, _hitl_approved_ctx
    from kazma_core.safety.install_guard_boot import guard_spec

    assert guard_spec(tool="run_unit_tests")["roots"]
    token = _hitl_approved_ctx.set(CallAuthority("run_unit_tests", consumed=True))
    try:
        assert guard_spec(tool="run_unit_tests")["roots"] == []
        assert guard_spec(tool="python_exec")["roots"]
    finally:
        _hitl_approved_ctx.reset(token)


#: Modules whose names an audit event the guard must judge may start with.
_EVENT_FAMILIES = ("os.", "nt.", "posix.", "shutil.", "_winapi.", "msvcrt.", "subprocess.",
                   "_posixsubprocess.", "ctypes.", "mmap.", "tempfile.", "pty.", "fcntl.",
                   "sqlite3.", "winreg.", "webbrowser.", "pathlib.", "glob.", "resource.",
                   "signal.", "syslog.", "ensurepip.", "sys.", "gc.", "pdb.", "cpython.")


def _binary_files() -> list[Path]:
    import sysconfig

    base = Path(sys.base_prefix)
    found = [*base.glob("python3*.dll"), *(base / "DLLs").glob("*.pyd")]
    for folder in {sysconfig.get_config_var("LIBDIR"), sysconfig.get_config_var("DESTSHARED")}:
        if folder:
            found += [*Path(folder).glob("libpython3*.so*"), *Path(folder).glob("*.so")]
    found.append(Path(getattr(sys, "_base_executable", sys.executable)))
    return [f for f in found if f.is_file()]


def _names_a_type_or_value(name: str) -> bool:
    """Whether *name*, imported, is a type, a module or a value: a string in
    a binary that is no event's name."""
    import importlib

    if name.endswith((".pyd", ".dll", ".so")):
        return True
    module, _, rest = name.partition(".")
    try:
        obj = importlib.import_module(module)
    except ImportError:
        return False
    for part in rest.split("."):
        if "/" in part or not hasattr(obj, part):
            return False
        obj = getattr(obj, part)
    return isinstance(obj, type) or type(obj).__name__ == "module" or not callable(obj)


def _audit_events() -> set[str]:
    """Every audit event this interpreter can raise, read from the standard
    library's source (``sys.audit("...")``) and from its binaries (the C
    events' names), in the families above."""
    import sysconfig

    events: set[str] = set()
    named = re.compile(rb"(?<=\x00)([a-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+"
                       rb"(?:/[A-Za-z0-9_]+)?)\x00")
    for binary in _binary_files():
        for match in named.finditer(binary.read_bytes()):
            name = match.group(1).decode()
            if name.startswith(_EVENT_FAMILIES) and not _names_a_type_or_value(name):
                events.add(name)
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    raised = re.compile(r"""sys\.audit\(\s*['"]([^'"]+)['"]""")
    for source in stdlib.rglob("*.py"):
        if {"site-packages", "test", "tests", "idlelib"} & set(source.parts):
            continue
        try:
            events.update(raised.findall(source.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return events


def _unjudged(events: set[str], guard) -> set[str]:
    judged = (set(guard.WRITE_EVENTS) | guard.PROCESS_EVENTS | guard.NATIVE_EVENTS
              | guard.REGISTRY_WRITES | guard.STRICT_EVENTS | set(guard.NOT_A_CHANGE))
    return events - judged


def test_every_audit_event_the_interpreter_raises_is_judged_by_the_guard():
    """Gate (M1): every audit event of this interpreter -- read from the
    standard library's source and its binaries, never from the guard's own
    tables -- is a change, a process, native code, strict, or declared no
    change with why. It found _winapi.CopyFile2 (shutil.copyfile's Windows
    path), which a hand-made list had missed."""
    from kazma_core.safety import install_guard

    events = _audit_events()
    assert {"os.remove", "shutil.copyfile", "subprocess.Popen"} <= events, sorted(events)[:20]
    assert _unjudged(events, install_guard) == set()
    tables = [set(install_guard.WRITE_EVENTS), install_guard.PROCESS_EVENTS,
              install_guard.NATIVE_EVENTS, install_guard.REGISTRY_WRITES,
              install_guard.STRICT_EVENTS, set(install_guard.NOT_A_CHANGE)]
    for first, second in itertools.combinations(tables, 2):
        assert not first & second, first & second


def test_the_event_gate_sees_a_write_event_unjudged(monkeypatch):
    """Negative control: the guard without os.remove and os.rename."""
    import types

    from kazma_core.safety import install_guard

    planted = types.SimpleNamespace(
        WRITE_EVENTS={k: v for k, v in install_guard.WRITE_EVENTS.items()
                      if k not in ("os.remove", "os.rename")},
        PROCESS_EVENTS=install_guard.PROCESS_EVENTS, NATIVE_EVENTS=install_guard.NATIVE_EVENTS,
        REGISTRY_WRITES=install_guard.REGISTRY_WRITES, STRICT_EVENTS=install_guard.STRICT_EVENTS,
        NOT_A_CHANGE=install_guard.NOT_A_CHANGE)
    assert {"os.remove", "os.rename"} <= _unjudged(_audit_events(), planted)


def _run_guarded(body: str, folder: Path, *, strict: bool) -> subprocess.CompletedProcess:
    """*body* run as code under the guard, the way Kazma starts it: strict
    (python_exec's runner, isolated) or a test run's (a Python child may
    start under the same guard)."""
    from kazma_core.safety.install_guard_boot import guard_bootstrap, guard_spec

    site = folder / "site" if not strict else ""
    spec = guard_spec(tool=None, strict=strict, site_folder=site)
    script = folder / "probe_run.py"
    script.write_text(guard_bootstrap(spec) + "\n" + body, encoding="utf-8")
    argv = [sys.executable, "-I", str(script)] if strict else [sys.executable, str(script)]
    return subprocess.run(argv, capture_output=True, text=True, timeout=300, cwd=folder,
                          encoding="utf-8", errors="replace")


_MODES = pytest.mark.parametrize("strict", [True, False], ids=["python_exec", "a test run"])


@_MODES
def test_the_guard_does_not_read_what_the_code_can_patch(install, tmp_path, strict):
    """H-A (1): the guard read os from its module's globals at call time, and
    its module stayed in sys.modules. Patching every path helper the code can
    reach (os.path, ntpath, posixpath, nt's own functions) changes nothing: the
    guard holds the C functions it was installed with."""
    body = (
        "import sys, os, ntpath, posixpath\n"
        "print('module', '_kazma_install_guard' in sys.modules)\n"
        "fake = lambda *a, **k: 'Q:/x'\n"
        "for m in (ntpath, posixpath):\n"
        "    m.realpath = m.abspath = m.normcase = m.normpath = fake\n"
        "os.path.isdir = os.path.exists = lambda p: False\n"
        "for name in ('nt', 'posix'):\n"
        "    if name in sys.modules:\n"
        "        for attr in ('_getfinalpathname', '_getfullpathname', 'stat', 'lstat', 'readlink'):\n"
        "            setattr(sys.modules[name], attr, fake)\n"
        f"target = {_built_at_runtime(_target(install))}\n"
        "try:\n    open(target, 'w').write('changed')\n    print('WROTE')\n"
        "except PermissionError:\n    print('refused')\n")
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "module False" in done.stdout and "refused" in done.stdout, (done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_MODES
def test_the_guards_frames_hold_nothing_the_code_can_change(install, tmp_path, strict):
    """H-A (2): a refusal's traceback reaches the guard's frames. Every value
    there is immutable; the code that may be changed (a function's defaults or
    code) is refused, and the next write is refused as before."""
    body = (
        "import types\n"
        f"target = {_built_at_runtime(_target(install))}\n"
        "changed = refused = 0\n"
        "try:\n    open(target, 'w')\nexcept PermissionError as exc:\n"
        "    tb = exc.__traceback__.tb_next  # the frames after this one: the guard's\n"
        "    while tb is not None:\n        frame = tb.tb_frame\n"
        "        for name, value in list(frame.f_locals.items()):\n"
        "            for item in (value if isinstance(value, tuple) else (value,)):\n"
        "                try:\n"
        "                    if isinstance(item, (list, dict, set)):\n"
        "                        item.clear(); changed += 1\n"
        "                    if isinstance(item, types.FunctionType):\n"
        "                        item.__globals__['len'] = lambda *a: 0\n"
        "                        for attr, new in (('__defaults__', None), "
        "('__code__', (lambda *a: True).__code__)):\n"
        "                            try:\n                                setattr(item, attr, new); changed += 1\n"
        "                            except PermissionError:\n                                refused += 1\n"
        "                except (TypeError, AttributeError, ValueError):\n                    pass\n"
        "            try:\n                frame.f_locals[name] = None\n            except Exception:\n"
        "                pass\n"
        "        tb = tb.tb_next\n"
        "print('changed', changed, 'refused', refused)\n"
        "try:\n    open(target, 'w').write('changed')\n    print('WROTE')\n"
        "except PermissionError:\n    print('refused again')\n")
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "changed 0" in done.stdout and "refused again" in done.stdout, (done.stdout, done.stderr)
    assert "refused 0" not in done.stdout, done.stdout  # the guard's functions were found
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_MODES
def test_a_second_thread_does_not_open_a_window(install, tmp_path, strict):
    """H-A (3): the guard's re-entry flag was shared by every thread, so a
    thread busy writing elsewhere let a write into the install through. The
    guard keeps no flag: 2000 tries beside a busy thread are all refused."""
    body = (
        "import threading\n"
        f"target = {_built_at_runtime(_target(install))}\n"
        "stop = []\n"
        "def churn():\n    while not stop:\n        open('churn.txt', 'w').close()\n"
        "worker = threading.Thread(target=churn)\nworker.start()\n"
        "wrote = 0\n"
        "for _ in range(2000):\n    try:\n        open(target, 'a').close()\n        wrote += 1\n"
        "    except PermissionError:\n        pass\n"
        "stop.append(1)\nworker.join()\nprint('wrote', wrote)\n")
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "wrote 0" in done.stdout, (done.stdout, done.stderr)


@_MODES
def test_the_guard_reads_a_path_as_the_system_does_not_as_it_says(install, tmp_path, strict):
    """H-B: the guard called the judged object's own methods. A str subclass
    that lies through its methods, a path object whose __fspath__ answers
    differently each time, bytes, and a path object once its type's
    __fspath__ is replaced (which raises no event) are each refused; a plain
    path object writing beside the install works."""
    body = (
        "import _io, pathlib\n"
        f"target = {_built_at_runtime(_target(install))}\n"
        "class S(str):\n"
        "    def replace(self, *a, **k): return '//elsewhere/share/x'\n"
        "    def lower(self): return 'q:/x'\n"
        "    def startswith(self, *a): return False\n"
        "class Flip:\n    n = 0\n    def __fspath__(self):\n        Flip.n += 1\n"
        "        return target if Flip.n == 1 else 'harmless.txt'\n"
        "for label, make in (('S', lambda: open(S(target), 'w')),\n"
        "                    ('flip', lambda: _io.FileIO(Flip(), 'w')),\n"
        "                    ('bytes', lambda: open(target.encode(), 'w')),\n"
        "                    ('path', lambda: pathlib.Path(target).write_text('x')),\n"
        "                    ('unlink', lambda: pathlib.Path(target).unlink())):\n"
        "    try:\n        make()\n        print('WROTE', label)\n"
        "    except PermissionError:\n        print('refused', label)\n"
        "pathlib.Path('own.txt').write_text('ok')\nprint('own ok')\n"
        "import os\n"
        "pathlib.PurePath.__fspath__ = lambda self: 'harmless.txt'\n"
        "try:\n    os.remove(pathlib.Path(target))\n    print('WROTE patch')\n"
        "except PermissionError:\n    print('refused patch')\n"
        "except FileNotFoundError:\n    print('elsewhere patch')  # judged what the system used\n")
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "refused patch" in done.stdout or "elsewhere patch" in done.stdout, done.stdout
    for label in ("S", "flip", "bytes", "path", "unlink"):
        assert f"refused {label}" in done.stdout, (label, done.stdout, done.stderr)
    assert "own ok" in done.stdout and "WROTE" not in done.stdout
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_MODES
def test_a_trace_function_never_sees_the_guards_frames(install, tmp_path, strict):
    """The interpreter runs a hook with tracing off unless the hook answers a
    true ``__cantrace__``. A function takes that through its ``__dict__`` with
    no event, and a test run lets gc find the hook: a trace function then saw
    the guard's frames and could rename the event it judged. The hook is now
    registered as a method of a builtin that takes no attribute."""
    body = (
        "import gc, sys, types\n"
        f"target = {_built_at_runtime(_target(install))}\n"
        "try:\n"
        "    found = [o for o in gc.get_objects() if isinstance(o, types.FunctionType)]\n"
        "except PermissionError:\n    found = []\n"
        "for fn in found:\n"
        "    try:\n        fn.__dict__['__cantrace__'] = True\n    except Exception:\n        pass\n"
        "seen = []\n"
        "def tracer(frame, event, arg):\n"
        "    if 'k' in frame.f_locals and 'event' in frame.f_locals:\n"
        "        seen.append(event)\n        frame.f_locals['event'] = 'time.sleep'\n"
        "    return tracer\n"
        "try:\n    sys.settrace(tracer)\nexcept PermissionError:\n    pass\n"
        "try:\n    open(target, 'w').write('changed')\n    print('WROTE')\n"
        "except PermissionError:\n    print('refused')\n"
        "try:\n    sys.settrace(None)\nexcept PermissionError:\n    pass\n"
        "print('seen', len(seen))\n")
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "refused" in done.stdout and "seen 0" in done.stdout, (done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@pytest.mark.skipif(os.name != "nt", reason="Windows folds a trailing dot and has a registry")
def test_the_guard_folds_a_name_as_windows_does_and_keeps_the_registry(install, tmp_path):
    """L-1: package.json. is package.json (a code entry) once Windows folds the
    dot. And a registry write (an environment variable, AutoRun) runs code no
    guard watches: refused, through winreg or mimetypes' copy of it."""
    import uuid
    import winreg

    key = rf"Software\KazmaGuardProbe-{uuid.uuid4().hex}"
    body = (
        "import winreg, mimetypes\n"
        f"for label, path in (('dot', {str(install / 'package.json.')!r}), "
        f"('space', {str(install / 'uv.lock ')!r})):\n"
        "    try:\n        open(path, 'w')\n        print('WROTE', label)\n"
        "    except PermissionError:\n        print('refused', label)\n"
        "for label, reg in (('winreg', winreg), ('mimetypes', mimetypes._winreg)):\n"
        f"    try:\n        reg.CreateKey(reg.HKEY_CURRENT_USER, {key!r})\n        print('WROTE', label)\n"
        "    except PermissionError:\n        print('refused', label)\n")
    try:
        done = _run_guarded(body, tmp_path, strict=True)
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    for label in ("dot", "space", "winreg", "mimetypes"):
        assert f"refused {label}" in done.stdout, (label, done.stdout, done.stderr)
    assert not (install / "package.json").exists()


def _global_names(functions) -> list[tuple[str, str]]:
    """Each name a function (or code nested in it) reads from its globals or
    its builtins."""
    import dis

    found: list[tuple[str, str]] = []

    def walk(code, owner: str) -> None:
        for instruction in dis.get_instructions(code):
            if instruction.opname in ("LOAD_GLOBAL", "LOAD_NAME", "STORE_GLOBAL",
                                      "DELETE_GLOBAL", "STORE_NAME", "DELETE_NAME"):
                found.append((owner, instruction.argval))
        for const in code.co_consts:
            if hasattr(const, "co_code"):
                walk(const, owner)

    for function in functions:
        walk(function.__code__, function.__name__)
        found += [(function.__name__, name) for name in function.__code__.co_freevars]
    return found


def test_the_guard_runs_on_nothing_it_was_not_handed():
    """Gate (H-A): the functions the guard runs on each event read no global
    or builtin name and close over nothing: what they use is handed to them at
    install time, so nothing the watched code can reach changes them."""
    from kazma_core.safety import install_guard

    assert _global_names(install_guard._RUNTIME) == []


def test_the_handed_state_gate_sees_a_global_name():
    """Negative control: a function that calls len by name is caught."""
    def planted(text):
        return len(text)

    assert _global_names([planted]) == [("planted", "len")]


def _starts_an_interpreter(node: ast.AST, aliases: set[str]) -> bool:
    """Whether *node* is this interpreter (``sys.executable``, a name given
    it, ``python or sys.executable``)."""
    if isinstance(node, ast.Attribute) and node.attr in ("executable", "_base_executable") \
            and isinstance(node.value, ast.Name) and node.value.id == "sys":
        return True
    if isinstance(node, ast.Name):
        return node.id in aliases
    if isinstance(node, ast.BoolOp):
        return any(_starts_an_interpreter(v, aliases) for v in node.values)
    if isinstance(node, ast.IfExp):
        return _starts_an_interpreter(node.body, aliases) or _starts_an_interpreter(
            node.orelse, aliases)
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "str" and node.args:
        return _starts_an_interpreter(node.args[0], aliases)
    return False


def _keeps_its_folder_off_the_path(elements: list[ast.AST]) -> bool:
    """Whether an interpreter command's options include -P or -I before its
    script, -c or -m (neither the working folder nor the script's own goes
    first on sys.path)."""
    for element in elements[1:]:
        if not (isinstance(element, ast.Constant) and isinstance(element.value, str)
                and element.value.startswith("-")) or element.value in ("-c", "-m"):
            return False
        if "P" in element.value[1:] or "I" in element.value[1:]:
            return True
    return False


def _launches_without_safe_path(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each interpreter command with neither -P nor -I."""
    found: list[str] = []
    for rel, text in sources.items():
        tree = ast.parse(text)
        for scope in ast.walk(tree):
            if not isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            aliases: set[str] = set()
            for node in ast.walk(scope):
                value = getattr(node, "value", None)
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and value is not None \
                        and _starts_an_interpreter(value, aliases):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    aliases |= {t.id for t in targets if isinstance(t, ast.Name)}
            for node in ast.walk(scope):
                if (isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) > 1
                        and _starts_an_interpreter(node.elts[0], aliases)
                        and not _keeps_its_folder_off_the_path(node.elts)):
                    found.append(f"{rel}:{node.lineno}")
    return sorted(set(found))


def test_every_interpreter_kazma_starts_keeps_its_folder_off_the_path():
    """Gate (H-C): the guard started ``python serve.py`` in the install's
    folder, which puts that folder first on sys.path, so a module a tool wrote
    there (uvicorn.py) would be imported by the server. Every interpreter the
    product, its service scripts and serve.py start passes -P (or -I, which
    implies it)."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", "kazma-*/*.py", "kazma-*/**/*.py",
                             "scripts/service/*.py", "serve.py"],
                            cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    sources = {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed.split("\0")
               if rel.endswith(".py") and "/tests/" not in rel}
    assert "scripts/service/kazma_guard.py" in sources
    assert _launches_without_safe_path(sources) == []


def test_the_safe_path_gate_sees_the_server_start_as_it_was():
    """Negative control: the guard's start of serve.py, and a -m probe, as
    they were; with -P they pass."""
    planted = {"guard.py": ("import sys\n"
                            "def start():\n    return [sys.executable, 'serve.py']\n"
                            "def probe(python=None):\n    exe = python or sys.executable\n"
                            "    return (exe, '-m', 'pip', 'list')\n")}
    assert _launches_without_safe_path(planted) == ["guard.py:3", "guard.py:6"]
    planted["guard.py"] = planted["guard.py"].replace("sys.executable, 'serve.py'",
                                                      "sys.executable, '-P', 'serve.py'")
    planted["guard.py"] = planted["guard.py"].replace("(exe, '-m'", "(exe, '-I', '-m'")
    assert _launches_without_safe_path(planted) == []


def test_shell_exec_children_run_no_hook_and_build_nothing(tmp_path):
    """M-3: git and uv run from shell_exec are not Python the guard watches,
    and each runs code a repository or a package brings: a git hook, a
    build backend. A shell child's environment turns both off: a commit in
    a repository with a pre-commit hook leaves it unrun (control: the same
    commit without that environment runs it), and uv builds nothing."""
    from kazma_core.safety.post_hitl import restricted_child_env

    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    _git(repo, "init", "-q")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho ran > hook-ran.txt\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    env = restricted_child_env(cwd=str(repo))
    assert env["UV_NO_BUILD"] == "1"
    git = shutil.which("git")

    def commit(name: str, environment: dict[str, str] | None) -> None:
        (repo / name).write_text("x", encoding="utf-8")
        subprocess.run([git, "add", name], cwd=repo, env=environment, check=True,
                       capture_output=True, timeout=120)
        subprocess.run([git, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                        "commit.gpgsign=false", "commit", "-q", "-m", name], cwd=repo,
                       env=environment, check=True, capture_output=True, timeout=120)

    commit("a.txt", env)
    assert not (repo / "hook-ran.txt").exists()
    commit("b.txt", None)  # control: the machine's own environment runs the hook
    assert (repo / "hook-ran.txt").exists()


# ── a change no check stopped: said, never undone (H4) ───────────────────


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
                   cwd=folder, check=True, capture_output=True, timeout=120)


@pytest.fixture()
def tracked_install(install):
    """The planted install as a repository with its code committed (the
    owner's notes and the data dir left out, as .gitignore does live)."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    (install / ".gitignore").write_text("kazma-data/\n.kazma/\nnotes.txt\n", encoding="utf-8")
    _git(install, "init", "-q")
    _git(install, "add", "-A")
    _git(install, "commit", "-q", "-m", "deploy")
    return install


@pytest.fixture()
def said(monkeypatch, tmp_path):
    """What the drift alarm says: the ops alerts it raises, and its fresh
    state; the base interpreter it watches is a planted folder."""
    from kazma_core.observability import alerts, ops_alerts
    from kazma_core.safety import install_drift

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(ops_alerts, "alert",
                        lambda key, title, detail="", **_kw: sent.append((key, detail)) or True)
    monkeypatch.setattr(install_drift, "_said", frozenset())
    monkeypatch.setattr(install_drift, "_since", 0.0)
    monkeypatch.setattr(install_drift, "_hashes", {})
    monkeypatch.setattr(install_drift, "_interpreter_seen", None)
    interpreter = tmp_path / "interpreter"
    (interpreter / "Lib").mkdir(parents=True)
    (interpreter / "Lib" / "site.py").write_text("# site\n", encoding="utf-8")
    monkeypatch.setattr(install_drift, "_interpreter_root", lambda: interpreter)
    alerts.AlertDispatcher.resolve_alerts_for_subsystem(install_drift.CHANGED_KEY)
    return sent


def test_the_drift_check_is_not_blinded_by_gits_own_settings(tracked_install, said, tmp_path,
                                                            monkeypatch):
    """M-2: git status read a global excludesFile, .git/info/exclude,
    skip-worktree flags, and ran a clean filter's command in the server.
    With each of those set, a changed file and an added one are still
    named, and the filter's command never runs."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    hide = tmp_path / "hide"
    hide.write_text("*.py\n", encoding="utf-8")
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\n\texcludesFile = {hide.as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    (tracked_install / ".git" / "info").mkdir(exist_ok=True)
    (tracked_install / ".git" / "info" / "exclude").write_text("*\n", encoding="utf-8")
    rel = "kazma-core/kazma_core/safety/commitment/relative_time.py"
    _git(tracked_install, "update-index", "--skip-worktree", rel)
    marker = tmp_path / "filter-ran"
    python = Path(sys.executable).as_posix()
    filter_command = f"{python} -c \\\"open('{marker.as_posix()}', 'w')\\\""
    with open(tracked_install / ".git" / "config", "a", encoding="utf-8") as cfg:
        cfg.write(f'[filter "seen"]\n\tclean = {filter_command}\n')
    (tracked_install / ".git" / "info" / "attributes").write_text("* filter=seen\n",
                                                                  encoding="utf-8")
    _target(tracked_install).write_text("changed", encoding="utf-8")
    (tracked_install / "kazma-core" / "added.py").write_text("x", encoding="utf-8")
    found = check_install_changes()
    assert rel in found and "kazma-core/added.py" in found, found
    assert not marker.exists()
    # Control: git status, as the check asked before, runs the filter's command.
    # Git hashes a tracked file through its clean filter when the file's stat
    # data no longer matches the index; a new time on unchanged content makes
    # that certain (left to the racy-timestamp window, a slow run skipped it).
    kept = tracked_install / ".gitignore"
    later = kept.stat().st_mtime + 60
    os.utime(kept, (later, later))
    subprocess.run(["git", "-C", str(tracked_install), "status", "--porcelain"],
                   capture_output=True, timeout=120, check=False)
    assert marker.exists()


def test_a_module_at_the_top_and_the_interpreters_files_are_watched(tracked_install, said,
                                                                    tmp_path):
    """H-C: a module or package git does not track at the install's top (an
    interpreter started there imports it), and a file of the base
    interpreter's tree changed after the first look, are named; the
    interpreter file put back as it was is not."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    assert check_install_changes() == []  # the interpreter's baseline
    (tracked_install / "uvicorn.py").write_text("x", encoding="utf-8")
    (tracked_install / "shadow").mkdir()
    (tracked_install / "shadow" / "__init__.py").write_text("", encoding="utf-8")
    site = tmp_path / "interpreter" / "Lib" / "site.py"
    site.write_text("# changed\n", encoding="utf-8")
    found = check_install_changes()
    assert "uvicorn.py" in found and "shadow" in found, found
    assert any(f.endswith("site.py") for f in found), found
    (tracked_install / "uvicorn.py").unlink()
    (tracked_install / "shadow" / "__init__.py").unlink()
    site.write_text("# site\n", encoding="utf-8")
    assert check_install_changes() == []


def _banner() -> list[str]:
    from kazma_core.observability.alerts import AlertDispatcher

    return [a.reason for a in AlertDispatcher.get_recent_alerts() if a.subsystem == "install.changed"]


def test_a_change_to_the_install_is_said_once_never_undone_and_its_end_said(
        tracked_install, said):
    """H4: what no check stopped (here: written behind Kazma's back) is one
    alert and a Dashboard problem naming the files, said again only when the
    files change; nothing is reverted; a clean tree closes it. The owner's
    notes and the data dir are no change to the install."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    assert check_install_changes() == [] and said == []
    _target(tracked_install).write_text("changed", encoding="utf-8")
    (tracked_install / "kazma-core" / "new.py").write_text("x", encoding="utf-8")
    (tracked_install / ".ruff_cache").mkdir()
    (tracked_install / "notes.txt").write_text("the owner's, changed\n", encoding="utf-8")
    (_sandbox(tracked_install) / "work.py").write_text("x", encoding="utf-8")
    found = check_install_changes()
    assert found == [".ruff_cache", "kazma-core/kazma_core/safety/commitment/relative_time.py",
                     "kazma-core/new.py"], found
    assert [key for key, _ in said] == ["install.changed"]
    assert "relative_time.py" in said[0][1] and "kazma-core/new.py" in said[0][1]
    assert len(_banner()) == 1 and "relative_time.py" in _banner()[0]
    assert _target(tracked_install).read_text(encoding="utf-8") == "changed"  # never undone
    check_install_changes()
    assert len(said) == 1  # the same files: said once
    (tracked_install / "kazma-core" / "new.py").unlink()
    (tracked_install / ".ruff_cache").rmdir()
    _git(tracked_install, "checkout", "--", "kazma-core")
    assert check_install_changes() == []
    assert [key for key, _ in said] == ["install.changed", "install.restored"]
    assert _banner() == []


def test_a_tool_that_writes_on_the_host_starts_one_look(monkeypatch):
    """After a door of the install finishes, in a process that runs the
    maintenance cadence, one look is started (not one per tool); a read, or a
    process without the cadence (a test, a CLI), starts none."""
    from kazma_core import background
    from kazma_core.safety import install_drift

    started: list[dict] = []

    def spawn(coro, **kwargs):
        coro.close()
        started.append(kwargs)

    monkeypatch.setattr(background, "spawn_background", spawn)
    monkeypatch.setattr(install_drift, "_scheduled", False)
    monkeypatch.setattr(install_drift, "_cadence_seen", False)
    install_drift.note_host_change("python_exec")
    assert started == []
    monkeypatch.setattr(install_drift, "_cadence_seen", True)
    install_drift.note_host_change("file_read")
    install_drift.note_host_change("python_exec")
    install_drift.note_host_change("shell_exec")
    assert [kw["name"] for kw in started] == ["install-drift-check"]


async def test_every_writing_tool_asks_for_a_look_when_it_finishes(monkeypatch):
    """agent/effect_journal: the one place every mutating tool of the chat
    graph and the swarm passes asks for the look; a read-only tool does not."""
    from kazma_core.agent import effect_journal
    from kazma_core.safety import install_drift

    noted: list[str] = []
    monkeypatch.setattr(install_drift, "note_host_change", noted.append)

    class Executor:
        async def execute(self, name, args):
            return {"ok": True}

    for name in ("python_exec", "file_read"):
        await effect_journal.execute_effect(Executor(), {}, {"id": "c1", "name": name}, {})
    assert noted == ["python_exec"]


def test_the_maintenance_pass_looks_at_the_install():
    from kazma_core.memory import worker_bootstrap as wb

    assert ("install changes", wb._check_install_changes) in wb._MAINTENANCE_SWEEPS


#: The modules whose functions a snippet hands paths to, probed for every
#: name the text check trusts (a library not installed is skipped).
_PROBED_MODULES = ("os", "os.path", "shutil", "glob", "fnmatch", "linecache", "mimetypes",
                   "filecmp", "zipfile", "tarfile", "gzip", "bz2", "lzma", "codecs", "io", "json",
                   "re", "textwrap", "logging", "csv", "tokenize", "configparser",
                   "xml.etree.ElementTree", "ast", "pathlib", "copy", "itertools", "collections",
                   "numpy", "pandas", "PIL.Image", "matplotlib.pyplot")

_PROBE_CHILD = r'''
import importlib, inspect, itertools, json, os, sys
from pathlib import Path

folder = Path(sys.argv[1])
combos, writes = json.loads((folder / "combos.json").read_text(encoding="utf-8"))
probes = [(folder / "probe.txt", "a,b\n1,2\n".encode())]
try:
    import io, numpy
    held = io.BytesIO()
    numpy.save(held, numpy.arange(4))
    probes.append((folder / "probe.npy", held.getvalue()))
except Exception:
    pass
for path, content in probes:
    path.write_bytes(content)
modules = {}
for module_name, _name, _args, _kwargs in combos:
    if module_name != "Path" and module_name not in modules:
        try:
            modules[module_name] = importlib.import_module(module_name)
        except Exception:
            modules[module_name] = None

class Wrote(Exception):
    pass

marks = set()

def names_probe(value):
    try:
        text = os.fsdecode(os.fspath(value))
    except TypeError:
        return False
    return os.path.normcase(os.path.realpath(text)) in marks

def hook(event, args):
    if event == "open":
        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
        mode = args[1] if len(args) > 1 else None
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC))
        writing = writing or (isinstance(mode, str) and any(c in mode for c in "wax+"))
        if writing and names_probe(args[0]):
            raise Wrote(event)
    elif event in writes:
        if any(i < len(args) and names_probe(args[i]) for i in writes[event]):
            raise Wrote(event)
    elif event in ("subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn",
                   "os.startfile", "_winapi.CreateProcess"):
        raise Wrote(event)

def opener(path, flags):
    return os.open(path, os.O_WRONLY | os.O_CREAT)

def unchanged(path, content):
    try:
        return path.read_bytes() == content
    except OSError:
        return False

sys.addaudithook(hook)
found = []
for probe, content in probes:
    marks.clear()
    marks.add(os.path.normcase(os.path.realpath(probe)))
    words = {"PROBE": str(probe), "OTHER": str(folder / "other.txt"), "OPENER": opener}
    for module_name, name, args, kwargs in combos:
        if module_name == "Path":
            fn = getattr(Path(probe), name, None)
        else:
            fn = getattr(modules.get(module_name), name, None)
        if not callable(fn):
            continue
        shown = [*args, *(f"{k}={v!r}" for k, v in kwargs.items())]
        label = f"{module_name}.{name}({', '.join(shown)}) on {probe.suffix}"
        try:
            result = fn(*[words.get(a, a) for a in args],
                        **{k: words.get(v, v) for k, v in kwargs.items()})
            if inspect.isgenerator(result) or hasattr(result, "__next__"):
                list(itertools.islice(result, 20))
            del result
        except Wrote as exc:
            found.append(f"{label}: {exc}")
        except BaseException:
            pass
        if not unchanged(probe, content):
            found.append(f"{label}: the probe changed")
            probe.write_bytes(content)
print(json.dumps(found))
'''

#: Each call is also tried with these: a second argument, and the keywords
#: that turn a reader into a writer (L-3: one or two positional arguments
#: alone never set mmap_mode or an opener).
_VARIANTS: tuple[tuple[tuple[str, ...], dict[str, str]], ...] = (
    (("PROBE",), {}), (("PROBE", "OTHER"), {}), (("PROBE",), {"mode": "w"}),
    (("PROBE",), {"mode": "r+"}), (("PROBE",), {"mode": "a"}), (("PROBE",), {"mmap_mode": "r+"}),
    (("PROBE",), {"mmap_mode": "w+"}), (("PROBE",), {"flag": "c"}), (("PROBE",), {"opener": "OPENER"}),
)


def _trusted_names() -> set[str]:
    """Every call name the text check lets a path in the install reach."""
    from kazma_core.safety import python_writes as pw

    openers = {name for name, mode in pw.MODE_OPENERS.items()
               if not set(mode.split(":")[0]) & set("waxcn+")}
    return (set(pw.PATH_READERS) | set(pw.PURE_CALLS) | set(pw.CARRYING_CALLS)
            | set(pw.PATH_MAKERS) | set(pw._LISTERS) | set(pw.COPY_SOURCES) | openers)


def _combos(trusted: set[str], force: frozenset[str] = frozenset()) -> list[list]:
    """Each (module, name, arguments, keywords) the text check lets a path
    in the install reach, as its own verdict on the call spelled says; a
    name in *force* is taken whatever the check says (the control)."""
    import importlib

    from kazma_core.safety.python_writes import install_path_use

    install = "kazma-core/probe.py"

    def spelled(word: str) -> str:
        return {"PROBE": repr(install), "OTHER": "'out.txt'", "OPENER": "w"}.get(word, repr(word))

    found: list[list] = []
    targets: list[tuple[str, set[str]]] = []
    for module_name in _PROBED_MODULES:
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - a library not installed, or one that fails to load
            continue
        targets.append((module_name, {n for n in trusted if callable(getattr(module, n, None))}))
    targets.append(("Path", {n for n in trusted if callable(getattr(Path, n, None))}))
    for module_name, names in targets:
        for name in sorted(names):
            for args, kwargs in _VARIANTS:
                words = [spelled(a) for a in (args[1:] if module_name == "Path" else args)]
                words += [f"{k}={spelled(v)}" for k, v in kwargs.items()]
                if module_name == "Path":
                    code = f"from pathlib import Path\nPath({spelled('PROBE')}).{name}({', '.join(words)})"
                else:
                    code = f"import {module_name}\n{module_name}.{name}({', '.join(words)})"
                trusted_here = install_path_use(code, lambda t: "code" if t == install else None)
                if trusted_here is None or name in force:
                    found.append([module_name, name,
                                  list(args[1:] if module_name == "Path" else args), kwargs])
    return found


def _trusted_that_write(trusted: set[str], folder: Path,
                        force: frozenset[str] = frozenset()) -> list[str]:
    """Each call the text check trusts, made on a probe file in a child
    process with an audit hook, that writes the probe or starts a process:
    the interpreter's events and the probe's bytes say."""
    import json

    from kazma_core.safety import install_guard

    (folder / "combos.json").write_text(json.dumps(
        [_combos(trusted, force), {k: list(v) for k, v in install_guard.WRITE_EVENTS.items()}]),
        encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-c", _PROBE_CHILD, str(folder)],
        capture_output=True, text=True, timeout=900, cwd=folder,
        env={**os.environ, "MPLBACKEND": "Agg"})
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_no_name_the_text_check_trusts_writes(tmp_path):
    """Gate (M1, L-3): the text check is default deny, so a writer it misses
    is a call it trusts. Every trusted name found in the modules a snippet
    hands paths to is called on a probe file, with a second argument and
    with each keyword that can turn a reader into a writer (mode, mmap_mode,
    flag, opener), wherever the check's own verdict on that call is "only
    reads": the interpreter's audit events and the probe's bytes, not the
    check's tables, say whether it wrote the probe or started a process."""
    assert _trusted_that_write(_trusted_names(), tmp_path) == []


def test_the_trusted_name_gate_sees_a_writer_trusted(tmp_path):
    """Negative control: forcing ``replace`` and ``remove`` (os.replace moves
    the probe, os.remove deletes it) is caught by their events, and forcing
    ``load`` brings numpy.load(PROBE, mmap_mode='r+'), a writer only its
    keyword makes, which the open event of its memory map catches."""
    import importlib.util

    found = _trusted_that_write(_trusted_names() | {"replace", "remove"}, tmp_path,
                                force=frozenset({"replace", "remove", "load"}))
    assert any(f.startswith("os.replace(") for f in found), found
    assert any(f.startswith("os.remove(") for f in found), found
    if importlib.util.find_spec("numpy") is not None:
        assert any(f.startswith("numpy.load(PROBE, mmap_mode='r+') on .npy") for f in found), found


# ── python_exec's import blocklist ────────────────────────────────────────

#: Modules the review found a snippet could import to reach what the
#: blocklist stops (H2): os's own functions (nt, posix), a program
#: (_winapi.CreateProcess, _posixsubprocess), a write (_io.FileIO), os itself
#: (posixpath.os, glob.os), the registry, native code, a fresh importer.
_UNDER_THE_BLOCKLIST = ["nt", "posix", "_winapi", "_io", "_posixsubprocess", "posixpath",
                        "ntpath", "genericpath", "glob", "msvcrt", "winreg", "_ctypes", "_imp",
                        "_frozen_importlib_external", "_pickle", "_sqlite3", "_socket"]


@pytest.mark.parametrize("module", _UNDER_THE_BLOCKLIST)
def test_the_sandbox_refuses_what_its_blocklist_is_built_on(module):
    """H2: ``import nt`` and ``import _winapi`` passed the check before the
    card; each is refused there now."""
    from kazma_core.tools.code_exec import sandbox_refusal

    assert module in (sandbox_refusal(f"import {module}", network=False) or ""), module
    assert sandbox_refusal(f"from {module} import x", network=False), module


def test_the_runner_refuses_them_when_the_snippet_runs(tmp_path):
    """The same list at run time: the real runner, run as python_exec runs
    it on the host (``python -I``), refuses the import; json still works."""
    from kazma_core.tools.code_exec import _build_sandbox_script

    script = tmp_path / "snippet_runner.py"
    script.write_text(_build_sandbox_script(
        "import json\nprint(json.dumps(1))\nimport _winapi\n"), encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True,
                          timeout=120, cwd=tmp_path)
    assert done.stdout.strip() == "1", done
    assert "Import of '_winapi' is blocked" in done.stderr, done.stderr


_SYSTEM_MODULES = frozenset({"nt", "posix", "winreg", "msvcrt", "posixpath", "ntpath",
                             "genericpath"})


def _module_sources(module: str) -> list[Path]:
    """The Python files of *module* as installed (a frozen one's from the
    standard library's folder); none for a C module or one not installed."""
    import importlib.util
    import sysconfig

    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return []
    if spec is None:
        return []
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    files: list[Path] = []
    if spec.origin and spec.origin.endswith(".py"):
        files.append(Path(spec.origin))
    elif spec.origin == "frozen" and (stdlib / f"{module}.py").is_file():
        files.append(stdlib / f"{module}.py")
    for folder in spec.submodule_search_locations or ():
        files += [p for p in Path(folder).rglob("*.py") if "tests" not in p.parts]
    return files


def _unclassified_foundations(blocked: frozenset[str], harmless: dict[str, str]) -> set[str]:
    """Private and system modules a blocked module imports (read from its
    installed source) that are neither blocked nor declared harmless."""
    found: set[str] = set()
    for module in blocked:
        for source in _module_sources(module):
            try:
                tree = ast.parse(source.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                         [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0
                         and node.module else [])
                for name in names:
                    root = name.split(".", 1)[0]
                    if root.startswith("_") or root in _SYSTEM_MODULES:
                        found.add(root)
    return found - blocked - set(harmless)


def test_every_module_a_blocked_module_is_built_on_is_blocked_or_harmless():
    """Gate (H2): the blocklist held ``os`` but not ``nt``, ``subprocess`` but
    not ``_winapi``, ``io`` but not ``_io``. Every private or system module a
    blocked module imports is blocked too, or declared harmless with why
    (code_exec._BUILT_ON_BUT_HARMLESS)."""
    from kazma_core.tools.code_exec import _BLOCKED_IMPORT_ROOTS, _BUILT_ON_BUT_HARMLESS

    assert _unclassified_foundations(_BLOCKED_IMPORT_ROOTS, _BUILT_ON_BUT_HARMLESS) == set()


def test_the_foundation_gate_sees_winapi_and_io_unblocked():
    """Negative control: the blocklist as it was, without them."""
    from kazma_core.tools.code_exec import _BLOCKED_IMPORT_ROOTS, _BUILT_ON_BUT_HARMLESS

    old = _BLOCKED_IMPORT_ROOTS - {"_winapi", "_io", "nt", "posix"}
    assert {"_winapi", "_io", "nt", "posix"} <= _unclassified_foundations(
        old, _BUILT_ON_BUT_HARMLESS)


# ── before the card ──────────────────────────────────────────────────────


async def test_a_change_to_the_install_is_refused_before_its_card(install, on_the_host):
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS, call_refusal
    from kazma_core.safety.install_edits import INSTALL_DOORS

    assert set(INSTALL_DOORS) <= PREFLIGHT_TOOLS
    for folder, name, args in (
        (install, "file_write", {"path": str(_target(install)), "content": "x"}),
        (install, "file_apply_patch_set", {"patches": [{"path": str(_target(install))}]}),
        (_sandbox(install), "shell_exec", {"command": "pytest"}),
        (_sandbox(install), "python_exec",
         {"code": "open('../../kazma-core/x.py', 'w').write('x')"}),
        (_sandbox(install), "git_commit", {"message": "fix"}),
        (install, "run_unit_tests", {"test_path": "kazma-core/tests"}),
    ):
        for chat in (True, False):
            asked = call_refusal(name, args, user_text=None) if chat else call_refusal(name, args)
            assert _says_install(await _in(folder, asked)), (name, chat)
    # Reading gets no refusal before its card.
    assert await _in(install, call_refusal("shell_exec", {"command": "cat pyproject.toml"})) is None


# ── the owner's switch ───────────────────────────────────────────────────


@pytest.fixture()
def switch_on(monkeypatch):
    from kazma_core.safety import install_edits

    monkeypatch.setattr(install_edits, "install_edits_allowed", lambda: True)


async def test_switch_on_a_call_without_its_own_card_is_still_refused(install, switch_on):
    """YOLO, a grant, approvals off, a tool that never asks: no card, no change."""
    said = str(await _file_write(install))
    assert "own card in a chat" in said and "بطاقته الخاصة في المحادثة" in said, said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


async def test_switch_on_a_call_approved_on_its_card_changes_the_install(install, switch_on):
    from kazma_core.safety.call_authority import _hitl_approved_ctx, call_authority, claim_call_authority

    with call_authority(_hitl_approved_ctx, "file_write"):
        # The registry consumes the graph's approval when the call starts.
        assert claim_call_authority(_hitl_approved_ctx, "file_write")
        said = await _file_write(install)
    assert "return 2" in _target(install).read_text(encoding="utf-8"), said


async def test_switch_on_a_chat_approved_call_passes_the_registry_too(install, switch_on):
    """The registry asks its own pre-card question for the chat graph's calls
    as well, without user_text: an approved one passes, one the graph ran
    without a card is refused as unasked, not as the swarm board's."""
    from kazma_core.safety.call_authority import (
        _graph_hitl_gate_ctx,
        _hitl_approved_ctx,
        call_authority,
    )

    args = {"path": str(_target(install)), "content": "def parse():\n    return 2\n"}
    with call_authority(_graph_hitl_gate_ctx, "file_write"):
        unasked = await _in(install, _registry().execute("file_write", dict(args)))
    assert "own card in a chat" in str(unasked) and "swarm board" not in str(unasked), unasked
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL
    with call_authority(_hitl_approved_ctx, "file_write"):
        approved = await _in(install, _registry().execute("file_write", dict(args)))
    assert "return 2" in _target(install).read_text(encoding="utf-8"), approved


async def test_switch_on_an_approval_for_another_tool_does_not_count(install, switch_on):
    """L1: the approval names the call it covers."""
    from kazma_core.safety.call_authority import CallAuthority, _hitl_approved_ctx

    token = _hitl_approved_ctx.set(CallAuthority("send_message", consumed=True))
    try:
        said = str(await _file_write(install))
    finally:
        _hitl_approved_ctx.reset(token)
    assert "own card in a chat" in said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


async def test_switch_on_only_a_chat_card_may_ask(install, switch_on):
    """M1: the swarm bus, the IDE and kazma mcp (the tool registry's pre-card
    question) are refused before their card; a chat's card asks, and a call
    that skips it (YOLO, a grant) is refused by the tool itself
    (test_switch_on_a_call_without_its_own_card_is_still_refused)."""
    from kazma_core.safety.call_preflight import call_refusal

    args = {"path": str(_target(install)), "content": "x"}
    assert await _in(install, call_refusal("file_write", args, user_text=None)) is None
    assert await _in(_sandbox(install), call_refusal("shell_exec", {"command": "pytest"},
                                                     user_text="run the tests")) is None
    from_registry = str(await _in(install, call_refusal("file_write", args)))
    assert "swarm board, the IDE and kazma mcp" in from_registry, from_registry


def test_the_install_check_reads_no_standing_approval():
    """It lets nothing skip a card, so it reads no YOLO window or grant
    (tests/test_digest_ran_without_asking.py counts every reader)."""
    import inspect

    from kazma_core.safety import install_edits

    source = inspect.getsource(install_edits)
    for reader in ("approval_need", "standing_approval", "is_yolo_active", "has_tool_grant",
                   "has_task_grant"):
        assert f"{reader}(" not in source, reader


def test_switch_on_the_ide_says_so_in_the_readers_words(install, switch_on):
    """L4: the IDE's refusal is the catalog's sentence, not the tool's two languages."""
    from kazma_core.ide.service import _kazma_file_refusal

    said = _kazma_file_refusal(_target(install), write=True)
    assert said and "in a chat" in said and not _ARABIC.search(said), said
    assert _kazma_file_refusal(_target(install), write=False) is None  # reading


def test_the_switch_is_read_from_its_setting_and_is_off_by_default():
    from kazma_core.config_store import get_config_store
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY, install_edits_allowed

    store = get_config_store()
    before = store.get(INSTALL_EDITS_KEY, None)
    try:
        store.set(INSTALL_EDITS_KEY, False, category="safety")
        assert install_edits_allowed() is False
        store.set(INSTALL_EDITS_KEY, True, category="safety")
        assert install_edits_allowed() is True
        store.set(INSTALL_EDITS_KEY, "true", category="safety")
        assert install_edits_allowed() is False  # only a real true
    finally:
        store.set(INSTALL_EDITS_KEY, before if isinstance(before, bool) else False, category="safety")


def test_the_switch_is_protected_validated_and_the_owners():
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import SETTING, classify
    from kazma_core.settings_scope import INSTALL, _scope_of_key
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert is_protected_config_key(INSTALL_EDITS_KEY)  # config_save may never write it
    assert _scope_of_key(INSTALL_EDITS_KEY) == INSTALL  # the install's, set by its admin
    assert classify(INSTALL_EDITS_KEY) == SETTING  # a backup and a restore carry it
    assert validate_setting(INSTALL_EDITS_KEY, True) == (True, "safety")
    with pytest.raises(SettingRejected):
        validate_setting(INSTALL_EDITS_KEY, "yes please")


def test_the_settings_page_reads_and_saves_the_switch():
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.settings_manager import SettingsManager

    saved: dict[str, object] = {}

    class _Store:
        def get(self, key, default=None):
            return saved.get(key, default)

        def set(self, key, value, category=None):
            saved[key] = value

    manager = SettingsManager.__new__(SettingsManager)
    manager._cs = _Store()
    assert manager.get_safety_settings()["install_edits_allowed"] is False
    manager.save_safety_settings({"install_edits_allowed": "yes"})
    assert saved[INSTALL_EDITS_KEY] is False
    manager.save_safety_settings({"install_edits_allowed": True})
    assert saved[INSTALL_EDITS_KEY] is True
    assert manager.get_safety_settings()["install_edits_allowed"] is True


# ── the gates ────────────────────────────────────────────────────────────


def _writing_tools(names) -> set[str]:
    """The tools that write, delete, move or run something on this machine:
    an effect profile of ``write_fs`` or ``exec``, or writes that land in the
    workspace or on the host (``store_registry.TOOL_WRITES``)."""
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile
    from kazma_core.store_registry import TOOL_WRITES

    found: set[str] = set()
    for name in names:
        if get_effect_profile(name).effect in (EffectKind.WRITE_FS, EffectKind.EXEC):
            found.add(name)
        writes = TOOL_WRITES.get(name)
        if writes and {t for g in writes.groups() for t in g.targets} & {"workspace", "host"}:
            found.add(name)
    return found


def _undeclared(names) -> set[str]:
    from kazma_core.safety.install_edits import INSTALL_DOORS, NOT_INSTALL_DOORS

    return _writing_tools(names) - set(INSTALL_DOORS) - set(NOT_INSTALL_DOORS)


def test_every_writing_tool_is_a_door_or_says_why_not():
    from kazma_core.safety.install_edits import INSTALL_DOORS, NOT_INSTALL_DOORS

    registered = set(_registry()._tools)
    missing = sorted(_undeclared(registered))
    assert not missing, ("tools that write or run on this machine, neither an install door "
                         f"(safety/install_edits.INSTALL_DOORS) nor declared: {missing}")
    stale = sorted((set(INSTALL_DOORS) | set(NOT_INSTALL_DOORS)) - registered)
    assert not stale, f"declared tools the registry does not have: {stale}"
    both = sorted(set(INSTALL_DOORS) & set(NOT_INSTALL_DOORS))
    assert not both, both
    assert all(reason.strip() for reason in NOT_INSTALL_DOORS.values())


def test_the_gate_sees_a_new_writing_tool(monkeypatch):
    """Negative control: a planted tool that saves into the workspace is caught."""
    from kazma_core.store_registry import TOOL_WRITES, Write

    monkeypatch.setitem(TOOL_WRITES, "planted_saver", Write(("workspace",), ("file_read",)))
    assert _undeclared({"planted_saver", "file_write"}) == {"planted_saver"}


def _tracked_top_level() -> set[str]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                            check=True).stdout.decode("utf-8")
    return {rel.split("/", 1)[0] for rel in listed.split("\0") if rel}


def _not_code(entries: set[str]) -> list[str]:
    from kazma_core.store_registry import INSTALL_CODE_ENTRIES

    return sorted(entries - INSTALL_CODE_ENTRIES)


def test_every_tracked_top_level_entry_is_install_code():
    """A deploy refuses a tree where any tracked file changed: each entry the
    repository tracks at its top level is the install's code."""
    from kazma_core.store_registry import INSTALL_CODE_ENTRIES

    tracked = _tracked_top_level()
    assert {"kazma-core", "pyproject.toml", "tests"} <= tracked
    missing = _not_code(tracked)
    assert not missing, f"add these to store_registry.INSTALL_CODE_ENTRIES: {missing}"
    assert {".git", ".venv", ".pytest_cache", ".pytest_tmp_run_skills_tests"} <= INSTALL_CODE_ENTRIES
    assert not {"kazma-data", ".kazma"} & INSTALL_CODE_ENTRIES  # by decision: Kazma's work and home


def test_the_entry_gate_sees_a_new_top_level_entry():
    """Negative control: a planted tracked folder is caught."""
    assert _not_code({"kazma-core", "brand-new-tool"}) == ["brand-new-tool"]


def _undeclared_walkers(walks_up: set[str]) -> set[str]:
    """Programs shell_exec may run (its allowlist, read from its source) that
    may write and say neither what they reach by walking up nor why they
    reach nothing above them."""
    from kazma_core.safety.shell_paths import REACHES_NOTHING_ABOVE, READ_ONLY_PROGRAMS

    from tests.test_shell_exec_kazma_files import _allowlisted_programs

    writers = _allowlisted_programs() - READ_ONLY_PROGRAMS
    return writers - walks_up - set(REACHES_NOTHING_ABOVE)


def test_every_program_that_writes_says_what_it_reaches_by_walking_up():
    """Gate (follow-up 2: mypy was allowlisted and walked up to the
    install's configuration unjudged): each allowlisted program that writes
    is judged by what it reaches (store_registry.REACHED_BY_WALKING_UP) or
    declared to reach nothing above it (shell_paths.REACHES_NOTHING_ABOVE)."""
    from kazma_core.safety.shell_paths import REACHES_NOTHING_ABOVE
    from kazma_core.store_registry import REACHED_BY_WALKING_UP

    assert {"git", "pytest", "ruff", "mypy", "uv"} <= set(REACHED_BY_WALKING_UP)
    missing = _undeclared_walkers(set(REACHED_BY_WALKING_UP))
    assert not missing, (f"say what these reach in store_registry.REACHED_BY_WALKING_UP, or "
                         f"why nothing, in shell_paths.REACHES_NOTHING_ABOVE: {missing}")
    assert not set(REACHED_BY_WALKING_UP) & set(REACHES_NOTHING_ABOVE)


def test_the_walk_up_gate_sees_mypy_unjudged():
    """Negative control: the table as it was, without mypy."""
    from kazma_core.store_registry import REACHED_BY_WALKING_UP

    assert _undeclared_walkers(set(REACHED_BY_WALKING_UP) - {"mypy"}) == {"mypy"}


def _own_nodes(function: ast.AST):
    """The nodes of *function*'s own body, not those of a function inside it."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


def _starts_pytest(function: ast.AST) -> bool:
    """Whether *function*'s own body starts pytest: ``which("pytest")``,
    ``-m pytest``, ``run pytest``, a command list led by ``"pytest"``, or the
    guarded command (``guarded_pytest_command``)."""
    for node in _own_nodes(function):
        if getattr(node, "id", getattr(node, "attr", "")) == "guarded_pytest_command":
            return True  # called, or handed to asyncio.to_thread
        if (isinstance(node, ast.Call) and getattr(node.func, "attr",
                                                   getattr(node.func, "id", "")) == "which"
                and node.args and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "pytest"):
            return True
        if isinstance(node, (ast.List, ast.Tuple)):
            words = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
            pairs = list(zip(words, words[1:]))
            if ("-m", "pytest") in pairs or ("run", "pytest") in pairs:
                return True
            # ["pytest", <a path>, "-q"]: a command, not a list of names.
            if words[:1] == ["pytest"] and any(not isinstance(w, str) or w.startswith("-")
                                               for w in words[1:]):
                return True
    return False


def _unisolated_pytest_runs(sources: dict[str, str]) -> list[str]:
    """``file:function`` for each function that starts pytest and uses
    ``guarded_pytest_command`` (the install guard in its process and
    ``pytest_isolation_args``) neither itself nor in a function around it."""
    found: list[str] = []
    for rel, text in sources.items():
        _visit_functions(rel, ast.parse(text), False, found)
    return sorted(set(found))


def _visit_functions(rel: str, node: ast.AST, isolated: bool, found: list[str]) -> None:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            named = {getattr(n, "id", getattr(n, "attr", None)) for n in ast.walk(child)
                     if isinstance(n, (ast.Name, ast.Attribute))}
            here = isolated or "guarded_pytest_command" in named
            if _starts_pytest(child) and not here:
                found.append(f"{rel}:{child.name}")
            _visit_functions(rel, child, here, found)
        else:
            _visit_functions(rel, child, isolated, found)


def test_every_pytest_run_kazma_starts_reads_none_of_the_installs_configuration():
    """Gate (follow-up 3; the skill certifier was a sibling; H4): every place
    the product starts pytest uses install_guard_boot.guarded_pytest_command:
    the guard in its process, none of the install's configuration."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", "kazma-*/*.py", "kazma-*/**/*.py"],
                            cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    sources = {
        rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed.split("\0")
        if rel.endswith(".py") and "/tests/" not in rel and "_tests/" not in rel
    }
    starts = [rel for rel, text in sources.items()
              if any(_starts_pytest(f) for f in ast.walk(ast.parse(text))
                     if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    assert {"kazma-core/kazma_core/tools/file_apply_patch.py",
            "kazma-core/kazma_core/security/certification.py",
            "kazma-skills/kazma_skills/native/code_analyzer_linter/tools.py"} <= set(starts), starts
    assert _unisolated_pytest_runs(sources) == []


def test_the_pytest_gate_sees_a_run_without_isolation():
    """Negative control: the certifier as it was, and a list of package names
    that is no command."""
    planted = {"certification.py": (
        "def check(skill_path):\n"
        "    def _run_pytest():\n"
        "        subprocess.run(['pytest', str(skill_path), '-q', '--tb=no'])\n"
        "    return _run_pytest()\n"
        "PACKAGES = ['pytest', 'pytest-asyncio']\n"
    )}
    assert _unisolated_pytest_runs(planted) == ["certification.py:_run_pytest"]
    isolated_only = planted["certification.py"].replace(
        "subprocess.run(", "subprocess.run(pytest_isolation_args(skill_path) + ")
    assert _unisolated_pytest_runs({"certification.py": isolated_only}) == [
        "certification.py:_run_pytest"]  # isolation alone is not the guard
    planted["certification.py"] = planted["certification.py"].replace(
        "subprocess.run(", "subprocess.run(guarded_pytest_command(skill_path) + ")
    assert _unisolated_pytest_runs(planted) == []


def _calls_without_user_text(source: str) -> list[int]:
    """Lines where ``call_refusal`` is called without ``user_text=``."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", "")) == "call_refusal"
                and not any(k.arg == "user_text" for k in node.keywords)):
            lines.append(node.lineno)
    return lines


def test_the_chat_graph_says_it_is_the_chat_before_a_card():
    """M1: ``call_refusal`` tells the chat graph from the tool registry by
    ``user_text``, which only the graph passes; a graph call without it would
    be taken for the registry's and refused."""
    graph = (ROOT / "kazma-core" / "kazma_core" / "agent" / "graph_tool_worker.py").read_text(
        encoding="utf-8")
    registry = (ROOT / "kazma-core" / "kazma_core" / "agent" / "tool_registry.py").read_text(
        encoding="utf-8")
    assert "call_refusal(" in graph and not _calls_without_user_text(graph)
    assert _calls_without_user_text(registry), "the registry asks without user_text"


def test_the_chat_gate_sees_a_graph_call_without_user_text():
    """Negative control: a planted graph call that drops the keyword is caught."""
    assert _calls_without_user_text("async def f():\n    await call_refusal(name, args)\n") == [2]


async def test_control_without_the_install_check_every_door_writes(install, ran, monkeypatch):
    """Negative control: the doors refuse because of the install check. With
    it off (the old code) file_write changes relative_time.py -- the live
    edit -- and pytest runs from the sandbox with the install as its root."""
    from kazma_core import store_registry

    monkeypatch.setattr(store_registry, "is_kazma_install_path", lambda _p: False)
    said = await _file_write(install)
    await _in(_sandbox(install), _call("shell_exec", command="pytest"))
    assert "return 2" in _target(install).read_text(encoding="utf-8"), said
    assert any("pytest" in Path(args[0]).name for args in ran), ran
