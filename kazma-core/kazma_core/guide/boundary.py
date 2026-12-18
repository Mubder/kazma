"""The Kazma Guide's one boundary for an ordinary failure of what it reads.

Help reads Kazma's state, the memory model and the install's own checks.
Any of them may raise an exception class no list can name: a model
library's own error, derived from Exception directly, escaped a list of
kinds, reached the server's error log and quoted the question (the Guide
re-review, R3). :func:`contained` is the one place such a failure stops:
the caller's fallback answers, the log names the exception's type only (a
library's message may quote what it was given), and a cancel, an interrupt
or an exit (BaseException, not Exception) goes on.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeVar

__all__ = ["contained"]

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


def contained(what: str, fallback: _T, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
    """``fn(*args, **kwargs)``, or *fallback* when it raises an ordinary
    exception: said in the log as *what* and the exception's type, never its
    words. Blocking as *fn* is."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # the Guide's one boundary (module docstring)
        logger.warning("[guide] %s failed (%s): Help answers without it", what, type(exc).__name__)
        return fallback
