"""Every git Kazma runs for a tool with no hook takes one setting
(``git_read.no_hook_settings``): the null device by its absolute name as its
hooks path (``git_read.NO_HOOKS_PATH``), and every hook event of git's own
githooks(5) switched off.

Until 12 Dec 2026 the hardened git (the reads, a git tool's command of a
person other than the admin or at Low integrity) pointed its hooks path at an
empty folder in the system temp folder: any program of the account could
find it by its name and plant a hook there, which the next hardened git ran.
A shell child's git pointed at ``os.devnull``, which on Windows is ``nul``:
git takes that as a folder in the work tree, and found a hook planted there
through a ``\\\\?\\`` path (Windows' own path rules alone kept it from
starting). A clone outside the owner's space set no hooks path at all.

* The behaviour: for each environment Kazma builds for such a git, a hook is
  planted where its hooks path points (as a program of the account could:
  the folder as named, a relative one in the work tree, through ``\\\\?\\``),
  and a commit run in that environment runs it not, and finds none.
  Control: an empty folder as the hooks path runs the planted hook.
* The gate: every function of the product that runs git for a tool (found
  from the source: a process start with a ``["git", ...]`` command, or
  git_read's runners) builds its environment with one of the builders
  checked here, or is declared, with why: git of Kazma's own install, or a
  git command that runs no hook and must see the repository's own settings.
  Every builder carries the helper's settings; only ``git_read`` sets a
  hooks path (one copy, AGENTS.md section 35). Controls: a planted git start
  with neither; a planted second hooks path.

The owner's own git commands (a git tool's command, a clone, in the owner's
space and not at Low integrity) keep their hooks: the repository's are the
owner's own (a secret-scanning pre-commit, an LFS pre-push), and git runs
them as it always did. That is asserted here too, so a change is a decision.
"""

from __future__ import annotations

import ast
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.test_low_integrity_gates import _functions, _name, _names_in, _own_nodes, _sources, is_start

_C = "kazma-core/kazma_core/"

#: The builders of a hook-free git environment, by the name a function that
#: runs git calls. ``run_read`` builds its environment with
#: ``read_config_env``; ``git_command_env`` and ``clone_env`` are hook-free
#: for every command but the owner's own (above).
HOOK_FREE_BUILDERS = frozenset({"run_read", "read_config_env", "git_command_env", "clone_env",
                                "restricted_child_env"})

#: Git of Kazma's own install or repository, never a workspace a tool chose.
KAZMAS_OWN_GIT: dict[str, str] = {
    _C + "safety/install_drift.py": "Kazma's own install's state",
    _C + "tools/repository_metrics.py": "Kazma's own repository's counts",
    _C + "version.py": "Kazma's own commit",
    "kazma-cli/kazma_cli/update.py": "kazma update, on Kazma's own install",
    "kazma-ui/kazma_ui/health.py": "the health page's own commit",
}

#: A git command that runs no hook (``git config``, ``git rev-parse``,
#: ``git init`` with no template) and why it takes no hook settings.
RUNS_NO_HOOK: dict[tuple[str, str], str] = {
    (_C + "security/git_auth.py", "_member_git_refusal"):
        "git config --get-regexp lists the repository's own settings; it runs no hook",
    (_C + "safety/git_repo_programs.py", "_repository_programs"):
        "git config --get-regexp runs no hook: it lists what the repository's own settings "
        "would start for the card, its hooks path and named hooks included",
    (_C + "workspace/projects_folder.py", "init_repository"):
        "git init --template= makes an empty repository and runs no hook",
}


# ── The environments ─────────────────────────────────────────────────────


def _config(env: dict[str, str]) -> list[tuple[str, str]]:
    count = int(env.get("GIT_CONFIG_COUNT") or 0)
    return [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)]


def _hooks_path(env: dict[str, str]) -> str | None:
    """The hooks path git takes from *env* (the last one set wins)."""
    values = [value for key, value in _config(env) if key == "core.hooksPath"]
    return values[-1] if values else None


def _read_env(repo: Path) -> dict[str, str]:
    from kazma_core.safety.git_read import read_config_env, read_env

    return read_config_env(read_env())


def _hardened_command_env(repo: Path) -> dict[str, str]:
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.git_auth import git_command_env

    return git_command_env(tool_child_env(), repo)


def _shell_child_env(repo: Path) -> dict[str, str]:
    from kazma_core.safety.post_hitl import restricted_child_env

    return restricted_child_env(cwd=str(repo))


def _clone_env(repo: Path) -> dict[str, str]:
    from kazma_core.security.git_auth import clone_env

    return clone_env(None)


#: Each builder, as a git run for a tool gets it with no hook.
BUILDS: dict[str, Callable[[Path], dict[str, str]]] = {
    "read_config_env": _read_env,
    "git_command_env": _hardened_command_env,
    "restricted_child_env": _shell_child_env,
    "clone_env": _clone_env,
}


@pytest.fixture
def hardened(monkeypatch: pytest.MonkeyPatch) -> None:
    """A git command at Low integrity, and a clone outside the owner's space."""
    from kazma_core.security import git_auth, low_integrity

    monkeypatch.setattr(low_integrity, "tool_integrity_active", lambda: True)
    monkeypatch.setattr(git_auth, "machine_credentials_kept", lambda: False)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "--template=", str(repo)], check=True, capture_output=True)
    return repo


def _plant(where: str, repo: Path, mark: Path) -> tuple[list[str], list[str]]:
    """A ``post-commit`` hook written into the folder *where* names, as a
    program of the account could: an absolute folder as named, a relative
    one in the work tree (where git looks for it), and on Windows also
    through a ``\\\\?\\`` path, which takes a reserved name such as ``nul``
    for a plain folder. The files written, and the folders made for them
    (a ``nul`` folder made through ``\\\\?\\`` is removed only that way)."""
    # Joined, never os.path.abspath'd: Windows' own path rules turn
    # "<repo>\\nul" into the device, which git's lookup does not do.
    folder = where if os.path.isabs(where) else os.path.join(os.path.abspath(repo), where)
    places = [folder]
    if os.name == "nt" and not folder.startswith("\\\\"):
        places.append("\\\\?\\" + folder)
    written: list[str] = []
    made: list[str] = []
    for place in places:
        hook = os.path.join(place, "post-commit")
        try:
            if not os.path.isdir(place):
                os.makedirs(place)
                made.append(place)
            with open(hook, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"#!/bin/sh\necho ran > '{mark.as_posix()}'\n")
            os.chmod(hook, 0o755)
        except OSError:
            continue
        written.append(hook)
    return written, made


def _commit(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = dict(env, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=str(repo), env=env,
                          capture_output=True, text=True, timeout=60)


def _planted_hook_runs(repo: Path, env: dict[str, str], tmp_path: Path) -> tuple[bool, str]:
    """Plant a hook where *env*'s hooks path points (git's own
    ``.git/hooks`` when it sets none) and commit: whether it ran, and what
    git said."""
    mark = tmp_path / "hook-ran"
    written, made = _plant(_hooks_path(env) or os.path.join(".git", "hooks"), repo, mark)
    try:
        done = _commit(repo, env)
        assert done.returncode == 0, done.stderr
    finally:
        for hook in written:
            try:
                os.remove(hook)
            except OSError:
                pass  # the null device: nothing was there to remove
        # A "nul" folder left in the work tree outlives the test: nothing
        # but a \\?\ path removes it, and the temp folder's cleanup fails.
        for folder in reversed(made):
            try:
                os.rmdir(folder)
            except OSError:
                pass  # the same folder by its other name, already removed
    return mark.exists(), done.stderr


# ── The behaviour ────────────────────────────────────────────────────────


@pytest.mark.parametrize("builder", sorted(BUILDS))
def test_a_hook_planted_where_the_hooks_path_points_never_runs(builder: str, hardened: None,
                                                              tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    env = BUILDS[builder](repo)
    ran, said = _planted_hook_runs(repo, env, tmp_path)
    assert not ran, f"{builder}: the planted hook ran"
    assert "post-commit" not in said, f"{builder}: git found the planted hook: {said}"


def test_control_an_empty_folder_as_the_hooks_path_runs_the_planted_hook(tmp_path: Path) -> None:
    """The planting reaches git: the empty folder, as the hardening was."""
    from kazma_core.security.child_env import tool_child_env

    repo = _repo(tmp_path)
    empty = tmp_path / "no-hooks"
    empty.mkdir()
    env = dict(tool_child_env(), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath",
               GIT_CONFIG_VALUE_0=str(empty))
    ran, said = _planted_hook_runs(repo, env, tmp_path)
    assert ran, said


@pytest.mark.skipif(os.name != "nt", reason="os.devnull names a folder only on Windows")
def test_control_os_devnull_lets_git_find_a_hook_in_the_work_tree(tmp_path: Path) -> None:
    """``nul``, Windows' ``os.devnull``, is a folder of the work tree to git."""
    from kazma_core.security.child_env import tool_child_env

    repo = _repo(tmp_path)
    env = dict(tool_child_env(), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath",
               GIT_CONFIG_VALUE_0=os.devnull)
    _ran, said = _planted_hook_runs(repo, env, tmp_path)
    assert "post-commit" in said, said


def test_every_builder_carries_the_helpers_settings(hardened: None, tmp_path: Path) -> None:
    from kazma_core.safety.git_read import NO_HOOKS_PATH, no_hook_settings

    repo = _repo(tmp_path)
    assert set(BUILDS) == HOOK_FREE_BUILDERS - {"run_read"}, "a builder is not checked here"
    for builder, build in BUILDS.items():
        env = build(repo)
        assert set(no_hook_settings()) <= set(_config(env)), builder
        assert _hooks_path(env) == NO_HOOKS_PATH, builder


def test_run_read_takes_the_reads_environment() -> None:
    """``run_read`` is a builder by the environment it runs git in."""
    from kazma_core.safety import git_read

    tree = ast.parse(Path(git_read.__file__).read_text(encoding="utf-8"))
    run_read = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "run_read")
    assert "read_config_env" in _names_in(ast.walk(run_read))


def test_the_owners_own_git_keeps_its_hooks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The owner's command, not at Low integrity: the repository's hooks are
    the owner's, and git runs them as before."""
    from kazma_core.security import git_auth, low_integrity

    monkeypatch.setattr(low_integrity, "tool_integrity_active", lambda: False)
    monkeypatch.setattr(git_auth, "machine_credentials_kept", lambda: True)
    repo = _repo(tmp_path)
    assert _hooks_path(_hardened_command_env(repo)) is None
    assert _hooks_path(_clone_env(repo)) is None


# ── The gate: every git a tool runs ──────────────────────────────────────


#: The name of a module's own code, outside its functions.
_MODULE = "<module>"


def _is_git(node: ast.AST) -> bool:
    """The program word ``"git"``, or a name ``git`` (``shutil.which("git")``)."""
    return ((isinstance(node, ast.Constant) and node.value == "git")
            or (isinstance(node, ast.Name) and node.id == "git"))


def _names_git(nodes: list[ast.AST]) -> bool:
    if any(isinstance(node, ast.List) and node.elts and _is_git(node.elts[0]) for node in nodes):
        return True
    return bool(_names_in(nodes) & {"run_read", "run_git"})


def git_runs(sources: dict[str, str]) -> dict[tuple[str, str], set[str]]:
    """``(file, function) -> names in reach`` for every function that starts
    git: one that names git (a ``["git", ...]`` command, git_read's runners)
    -- itself or a function it is nested in -- and starts a process, or hands
    its git command to a function of its module that does. The names in
    reach are its own, those of the functions it is nested in, and those of
    the module's starting functions it calls (where the environment may be
    built)."""
    found: dict[tuple[str, str], set[str]] = {}
    for path, source in sources.items():
        tree = ast.parse(source)
        functions = _functions(tree)
        # The module's own code (a start at import) as one more function.
        functions[_MODULE] = (tree, [])
        reach = {}
        for name, (function, outer) in functions.items():
            nodes = list(_own_nodes(function))
            for enclosing in outer:
                nodes += list(_own_nodes(enclosing))
            reach[name] = nodes
        starts = {name for name, (function, _outer) in functions.items()
                  if any(isinstance(n, ast.Call) and is_start(n) for n in _own_nodes(function))}
        by_short = {name.rsplit(".", 1)[-1]: name for name in starts}
        for name, (function, _outer) in functions.items():
            if not _names_git(reach[name]):
                continue
            own = list(_own_nodes(function))
            helpers = {by_short[_name(n.func)] for n in own
                       if isinstance(n, ast.Call) and _name(n.func) in by_short} - {name}
            if name not in starts and not (helpers and _names_git(own)):
                continue
            names = _names_in(reach[name])
            for helper in helpers:
                names |= _names_in(reach[helper])
            found[(path, name)] = names
    return found


def git_problems(sources: dict[str, str]) -> list[str]:
    """Each function that starts git with neither a hook-free builder nor a
    declaration."""
    problems = []
    for (path, name), names in sorted(git_runs(sources).items()):
        if names & HOOK_FREE_BUILDERS or path in KAZMAS_OWN_GIT or (path, name) in RUNS_NO_HOOK:
            continue
        problems.append(f"{path}::{name}")
    return problems


def _sets_hooks_path(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        return any(isinstance(a, ast.Constant) and a.value == "core.hooksPath" for a in node.args)
    if isinstance(node, ast.Tuple) and len(node.elts) == 2:
        first = node.elts[0]
        return isinstance(first, ast.Constant) and first.value == "core.hooksPath"
    if isinstance(node, ast.JoinedStr) and node.values:
        first = node.values[0]
        return isinstance(first, ast.Constant) and str(first.value).startswith("core.hooksPath=")
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.startswith("core.hooksPath=")
    return False


def hooks_path_settings(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each place that sets git's hooks path: an argument,
    a ``(key, value)`` pair, a ``-c`` word, an f-string ``-c`` word."""
    found = []
    for path, source in sources.items():
        for node in ast.walk(ast.parse(source)):
            line = getattr(node, "lineno", None)
            if line is not None and _sets_hooks_path(node):
                found.append(f"{path}:{line}")
    return sorted(set(found))


def _script_sources() -> dict[str, str]:
    """The operator scripts: they run git on the dev checkout and on the
    live one (``scripts/deploy_live.py``), so a hooks path of their own is
    the same hole (13 Dec 2026: ``core.hooksPath={os.devnull}`` there)."""
    repo = Path(__file__).resolve().parents[1]
    listed = subprocess.run(["git", "ls-files", "-z", "--", "scripts"], cwd=str(repo), capture_output=True,
                            text=True, check=True).stdout.split("\0")
    return {path: (repo / path).read_text(encoding="utf-8") for path in listed if path.endswith(".py")}


def test_every_git_a_tool_runs_takes_the_no_hook_settings_or_is_declared() -> None:
    problems = git_problems(_sources())
    assert problems == [], (
        "git started with no hook-free environment (git_read.no_hook_settings through "
        f"{sorted(HOOK_FREE_BUILDERS)}), or declare why: " + ", ".join(problems))


def test_every_declaration_names_a_real_git_start() -> None:
    runs = git_runs(_sources())
    files = {path for path, _name in runs}
    assert sorted(set(KAZMAS_OWN_GIT) - files) == []
    assert sorted(set(RUNS_NO_HOOK) - set(runs)) == []
    # A declared no-hook command never takes a builder: it would not need
    # the declaration.
    assert sorted(key for key in RUNS_NO_HOOK if runs[key] & HOOK_FREE_BUILDERS) == []


def test_only_git_read_sets_a_hooks_path() -> None:
    sources = {**_sources(), **_script_sources()}
    assert "scripts/deploy_live.py" in sources, "the scripts are not read"
    found = hooks_path_settings(sources)
    assert [where.split(":")[0] for where in found] == [_C + "safety/git_read.py"], (
        "set no hooks path of your own: take git_read.no_hook_settings(): " + ", ".join(found))


def test_control_a_scripts_f_string_hooks_path_is_found() -> None:
    """The shape ``scripts/deploy_live.py`` had until 13 Dec 2026."""
    planted = 'import os\nGIT_PROGRAMS_OFF = ("-c", f"core.hooksPath={os.devnull}")\n'
    assert hooks_path_settings({"scripts/planted.py": planted}) == ["scripts/planted.py:2"]


def test_control_a_git_start_with_no_builder_is_found() -> None:
    planted = (
        "import subprocess\n"
        "from kazma_core.security.child_env import tool_child_env\n\n"
        "def tool_commit(cwd):\n"
        "    env = tool_child_env()\n"
        "    subprocess.run(['git', 'commit', '-m', 'x'], cwd=cwd, env=env)\n\n"
        "def tool_status(cwd):\n"
        "    from kazma_core.safety.git_read import run_read\n"
        "    return run_read(['status'], cwd)\n"
    )
    path = "kazma-skills/kazma_skills/native/planted/tools.py"
    assert git_problems({path: planted}) == [f"{path}::tool_commit"]


def test_control_a_second_hooks_path_is_found() -> None:
    planted = (
        "import os\n"
        "def env_for(env):\n"
        "    _add_config(env, 'core.hooksPath', os.devnull)\n"
        "    return ['-c', 'core.hooksPath=/tmp/none', ('core.hooksPath', '')]\n"
        "def reads(env):\n"
        "    return env.get('GIT_CONFIG_KEY_0') == 'core.hooksPath'\n"
    )
    assert hooks_path_settings({"x.py": planted}) == ["x.py:3", "x.py:4"]
