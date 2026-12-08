"""Turn budgets for a chat that is not running a task.

A turn uses Settings ``agent.max_iterations`` and the hop count derived
from it (:func:`kazma_core.agent.task_runtime_config.baseline_recursion_limit`).
A ``/long`` preset does not raise either number. The preset itself lives
in :mod:`kazma_core.agent.task_preset`.

The repetition detector lives in :mod:`kazma_core.agent.tool_loop_breaker`.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = [
    "record_long_task_event",
    "resolve_turn_budgets",
]

logger = logging.getLogger(__name__)

_MIN_ITER = 5
_MAX_ITER = 100
_DEFAULT_ITER = 15


def resolve_turn_budgets(thread_id: str | None = None) -> dict[str, Any]:
    """Settings baseline budgets for a turn.

    A per-chat preset does not raise them. ``thread_id`` is accepted so
    callers stay; it does not change the numbers. Keys:
    ``max_iterations``, ``recursion_limit``, ``mode``, ``mission_hard_rounds``.
    ``mission_hard_rounds`` is 0: a mission wave does not extend the turn.
    """
    _ = thread_id
    mi = _DEFAULT_ITER
    try:
        from kazma_core.config_store import get_config_store

        mi = int(get_config_store().get("agent.max_iterations", _DEFAULT_ITER))
    except (TypeError, ValueError):
        logger.warning(
            "[long_task] agent.max_iterations is not a whole number; using %s",
            _DEFAULT_ITER,
        )
        mi = _DEFAULT_ITER
    except Exception:
        logger.warning("[long_task] could not read agent.max_iterations", exc_info=True)
        mi = _DEFAULT_ITER
    mi = max(_MIN_ITER, min(_MAX_ITER, mi))
    from kazma_core.agent.task_runtime_config import baseline_recursion_limit

    return {
        "max_iterations": mi,
        "recursion_limit": baseline_recursion_limit(mi),
        "mode": "budget",
        "mission_hard_rounds": 0,
    }


def record_long_task_event(kind: str) -> None:
    """Increment optional Prometheus counter for long-task events."""
    try:
        from kazma_core.metrics import record_long_task

        record_long_task(kind)
    except Exception:
        pass
