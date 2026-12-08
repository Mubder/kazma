"""Turn budgets for a chat that is not running a task.

A turn uses Settings ``agent.max_iterations`` and the hop count derived
from it (:func:`kazma_core.agent.task_runtime_config.baseline_recursion_limit`).
A ``/long`` preset does not raise either number. The preset itself lives
in :mod:`kazma_core.agent.task_preset`.

The progress sender is what the gateway sets so a long turn can post a
short note. The loop detector lives in :mod:`kazma_core.agent.tool_loop_breaker`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from typing import Any

__all__ = [
    "get_progress_sender",
    "maybe_heartbeat",
    "record_long_task_event",
    "reset_progress_sender",
    "resolve_turn_budgets",
    "set_progress_sender",
]

_ProgressSender = Callable[[str], Awaitable[None] | None]
_progress_sender: ContextVar[_ProgressSender | None] = ContextVar(
    "kazma_long_task_progress_sender", default=None
)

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


def _is_long_task_active(thread_id: str | None) -> bool:
    """The chat's next task uses a raised preset (not Standard)."""
    if not thread_id:
        return False
    from kazma_core.agent.task_preset import chat_preset

    return chat_preset(thread_id) != "standard"


# ── Progress sender (gateway sets before ainvoke for heartbeats) ─────────


def set_progress_sender(sender: _ProgressSender | None) -> Token:
    return _progress_sender.set(sender)


def reset_progress_sender(token: Token) -> None:
    _progress_sender.reset(token)


def get_progress_sender() -> _ProgressSender | None:
    return _progress_sender.get()


async def maybe_heartbeat(
    *,
    thread_id: str | None,
    iteration: int,
    max_iterations: int,
    last_tools: list[str] | None = None,
) -> None:
    """Send a short progress note every 5 rounds when long-task is active."""
    if not thread_id or iteration <= 0 or iteration % 5 != 0:
        return
    # The chat's long-task record is settings state (audit 2026-10-26 AUD-111).
    if not await asyncio.to_thread(_is_long_task_active, thread_id):
        # Still heartbeat when default long-task or deep budgets
        budgets = await asyncio.to_thread(resolve_turn_budgets, thread_id)
        if budgets["max_iterations"] < 25:
            return
    sender = get_progress_sender()
    if sender is None:
        return
    tools = ", ".join((last_tools or [])[:4]) or "tools"
    text = (
        f"⏳ Long task progress: round **{iteration}/{max_iterations}** "
        f"(recent: {tools}). Still working…"
    )
    try:
        result = sender(text)
        if hasattr(result, "__await__"):
            await result  # type: ignore[misc]
        record_long_task_event("heartbeat")
    except Exception:
        logger.debug("[long_task] heartbeat send failed", exc_info=True)


def record_long_task_event(kind: str) -> None:
    """Increment optional Prometheus counter for long-task events."""
    try:
        from kazma_core.metrics import record_long_task

        record_long_task(kind)
    except Exception:
        pass
