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

The review of 6287371b4 (2 Dec) widened it: the private Kazma's own
provider modules (``provider_adapters``, ``llm_provider`` and every
``*_llm``) are read too, Bedrock's boto3 and Google's sign-in transport
count as such clients, and an import by name (``importlib.import_module``,
``__import__``) or a ``curl``/``wget`` started as a process is found. A
provider module that must use one is named with its reason: in the private
Kazma such a call is refused at the socket by the child's start-up hook
(``scripts/bench_spend_child/sitecustomize.py``,
``tests/test_bench_spend_sixth_review.py``).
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
FORBIDDEN = ("requests", "aiohttp", "urllib3", "httplib2", "pycurl", "urllib.request", "http.client", "boto3",
             "botocore", "google.auth.transport.requests", "google.auth.transport.urllib3", "websockets")
#: Programs that send a request when started.
PROGRAMS = ("curl", "wget")
CORE = REPO / "kazma-core" / "kazma_core"
#: A script that imports one anyway, and why it sends no model call with it.
ALLOWED: dict[str, str] = {
    "scripts/upgrade_drill.py": (
        "Server.get reads its own private server's /health/live on 127.0.0.1 with urllib (no provider, no "
        "model call); memory_real_use imports it for the Server"
    ),
    "kazma-core/kazma_core/bedrock_llm.py": (
        "Bedrock's client is boto3: no benchmark prices a Bedrock model, so none sends with it in-process, "
        "and in the private Kazma its connections are refused at the socket (bench_spend_child)"
    ),
    "kazma-core/kazma_core/google_llm.py": (
        "Google's sign-in fallback (default credentials) refreshes its token with google.auth's requests "
        "transport: the private Kazma reads no sign-in of this machine's (server_env) and its connections "
        "are refused at the socket (bench_spend_child)"
    ),
}


def _listed() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "scripts"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [REPO / line for line in out.splitlines() if line.endswith(".py")]


def _named(node: ast.Call) -> str:
    """The function a call names (``importlib.import_module``, ``__import__``)."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _strings(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def client_imports(source: str) -> list[str]:
    """The forbidden clients *source* imports, however spelled (an import
    statement, an import by name), and the request-sending programs it
    starts."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        elif isinstance(node, ast.Call) and _named(node) in ("import_module", "__import__") and node.args:
            names = _strings(node.args[0])
        elif isinstance(node, ast.Call) and _named(node) in ("run", "Popen", "call", "check_call",
                                                              "check_output", "system", "create_subprocess_exec",
                                                              "create_subprocess_shell"):
            words = [w for text in _strings(node) for w in text.replace("\\", "/").split()]
            found.extend(f"program:{p}" for p in PROGRAMS
                         if any(w.rsplit("/", 1)[-1].lower() in (p, p + ".exe") for w in words))
            continue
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
    """Every script that opens a cap, every script of this folder they
    import, and the private Kazma's provider modules, by repository path."""
    files = _listed()
    by_stem = {p.stem: p for p in files if p.parent == SCRIPTS}
    todo = [p for p in files if _CAPPED.search(p.read_text(encoding="utf-8", errors="replace"))]
    todo += [CORE / "provider_adapters.py", CORE / "llm_provider.py", *sorted(CORE.glob("*_llm.py"))]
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
    for source in ("import boto3", "from botocore.config import Config", "import google.auth.transport.requests",
                   "importlib.import_module('requests')", "__import__('aiohttp')",
                   "subprocess.run(['curl', 'https://example.com'])", "os.system('curl -s https://example.com')",
                   "subprocess.Popen(['C:/tools/wget.exe', 'x'])"):
        assert client_imports(source), source
    assert client_imports("importlib.import_module('json')\nsubprocess.run(['git', 'status'])") == []


def test_the_selection_finds_the_benchmark_scripts():
    scripts = capped_scripts()
    for rel in ("scripts/longmemeval_bench.py", "scripts/locomo_bench.py", "scripts/memory_real_use.py",
                "scripts/bench_spend_proxy.py", "scripts/memory_poisoning_bench.py", "scripts/upgrade_drill.py",
                "kazma-core/kazma_core/provider_adapters.py", "kazma-core/kazma_core/bedrock_llm.py",
                "kazma-core/kazma_core/google_llm.py", "kazma-core/kazma_core/llm_provider.py"):
        assert rel in scripts, rel
