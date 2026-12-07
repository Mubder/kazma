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

from kazma_core.agent.long_task import derive_recursion_limit
from kazma_core.agent.supervisor_watchdog import record_heartbeat
from kazma_core.agent.task_runtime_config import task_runtime_enabled
from kazma_core.agent.turn_budget import turn_segment_budget
from kazma_core.agent.turn_workspace import turn_workspace

logger = logging.getLogger(__name__)

__all__ = [
    "SurfaceProfile",
    "TurnOutcome",
    "TurnSink",
    "drive_turn",
    "invoke_graph",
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
        if norm_preset == "mission" or norm_preset in _BUDGET_PRESETS:
            cfg["recursion_limit"] = derive_recursion_limit(
                int(cfg.get("recursion_limit") or 100),
                preset=norm_preset,
            )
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
                cfg["recursion_limit"] = derive_recursion_limit(
                    int(cfg.get("recursion_limit") or 100),
                    thread_id=thread_id,
                )
    return cfg


def _extract_interrupt_from_result(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        intr = raw.get("__interrupt__")
        if intr:
            first = intr[0] if isinstance(intr, (list, tuple)) else intr
            val = getattr(first, "value", first)
            return dict(val) if isinstance(val, dict) else {"value": val}
    return None


async def invoke_graph(
    graph: Any,
    prepared: Any,
    config: dict[str, Any],
    *,
    thread_id: str = "",
    enforce_budget: bool = False,
) -> Any:
    """The single ``graph.ainvoke`` gate in product code."""
    tid = thread_id or str((config.get("configurable") or {}).get("thread_id") or "")
    cfg = await asyncio.to_thread(
        _apply_runtime_config, config, thread_id=tid, runtime_on=await asyncio.to_thread(task_runtime_enabled),
    )
    if tid:
        record_heartbeat(tid, phase="driver")
    async with turn_segment_budget(
        graph, cfg, thread_id=tid, input_state=prepared, enforce=enforce_budget,
    ) as segment:
        if segment.refused:
            return segment.state
        return await graph.ainvoke(prepared, cfg)


async def stream_graph(
    graph: Any,
    prepared: Any,
    config: dict[str, Any] | None = None,
    *,
    thread_id: str = "",
    enforce_budget: bool = False,
    **kwargs: Any,
) -> AsyncIterator[dict[str, Any]]:
    """The single ``graph.astream_events`` gate in product code."""
    kwargs.setdefault("version", "v2")
    tid = thread_id or str(((config or {}).get("configurable") or {}).get("thread_id") or "")
    cfg = await asyncio.to_thread(
        _apply_runtime_config, config, thread_id=tid, runtime_on=await asyncio.to_thread(task_runtime_enabled),
    )
    if tid:
        record_heartbeat(tid, phase="driver")
    async with turn_segment_budget(
        graph, cfg, thread_id=tid, input_state=prepared, enforce=enforce_budget,
    ) as segment:
        if segment.refused:
            return
        async for ev in graph.astream_events(prepared, config=cfg, **kwargs):
            yield ev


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
) -> TurnOutcome:
    """Run one turn through the supervisor graph for any mouth."""
    cfg = await asyncio.to_thread(
        _apply_runtime_config,
        config,
        thread_id=thread_id,
        preset=preset,
        runtime_on=await asyncio.to_thread(task_runtime_enabled),
    )
    if thread_id:
        record_heartbeat(thread_id, phase="driver")

    events_seen = 0
    raw: Any = {}
    async with turn_segment_budget(
        graph, cfg, thread_id=thread_id, input_state=graph_input, enforce=enforce_budget,
    ) as segment:
        if segment.refused:
            return TurnOutcome(state=dict(segment.state or {}), parked=False, events_seen=0)
        async with turn_workspace(graph, graph_input, cfg) as prepared:
            if surface.streams and sink is not None and hasattr(graph, "astream_events"):
                async for ev in graph.astream_events(prepared, config=cfg, version="v2"):
                    events_seen += 1
                    await sink.on_event(ev)
                    if isinstance(ev, dict) and ev.get("event") == "on_chain_end":
                        out = (ev.get("data") or {}).get("output")
                        if isinstance(out, dict):
                            raw = out
            else:
                raw = await graph.ainvoke(prepared, cfg)

    intr = _extract_interrupt_from_result(raw)
    if intr is None and hasattr(graph, "aget_state"):
        from kazma_core.agent.turn import peek_interrupt

        intr = await peek_interrupt(graph, cfg)

    state = dict(raw) if isinstance(raw, dict) else {}
    if origin and "_origin" not in state:
        state["_origin"] = dict(origin)
    return TurnOutcome(
        state=state,
        parked=intr is not None,
        interrupt=intr,
        events_seen=events_seen,
    )
