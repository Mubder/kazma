"""Supervisor watchdog — heartbeat registry + supervised graph execution envelope.

The final self-healing layer from the long-horizon audit (report §3.2).
Wraps ``graph.ainvoke`` with:

1. **Heartbeats** — graph nodes call :func:`record_heartbeat` each time they
   run, so the watchdog can distinguish "working hard" from "wedged".
2. **Stall detection** — if no heartbeat arrives within
   ``watchdog.stall_threshold_seconds``, the in-flight invoke is cancelled and
   the incident classified as ``STALLED``.
3. **Failure classification** — exceptions are mapped to incident classes
   (``TRANSIENT_LLM``, ``CONTEXT_OVERFLOW``, ``PANIC``) using the existing
   ``LLMError.transient`` / ``LLMError.kind`` taxonomy.
4. **Rollback + reflect + resume** — the turn resumes from the last durable
   LangGraph checkpoint (``ainvoke(None, config)``), with a bounded system
   reflection message injected via ``aupdate_state`` so the model knows a
   recovery happened and should not repeat the failed action.
5. **Escalation** — after ``healing.max_recovery_attempts`` failures the
   exception propagates, preserving the existing honest ``turn_failed``
   behavior (no fabricated answers).

The envelope is OPT-IN: ``KazmaAgent.run()`` uses it only when
``agent.nonstop.enabled`` is true. With the master toggle off, the execution
path is byte-identical to before.

Everything here is best-effort: a watchdog-internal failure never breaks a
turn that would otherwise have succeeded.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

__all__ = [
    "HEARTBEAT_FRESH_S",
    "HEARTBEAT_GRACE_S",
    "HEARTBEAT_INTERVAL_S",
    "IncidentClass",
    "classify_incident",
    "get_heartbeat",
    "get_heartbeat_phase",
    "heartbeat_ticker",
    "is_heartbeat_fresh",
    "record_heartbeat",
    "reset_heartbeat",
    "supervised_invoke",
]

logger = logging.getLogger(__name__)

# ── Heartbeat registry (process-wide, thread-safe) ─────────────────────

#: How often :func:`heartbeat_ticker` stamps liveness during an in-flight
#: tool or model call.
HEARTBEAT_INTERVAL_S = 10.0
#: A heartbeat younger than this proves the turn is actively working and
#: must never be cancelled as stalled/detached or shown as stalled.
HEARTBEAT_FRESH_S = 120.0
#: Extra grace beyond a call's deadline before :func:`heartbeat_ticker`
#: stops stamping so bounded cancellation can unwind cleanly.
HEARTBEAT_GRACE_S = 30.0

_heartbeats: dict[str, float] = {}
_heartbeat_phases: dict[str, str] = {}
_hb_lock = threading.Lock()
# One turn can have several simultaneous bounded calls. Their lifetimes,
# unlike periodic heartbeats, tell us when a ledger update isn't expected.
_in_flight: dict[str, dict[object, float]] = {}


def bounded_call_active(thread_id: str) -> bool:
    now = _now()
    with _hb_lock:
        return any(now < end for end in _in_flight.get(thread_id, {}).values())


# Bounded: heartbeats older than this are swept on write (dead threads).
_HB_TTL_SECONDS = 3600.0


def _now() -> float:
    """Monotonic clock read by the heartbeat registry and watchdog (test-steppable)."""
    return time.monotonic()


def record_heartbeat(thread_id: str, phase: str = "") -> None:
    """Stamp a heartbeat for *thread_id* with an optional *phase*.

    Standard phases: ``"model"``, ``"tool:<name>"``, ``"waiting:<kind>"``,
    or a graph node name at node entry.
    """
    if not thread_id:
        return
    now = _now()
    with _hb_lock:
        _heartbeats[thread_id] = now
        _heartbeat_phases[thread_id] = str(phase or "")
        # Opportunistic sweep so long-running processes don't accumulate
        # entries for finished threads.
        if len(_heartbeats) > 512:
            cutoff = now - _HB_TTL_SECONDS
            for tid in [t for t, ts in _heartbeats.items() if ts < cutoff]:
                _heartbeats.pop(tid, None)
                _heartbeat_phases.pop(tid, None)


def get_heartbeat(thread_id: str) -> float | None:
    """Return the monotonic timestamp of the last heartbeat, or None."""
    with _hb_lock:
        return _heartbeats.get(thread_id)


def get_heartbeat_phase(thread_id: str) -> str:
    """Return the last recorded phase for *thread_id*, or ``""``."""
    with _hb_lock:
        return _heartbeat_phases.get(thread_id, "")


def is_heartbeat_fresh(
    thread_id: str,
    *,
    max_age_s: float = HEARTBEAT_FRESH_S,
    now: float | None = None,
) -> bool:
    """True when *thread_id* has a heartbeat strictly younger than *max_age_s*."""
    hb = get_heartbeat(thread_id)
    if hb is None:
        return False
    _now_val = _now() if now is None else now
    return (_now_val - hb) < max_age_s


def reset_heartbeat(thread_id: str) -> None:
    """Drop a thread's heartbeat (turn end / tests)."""
    with _hb_lock:
        _heartbeats.pop(thread_id, None)
        _heartbeat_phases.pop(thread_id, None)
        _in_flight.pop(thread_id, None)


@asynccontextmanager
async def heartbeat_ticker(
    thread_id: str,
    phase: str,
    *,
    interval_s: float = HEARTBEAT_INTERVAL_S,
    deadline_s: float | None = None,
    provider_bounded: bool = False,
) -> AsyncIterator[None]:
    """Stamp ``record_heartbeat(thread_id, phase=phase)`` every *interval_s*
    while a bounded tool or model call is in flight.

    The ticker only vouches for calls that have a bound:

    - With ``deadline_s > 0``: stamps at entry and every *interval_s* until
      ``deadline_s + HEARTBEAT_GRACE_S`` seconds have elapsed since entry,
      then stops stamping so a wedged call can still be reaped.
    - With ``provider_bounded=True`` (model calls bounded by the provider's
      read timeout): stamps at entry and every *interval_s* while in flight.
    - Otherwise (``deadline_s is None`` or ``<= 0``): stamps ONCE at entry
      (like node entry) and does NOT start a ticker, so the stall rule and
      detached reaper remain the bound.
    """
    tid = (thread_id or "").strip()
    if not tid:
        yield
        return

    started = _now()
    record_heartbeat(tid, phase=phase)

    has_deadline = deadline_s is not None and float(deadline_s) > 0.0
    if not has_deadline and not provider_bounded:
        yield
        return

    max_elapsed = (float(deadline_s) + HEARTBEAT_GRACE_S) if has_deadline else None
    step = max(0.01, float(interval_s))

    async def _tick() -> None:
        while True:
            await asyncio.sleep(step)
            if max_elapsed is not None and (_now() - started) >= max_elapsed:
                return
            record_heartbeat(tid, phase=phase)

    task = asyncio.create_task(_tick(), name=f"hb-ticker-{tid[:8]}")
    token = object()
    with _hb_lock:
        _in_flight.setdefault(tid, {})[token] = started + max_elapsed if max_elapsed else float("inf")
    try:
        yield
    finally:
        with _hb_lock:
            calls = _in_flight.get(tid)
            if calls is not None:
                calls.pop(token, None)
                if not calls:
                    del _in_flight[tid]
        from kazma_core.bounded_cancel import cancel_and_wait

        await cancel_and_wait(task, what=f"heartbeat ticker of {tid[:12]}")


# ── Incident classification ────────────────────────────────────────────


class IncidentClass:
    """Machine-readable incident classes for the recovery state machine."""

    STALLED = "stalled"
    TRANSIENT_LLM = "transient_llm"
    CONTEXT_OVERFLOW = "context_overflow"
    PANIC = "panic"


def classify_incident(exc: BaseException | None, *, stalled: bool = False) -> str:
    """Map an invoke failure (or stall) to an incident class."""
    if stalled:
        return IncidentClass.STALLED
    if exc is None:
        return IncidentClass.PANIC
    kind = str(getattr(exc, "kind", "") or "")
    if kind == "context_overflow":
        return IncidentClass.CONTEXT_OVERFLOW
    if bool(getattr(exc, "transient", False)):
        return IncidentClass.TRANSIENT_LLM
    name = type(exc).__name__
    if name in ("TimeoutError", "ConnectError", "ReadError", "RemoteProtocolError"):
        return IncidentClass.TRANSIENT_LLM
    return IncidentClass.PANIC


def _reflection_text(incident: str, attempt: int, max_attempts: int) -> str:
    guidance = {
        IncidentClass.STALLED: "the previous attempt made no progress and was aborted",
        IncidentClass.TRANSIENT_LLM: "the model provider had a transient failure",
        IncidentClass.CONTEXT_OVERFLOW: "the context window overflowed — be more selective and concise",
        IncidentClass.PANIC: "an unexpected internal error interrupted the turn",
    }.get(incident, "the turn was interrupted")
    return (
        f"[KAZMA RECOVERY] System note: {guidance}. The turn was rolled back "
        f"to the last checkpoint and is being resumed automatically "
        f"(recovery attempt {attempt}/{max_attempts}). Continue the task from "
        "the state below — do NOT repeat the exact action that failed; change "
        "strategy (different tool, smaller scope, or answer with what you have)."
    )


async def supervised_invoke(
    graph: Any,
    initial_state: dict[str, Any] | None,
    config: dict[str, Any],
    *,
    nonstop_config: Any,
    turn_timeout: float,
    invoke_fn: Any,
) -> dict[str, Any]:
    """Invoke *graph* under the self-healing envelope.

    Args:
        graph:          Compiled LangGraph with a checkpointer (required for
                        resume; without one the first failure propagates).
        initial_state:  Full input state for the FIRST attempt. Retries resume
                        from the checkpoint via ``invoke_fn(graph, None, config)``.
        config:         LangGraph config (must carry ``configurable.thread_id``).
        nonstop_config: :class:`NonStopConfig` snapshot.
        turn_timeout:   Per-attempt wall-clock ceiling (seconds; <=0 disables).
        invoke_fn:      Async ``(graph, state, config) -> state``. The only
                        ``graph.ainvoke`` lives in ``kazma_core.agent.turn``.

    Returns the terminal graph state, or raises the final exception after the
    recovery budget is exhausted.
    """
    thread_id = str(config.get("configurable", {}).get("thread_id", ""))
    max_attempts = max(1, int(nonstop_config.healing.max_recovery_attempts))
    stall_s = float(nonstop_config.watchdog.stall_threshold_seconds)
    base = float(nonstop_config.healing.backoff_base_seconds)
    coeff = float(nonstop_config.healing.backoff_coefficient)
    cap = float(nonstop_config.healing.backoff_max_seconds)

    from kazma_core.agent.effect_journal import checkpoint_has_effect, watched_effects

    effects: dict[str, tuple[str, str]] = {}
    state_input: dict[str, Any] | None = initial_state
    last_exc: BaseException | None = None

    for attempt in range(0, max_attempts + 1):  # attempt 0 = original run
        if attempt > 0:
            wait = min(base * (coeff ** (attempt - 1)), cap)
            logger.warning(
                "[Watchdog] Recovery attempt %d/%d for thread=%s in %.1fs",
                attempt,
                max_attempts,
                thread_id,
                wait,
            )
            await asyncio.sleep(wait)

        record_heartbeat(thread_id, phase="starting")
        started = _now()
        # Poll granularity: fine enough to catch stalls near the threshold,
        # coarse enough to stay cheap on healthy turns.
        poll_s = 5.0 if stall_s <= 0 else max(0.1, min(5.0, stall_s / 2.0))
        token = watched_effects.set(effects)
        try:
            invoke_task: asyncio.Task = asyncio.create_task(
                invoke_fn(graph, state_input, config),
                name=f"supervised-invoke-{thread_id[:8]}",
            )
        finally:
            watched_effects.reset(token)
        try:
            while True:
                done, _ = await asyncio.wait({invoke_task}, timeout=poll_s)
                if done:
                    # propagate result or exception
                    return invoke_task.result()
                # Wall-clock ceiling per attempt
                if turn_timeout > 0 and (_now() - started) > turn_timeout:
                    invoke_task.cancel()
                    await _settle(invoke_task)
                    raise TimeoutError(
                        f"turn exceeded wall-clock budget ({turn_timeout:.0f}s)"
                    )
                # Stall check (only meaningful once heartbeats exist).
                # A fresh heartbeat (under HEARTBEAT_FRESH_S) proves a tool or
                # model call is actively ticking and is never cancelled as stalled.
                now_mono = _now()
                hb = get_heartbeat(thread_id)
                if (
                    stall_s > 0
                    and hb is not None
                    and not (stall_s >= 10.0 and is_heartbeat_fresh(thread_id, now=now_mono))
                    and (now_mono - hb) > stall_s
                ):
                    logger.error(
                        "[Watchdog] thread=%s stalled (no heartbeat for %.0fs, phase=%s) — cancelling invoke",
                        thread_id,
                        now_mono - hb,
                        get_heartbeat_phase(thread_id) or "unknown",
                    )
                    invoke_task.cancel()
                    await _settle(invoke_task)
                    raise _Stalled()
        except _Stalled as stall_exc:
            last_exc = stall_exc
            incident = IncidentClass.STALLED
        except asyncio.CancelledError:
            # Outer cancellation (Stop, /abort, the turn's time limit,
            # shutdown) — never swallow it, and never leave the graph run
            # behind: the invoke runs in a task of its own, which this
            # cancellation does not reach by itself (2026-10-15).
            invoke_task.cancel()
            await _settle(invoke_task)
            raise
        except BaseException as exc:  # noqa: BLE001 — classification decides
            last_exc = exc
            incident = classify_incident(exc)

        # ── Recovery decision ────────────────────────────────────────
        if attempt >= max_attempts:
            logger.error(
                "[Watchdog] thread=%s exhausted %d recovery attempts (%s) — escalating",
                thread_id,
                max_attempts,
                incident,
            )
            break

        # ── Rollback: resume from last durable checkpoint ────────────
        # Purge any dangling tool-call tail so the resumed state is valid,
        # then inject a bounded reflection note for the model.
        try:
            from kazma_core.agent.graph_builder import sanitize_tool_chains
            from kazma_core.summarizer import _normalize_msg
            from kazma_core.turn_notes import note_kind

            snap = await graph.aget_state(config)
            vals = getattr(snap, "values", None) or {}
            msgs = [_normalize_msg(m) for m in vals.get("messages", [])]
            # The previous turn can still be the latest readable checkpoint
            # when the first write of this one failed.
            ref, _ = effects.get(thread_id, ("", ""))
            if ref and not checkpoint_has_effect(vals, ref):
                raise ValueError("checkpoint predates the last operation")
            if not msgs or any(
                (initial_state or {}).get(key) and vals.get(key) != initial_state[key]
                for key in ("turn_uid", "created_at")
            ):
                raise ValueError("no checkpoint for this turn")
        except Exception:
            logger.warning("[Watchdog] cannot establish a resume point, no automatic retry", exc_info=True)
            from kazma_core.agent.task_parking import _park_task_effect_uncertain
            from kazma_core.agent.unknown_outcome import check_line
            from kazma_core.language_lock import in_their_language
            from kazma_ui.i18n import t
            from kazma_core.agent.turn_input import extract_latest_user_text

            ref, tool = effects.get(thread_id, ("", ""))
            _, question = await asyncio.to_thread(_park_task_effect_uncertain, thread_id, ref, tool_name=tool)
            if not question:
                if not tool:
                    break
                asked = extract_latest_user_text((initial_state or {}).get("messages", []), image_marker=False)
                question = in_their_language(
                    asked,
                    t("task.checkpoint_unavailable", "en", tool=tool, check=check_line(tool, "en")),
                    t("task.checkpoint_unavailable", "ar", tool=tool, check=check_line(tool, "ar")),
                )
            return {"turn_failed": True, "error_message": question,
                    "messages": [{"role": "assistant", "content": question}]}

        if vals.get("task_status") == "abandoned" or vals.get("turn_failed"):
            return vals
        # A saver can expose pending writes (a tool result, no next node)
        # after a failed put. Only a final answer is already complete.
        if getattr(snap, "next", None) == () and msgs[-1].get("role") == "assistant" and not vals.get("tool_calls_pending"):
            return vals
        if any(getattr(task, "interrupts", ()) for task in getattr(snap, "tasks", ())):
            return vals
        # A pending call must retain its original node, arguments, iteration
        # and call id. Patching history can rewind the graph to a new decision.
        state_input = None
        if vals.get("tool_calls_pending"):
            continue
        try:
            msgs = [m for m in sanitize_tool_chains(msgs) if note_kind(m) != "recovery"]
            msgs.append({"role": "system", "content": _reflection_text(incident, attempt + 1, max_attempts)})
            await graph.aupdate_state(config, {"messages": msgs})
        except Exception:
            logger.warning("[Watchdog] reflection unavailable, keeping the checkpoint", exc_info=True)

    assert last_exc is not None
    raise last_exc


class _Stalled(Exception):
    """Internal: the invoke was cancelled due to heartbeat stall."""


async def _settle(task: asyncio.Task) -> None:
    """Wait briefly for a cancelled invoke task to finish unwinding.

    Prevents 'task was destroyed but it is pending' warnings and lets
    LangGraph checkpoint whatever superstep was in flight.
    """
    try:
        await asyncio.wait({task}, timeout=5.0)
    except Exception:  # noqa: BLE001
        pass
