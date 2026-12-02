"""Gate: every place Kazma starts code it did not write goes through the
Low-integrity launcher when the owner's switch is on (``security/low_integrity``).

The class: a process that runs code nobody reviewed (a snippet, a project's
tests, a program the model named). Kazma marks each such start by putting its
install guard into the child (``guard_bootstrap``, ``guard_site_folder``) or
by starting the guarded pytest command (``guarded_pytest_command``) or the
snippet command (``_sandbox_argv``). The gate reads every product module that
git lists, finds each function holding one of those marks, and requires it to
be either

* a runner (``low_integrity.RUNNERS``) whose process start takes the command
  :func:`low_integrity.low_command` returned -- assigned once, before any
  start, and passed as the start's command (or returned, for the command
  builder); or
* declared below with the runner it hands its start to, or as a builder that
  starts nothing.

A new start of untrusted code fails here until it goes through the module.
Negative controls: a planted function with the mark and a bare ``Popen``; the
real runners' source with their ``low_command`` line taken out, and with its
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
#: What marks a start of code Kazma did not write.
MARKS = frozenset({"guard_bootstrap", "guard_site_folder", "guarded_pytest_command", "_sandbox_argv"})
#: Calls that start a process.
STARTS = frozenset({"create_subprocess_exec", "Popen", "run", "run_bounded", "run_bounded_async",
                    "run_off_loop", "start_process_async", "check_output", "call", "check_call"})

#: Places with a mark that are not runners: (file, function) -> what makes
#: their start go through a runner.
HANDS_OFF: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/tools/code_exec.py", "_run_on_host"):
        "puts the guard into the snippet's file, then starts it with _run_local_subprocess (a runner)",
    ("kazma-core/kazma_core/safety/install_guard_boot.py", "_write_site"):
        "writes the guard's sitecustomize; starts nothing",
    ("kazma-core/kazma_core/tools/file_apply_patch.py", "_run_pytest"):
        "starts guarded_pytest_command's command (the pytest runner)",
    ("kazma-core/kazma_core/security/certification.py", "KazmaCertification._has_test_files._run_pytest"):
        "starts guarded_pytest_command's command (the pytest runner)",
    ("kazma-skills/kazma_skills/native/code_analyzer_linter/tools.py", "run_unit_tests"):
        "starts guarded_pytest_command's command (the pytest runner)",
}


def _product_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                            cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return sorted(f for f in listed if PRODUCT.match(f) and (REPO / f).is_file())


def _name(node: ast.AST) -> str:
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


def _functions(tree: ast.AST) -> dict[str, ast.AST]:
    """Every function by its qualified name (classes and enclosing functions)."""
    found: dict[str, ast.AST] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                if not isinstance(child, ast.ClassDef):
                    found[name] = child
                walk(child, name + ".")
            else:
                walk(child, prefix)

    walk(tree, "")
    return found


def marked_sites(sources: dict[str, str]) -> set[tuple[str, str]]:
    """``(file, function)`` of each function whose own body names a mark."""
    sites: set[tuple[str, str]] = set()
    for path, source in sources.items():
        for name, function in _functions(ast.parse(source)).items():
            if any(_name(node) in MARKS for node in _own_nodes(function)
                   if isinstance(node, (ast.Name, ast.Attribute))):
                sites.add((path, name))
    return sites


def _low_command_call(node: ast.AST) -> ast.Call | None:
    """``low_command(...)``, or ``asyncio.to_thread(low_command, ...)``."""
    if not isinstance(node, ast.Call):
        return None
    if _name(node.func) == "low_command":
        return node
    if _name(node.func) == "to_thread" and node.args and _name(node.args[0]) == "low_command":
        return node
    return None


def flow_problems(function: ast.AST, tool: str) -> list[str]:
    """What keeps *function*'s process start from taking low_command's
    command; empty when it does."""
    calls: list[tuple[int, ast.Call, ast.AST]] = []
    for node in _own_nodes(function):
        value = getattr(node, "value", None)
        if isinstance(value, ast.Await):
            value = value.value
        call = _low_command_call(value) if isinstance(node, (ast.Assign, ast.Return)) else None
        if call is not None:
            calls.append((node.lineno, call, node))
    if len(calls) != 1:
        return [f"{len(calls)} low_command calls (one expected, assigned or returned)"]
    line, call, holder = calls[0]
    tools = [k.value for k in call.keywords if k.arg == "tool"]
    if not (tools and isinstance(tools[0], ast.Constant) and tools[0].value == tool):
        return [f"low_command is not called with tool={tool!r}"]
    if isinstance(holder, ast.Return):
        return []
    targets = holder.targets
    if len(targets) != 1 or not isinstance(targets[0], ast.Name):
        return ["low_command's command is not assigned to one name"]
    command = targets[0].id
    problems: list[str] = []
    starts = [node for node in _own_nodes(function)
              if isinstance(node, ast.Call) and _name(node.func) in STARTS
              and not (isinstance(node.func, ast.Attribute) and _name(node.func.value) in ("loop", "runner"))]
    if not starts:
        problems.append("no process start")
    for start in starts:
        if start.lineno < line:
            problems.append(f"a process starts before low_command (line {start.lineno})")
            continue
        first = start.args[0] if start.args else None
        if isinstance(first, ast.Starred):
            first = first.value
        if _name(first) != command:
            problems.append(f"the start at line {start.lineno} does not take {command!r}")
    for node in _own_nodes(function):
        if (isinstance(node, ast.Assign) and node is not holder and node.lineno > line
                and any(isinstance(t, ast.Name) and t.id == command for t in node.targets)):
            problems.append(f"{command!r} is replaced at line {node.lineno}")
    return problems


def _runner(reference: str) -> tuple[str, str]:
    module, function = reference.split(":")
    package = module.split(".")[0]
    folder = {"kazma_core": "kazma-core", "kazma_skills": "kazma-skills"}[package]
    return f"{folder}/{module.replace('.', '/')}.py", function


def _source(path: str) -> str:
    return (REPO / path).read_text(encoding="utf-8")


# ── The gate ─────────────────────────────────────────────────────────────


def test_every_start_of_code_kazma_did_not_write_is_a_runner_or_hands_off_to_one():
    sources = {path: _source(path) for path in _product_files()}
    sites = marked_sites(sources)
    runners = {_runner(ref) for ref in RUNNERS.values()}
    unknown = sorted(sites - runners - set(HANDS_OFF))
    assert not unknown, (
        "These functions start code Kazma did not write without going through "
        "security/low_integrity.low_command (add the call, or declare the runner they "
        f"hand their start to in HANDS_OFF): {unknown}")
    stale = sorted(set(HANDS_OFF) - sites)
    assert not stale, f"HANDS_OFF names places that no longer start such code: {stale}"
    assert runners <= sites, f"a runner lost its mark: {sorted(runners - sites)}"


@pytest.mark.parametrize("tool", sorted(RUNNERS))
def test_each_runner_starts_the_command_low_command_returned(tool):
    path, name = _runner(RUNNERS[tool])
    function = _functions(ast.parse(_source(path)))[name]
    assert flow_problems(function, tool) == []


def test_the_hand_offs_reach_a_runner():
    for (path, name), why in HANDS_OFF.items():
        function = _functions(ast.parse(_source(path)))[name]
        calls = [node for node in _own_nodes(function) if isinstance(node, ast.Call)]
        called = {_name(node.func) for node in calls}
        # ``asyncio.to_thread(guarded_pytest_command, ...)`` calls it too.
        called |= {_name(node.args[0]) for node in calls if _name(node.func) == "to_thread" and node.args}
        if "starts nothing" in why:
            assert not called & STARTS, (path, name)
        elif "guarded_pytest_command" in why:
            assert "guarded_pytest_command" in called, (path, name)
        else:
            assert "_run_local_subprocess" in called, (path, name)


# ── Negative controls ────────────────────────────────────────────────────

_PLANTED = '''
import subprocess
from kazma_core.safety.install_guard_boot import guard_site_folder

def run_their_code(folder, argv):
    guard_site_folder(folder, tool="new_tool")
    return subprocess.Popen(argv)
'''


def test_control_a_new_start_of_untrusted_code_is_found():
    sites = marked_sites({"kazma-core/kazma_core/tools/new_tool.py": _PLANTED})
    assert ("kazma-core/kazma_core/tools/new_tool.py", "run_their_code") in sites
    runners = {_runner(ref) for ref in RUNNERS.values()}
    assert sites - runners - set(HANDS_OFF)


@pytest.mark.parametrize("tool", sorted(RUNNERS))
def test_control_a_runner_without_its_low_command_line_fails(tool):
    path, name = _runner(RUNNERS[tool])
    source = _source(path)
    lines = source.splitlines()
    tree = ast.parse(source)
    function = _functions(tree)[name]
    holder = next(node for node in _own_nodes(function)
                  if isinstance(node, (ast.Assign, ast.Return))
                  and _low_command_call(node.value.value if isinstance(node.value, ast.Await)
                                        else node.value) is not None)
    indent = re.match(r"\s*", lines[holder.lineno - 1]).group(0)
    # Taken out: the command is never passed through the module.
    cut = lines[:holder.lineno - 1] + [f"{indent}pass"] * (holder.end_lineno - holder.lineno + 1) \
        + lines[holder.end_lineno:]
    if isinstance(holder, ast.Return):
        cut[holder.lineno - 1] = f"{indent}return []"
    assert flow_problems(_functions(ast.parse("\n".join(cut)))[name], tool)
    if isinstance(holder, ast.Return):
        return
    # Left unused: its result goes to another name.
    target = holder.targets[0].id
    unused = list(lines)
    unused[holder.lineno - 1] = unused[holder.lineno - 1].replace(f"{target} =", "_ignored =", 1)
    assert flow_problems(_functions(ast.parse("\n".join(unused)))[name], tool)
