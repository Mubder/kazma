"""Turn budgets for a chat.

Settings ``agent.max_iterations`` is the tool-round cap of a turn that has
no running task. The LangGraph hop count is that setting's own count, or
the chat's task preset when the preset's count is higher
(:func:`kazma_core.agent.task_runtime_config.task_recursion_limit`). A
preset never lowers the Settings count. The preset itself lives in
:mod:`kazma_core.agent.task_preset`.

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


def resolve_turn_budgets(
    thread_id: str | None = None, *, preset: str | None = None,
) -> dict[str, Any]:
    """Budgets for one turn.

    ``max_iterations`` is Settings ``agent.max_iterations`` (5–100). A
    preset does not change it. ``recursion_limit`` is the hop count of
    that setting, or of the chat's task preset when the preset allows
    more hops. ``mission_hard_rounds`` is 0: a mission wave does not
    extend the turn.

    *preset* stands for the chat's own when no chat is named: a chat with
    nothing saved yet budgets as the preset every new chat starts with
    (the capacity bar's draft). A named chat's own preset always wins.
    """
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
    from kazma_core.agent.task_runtime_config import (
        baseline_recursion_limit,
        task_recursion_limit,
    )

    hops = baseline_recursion_limit(mi)
    chosen = preset
    if thread_id:
        from kazma_core.agent.task_preset import chat_preset

        chosen = chat_preset(thread_id)
    if chosen:
        preset_hops = task_recursion_limit(preset=chosen)
        if preset_hops:
            hops = max(hops, int(preset_hops))
    return {
        "max_iterations": mi,
        "recursion_limit": hops,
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
