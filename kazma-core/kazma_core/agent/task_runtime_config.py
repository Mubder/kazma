"""Long-task runtime master switch and per-preset task budgets.

Settings (all install-wide, admin-managed):

- ``agent.task_runtime.enabled`` (bool, default ``True``): the task runtime
  (task plan, step budgets, plan card). Off is the escape hatch: plain
  turns, with no task runtime. On, a task turn is unchanged.
- ``agent.task_budget.<preset>.max_steps``
- ``agent.task_budget.<preset>.max_active_seconds``
- ``agent.task_budget.<preset>.max_tokens``
- ``agent.task_budget.<preset>.max_cost_usd``

Presets: ``standard``, ``long`` (``mission`` aliases ``long``), ``unrestricted``.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "APPROVAL_WAIT_HOURS_KEY",
    "BUDGET_KEYS",
    "DEFAULT_APPROVAL_WAIT_HOURS",
    "TASK_RUNTIME_ENABLED_KEY",
    "approval_wait_hours",
    "cached_task_runtime_enabled",
    "get_task_budget",
    "baseline_recursion_limit",
    "task_recursion_limit",
    "parse_approval_wait_hours",
    "parse_budget_value",
    "task_runtime_enabled",
]

TASK_RUNTIME_ENABLED_KEY = "agent.task_runtime.enabled"
APPROVAL_WAIT_HOURS_KEY = "agent.task_runtime.approval_wait_hours"
DEFAULT_APPROVAL_WAIT_HOURS = 24.0
_APPROVAL_WAIT_HOURS_BOUNDS = (0.1, 168.0)
_last_known_enabled: bool = True

_BUDGET_PRESETS: tuple[str, ...] = ("standard", "long", "unrestricted")

_TASK_BUDGET_DEFAULTS: dict[str, dict[str, int | float]] = {
    "standard": {
        "max_steps": 50,
        "max_active_seconds": 3600,
        "max_tokens": 2_500_000,
        "max_cost_usd": 5.0,
    },
    "long": {
        "max_steps": 300,
        "max_active_seconds": 21600,
        "max_tokens": 15_000_000,
        "max_cost_usd": 30.0,
    },
    "unrestricted": {
        "max_steps": 600,
        "max_active_seconds": 43200,
        "max_tokens": 30_000_000,
        "max_cost_usd": 60.0,
    },
}

#: (type, min, max) per budget field.
_BUDGET_FIELD_BOUNDS: dict[str, tuple[type[int] | type[float], int | float, int | float]] = {
    "max_steps": (int, 1, 5000),
    "max_active_seconds": (int, 60, 604_800),
    "max_tokens": (int, 10_000, 1_000_000_000),
    "max_cost_usd": (float, 0.0, 10_000.0),
}

BUDGET_KEYS: dict[str, tuple[str, str]] = {
    f"agent.task_budget.{preset}.{field}": (preset, field)
    for preset in _BUDGET_PRESETS
    for field in _BUDGET_FIELD_BOUNDS
}

_warned: set[str] = set()


_DEFAULT_RECURSION = 100
_MAX_BASELINE_RECURSION = 500


def baseline_recursion_limit(max_iterations: int) -> int:
    """LangGraph hops for a turn that is not a task turn.

    Settings ``agent.max_iterations`` (already clamped to 5-100) times 5,
    plus 20, and never under 100 or over 500. A preset does not change it.
    """
    raw = int(max_iterations) * 5 + 20
    return min(_MAX_BASELINE_RECURSION, max(_DEFAULT_RECURSION, raw))


def task_recursion_limit(
    *,
    preset: str | None = None,
    max_steps: int | None = None,
) -> int | None:
    """LangGraph hops for a task budget: ``max(100, max_steps * 3 + 20)``.

    ``mission`` is the long preset. None when there is no step count.
    """
    steps = max_steps
    if steps is None and preset is not None:
        norm = str(preset).strip().lower()
        if norm != "mission" and norm not in _BUDGET_PRESETS:
            return None
        steps = int(get_task_budget(norm)["max_steps"])
    if steps is None or int(steps) <= 0:
        return None
    return max(_DEFAULT_RECURSION, int(steps) * 3 + 20)


def _normalize_preset(preset: str | None) -> str:
    """Normalize a preset name (``mission`` aliases ``long``; unknown -> ``standard``)."""
    norm = str(preset or "").strip().lower()
    if norm == "mission":
        return "long"
    if norm in _BUDGET_PRESETS:
        return norm
    return "standard"


def _parse_enabled(raw: Any) -> bool | None:
    """True or False for a value ``agent.task_runtime.enabled`` can hold, else None."""
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return True
    text = str(raw).strip().lower()
    if text in ("true", "1", "on", "yes"):
        return True
    if text in ("false", "0", "off", "no", ""):
        return False
    return None


def parse_budget_value(key: str, raw: Any) -> int | float:
    """Validate and coerce *raw* for a ``agent.task_budget.*`` *key*.

    Raises ``ValueError`` if *key* is unknown or *raw* is out of bounds.
    """
    spec = BUDGET_KEYS.get(key)
    if spec is None:
        raise ValueError(f"unknown task budget key: {key}")
    _, field = spec
    expected_type, lo, hi = _BUDGET_FIELD_BOUNDS[field]
    if isinstance(raw, bool):
        raise ValueError(f"{key} must be a number, not bool")
    try:
        if expected_type is int:
            fval = float(raw)
            if not fval.is_integer():
                raise ValueError(f"{key} must be an integer")
            val: int | float = int(fval)
        else:
            val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number between {lo} and {hi}") from exc
    if val < lo or val > hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return val


def cached_task_runtime_enabled() -> bool:
    """In-memory last observed value of ``agent.task_runtime.enabled`` (zero I/O)."""
    return _last_known_enabled


def task_runtime_enabled() -> bool:
    """True when ``agent.task_runtime.enabled`` is on (settings read: off the loop)."""
    global _last_known_enabled
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(TASK_RUNTIME_ENABLED_KEY, True)
    parsed = _parse_enabled(raw)
    if parsed is None:
        key = repr(raw)
        if key not in _warned:
            _warned.add(key)
            logger.warning(
                "[task_runtime] %s = %s is not on or off; keeping task runtime off",
                TASK_RUNTIME_ENABLED_KEY,
                key,
            )
        _last_known_enabled = False
        return False
    _last_known_enabled = parsed
    return parsed


def parse_approval_wait_hours(raw: Any) -> float:
    """Validate and coerce *raw* for ``agent.task_runtime.approval_wait_hours``."""
    if isinstance(raw, bool):
        raise ValueError(f"{APPROVAL_WAIT_HOURS_KEY} must be a number, not bool")
    lo, hi = _APPROVAL_WAIT_HOURS_BOUNDS
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{APPROVAL_WAIT_HOURS_KEY} must be a number between {lo} and {hi}") from exc
    if val < lo or val > hi:
        raise ValueError(f"{APPROVAL_WAIT_HOURS_KEY} must be between {lo} and {hi}")
    return val


def approval_wait_hours() -> float:
    """Hours a parked long task waits for approval before expiring (off the loop)."""
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(APPROVAL_WAIT_HOURS_KEY, DEFAULT_APPROVAL_WAIT_HOURS)
    try:
        return parse_approval_wait_hours(raw)
    except ValueError:
        return DEFAULT_APPROVAL_WAIT_HOURS


def get_task_budget(preset: str = "standard") -> dict[str, Any]:
    """Return the frozen budget dict for *preset* (settings read: off the loop).

    Shape matches the ``budget`` JSON column of ``task_ledgers``:
    ``{"preset", "max_steps", "max_active_s", "max_tokens", "max_cost_usd"}``.
    """
    from kazma_core.config_store import get_config_store

    norm = _normalize_preset(preset)
    defaults = _TASK_BUDGET_DEFAULTS[norm]
    cs = get_config_store()
    resolved: dict[str, int | float] = {}
    for field, default_val in defaults.items():
        key = f"agent.task_budget.{norm}.{field}"
        raw = cs.get(key, default_val)
        try:
            resolved[field] = parse_budget_value(key, raw)
        except ValueError:
            resolved[field] = default_val
    return {
        "preset": norm,
        "max_steps": int(resolved["max_steps"]),
        "max_active_s": int(resolved["max_active_seconds"]),
        "max_tokens": int(resolved["max_tokens"]),
        "max_cost_usd": float(resolved["max_cost_usd"]),
    }
