"""Long-task mode — aligned ReAct + LangGraph budgets for deep audits.

Orthogonal to YOLO (HITL bypass). Long-task only raises capacity ceilings
and is thread-scoped (like YOLO) with optional global defaults from Settings.

Resolution order for a turn:
  1. Active ``long_task.{thread_id}`` (slash ``/long on``)
  2. Global ``agent.max_iterations`` + derived recursion
  3. Safe defaults (15 / 100)

ConfigStore keys:
  - ``long_task.{holder}`` — per-chat enable payload: the chat's thread id,
    and once Spaces is enforced the person too (``<thread>~<account>``,
    ``safety.grant_holder.holder``): one member's ``/long`` or
    ``/unrestricted`` -- and the YOLO window it slides -- is theirs alone
    (the Spaces S2-05 review)
  - ``agent.max_iterations`` — baseline when long-task is OFF (Settings)
  - ``agent.long_task.default_enabled`` — optional default ON for new chats
  - ``agent.long_task.default_preset`` — chat|deep|research
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from typing import Any

__all__ = [
    "PRESETS",
    "clamp_iterations",
    "consume_continue_context",
    "consume_long_task_turn",
    "derive_recursion_limit",
    "detect_tool_loop",
    "disable_long_task",
    "enable_long_task",
    "format_status_message",
    "get_progress_sender",
    "is_continuation_reply",
    "is_long_task_active",
    "is_mission_mode",
    "long_task_status",
    "maybe_heartbeat",
    "mission_hard_rounds",
    "mission_recursion_limit",
    "pause_long_task",
    "pause_long_task_for_abort",
    "record_long_task_event",
    "reset_progress_sender",
    "resolve_turn_budgets",
    "set_progress_sender",
    "store_continue_context",
]

_ProgressSender = Callable[[str], Awaitable[None] | None]
_progress_sender: ContextVar[_ProgressSender | None] = ContextVar(
    "kazma_long_task_progress_sender", default=None
)

logger = logging.getLogger(__name__)

# Chat / Deep / Research — max_iterations (ReAct supervisor rounds)
PRESETS: dict[str, int] = {
    "chat": 15,
    "deep": 30,
    "research": 40,
}

_DEFAULT_TTL_SECONDS = 30 * 60  # 30 min — a /long from hours ago must NOT haunt the thread
# Unified /unrestricted: ONE clock for mission+YOLO, sliding (refreshed on
# every user turn), default 60 min of INACTIVITY. 0/off = until-disabled.
_UNRESTRICTED_DEFAULT_TTL = 3600
_MIN_ITER = 5
_MAX_ITER = 100  # budget-mode soft ceiling
_MIN_RECURSION = 50
_MAX_RECURSION = 500  # budget-mode LangGraph cap
_MAX_MISSION_ITER = 2000
_MAX_MISSION_RECURSION = 5000
_DEFAULT_ITER = 15
_DEFAULT_RECURSION = 100


def clamp_iterations(
    value: Any,
    *,
    default: int = _DEFAULT_ITER,
    hard_cap: int | None = None,
) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    cap = hard_cap if hard_cap is not None else _MAX_ITER
    return max(_MIN_ITER, min(cap, n))


def derive_recursion_limit(
    max_iterations: int,
    *,
    preset: str | None = None,
    thread_id: str | None = None,
) -> int:
    """LangGraph node-hop budget aligned with ReAct rounds.

    When ``agent.task_runtime.enabled`` is on (Spec section 4.4):
    - If an explicit known task-runtime *preset* (``standard``/``long``/
      ``mission``/``unrestricted``) is given, returns ``max_steps * 3 + 20``.
    - Else if *thread_id* has an active runtime task with a frozen ledger
      budget, returns that frozen ``max_steps * 3 + 20``.
    - Otherwise (no active runtime task, or unknown legacy preset name),
      leaves today's legacy formula untouched (never collapses unknown presets
      to Standard).
    """
    from kazma_core.agent.task_runtime_config import (
        _BUDGET_PRESETS,
        get_task_budget,
        task_runtime_enabled,
    )

    if task_runtime_enabled():
        if preset is not None:
            norm = str(preset).strip().lower()
            if norm == "mission" or norm in _BUDGET_PRESETS:
                budget = get_task_budget(norm)
                return max(_DEFAULT_RECURSION, int(budget["max_steps"]) * 3 + 20)
        elif thread_id:
            from kazma_core.agent.task_ledger import get_ledger_store

            led = get_ledger_store().active_for(thread_id)
            if (
                led is not None
                and led.task_id
                and led.task_state in ("running", "waiting")
                and isinstance(led.budget, dict)
                and int(led.budget.get("max_steps") or 0) > 0
            ):
                return max(_DEFAULT_RECURSION, int(led.budget["max_steps"]) * 3 + 20)
    mi = clamp_iterations(max_iterations)
    raw = mi * 5 + 20
    # Env absolute cap (ops safety)
    env_cap = (os.environ.get("KAZMA_LONG_TASK_MAX_RECURSION") or "").strip()
    cap = _MAX_RECURSION
    if env_cap.isdigit():
        cap = max(_MIN_RECURSION, min(_MAX_RECURSION, int(env_cap)))
    return min(cap, max(_DEFAULT_RECURSION, raw))


def _ttl_seconds() -> int:
    """``/long`` lifetime. A number is seconds, at least 60 (``0`` is 60);
    ``off`` / ``none`` / ``infinite`` mean no expiry. Unlike
    :func:`unrestricted_ttl_seconds`, where ``0`` is documented to the user
    as "until /unrestricted off" (``tests/test_ttl_env_parsing.py``)."""
    raw = (os.environ.get("KAZMA_LONG_TASK_TTL_SECONDS") or "").strip()
    if raw.isdigit():
        return max(60, int(raw))
    if raw in ("off", "none", "infinite"):
        return 0
    return _DEFAULT_TTL_SECONDS


def unrestricted_ttl_seconds() -> int:
    """Single sliding TTL for unified /unrestricted (mission + YOLO).

    Env ``KAZMA_UNRESTRICTED_TTL_SECONDS`` (0/off = until /unrestricted off).
    The clock refreshes on every user turn — it expires after N minutes of
    INACTIVITY, never mid-conversation.
    """
    raw = (os.environ.get("KAZMA_UNRESTRICTED_TTL_SECONDS") or "").strip()
    if raw.isdigit():
        return max(60, int(raw)) if int(raw) > 0 else 0
    if raw in ("0", "off", "none", "infinite"):
        return 0
    return _UNRESTRICTED_DEFAULT_TTL


def _env_max_iter_cap() -> int:
    raw = (os.environ.get("KAZMA_LONG_TASK_MAX_ITER") or "").strip()
    if raw.isdigit():
        return max(_MIN_ITER, min(_MAX_ITER, int(raw)))
    return _MAX_ITER


def _baseline_iterations() -> int:
    try:
        from kazma_core.config_store import get_config_store

        return clamp_iterations(
            get_config_store().get("agent.max_iterations", _DEFAULT_ITER)
        )
    except Exception:
        return _DEFAULT_ITER


def mission_hard_rounds() -> int:
    """Safety ceiling for mission mode (real run-until-done cap).

    Not infinite — ops must be able to stop runaway cost/loops. Default 500
    tool rounds (~hours of work). Override with ``KAZMA_MISSION_MAX_ROUNDS``.
    """
    raw = (os.environ.get("KAZMA_MISSION_MAX_ROUNDS") or "").strip()
    if raw.isdigit():
        return max(40, min(_MAX_MISSION_ITER, int(raw)))
    return 500


def mission_recursion_limit() -> int:
    """LangGraph node-hop budget for mission (must track hard rounds)."""
    raw = (os.environ.get("KAZMA_MISSION_RECURSION") or "").strip()
    if raw.isdigit():
        return max(500, min(_MAX_MISSION_RECURSION, int(raw)))
    # ~5 hops × hard rounds, capped
    return min(_MAX_MISSION_RECURSION, max(500, mission_hard_rounds() * 5))


def _record_key(thread_id: str | None) -> str:
    """The settings key of *thread_id*'s long-task record for the person
    bound now (``safety.grant_holder.holder``); ``""`` for none (no chat, or
    Spaces enforced and nobody bound: no record is made or read)."""
    from kazma_core.safety.grant_holder import holder

    key_holder = holder(thread_id)
    return f"long_task.{key_holder}" if key_holder else ""


def enable_long_task(
    thread_id: str,
    *,
    actor: str = "unknown",
    preset: str = "research",
    max_iterations: int | None = None,
    mode: str = "budget",
    remaining_turns: int | None = None,
    unified: bool = False,
) -> dict[str, Any]:
    """Enable long-task mode for *thread_id*. Returns status dict.

    Modes:
      - ``budget`` (default): raised soft ceilings (Research = 40, never
        below the Settings baseline). Still force-stops and may reply
        PARTIAL — user must continue.
      - ``mission``: true run-until-done for this chat — ``max_iterations``
        and LangGraph recursion are set to the mission hard wall (default
        500 rounds / ~2500 steps). Not literally infinite (cost, process
        lifetime, hard wall) but no soft 40-round PARTIAL stop.
      - ``unified=True`` (mission + YOLO via /unrestricted): ONE clock for
        both knobs — a single sliding TTL (default 60 min of inactivity,
        refreshed on every user turn; ``KAZMA_UNRESTRICTED_TTL_SECONDS``,
        0 = until disabled). No per-turn metering: the turn counter is not
        enforced, so "unrestricted" cannot run out of covered turns. The
        paired YOLO record is armed with the same expiry by the caller
        (capacity_commands) and re-slid together in
        :func:`consume_long_task_turn`.
    """
    from kazma_core.config_store import get_config_store

    mode_key = (mode or "budget").strip().lower()
    if mode_key in ("mission", "unlimited", "unbounded", "auto", "full"):
        mode_key = "mission"
    else:
        mode_key = "budget"

    preset_key = (preset or "research").strip().lower()
    if preset_key in ("mission", "unlimited", "unbounded"):
        mode_key = "mission"
        preset_key = "mission"

    if mode_key == "mission":
        # Real ceiling = hard wall. Optional custom max raises within mission cap.
        hard = mission_hard_rounds()
        if max_iterations is not None:
            mi = clamp_iterations(max_iterations, hard_cap=_MAX_MISSION_ITER)
            mi = max(mi, PRESETS["research"])
            hard = max(hard, mi)
        else:
            mi = hard
        recursion = mission_recursion_limit()
        # Keep recursion aligned if hard wall raised via custom max
        recursion = max(recursion, min(_MAX_MISSION_RECURSION, mi * 5))
        preset_key = "mission"
    else:
        if max_iterations is not None:
            mi = clamp_iterations(max_iterations)
            preset_key = "custom"
        elif preset_key in PRESETS:
            mi = PRESETS[preset_key]
        elif preset_key.isdigit():
            mi = clamp_iterations(int(preset_key))
            preset_key = "custom"
        else:
            preset_key = "research"
            mi = PRESETS["research"]

        mi = min(mi, _env_max_iter_cap())
        if preset_key != "custom":
            # A budget preset only ever raises the ceiling: on an install whose
            # Settings baseline is above it, "/long on" set 40 tool rounds where
            # the chat had 100 (live 2026-11-15). An explicit number stays.
            mi = max(mi, _baseline_iterations())
        recursion = derive_recursion_limit(mi)
        hard = mi

    now = time.time()
    if unified:
        ttl = unrestricted_ttl_seconds()
    else:
        ttl = _ttl_seconds()
    if remaining_turns is None:
        # Mission is a multi-follow-up job; budget /long is one task turn.
        turns = 3 if mode_key == "mission" else 1
    else:
        try:
            turns = max(1, min(20, int(remaining_turns)))
        except (TypeError, ValueError):
            turns = 1
    if unified:
        # Turn metering is OFF under /unrestricted — the sliding TTL is the
        # only clock. Large sentinel so legacy decrement paths are no-ops.
        turns = 100_000
    payload = {
        "enabled": True,
        "mode": mode_key,
        "preset": preset_key,
        "max_iterations": mi,
        "recursion_limit": recursion,
        "mission_hard_rounds": hard,
        "since": now,
        "actor": actor,
        "ttl_seconds": ttl,
        "expires_at": (now + ttl) if ttl > 0 else None,
        "unified": bool(unified),
        # Slots for upcoming user turns. consume() decrements at the START of
        # a real prompt; expire when a new turn finds remaining <= 0. Do NOT
        # expire in long_task_status() on 0 — that used to kill the budget
        # on the first task after /long (the turn that should benefit).
        "remaining_turns": turns,
    }
    key = _record_key(thread_id)
    if not key:
        # Spaces enforced and nobody bound: a budget for no one is not made.
        return long_task_status(thread_id)
    get_config_store().set(key, payload, category="agent")
    record_long_task_event("enable_mission" if mode_key == "mission" else "enable")
    logger.info(
        "[long_task] ENABLED thread=%s actor=%s mode=%s preset=%s max_iter=%s "
        "recursion=%s hard=%s ttl=%s",
        thread_id,
        actor,
        mode_key,
        payload["preset"],
        mi,
        recursion,
        hard,
        ttl or "none",
    )
    return long_task_status(thread_id)


def disable_long_task(thread_id: str, *, actor: str = "unknown") -> None:
    from kazma_core.config_store import get_config_store

    key = _record_key(thread_id)
    if key:
        get_config_store().delete(key)
    record_long_task_event("disable")
    logger.info("[long_task] DISABLED thread=%s actor=%s", thread_id, actor)


def consume_long_task_turn(thread_id: str | None) -> str | None:
    """Account one real user turn against the long_task budget.

    Returns a user-facing notice string when a **unified /unrestricted**
    record JUST expired (loud-once); None otherwise.

    Non-unified (budget/mission): decrements ``remaining_turns`` at the START
    of a new user turn — the structural fix for stale-budget runaway. After
    the turn resolves, the NEXT user message decrements remaining_turns; when
    it hits 0, the long_task auto-expires and max_iterations resets to
    baseline.

    Unified (/unrestricted): NO turn metering — instead the single sliding
    TTL is refreshed (both this record and the paired YOLO grant move to
    ``now + ttl``), so an active chat never hits the wall. Expiry fires only
    after N minutes of inactivity, and the discovering turn returns the
    notice so the transport can tell the user once.

    Call this from EVERY entry point (ws_chat, sse_chat, gateway) before
    initial_supervisor_state resolves the budget — all call sites are past
    the slash intercepts, so parser-eaten command replies never consume.
    """
    if not thread_id:
        return None
    try:
        from kazma_core.config_store import get_config_store

        key = _record_key(thread_id)
        if not key:
            return None
        cs = get_config_store()
        raw = cs.get(key)
        if not raw or not isinstance(raw, dict) or not raw.get("enabled"):
            return None
        # Paused after a Partial — no turns are eaten while idle; a later
        # /long re-enable or TTL expiry resolves the record.
        if raw.get("paused"):
            return None

        if raw.get("unified"):
            expires = raw.get("expires_at")
            if expires is not None:
                try:
                    if time.time() > float(expires):
                        cs.delete(key)
                        logger.info(
                            "[long_task] UNRESTRICTED EXPIRED thread=%s (inactivity TTL)",
                            thread_id[:12],
                        )
                        return (
                            "⚠️ **Unrestricted expired** (idle timeout) — this turn ran "
                            "as a normal one. Send `/unrestricted` to re-arm full power."
                        )
                except (TypeError, ValueError):
                    pass
            # Slide the single clock: both records to now + ttl.
            ttl = int(raw.get("ttl_seconds") or unrestricted_ttl_seconds())
            if ttl > 0:
                new_expiry = time.time() + ttl
                raw["expires_at"] = new_expiry
                cs.set(key, raw, category="agent")
                try:
                    from kazma_core.safety.yolo import slide_yolo_expiry

                    slide_yolo_expiry(thread_id, new_expiry)
                except Exception:
                    logger.debug("[long_task] yolo slide skipped", exc_info=True)
                logger.debug(
                    "[long_task] unrestricted clock refreshed thread=%s (+%ss)",
                    thread_id[:12], ttl,
                )
            return None

        remaining = int(raw.get("remaining_turns", 1))
        # Enabling /long is intercepted (no consume). The first real prompt
        # after enable must still receive the raised budget. Expire only when
        # a *new* turn arrives and no slots remain.
        if remaining <= 0:
            cs.delete(key)
            logger.info(
                "[long_task] EXPIRED thread=%s (turn-count exhausted at consume)",
                thread_id[:12],
            )
            return None
        raw["remaining_turns"] = remaining - 1
        cs.set(key, raw, category="agent")
        logger.info(
            "[long_task] turn consumed thread=%s remaining_turns=%d",
            thread_id[:12], remaining - 1,
        )
        return None
    except Exception:
        logger.debug("[long_task] consume_long_task_turn failed", exc_info=True)
        return None


def is_long_task_active(thread_id: str | None) -> bool:
    if not thread_id:
        return False
    return bool(long_task_status(thread_id).get("active"))


def long_task_status(thread_id: str) -> dict[str, Any]:
    """Structured status; auto-disables on TTL expiry OR turn-count exhaustion."""
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    key = _record_key(thread_id)
    raw = cs.get(key) if key else None
    if not raw or not isinstance(raw, dict) or not raw.get("enabled"):
        return {
            "active": False,
            "thread_id": thread_id,
            "max_iterations": _baseline_iterations(),
            "recursion_limit": derive_recursion_limit(_baseline_iterations()),
        }

    expires = raw.get("expires_at")
    if expires is not None:
        try:
            if time.time() > float(expires):
                cs.delete(key)
                logger.info("[long_task] EXPIRED thread=%s (TTL)", thread_id)
                return {
                    "active": False,
                    "thread_id": thread_id,
                    "expired": True,
                    "max_iterations": _baseline_iterations(),
                    "recursion_limit": derive_recursion_limit(_baseline_iterations()),
                }
        except (TypeError, ValueError):
            pass

    # Paused after a Partial (budget-exhausted) result: report INACTIVE with
    # baseline budgets so new commands run as fresh, normal turns — no
    # mission framing, no raised iteration ceilings. The record survives
    # (TTL still applies) so /long status can show the paused state
    # (deep-audit 2026-08-19 Telegram desync).
    if raw.get("paused"):
        return {
            "active": False,
            "thread_id": thread_id,
            "paused": True,
            "paused_reason": raw.get("paused_reason"),
            "max_iterations": _baseline_iterations(),
            "recursion_limit": derive_recursion_limit(_baseline_iterations()),
        }

    # Turn-count is owned by consume_long_task_turn() (expire at the *next*
    # prompt when remaining already hit 0). Status must stay active for the
    # turn that just consumed the last slot, or /long never applies.
    unified = bool(raw.get("unified"))
    remaining_turns = None if unified else int(raw.get("remaining_turns", 1))

    remaining = None
    if expires is not None:
        try:
            remaining = max(0, int(float(expires) - time.time()))
        except (TypeError, ValueError):
            remaining = None

    mode = str(raw.get("mode") or "budget").lower()
    if mode not in ("budget", "mission"):
        mode = "budget"

    if mode == "mission":
        hard = int(
            raw.get("mission_hard_rounds")
            or raw.get("max_iterations")
            or mission_hard_rounds()
        )
        hard = max(40, min(_MAX_MISSION_ITER, hard))
        mi = clamp_iterations(
            raw.get("max_iterations", hard),
            hard_cap=_MAX_MISSION_ITER,
        )
        # Mission ceiling is the hard wall — never re-clamp to budget 100.
        mi = min(_MAX_MISSION_ITER, max(mi, hard, PRESETS["research"]))
        recursion = int(raw.get("recursion_limit") or mission_recursion_limit())
        recursion = max(
            recursion,
            mission_recursion_limit(),
            min(_MAX_MISSION_RECURSION, mi * 5),
        )
        recursion = min(_MAX_MISSION_RECURSION, max(500, recursion))
    else:
        mi = clamp_iterations(raw.get("max_iterations", PRESETS["research"]))
        recursion = int(raw.get("recursion_limit") or derive_recursion_limit(mi))
        recursion = min(_MAX_RECURSION, max(_MIN_RECURSION, recursion))
        hard = mi

    return {
        "active": True,
        "thread_id": thread_id,
        "mode": mode,
        "preset": raw.get("preset", "research"),
        "unified": unified,
        "max_iterations": mi,
        "recursion_limit": recursion,
        "mission_hard_rounds": hard,
        "actor": raw.get("actor", "unknown"),
        "since": raw.get("since"),
        "ttl_seconds": raw.get("ttl_seconds"),
        "expires_at": expires,
        "remaining_seconds": remaining,
        "remaining_turns": remaining_turns,
    }


def is_mission_mode(thread_id: str | None) -> bool:
    """True when this thread should auto-extend past soft max_iterations."""
    if not thread_id:
        return False
    st = long_task_status(thread_id)
    return bool(st.get("active") and st.get("mode") == "mission")


def resolve_turn_budgets(thread_id: str | None = None) -> dict[str, Any]:
    """Return effective budgets for a turn.

    Keys: ``max_iterations``, ``recursion_limit``, ``mode`` (budget|mission),
    ``mission_hard_rounds``. Prefer active per-thread long-task; else Settings
    baseline (and optional global long-task default).
    """
    if thread_id:
        st = long_task_status(thread_id)
        if st.get("active"):
            return {
                "max_iterations": int(st["max_iterations"]),
                "recursion_limit": int(st["recursion_limit"]),
                "mode": str(st.get("mode") or "budget"),
                "mission_hard_rounds": int(
                    st.get("mission_hard_rounds") or st["max_iterations"]
                ),
            }

    mi = _baseline_iterations()
    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        default_on = cs.get("agent.long_task.default_enabled") in (
            True, 1, "1", "true", "yes", "on",
        )
        if default_on and not (thread_id and long_task_status(thread_id).get("active")):
            preset = str(cs.get("agent.long_task.default_preset") or "research").lower()
            if preset in PRESETS:
                mi = max(mi, PRESETS[preset])  # never below the Settings baseline
            # else keep baseline max_iterations from Settings
    except Exception:
        pass

    # Always derive recursion from iterations so Research (40) cannot fight
    # a hard-coded recursion_limit of 100.
    return {
        "max_iterations": mi,
        "recursion_limit": derive_recursion_limit(mi),
        "mode": "budget",
        "mission_hard_rounds": mi,
    }


def format_status_message(thread_id: str) -> str:
    """User-facing status for ``/long`` / ``/long status``."""
    st = long_task_status(thread_id)
    if not st.get("active"):
        base = resolve_turn_budgets(None)
        return (
            "📋 **Long-task mode is OFF** for this chat.\n"
            f"Baseline: {base['max_iterations']} tool rounds · "
            f"~{base['recursion_limit']} graph steps.\n"
            "**Budget mode** (still stops & asks you to continue):\n"
            "  `/long on` · `/long deep` · `/long research`\n"
            "**Mission mode** (auto-continues until done or hard safety wall):\n"
            "  `/long mission`  or  `/mission on`\n"
            "**Both** (budget + skip HITL): `/long yolo` · `/unrestricted`\n"
            "HITL is a separate knob — `/yolo` alone does not raise the round cap."
        )
    rem = st.get("remaining_seconds")
    ttl_note = f"Expires in ~{rem // 60}m." if rem is not None else "No auto-expiry."
    if st.get("unified"):
        hard = st.get("mission_hard_rounds", mission_hard_rounds())
        return (
            "🔥 **UNRESTRICTED ON** — mission + YOLO, one clock.\n"
            f"Tool rounds: **{st['max_iterations']}** · "
            f"graph steps ~**{st['recursion_limit']}** · "
            f"hard wall: **{hard}**.\n"
            "**No turn limit** — the mode stays armed for this chat.\n"
            + (
                f"Expires after **~{int(rem) // 60}m of inactivity** "
                "(every message refreshes the clock)."
                if rem is not None
                else "No auto-expiry — until `/unrestricted off`."
            )
            + "\nDanger tools run without approval. Disable both: `/unrestricted off`"
        )
    if st.get("mode") == "mission":
        hard = st.get("mission_hard_rounds", mission_hard_rounds())
        return (
            "🚀 **MISSION mode ON** — run until done (or hard safety wall).\n"
            f"Tool rounds: **{st['max_iterations']}** · "
            f"graph steps ~**{st['recursion_limit']}** · "
            f"hard wall: **{hard}**.\n"
            f"{ttl_note}\n"
            "This is **not** infinite (cost, process lifetime, hard wall). "
            "It **is** far past Research/40 PARTIAL stops.\n"
            "HITL still on unless `/yolo`. Disable: `/long off`"
        )
    return (
        f"🧠 **Long-task BUDGET mode ON** ({st.get('preset', 'research')}).\n"
        f"Soft ceiling: **{st['max_iterations']}** tool rounds · "
        f"**~{st['recursion_limit']}** graph steps — then forced answer "
        f"(may say PARTIAL).\n"
        f"{ttl_note}\n"
        "For real long runs without the soft stop: `/long mission`\n"
        "Budget + YOLO: `/long yolo`. Disable budget: `/long off`"
    )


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
    if not await asyncio.to_thread(is_long_task_active, thread_id):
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


# ── Continue protocol (partial summary for "Proceed") ────────────────────

# A reply that means "keep going on the prior (budget-exhausted) task".
# STRICT on purpose: a false positive reframes a brand-new command as the
# continuation of a stale mission (the 2026-08-19 Telegram desync —
# "Sweep for social media accounts" got "Saved." instead of executing),
# while a false negative only costs context that is already visible in the
# conversation history (the user saw the Partial reply).
_CONTINUATION_RE = re.compile(
    r"\b(?:proceed|continue|cont|go\s*on|keep\s*going|carry\s*on|"
    r"yes|yeah|yep|ok|okay|finish|wrap\s*up|wrapup|"
    r"كمل|كممل|اكمل|أكمل|إكمل|تابع|نعم|يلا|زين)\b",
    re.IGNORECASE,
)
# Vowel marks (harakat, shadda, sukun, superscript alef) and the tatweel: a
# reply is read with or without them. The budget stop asks for "كمل", and
# only "كمّل" (with its shadda) was recognised (2026-11-05).
_ARABIC_MARKS_RE = re.compile("[\u064b-\u065f\u0670\u0640]")


def is_continuation_reply(text: str | None) -> bool:
    """Whether *text* reads as 'continue the prior task' (vs a new command).

    Short replies only (≤ 8 words): anything longer is overwhelmingly a
    new instruction or a preference statement and MUST NOT trigger the
    continuation directive. Empty text (voice with no transcript, media
    captions) defaults to continuation — matching the pre-gating behavior.
    Arabic is compared without its vowel marks.
    """
    t = (text or "").strip()
    if not t:
        return True
    if len(t.split()) > 8:
        return False
    return bool(_CONTINUATION_RE.search(_ARABIC_MARKS_RE.sub("", t)))


async def pause_long_task_for_abort(thread_id: str | None) -> None:
    """Pause the chat's long task when its turn is aborted (2026-11, FA-148).

    Both abort paths (the web chat's and the chat apps' ``/abort``) left an
    active ``/long`` -- budget, mission or ``/unrestricted`` -- running, so
    the next message ran without a time limit under mission framing; AGENTS
    25B said ``/abort`` cleared it. A settings read and write: in a thread.
    Never raises: the abort itself has already happened.
    """
    import asyncio

    try:
        await asyncio.to_thread(pause_long_task, thread_id, reason="aborted")
    except Exception:  # noqa: BLE001 - the abort stands; the pause is said
        logger.warning("[long_task] the long task of %s was not paused at abort",
                       str(thread_id or "")[:12], exc_info=True)


def pause_long_task(thread_id: str | None, *, reason: str = "budget_exhausted") -> None:
    """Pause an active long task after a Partial (budget-exhausted) result.

    A Partial used to leave the mission silently ACTIVE: every subsequent
    user message ran under mission budgets + mission framing, so fresh
    commands kept being interpreted as notes for the stale mission (the
    2026-08-19 Telegram desync). Paused returns the thread to baseline
    budgets and normal (non-mission) framing; the record survives for
    ``/long status`` until TTL expiry, and a later ``/long`` re-enable
    always works.
    """
    if not thread_id:
        return
    from kazma_core.config_store import get_config_store

    key = _record_key(thread_id)
    if not key:
        return
    cs = get_config_store()
    raw = cs.get(key)
    if not isinstance(raw, dict) or not raw.get("enabled") or raw.get("paused"):
        return
    raw["paused"] = True
    raw["paused_reason"] = reason
    raw["paused_at"] = time.time()
    cs.set(key, raw, category="agent")
    record_long_task_event("task_paused")
    logger.info(
        "[long_task] PAUSED thread=%s reason=%s", thread_id[:12], reason
    )


def store_continue_context(
    thread_id: str,
    *,
    summary: str,
    reason: str = "budget_exhausted",
) -> None:
    """Persist salvaged progress so the next 'Proceed' turn can continue cleanly."""
    if not thread_id or not (summary or "").strip():
        return
    from kazma_core.config_store import get_config_store

    payload = {
        "summary": summary.strip()[:6000],
        "reason": reason,
        "stored_at": time.time(),
    }
    get_config_store().set(
        f"long_task.continue.{thread_id}", payload, category="agent"
    )
    record_long_task_event("continue_stored")
    logger.info(
        "[long_task] continue context stored thread=%s chars=%d reason=%s",
        thread_id,
        len(payload["summary"]),
        reason,
    )


def consume_continue_context(
    thread_id: str | None,
    *,
    user_text: str | None = None,
) -> str | None:
    """Return and clear stored continue context, or None.

    When *user_text* is provided, the salvage is ONLY returned when the
    reply reads as a continuation ("Proceed", "yes", …). A brand-new
    command must NOT be prefixed with the budget-exhausted continuation
    directive — that reframed fresh commands as notes for a stale mission
    (the 2026-08-19 Telegram desync: "Sweep for social media accounts"
    got "Saved." instead of executing). The stored context is cleared
    either way: the salvage summary is already in the conversation
    history (the user saw the Partial reply), so a stale directive must
    never leak into a later turn.
    """
    if not thread_id:
        return None
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    key = f"long_task.continue.{thread_id}"
    raw = cs.get(key)
    if not isinstance(raw, dict):
        return None
    summary = str(raw.get("summary") or "").strip()
    try:
        cs.delete(key)
    except Exception:
        # Left in place, the stale directive is offered again on a later
        # "proceed" -- the leak this clear exists to stop (AGENTS.md §25 A).
        logger.warning(
            "[long_task] could not clear the continue context for thread %s",
            thread_id, exc_info=True,
        )
    if not summary:
        return None
    if user_text is not None and not is_continuation_reply(user_text):
        logger.info(
            "[long_task] continue context dropped — new command (not a "
            "continuation reply) thread=%s",
            thread_id[:12],
        )
        return None
    record_long_task_event("continue_consumed")
    return (
        "[LONG-TASK CONTINUE CONTEXT — prior turn hit a budget limit]\n"
        "You already gathered the following. Do **not** re-do this work. "
        "Only pursue remaining gaps and produce a final report. "
        "IMPORTANT: if the user's latest message is a NEW task rather than "
        "a continuation, treat it as a fresh instruction and ignore this "
        "directive entirely.\n\n"
        f"{summary}\n"
        "[/LONG-TASK CONTINUE CONTEXT]"
    )


# ── Anti-loop detection ──────────────────────────────────────────────────


def normalized_tool_signature(name: str, arguments: Any) -> str:
    """Digit-normalized signature — repetition detector for PAGING loops.

    Exact arg hashing allows a model that pages through
    a blob in slices (``substr(hex(checkpoint), 40001, 40000)`` → ``80001``
    → ``120001`` …) to never repeat. Collapsing digits to ``#`` makes every
    page of the same query shape identical, which is exactly the pathology
    the loop breaker must catch (2026-08-27 live incident: 26+ iterations
    of one-python_exec-per-page on checkpoints.db, no final answer).
    """
    import json as _json
    import re as _re

    try:
        blob = _json.dumps(arguments, sort_keys=True, default=str, ensure_ascii=False)
    except Exception:
        blob = str(arguments)
    # Long digit runs only. Collapsing EVERY digit also collapses
    # "/src/module_0.py" and "/src/module_8.py" into one signature, so
    # reading nine numbered files tripped the breaker as a paging loop --
    # while the call site's own comment promised "distinct real work
    # (different files, different tweet bodies) does not" count. A breaker
    # that stops legitimate numbered iteration is worse than no breaker,
    # because it fails exactly the long multi-step tasks it exists to
    # protect, and it does so silently.
    #
    # Paging offsets are large by nature (40001 -> 80001 -> 120001); index
    # numbers in real work are small. Four digits separates them cleanly.
    # The residual gap is a paging loop with small offsets, which produces
    # distinct signatures and is left to the iteration-budget divert.
    #
    # A platform id is longer than a paging offset (an X post id is 17-19
    # digits). Those stay, or four deletes of four posts are one loop and
    # the next call is refused (2026-12-07). The rule lives in
    # tool_loop_breaker.collapse_paging_digits.
    from kazma_core.agent.tool_loop_breaker import collapse_paging_digits

    blob = collapse_paging_digits(blob)
    blob = _re.sub(r"\s+", " ", blob).strip()
    return f"{name}:{blob[:140]}"


def detect_tool_loop(
    signatures: list[str],
    *,
    window: int = 12,
    max_repeats: int = 3,
) -> str | None:
    """If the same tool+args signature repeats too often, return that signature."""
    if not signatures:
        return None
    recent = signatures[-window:]
    counts: dict[str, int] = {}
    for sig in recent:
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] >= max_repeats:
            return sig
    return None


# ── Metrics ──────────────────────────────────────────────────────────────


def record_long_task_event(kind: str) -> None:
    """Increment optional Prometheus counter for long-task events."""
    try:
        from kazma_core.metrics import record_long_task

        record_long_task(kind)
    except Exception:
        pass
