"""The console handler writes to stdout as it is now, never to a stream that
was there when logging was set up.

Found 2026-12-04 (CI on 8b4da8030, Tests shard 3):
test_receipt.py::test_calm_errors_not_a_traceback read "--- Logging error ---"
and a traceback in its captured stderr. ``setup_logging`` runs once per
process (the first ``create_app`` or CLI run in a pytest process) and its
console handler was a ``logging.StreamHandler`` on ``ext://sys.stdout``: it
kept the stream of the moment. When that moment was inside a test with
``capsys``, the stream was the test's capture, closed when the test ended,
and every later record failed on the log writer thread ("I/O operation on
closed file") and printed its traceback into whichever test was capturing
stderr then. Which test came first depended on how CI's shards grouped the
files, so it came and went.

Held here, in this process, without timing: logging set up under one
stdout, that stdout closed and another put in its place, a record written --
no logging error, and the record on the stdout of now. The negative control
is the console handler as it was (the same steps print the logging error).
A closed stdout of now skips the record without a report. The gate: no
console handler in Kazma's code or scripts holds a stream (a
``StreamHandler``, an ``ext://sys.`` stream, a ``basicConfig`` without
``handlers=`` or with ``stream=``), with its planted control.
"""

from __future__ import annotations

import ast
import io
import logging
import logging.config
import subprocess
import sys
from pathlib import Path

import pytest

from kazma_core import logging_config

ROOT = Path(__file__).resolve().parents[1]
RECORD = "[Vault] Stored **** at install scope (first writer)"

#: The console handler of 8b4da8030 and before.
_OLD_CONSOLE = {"class": "logging.StreamHandler", "stream": "ext://sys.stdout"}


@pytest.fixture
def fresh_logging(monkeypatch, tmp_path):
    """``setup_logging`` as a new process runs it, and the root logger, the
    writer thread and the module's state put back after."""
    monkeypatch.setenv("KAZMA_LOG_FILE", str(tmp_path / "kazma.log"))
    monkeypatch.setenv("KAZMA_LOG_LEVEL", "INFO")
    monkeypatch.setenv("KAZMA_LOG_FORMAT", "text")
    monkeypatch.setattr(logging_config, "_logging_configured", False)
    root = logging.getLogger()
    before = (list(root.handlers), root.level, logging_config._listener, logging_config._written_handlers)
    try:
        yield
    finally:
        logging_config._stop_log_writer(5.0)
        for handler in logging_config._written_handlers:
            if handler not in before[0]:
                handler.close()
        root.handlers[:] = before[0]
        root.setLevel(before[1])
        logging_config._listener, logging_config._written_handlers = before[2], before[3]


def _set_up_under_a_capture_that_then_closes(monkeypatch) -> tuple[io.StringIO, io.StringIO]:
    """Logging set up while stdout is a test's capture; that capture closed
    and the next one in its place, as pytest does between tests. Returns
    (stdout now, stderr now)."""
    earlier = io.StringIO()
    monkeypatch.setattr(sys, "stdout", earlier)
    logging_config.setup_logging("INFO")
    assert logging_config.drain_logs(5.0)  # "Logging initialised" written before the close
    earlier.close()
    now_out, now_err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", now_out)
    monkeypatch.setattr(sys, "stderr", now_err)
    return now_out, now_err


def _write_one(monkeypatch) -> tuple[str, str]:
    now_out, now_err = _set_up_under_a_capture_that_then_closes(monkeypatch)
    logging.getLogger("kazma_core.security.vault").info(RECORD)
    assert logging_config.drain_logs(5.0)
    return now_out.getvalue(), now_err.getvalue()


def test_a_record_after_the_first_capture_closed_reaches_stdout_of_now(fresh_logging, monkeypatch):
    shown, said = _write_one(monkeypatch)
    assert "Logging error" not in said and "Traceback" not in said, said
    assert RECORD in shown, shown
    console = [h for h in logging_config._written_handlers if h.get_name() == "console"]
    assert len(console) == 1 and isinstance(console[0], logging_config.StdStreamHandler)


def test_control_the_old_console_handler_prints_a_logging_error(fresh_logging, monkeypatch):
    """The negative control: the console handler as 8b4da8030 configured it
    keeps the closed capture, and the same record prints the error CI read."""
    real = logging.config.dictConfig

    def old_console(config):
        config["handlers"]["console"] = {**_OLD_CONSOLE, "formatter": config["handlers"]["console"]["formatter"],
                                         "level": config["handlers"]["console"]["level"]}
        return real(config)

    monkeypatch.setattr(logging.config, "dictConfig", old_console)
    shown, said = _write_one(monkeypatch)
    assert "--- Logging error ---" in said and "I/O operation on closed file" in said, said
    assert RECORD not in shown


def test_a_closed_stdout_of_now_skips_the_record_without_a_report(fresh_logging, monkeypatch):
    now_out, now_err = _set_up_under_a_capture_that_then_closes(monkeypatch)
    now_out.close()
    logging.getLogger("kazma_core.security.vault").info(RECORD)
    assert logging_config.drain_logs(5.0)
    assert now_err.getvalue() == ""
    assert RECORD in (Path(logging_config.os.environ["KAZMA_LOG_FILE"])).read_text(encoding="utf-8")


def test_the_handler_names_only_the_two_streams():
    assert logging_config.StdStreamHandler("stderr").stream is sys.stderr
    with pytest.raises(ValueError):
        logging_config.StdStreamHandler("stdin")


# ── The gate: no console handler in Kazma's code or scripts holds a stream ──


def _holding_a_stream(rel: str, source: str) -> list[str]:
    """Each place in *source* that makes a handler keep a stream: a
    ``StreamHandler(...)`` call, an ``ext://sys.`` stream, a ``basicConfig``
    with ``stream=`` or without ``handlers=``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("ext://sys."):
            found.append(f"{rel}:{node.lineno} {node.value}")
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        words = {k.arg for k in node.keywords}
        if name == "StreamHandler":
            found.append(f"{rel}:{node.lineno} StreamHandler()")
        elif name == "basicConfig" and ("stream" in words or "handlers" not in words):
            found.append(f"{rel}:{node.lineno} basicConfig() without handlers=")
    return found


def test_no_console_handler_in_kazma_or_its_scripts_holds_a_stream():
    named = subprocess.run(
        ["git", "grep", "-l", "-e", "StreamHandler", "-e", "basicConfig", "-e", "ext://sys", "--",
         "kazma-*/*.py", "kazma-*/**/*.py", "scripts/*.py", "scripts/**/*.py", "deploy/**/*.py"],
        cwd=ROOT, capture_output=True, text=True, check=False).stdout.split()
    assert "kazma-core/kazma_core/logging_config.py" in named and len(named) >= 15, named
    found = []
    for rel in named:
        found += _holding_a_stream(rel, (ROOT / rel).read_text(encoding="utf-8"))
    assert found == []


def test_control_the_gate_finds_each_shape():
    planted = (
        'import logging, sys\n'
        'logging.basicConfig(level=logging.INFO)\n'
        'logging.basicConfig(stream=sys.stderr, handlers=[x])\n'
        'h = logging.StreamHandler(sys.stdout)\n'
        'CONFIG = {"stream": "ext://sys.stdout"}\n'
        'logging.basicConfig(level=1, handlers=[StdStreamHandler("stderr")])\n'
    )
    # ast.walk's order is not the file's: compare the places, sorted.
    assert sorted(line.split()[0] for line in _holding_a_stream("p.py", planted)) == [
        "p.py:2", "p.py:3", "p.py:4", "p.py:5"]
