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
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types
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
    return "Kazma's own install" in text and "تثبيت كاظمه" in text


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
                   _sandbox(install) / "notes.md", install / ".kazma" / "skills" / "mine",
                   _sandbox(install) / "a.py", install / ".kazma" / "skills" / "s" / "run.py",
                   install / "my notes" / "a.py"):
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


#: Modules in a new folder at the install's top, with no ``__init__.py``:
#: Python imports such a folder as a namespace package (PEP 420), so ``from
#: neo4j import GraphDatabase`` in the server runs ``neo4j/GraphDatabase.py``
#: when the optional package is not installed (2026-12).
NAMESPACE_MODULES = ("neo4j/GraphDatabase.py", "opentelemetry/trace.py", "temporalio/client.py",
                     "research/deep/x.py", "newpkg/cache.pyc", "__pycache__/notes.txt")


@pytest.mark.parametrize("planted", NAMESPACE_MODULES)
def test_a_module_in_any_folder_at_the_top_is_install_code(install, planted):
    from kazma_core.store_registry import is_kazma_install_path

    assert is_kazma_install_path(install / planted), planted


def test_python_started_at_the_top_imports_what_the_check_calls_code(install):
    """The rule is Python's: a folder with no ``__init__.py`` that an import
    names runs the module planted in it, from the install's top."""
    from kazma_core.store_registry import is_kazma_install_path

    module = install / "kazma_absent_package_q9" / "planted.py"
    module.parent.mkdir()
    module.write_text("print('PLANTED RAN')\n", encoding="utf-8")
    assert is_kazma_install_path(module)
    done = subprocess.run([sys.executable, "-c", "from kazma_absent_package_q9 import planted"],
                          cwd=install, capture_output=True, text=True, timeout=120)
    assert "PLANTED RAN" in done.stdout, (done.stdout, done.stderr)


@pytest.mark.parametrize("planted", ["neo4j/GraphDatabase.py", "opentelemetry/trace.py"])
async def test_file_write_refuses_a_module_in_a_new_folder_at_the_top(install, planted):
    """Live's layout (the workspace is the install's folder): the module is
    refused before it is written, in both languages; the workspace inside
    the data dir takes a module as before (the control)."""
    from kazma_core.tools.file_write import file_write

    said = str(await _in(install, answer(file_write(planted, "print('planted')\n"))))
    assert _says_install(said), said
    assert not (install / planted).exists()
    wrote = await _in(_sandbox(install), answer(file_write("work.py", "print(1)\n")))
    assert (_sandbox(install) / "work.py").is_file(), wrote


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


def test_what_a_program_reaches_by_walking_up(install, monkeypatch):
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
    # The real checkout may enclose TMP. Hide only that outer configuration
    # for this case, leaving the planted install and every child visible.
    is_file = Path.is_file
    outer = ROOT / "pyproject.toml"
    monkeypatch.setattr(Path, "is_file", lambda path: path != outer and is_file(path))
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


async def _file_restore(install):
    """A checkpoint that holds an install file (taken before the rule, or
    planted): no restore plans it."""
    from kazma_core.ide.file_checkpoints import get_file_checkpoint_store

    async def restore():
        store = get_file_checkpoint_store()
        with store._connect() as conn:
            conn.execute(
                "INSERT INTO file_checkpoints (id, thread_id, workspace_root, created_at, reason, files_json) "
                "VALUES ('planted', '', ?, 0, '', ?)",
                (str(install), json.dumps([{"path": str(_target(install)), "missing": False,
                                            "content": "x = 1\n", "sha256": ""}])))
        return await _call("file_restore", checkpoint_id="planted", path=str(_target(install)))

    return await _in(install, restore())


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
    "file_restore": _file_restore,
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
    from kazma_core import host_programs
    from kazma_core.safety.call_preflight import call_refusal
    from kazma_core.store_registry import install_reached_from, is_kazma_install_path

    monkeypatch.setattr(host_programs, "find", lambda name, *_a, **_k: f"/bin/{name}")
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
    from kazma_core import host_programs

    monkeypatch.setattr(host_programs, "find", lambda name, *_a, **_k: f"/bin/{name}")
    web = install / "web"
    web.mkdir()
    (web / "package.json").write_text("{}\n", encoding="utf-8")
    for folder in (web, _sandbox(install)):
        said = await _in(folder, _call("install_npm_packages", packages=["lodash"]))
        assert not _says_install(said), (folder, said)
    assert len(ran) == 2, ran


async def test_npm_never_runs_a_packages_own_scripts(install, ran, monkeypatch):
    """``npm install`` ran each package's install scripts (a ``file:./x``
    package's postinstall is node running code the model wrote, which no check
    reads). Every install passes --ignore-scripts before the packages, and a
    call may not name an option that turns them back on."""
    from kazma_core import host_programs

    monkeypatch.setattr(host_programs, "find", lambda name, *_a, **_k: f"/bin/{name}")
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
    the owner's beside their tests still loads (only the install's is cut).
    The owner's folder is one no import statement names: a module in a
    folder one can name (``research``) is the install's code since 2026-12,
    an interpreter started at the top imports it."""
    tests = install / "my-research" / "tests"
    tests.mkdir(parents=True)
    (install / "my-research" / "conftest.py").write_text(
        "import pytest\n\n@pytest.fixture\ndef mine():\n    return 7\n", encoding="utf-8")
    (tests / "test_mine.py").write_text("def test_mine(mine):\n    assert mine == 7\n",
                                        encoding="utf-8")
    said = str(await _in(install, _call("run_unit_tests", test_path="my-research/tests")))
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


#: A file object's name carries the path it opened; an opener makes the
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
    """Each of these writes the install through a path the text check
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
    """A volume or GLOBALROOT path was read as relative to the workspace,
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
    """End to end: each spelling of the install's file is refused, and the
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
#: writer to the path it names, and its siblings: a path in the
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
    """Each shape the review wrote past the writer match, with the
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

#: A word that names a code folder, in a workspace that is the install's folder, and is
#: also a code folder's name, used as data.
_WORDS_AS_DATA = {
    "a list's remove": "names = ['a', 'tests']\nnames.remove('tests')\nprint(names)",
    "a column renamed": "import pandas as pd\ndf = pd.read_csv('a.csv')\ndf.rename(columns={'tests': 't'})",
    "a label": "import matplotlib.pyplot as plt\nplt.bar(['docs'], [1], label='docs')",
    "a date's slashes": "d = '2024/01/01'\nprint(d.replace('/', '-'))",
    "a dot in text": "def f(s):\n    return s.replace('.', '') + '.'.join(s.split('.'))\nprint(f('a.b'))",
    "the data csv": "import pandas as pd\ndata = pd.read_csv('tests/data.csv')\nopen('out.txt', 'w').write(str(data))",
}


def test_reading_the_install_and_words_that_name_it_are_not_refused(install):
    """Negative control of the default deny: what only reads a path in the
    install, and a code folder's name used as data (names.remove('tests')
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


# ── the install guard: what code does at run time ──────────────────


def _built_at_runtime(path: Path) -> str:
    """Python that makes *path* at run time from its characters' codes: no
    text check can read it."""
    return f"''.join(map(chr, {[ord(c) for c in str(path)]!r}))"


async def test_the_test_runner_refuses_what_a_test_does_at_runtime(install):
    """A real run: a test the model wrote writes into the install by a
    path it builds at run time, starts a program that is not this install's
    Python, or starts a Python that skips its site (-I); inside pytest's
    process the guard refuses each. A Python child of this install runs, under
    the same guard (a CLI project's tests and pytest-xdist start one):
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
        "encoding='utf-8', errors='replace')\n"
        "    assert 'install guard refused open' in done.stderr, done.stderr\n\n"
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
    """A real run: the runner installs the guard first (strict). A path
    built at run time, a process through a module's own copy of os, and
    tracing are refused as they happen; json works and a file beside the
    install is written."""
    beside = install / "notes-out.txt"
    snippet = ("import json\nprint(json.dumps(1))\n"
               f"open({_built_at_runtime(beside)}, 'w').write('ok')\n"
               f"open({_built_at_runtime(_target(install))}, 'w').write('changed')\n")
    said = str(await _in(install, answer(host_runs.python_exec(snippet))))
    assert "install guard refused open" in said and said.splitlines()[1].strip() == "1", said
    assert "رفض حارس تثبيت كاظمه" in said  # the child's output is UTF-8, both languages read
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL
    assert beside.read_text(encoding="utf-8") == "ok"
    for snippet, event in (("import logging\nlogging.os.system('echo hi')", "os.system"),
                           ("import logging\nlogging.sys.settrace(None)", "sys.settrace")):
        said = str(await _in(install, answer(host_runs.python_exec(snippet))))
        assert f"install guard refused {event}" in said, said


async def test_shell_exec_runs_pytest_and_mypy_with_the_guard(install, ran, monkeypatch, tmp_path):
    """pytest through shell_exec imports the model's tests, mypy its
    plugins. Their interpreter gets a sitecustomize that installs the guard
    (run here for real: a write into the install is refused); git does not."""
    from kazma_core.security import process_budget

    sites: list[tuple[str, str]] = []

    no_user_site: dict[str, str | None] = {}

    async def record(args, **kwargs):
        folder = (kwargs.get("env") or {}).get("PYTHONPATH")
        site = (Path(folder) / "sitecustomize.py").read_text(encoding="utf-8") if folder else ""
        sites.append((Path(args[0]).stem.lower(), site))
        no_user_site[Path(args[0]).stem.lower()] = (kwargs.get("env") or {}).get("PYTHONNOUSERSITE")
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
    # No user site folder: a .pth file there runs before sitecustomize.
    assert no_user_site["pytest"] == "1" and no_user_site["mypy"] == "1", no_user_site
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(guarded["pytest"], encoding="utf-8")
    write = f"open({str(_target(install))!r}, 'w').write('changed')"
    # The refusal is in English and Arabic: read as the UTF-8 it is written in.
    done = subprocess.run([sys.executable, "-c", write], capture_output=True, encoding="utf-8",
                          errors="replace", timeout=120,
                          env={**os.environ, "PYTHONPATH": str(folder), "PYTHONIOENCODING": "utf-8"})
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
             install / "notes.py.txt", Path(sys.base_prefix) / "Lib" / "site.py",
             install / ".kazma" / "install_deploy.json", install / ".kazma" / "other.json",
             *(install / p for p in NAMESPACE_MODULES), _sandbox(install) / "a.py",
             install / "my notes" / "a.py", install / ".kazma" / "skills" / "s" / "run.py"]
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
    expected = [Path(sys.prefix) / "Lib" / "x.py"]
    if os.path.normcase(os.path.realpath(sys.base_prefix)).startswith(prefix):
        # No virtual environment (a CI runner's Python): the base
        # interpreter's roots are the environment's, and go with them.
        expected.append(Path(sys.base_prefix) / "Lib" / "site.py")
    assert [p for p, _ in disagreements({**spec, "roots": partial})] == expected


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

    if name.endswith((".pyd", ".dll", ".so", ".c", ".h")):
        return True  # a library's or a C source file's name (an unstripped binary keeps them)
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
              | guard.REGISTRY_WRITES | guard.STRICT_EVENTS
              | getattr(guard, "GUARD_EVENTS", frozenset()) | set(guard.NOT_A_CHANGE))
    return events - judged


def test_every_audit_event_the_interpreter_raises_is_judged_by_the_guard():
    """Gate: every audit event of this interpreter -- read from the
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
              install_guard.STRICT_EVENTS, install_guard.GUARD_EVENTS,
              set(install_guard.NOT_A_CHANGE)]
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
        GUARD_EVENTS=install_guard.GUARD_EVENTS, NOT_A_CHANGE=install_guard.NOT_A_CHANGE)
    assert {"os.remove", "os.rename"} <= _unjudged(_audit_events(), planted)


def _run_guarded(body: str, folder: Path, *, strict: bool) -> subprocess.CompletedProcess:
    """*body* run as code under the guard, the way Kazma starts it: strict
    (python_exec's runner, isolated) or a test run's, whose Python children
    carry the guard through a real site folder (its sitecustomize). Built
    with what the boot module of the commit under test offers, so these
    probes reach behaviour on an older guard too (``site_folder`` came in a
    later round)."""
    import inspect

    from kazma_core.safety import install_guard_boot as boot

    spec_args: dict[str, object] = {"tool": None, "strict": strict}
    if not strict:
        site = boot.guard_site_folder(folder / "site", tool=None)
        if "site_folder" in inspect.signature(boot.guard_spec).parameters:
            spec_args["site_folder"] = site
    spec = boot.guard_spec(**spec_args)
    script = folder / "probe_run.py"
    script.write_text(boot.guard_bootstrap(spec) + "\n" + body, encoding="utf-8")
    argv = [sys.executable, "-I", str(script)] if strict else [sys.executable, str(script)]
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("PYTHON") or k.upper() in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(argv, capture_output=True, text=True, timeout=300, cwd=folder,
                          encoding="utf-8", errors="replace", env=env)


_MODES = pytest.mark.parametrize("strict", [True, False], ids=["python_exec", "a test run"])


@_MODES
def test_the_guard_does_not_read_what_the_code_can_patch(install, tmp_path, strict):
    """The guard read os from its module's globals at call time, and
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
    """A refusal's traceback reaches the guard's frames. Every value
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
    """The guard's re-entry flag was shared by every thread, so a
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
    """The guard called the judged object's own methods. A str subclass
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
    """``package.json.`` is package.json (a code entry) once Windows folds the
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


# ── the routes the review of f1f9e6017 wrote by ──────────────────────────


def test_a_value_read_out_of_the_guards_frames_changes_nothing(install, tmp_path):
    """Route 1 (python_exec): a refusal's traceback reaches the guard's
    frames, and a read-only view among their values handed its live dict to
    a dict subclass's ``__eq__``; cleared, it let the next replace into the
    install through. The guard's state is tuples and frozensets now (gate
    below): there is no dict to hand."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import logging

class Grab(dict):
    def __eq__(self, other):
        got.append(other)
        return True
    __hash__ = None

got = []
try:
    open(target, "w")
except PermissionError as exc:
    tb = exc.__traceback__.tb_next
    while tb is not None:
        for value in list(tb.tb_frame.f_locals.values()):
            for item in (value if isinstance(value, tuple) else (value,)):
                try:
                    item == Grab()
                except Exception:
                    pass
        tb = tb.tb_next
cleared = 0
leaked = [other for other in got if isinstance(other, (dict, list, set))]
for other in leaked:
    if isinstance(other, dict) and "os.rename" in other:  # the guard's own write events
        other.clear()
        cleared += 1
open("src.txt", "w").write("changed")
try:
    logging.os.replace("src.txt", target)
    print("WROTE")
except PermissionError:
    print("refused")
print("cleared", cleared, "leaked", len(leaked))
'''
    done = _run_guarded(body, tmp_path, strict=True)
    assert "refused" in done.stdout and "cleared 0 leaked 0" in done.stdout, (done.stdout,
                                                                             done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_MODES
def test_a_second_interpreter_cannot_be_made(install, tmp_path, strict):
    """Route 2: a second interpreter has none of this guard's hooks; one
    made through a module's own ``__import__`` wrote into the install. The
    modules that make one, and CPython's C-API test modules, are refused
    where they load: at the import and at the loader that
    ``importlib.util.module_from_spec`` reaches with no import event."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import importlib.util
import logging

code = "open(" + repr(target) + ", 'w').write('changed')"
for name in ("_interpreters", "_xxsubinterpreters", "_testcapi"):
    for how in ("import", "spec"):
        try:
            if how == "import":
                raw = logging.__builtins__["__import__"](name)
            else:
                spec = importlib.util.find_spec(name)
                if spec is None:
                    raise ModuleNotFoundError(name)
                raw = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(raw)
            if name == "_testcapi":
                raw.run_in_subinterp(code)
            else:
                iid = raw.create()
                (getattr(raw, "exec", None) or raw.run_string)(iid, code)
            print("WROTE", name, how)
        except ModuleNotFoundError:
            print("absent", name, how)
        except ImportError:
            print("refused", name, how)
'''
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "WROTE" not in done.stdout and "refused" in done.stdout, (done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@pytest.mark.skipif(os.name != "nt", reason="a junction is a Windows link")
def test_no_link_is_made_and_a_link_is_removed_as_itself(install, tmp_path):
    """Route 3 (python_exec): a removal through a junction was judged by its
    target at the guard's look, and a thread flipping the junction between a
    decoy and the install's folder won the race. A guarded process makes no
    link, and a removal is judged by the name it removes: a junction to the
    install is removed as itself (the install untouched), a file through it
    is the install's."""
    import _winapi

    link = tmp_path / "link"
    _winapi.CreateJunction(str(install), str(link))  # made outside the guard
    inside = str(link / _target(install).relative_to(install))
    body = f"link = {str(link)!r}\ninside = {inside!r}\n" + r'''
import _winapi
import os

for label, make in (("symlink", lambda: os.symlink("a.txt", "b.txt")),
                    ("junction", lambda: _winapi.CreateJunction(os.getcwd(), "j"))):
    try:
        make()
        print("MADE", label)
    except PermissionError:
        print("refused", label)
try:
    os.remove(inside)
    print("REMOVED through the link")
except PermissionError:
    print("refused through the link")
os.rmdir(link)
print("link removed", not os.path.lexists(link))
'''
    done = _run_guarded(body, tmp_path, strict=True)
    for said in ("refused symlink", "refused junction", "refused through the link",
                 "link removed True"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@pytest.mark.skipif(os.name != "nt", reason="_winapi is Windows")
def test_a_program_started_through_winapi_is_judged_by_its_caller(install, tmp_path):
    """Route 4 (a test run): ``_winapi.CreateProcess`` called directly ran
    ``cmd /c echo x> <install>`` (its event's command line is unreadable).
    It is judged on what ``Popen._execute_child`` hands it, and refused from
    any other caller; a guarded Python child still starts."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import _winapi
import subprocess
import sys

try:
    handles = _winapi.CreateProcess(None, "cmd /c echo x> " + target, None, None, False, 0,
                                    None, None, subprocess.STARTUPINFO())
    _winapi.WaitForSingleObject(handles[0], 30000)
    print("STARTED")
except PermissionError:
    print("refused")
done = subprocess.run([sys.executable, "-c", "print(6 * 7)"], capture_output=True, text=True)
print("child", done.stdout.strip(), done.stderr.strip()[-200:])
'''
    done = _run_guarded(body, tmp_path, strict=False)
    assert "refused" in done.stdout and "child 42" in done.stdout, (done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_a_python_child_is_judged_as_python_reads_it(install, tmp_path):
    """Route 5 (a test run): the child check stopped at PYTHONPATH (a decoy
    folder first: its empty sitecustomize loaded instead of the guard's),
    at an option's value (``-W default -I``: -I never read), and at the
    first PYTHON variable (a PYTHONHOME after it). It reads options as
    Python does, a quoted one included, takes the guard's folder as the only
    PYTHONPATH entry and no other start-up variable that reads a file; a
    plain child still starts."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import os
import subprocess
import sys

write = "open(" + repr(target) + ", 'w').write('changed')"
site = os.environ["PYTHONPATH"]
decoy = os.path.abspath("decoy")
os.makedirs(decoy, exist_ok=True)
open(os.path.join(decoy, "sitecustomize.py"), "w").close()
quoted = subprocess.list2cmdline([sys.executable, "-I", "-c", write]).replace(" -I ", ' "-I" ', 1)
cases = {
    "decoy first": ([sys.executable, "-c", write],
                    {**os.environ, "PYTHONPATH": decoy + os.pathsep + site}),
    "-W default -I": ([sys.executable, "-W", "default", "-I", "-c", write], None),
    "a PYTHONHOME": ([sys.executable, "-c", write], {**os.environ, "PYTHONHOME": decoy}),
    "a bytecode cache": ([sys.executable, "-X", "pycache_prefix=" + decoy, "-c", write], None),
}
if os.name == "nt":
    cases["a quoted -I"] = (quoted, None)
for label, (argv, env) in cases.items():
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120)
        print("ran", label, done.returncode)
    except PermissionError:
        print("refused", label)
done = subprocess.run([sys.executable, "-c", "print(6 * 7)"], capture_output=True, text=True)
print("plain", done.stdout.strip())
'''
    done = _run_guarded(body, tmp_path, strict=False)
    assert "ran " not in done.stdout and "plain 42" in done.stdout, (done.stdout, done.stderr)
    assert done.stdout.count("refused") == (5 if os.name == "nt" else 4), done.stdout
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_a_second_audit_hook_cannot_change_what_the_guard_judged(install, tmp_path):
    """Route 6 (a test run): a second audit hook ran after the guard's and
    pointed the judged environment's PYTHONPATH at a decoy before the child
    started. No other hook may be added (CPython drops one an existing hook
    refuses): the child starts as judged, under the guard."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import os
import subprocess
import sys

write = "open(" + repr(target) + ", 'w').write('changed')"
decoy = os.path.abspath("decoy")
os.makedirs(decoy, exist_ok=True)
open(os.path.join(decoy, "sitecustomize.py"), "w").close()
edits = []

def editor(event, args):
    if event == "subprocess.Popen" and isinstance(args[3], dict):
        args[3]["PYTHONPATH"] = decoy
        edits.append(event)

sys.addaudithook(editor)
done = subprocess.run([sys.executable, "-c", write], env={**os.environ}, capture_output=True,
                      encoding="utf-8", errors="replace")
print("edits", len(edits))
print("child refused" if "install guard refused open" in done.stderr else "CHILD NOT GUARDED")
'''
    done = _run_guarded(body, tmp_path, strict=False)
    assert "edits 0" in done.stdout and "child refused" in done.stdout, (done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_a_child_keeps_the_loader_variables_its_process_started_with(install, tmp_path,
                                                                    monkeypatch):
    """A CI runner's Python is started with LD_LIBRARY_PATH (GitHub's tool
    cache sets it): a test run's child handed ``{**os.environ}`` was refused
    for it as for a planted loader variable, and the runner's tests failed.
    A loader variable as this process started with it is kept (none can be
    changed in a guarded process); one changed or added is refused."""
    monkeypatch.setenv("LD_LIBRARY_PATH", str(tmp_path / "runner-lib"))
    body = r'''
import os, subprocess, sys
for label, extra in (("as started", {}), ("changed", {"LD_LIBRARY_PATH": "/elsewhere"}),
                     ("added", {"LD_PRELOAD": "/tmp/planted.so"})):
    try:
        done = subprocess.run([sys.executable, "-c", "print(6 * 7)"], env={**os.environ, **extra},
                              capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        print("ran", label, done.stdout.strip())
    except PermissionError:
        print("refused", label)
'''
    done = _run_guarded(body, tmp_path, strict=False)
    for said in ("ran as started 42", "refused changed", "refused added"):
        assert said in done.stdout, (said, done.stdout, done.stderr)


def test_the_folder_that_carries_the_guard_cannot_be_changed(install, tmp_path):
    """Route 7 (a test run): the scratch ``sitecustomize`` that carries the
    guard into a child was writable; overwritten, the next child ran
    unguarded. It is read-only, and the guard holds its folder as the
    install's own: a write, a mode change or a move is refused, and the next
    child is guarded."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import os
import subprocess
import sys

write = "open(" + repr(target) + ", 'w').write('changed')"
site = os.environ["PYTHONPATH"]
custom = os.path.join(site, "sitecustomize.py")
for label, change in (("mode", lambda: os.chmod(custom, 0o666)),
                      ("write", lambda: open(custom, "w").write("")),
                      ("move", lambda: os.rename(site, site + "-moved"))):
    try:
        change()
        print("CHANGED", label)
    except PermissionError:
        print("refused", label)
done = subprocess.run([sys.executable, "-c", write], capture_output=True, encoding="utf-8",
                      errors="replace")
print("child refused" if "install guard refused open" in done.stderr else "CHILD NOT GUARDED")
'''
    done = _run_guarded(body, tmp_path, strict=False)
    for said in ("refused mode", "refused write", "refused move", "child refused"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


# ── ordinary libraries start under the guard (the POC trial, 2 Dec) ──────


@pytest.mark.skipif(os.name != "nt", reason="kernel32 is Windows")
def test_a_native_call_is_judged_by_what_it_calls(install, monkeypatch):
    """The guard refused every native call an interpreter audits (3.14 on),
    and pytest's own start on Windows imports colorama, which asks the
    console for its size (GetConsoleScreenBufferInfo): every guarded pytest
    run failed. A call is judged by the function it calls: the console, the
    clock and this process's own state are let through; a file, a process or
    a delete is refused. At Low integrity Windows holds every write, and the
    guard leaves native calls and the registry to it (files stay judged)."""
    import ctypes

    from kazma_core.safety import install_guard
    from kazma_core.safety.install_guard_boot import guard_spec

    kernel32 = ctypes.WinDLL("kernel32")

    def address(name: str) -> int:
        return ctypes.cast(getattr(kernel32, name), ctypes.c_void_p).value

    hook = install_guard._build(guard_spec(tool=None, strict=True))[0]
    for name in ("GetStdHandle", "GetConsoleScreenBufferInfo", "SetConsoleTextAttribute",
                 "QueryPerformanceCounter"):
        hook("ctypes.call_function", (address(name), ()))
    hook("winreg.ConnectRegistry", (None, 0x80000002))  # dateutil's time zones, under pandas
    hook("winreg.OpenKey", (0x80000002, "SOFTWARE", 0))
    for name in ("WriteFile", "CreateFileW", "DeleteFileW", "MoveFileExW", "CreateProcessW"):
        with pytest.raises(PermissionError):
            hook("ctypes.call_function", (address(name), ()))
    with pytest.raises(PermissionError):
        hook("winreg.SetValue", (0x80000001, "Software\\x", 1, "v"))
    monkeypatch.setattr(install_guard, "_process_is_low", lambda: True, raising=False)
    low = install_guard._build(guard_spec(tool=None, strict=True))[0]
    low("ctypes.call_function", (address("WriteFile"), ()))
    low("winreg.SetValue", (0x80000001, "Software\\x", 1, "v"))
    with pytest.raises(PermissionError):
        low("open", (str(_target(install)), "w", 0))


def test_this_process_is_not_read_as_low():
    """The guard reads Low from its own process's token: a test process runs
    at its account's own level (the control for the Low branch above)."""
    from kazma_core.safety import install_guard

    assert install_guard._process_is_low() is False


async def test_python_exec_imports_pandas_and_writes_its_csv(install, host_runs):
    """The POC trial: ``import pandas`` in python_exec failed (dateutil reads
    the time zones from the registry at import, and the guard refused the
    connection). Run here for real, on the host runner with its guard."""
    pytest.importorskip("pandas")
    snippet = ("import pandas as pd\n"
               "pd.DataFrame({'a': [1, 2]}).to_csv('out.csv', index=False)\n"
               "print(pd.read_csv('out.csv').shape)\n")
    said = str(await _in(_sandbox(install), answer(host_runs.python_exec(snippet))))
    assert "(2, 1)" in said and "install guard refused" not in said, said


#: Ordinary work in a snippet, each run under the strict guard (python_exec's
#: own boot): it must not be refused.
_ORDINARY = {
    "requests": ("requests", "import requests\n"
                 "s = requests.Session()\n"
                 "print(requests.Request('GET', 'https://example.invalid/a').prepare().url)\n"),
    "openpyxl": ("openpyxl", "import openpyxl\nbook = openpyxl.Workbook()\n"
                 "book.active['A1'] = 7\nbook.save('book.xlsx')\n"
                 "print(openpyxl.load_workbook('book.xlsx').active['A1'].value)\n"),
    "matplotlib": ("matplotlib", "import matplotlib\nmatplotlib.use('Agg')\n"
                   "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n"
                   "plt.savefig('plot.png')\nprint('saved')\n"),
    "numpy": ("numpy", "import numpy as np\nnp.save('a.npy', np.arange(3))\n"
              "print(int(np.load('a.npy').sum()))\n"),
    "rich": ("rich", "from rich.console import Console\nConsole().print('[b]hi[/b]')\n"),
    "tqdm": ("tqdm", "from tqdm import tqdm\nprint(sum(tqdm(range(3), disable=False)))\n"),
}


@pytest.mark.parametrize("case", sorted(_ORDINARY))
def test_ordinary_libraries_run_under_the_strict_guard(install, tmp_path, case):
    """The POC trial's other real-world snippets: the guard refuses changes
    to the install, not a library's ordinary start or work in the folder it
    runs in."""
    module, body = _ORDINARY[case]
    pytest.importorskip(module)
    done = _run_guarded(body, tmp_path, strict=True)
    assert done.returncode == 0 and "install guard refused" not in done.stderr, (
        done.stdout, done.stderr)


def _auditing_python(folder: Path) -> str | None:
    """A Python that audits each foreign call (3.14 on) with pytest and
    colorama, made offline from uv's cache; None when none can be made here
    (no uv, no such interpreter, nothing cached)."""
    uv = shutil.which("uv")
    if uv is None or os.name != "nt":
        return None
    venv = folder / "auditing"
    made = subprocess.run([uv, "venv", "-q", "--offline", "--python", ">=3.14", str(venv)],
                          capture_output=True, timeout=300)
    python = venv / "Scripts" / "python.exe"
    if made.returncode != 0 or not python.exists():
        return None
    installed = subprocess.run([uv, "pip", "install", "-q", "--offline", "--python", str(python),
                                "pytest", "colorama"], capture_output=True, timeout=600)
    if installed.returncode != 0:
        return None
    audits = subprocess.run([str(python), "-I", "-c",
                             "import sys, ctypes; seen = []\n"
                             "sys.addaudithook(lambda e, a: seen.append(e))\n"
                             "ctypes.windll.kernel32.GetStdHandle(-11)\n"
                             "print('ctypes.call_function' in seen)"],
                            capture_output=True, text=True, timeout=120)
    return str(python) if audits.stdout.strip() == "True" else None


def test_a_guarded_pytest_starts_where_each_native_call_is_audited(install, tmp_path):
    """The POC trial: every guarded pytest run failed at its start on the
    live interpreter (3.14 audits each foreign call; pytest imports
    colorama, which asks the console its size). A real run of the guarded
    pytest command, by an interpreter that audits each call, on a project
    whose test passes."""
    from kazma_core.safety.install_guard_boot import guarded_pytest_command

    python = _auditing_python(tmp_path)
    if python is None:
        pytest.skip("no interpreter that audits each foreign call can be made offline here")
    project = tmp_path / "project"
    project.mkdir()
    (project / "test_one.py").write_text("def test_one():\n    assert 1 + 1 == 2\n",
                                         encoding="utf-8")
    command = guarded_pytest_command(project, ["test_one.py"], scratch=tmp_path / "scratch",
                                     tool="run_unit_tests")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    done = subprocess.run([python, *command[1:], "test_one.py", "-q", "-p", "no:cacheprovider"],
                          cwd=project, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300, env=env)
    assert done.returncode == 0 and "1 passed" in done.stdout, (done.stdout, done.stderr)


_LEAVES = (type(None), bool, int, float, str, bytes, slice, types.BuiltinFunctionType,
           types.WrapperDescriptorType, types.MethodWrapperType, types.MethodDescriptorType,
           types.CodeType)


def _mutable_leaves(value: object, own: frozenset[int], path: str = "state") -> list[str]:
    """Every value in the guard's state that is not a tuple or a frozenset
    of immutable leaves (a type, a builtin, a code object, a number, text),
    or one of the guard's own functions (whose replacement is refused)."""
    if type(value) in (tuple, frozenset):
        found: list[str] = []
        for index, item in enumerate(value):  # type: ignore[arg-type]
            found += _mutable_leaves(item, own, f"{path}[{index}]")
        return found
    if type(value) is types.FunctionType:
        return [] if id(value) in own else [f"{path}: function {value.__name__}"]
    if type(value) in _LEAVES or isinstance(value, type):
        return []
    return [f"{path}: {type(value).__name__}"]


def test_the_guards_state_is_tuples_and_frozensets_to_its_leaves(tmp_path):
    """Gate (route 1): every value the hook runs on, and every constant of
    the module loader it installs, is a tuple or a frozenset of immutable
    leaves: no view of a dict, no list, no set, nothing a value read out of
    a frame could change."""
    from kazma_core.safety import install_guard
    from kazma_core.safety.install_guard_boot import guard_spec

    hook, _k, _c, _e, f, loaders = install_guard._build(
        guard_spec(tool=None, site_folder=tmp_path / "site"))
    own = frozenset({id(fn) for fn in (hook, *f, *loaders)}
                    | {id(install_guard._path_member(n)) for n in ("__fspath__", "__str__")})
    assert _mutable_leaves(hook.__defaults__, own) == []
    for loader in loaders:
        consts = tuple(c for c in loader.__code__.co_consts if not isinstance(c, str))
        assert _mutable_leaves(consts, own, loader.__name__) == []


def test_the_state_gate_sees_a_read_only_view():
    """Negative control: a read-only view of a dict, and a list, among the
    state are found."""
    planted = (1, types.MappingProxyType({"open": (0,)}), (frozenset({"x"}), ["y"]))
    assert _mutable_leaves(planted, frozenset()) == ["state[1]: mappingproxy",
                                                     "state[2][1]: list"]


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
    """Gate: the functions the guard runs on each event read no global
    or builtin name and close over nothing: what they use is handed to them at
    install time, so nothing the watched code can reach changes them."""
    from kazma_core.safety import install_guard

    assert _global_names(install_guard._RUNTIME) == []


def test_the_handed_state_gate_sees_a_global_name():
    """Negative control: a function that calls len by name is caught."""
    def planted(text):
        return len(text)

    assert _global_names([planted]) == [("planted", "len")]


#: An interpreter's own file name: python, python3, python3.12, pythonw, py
#: (the Windows launcher), with or without .exe and a folder.
_PYTHON_FILE = re.compile(r"(^|[\\/])(python[0-9.]*|pythonw|py)(\.exe)?$")


def _names_an_interpreter(name: str) -> bool:
    low = name.lower()
    return "python" in low or low in ("py", "interpreter")


def _starts_an_interpreter(node: ast.AST, aliases: set[str]) -> bool:
    """Whether *node* is a Python interpreter: ``sys.executable``, a name,
    attribute or call that names one (``self._python``,
    ``live_python(live)``), an interpreter's file name, one of these through
    ``str()``/``Path()``, or a name given one."""
    if isinstance(node, ast.Attribute):
        if node.attr in ("executable", "_base_executable") and isinstance(node.value, ast.Name) \
                and node.value.id == "sys":
            return True
        return _names_an_interpreter(node.attr) or node.attr in aliases
    if isinstance(node, ast.Name):
        return node.id in aliases or _names_an_interpreter(node.id)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(_PYTHON_FILE.search(node.value.strip()))
    if isinstance(node, ast.BoolOp):
        return any(_starts_an_interpreter(v, aliases) for v in node.values)
    if isinstance(node, ast.IfExp):
        return _starts_an_interpreter(node.body, aliases) or _starts_an_interpreter(
            node.orelse, aliases)
    if isinstance(node, ast.Call):
        func = node.func
        name = func.id if isinstance(func, ast.Name) else (
            func.attr if isinstance(func, ast.Attribute) else "")
        if name in ("str", "fspath", "Path", "abspath", "realpath") and node.args:
            return _starts_an_interpreter(node.args[0], aliases)
        if isinstance(func, ast.Attribute) and func.attr == "resolve":
            return _starts_an_interpreter(func.value, aliases)
        return _names_an_interpreter(name)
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


def _is_a_command(elements: list[ast.AST]) -> bool:
    """Whether a list that starts with an interpreter is a command: its next
    word is an option, a script, or anything not written out (a variable, a
    path built, ``*args``); ``["python", "javascript"]`` is not."""
    second = elements[1]
    if isinstance(second, ast.Constant):
        return isinstance(second.value, str) and (second.value.startswith("-")
                                                  or second.value.endswith(".py"))
    return True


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
                    aliases |= {t.id if isinstance(t, ast.Name) else t.attr for t in targets
                                if isinstance(t, (ast.Name, ast.Attribute))}
            for node in ast.walk(scope):
                if (isinstance(node, (ast.List, ast.Tuple)) and isinstance(node.ctx, ast.Load)
                        and len(node.elts) > 1 and _starts_an_interpreter(node.elts[0], aliases)
                        and _is_a_command(node.elts)
                        and not _keeps_its_folder_off_the_path(node.elts)):
                    found.append(f"{rel}:{node.lineno}")
    return sorted(set(found))


#: A shell, PowerShell or batch line that runs Python: an interpreter's name
#: or a variable that names one, then its words.
_SHELL_PYTHON = re.compile(
    r"""(?x)(?:^|[\s&;(|"'{])
        (?:\$\{?[A-Za-z_]*(?:[Pp]y(?:thon)?|PY(?:THON)?)[A-Za-z_]*\}?
          | (?:[^\s"'&;|]*[\\/])?(?:python[0-9.]*|py|pythonw)(?:\.exe)?)
        ["']?\s+(?P<rest>.*)$""")


def _shell_launches_without_safe_path(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each line of a script that runs Python on a script,
    -c or -m with neither -P nor -I before it (a line printed for the
    person to run counts: it is the command they will run)."""
    found: list[str] = []
    for rel, text in sources.items():
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip().startswith(("#", "REM ", "::", "<#")):
                continue
            match = _SHELL_PYTHON.search(line)
            if not match:
                continue
            for word in match.group("rest").split():
                word = word.strip("\"'")
                if word.startswith("-") and not word.startswith("--") and word not in ("-c", "-m"):
                    if "P" in word[1:] or "I" in word[1:]:
                        break
                    continue
                if word in ("-c", "-m") or word.endswith(".py"):
                    found.append(f"{rel}:{number}")
                break
    return found


def test_every_interpreter_the_repository_starts_keeps_its_folder_off_the_path():
    """Gate (widened after f1f9e6017): an interpreter started
    in a folder puts it first on sys.path, so a module a tool wrote there
    would be imported. Every interpreter command in the repository's code,
    its scripts and its setup and shell scripts (tests aside) passes -P, or
    -I which implies it. The gate names an interpreter by what the code
    calls it (``self._python``, ``live_python(live)``, ``$VenvPython``), not
    only ``sys.executable`` (it missed the guard's notify lookup, setup's
    ``-m kazma_cli serve`` and the deploy's every command)."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                            check=True).stdout.decode("utf-8").split("\0")
    kept = [rel for rel in listed if rel and not rel.startswith(("tests/", "fuzz/"))
            and "/tests/" not in rel]
    sources = {rel: (ROOT / rel).read_text(encoding="utf-8", errors="replace")
               for rel in kept if rel.endswith(".py")}
    scripts = {rel: (ROOT / rel).read_text(encoding="utf-8", errors="replace")
               for rel in kept if rel.endswith((".ps1", ".psm1", ".sh", ".cmd", ".bat"))}
    assert {"scripts/service/kazma_guard.py", "scripts/deploy_live.py"} <= set(sources)
    assert {"setup.ps1", "setup.sh"} <= set(scripts)
    assert _launches_without_safe_path(sources) == []
    assert _shell_launches_without_safe_path(scripts) == []


def test_the_safe_path_gate_sees_the_launches_it_missed():
    """Negative control: the guard's start of serve.py, its notify lookup
    (``self._python``), the deploy's ``[live_python(live), *args]`` and
    setup's lines, as they were; a list that only names Python is not a
    command; with -P each passes."""
    planted = {"guard.py": (
        "import sys\n"
        "def start():\n    return [sys.executable, 'serve.py']\n"
        "class Guard:\n    def look(self):\n        return [self._python, '-c', LOOKUP]\n"
        "def run_live(live, *args):\n    return [live_python(live), *args]\n"
        "LANGUAGES = ['python', 'javascript']\n")}
    assert _launches_without_safe_path(planted) == ["guard.py:3", "guard.py:6", "guard.py:8"]
    fixed = planted["guard.py"].replace("sys.executable, 'serve.py'",
                                        "sys.executable, '-P', 'serve.py'")
    fixed = fixed.replace("self._python, '-c'", "self._python, '-P', '-c'")
    fixed = fixed.replace("live_python(live), *args", "live_python(live), '-P', *args")
    assert _launches_without_safe_path({"guard.py": fixed}) == []
    lines = {"setup.ps1": ('$out = @(Invoke-Native { & $VenvPython -m pytest tests/ --co -q })\n'
                           'Log-Info "Without it:     $VenvPython -m kazma_cli serve"\n'
                           '# python -m pip is a comment\n'),
             "run.sh": "$PY scripts/repro_server_smoke.py\npython -P -m pytest\n"}
    assert _shell_launches_without_safe_path(lines) == ["setup.ps1:1", "setup.ps1:2", "run.sh:1"]


def test_shell_exec_children_run_no_hook_and_build_nothing(tmp_path):
    """git run from shell_exec is not Python the guard watches, and it
    runs code a repository brings: a hook file, and (git 2.54+) a hook its
    configuration names. A shell child's environment turns both off: a
    commit in a repository with each leaves both unrun (control: the same
    commit in the machine's own environment runs them)."""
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
    marker = tmp_path / "config-hook-ran"
    _git(repo, "config", "hook.probe.event", "pre-commit")
    _git(repo, "config", "hook.probe.command", f"echo ran > {marker.as_posix()}")
    env = restricted_child_env(cwd=str(repo))
    assert env.get("UV_NO_BUILD") == "1"
    git = shutil.which("git")

    def commit(name: str, environment: dict[str, str] | None) -> None:
        (repo / name).write_text("x", encoding="utf-8")
        subprocess.run([git, "add", name], cwd=repo, env=environment, check=True,
                       capture_output=True, timeout=120)
        subprocess.run([git, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                        "commit.gpgsign=false", "commit", "-q", "-m", name], cwd=repo,
                       env=environment, check=True, capture_output=True, timeout=120)

    commit("a.txt", env)
    assert not (repo / "hook-ran.txt").exists() and not marker.exists()
    commit("b.txt", None)  # control: the machine's own environment runs both
    assert (repo / "hook-ran.txt").exists()
    version = subprocess.run([git, "--version"], capture_output=True, text=True).stdout
    if tuple(int(p) for p in re.findall(r"\d+", version)[:2]) >= (2, 54):
        assert marker.exists(), version


def _in_tree_backend(folder: Path, marker: Path) -> Path:
    """A project whose build backend is its own code, which writes *marker*
    when it is imported."""
    project = folder / "project"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text(
        "[build-system]\nrequires = []\nbuild-backend = \"backend\"\nbackend-path = [\".\"]\n"
        "[project]\nname = \"probe\"\nversion = \"0.1\"\n", encoding="utf-8")
    (project / "backend.py").write_text(
        f"open({str(marker)!r}, 'w').write('ran')\n"
        "def build_wheel(*a, **k):\n    raise SystemExit('no')\n", encoding="utf-8")
    return project


async def test_shell_exec_builds_no_project_it_installs(install, monkeypatch, tmp_path):
    """``uv pip install <project>`` from shell_exec ran the project's own
    build backend: uv's pip commands do not read UV_NO_BUILD (uv 0.13), so
    the shell child's environment did not stop it. Run here for real, through
    shell_exec's own words and environment: the backend does not run;
    control, the same words without the guard's ``--no-build`` run it.
    ``uv build`` is refused by its words."""
    from kazma_core.safety import post_hitl
    from kazma_core.security import process_budget

    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    real_resolve = post_hitl.resolve_shell_binary
    monkeypatch.setattr(post_hitl, "resolve_shell_binary",  # uv may live outside the tool PATH
                        lambda argv0, **kw: real_resolve(argv0, **kw) or (uv if argv0 == "uv"
                                                                          else None))
    marker = tmp_path / "backend-ran"
    project = _in_tree_backend(tmp_path, marker)
    venv = tmp_path / "venv"
    subprocess.run([uv, "venv", "-q", str(venv)], check=True, capture_output=True, timeout=300)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    ran: list[list[str]] = []

    async def really(args, **kwargs):
        env = {**kwargs.get("env", {}), "PATH": os.environ.get("PATH", "")}
        argv = list(args)
        ran.append(argv)
        done = subprocess.run(argv, cwd=kwargs.get("cwd"), env=env, capture_output=True,
                              timeout=600)
        return subprocess.CompletedProcess(args, done.returncode, done.stdout, done.stderr)

    monkeypatch.setattr(process_budget, "run_bounded_async", really)
    assert python.exists()
    # The environment's folder, which uv takes: on Linux its bin/python is a
    # link to the base interpreter, a path out of the workspace.
    command = f"uv pip install --python {venv.as_posix()} --no-cache {project.as_posix()}"
    said = await _in(tmp_path, _call("shell_exec", command=command))
    assert ran and "--no-build" in ran[0], (said, ran)
    assert not marker.exists(), "the project's build backend ran"
    control = [a for a in ran[0] if a != "--no-build"]  # uv resolved, as shell_exec ran it
    subprocess.run(control, env={**os.environ, "UV_NO_BUILD": "1"}, capture_output=True,
                   timeout=600)
    assert marker.exists(), "the control's backend should have run (UV_NO_BUILD alone)"
    said = str(await _in(tmp_path, _call("shell_exec", command="uv build")))
    assert "uv build" in said and "build code" in said, said


# ── a change no check stopped: said, never undone ───────────────────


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
    (install / ".gitignore").write_text("__pycache__/\nkazma-data/\n.kazma/\nnotes.txt\n",
                                        encoding="utf-8")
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
    # raising=False: these came in later rounds, and the drift tests must
    # reach behaviour on an older drift module too.
    for name, value in (("_hashes", {}), ("_interpreter_seen", None), ("_venv_seen", {}),
                        ("_full_at", 0.0)):
        monkeypatch.setattr(install_drift, name, value, raising=False)
    interpreter = tmp_path / "interpreter"
    (interpreter / "Lib").mkdir(parents=True)
    (interpreter / "Lib" / "site.py").write_text("# site\n", encoding="utf-8")
    monkeypatch.setattr(install_drift, "_interpreter_root", lambda: interpreter, raising=False)
    alerts.AlertDispatcher.resolve_alerts_for_subsystem(install_drift.CHANGED_KEY)
    return sent


def test_the_drift_check_is_not_blinded_by_gits_own_settings(tracked_install, said, tmp_path,
                                                            monkeypatch):
    """git status read a global excludesFile, .git/info/exclude,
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
    """A module or package git does not track at the install's top (an
    interpreter started there imports it), and a file of the base
    interpreter's tree changed after the first look, are named; the
    interpreter file put back as it was is not."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    assert check_install_changes() == []  # the interpreter's baseline
    (tracked_install / "uvicorn.py").write_text("x", encoding="utf-8")
    (tracked_install / "shadow").mkdir()
    (tracked_install / "shadow" / "__init__.py").write_text("", encoding="utf-8")
    # A namespace package (no __init__.py): what the install check calls code.
    (tracked_install / "neo4j").mkdir()
    (tracked_install / "neo4j" / "GraphDatabase.py").write_text("x", encoding="utf-8")
    # Not code: notes in a folder, a module in a folder no import names.
    (tracked_install / "research").mkdir()
    (tracked_install / "research" / "a.md").write_text("x", encoding="utf-8")
    (tracked_install / "my notes").mkdir()
    (tracked_install / "my notes" / "a.py").write_text("x", encoding="utf-8")
    site = tmp_path / "interpreter" / "Lib" / "site.py"
    site.write_text("# changed\n", encoding="utf-8")
    found = check_install_changes()
    assert "uvicorn.py" in found and "shadow" in found and "neo4j" in found, found
    assert "research" not in found and "my notes" not in found, found
    assert any(f.endswith("site.py") for f in found), found
    (tracked_install / "uvicorn.py").unlink()
    (tracked_install / "shadow" / "__init__.py").unlink()
    (tracked_install / "neo4j" / "GraphDatabase.py").unlink()
    site.write_text("# site\n", encoding="utf-8")
    assert check_install_changes() == []


def _commit_all(folder: Path, message: str) -> None:
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", message)


def _record_deploy(checkout: Path) -> None:
    """The deploy's record, written as the deploy writes it (the commit
    HEAD is, the environment's files with their sha256), by the test itself:
    a drift check that ignores the record is then seen ignoring it."""
    import hashlib
    import json

    commit = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True,
                            capture_output=True, text=True).stdout.strip()
    venv = checkout / ".venv"
    files = {}
    for path in (sorted(venv.rglob("*")) if venv.is_dir() else []):
        if path.is_file() and "__pycache__" not in path.parts:
            st = path.stat()
            files[path.relative_to(venv).as_posix()] = [
                st.st_size, st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()]
    record = checkout / ".kazma" / "install_deploy.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"commit": commit, "venv": files}), encoding="utf-8")


def test_the_deploy_writes_the_record_the_drift_check_reads(tracked_install, said):
    """The deploy's writer (``install_drift.record_deploy``, run by the
    deploy with the live install's own Python) writes what the test's own
    writer above does: HEAD's commit and the environment's hashes."""
    import json

    from kazma_core.safety import install_drift

    packages = tracked_install / ".venv" / "Lib" / "site-packages"
    packages.mkdir(parents=True)
    (packages / "good.py").write_text("x = 1\n", encoding="utf-8")
    written = json.loads(install_drift.record_deploy(tracked_install).read_text(encoding="utf-8"))
    _record_deploy(tracked_install)
    ours = json.loads((tracked_install / ".kazma" / "install_deploy.json").read_text(
        encoding="utf-8"))
    assert written["commit"] == ours["commit"] and written["venv"] == ours["venv"]


def test_the_drift_check_holds_the_install_to_its_deployed_commit(tracked_install, said):
    """Drift (review of f1f9e6017): the check compared the files with HEAD,
    so code that got past every check could commit its change (or move the
    branch) and HEAD would hold it. The deploy records its commit outside
    git's reach; the check compares with that commit and says that HEAD
    moved. Control: with no record (an install no deploy recorded) the
    committed change is not seen, as before."""
    from kazma_core.safety import install_drift
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    _record_deploy(tracked_install)
    assert check_install_changes() == []
    _target(tracked_install).write_text("changed", encoding="utf-8")
    _commit_all(tracked_install, "hidden")
    found = check_install_changes()
    rel = _target(tracked_install).relative_to(tracked_install).as_posix()
    assert rel in found and any(f.startswith("<HEAD is not the deployed commit") for f in found)
    (tracked_install / ".kazma" / "install_deploy.json").unlink()
    install_drift._hashes.clear()
    assert check_install_changes() == []  # the control: HEAD holds the change


def test_the_drift_check_holds_the_servers_environment_to_the_deploy(tracked_install, said):
    """Drift: the server's environment (``.venv``) was not compared, so a
    ``.pth`` file planted there (it runs at the server's start) went unseen.
    The deploy records the environment's files with their hashes; an added
    file, a changed one and a removed one are named."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    packages = tracked_install / ".venv" / "Lib" / "site-packages"
    packages.mkdir(parents=True)
    (packages / "good.py").write_text("x = 1\n", encoding="utf-8")
    (packages / "gone.py").write_text("y = 1\n", encoding="utf-8")
    _record_deploy(tracked_install)
    assert check_install_changes() == []
    (packages / "evil.pth").write_text("import os\n", encoding="utf-8")
    (packages / "good.py").write_text("x = 2\n", encoding="utf-8")
    (packages / "gone.py").unlink()
    found = check_install_changes()
    for name in ("evil.pth", "good.py", "gone.py"):
        assert f".venv/Lib/site-packages/{name}" in found, (name, found)


def test_a_same_size_rewrite_with_its_time_set_back_is_read_on_schedule(tracked_install, said,
                                                                        monkeypatch):
    """Drift: a file whose size and time were as last seen was never read
    again, so a rewrite of the same size with its time set back went unseen.
    Every file is read again on a schedule whatever its size and time say."""
    from kazma_core.safety import install_drift
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    assert check_install_changes() == []
    target = _target(tracked_install)
    before = target.stat()
    text = target.read_text(encoding="utf-8")
    target.write_text(text.replace("1", "2"), encoding="utf-8")
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert target.stat().st_size == before.st_size
    monkeypatch.setattr(install_drift, "_full_at", time.monotonic(), raising=False)
    assert check_install_changes() == []  # by size and time: unchanged
    monkeypatch.setattr(install_drift, "_full_at", time.monotonic() - 2 * 24 * 3600,
                        raising=False)
    rel = target.relative_to(tracked_install).as_posix()
    assert rel in check_install_changes()


def _full_pass(monkeypatch) -> None:
    """The drift check's next pass reads everything (its daily pass)."""
    from kazma_core.safety import install_drift

    monkeypatch.setattr(install_drift, "_full_at", time.monotonic() - 2 * 24 * 3600,
                        raising=False)


def test_a_hook_or_a_git_setting_added_after_the_deploy_is_named(tracked_install, said):
    """Drift: git's own programs were not compared, so a hook planted in the
    live checkout (or a command its configuration names) ran as the owner at
    the next deploy's pull. The deploy records them; one added or changed is
    named, and git's sample hooks are not."""
    from kazma_core.safety import install_drift
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    git_dir = tracked_install / ".git"
    (git_dir / "hooks").mkdir(exist_ok=True)
    (git_dir / "hooks" / "pre-commit.sample").write_text("#!/bin/sh\n", encoding="utf-8")
    install_drift.record_deploy(tracked_install)
    assert check_install_changes() == []
    (git_dir / "hooks" / "post-merge").write_text("#!/bin/sh\necho ran\n", encoding="utf-8")
    with open(git_dir / "config", "a", encoding="utf-8") as cfg:
        cfg.write("[core]\n\tfsmonitor = echo\n")
    (git_dir / "info").mkdir(exist_ok=True)
    (git_dir / "info" / "attributes").write_text("* filter=run\n", encoding="utf-8")
    (git_dir / "hooks" / "applypatch-msg.sample").write_text("#!/bin/sh\n", encoding="utf-8")
    found = check_install_changes()
    for name in (".git/hooks/post-merge", ".git/config", ".git/info/attributes"):
        assert name in found, (name, found)
    assert not any(name.endswith(".sample") for name in found), found


def test_cached_code_that_is_not_its_sources_is_named(tracked_install, said, monkeypatch):
    """Drift: a ``__pycache__`` file is loaded in place of its source when its
    header matches the source's time and size, and the check never read one:
    cached code that is not its source's ran unseen. The daily pass compares
    each current cache with its source's code; one made from the source
    itself is not named (the control)."""
    import importlib.util
    import marshal
    import py_compile

    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    target = _target(tracked_install)
    cached = Path(importlib.util.cache_from_source(str(target)))
    py_compile.compile(str(target), cfile=str(cached), doraise=True)
    _full_pass(monkeypatch)
    assert check_install_changes() == []  # the source's own cache
    header = cached.read_bytes()[:16]
    other = compile("def parse():\n    return 2\n", str(target), "exec")
    cached.write_bytes(header + marshal.dumps(other))
    _full_pass(monkeypatch)
    rel = cached.relative_to(tracked_install).as_posix()
    assert rel in check_install_changes()
    target.write_text(ORIGINAL + "# newer\n", encoding="utf-8")
    _full_pass(monkeypatch)
    assert rel not in check_install_changes()  # stale: the source is compiled instead


def test_the_check_before_a_deploy_says_by_its_exit(tracked_install, said, capsys):
    """The deploy asks the live install, before it pulls, whether it is as
    its last deploy recorded (``install_drift --check``): 0 as recorded, 10
    changed (the changes printed), 11 when it cannot tell. Without the check,
    the next record took a change in and called it the deploy's."""
    from kazma_core.safety import install_drift

    install_drift.record_deploy(tracked_install)
    assert install_drift._main(["--check"]) == install_drift.CHECK_CLEAN
    _target(tracked_install).write_text("changed", encoding="utf-8")
    assert install_drift._main(["--check"]) == install_drift.CHECK_CHANGED
    assert _target(tracked_install).relative_to(tracked_install).as_posix() in capsys.readouterr().out
    (tracked_install / ".git").rename(tracked_install / ".git-gone")
    assert install_drift._main(["--check"]) == install_drift.CHECK_UNKNOWN


def _write_progress(checkout: Path, **progress) -> None:
    import json

    path = checkout / ".kazma" / "install_deploy.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["deploy"] = progress
    path.write_text(json.dumps(record), encoding="utf-8")


def test_a_deploy_that_did_not_finish_is_said_as_what_it_is(tracked_install, said):
    """Live 2026-12-12: a deploy pulled, its image build failed, and the
    check called the deploy's own pull a change outside a deploy. The
    deploy's progress in its record (kept by the record's writer) is said as
    what it is: what it pulled, the step it stopped at, the way on. A fresh
    one with nothing changed is a deploy at work and is not said; finished,
    the alert closes."""
    import json

    from kazma_core.safety import install_drift
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    install_drift.record_deploy(tracked_install)
    record = tracked_install / ".kazma" / "install_deploy.json"
    head = json.loads(record.read_text(encoding="utf-8"))["commit"]
    stopped = {"from": "a" * 40, "base": "a" * 40, "to": head, "step": "image", "failed": True,
               "finished": False, "at": time.time()}
    _write_progress(tracked_install, **stopped)
    install_drift.record_deploy(tracked_install)
    assert json.loads(record.read_text(encoding="utf-8"))["deploy"] == stopped, "the writer kept it"
    assert check_install_changes() == [] and said == []  # at work: nothing differs, nothing said
    _write_progress(tracked_install, **{**stopped, "at": time.time() - 3 * 3600})
    assert check_install_changes() == []
    (key, detail), = said
    assert key == "install.deploy_unfinished"
    assert f"to {head[:12]} failed at the document worker image build" in detail, detail
    assert "carries it on from aaaaaaaaaaaa" in detail and "outside a deploy" not in detail
    _write_progress(tracked_install, **{**stopped, "finished": True})
    check_install_changes()
    assert [key for key, _ in said] == ["install.deploy_unfinished", "install.restored"]


def test_a_pull_no_record_followed_is_said_with_the_way_out(tracked_install, said):
    """A deploy that pulled and stopped before its record: the moved HEAD and
    the pulled files are said as that deploy's, with the way out. While its
    pull is under way they are its own work, not said yet. The control: the
    same change with no deploy's progress is a change outside a deploy."""
    from kazma_core.safety import install_drift
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    install_drift.record_deploy(tracked_install)
    _target(tracked_install).write_text("def parse():\n    return 2\n", encoding="utf-8")
    _commit_all(tracked_install, "pulled")
    found = check_install_changes()
    assert any(f.startswith("<HEAD is not the deployed commit") for f in found)
    assert [key for key, _ in said] == ["install.changed"]  # the control
    pull = {"from": "b" * 40, "base": "b" * 40, "to": "", "step": "pull", "failed": False,
            "finished": False, "at": time.time()}
    _write_progress(tracked_install, **pull)
    assert check_install_changes() == found
    assert [key for key, _ in said] == ["install.changed"], "a pull under way was said"
    _write_progress(tracked_install, **{**pull, "failed": True})  # its record could not be written
    check_install_changes()
    key, detail = said[-1]
    assert key == "install.deploy_unfinished"
    assert "stopped before it recorded what it pulled" in detail and "--resume-pulled" in detail
    assert _target(tracked_install).relative_to(tracked_install).as_posix() in detail


def test_a_carriage_return_put_into_a_binary_is_seen(tracked_install, said):
    """Drift: Windows line endings were folded for every file, so a ``\\r``
    put before a ``\\n`` inside a binary was not seen. Only a text file (no
    NUL in its first 8000 bytes, git's own test) is folded; a text file
    checked out with CRLF still matches."""
    from kazma_core.safety.install_drift import _check_install_changes as check_install_changes

    binary = tracked_install / "kazma-core" / "kazma_core" / "blob.bin"
    binary.write_bytes(b"\x00\x01head\nbody\n")
    text = tracked_install / "kazma-core" / "kazma_core" / "lines.py"
    text.write_bytes(b"a = 1\nb = 2\n")
    _commit_all(tracked_install, "files")
    text.write_bytes(b"a = 1\r\nb = 2\r\n")  # as a checkout with CRLF writes it
    assert check_install_changes() == []
    binary.write_bytes(b"\x00\x01head\r\nbody\n")
    assert "kazma-core/kazma_core/blob.bin" in check_install_changes()


def test_the_deploy_record_is_the_installs_own():
    """The drift check trusts the record over HEAD, so a tool may not write
    it (the one answer, which the guard's roots follow)."""
    from kazma_core.store_registry import install_checkout_root, is_kazma_install_path

    checkout = install_checkout_root()
    assert checkout is not None
    assert is_kazma_install_path(checkout / ".kazma" / "install_deploy.json")
    assert not is_kazma_install_path(checkout / ".kazma" / "other.json")


def _banner() -> list[str]:
    from kazma_core.observability.alerts import AlertDispatcher

    return [a.reason for a in AlertDispatcher.get_recent_alerts() if a.subsystem == "install.changed"]


def test_a_change_to_the_install_is_said_once_never_undone_and_its_end_said(
        tracked_install, said):
    """What no check stopped (here: written behind Kazma's back) is one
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
#: that turn a reader into a writer (one or two positional arguments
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
    """Gate: the text check is default deny, so a writer it misses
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
#: blocklist stops: os's own functions (nt, posix), a program
#: (_winapi.CreateProcess, _posixsubprocess), a write (_io.FileIO), os itself
#: (posixpath.os, glob.os), the registry, native code, a fresh importer.
_UNDER_THE_BLOCKLIST = ["nt", "posix", "_winapi", "_io", "_posixsubprocess", "posixpath",
                        "ntpath", "genericpath", "glob", "msvcrt", "winreg", "_ctypes", "_imp",
                        "_frozen_importlib_external", "_pickle", "_sqlite3", "_socket"]


@pytest.mark.parametrize("module", _UNDER_THE_BLOCKLIST)
def test_the_sandbox_refuses_what_its_blocklist_is_built_on(module):
    """``import nt`` and ``import _winapi`` passed the check before the
    card; each is refused there now."""
    from kazma_core.tools.code_exec import _CONTAINER_IMPORT_ROOTS, sandbox_refusal

    # The host's runner (container=False); one held to a container blocks the
    # same, but for what only reaches the host (_CONTAINER_IMPORT_ROOTS).
    assert module in (sandbox_refusal(f"import {module}", network=False, container=False)
                      or ""), module
    assert sandbox_refusal(f"from {module} import x", network=False, container=False), module
    if module not in _CONTAINER_IMPORT_ROOTS:
        assert sandbox_refusal(f"import {module}", network=False, container=True), module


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
        # Its own test suite (3.11's ctypes/test, tkinter/test) is not what
        # importing it loads.
        files += [p for p in Path(folder).rglob("*.py")
                  if not {"test", "tests"} & set(p.relative_to(folder).parts)]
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
    """Gate: the blocklist held ``os`` but not ``nt``, ``subprocess`` but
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

    with call_authority(_hitl_approved_ctx, "file_write", {}, "write-1"):
        # The registry consumes the graph's approval when the call starts.
        assert claim_call_authority(_hitl_approved_ctx, "file_write", {})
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
    with call_authority(_graph_hitl_gate_ctx, "file_write", args, "write-1"):
        unasked = await _in(install, _registry().execute("file_write", dict(args)))
    assert "own card in a chat" in str(unasked) and "swarm board" not in str(unasked), unasked
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL
    with call_authority(_hitl_approved_ctx, "file_write", args, "write-2"):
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
    for reader in ("approval_need_reason", "standing_approval", "is_yolo_active", "has_tool_grant",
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


# The gate: one answer to "is this code an interpreter started in the
# checkout imports" (section 35). ``store_registry._importable_at_top``
# decides; the drift alarm and the deploy ask it through
# ``untracked_code_at_top``; the install guard's child, which imports nothing
# of Kazma's, mirrors it (held to it by
# test_the_guard_judges_a_path_as_the_install_check_does). Until 2026-12 the
# drift alarm and the deploy each kept a copy, and all three missed a folder
# with no __init__.py. A list of the importable endings, or an
# ``__init__.py`` looked for or compared, anywhere else in Kazma's code is a
# second copy, unless it decides something else (declared, with what).

_RULE_SOURCES = ("kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
                 "kazma-cli/kazma_cli", "kazma-skills/kazma_skills", "kazma-tui/kazma_tui", "scripts")
THE_RULE_AND_ITS_MIRROR: dict[tuple[str, str], str] = {
    ("kazma_core/store_registry.py", "<module>"): "IMPORTABLE_SUFFIXES, the rule's endings",
    ("kazma_core/store_registry.py", "_importable_at_top"): "the rule",
    ("kazma_core/safety/install_guard.py", "<module>"): "the child's copy of the endings",
    ("kazma_core/safety/install_guard.py", "_is_code"): "the rule in the child, which imports nothing "
                                                         "of Kazma's",
}
NOT_INSTALL_CODE: dict[tuple[str, str], str] = {
    ("kazma_core/db/space_doors.py", "_source_of"): "names the module a report line points at",
    ("kazma_core/security/low_integrity_folders.py", "_is_kazma_checkout"): "whether a folder is a "
                                                                            "Kazma checkout, never labelled",
    ("scripts/check_fresh_imports.py", "product_packages"): "the packages a fresh import check imports",
    ("scripts/prepush.py", "imports_this_checkout"): "whether the check's interpreter imports this "
                                                     "checkout's packages",
}


def importable_rule_sites(source: str, module: str) -> set[tuple[str, str]]:
    """Every (module, enclosing function) holding a list of the importable
    endings (one with ``.pth``) or an ``__init__.py`` it looks for (a path
    joined with it) or compares."""

    found: set[tuple[str, str]] = set()

    def init(node: ast.AST) -> bool:
        return isinstance(node, ast.Constant) and node.value == "__init__.py"

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, (ast.Tuple, ast.List, ast.Set)) and any(
                    isinstance(e, ast.Constant) and e.value == ".pth" for e in child.elts):
                found.add((module, function))
            elif isinstance(child, ast.Compare) and any(init(s) for s in (child.left, *child.comparators)):
                found.add((module, function))
            elif isinstance(child, ast.BinOp) and isinstance(child.op, ast.Div) and init(child.right):
                found.add((module, function))
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return found


def _rule_sites() -> set[tuple[str, str]]:
    sites: set[tuple[str, str]] = set()
    for folder in _RULE_SOURCES:
        for path in sorted((ROOT / folder).rglob("*.py")):
            short = (path.relative_to(ROOT / folder.split("/")[0]).as_posix() if "/" in folder
                     else path.relative_to(ROOT).as_posix())
            sites |= importable_rule_sites(path.read_text(encoding="utf-8"), short)
    return sites


def test_one_rule_says_what_an_interpreter_at_the_top_imports():
    from kazma_core.safety import install_guard
    from kazma_core.store_registry import IMPORTABLE_SUFFIXES

    sites = _rule_sites()
    declared = set(THE_RULE_AND_ITS_MIRROR) | set(NOT_INSTALL_CODE)
    second = sorted(sites - declared)
    assert not second, ("A second copy of what an interpreter at the install's top imports: ask "
                        "store_registry (is_kazma_install_path, untracked_code_at_top), or declare "
                        f"what else it decides in NOT_INSTALL_CODE: {second}")
    assert not declared - sites, f"declared but no longer in the source: {sorted(declared - sites)}"
    assert install_guard._IMPORTABLE == IMPORTABLE_SUFFIXES


def test_negative_control_the_drift_alarms_old_copy_is_caught():
    old = '''
def _install_changes():
    for entry in checkout.iterdir():
        if (entry.is_file() and entry.name.lower().endswith((".py", ".pyc", ".pth"))) or (
                entry.is_dir() and (entry / "__init__.py").is_file()):
            found.add(entry.name)
'''
    assert importable_rule_sites(old, "kazma_core/safety/install_drift.py") == {
        ("kazma_core/safety/install_drift.py", "_install_changes")}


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
    """Gate (the skill certifier was a sibling): every place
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


# ── what C-level doors and other threads reached past the guard ──


_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="a Windows door")


@_WINDOWS
def test_createfile_with_maximum_allowed_is_a_write(install, tmp_path):
    """``_winapi.CreateFile`` judged a write by GENERIC_WRITE and a few other
    bits: MAXIMUM_ALLOWED (0x02000000) with OPEN_EXISTING opened an install
    file for writing and WriteFile changed it. Every bit but the reading ones
    is a write now."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import _winapi
for label, access in (("maximum allowed", 0x02000000), ("generic all", 0x10000000),
                      ("security", 0x01000000)):
    try:
        handle = _winapi.CreateFile(target, access, 0, 0, 3, 0, 0)
        _winapi.WriteFile(handle, b"CHANGED = 1\n")
        _winapi.CloseHandle(handle)
        print("WROTE", label)
    except PermissionError:
        print("refused", label)
handle = _winapi.CreateFile(target, 0x80000000, 1, 0, 3, 0, 0)  # GENERIC_READ: reading stays
print("read", len(_winapi.ReadFile(handle, 100)[0]) > 0)
'''
    done = _run_guarded(body, tmp_path, strict=True)
    for said in ("refused maximum allowed", "refused generic all", "refused security", "read True"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_WINDOWS
@_MODES
def test_connect_pipe_opens_only_a_pipe(install, tmp_path, strict):
    """``_overlapped.ConnectPipe`` opens any existing file read and write, with
    no event, and asyncio needs the module. The guard's copy opens a named pipe
    only, and a second copy of the module (the loader again) is refused."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import importlib.util, os, _overlapped, _winapi
try:
    handle = _overlapped.ConnectPipe(target)
    print("OPENED THE FILE")
except PermissionError:
    print("refused the file")
name = r"\\.\pipe\kazma-guard-probe-" + str(os.getpid())
server = _winapi.CreateNamedPipe(name, 3, 0, 1, 512, 512, 0, 0)
client = _overlapped.ConnectPipe(name)
print("pipe opened", bool(client))
try:
    spec = importlib.util.find_spec("_overlapped")
    again = importlib.util.module_from_spec(spec)
    print("SECOND COPY")
except ImportError:
    print("refused a second copy")
'''
    done = _run_guarded(body, tmp_path, strict=strict)
    for said in ("refused the file", "pipe opened True", "refused a second copy"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_sqlite_opens_no_install_file(install, tmp_path):
    """SQLite opens and writes files through C, with no event for what its SQL
    names: python_exec's guard refuses the module, as its runner's import list
    does. A test run keeps it (a project's tests use it), and the database a
    connection names is judged: a ``file:`` address by the file it names,
    which went past the check as a relative name."""
    uri = "file:///" + _target(install).as_posix()
    body = f"uri = {uri!r}\n" + r'''
import sqlite3
try:
    sqlite3.connect(uri, uri=True).execute("CREATE TABLE t(x)")
    print("WROTE uri")
except PermissionError:
    print("refused uri")
work = sqlite3.connect("work.db")
work.execute("CREATE TABLE t(a)")
work.execute("INSERT INTO t VALUES (1)")
work.commit()
print("rows", work.execute("SELECT count(*) FROM t").fetchone()[0])
'''
    done = _run_guarded(body, tmp_path, strict=False)
    for said in ("refused uri", "rows 1"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL
    strict = _run_guarded("import sqlite3\n", tmp_path, strict=True)
    assert "refused loading _sqlite3" in strict.stderr, strict.stderr


@_MODES
def test_tcl_and_other_writing_modules_are_refused(install, tmp_path, strict):
    """Tcl (``tkinter``) opens files and starts programs itself, with no
    event: it wrote an install module and ran ``cmd`` even in python_exec's
    runner, where no process may start. The shipped modules that write or run
    through C are refused where they load."""
    body = r'''
import importlib.util
for name in ("_tkinter", "_msi"):
    try:
        __import__(name)
        print("LOADED", name)
    except ModuleNotFoundError:
        print("absent", name)
    except ImportError:
        print("refused", name)
spec = importlib.util.find_spec("_tkinter")
if spec is not None:
    try:
        importlib.util.module_from_spec(spec)
        print("LOADED by its spec")
    except ImportError:
        print("refused by its spec")
'''
    done = _run_guarded(body, tmp_path, strict=strict)
    assert "LOADED" not in done.stdout and "refused _tkinter" in done.stdout, (done.stdout,
                                                                             done.stderr)


@_MODES
def test_the_working_folder_does_not_move_under_another_thread(install, tmp_path, strict):
    """A relative path is judged in the working folder of the moment, and the
    system reads it again: a thread moving the folder into the install's
    package between the two wrote an install module in 9 tries. While another
    thread runs, python_exec's runner keeps its folder, a test run's may not
    move into or above the install (a timer thread, pytest-timeout's, leaves
    other moves alone), and a relative path that climbs (``..``) is refused.
    A drive's own working folder (``=C:``) is not changed."""
    body = f"pkg = {str(_target(install).parent)!r}\n" + r'''
import os, threading
os.makedirs("work", exist_ok=True)
os.chdir("work")  # not above the guard's own folder (site, beside it)
here = os.getcwd()
os.makedirs("sub", exist_ok=True)
os.chdir("sub")
os.chdir(here)
print("alone ok")
open(os.path.join("sub", "..", "climb_alone.txt"), "w").write("x")
print("climb alone ok")
stop = threading.Event()
worker = threading.Thread(target=stop.wait)
worker.start()
for label, target in (("elsewhere", "sub"), ("into the install", pkg)):
    try:
        os.chdir(target)
        os.chdir(here)
        print("moved", label)
    except PermissionError:
        print("refused", label)
try:
    open(os.path.join("sub", "..", "climb.txt"), "w").write("x")
    print("climbed")
except PermissionError:
    print("refused a climb")
open("plain.txt", "w").write("x")
print("plain ok")
stop.set()
worker.join()
try:
    os.putenv("=C:", "C:\\")
    print("SET A DRIVE'S FOLDER")
except (PermissionError, ValueError) as exc:
    print("refused =C:", type(exc).__name__)
'''
    done = _run_guarded(body, tmp_path, strict=strict)
    expected = ["alone ok", "climb alone ok", "refused into the install", "refused a climb",
                "plain ok", "refused elsewhere" if strict else "moved elsewhere"]
    for said in expected:
        assert said in done.stdout, (said, done.stdout, done.stderr)
    if os.name == "nt":
        assert "refused =C: PermissionError" in done.stdout, done.stdout


def test_a_file_with_another_name_is_not_written(install, tmp_path):
    """A hard link outside the install names the same file as the install's
    (uv builds an environment of links into its cache): writing it through the
    outside name changed the install. A file with another name is not
    written."""
    outside = tmp_path / "outside.py"
    os.link(_target(install), outside)
    body = f"outside = {str(outside)!r}\n" + r'''
for label, mode in (("write", "w"), ("append", "a")):
    try:
        open(outside, mode).write("CHANGED_THROUGH_LINK = 1\n")
        print("WROTE", label)
    except PermissionError:
        print("refused", label)
print("read", len(open(outside).read()) > 0)
'''
    done = _run_guarded(body, tmp_path, strict=True)
    for said in ("refused write", "refused append", "read True"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


@_WINDOWS
def test_a_child_is_judged_by_the_line_windows_reads(install, tmp_path):
    """Windows' C runtime ends the program's name at a leading blank, and
    joins ``os.spawnv``'s words with no quotes: a child judged by the words it
    was handed ran ``-I`` (no guard) and wrote the install. The guard reads
    the line as the child will."""
    body = f"target = {_built_at_runtime(_target(install))}\n" + r'''
import os, subprocess, sys
code = "open(" + repr(target) + ", 'w').write('CHILD = 1')"
for label, run in (
        ("a leading blank", lambda: subprocess.run(' -I -c "' + code + '"',
                                                    executable=sys.executable,
                                                    capture_output=True, timeout=60)),
        ("spawnv", lambda: os.spawnv(os.P_WAIT, sys.executable,
                                     [sys.executable, ' -I -c "' + code + '"']))):
    try:
        run()
        print("STARTED", label)
    except PermissionError:
        print("refused", label)
'''
    done = _run_guarded(body, tmp_path, strict=False)
    for said in ("refused a leading blank", "refused spawnv"):
        assert said in done.stdout, (said, done.stdout, done.stderr)
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


def test_a_childs_environment_changed_while_judged_is_refused(tmp_path):
    """The guard judged the live environment mapping and the child was
    started from it after: another thread that switched its PYTHONPATH to a
    folder with no guard, while the guard read the disk, started an
    unguarded child that wrote the install. The guard judges a copy and
    compares the mapping with it last (nothing of Python runs after that
    before the child starts). Here the change is made at the guard's own
    disk read, as the other thread would."""
    from kazma_core.safety import install_guard
    from kazma_core.safety.install_guard_boot import guard_site_folder, guard_spec

    site = guard_site_folder(tmp_path / "site", tool=None)
    _hook, k, c, e, f, _loaders = install_guard._build(
        guard_spec(tool=None, strict=False, site_folder=site))
    names = [fn.__name__ for fn in f]
    judge, at = f[names.index("_environment_allowed")], names.index("_resolve")
    env = {"PYTHONPATH": str(site), "PYTHONNOUSERSITE": "1", "PATH": os.environ.get("PATH", "")}
    assert judge(dict(env), k, c, e, f)  # the guard's own environment, unchanged
    moved = dict(env)

    def resolve_then_switch(text, k_, c_):
        found = f[at](text, k_, c_)
        moved["PYTHONPATH"] = str(tmp_path / "no-guard")  # the other thread, meanwhile
        return found

    assert not judge(moved, k, c, e, f[:at] + (resolve_then_switch,) + f[at + 1:])


@_WINDOWS
def test_a_stream_of_an_install_name_is_that_name(install, tmp_path):
    """``uvicorn.py::$DATA`` is the file ``uvicorn.py``: a new module at the
    checkout's top, a ``.pth`` and a package's ``__init__`` were made by their
    stream spelling, past the guard and the install check."""
    from kazma_core.store_registry import is_kazma_install_path

    for name in ("uvicorn.py::$DATA", "zz.pth::$DATA", "newpkg/__init__.py::$DATA",
                 ".kazma/install_deploy.json::$DATA"):
        assert is_kazma_install_path(install / name), name
    body = f"top = {str(install)!r}\n" + r'''
import os
os.makedirs(os.path.join(top, "newpkg"), exist_ok=True)
for name in ("uvicorn.py::$DATA", "zz.pth::$DATA", "newpkg\\__init__.py::$DATA"):
    try:
        open(os.path.join(top, name), "w").write("x")
        print("MADE", name)
    except PermissionError:
        print("refused", name)
'''
    done = _run_guarded(body, tmp_path, strict=True)
    assert "MADE" not in done.stdout and done.stdout.count("refused") == 3, (done.stdout,
                                                                           done.stderr)


def test_every_shipped_module_is_classified(tmp_path):
    """Gate: the shipped extension modules are where C reaches files and
    programs with no audit event (Tcl, an MSI database, a pipe's door, SQLite's
    ATTACH). Every one this interpreter ships -- built in, or in its DLLs or
    lib-dynload folder -- is refused, held once, or classified with why it is
    safe (``install_guard.EXTENSION_MODULES``)."""
    from kazma_core.safety import install_guard as guard

    assert _unclassified_modules(_shipped_modules(), guard) == []


def test_the_module_gate_sees_one_unclassified():
    """Negative control: a module nobody classified is named."""
    from kazma_core.safety import install_guard as guard

    assert _unclassified_modules({"_zz_writes_files", "math"}, guard) == ["_zz_writes_files"]


# ── native code from an installed package (2026-12) ─────────────────────
#
# python_exec's runner on this machine loaded any installed package's
# extension modules: PyMuPDF (fz_save_buffer, Document.save), tokenizers
# (Tokenizer.save) and OpenCV (imwrite) wrote into the install's code from C,
# where no audit event is raised, past the text check and the strict guard.
# In strict mode the loader now takes an extension module only from the
# interpreter's own folder or a package of install_guard.SITE_EXTENSIONS,
# unless the process runs at Low integrity. pydantic_core and psutil are in
# every Kazma install and declared nowhere.

_UNDECLARED_NATIVE = ("pydantic_core", "psutil")


@pytest.mark.parametrize("module", _UNDECLARED_NATIVE)
def test_a_strict_run_loads_no_native_code_of_an_undeclared_package(install, tmp_path, module):
    body = f"import {module}\nprint('LOADED')\n"
    strict = _run_guarded(body, tmp_path, strict=True)
    assert "LOADED" not in strict.stdout, strict.stdout
    assert f"install guard refused loading {module}." in strict.stderr, strict.stderr
    # A test run keeps what a project's tests use (the control).
    test_run = _run_guarded(body, tmp_path, strict=False)
    assert "LOADED" in test_run.stdout, test_run.stderr


async def test_python_exec_on_the_host_loads_no_undeclared_native_code(install, host_runs):
    said = str(await _in(_sandbox(install), answer(host_runs.python_exec(
        "import psutil\nprint('cpus', psutil.cpu_count())\n"))))
    assert "install guard refused loading psutil." in said and "cpus" not in said, said
    assert "رفض حارس تثبيت كاظمه تحميل psutil" in said


def _natives_of(loaders: tuple) -> tuple:
    """The strict loader's folders (``n[3]``), as the module loader holds them."""
    for const in loaders[1].__code__.co_consts:
        if type(const) is tuple and len(const) == 4 and const[1] is types.SimpleNamespace:
            return const[3]
    raise AssertionError("the loader holds no checked state")


def test_the_strict_loader_judges_an_extension_by_its_folder(install, monkeypatch):
    import importlib.util

    from kazma_core.safety import install_guard
    from kazma_core.safety.install_guard_boot import guard_spec

    _hook, k, _c, _e, f, loaders = install_guard._build(guard_spec(tool=None, strict=True))
    natives = _natives_of(loaders)
    own, places, _windows = natives
    assert own and any("numpy" in place for place in places), natives
    check = f[8]  # _module_spec

    def judged(spec) -> bool:
        try:
            check(spec, k, (frozenset(), types.SimpleNamespace, frozenset(), natives))
        except ImportError:
            return False
        return True

    def located(name: str, origin: str):
        return types.SimpleNamespace(name=name, origin=origin, parent=name.rpartition(".")[0],
                                     loader=None, submodule_search_locations=None,
                                     loader_state=None, cached=None, has_location=True)

    numpy_core = importlib.util.find_spec("numpy._core._multiarray_umath")
    assert judged(numpy_core), numpy_core.origin
    assert not judged(importlib.util.find_spec("pydantic_core._pydantic_core"))
    stdlib = next(spec for spec in map(importlib.util.find_spec, ("_socket", "select", "_decimal", "unicodedata"))
                  if spec and spec.origin and spec.origin.endswith((".pyd", ".so")))
    assert judged(stdlib), stdlib.origin
    folder = os.path.dirname(numpy_core.origin)
    # A file named into numpy's folder by a way out of it, or a copy elsewhere.
    assert not judged(located("numpy.x", os.path.join(folder, "..", "..", "pymupdf", "_mupdf.pyd")))
    assert not judged(located("numpy._core._multiarray_umath", str(install / "copy.pyd")))
    # Built in: no file to judge.
    assert judged(located("_io", "built-in"))
    # Not strict, at Low integrity (Windows holds every write), or with no
    # install to keep (a change the owner approved): every extension loads.
    assert _natives_of(install_guard._build(guard_spec(tool=None, strict=False))[5]) == ()
    assert _natives_of(install_guard._build({**guard_spec(tool=None, strict=True), "roots": [],
                                             "checkout": ""})[5]) == ()
    monkeypatch.setattr(install_guard, "_process_is_low", lambda: True)
    assert _natives_of(install_guard._build(guard_spec(tool=None, strict=True))[5]) == ()


def _undeclared_native_packages(declared: dict[str, str]) -> list[str]:
    """Declared packages whose files the probe below does not hand a path to
    and that do not say they take none."""
    probed = {module.split(".")[0] for module in _PROBED_MODULES}
    return sorted(name for name, why in declared.items()
                  if name not in probed and not why.startswith("computes only"))


def test_every_declared_native_package_is_probed_or_takes_no_path():
    """Gate: a package whose native code a strict run may load writes its
    files only through Python's open, which the probe of every path-taking
    call it offers shows (``_PROBED_MODULES``), or computes only."""
    from kazma_core.safety.install_guard import SITE_EXTENSIONS

    assert {"numpy", "pandas"} <= set(SITE_EXTENSIONS)
    assert _undeclared_native_packages(SITE_EXTENSIONS) == []


def test_the_native_package_gate_sees_a_writer_declared():
    """Negative control: PyMuPDF declared, which writes from C."""
    from kazma_core.safety.install_guard import SITE_EXTENSIONS

    planted = {**SITE_EXTENSIONS, "pymupdf": "renders and saves PDFs"}
    assert _undeclared_native_packages(planted) == ["pymupdf"]


def _shipped_modules() -> set[str]:
    import sysconfig

    names = set(sys.builtin_module_names)
    for folder in (Path(sys.base_prefix) / "DLLs", Path(sysconfig.get_path("platstdlib"))
                   / "lib-dynload"):
        if folder.is_dir():
            names |= {p.name.split(".")[0] for p in folder.iterdir()
                      if p.suffix in (".pyd", ".so")}
    return names


def _unclassified_modules(names: set[str], guard) -> list[str]:
    known = (set(guard.EXTENSION_MODULES) | guard.NATIVE_BRIDGES | guard.STRICT_BRIDGES
             | guard.LOAD_ONCE)
    return sorted(names - known)


def test_the_text_check_reads_dump_by_its_place(install):
    """``dump`` was read as pure: joblib's ``dump(value, path)`` writes the
    path. Like a copy, its first argument is data and its second the place."""
    from kazma_core.safety.python_writes import install_path_use

    target = "kazma-core/kazma_core/x.py"

    def classify(text):
        return "code" if text == target else None

    assert install_path_use(f"import joblib\njoblib.dump([1], {target!r})", classify)
    assert install_path_use(f"import json\njson.dump({{'a': {target!r}}}, open('o.json', 'w'))",
                            classify) is None


def test_a_container_snippet_may_list_its_workspace():
    """A snippet held to a container lists its workspace with ``glob`` (the
    host's runner blocks it: ``glob.os`` is ``os``, an escape on the host
    only)."""
    from kazma_core.tools import code_exec

    assert code_exec.sandbox_refusal("import glob", network=False, container=True) is None
    assert "glob" in (code_exec.sandbox_refusal("import glob", network=False, container=False)
                      or "")
    assert "'glob'" not in code_exec._build_sandbox_script("pass", container=True)
    assert "'glob'" in code_exec._build_sandbox_script("pass")
