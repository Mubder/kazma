"""The console log ends with the test that set it up.

``setup_logging`` runs once per process, and its console handler writes to
the process's own stdout from the log writer thread
(``logging_config._ProcessStreamHandler``). In a test run that is file
descriptor 1: a record the thread writes while pytest has paused its
capture, between a test's phases, goes straight to the run's output. On
2026-12-04 WARNING lines and a traceback holding a test's planted secret
("RuntimeError: PRIVATE-KEY-MATERIAL") came out between test_self_check's
dots. The root conftest calls :func:`drop_the_console` after every test.
The file handler stays: a later test of the same module still finds its
records in the log file.
"""

from __future__ import annotations

import logging
import sys


def _on_a_process_stream(handler: logging.Handler) -> bool:
    """A handler that writes to the process's own stdout or stderr."""
    config = sys.modules.get("kazma_core.logging_config")
    if config is not None and isinstance(handler, config._ProcessStreamHandler):
        return True
    if isinstance(handler, logging.FileHandler) or not isinstance(handler, logging.StreamHandler):
        return False
    stream = handler.stream
    return stream is not None and stream in (sys.__stdout__, sys.__stderr__)


def drop_the_console(root_before: list[logging.Handler]) -> list[str]:
    """Take off what a test left writing to the process's own streams: the
    console of the log writer thread (its records written first), and any
    handler on a process stream the test added to the root logger
    (``logging.basicConfig`` in a tool's ``main()``). *root_before* is the
    root logger's handlers when the test began. Returns what was removed."""
    removed: list[str] = []
    root = logging.getLogger()
    for handler in list(root.handlers):
        if handler not in root_before and _on_a_process_stream(handler):
            root.removeHandler(handler)
            removed.append(f"root:{handler.get_name() or type(handler).__name__}")
    config = sys.modules.get("kazma_core.logging_config")
    if config is None:
        return removed
    kept = [handler for handler in config._written_handlers if not _on_a_process_stream(handler)]
    if len(kept) == len(config._written_handlers):
        return removed
    config.drain_logs(5.0)
    listener = config._listener
    if listener is not None:
        listener.handlers = tuple(handler for handler in listener.handlers if not _on_a_process_stream(handler))
    removed += [f"writer:{handler.get_name()}" for handler in config._written_handlers if handler not in kept]
    config._written_handlers = kept
    return removed
