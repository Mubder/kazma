"""One finder per program Kazma runs from the machine (§35, 5 Dec 2026).

The live install refused every upload for 16 days: the scanner looked for
``clamscan`` on the PATH, setup's check also in ``C:\\Program Files\\ClamAV``,
and the two answered differently. Tesseract, npx, npm, uv, rclone and
fontconfig were each looked up in two or three modules too.

The gate reads the product's source (git-listed files): every program a
``which("<name>")`` call looks up is looked up in ONE module, and a program
``host_programs.FINDERS`` names is looked up only in its finder. A Windows
file name of a program ``host_programs`` finds (``clamscan.exe``,
``npx.cmd``...) is written nowhere else: a second copy of where it lives.
A ``which(<a name in a variable>)`` is a lookup the first two checks cannot
read (the review of 5ed20a3bc: the bootstrapper's environment report asked
``shutil.which(bin_name)`` for uv, node and npm, a second answer): each is
declared in :data:`VARIABLE_LOOKUPS` with why, or goes through
``host_programs.locate``, which routes a name to its finder.
Each check runs first on a planted violation -- the modules as they were on
main before the fix -- and must find it (§28).
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from kazma_core import host_programs

REPO = Path(__file__).resolve().parents[1]
_PRODUCT = re.compile(r"^kazma-[a-z]+/kazma_[a-z]+/.+\.py$")
#: The lookups as they were on main before the fix (29306bf4f), line for
#: line: the planted violation. Inline, not read from git: a CI shard may be
#: a shallow clone.
_BEFORE = {
    "kazma-core/kazma_core/documents/malware.py": (
        "import shutil\n"
        "from pathlib import Path\n"
        "def probe_malware_scanner():\n"
        "    clamscan = shutil.which('clamscan')\n"
        "    clamdscan = shutil.which('clamdscan')\n"
        "def _freshclam_binary(probe):\n"
        "    found = shutil.which('freshclam')\n"
        "    scanner = probe.get('binary_path')\n"
        "    sibling = Path(str(scanner)).with_name('freshclam.exe' if Path(str(scanner)).suffix else 'freshclam')\n"
    ),
    "kazma-core/kazma_core/system_deps.py": (
        "import os\n"
        "from pathlib import Path\n"
        "def _tesseract(which):\n"
        "    found = which('tesseract')\n"
        "    exe = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Tesseract-OCR' / 'tesseract.exe'\n"
        "def _check_malware(os_name, run, which):\n"
        "    scanner = which('clamscan') or which('clamdscan')\n"
        "    candidate = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'ClamAV' / 'clamscan.exe'\n"
        "def _npx(which):\n"
        "    found = which('npx')\n"
        "    exe = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'nodejs' / 'npx.cmd'\n"
        "def _freshclam_commands(platform):\n"
        "    exe = str(Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'ClamAV' / 'freshclam.exe')\n"
    ),
    "kazma-core/kazma_core/mcp/manager.py": (
        "import os as _os\n"
        "import shutil as _shutil\n"
        "def resolve(command):\n"
        "    resolved = _shutil.which(command[0])\n"
        "    if not resolved and command[0].lower() in ('npx', 'npx.cmd'):\n"
        "        for cand in (_os.path.join(_os.environ.get('ProgramFiles', 'C:/Program Files'), 'nodejs', 'npx.cmd'),):\n"
        "            pass\n"
    ),
    "kazma-core/kazma_core/observability/watch_setup.py": (
        "import shutil\n"
        "npx = shutil.which('npx')\n"
    ),
}


#: (module, function) -> why a ``which`` of a name in a variable is not a
#: second rule for a program Kazma has a finder for.
VARIABLE_LOOKUPS = {
    ("kazma-core/kazma_core/documents/binaries.py", "find_soffice"):
        "LibreOffice's own finder, trying its names in turn",
    ("kazma-core/kazma_core/mcp/manager.py", "_connect_stdio"):
        "an MCP server's configured command: any program; npx then goes through the finder",
    ("kazma-core/kazma_core/mcp_client.py", "_connect_stdio"):
        "an MCP server's configured command, on the child's own PATH",
    ("kazma-core/kazma_core/security/process_budget.py", "_start_process"):
        "the program a caller asked to start, on the child's own PATH",
    ("kazma-core/kazma_core/safety/post_hitl.py", "system_path_dirs"):
        "the folders a child's PATH holds for its allowlisted tools: where the PATH has them; async "
        "callers reach it inline, so no finder's file checks here (the loop-stall gate)",
    ("kazma-core/kazma_core/migration/pg_bridge.py", "_resolve_tool"):
        "Postgres's client tools (pg_dump, psql), looked up in this module only",
}


def _variable_lookups(sources: dict[str, str]) -> list[tuple[str, str, int]]:
    """``(module, function, line)`` of every ``which(<not a literal>)`` call."""
    out = []
    for rel, text in sources.items():
        tree = ast.parse(text)
        owner: dict[int, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(node):
                    owner.setdefault(id(inner), node.name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == "which" and not isinstance(node.args[0], ast.Constant):
                out.append((rel, owner.get(id(node), "<module>"), node.lineno))
    return out


def _product_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [path for path in listed.splitlines() if _PRODUCT.match(path)]


def _lookups(sources: dict[str, str]) -> dict[str, set[str]]:
    """program -> the modules that pass it to a ``which`` call by name."""
    found: dict[str, set[str]] = defaultdict(set)
    for rel, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            first = node.args[0]
            if name == "which" and isinstance(first, ast.Constant) and isinstance(first.value, str):
                found[first.value].add(rel)
    return found


def _path_parts(node: ast.AST) -> list[ast.AST]:
    """The expressions *node* builds a path from: the operands of ``/``, the
    arguments of a call (``Path(...)``, ``os.path.join``, ``with_name``),
    through ``a if c else b``. A name compared or matched is not a place."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        parts = [node.left, node.right]
    elif isinstance(node, ast.Call):
        parts = [*node.args, *(k.value for k in node.keywords)]
    else:
        return []
    out: list[ast.AST] = []
    while parts:
        part = parts.pop()
        if isinstance(part, ast.IfExp):
            parts += [part.body, part.orelse]
        else:
            out.append(part)
    return out


def _file_names(sources: dict[str, str]) -> dict[str, set[str]]:
    """Windows file name of a program host_programs finds -> modules that
    build a path with it (where the program lives, said a second time)."""
    own = {name for name, rel in host_programs.FINDERS.items() if rel.endswith("host_programs.py")}
    names = {f"{name}.{ext}" for name in own for ext in ("exe", "cmd", "bat")}
    found: dict[str, set[str]] = defaultdict(set)
    for rel, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            for part in _path_parts(node):
                if isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.lower() in names:
                    found[part.value.lower()].add(rel)
    return found


def violations(sources: dict[str, str]) -> list[str]:
    """Every program found by more than one rule in *sources*."""
    out = []
    for program, modules in sorted(_lookups(sources).items()):
        finder = host_programs.FINDERS.get(program)
        if finder is not None and modules - {finder}:
            out.append(f"{program}: looked up in {sorted(modules - {finder})}; its finder is {finder}")
        elif finder is None and len(modules) > 1:
            out.append(f"{program}: looked up in {sorted(modules)}; one module finds it (add it to "
                       "host_programs.FINDERS and ask host_programs.find)")
    for rel, function, line in _variable_lookups(sources):
        if (rel, function) not in VARIABLE_LOOKUPS:
            out.append(f"{rel}:{line} ({function}): which() of a name in a variable -- ask "
                       "host_programs.locate(name), or declare it in VARIABLE_LOOKUPS with why")
    finder_module = host_programs.FINDERS["clamscan"]
    for file_name, modules in sorted(_file_names(sources).items()):
        if modules - {finder_module}:
            out.append(f"{file_name}: written in {sorted(modules - {finder_module})}, where only "
                       f"{finder_module} says where the program lives")
    return out


def _read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_each_program_is_looked_up_by_one_finder():
    sources = {rel: _read(rel) for rel in _product_files()}
    assert violations(sources) == []


def test_every_named_finder_exists_and_looks_up_its_program():
    """The table names real modules, each naming its programs (a stale
    entry would let a second rule back in unseen)."""
    for program, finder in host_programs.FINDERS.items():
        text = _read(finder)
        if finder.endswith("host_programs.py"):
            continue  # it is handed the name: find(program)
        assert re.search(rf"[\"']{re.escape(program)}[\"']", text), f"{finder} does not name {program}"


def test_control_the_two_copies_of_the_clamav_decision_are_found():
    found = violations(_BEFORE)
    for program in ("clamscan", "clamdscan", "freshclam", "tesseract", "npx"):
        assert any(line.startswith(f"{program}:") for line in found), (program, found)
    for file_name in ("clamscan.exe", "freshclam.exe", "tesseract.exe"):
        assert any(line.startswith(f"{file_name}:") for line in found), (file_name, found)
    # The MCP manager built npx's install folders itself (a third rule for npx).
    assert any(line.startswith("npx.cmd:") and "mcp/manager.py" in line for line in found), found


def test_control_a_new_second_lookup_is_found():
    planted = {
        "kazma-core/kazma_core/one.py": "import shutil\nshutil.which('pdftoppm')\n",
        "kazma-core/kazma_core/two.py": "import shutil\nexe = shutil.which('pdftoppm')\n",
    }
    assert [line.split(":")[0] for line in violations(planted)] == ["pdftoppm"]
    assert violations({"kazma-core/kazma_core/one.py": planted["kazma-core/kazma_core/one.py"]}) == []


def test_control_a_lookup_by_a_name_in_a_variable_is_found():
    """The bootstrapper's report as it was at 5ed20a3bc."""
    planted = {"kazma-skills/kazma_skills/native/environment_bootstrapper/tools.py": (
        "import shutil\n"
        "async def check_environment():\n"
        "    for bin_name in ['uv', 'node', 'npm']:\n"
        "        found = shutil.which(bin_name)\n")}
    found = violations(planted)
    assert len(found) == 1 and "check_environment" in found[0], found


def test_every_declared_variable_lookup_is_still_there():
    """A declaration whose lookup is gone would let a new one hide behind it."""
    sources = {rel: _read(rel) for rel in {rel for rel, _f in VARIABLE_LOOKUPS}}
    present = {(rel, function) for rel, function, _line in _variable_lookups(sources)}
    assert set(VARIABLE_LOOKUPS) <= present, set(VARIABLE_LOOKUPS) - present
