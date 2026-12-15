"""The ``task_plan`` tool — structured plan mutations for the long-task runtime.

Closed JSON schema (``additionalProperties: false``). Every refusal before
writing raises :class:`~kazma_core.agent.tool_refusal.RefusedBeforeEffect`.
Every SQLite store call runs off the event loop through ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar, Token
import json
import logging
import threading
import time
import uuid
from typing import Any

from kazma_core.agent.task_ledger import (
    MAX_GOAL_PROMPT_CHARS,
    MAX_STEPS,
    LedgerStep,
    TaskLedger,
    get_ledger_store,
)
from kazma_core.agent import task_runtime_config
from kazma_core.agent.task_runtime_config import get_task_budget
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.spaces.threads import ThreadInAnotherSpace

logger = logging.getLogger(__name__)

__all__ = [
    "register_task_plan_tool",
    "reset_current_task_iteration",
    "set_current_task_iteration",
]

_current_task_iteration: ContextVar[int] = ContextVar("_current_task_iteration", default=0)

#: One plan write at a time: each reads the task's record, changes it and
#: saves it, and two of the model's calls in one hop (closing steps 2 and 3
#: together) read the same record, so the second save dropped the first
#: claim (live burn-in, 2026-12-09). A write takes milliseconds.
_PLAN_WRITE = threading.Lock()


def _persist(store: Any, led: TaskLedger) -> None:
    """Save the ledger, then tell the mouth that is showing the plan.

    A save the store refuses -- the task was forgotten, stopped or aborted
    after this copy was read (``TaskLedgerStore.save`` is False) -- wrote
    nothing, and the call says so (:class:`RefusedBeforeEffect`). The model
    was told ``ok: true`` and went on planning a task that no longer
    existed (2026-12).

    The plan is the model's words, written unasked even after recalled
    outside memory (``outside_text_fetch.TASK_BOOKKEEPING``): the record
    keeps what this turn had read from outside, and shows it every turn the
    plan is shown (``memory.outside_source.note_stamp``, 2026-12)."""
    from kazma_core.memory.outside_source import note_stamp

    led.stamp(note_stamp("task_plan"))
    if not store.save(led):
        raise RefusedBeforeEffect(
            "Error: this task was stopped or forgotten while the plan was being changed; nothing was "
            "written. Do not continue it: answer the user, or start again only if they ask.")
    from kazma_core.agent.plan_card import notify_plan

    notify_plan(led.thread_id)


def set_current_task_iteration(iteration: int) -> Token[int]:
    return _current_task_iteration.set(int(iteration or 0))


def reset_current_task_iteration(token: Token[int]) -> None:
    _current_task_iteration.reset(token)

_VALID_ACTIONS = frozenset({"create", "add", "split", "done", "block", "read_goal"})
_PLAN_STEP_KINDS = ("read", "write", "external", "synthesis")
_MAX_SYNTHESIS_STEPS = 2

_STEP_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 240},
        "kind": {"type": "string", "enum": list(_PLAN_STEP_KINDS)},
        "tool": {"type": "string", "description": "Exact tool expected for this step, when known."},
        "target": {"type": "string", "description": "Exact non-secret path or recipient for this operation."},
    },
    "required": ["title", "kind"],
    "additionalProperties": False,
}

_TASK_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["create", "add", "split", "done", "block", "read_goal"],
            "description": "Plan action to perform (one per call).",
        },
        "steps": {
            "type": "array",
            "items": _STEP_ITEM_SCHEMA,
            "minItems": 1,
            "maxItems": MAX_STEPS,
            "description": "Steps to create or add (for action=create or action=add).",
        },
        "after": {
            "type": "string",
            "description": "Step id to insert after (for action=add).",
        },
        "step_id": {
            "type": "string",
            "description": "Target step id (for action=split, done, or block).",
        },
        "into": {
            "type": "array",
            "items": _STEP_ITEM_SCHEMA,
            "minItems": 2,
            "maxItems": MAX_STEPS,
            "description": "Replacement steps (for action=split).",
        },
        "call_id": {
            "type": "string",
            "description": (
                "The tool call that proved a read/write/external step (for action=done): "
                "its id, or simply that tool's name, e.g. \"web_search\"."
            ),
        },
        "output": {
            "type": "string",
            "description": "Written output or artifact reference proving synthesis step completion (for action=done).",
        },
        "reason": {
            "type": "string",
            "description": "Why the step is blocked (for action=block).",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "Character offset into the stored goal (for action=read_goal).",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}


def _next_step_id(existing: list[LedgerStep]) -> str:
    used = {s.id for s in existing if s.id}
    n = len(existing) + 1
    while f"s{n}" in used:
        n += 1
    return f"s{n}"


def _expectation(spec: dict[str, Any]) -> dict[str, str]:
    from kazma_core.agent.task_check import target_digest

    return {"expected_tool": str(spec.get("tool") or "").strip(),
            "target_digest": target_digest(spec.get("target"))}


def _parse_step_specs(raw: Any, *, field_name: str, min_items: int = 1) -> list[tuple[str, str]]:
    if not isinstance(raw, list) or len(raw) < min_items:
        raise RefusedBeforeEffect(
            f"Error: '{field_name}' must be a list of at least {min_items} step object(s)"
        )
    out: list[tuple[str, str]] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise RefusedBeforeEffect(f"Error: {field_name}[{i}] must be an object with title and kind")
        title = str(item.get("title") or "").strip()
        kind = str(item.get("kind") or "").strip().lower()
        if not title:
            raise RefusedBeforeEffect(f"Error: {field_name}[{i}].title is required")
        if kind not in _PLAN_STEP_KINDS:
            raise RefusedBeforeEffect(
                f"Error: {field_name}[{i}].kind must be one of {list(_PLAN_STEP_KINDS)}, got {kind!r}"
            )
        out.append((title[:240], kind))
    return out


def _has_active_task(led: TaskLedger) -> bool:
    return bool(led.task_id) and led.task_state in ("running", "waiting")


def _find_step(led: TaskLedger, step_id: str) -> tuple[int, LedgerStep]:
    sid = str(step_id or "").strip()
    if not sid:
        raise RefusedBeforeEffect("Error: step_id is required")
    for idx, step in enumerate(led.steps):
        if step.id == sid:
            return idx, step
    raise RefusedBeforeEffect(f"Error: step '{sid}' not found in the active task plan")


def _current_asker() -> str:
    """The account whose turn makes the task: the bound scope's asker
    (``""`` with none bound). It read a field ``Scope`` does not have, so
    every task's asker was empty and nothing knew whose task it was
    (2026-12)."""
    from kazma_core.spaces.scope import bound_asker

    return bound_asker() or ""


def _act_read_goal(led: TaskLedger, offset: int) -> str:
    off = int(offset or 0)
    if off < 0:
        raise RefusedBeforeEffect("Error: offset must be >= 0")
    goal = led.goal or ""
    chunk = goal[off : off + MAX_GOAL_PROMPT_CHARS]
    remaining = max(0, len(goal) - (off + len(chunk)))
    return json.dumps(
        {
            "ok": True,
            "action": "read_goal",
            "offset": off,
            "length": len(chunk),
            "total_length": len(goal),
            "remaining": remaining,
            "text": chunk,
        },
        ensure_ascii=False,
    )


def _act_create(
    store: Any,
    led: TaskLedger,
    *,
    thread_id: str,
    steps: list[dict[str, Any]] | None,
    preset: str | None,
    current_iter: int,
) -> str:
    if _has_active_task(led):
        raise RefusedBeforeEffect(
            f"Error: an active task ({led.task_id[:8]}) already exists on this chat; "
            "use action='add' or 'split' instead of 'create'"
        )
    specs = _parse_step_specs(steps, field_name="steps", min_items=1)
    if len(specs) > MAX_STEPS:
        raise RefusedBeforeEffect(f"Error: at most {MAX_STEPS} steps are allowed per task")
    if sum(1 for _, k in specs if k == "synthesis") > _MAX_SYNTHESIS_STEPS:
        raise RefusedBeforeEffect(
            f"Error: at most {_MAX_SYNTHESIS_STEPS} synthesis steps are allowed per plan"
        )
    now = time.time()
    led.task_id = uuid.uuid4().hex
    led.task_state = "running"
    led.stop_reason = ""
    led.waiting_on = {}
    effective_preset = str(preset or "").strip().lower()
    if not effective_preset:
        from kazma_core.agent.task_preset import chat_preset

        effective_preset = chat_preset(thread_id)
    led.budget = get_task_budget(effective_preset)
    led.spend = {
        "steps": 0,
        "tokens": 0,
        "cost_usd": 0.0,
        "unpriced_calls": 0,
        "active_s": 0.0,
        "running_since": now,
    }
    led.counters = {"no_progress": 0, "no_plan_bounce": 0, "refused": {}, "severed": {}}
    # A new task is its maker's: the chat's record outlives its tasks, and
    # an earlier task's person must not carry over to this one.
    led.asker = _current_asker()
    led.task_created_at = now
    new_steps = [
        LedgerStep(
            text=title,
            status="running" if idx == 0 else "pending",
            id=f"s{idx + 1}",
            kind=kind,
            opened_at_iter=int(current_iter) if idx == 0 else 0,
            **_expectation(steps[idx]),
        )
        for idx, (title, kind) in enumerate(specs)
    ]
    led.steps = new_steps
    led.declare_next(new_steps[0].title)
    led.touch()
    _persist(store, led)
    return json.dumps(
        {
            "ok": True,
            "action": "create",
            "task_id": led.task_id,
            "step_count": len(led.steps),
            "steps": [{"id": s.id, "title": s.title, "kind": s.kind, "status": s.status} for s in led.steps],
        },
        ensure_ascii=False,
    )


def _act_add(store: Any, led: TaskLedger, *, after: str, steps: list[dict[str, Any]] | None) -> str:
    idx, _anchor = _find_step(led, after)
    specs = _parse_step_specs(steps, field_name="steps", min_items=1)
    if len(led.steps) + len(specs) > MAX_STEPS:
        raise RefusedBeforeEffect(
            f"Error: adding {len(specs)} step(s) would exceed the {MAX_STEPS}-step limit"
        )
    cur_synth = sum(1 for s in led.steps if s.kind == "synthesis")
    if cur_synth + sum(1 for _, k in specs if k == "synthesis") > _MAX_SYNTHESIS_STEPS:
        raise RefusedBeforeEffect(
            f"Error: adding synthesis step(s) would exceed the {_MAX_SYNTHESIS_STEPS}-synthesis limit"
        )
    inserted: list[LedgerStep] = []
    for offset, (title, kind) in enumerate(specs):
        sid = _next_step_id(led.steps + inserted)
        inserted.append(LedgerStep(text=title, status="pending", id=sid, kind=kind, **_expectation(steps[offset])))
    led.steps[idx + 1 : idx + 1] = inserted
    led.touch()
    _persist(store, led)
    return json.dumps(
        {
            "ok": True,
            "action": "add",
            "added": [{"id": s.id, "title": s.title, "kind": s.kind} for s in inserted],
            "step_count": len(led.steps),
        },
        ensure_ascii=False,
    )


def _act_split(
    store: Any,
    led: TaskLedger,
    *,
    step_id: str,
    into: list[dict[str, Any]] | None,
    current_iter: int,
) -> str:
    idx, target = _find_step(led, step_id)
    if target.status not in ("pending", "running"):
        raise RefusedBeforeEffect(
            f"Error: cannot split step '{target.id}' with status={target.status!r}; "
            "only pending or running steps may be split"
        )
    specs = _parse_step_specs(into, field_name="into", min_items=2)
    if len(led.steps) - 1 + len(specs) > MAX_STEPS:
        raise RefusedBeforeEffect(
            f"Error: splitting into {len(specs)} steps would exceed the {MAX_STEPS}-step limit"
        )
    rem_synth = sum(1 for i, s in enumerate(led.steps) if i != idx and s.kind == "synthesis")
    if rem_synth + sum(1 for _, k in specs if k == "synthesis") > _MAX_SYNTHESIS_STEPS:
        raise RefusedBeforeEffect(
            f"Error: splitting into synthesis step(s) would exceed the {_MAX_SYNTHESIS_STEPS}-synthesis limit"
        )
    replacements: list[LedgerStep] = []
    for sub_idx, (title, kind) in enumerate(specs):
        sid = _next_step_id(led.steps + replacements)
        is_running_sub = sub_idx == 0 and target.status == "running"
        replacements.append(
            LedgerStep(
                text=title,
                status="running" if is_running_sub else "pending",
                id=sid,
                kind=kind,
                opened_at_iter=int(current_iter) if is_running_sub else 0,
                **_expectation(into[sub_idx]),
            )
        )
    led.steps[idx : idx + 1] = replacements
    led.touch()
    _persist(store, led)
    return json.dumps(
        {
            "ok": True,
            "action": "split",
            "replaced": target.id,
            "into": [{"id": s.id, "title": s.title, "kind": s.kind, "status": s.status} for s in replacements],
            "step_count": len(led.steps),
        },
        ensure_ascii=False,
    )


def _act_done(store: Any, led: TaskLedger, *, step_id: str, call_id: str, output: str) -> str:
    _idx, target = _find_step(led, step_id)
    if target.status == "done":
        raise RefusedBeforeEffect(f"Error: step '{target.id}' is already done")
    if target.status == "blocked":
        raise RefusedBeforeEffect(f"Error: step '{target.id}' is blocked; it cannot be closed")
    # Any open step may be claimed: a model that ran its steps' tools side by
    # side closes them together, and only the running one could be closed, so
    # the rest were refused until the breaker stopped the task (live burn-in,
    # 2026-12-09). TASK_CHECK still verifies every claim.
    cid = str(call_id or "").strip()
    out_text = str(output or "").strip()
    if target.kind == "synthesis":
        if not out_text:
            raise RefusedBeforeEffect(
                f"Error: synthesis step '{target.id}' requires non-empty 'output' for action='done'"
            )
        target.pending_claim = {"kind": "synthesis", "output": out_text[:4000]}
    else:
        if not cid:
            raise RefusedBeforeEffect(
                f"Error: {target.kind} step '{target.id}' requires 'call_id' for action='done'"
            )
        target.pending_claim = {"kind": target.kind, "call_id": cid}
    led.touch()
    _persist(store, led)
    return json.dumps(
        {
            "ok": True,
            "action": "done",
            "step_id": target.id,
            "claim_recorded": True,
            "note": "Completion claim recorded; TASK_CHECK will verify it.",
        },
        ensure_ascii=False,
    )


def _act_block(store: Any, led: TaskLedger, *, step_id: str, reason: str, current_iter: int) -> str:
    _idx, target = _find_step(led, step_id)
    if target.status == "done":
        raise RefusedBeforeEffect(f"Error: cannot block step '{target.id}' because it is already done")
    why = str(reason or "").strip()
    if not why:
        raise RefusedBeforeEffect("Error: 'reason' is required for action='block'")
    target.status = "blocked"
    target.blocked_reason = why[:240]
    target.pending_claim = {}
    if not any(s.status == "running" for s in led.steps):
        for nxt in led.steps:
            if nxt.status == "pending":
                nxt.status = "running"
                nxt.opened_at_iter = int(current_iter)
                led.declare_next(nxt.title)
                break
    led.touch()
    _persist(store, led)
    return json.dumps(
        {
            "ok": True,
            "action": "block",
            "step_id": target.id,
            "status": "blocked",
            "reason": target.blocked_reason,
        },
        ensure_ascii=False,
    )


def _execute_task_plan_sync(
    *,
    thread_id: str,
    action: str,
    steps: list[dict[str, Any]] | None = None,
    after: str = "",
    step_id: str = "",
    into: list[dict[str, Any]] | None = None,
    call_id: str = "",
    output: str = "",
    reason: str = "",
    offset: int = 0,
    preset: str | None = None,
    current_iter: int = 0,
) -> str:
    if not task_runtime_config.task_runtime_enabled():
        raise RefusedBeforeEffect("Error: task_plan is disabled (agent.task_runtime.enabled is off)")

    act = str(action or "").strip().lower()
    if act not in _VALID_ACTIONS:
        raise RefusedBeforeEffect(
            f"Error: unknown action {action!r}; expected one of {sorted(_VALID_ACTIONS)}"
        )

    with _PLAN_WRITE:
        return _apply_task_plan(
            thread_id, act, steps=steps, after=after, step_id=step_id, into=into,
            call_id=call_id, output=output, reason=reason, offset=offset, preset=preset,
            current_iter=current_iter,
        )


def _apply_task_plan(
    thread_id: str,
    act: str,
    *,
    steps: list[dict[str, Any]] | None,
    after: str,
    step_id: str,
    into: list[dict[str, Any]] | None,
    call_id: str,
    output: str,
    reason: str,
    offset: int,
    preset: str | None,
    current_iter: int,
) -> str:
    """One action on the task's record, read and saved under ``_PLAN_WRITE``."""
    store = get_ledger_store()
    try:
        led = store.get_or_create(thread_id)
    except ThreadInAnotherSpace:
        raise RefusedBeforeEffect(
            "Error: this chat belongs to another space; its task plan was not changed"
        ) from None

    if act == "read_goal":
        return _act_read_goal(led, offset)
    if act == "create":
        return _act_create(store, led, thread_id=thread_id, steps=steps, preset=preset, current_iter=current_iter)
    if not _has_active_task(led):
        raise RefusedBeforeEffect(
            f"Error: no active task on this chat for action={act!r}; call action='create' first"
        )
    if act == "add":
        return _act_add(store, led, after=after, steps=steps)
    if act == "split":
        return _act_split(store, led, step_id=step_id, into=into, current_iter=current_iter)
    if act == "done":
        return _act_done(store, led, step_id=step_id, call_id=call_id, output=output)
    if act == "block":
        return _act_block(store, led, step_id=step_id, reason=reason, current_iter=current_iter)
    raise RefusedBeforeEffect(f"Error: unhandled action {act!r}")


async def _execute_task_plan(
    action: str,
    steps: list[dict[str, Any]] | None = None,
    after: str = "",
    step_id: str = "",
    into: list[dict[str, Any]] | None = None,
    call_id: str = "",
    output: str = "",
    reason: str = "",
    offset: int = 0,
) -> str:
    """Async tool entrypoint for ``task_plan`` (runs store I/O off the loop)."""
    from kazma_core.shutdown import is_shutting_down

    if is_shutting_down():
        raise RefusedBeforeEffect("Error: shutting down")

    from kazma_core.safety.hitl import get_current_thread_id

    tid = (get_current_thread_id() or "").strip()
    if not tid:
        raise RefusedBeforeEffect("Error: no active thread for task_plan")

    return await asyncio.to_thread(
        _execute_task_plan_sync,
        thread_id=tid,
        action=action,
        steps=steps,
        after=after,
        step_id=step_id,
        into=into,
        call_id=call_id,
        output=output,
        reason=reason,
        offset=offset,
        current_iter=_current_task_iteration.get(),
    )


def register_task_plan_tool(registry: Any) -> None:
    """Register ``task_plan`` on *registry* with its closed JSON schema."""
    registry.register_function(
        "task_plan",
        _execute_task_plan,
        description=(
            "Manage the active chat task's durable plan (one action per call): "
            "create (steps=[{title, kind}]), add (after=step_id, steps=[...]), "
            "split (step_id, into=[...]), done (step_id, call_id or output for "
            "synthesis — recorded as a claim verified by TASK_CHECK), block "
            "(step_id, reason), or read_goal (offset). Kinds: read, write, "
            "external, synthesis. Steps cannot be deleted or reset."
        ),
        category="memory",
        input_schema=_TASK_PLAN_SCHEMA,
    )
