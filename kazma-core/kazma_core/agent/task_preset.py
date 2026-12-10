"""The budget preset for a chat's next task.

``/long`` (and the composer's Long button, and ``mission``) chooses Long.
``/unrestricted`` chooses Unrestricted. ``/long off`` returns to Standard.
The record is the settings key ``long_task.{holder}`` — the same key and
Spaces rule as before — and a new record holds only ``preset``, ``actor``
and ``since``. No record means Standard. An older record is read once:
an enabled preset of ``research``, ``deep``, ``chat`` or ``custom`` is
Long, and ``unified`` is Unrestricted. Other old fields are ignored.

The YOLO grant ``/unrestricted`` also arms lives in ``safety.yolo`` with its
own expiry. This module does not touch it.
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "chat_preset",
    "clear_chat_preset",
    "preset_status_reply",
    "set_chat_preset",
]

_PRESETS = ("standard", "long", "unrestricted")


def _record_key(thread_id: str | None) -> str:
    """The settings key of *thread_id*'s preset for the person bound now.

    ``""`` when there is no chat, or Spaces is enforced and nobody is bound:
    no record is made or read.
    """
    from kazma_core.safety.grant_holder import holder

    key_holder = holder(thread_id)
    return f"long_task.{key_holder}" if key_holder else ""


# Names the old ``/long`` command stored. An enabled one is Long now.
_OLD_LONG_PRESETS = frozenset({"research", "deep", "chat", "custom"})


def _normalize(preset: str | None) -> str:
    norm = str(preset or "").strip().lower()
    if norm == "mission":
        return "long"
    if norm in _PRESETS:
        return norm
    return "standard"


def _flag_on(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _read_preset(raw: dict[str, Any]) -> str:
    """Map a stored record to standard, long or unrestricted.

    A current record is its ``preset``. An old enabled preset (``research``,
    ``deep``, ``chat``, ``custom``) is Long. ``unified`` is Unrestricted.
    Every other old field is ignored.
    """
    if _flag_on(raw.get("unified")):
        return "unrestricted"
    preset = str(raw.get("preset") or "").strip().lower()
    if preset in _PRESETS or preset == "mission":
        return _normalize(preset)
    enabled = raw.get("enabled", True)
    if preset in _OLD_LONG_PRESETS and _flag_on(enabled):
        return "long"
    return "standard"


def chat_preset(thread_id: str | None) -> str:
    """``standard``, ``long`` or ``unrestricted`` for *thread_id*."""
    if not thread_id:
        return "standard"
    from kazma_core.config_store import get_config_store

    key = _record_key(thread_id)
    if not key:
        return "standard"
    raw = get_config_store().get(key)
    if not isinstance(raw, dict):
        return "standard"
    return _read_preset(raw)


def set_chat_preset(thread_id: str, preset: str, *, actor: str = "unknown") -> str:
    """Store *preset* for *thread_id*. Standard deletes the record.

    Returns the preset now in force (``standard`` when nothing was stored).
    """
    from kazma_core.config_store import get_config_store

    chosen = _normalize(preset)
    key = _record_key(thread_id)
    if not key:
        return "standard"
    store = get_config_store()
    if chosen == "standard":
        store.delete(key)
        logger.info("[task_preset] standard thread=%s actor=%s", thread_id, actor)
        return "standard"
    store.set(
        key,
        {"preset": chosen, "actor": actor, "since": time.time()},
        category="agent",
    )
    logger.info("[task_preset] %s thread=%s actor=%s", chosen, thread_id, actor)
    return chosen


def clear_chat_preset(thread_id: str, *, actor: str = "unknown") -> None:
    """Back to Standard."""
    set_chat_preset(thread_id, "standard", actor=actor)


def preset_status_reply(thread_id: str, user_text: str | None = None) -> str:
    """The preset and its budget numbers, in the language of *user_text*."""
    from kazma_core.agent.task_runtime_config import get_task_budget
    from kazma_core.language_lock import in_their_language

    preset = chat_preset(thread_id)
    budget = get_task_budget(preset)
    names_en = {"standard": "Standard", "long": "Long", "unrestricted": "Unrestricted"}
    names_ar = {"standard": "عادي", "long": "مطوّل", "unrestricted": "بلا قيود"}
    steps = budget["max_steps"]
    active = budget["max_active_s"]
    tokens = budget["max_tokens"]
    cost = budget["max_cost_usd"]
    english = (
        f"Preset: {names_en[preset]}.\n"
        f"Steps: {steps}. Active time: {active} s. "
        f"Tokens: {tokens}. Cost: ${cost:g}."
    )
    arabic = (
        f"الإعداد: {names_ar[preset]}.\n"
        f"الخطوات: {steps}. الوقت النشط: {active} ث. "
        f"الرموز: {tokens}. التكلفة: ${cost:g}."
    )
    return in_their_language(user_text, english, arabic)


def _preset_record(thread_id: str | None) -> dict[str, Any] | None:
    """The stored record, or None. For tests and the status path."""
    if not thread_id:
        return None
    from kazma_core.config_store import get_config_store

    key = _record_key(thread_id)
    if not key:
        return None
    raw = get_config_store().get(key)
    return raw if isinstance(raw, dict) else None
