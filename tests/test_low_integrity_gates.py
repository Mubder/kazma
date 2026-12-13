"""Gate: every process Kazma starts is classified for tools at Low integrity
(``security/low_integrity``).

Kazma's tools may run at Windows' Low integrity level, and then write the
workspaces, the projects folder and the tool home. Windows refuses them
every write up, but a process Kazma's server starts at its own level
(Medium) that reads those folders can be steered by what a Low process
planted there: a git hook or filter, an ``.npmrc``, a junction (review of
the trial, 2 Dec 2026, H1: the Workspace page's ``git status`` ran a planted
clean filter; the admin's ``git_commit`` ran a planted hook). The first gate
found starts only by the install guard's marks and could not see that class.

This one reads every product module git lists, finds every function that
starts a process (``subprocess``, ``asyncio.create_subprocess_*``, the
process budget, ``run_off_loop``, git_read's runners), and requires each to
be one of:

* a runner (``low_integrity.RUNNERS``), whose process start takes the
  command :func:`low_command` returned (assigned
  once, before any start, and passed as the start's command, or returned);
* hardened git: the function (or one it is nested in) runs git through
  ``safety/git_read`` or ``security/git_auth.git_command_env``;
* a hand-off to a runner, a process primitive whose callers are classified,
  or a start declared below as touching a workspace safely, each with why;
* declared as reaching no workspace, by module or function, with why -- and
  then it may name no workspace source (``_get_workspace``,
  ``resolve_active_root``, a projects folder, a working folder ...).

A new start fails here until it is one of these. Controls: a planted start
of git in a workspace; a planted function declared "no workspace" that reads
one; each real runner with its ``low_command`` line taken out and with its
result left unused.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest
from kazma_core.security.low_integrity import RUNNERS

REPO = Path(__file__).resolve().parents[1]
PRODUCT = re.compile(r"kazma-(core|ui|gateway|tui|cli|skills)/kazma_[a-z]+/.+\.py$")
_SUBPROCESS_ATTRS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
#: Names that start a process however they are reached.
_STARTERS = frozenset({"Popen", "create_subprocess_exec", "create_subprocess_shell", "run_bounded",
                       "run_bounded_async", "run_off_loop", "start_process_async", "_start_process",
                       "run_git", "run_read"})
#: A function, or one it is nested in, naming one of these runs hardened git.
_HARDENED = frozenset({"run_read", "run_git", "read_config_env", "read_env", "git_command_env",
                       "get_commit_env"})
#: Where a workspace (a folder Low tools may write) comes from.
_WORKSPACE_SOURCES = frozenset({"_get_workspace", "resolve_active_root", "workspace_path_scope",
                                "resolve_tool_path", "resolve_in_scope", "projects_folder",
                                "new_project_dir", "get_active_cwd", "working_dir", "roots_by_space",
                                "list_workspaces", "tool_home_root", "_tool_home_for"})

_C = "kazma-core/kazma_core/"
_S = "kazma-skills/kazma_skills/native/"

#: Process primitives: they start what their callers hand them, and each
#: caller is classified here.
PRIMITIVES: dict[tuple[str, str], str] = {
    (_C + "security/process_budget.py", "_start_process"): "the process budget",
    (_C + "security/process_budget.py", "start_process_async"): "the process budget",
    (_C + "security/process_budget.py", "run_bounded"): "the process budget",
    (_C + "security/process_budget.py", "run_bounded_async"): "the process budget",
    (_S + "_subprocess.py", "run_off_loop"): "the skills' process budget",
    (_C + "safety/git_read.py", "run_git"):
        "git_read's own runner: every caller hands it a hardened argv and environment",
}

#: Starts that hand their command to a runner.
HANDS_OFF: dict[tuple[str, str], str] = {
    (_C + "tools/file_apply_patch.py", "_run_pytest"): "guarded_pytest_command (the pytest runner)",
    (_C + "security/certification.py", "KazmaCertification._has_test_files._run_pytest"):
        "guarded_pytest_command (the pytest runner)",
    (_S + "code_analyzer_linter/tools.py", "run_unit_tests"): "guarded_pytest_command (the pytest runner)",
}

#: Starts at Kazma's own level that touch a workspace and are safe, and why.
WORKSPACE_DECLARED: dict[tuple[str, str], str] = {
    ("kazma-cli/kazma_cli/workspace_setup.py", "run"):
        "the guard's reload; the projects folder is a setting it writes, never the reload's "
        "folder or argument",
    (_C + "code_index/ripgrep.py", "_rg"):
        "ripgrep reads files and ignore rules; nothing a project holds names a program to it "
        "(its config file comes only from RIPGREP_CONFIG_PATH, the server's environment)",
    (_C + "tools/code_exec.py", "_run_docker_jail"):
        "the Docker CLI mounts the workspace read-only into the jail; the CLI reads none of its files",
    (_C + "tools/code_exec.py", "_run_docker_jail._run_docker_sync"): "as _run_docker_jail",
    (_C + "tools/code_exec.py", "_kill_jail"): "docker kill of the jail by name; no workspace",
    (_S + "environment_bootstrapper/tools.py", "install_python_packages"):
        "Kazma's own environment, written at Kazma's level: run in the system's temporary "
        "folder with uv --no-config / pip --isolated, so nothing of the workspace reaches it",
    (_S + "git_github_manager/tools.py", "_rebase_onto_remote"):
        "git with the environment its caller built with git_command_env",
    (_S + "git_github_manager/tools.py", "_fetched_commit"):
        "git with the environment its caller built with git_command_env",
    (_S + "git_github_manager/tools.py", "_merge_upstream"):
        "git with the environment its caller built with git_command_env",
}

#: Modules (or one function) whose starts reach no workspace, and why.
NOT_A_WORKSPACE: dict[str, str] = {
    "kazma-cli/kazma_cli/main.py": "the docs site's own build",
    "kazma-cli/kazma_cli/maintenance.py": "the guard",
    "kazma-cli/kazma_cli/port_setup.py": "the guard's reload",
    "kazma-cli/kazma_cli/update.py": "Kazma's own install and images",
    _C + "backup/restic_repo.py": "restic on Kazma's backups",
    _C + "backup/restore.py": "Kazma's own restore",
    _C + "backup/restore_drill.py": "pg_restore of Kazma's database",
    _C + "backup/universal.py": "rclone of Kazma's backups",
    _C + "documents/binaries.py": "a document copy in Kazma's own run folder",
    _C + "documents/malware.py": "ClamAV on a document copy in Kazma's run folder",
    _C + "documents/registry.py": "version probes of Kazma's document programs",
    _C + "documents/renderers/__init__.py": "version probes of Kazma's document programs",
    _C + "documents/sandbox.py": "document workers in Kazma's own run folders",
    _C + "documents/worker_broker.py": "the document broker's containers",
    _C + "engine_move.py": "Docker, moving Kazma's containers",
    _C + "google_llm.py": "gcloud, the provider's project",
    _C + "guard_dependencies.py": "Docker, the guard's dependencies",
    _C + "migration/pg_bridge.py": "Kazma's database tools",
    _C + "models/discovery.py": "ollama pull",
    _C + "observability/failover_drill.py": "Kazma's own drill",
    _C + "observability/watch_setup.py": "the outside observer's setup",
    _C + "safety/install_drift.py": "git of Kazma's own install, never a workspace",
    _C + "security/file_access.py": "icacls and whoami on Kazma's own files",
    _C + "security/low_integrity.py": "the probe, in its own fresh temporary folder",
    _C + "security/service_exposure.py": "Docker, Kazma's containers",
    _C + "system/installer.py": "Kazma's own install",
    _C + "system/runtime_manager.py": "Kazma's own runtime",
    _C + "telemetry.py": "nvidia-smi",
    _C + "tools/repository_metrics.py": "git of Kazma's own repository",
    _C + "version.py": "git of Kazma's own repository",
    _C + "web_acquire/artifact_storage.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/browser_cgroup.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/browser_driver.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/dns_worker.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/parser.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/search_http.py": "Kazma's own web acquisition scripts",
    _C + "web_acquire/search_sdk.py": "Kazma's own web acquisition scripts",
    "kazma-ui/kazma_ui/health.py": "the health checks' own probes",
    "kazma-ui/kazma_ui/settings.py": "the server's restart",
}


# ── Reading the source ───────────────────────────────────────────────────


def _product_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return sorted(f for f in listed if PRODUCT.match(f) and (REPO / f).is_file())


def _name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _own_nodes(function: ast.AST):
    """The nodes of *function*'s body, not those of functions nested in it."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


def _functions(tree: ast.AST) -> dict[str, tuple[ast.AST, list[ast.AST]]]:
    """Every function by its qualified name, with the functions it is nested in."""
    found: dict[str, tuple[ast.AST, list[ast.AST]]] = {}

    def walk(node: ast.AST, prefix: str, outer: list[ast.AST]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                if isinstance(child, ast.ClassDef):
                    walk(child, name + ".", outer)
                else:
                    found[name] = (child, outer)
                    walk(child, name + ".", [*outer, child])
            else:
                walk(child, prefix, outer)

    walk(tree, "", [])
    return found


def is_start(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in _SUBPROCESS_ATTRS and _name(func.value) == "subprocess":
        return True
    if _name(func) in _STARTERS:
        return True
    if _name(func) == "to_thread" and call.args:
        first = call.args[0]
        if isinstance(first, ast.Attribute) and first.attr in _SUBPROCESS_ATTRS and _name(first.value) == "subprocess":
            return True
        return _name(first) in _STARTERS
    return False


def starts_by_function(sources: dict[str, str]) -> dict[tuple[str, str], tuple[ast.AST, list[ast.AST]]]:
    """``(file, function) -> (function node, enclosing functions)`` of every
    function whose own body starts a process."""
    out = {}
    for path, source in sources.items():
        for name, (function, outer) in _functions(ast.parse(source)).items():
            if any(isinstance(n, ast.Call) and is_start(n) for n in _own_nodes(function)):
                out[(path, name)] = (function, outer)
    return out


def _names_in(nodes) -> set[str]:
    return {_name(n) for n in nodes if isinstance(n, (ast.Name, ast.Attribute))}


def _runner(reference: str) -> tuple[str, str]:
    module, function = reference.split(":")
    folder = {"kazma_core": "kazma-core", "kazma_skills": "kazma-skills",
              "kazma_gateway": "kazma-gateway", "kazma_ui": "kazma-ui"}[module.split(".")[0]]
    return f"{folder}/{module.replace('.', '/')}.py", function


def _low_call(node: ast.AST | None) -> ast.Call | None:
    """``low_command(...)``, or the same through ``asyncio.to_thread``."""
    if isinstance(node, ast.Await):
        node = node.value
    if not isinstance(node, ast.Call):
        return None
    if _name(node.func) == "low_command":
        return node
    if _name(node.func) == "to_thread" and node.args and _name(node.args[0]) == "low_command":
        return node
    return None


def flow_problems(function: ast.AST, tool: str) -> list[str]:
    """What keeps *function*'s process starts (its own and its nested
    functions') from taking the command low_command returned; empty when
    they all do."""
    holders = [node for node in _own_nodes(function)
               if isinstance(node, (ast.Assign, ast.Return)) and _low_call(node.value) is not None]
    if len(holders) != 1:
        return [f"{len(holders)} low_command calls (one expected, assigned or returned)"]
    holder = holders[0]
    call = _low_call(holder.value)
    tools = [k.value for k in call.keywords if k.arg == "tool"]
    if not (tools and isinstance(tools[0], ast.Constant) and tools[0].value == tool):
        return [f"low_command is not called with tool={tool!r}"]
    if isinstance(holder, ast.Return):
        return []
    target = holder.targets[0] if len(holder.targets) == 1 else None
    if isinstance(target, ast.Tuple) and target.elts:
        target = target.elts[0]
    if not isinstance(target, ast.Name):
        return ["low_command's command is not assigned to one name"]
    command = target.id
    # A hardened git read (safety/git_read) before the runner's own start is
    # not the runner's start.
    starts = [n for n in ast.walk(function) if isinstance(n, ast.Call) and is_start(n)
              and _name(n.func) not in ("run_read", "run_git")
              and not (_name(n.func) == "to_thread" and n.args and _name(n.args[0]) in ("run_read", "run_git"))]
    problems: list[str] = []
    if not starts:
        problems.append("no process start")
    for start in starts:
        if start.lineno < holder.lineno:
            problems.append(f"a process starts before low_command (line {start.lineno})")
            continue
        args = start.args[1:] if _name(start.func) == "to_thread" else start.args
        first = args[0] if args else None
        if isinstance(first, ast.Starred):
            first = first.value
        if _name(first) != command:
            problems.append(f"the start at line {start.lineno} does not take {command!r}")
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and node is not holder and node.lineno > holder.lineno:
            names = [t for t in node.targets if isinstance(t, ast.Name)]
            names += [e for t in node.targets if isinstance(t, ast.Tuple) for e in t.elts if isinstance(e, ast.Name)]
            if any(n.id == command for n in names):
                problems.append(f"{command!r} is replaced at line {node.lineno}")
    return problems


def classify(key: tuple[str, str], function: ast.AST, outer: list[ast.AST],
             runners: dict[tuple[str, str], str]) -> str | None:
    """The class of a start function, or None when it is unclassified (or
    declared "no workspace" while it reads a workspace)."""
    path, name = key
    for runner_key in runners:
        if runner_key[0] == path and (name == runner_key[1] or name.startswith(runner_key[1] + ".")):
            return "runner"
    names = _names_in(_own_nodes(function))
    for enclosing in outer:
        names |= _names_in(_own_nodes(enclosing))
    if names & _HARDENED:
        return "hardened git"
    if key in HANDS_OFF:
        return "hands off"
    if key in PRIMITIVES:
        return "primitive"
    if key in WORKSPACE_DECLARED:
        return "declared"
    if path in NOT_A_WORKSPACE or f"{path}::{name}" in NOT_A_WORKSPACE:
        return None if names & _WORKSPACE_SOURCES else "no workspace"
    return None


def _sources() -> dict[str, str]:
    return {path: (REPO / path).read_text(encoding="utf-8") for path in _product_files()}


def _runner_keys() -> dict[tuple[str, str], str]:
    return {_runner(ref): tool for tool, ref in RUNNERS.items()}


# ── The gate ─────────────────────────────────────────────────────────────


def test_every_process_start_is_a_runner_hardened_or_declared():
    starts = starts_by_function(_sources())
    runners = _runner_keys()
    unclassified = sorted(f"{p}::{n}" for (p, n), (fn, outer) in starts.items()
                          if classify((p, n), fn, outer, runners) is None)
    assert not unclassified, (
        "These functions start a process at Kazma's own level that is neither a Low-integrity "
        "runner (security/low_integrity.RUNNERS), nor hardened git (safety/git_read, "
        "git_auth.git_command_env), nor declared here with why -- or a 'no workspace' module "
        f"names a workspace source: {unclassified}")


def test_every_declaration_names_a_real_start():
    starts = starts_by_function(_sources())
    declared = set(PRIMITIVES) | set(HANDS_OFF) | set(WORKSPACE_DECLARED)
    stale = sorted(f"{p}::{n}" for p, n in declared if (p, n) not in starts)
    modules = {p for p, _n in starts}
    stale += sorted(m for m in NOT_A_WORKSPACE if "::" not in m and m not in modules)
    assert not stale, f"declared starts that no longer start a process: {stale}"


@pytest.mark.parametrize("tool", sorted(RUNNERS))
def test_each_runner_starts_the_command_low_command_returned(tool):
    path, name = _runner(RUNNERS[tool])
    function, _outer = _functions(ast.parse((REPO / path).read_text(encoding="utf-8")))[name]
    assert flow_problems(function, tool) == []


def test_the_hand_offs_reach_a_runner():
    for (path, name), _why in HANDS_OFF.items():
        function, _outer = _functions(ast.parse((REPO / path).read_text(encoding="utf-8")))[name]
        calls = [n for n in _own_nodes(function) if isinstance(n, ast.Call)]
        called = {_name(n.func) for n in calls}
        called |= {_name(n.args[0]) for n in calls if _name(n.func) == "to_thread" and n.args}
        assert "guarded_pytest_command" in called, (path, name)


# ── Negative controls ────────────────────────────────────────────────────

_PLANTED_GIT = '''
import subprocess
from kazma_core.tools.file_write import _get_workspace

def show_status():
    return subprocess.run(["git", "status"], cwd=str(_get_workspace()), capture_output=True)
'''

_PLANTED_DECLARED = '''
import subprocess
from kazma_core.workspace.binding import resolve_active_root

def run_tool():
    return subprocess.run(["npm", "install"], cwd=str(resolve_active_root()))
'''


def test_control_a_new_start_in_a_workspace_is_caught():
    path = "kazma-core/kazma_core/tools/new_tool.py"
    starts = starts_by_function({path: _PLANTED_GIT})
    (key, (function, outer)), = starts.items()
    assert key == (path, "show_status")
    assert classify(key, function, outer, _runner_keys()) is None


def test_control_a_no_workspace_module_that_reads_one_is_caught(monkeypatch):
    path = _C + "telemetry.py"  # declared "no workspace"
    starts = starts_by_function({path: _PLANTED_DECLARED})
    (key, (function, outer)), = starts.items()
    assert classify(key, function, outer, _runner_keys()) is None
    # ... and the same function body without the workspace source passes.
    clean = _PLANTED_DECLARED.replace("cwd=str(resolve_active_root())", "cwd=None")
    (key, (function, outer)), = starts_by_function({path: clean}).items()
    assert classify(key, function, outer, _runner_keys()) == "no workspace"


@pytest.mark.parametrize("tool", sorted(RUNNERS))
def test_control_a_runner_without_its_low_command_line_fails(tool):
    path, name = _runner(RUNNERS[tool])
    source = (REPO / path).read_text(encoding="utf-8")
    lines = source.splitlines()
    function, _outer = _functions(ast.parse(source))[name]
    holder = next(node for node in _own_nodes(function)
                  if isinstance(node, (ast.Assign, ast.Return)) and _low_call(node.value) is not None)
    indent = re.match(r"\s*", lines[holder.lineno - 1]).group(0)
    cut = lines[:holder.lineno - 1] + [f"{indent}pass"] * (holder.end_lineno - holder.lineno + 1) \
        + lines[holder.end_lineno:]
    if isinstance(holder, ast.Return):
        cut[holder.lineno - 1] = f"{indent}return []"
    assert flow_problems(_functions(ast.parse("\n".join(cut)))[name][0], tool)
    if isinstance(holder, ast.Return):
        return
    target = holder.targets[0]
    first = target.elts[0].id if isinstance(target, ast.Tuple) else target.id
    unused = list(lines)
    unused[holder.lineno - 1] = re.sub(rf"\b{first}\b", "_ignored", unused[holder.lineno - 1], count=1)
    assert flow_problems(_functions(ast.parse("\n".join(unused)))[name][0], tool)


# ── Every hook event switched off where git is hardened ─────────────────


def hook_events_in(adoc: str) -> set[str]:
    """The events githooks(5) documents: each heading, a name line
    underlined with ``~``."""
    lines = adoc.splitlines()
    return {lines[i] for i in range(len(lines) - 1)
            if re.fullmatch(r"[a-z0-9-]+", lines[i]) and re.fullmatch(r"~{3,}", lines[i + 1])}


def _documented_hook_events() -> set[str]:
    """The installed git's own githooks(5) where its documentation is
    installed (Git for Windows ships it), else the git settings sweep's copy
    of that list."""
    try:
        exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True,
                                   timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        exec_path = ""
    if exec_path:
        doc = Path(exec_path).parents[1] / "share" / "doc" / "git-doc" / "githooks.adoc"
        if doc.is_file():
            return hook_events_in(doc.read_text(encoding="utf-8"))
    from tests.test_git_settings_start_nothing_and_quote_no_file import HOOK_EVENTS

    return set(HOOK_EVENTS)


def test_every_hook_event_git_documents_is_switched_off_in_hardened_git():
    """git 2.5x runs a hook a configuration names (``hook.<name>.command``)
    past an empty hooks folder and ``--no-verify``; ``hook.<event>.enabled``
    stops it, event by event, so the list is git's own."""
    from kazma_core.safety.git_read import HOOK_EVENTS, no_hook_settings

    documented = _documented_hook_events()
    assert len(documented) > 20, "git's list of hook events was not read"
    assert sorted(documented - set(HOOK_EVENTS)) == [], "an event git documents is not switched off"
    keys = {key for key, _value in no_hook_settings()}
    assert {f"hook.{event}.enabled" for event in documented} | {"core.hooksPath"} <= keys


def test_control_the_reader_finds_each_heading_and_a_missing_event():
    doc = ("githooks(5)\n===========\n\npre-commit\n~~~~~~~~~~\n\nThis hook ...\n\n"
           "post-index-change\n~~~~~~~~~~~~~~~~~\n\nupdate the index\n----------------\n")
    assert hook_events_in(doc) == {"pre-commit", "post-index-change"}
    assert sorted(hook_events_in(doc) - {"pre-commit"}) == ["post-index-change"]


#: The one module that spells out git's hook events.
_HOOK_LIST_HOME = "kazma-core/kazma_core/safety/git_read.py"


def hook_event_lists(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each tuple, list or set literal that names five or
    more of git's hook events: a second list of them, which would drift
    from the one the gate holds to githooks(5)."""
    from kazma_core.safety.git_read import HOOK_EVENTS

    events = set(HOOK_EVENTS)
    found = []
    for rel, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                named = {elt.value for elt in node.elts if isinstance(elt, ast.Constant)} & events
                if len(named) >= 5:
                    found.append(f"{rel}:{node.lineno}")
    return found


def test_the_hook_events_are_one_list():
    """The install guard's shell children and Kazma's hardened git switch off
    the same events (2 Dec 2026: both branches had written the list)."""
    found = hook_event_lists({rel: text for rel, text in _sources().items() if rel != _HOOK_LIST_HOME})
    assert found == [], "take the events from git_read.HOOK_EVENTS (no_hook_settings): " + ", ".join(found)
    assert hook_event_lists({_HOOK_LIST_HOME: (REPO / _HOOK_LIST_HOME).read_text(encoding="utf-8")})


def test_control_a_second_list_is_found():
    planted = ('EVENTS = ("pre-commit", "commit-msg", "post-commit", "pre-push", "post-checkout")\n'
               'NOT_ONE = ("pre-commit", "post-commit", "status")\n')
    assert hook_event_lists({"kazma-core/kazma_core/safety/post_hitl.py": planted}) == [
        "kazma-core/kazma_core/safety/post_hitl.py:1"]
