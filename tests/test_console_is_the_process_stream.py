"""The console log handler writes to the process's own stdout, never to the
stream that sits in ``sys.stdout`` at some moment.

Found 2026-12-04, twice:

1. CI on 8b4da8030 (Tests shard 3): test_receipt.py::test_calm_errors_not_a_traceback
   read "--- Logging error ---" in its captured stderr. ``setup_logging``
   runs once per process, and its console was a ``logging.StreamHandler`` on
   ``ext://sys.stdout``: it kept the stream of that moment. Inside a test
   with ``capsys`` that was the test's capture, closed when the test ended,
   and every later record failed on the log writer thread and printed its
   traceback into whichever test was capturing then.
2. CI on fcd80a6d9 (run 47403723916): the first fix made the console follow
   ``sys.stdout`` at each record. ``sys.stdout`` is also a command's own
   result: an earlier test's logging setup then printed log lines and an
   ERROR traceback into ``kazma receipt``'s output and ``kazma self-check
   --json`` (its JSON no longer parsed); and ``kazma mcp`` points
   ``sys.stdout`` at stderr so that nothing writes into its protocol.

So the console writes to ``sys.__stdout__``, read at each record: never a
capture, never a command's redirected output, and a closed or absent one
skips the record without a report. Held here without timing, with a
negative control for each of the two consoles it replaced. Three gates:
no log handler in Kazma or its scripts holds a replaceable stream; only the
server's entry points set logging up (so a command that prints a result
never shares its stdout with the console); and a file a Dockerfile copies
into a stage that installs no package imports only the standard library
(the broker image carries ``worker_broker.py`` alone: the first fix made it
import ``kazma_core`` and the broker never served).
"""

from __future__ import annotations

import ast
import io
import json
import logging
import logging.config
import re
import subprocess
import sys
from pathlib import Path

import pytest

from kazma_core import logging_config

ROOT = Path(__file__).resolve().parents[1]
RECORD = "[Vault] Stored **** at install scope (first writer)"
FAILED = "The receipt could not be written"

#: The console handler of 8b4da8030 and before: the stream of the moment.
_HELD_CONSOLE = {"class": "logging.StreamHandler", "stream": "ext://sys.stdout"}


class _FollowsSysStdout(logging.StreamHandler):
    """The console handler of fcd80a6d9 (reverted): ``sys.stdout`` at each record."""

    def __init__(self, level=logging.NOTSET):
        logging.Handler.__init__(self, level)

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):
        pass


@pytest.fixture
def fresh_logging(monkeypatch, tmp_path):
    """``setup_logging`` as a new process runs it, with a process stdout of
    its own, and the root logger, the writer thread and the module's state
    put back after."""
    monkeypatch.setenv("KAZMA_LOG_FILE", str(tmp_path / "kazma.log"))
    monkeypatch.setenv("KAZMA_LOG_LEVEL", "INFO")
    monkeypatch.setenv("KAZMA_LOG_FORMAT", "text")
    monkeypatch.setattr(logging_config, "_logging_configured", False)
    process_out = io.StringIO()
    monkeypatch.setattr(sys, "__stdout__", process_out)
    root = logging.getLogger()
    before = (list(root.handlers), root.level, logging_config._listener, logging_config._written_handlers)
    try:
        yield process_out
    finally:
        logging_config._stop_log_writer(5.0)
        for handler in logging_config._written_handlers:
            if handler not in before[0]:
                handler.close()
        root.handlers[:] = before[0]
        root.setLevel(before[1])
        logging_config._listener, logging_config._written_handlers = before[2], before[3]


def _console_as(monkeypatch, entry: dict) -> None:
    """``setup_logging`` with its console entry replaced by *entry*."""
    real = logging.config.dictConfig

    def with_console(config):
        console = config["handlers"]["console"]
        config["handlers"]["console"] = {**entry, "formatter": console["formatter"], "level": console["level"]}
        return real(config)

    monkeypatch.setattr(logging.config, "dictConfig", with_console)


def _set_up_under_a_capture_that_then_closes(monkeypatch) -> tuple[io.StringIO, io.StringIO]:
    """Logging set up while ``sys.stdout`` is a test's capture; that capture
    closed and the next one in its place, as pytest does between tests.
    Returns (``sys.stdout`` now, ``sys.stderr`` now)."""
    earlier = io.StringIO()
    monkeypatch.setattr(sys, "stdout", earlier)
    logging_config.setup_logging("INFO")
    assert logging_config.drain_logs(5.0)
    earlier.close()
    now_out, now_err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", now_out)
    monkeypatch.setattr(sys, "stderr", now_err)
    return now_out, now_err


def _a_command_prints_json_and_logs_a_failure() -> None:
    """What ``kazma self-check --json`` and ``kazma receipt`` do: a record,
    an ERROR with its traceback (``described_error``), and the result on stdout."""
    logging.getLogger("kazma_core.security.vault").info(RECORD)
    try:
        json.dumps({"started_at": float("nan")}, allow_nan=False)
    except ValueError:
        logging.getLogger("kazma_core.errors").exception(FAILED)
    print(json.dumps({"sections": [{"status": "not_run"}]}))
    assert logging_config.drain_logs(5.0)


def _run_the_command(monkeypatch) -> tuple[str, str]:
    now_out, now_err = _set_up_under_a_capture_that_then_closes(monkeypatch)
    _a_command_prints_json_and_logs_a_failure()
    return now_out.getvalue(), now_err.getvalue()


def test_the_console_writes_to_the_process_stdout_never_the_command_s(fresh_logging, monkeypatch):
    shown, said = _run_the_command(monkeypatch)
    assert "Logging error" not in said and "Traceback" not in said, said
    assert json.loads(shown) == {"sections": [{"status": "not_run"}]}, shown
    assert "Traceback" not in shown and RECORD not in shown
    process = fresh_logging.getvalue()
    assert RECORD in process and FAILED in process and "Traceback" in process, process
    console = [h for h in logging_config._written_handlers if h.get_name() == "console"]
    assert len(console) == 1 and isinstance(console[0], logging_config._ProcessStreamHandler)


def test_control_the_held_console_prints_a_logging_error(fresh_logging, monkeypatch):
    """Negative control 1: the console of 8b4da8030 keeps the closed capture."""
    _console_as(monkeypatch, _HELD_CONSOLE)
    _shown, said = _run_the_command(monkeypatch)
    assert "--- Logging error ---" in said and "I/O operation on closed file" in said, said


def test_control_the_console_following_sys_stdout_breaks_the_json(fresh_logging, monkeypatch):
    """Negative control 2: the console of fcd80a6d9 writes into the command's output."""
    _console_as(monkeypatch, {"()": _FollowsSysStdout})
    shown, _said = _run_the_command(monkeypatch)
    assert RECORD in shown and "Traceback" in shown, shown
    with pytest.raises(json.JSONDecodeError):
        json.loads(shown)


def test_a_closed_process_stdout_skips_the_record_without_a_report(fresh_logging, monkeypatch):
    _now_out, now_err = _set_up_under_a_capture_that_then_closes(monkeypatch)
    fresh_logging.close()
    logging.getLogger("kazma_core.security.vault").info(RECORD)
    assert logging_config.drain_logs(5.0)
    assert now_err.getvalue() == ""
    assert RECORD in Path(logging_config.os.environ["KAZMA_LOG_FILE"]).read_text(encoding="utf-8")


def test_no_process_stdout_skips_the_record(monkeypatch):
    """``pythonw``: no stdout at all."""
    monkeypatch.setattr(sys, "__stdout__", None)
    handler = logging_config._ProcessStreamHandler("stdout")
    handler.emit(logging.LogRecord("x", logging.INFO, __file__, 1, RECORD, None, None))
    handler.flush()


def test_the_handler_names_only_the_two_streams():
    assert logging_config._ProcessStreamHandler("stderr").stream is sys.__stderr__
    with pytest.raises(ValueError):
        logging_config._ProcessStreamHandler("stdin")


# ── Gate 1: no log handler in Kazma or its scripts holds a replaceable stream ──

_PROCESS_STREAMS = {"sys.__stdout__", "sys.__stderr__"}


def _holding_a_stream(rel: str, source: str) -> list[str]:
    """Each place in *source* that gives a handler a stream other than the
    process's own: a ``StreamHandler`` without ``sys.__stdout__`` /
    ``sys.__stderr__``, an ``ext://sys.stdout`` / ``ext://sys.stderr``
    stream, a configuration entry naming ``logging.StreamHandler`` with no
    ``stream`` (it takes ``sys.stderr`` when configured), a ``basicConfig``
    with ``stream=`` or without ``handlers=``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            keys = {k.value: v for k, v in zip(node.keys, node.values, strict=True)
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            named = [v.value for k, v in keys.items()
                     if k in ("class", "()") and isinstance(v, ast.Constant) and isinstance(v.value, str)]
            if any(re.fullmatch(r"(logging\.)?StreamHandler", n) for n in named) and "stream" not in keys:
                found.append(f"{rel}:{node.lineno} {{'class': StreamHandler}} without a stream")
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and re.fullmatch(r"ext://sys\.(stdout|stderr)", node.value)):
            found.append(f"{rel}:{node.lineno} {node.value}")
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        words = {k.arg for k in node.keywords}
        if name == "StreamHandler":
            given = [*node.args, *(k.value for k in node.keywords if k.arg == "stream")]
            if len(given) != 1 or ast.unparse(given[0]) not in _PROCESS_STREAMS:
                found.append(f"{rel}:{node.lineno} StreamHandler({', '.join(ast.unparse(g) for g in given)})")
        elif name == "basicConfig" and ("stream" in words or "handlers" not in words):
            found.append(f"{rel}:{node.lineno} basicConfig() without handlers=")
    return found


def _git_grep(*patterns: str, paths: tuple[str, ...]) -> list[str]:
    args = ["git", "grep", "-l"]
    for pattern in patterns:
        args += ["-e", pattern]
    return subprocess.run([*args, "--", *paths], cwd=ROOT, capture_output=True, text=True,
                          check=False).stdout.split()


_CODE = ("kazma-*/*.py", "kazma-*/**/*.py", "scripts/*.py", "scripts/**/*.py", "deploy/**/*.py",
         ":!kazma-*/**/tests/**", ":!kazma-*/*_tests/**")


def test_no_log_handler_in_kazma_or_its_scripts_holds_a_replaceable_stream():
    named = _git_grep("StreamHandler", "basicConfig", "ext://sys", paths=_CODE)
    assert "kazma-core/kazma_core/logging_config.py" in named and len(named) >= 15, named
    found = []
    for rel in named:
        found += _holding_a_stream(rel, (ROOT / rel).read_text(encoding="utf-8"))
    assert found == []


def test_control_gate_1_finds_each_shape():
    planted = (
        'import logging, sys\n'
        'logging.basicConfig(level=logging.INFO)\n'
        'logging.basicConfig(stream=sys.stderr, handlers=[x])\n'
        'h = logging.StreamHandler(sys.stdout)\n'
        'CONFIG = {"stream": "ext://sys.stdout"}\n'
        'h = logging.StreamHandler()\n'
        'logging.basicConfig(level=1, handlers=[logging.StreamHandler(sys.__stderr__)])\n'
        'h = logging.StreamHandler(stream=sys.__stdout__)\n'
        'CONSOLE = {"class": "logging.StreamHandler", "level": "INFO"}\n'
        'OWN = {"class": "logging.StreamHandler", "stream": "ext://sys.__stderr__"}\n'
        'FILE = {"class": "logging.FileHandler", "filename": "k.log"}\n'
        'MADE = {"()": "StreamHandler"}\n'
    )
    # ast.walk's order is not the file's: compare the places, sorted.
    assert sorted(line.split()[0] for line in _holding_a_stream("p.py", planted)) == [
        "p.py:12", "p.py:2", "p.py:3", "p.py:4", "p.py:5", "p.py:6", "p.py:9"]


# ── Gate 2: only the server's entry points set logging up ─────────────────────

#: (file, function): each sets up a process that serves and prints no result.
SERVER_ENTRIES = {
    ("kazma-cli/kazma_cli/main.py", "_run_serve"): "kazma serve",
    ("kazma-ui/kazma_ui/app.py", "_bootstrap_services"): "the web app's boot (uvicorn's factory in the image)",
    ("kazma-core/kazma_core/agent_runner.py", "main"): "the standalone agent",
}


def _setting_logging_up(rel: str, source: str) -> set[tuple[str, str]]:
    """(file, function) for each use of ``setup_logging`` in *source*: the
    bare name or an attribute (``logging_config.setup_logging()``), called
    or handed on (``asyncio.to_thread(setup_logging)``); ``<module>`` for one
    outside any function. An import binds the name and is not a use."""
    found = set()

    def visit(node: ast.AST, where: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            where = node.name
        named = ((isinstance(node, ast.Name) and node.id == "setup_logging")
                 or (isinstance(node, ast.Attribute) and node.attr == "setup_logging"))
        if named and isinstance(node.ctx, ast.Load):
            found.add((rel, where))
        for child in ast.iter_child_nodes(node):
            visit(child, where)

    visit(ast.parse(source), "<module>")
    return found


def test_only_the_server_entry_points_set_logging_up():
    named = _git_grep("setup_logging", paths=("kazma-*/*.py", "kazma-*/**/*.py", ":!kazma-*/**/tests/**",
                                               ":!kazma-*/*_tests/**", ":!kazma-core/kazma_core/logging_config.py"))
    found = set()
    for rel in named:
        found |= _setting_logging_up(rel, (ROOT / rel).read_text(encoding="utf-8"))
    assert found == set(SERVER_ENTRIES), found ^ set(SERVER_ENTRIES)


def test_control_gate_2_finds_a_command_that_sets_logging_up():
    planted = (
        "def run(argv):\n"
        "    from kazma_core.logging_config import setup_logging\n"
        "    setup_logging()\n"
        "    print('{}')\n"
    )
    assert _setting_logging_up("kazma-cli/kazma_cli/self_check.py", planted) == {
        ("kazma-cli/kazma_cli/self_check.py", "run")}


def test_control_gate_2_finds_an_attribute_call():
    planted = (
        "from kazma_core import logging_config\n"
        "def run(argv):\n"
        "    logging_config.setup_logging('INFO')\n"
    )
    assert _setting_logging_up("kazma-cli/kazma_cli/receipt.py", planted) == {
        ("kazma-cli/kazma_cli/receipt.py", "run")}


def test_control_gate_2_finds_a_module_level_call():
    planted = (
        "import kazma_core.logging_config as lc\n"
        "from kazma_core.logging_config import setup_logging\n"
        "setup_logging()\n"
        "lc.setup_logging()\n"
        "def run(argv):\n"
        "    print('{}')\n"
    )
    assert _setting_logging_up("kazma-cli/kazma_cli/receipt.py", planted) == {
        ("kazma-cli/kazma_cli/receipt.py", "<module>")}
    # An import binds the name: it is not a use.
    assert _setting_logging_up("p.py", "from kazma_core.logging_config import setup_logging\n") == set()


# ── Gate 3: a file copied alone into a bare stage imports the standard library only ──


def _alone_in_a_bare_stage(dockerfile: str) -> list[str]:
    """The ``.py`` files *dockerfile* copies from the repository into a
    stage that installs no package (no ``pip install``, no ``uv``)."""
    files: list[str] = []
    for stage in re.split(r"(?mi)^FROM\s", dockerfile)[1:]:
        if re.search(r"\bpip3?\s+install\b|\buv\s+(pip|sync)\b", stage):
            continue
        for line in re.findall(r"(?mi)^COPY\s+(?!--from)(.+)$", stage):
            files += [part for part in line.split()[:-1] if part.endswith(".py")]
    return files


def _imports_beyond_the_standard_library(source: str) -> set[str]:
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    return imported - set(sys.stdlib_module_names) - {"__future__"}


def test_a_file_copied_alone_into_a_bare_stage_imports_the_standard_library_only():
    dockerfiles = subprocess.run(["git", "ls-files", "--", "Dockerfile", "deploy/**/Dockerfile*"], cwd=ROOT,
                                 capture_output=True, text=True, check=True).stdout.split()
    alone = {rel: _alone_in_a_bare_stage((ROOT / rel).read_text(encoding="utf-8")) for rel in dockerfiles}
    assert "kazma-core/kazma_core/documents/worker_broker.py" in alone["deploy/document-broker/Dockerfile"]
    beyond = {copied: sorted(_imports_beyond_the_standard_library((ROOT / copied).read_text(encoding="utf-8")))
              for files in alone.values() for copied in files}
    assert {copied: names for copied, names in beyond.items() if names} == {}


def test_control_gate_3_finds_kazma_in_the_broker():
    """The broker as fcd80a6d9 had it: ``kazma_core`` imported inside main()."""
    dockerfile = (ROOT / "deploy" / "document-broker" / "Dockerfile").read_text(encoding="utf-8")
    assert _alone_in_a_bare_stage(dockerfile) == ["kazma-core/kazma_core/documents/worker_broker.py"]
    planted = "import logging\n\ndef main():\n    from kazma_core.logging_config import StdStreamHandler\n"
    assert _imports_beyond_the_standard_library(planted) == {"kazma_core"}
    staged = "FROM python AS a\nRUN pip install x\nCOPY a.py /a.py\nFROM python\nCOPY b.py c.txt /opt/\n"
    assert _alone_in_a_bare_stage(staged) == ["b.py"]
