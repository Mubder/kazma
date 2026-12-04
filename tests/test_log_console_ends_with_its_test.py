"""The console log ends with the test that set it up (2026-12-04).

The console writes to the process's own stdout from the log writer thread.
A test that left logging set up let that thread write, while pytest had
paused its capture, straight into the run's output: WARNING lines and a
traceback with a planted secret ("RuntimeError: PRIVATE-KEY-MATERIAL")
between test_self_check's dots. The root conftest's
``_log_console_ends_with_its_test`` takes the console (and any handler on a
process stream a test added to the root logger) off after every test
(tests/_log_console.py).

Held two ways. In this process: logging set up, the console dropped, a
record written -- nothing on the process's stdout, the record in the file.
In a child pytest run without capture (``-s``), so whatever the console
writes is in the run's output: the first test sets logging up and leaves
it, the second logs a planted traceback. With the guard on the run's output
has none of it; with the guard off (KAZMA_TEST_LOG_CONSOLE_GUARD=0) it has
the planted traceback: the negative control.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from kazma_core import logging_config
from tests._log_console import drop_the_console
from tests.test_console_is_the_process_stream import fresh_logging  # noqa: F401 -- the fixture

REPO = Path(__file__).resolve().parents[1]
HERE = "tests/test_log_console_ends_with_its_test.py"
_PROBE = "KAZMA_LOG_CONSOLE_PROBE"
PLANTED = "PRIVATE-KEY-MATERIAL"
LINE = "a record from a later test"


def test_logging_is_set_up_here_and_left(monkeypatch, tmp_path):
    """First of the pair: logging set up and left, as a create_app test leaves it."""
    if not os.environ.get(_PROBE):
        return
    monkeypatch.setenv("KAZMA_LOG_FILE", str(tmp_path / "kazma.log"))
    monkeypatch.setattr(logging_config, "_logging_configured", False)
    logging_config.setup_logging("INFO")
    assert logging_config.drain_logs(5.0)


def test_a_later_test_logs_a_traceback():
    """Second of the pair: a WARNING with a traceback, written by the thread."""
    if not os.environ.get(_PROBE):
        return
    try:
        raise RuntimeError(PLANTED)
    except RuntimeError:
        logging.getLogger("kazma_core.errors").warning(LINE, exc_info=True)
    assert logging_config.drain_logs(5.0)


def _pair(**env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider",
         f"{HERE}::test_logging_is_set_up_here_and_left", f"{HERE}::test_a_later_test_logs_a_traceback"],
        cwd=str(REPO), env={**os.environ, _PROBE: "1", **env},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )


def test_a_later_test_s_record_never_reaches_the_run_output():
    if os.environ.get(_PROBE):
        return
    run = _pair()
    assert run.returncode == 0, run.stdout[-2000:]
    assert "2 passed" in run.stdout, run.stdout[-2000:]
    assert PLANTED not in run.stdout + run.stderr and LINE not in run.stdout + run.stderr, run.stdout[-2000:]


def test_control_without_the_guard_the_traceback_reaches_the_run_output():
    if os.environ.get(_PROBE):
        return
    run = _pair(KAZMA_TEST_LOG_CONSOLE_GUARD="0")
    assert run.returncode == 0, run.stdout[-2000:]
    assert LINE in run.stdout and f"RuntimeError: {PLANTED}" in run.stdout, run.stdout[-2000:]


def test_the_console_comes_off_and_the_file_keeps_the_record(fresh_logging):  # noqa: F811
    logging_config.setup_logging("INFO")
    assert logging_config.drain_logs(5.0)
    shown_at_setup = fresh_logging.getvalue()
    assert shown_at_setup, "the console wrote nothing at setup"
    removed = drop_the_console(list(logging.getLogger().handlers))
    assert removed == ["writer:console"], removed
    logging.getLogger("kazma_core.errors").warning(LINE)
    assert logging_config.drain_logs(5.0)
    assert fresh_logging.getvalue() == shown_at_setup
    assert LINE in Path(os.environ["KAZMA_LOG_FILE"]).read_text(encoding="utf-8")
    assert [h.get_name() for h in logging_config._written_handlers] == ["file"]


def test_a_root_handler_a_test_added_on_a_process_stream_comes_off():
    root = logging.getLogger()
    kept = logging.StreamHandler(sys.__stderr__)
    root.addHandler(kept)
    try:
        before = list(root.handlers)
        added = logging.StreamHandler(sys.__stderr__)
        own_file = logging.StreamHandler(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
        root.addHandler(added)
        root.addHandler(own_file)
        try:
            removed = drop_the_console(before)
            assert added not in root.handlers and kept in root.handlers and own_file in root.handlers
            assert removed == ["root:StreamHandler"], removed
        finally:
            root.removeHandler(own_file)
            own_file.stream.close()
    finally:
        root.removeHandler(kept)
