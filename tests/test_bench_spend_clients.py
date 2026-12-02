"""No benchmark script sends with an HTTP client the spend guard cannot see.

The process guard (``scripts/bench_spend.py``) holds httpx's transports
only: a request made with urllib, requests, aiohttp or http.client does not
pass them (the review of c3f3e24ec, 2 Dec, L4). Its claim is narrowed to
httpx, and this gate holds the scripts to it: every script that opens a
spend cap, and every script of this folder it imports (``import x``,
``from x import``, ``_sibling("x")``), imports none of those clients. A
script that must is named here with its reason.

Negative controls: a source that imports one is found, whichever way it is
spelled; the selection finds the benchmark scripts.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"

#: What makes a script one that opens a spend cap.
_CAPPED = re.compile(r"open_spend_cap|check_spend_args|SpendCap\(|SpendTransport|pilot\.Spend\(|import bench_spend")
#: Clients whose requests do not pass httpx's transports.
FORBIDDEN = ("requests", "aiohttp", "urllib3", "httplib2", "pycurl", "urllib.request", "http.client")
#: A script that imports one anyway, and why it sends no model call with it.
ALLOWED: dict[str, str] = {
    "scripts/upgrade_drill.py": (
        "Server.get reads its own private server's /health/live on 127.0.0.1 with urllib (no provider, no "
        "model call); memory_real_use imports it for the Server"
    ),
}


def _listed() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "scripts"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [REPO / line for line in out.splitlines() if line.endswith(".py")]


def client_imports(source: str) -> list[str]:
    """The forbidden clients *source* imports, however spelled."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        else:
            continue
        for name in names:
            if any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN):
                found.append(name)
    return sorted(set(found))


def _local_imports(source: str, stems: set[str]) -> set[str]:
    """The scripts of this folder *source* imports."""
    out = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_sibling"
              and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            out.add(node.args[0].value)
    return out & stems


def capped_scripts() -> dict[str, Path]:
    """Every script that opens a cap, and every script of this folder they
    import, by repository path."""
    files = _listed()
    by_stem = {p.stem: p for p in files if p.parent == SCRIPTS}
    todo = [p for p in files if _CAPPED.search(p.read_text(encoding="utf-8", errors="replace"))]
    seen: dict[str, Path] = {}
    while todo:
        path = todo.pop()
        rel = path.relative_to(REPO).as_posix()
        if rel in seen:
            continue
        seen[rel] = path
        source = path.read_text(encoding="utf-8", errors="replace")
        todo.extend(by_stem[stem] for stem in _local_imports(source, set(by_stem)))
    return seen


def test_no_capped_script_sends_with_another_client():
    bad = {}
    for rel, path in capped_scripts().items():
        found = client_imports(path.read_text(encoding="utf-8", errors="replace"))
        if found and rel not in ALLOWED:
            bad[rel] = found
    assert bad == {}, f"a capped benchmark script imports an HTTP client the spend guard cannot see: {bad}"


def test_every_allowed_script_still_needs_its_place():
    """An allowance that is no longer used goes (it would hide a new use)."""
    scripts = capped_scripts()
    for rel in ALLOWED:
        assert rel in scripts and client_imports(scripts[rel].read_text(encoding="utf-8")), rel


def test_the_gate_finds_a_client_however_spelled():
    for source in ("import requests", "import urllib.request", "from urllib.request import urlopen",
                   "from http import client", "import aiohttp as a", "def f():\n    import http.client\n"):
        assert client_imports(source), source
    assert client_imports("import httpx\nimport http.server\nimport urllib.parse") == []
    assert client_imports("from http import server") == []


def test_the_selection_finds_the_benchmark_scripts():
    scripts = capped_scripts()
    for rel in ("scripts/longmemeval_bench.py", "scripts/locomo_bench.py", "scripts/memory_real_use.py",
                "scripts/bench_spend_proxy.py", "scripts/memory_poisoning_bench.py", "scripts/upgrade_drill.py"):
        assert rel in scripts, rel
