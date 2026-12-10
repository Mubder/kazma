"""A process's command line reaches the model with its secrets hidden (2026-12).

``list_active_processes`` (read tier, no card) showed every child's command
line as it was: an MCP server started with ``--api-key <key>``, a URL with a
password, a token on its own. It also cut the line to 60 characters before
anything else, so a mask applied after the cut could miss a token cut short.

Behaviour: the tool's table, with children whose command lines carry
secrets in each form (and an Arabic credential phrase), shows none of them,
and an ordinary command line is shown as it is. Gate: every call in a tool's
code that reads a process's command line or environment (psutil's
``cmdline()`` / ``environ()``) is an argument of the one redactor
(``_shown_command_line``), or declared; a planted bare read is the negative
control.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

#: Values that must never appear in the table (none is a real secret).
SECRETS = (
    "demo-mcp-api-key-1234567",
    "demo-flag-token-7654321",
    "demo-url-password-555",
    "sk-proj-" + "DemoDemoDemoDemoDemo1234",
    "demo-arabic-secret-999",
)

ARGVS = (
    ["node", "mcp-server.js", "--api-key", SECRETS[0]],
    ["node", "srv.js", f"--token={SECRETS[1]}"],
    ["python", "-m", "worker", f"https://svc:{SECRETS[2]}@db.example.org/x"],
    ["npx", SECRETS[3]],
    ["python", "note.py", f"كلمة المرور: {SECRETS[4]}"],
)


class _FakeProcess:
    def __init__(self, pid: int, argv: list[str]) -> None:
        self.pid = pid
        self._argv = argv

    def name(self) -> str:
        return self._argv[0]

    def status(self) -> str:
        return "running"

    def cpu_percent(self, interval=None) -> float:
        return 0.0

    def memory_info(self):
        class _Mem:
            rss = 1024 * 1024

        return _Mem()

    def cmdline(self) -> list[str]:
        return list(self._argv)

    def is_running(self) -> bool:
        return True

    def children(self, recursive: bool = False) -> list[_FakeProcess]:
        return [_FakeProcess(100 + i, argv) for i, argv in enumerate(ARGVS)]


async def test_the_process_table_hides_every_secret(monkeypatch):
    from kazma_skills.native.system_health_monitor import tools

    monkeypatch.setattr(tools.psutil, "Process", lambda _pid: _FakeProcess(1, ["kazma", "serve"]))
    table = await tools.list_active_processes()
    assert "| `100` |" in table and "| `104` |" in table, table
    for secret in SECRETS:
        assert secret not in table, (secret, table)
        assert secret[:12] not in table, ("a cut-short secret is still shown", secret, table)
    assert "mcp-server.js --api-key" in table, "the line is still shown, its value hidden"


def test_an_ordinary_command_line_is_shown_as_it_is():
    """Negative control: nothing secret, nothing changed (but the cut)."""
    from kazma_skills.native.system_health_monitor.tools import _shown_command_line

    argv = ["uvicorn", "kazma_ui.app:create_app", "--factory", "--port", "9090"]
    assert _shown_command_line(argv, width=200) == " ".join(argv)
    assert _shown_command_line(["x"] * 100).endswith("...")
    assert len(_shown_command_line(["x"] * 100)) == 60


def test_the_mask_comes_before_the_cut():
    """A token cut by the width before the masks ran was no longer a token."""
    from kazma_skills.native.system_health_monitor.tools import _shown_command_line

    argv = ["node", "a" * 40, SECRETS[3]]
    shown = _shown_command_line(argv)
    assert SECRETS[3][:10] not in shown, shown


# ── the gate: every process line read in a tool goes through the redactor ──

_TOOL_DIRS = (
    "kazma-core/kazma_core/tools",
    "kazma-core/kazma_core/agent/tool_builtins",
    "kazma-skills/kazma_skills/native",
)

#: The reads of a process's own description that can carry a secret.
_READS = frozenset({"cmdline", "environ"})

#: The one redactor.
_REDACTOR = "_shown_command_line"

#: Reads declared as never shown, with why: (file, function) -> reason.
DECLARED: dict[tuple[str, str], str] = {}


def _repo() -> Path:
    return Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    return subprocess.run(
        ["git", "ls-files", "--", *(f"{d}/*.py" for d in _TOOL_DIRS)],
        cwd=_repo(), capture_output=True, text=True, check=True,
    ).stdout.split()


def bare_reads(source: str) -> list[tuple[str, int]]:
    """``(function, line)`` of every ``.cmdline()`` / ``.environ()`` call in
    *source* that is not an argument of the redactor."""
    tree = ast.parse(source)
    covered: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name == _REDACTOR:
                for arg in [*node.args, *(k.value for k in node.keywords)]:
                    covered |= {id(n) for n in ast.walk(arg)}
    found: list[tuple[str, int]] = []
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(func):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in _READS and id(node) not in covered):
                found.append((func.name, node.lineno))
    return sorted(set(found))


def test_every_process_line_read_in_a_tool_is_masked():
    root = _repo()
    bare: list[str] = []
    for rel in _tracked():
        text = (root / rel).read_text(encoding="utf-8")
        if not any(f".{r}(" in text for r in _READS):
            continue
        for func, line in bare_reads(text):
            if (rel, func) not in DECLARED:
                bare.append(f"{rel}:{line} ({func})")
    assert not bare, (
        "a tool reads a process's command line or environment without the redactor: pass it "
        f"through {_REDACTOR}, or declare why it is never shown: {bare}"
    )


def test_control_the_old_table_row_is_found():
    old = (
        "async def list_active_processes():\n"
        "    for p in procs:\n"
        "        cmdline = ' '.join(p.cmdline() or [])\n"
        "        env = p.environ()\n"
    )
    assert [f for f, _ in bare_reads(old)] == ["list_active_processes", "list_active_processes"]
    new = "async def f():\n    cmdline = _shown_command_line(p.cmdline() or [])\n"
    assert bare_reads(new) == []
