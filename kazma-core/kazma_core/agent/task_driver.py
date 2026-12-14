"""One turn driver for every Kazma mouth (Spec section 9).

Every surface (Web SSE, Telegram, Discord, Slack, WhatsApp, ``kazma ask``,
ACP, A2A, Scheduled tasks, Sub-agents, approval resumes) runs the supervisor
graph through this module. No other product module calls ``graph.ainvoke``,
``graph.astream_events``, or ``graph.astream`` directly.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, AsyncIterator, Protocol

from kazma_core.agent import task_runtime_config
from kazma_core.agent.supervisor_watchdog import record_heartbeat
from kazma_core.agent.turn_budget import turn_segment_budget
from kazma_core.agent.turn_workspace import turn_workspace

logger = logging.getLogger(__name__)

__all__ = [
    "SurfaceProfile",
    "TurnOutcome",
    "TurnSink",
    "drive_turn",
    "stream_graph",
]


@dataclass(frozen=True)
class SurfaceProfile:
    """Rendering capabilities of a Kazma mouth (changes how progress looks,
    never what the task does)."""

    name: str
    streams: bool = False
    edits_messages: bool = False
    buttons: bool = False
    min_edit_interval_s: float = 0.0
    rtl_blocks: bool = True


class TurnSink(Protocol):
    """Receives graph events from :func:`drive_turn`."""

    async def on_event(self, event: dict[str, Any]) -> None: ...


@dataclass
class TurnOutcome:
    """Result of a single :func:`drive_turn` invocation."""

    state: dict[str, Any]
    parked: bool = False
    interrupt: dict[str, Any] | None = None
    events_seen: int = 0
    raw: Any = None


def _apply_runtime_config(
    config: dict[str, Any] | None,
    *,
    thread_id: str,
    preset: str | None = None,
    runtime_on: bool = False,
) -> dict[str, Any]:
    cfg = dict(config or {})
    configurable = dict(cfg.get("configurable") or {})
    if thread_id and "thread_id" not in configurable:
        configurable["thread_id"] = thread_id
    cfg["configurable"] = configurable
    if runtime_on:
        from kazma_core.agent.task_runtime_config import _BUDGET_PRESETS

        norm_preset = str(preset or "").strip().lower() if preset is not None else ""
        limit: int | None = None
        if norm_preset == "mission" or norm_preset in _BUDGET_PRESETS:
            limit = task_runtime_config.task_recursion_limit(preset=norm_preset)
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
                limit = task_runtime_config.task_recursion_limit(
                    max_steps=int(led.budget["max_steps"]))
            else:
                from kazma_core.agent.task_preset import chat_preset

                limit = task_runtime_config.task_recursion_limit(
                    preset=chat_preset(thread_id))
        if limit is not None:
            # A caller that already raised the hop count (Settings, or a
            # larger preset) is not lowered.
            current = int(cfg.get("recursion_limit") or 0)
            cfg["recursion_limit"] = max(current, int(limit))
    return cfg


def _extract_interrupt_from_result(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        intr = raw.get("__interrupt__")
        if intr:
            first = intr[0] if isinstance(intr, (list, tuple)) else intr
            val = getattr(first, "value", first)
            return dict(val) if isinstance(val, dict) else {"value": val}
    return None


async def stream_graph(
    graph: Any,
    prepared: Any,
    config: dict[str, Any] | None = None,
    *,
    thread_id: str = "",
    enforce_budget: bool = False,
    **kwargs: Any,
) -> AsyncIterator[dict[str, Any]]:
    """Streaming entrypoint — delegates to :func:`drive_turn` via an event queue sink."""
    tid = thread_id or str(((config or {}).get("configurable") or {}).get("thread_id") or "")
    q: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    class _QueueSink:
        async def on_event(self, event: dict[str, Any]) -> None:
            await q.put(("ev", event))

    async def _runner() -> None:
        try:
            await drive_turn(
                graph=graph,
                thread_id=tid,
                graph_input=prepared,
                config=dict(config or {}),
                surface=SurfaceProfile(name="stream", streams=True),
                sink=_QueueSink(),
                enforce_budget=enforce_budget,
                wrap_workspace=False,
                stream_kwargs=kwargs,
            )
        finally:
            await q.put(("end", None))

    task = asyncio.create_task(_runner())
    try:
        while True:
            kind, payload = await q.get()
            if kind == "ev":
                yield payload
            else:
                break
        await task
    finally:
        if not task.done():
            from kazma_core.bounded_cancel import cancel_and_wait

            await cancel_and_wait(task, what=f"task_driver stream {tid[:12]}")


async def drive_turn(
    *,
    graph: Any,
    thread_id: str,
    graph_input: Any,
    config: dict[str, Any],
    surface: SurfaceProfile,
    sink: TurnSink | None = None,
    origin: dict[str, Any] | None = None,
    preset: str | None = None,
    enforce_budget: bool = True,
    wrap_workspace: bool = True,
    stream_kwargs: dict[str, Any] | None = None,
) -> TurnOutcome:
    """Run one turn through the supervisor graph for any mouth.

    This is the ONLY function in product code that invokes ``graph.ainvoke`` or
    ``graph.astream_events``.

    The thread is held as driven for the whole run (``task_liveness.driving``):
    a message that comes meanwhile steers its task. A new turn that opens on
    a task whose record says ``running`` while nothing drives it ends that
    task first, and the turn's answer says so (``_end_task_left_running``).
    """
    runtime_on = await asyncio.to_thread(task_runtime_config.task_runtime_enabled)
    # A new turn is named here, whatever mouth it came through: its user
    # message keeps the id its surface gave it, or gets one.
    from kazma_core.agent.turn_identity import open_turn

    opened = open_turn(graph_input)
    if runtime_on and thread_id and opened:
        await _end_task_left_running(thread_id, opened, graph_input)
    cfg = await asyncio.to_thread(
        _apply_runtime_config,
        config,
        thread_id=thread_id,
        preset=preset,
        runtime_on=runtime_on,
    )
    if thread_id:
        record_heartbeat(thread_id, phase="driver")
    from kazma_core.agent.task_liveness import driving

    # Held for the whole run, the approval park included: a message that
    # comes meanwhile steers the task (task_liveness).
    with driving(thread_id):
        if runtime_on and thread_id:
            from langgraph.types import Command as _LGCommand

            if graph_input is None or isinstance(graph_input, _LGCommand):
                from kazma_core.agent.task_parking import resume_parked_task

                await asyncio.to_thread(resume_parked_task, thread_id, approval=graph_input is not None)

        events_seen = 0
        raw: Any = {}
        skw = dict(stream_kwargs or {})
        skw.setdefault("version", "v2")

        import time as _time

        _t_start = _time.monotonic()
        try:
            async with turn_segment_budget(
                graph, cfg, thread_id=thread_id, input_state=graph_input, enforce=enforce_budget,
            ) as segment:
                if segment.refused:
                    return TurnOutcome(state=dict(segment.state or {}), parked=False, events_seen=0, raw=segment.state)
                from contextlib import nullcontext

                ws_ctx = turn_workspace(graph, graph_input, cfg) if wrap_workspace else nullcontext(graph_input)
                async with ws_ctx as prepared:
                    if surface.streams and sink is not None and hasattr(graph, "astream_events"):
                        async for ev in graph.astream_events(prepared, config=cfg, **skw):
                            events_seen += 1
                            await sink.on_event(ev)
                            if isinstance(ev, dict) and ev.get("event") == "on_chain_end":
                                out = (ev.get("data") or {}).get("output")
                                if isinstance(out, dict):
                                    raw = out
                    else:
                        raw = await graph.ainvoke(prepared, cfg)
        finally:
            if runtime_on and thread_id:
                _elapsed_s = max(0.0, _time.monotonic() - _t_start)
                try:
                    from kazma_core.agent.task_parking import record_active_seconds

                    await asyncio.to_thread(record_active_seconds, thread_id, _elapsed_s)
                except (RuntimeError, ValueError, OSError, LookupError):
                    logger.warning("[task_driver] active_s update skipped", exc_info=True)

        intr = _extract_interrupt_from_result(raw)
        if intr is None and hasattr(graph, "aget_state"):
            from kazma_core.agent.turn import peek_interrupt

            intr = await peek_interrupt(graph, cfg)

        if runtime_on and thread_id and intr is not None and intr.get("type") != "hard_steer":
            try:
                from kazma_core.agent.task_parking import park_task_for_approval

                _gate_ref = str(intr.get("interrupt_id") or intr.get("gate_id") or "")
                await asyncio.to_thread(park_task_for_approval, thread_id, _gate_ref)
            except (RuntimeError, ValueError, OSError, LookupError):
                logger.debug("[task_driver] task parking skipped", exc_info=True)

        state = dict(raw) if isinstance(raw, dict) else {}
        if origin and "_origin" not in state:
            state["_origin"] = dict(origin)
        return TurnOutcome(
            state=state,
            parked=intr is not None,
            interrupt=intr,
            events_seen=events_seen,
            raw=raw,
        )


async def _end_task_left_running(thread_id: str, turn_uid: str, graph_input: Any) -> None:
    """A new turn opening on a task its record says is running while nothing
    drives it -- its turn died: a restart the start pass did not continue, a
    crash, a cut-off turn -- ends that task (``task_liveness``) before the
    turn reads the record for its limits or its task note, and keeps what it
    ended in the turn's state, for the answer to say (``turn_tasks``). It
    took every message of the chat as a steer nothing read (2026-12).

    A task that ended with messages in its inbox nothing read (a Stop, a
    budget stop at a start, a turn cut before its answer) has them taken
    here, once, and the answer says they were not read."""
    from kazma_core.agent.task_liveness import end_task_without_a_turn, take_unread_of_ended_task
    from kazma_core.agent.turn_tasks import KEY, with_ended

    ended = await asyncio.to_thread(end_task_without_a_turn, thread_id)
    if ended is None:
        ended = await asyncio.to_thread(take_unread_of_ended_task, thread_id)
    if ended is not None and isinstance(graph_input, dict):
        graph_input[KEY] = with_ended(turn_uid, ended)
