"""Supervisor State — TypedDict definitions for the LangGraph orchestration layer.

This is the canonical state schema that flows through every node in the
Supervisor graph.  It extends the base AgentState with orchestration-specific
fields (iteration count, current node routing, parallel tool tracking,
and structured error state).

Design principles:
  - Every field has a sensible default so partial updates are safe.
  - Messages stay in OpenAI format for direct pass-through to LiteLLM.
  - tool_calls_pending / tool_calls_done track the parallel fan-out/fan-in
    pattern used by the Tool Worker node.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, TypedDict

__all__ = [
    "NodeName",
    "PendingToolCall",
    "SCRATCHPAD_CLEAR",
    "SCRATCHPAD_MAX_KEYS",
    "SCRATCHPAD_MAX_VALUE_CHARS",
    "SupervisorState",
    "TaskStatus",
    "ToolResult",
    "initial_supervisor_state",
    "merge_scratchpad",
]

# ── Node names (used in conditional routing) ────────────────────────────


class NodeName(StrEnum):
    """Canonical names for every node in the Supervisor graph.

    Mid-turn LLM summarization (CHECK_SATURATION / SUMMARIZE) was removed —
    the graph uses Explicit State + Deterministic Trimming instead.
    """

    SUPERVISOR = "supervisor"
    TOOL_WORKER = "tool_worker"
    TASK_CHECK = "task_check"
    RESPOND = "respond"


class TaskStatus(StrEnum):
    """Lifecycle of the open dialog focus / multi-step goal.

    Used to soft-reset continuity (auto_continue, session_boost RAG) when the
    user pivots subjects without requiring a full ``/reset``.
    """

    IDLE = "idle"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SUPERSEDED = "superseded"
    # /abort: the user explicitly cancelled and abandoned the running task.
    # Treated like SUPERSEDED for continuity suppression, but the abort
    # marker message tells the model NOT to resume unless re-asked.
    ABANDONED = "abandoned"


# ── Pending tool call (fan-out item) ───────────────────────────────────


class PendingToolCall(TypedDict):
    """A single tool call queued for execution by the Tool Worker."""

    id: str
    name: str
    arguments: dict[str, Any]


# ── Completed tool result (fan-in item) ────────────────────────────────


class ToolResult(TypedDict, total=False):
    """Result of a single tool execution."""

    tool_call_id: str
    name: str
    content: str
    is_error: bool
    duration_ms: float
    # Stamped by tool_worker_node so TASK_CHECK can enforce the evidence rule.
    iteration: int
    completed_at: float
    # Optional structured outcome honored by tool_loop_breaker.classify_tool_result
    # (ok | empty | policy | user_deny | transient | hard | terminal | refused).
    # "terminal" marks a control-plane turn-ender (e.g. unresolved commitment
    # clarify) — not tool death; forces RESPOND and does not credit the
    # hard-failure breaker.
    outcome: str
    # True when the call was refused before it did anything (a wrong path, a
    # missing argument, a policy that refused it): correctable, counted on
    # its own allowance by the loop breaker, never as a hard failure.
    refused: bool


# ── Scratchpad merge reducer (context-integrity S1-1) ───────────────────
#
# ``scratchpad`` used to be a bare ``dict[str, str]`` channel — LangGraph's
# LastValue semantics replaced it on EVERY write, and the transports fed it
# ``build_turn_working_memory()``'s unconditional ``scratchpad: {}``, wiping
# the checkpointed value at the start of every user turn. That is how 8
# approved tweet drafts ceased to exist between proposal and approval
# (2026-08-30 incident, link #3 of the failure chain).
#
# The reducer makes the channel aggregate: node updates MERGE instead of
# replace, so no write path — transport pin, node return, checkpoint resume —
# can clobber it. Bounds mirror what the working-memory anchor renders so an
# unbounded scratchpad cannot itself trigger a trim.

SCRATCHPAD_CLEAR = "__clear__"
"""Sentinel key: including ``{SCRATCHPAD_CLEAR: "1"}`` in an update resets the
scratchpad to empty before applying the rest of the update — the only way to
deliberately clear it through the merge reducer."""

SCRATCHPAD_MAX_KEYS = 24
SCRATCHPAD_MAX_VALUE_CHARS = 4000


def merge_scratchpad(
    current: dict[str, str] | None, incoming: dict[str, str] | None
) -> dict[str, str]:
    """LangGraph reducer for ``SupervisorState.scratchpad`` (merge, not replace).

    - Existing keys keep their insertion position; updates overwrite in place.
    - ``__clear__`` in *incoming* resets to empty first (deliberate reset).
    - Values are clamped to ``SCRATCHPAD_MAX_VALUE_CHARS``, keys to 80 chars.
    - Beyond ``SCRATCHPAD_MAX_KEYS`` the oldest-inserted entries are evicted.
    """
    base = dict(current or {})
    if incoming is None:
        incoming = {}
    if SCRATCHPAD_CLEAR in incoming:
        base = {}
        incoming = {k: v for k, v in incoming.items() if k != SCRATCHPAD_CLEAR}
    merged = base
    for k, v in incoming.items():
        key = str(k or "").strip()[:80]
        if not key:
            continue
        merged[key] = str(v or "")[:SCRATCHPAD_MAX_VALUE_CHARS]
    while len(merged) > SCRATCHPAD_MAX_KEYS:
        merged.pop(next(iter(merged)))
    return merged


# ── Supervisor State ────────────────────────────────────────────────────


class SupervisorState(TypedDict, total=False):
    """Core state that flows through the Supervisor graph.

    Fields marked ``total=False`` are optional — partial dicts are legal
    return values from node functions (LangGraph merges them).
    """

    # ── Conversation ────────────────────────────────────────────────
    messages: list[dict[str, Any]]
    """Full conversation in OpenAI message format."""

    # ── Orchestration routing ───────────────────────────────────────
    next_node: str
    """Supervisor's routing decision.  One of NodeName values or 'end'."""

    iteration: int
    """Current ReAct iteration count (0-indexed)."""

    max_iterations: int
    """Hard ceiling on iterations before forced respond."""

    # ── Tool fan-out / fan-in ───────────────────────────────────────
    tool_calls_pending: list[PendingToolCall]
    """Tool calls the Supervisor decided to execute this iteration."""

    tool_calls_done: list[ToolResult]
    """Completed tool results from the current (or last) iteration."""

    tool_results: dict[str, Any]
    """Historical tool results keyed by tool_call_id (cumulative)."""

    # ── Compaction ──────────────────────────────────────────────────
    needs_compaction: bool
    """Set by the Supervisor when the ContextAuthority signals 80% usage."""

    # ── Observability ───────────────────────────────────────────────
    last_model: str
    """Model used in the most recent LLM call."""

    last_tokens: int
    """Total tokens from the most recent LLM call."""

    last_cost_usd: float
    """Dollar cost of the most recent LLM call."""

    turn_tokens: int
    """Tokens every model call of this turn spent so far (prompt + completion),
    against ``agent.turn_token_budget`` (``agent/turn_token_budget.py``).
    A new message starts them at zero."""

    turn_budget_stopped: bool
    """The turn ended because it reached its token budget. The next message
    is a new turn."""

    turn_token_budget_granted: int
    """A limit an older checkpoint stored for a continued turn (0: the
    configured budget). A new message clears it."""

    exit_cause: str
    ledger_stop_gen: int
    """Why the graph is heading to TASK_CHECK / RESPOND (Spec section 4.1)."""

    no_plan_bounce: int
    """Count of no-plan bounces issued by TASK_CHECK in this turn."""

    task_check_nudge: bool
    """True when TASK_CHECK routed back to SUPERVISOR for a nudge hop."""

    task_under_step_budget: bool
    """A running task still has step budget. Settings ``max_iterations``
    does not end that turn; the task's own ``max_steps`` does."""

    own_keys_only: bool
    """The turn started past its person's daily limit on a model they hold a
    key of their own for (Spaces S2-04, ``spaces/daily_limits.py``): every
    model call of the turn uses their own keys, and one that would use the
    install's is refused. Set by the supervisor at a turn's first step, read
    by every node (``hold_to_own_keys``)."""

    _last_finish_reason: str
    """finish_reason of the most recent LLM call. ``"length"`` means the
    provider truncated the completion at max_tokens — tool-call JSON may be
    severed mid-string; the tool worker uses this to emit a truncation-aware
    corrective error instead of executing garbage arguments."""

    # ── Identity / persistence ──────────────────────────────────────
    thread_id: str
    """Stable conversation thread ID (persists across checkpoints)."""

    workspace_root: str
    """Trusted execution root captured at turn entry and restored on resume.

    A pending approval keeps its workspace even if the process restarts or
    another turn changes the active workspace. Not a client-supplied path.
    """

    tenant_id: str
    """Tenant/sender identity for multi-tenant memory isolation.

    Defaults to ``"default"``. Set to the platform sender_id (e.g.
    ``"telegram:12345"``, ``"web:<session>"``) so each user's beliefs,
    episodes, and entities are isolated in the V2 cognitive engine.
    """

    # ── Time Travel ─────────────────────────────────────────────────
    snapshot_id: str
    """UUID of the most recent Time Travel snapshot captured for this state."""

    snapshot_iteration: int
    """Iteration number at which the last Time Travel snapshot was captured."""

    created_at: str
    """ISO-8601 UTC timestamp of state creation."""

    scheduled_occurrence: str
    """A scheduled fire's occurrence (its job and due time), the same on every
    attempt of it: an outside call one attempt made is not repeated by the
    next (``effect_journal.Fence``). Absent outside a scheduled fire."""

    outside_seen: dict[str, Any]
    """The outside calls whose results this turn's state holds, by receipt:
    ``{"turn": created_at, "ids": [...]}`` (``effect_journal.SEEN_KEY``). A
    later call of the turn to the same place is the model's own; one the
    state lost (a restart) asks the person. Never cut to a window."""

    # ── Circuit Breaker ─────────────────────────────────────────────
    consecutive_tool_failures: int
    """Counter for consecutive empty/failed results from tools."""

    test_fail_retries: int
    """Nearby-pytest verify failures this turn (cap 3 supervisor re-hops)."""

    circuit_breaker_tripped: bool
    """Flag indicating whether the tool execution circuit breaker has tripped."""

    consecutive_refusals: int
    """Tool rounds in a row that held a refusal before effect (and no OK
    result); the breaker stops the turn at ``REFUSAL_ALLOWANCE``."""

    refused_signatures: list[str]
    """Signatures of calls refused this turn: the same call refused twice
    stops the turn at once (``tool_loop_breaker.update_breaker``)."""

    tool_signatures: list[str]
    """Recent (tool_name, canonical-args) signatures for semantic-loop
    detection (see ``tool_loop_breaker.detect_stagnation``). Capped window;
    used to catch repeated identical calls that never produce hard errors
    (no-op edits, policy-denied retries)."""

    auto_continue: bool
    """Flag indicating whether the supervisor should auto-continue turns for multi-step goals."""

    task_status: str
    """Dialog focus lifecycle — see :class:`TaskStatus` (idle/in_progress/completed/superseded)."""

    task_goal_summary: str
    """Short summary of the open multi-step goal (for drift checks / logging)."""

    intent_mode: str
    """Last classified turn intent:
    continue|store|cleanup|multi_part|shift_explicit|shift_inferred|normal.
    ``shift_explicit`` = the user verifiably said so (regex: "never mind" /
    "موضوع ثاني" / casual-pivot phrasing). ``shift_inferred`` = embedding
    drift only — recall stays ON, prior tool payloads are stubbed but
    assistant prose is kept (S2-1). Legacy checkpoints may hold ``shift``;
    consumers treat it as ``shift_explicit``."""

    # ── Explicit Working Memory (immutable for the active turn) ─────
    active_goal: str
    """User goal for *this* turn — set at iteration 0, never overwritten by tools/trim."""

    active_attachments: list[dict[str, Any]]
    """Attachment descriptors (id/filename/path/kind) bound at iteration 0."""

    hard_constraints: list[str]
    """Structural turn constraints (e.g. audit_only, no_code_change, read_only)."""

    scratchpad: Annotated[dict[str, str], merge_scratchpad]
    """Typed findings scratchpad — survives deterministic trim; updated via
    update_scratchpad. MERGE reducer (S1-1): node/transport updates merge
    instead of replace, so the value survives turn boundaries and accidental
    clobbers; use ``{SCRATCHPAD_CLEAR: "1"}`` to reset deliberately. Bounded
    to 24 keys × 4000 chars (oldest evicted first)."""

    # ── Turn failure ────────────────────────────────────────────────
    turn_failed: bool
    """Set when the supervisor's LLM call failed (after retries) and could not produce a real answer.

    When True, ``respond_node`` MUST NOT synthesize a plausible-looking
    final answer over the failure — it must surface the honest error so the
    user knows the turn broke rather than mistaking a fabricated answer for
    a real result (the "model stopped thinking" symptom).
    """

    error_message: str
    """Honest failure text paired with ``turn_failed``. Must be declared —
    undeclared keys are dropped by LangGraph, so ``TurnResult.error`` used
    to read None while the assistant message carried the only copy (audit
    2026-09-17). Same class as the 2026-08-03 ``force_synthesis`` miss.
    """

    force_synthesis: bool
    """When True, ``respond_node`` MUST run a final synthesis LLM call.

    Set by the supervisor when the model returned empty content or unusable
    leaked tool-markup (DSML). Must be a declared state key — undeclared
    fields are dropped by LangGraph and never reach respond_node
    (2026-08-03 empty-reply regression).
    """

    plan_only_continues: int
    """Kept for old checkpoints. Nothing increments it.
    """

    tool_argument_rechecks: int
    """One ambiguity recheck per turn for bare tool-argument-shaped text.

    It is a model reminder, never a parsed text-to-operation execution path.
    Fresh turns reset it; graph iterations and approval resumes retain it.
    """

    outside_text: dict[str, Any]
    """What this turn has read from outside: ``{"read": bool, "hosts": [...]}``.

    ``read`` once a tool's result carried a data fence (a page, a mail, a
    document); ``hosts`` are the hosts of this turn's search results. After
    outside text, a call that fetches a URL whose host neither the user's
    message nor a search result named asks for approval
    (``safety.outside_text_fetch``). The tool worker updates it; fresh turns
    reset it (the supervisor at iteration 0); approval resumes retain it.
    Must be declared: LangGraph drops undeclared keys.
    """

    _research_depth_nudged: bool
    """One-shot guard so the research-depth "more sources" nudge fires once per
    turn, not every tool-worker iteration. Must be declared (undeclared keys
    are dropped by LangGraph) — previously this was always read as False, so
    the nudge spammed the model every iteration (audit finding)."""

    _research_pipeline_nudged: bool
    """One-shot guard for the R4 deep-research pipeline nudge (see above)."""

    turn_uid: str
    """The id of the turn this run belongs to (``agent/turn_identity.py``):
    set when its user message is accepted (``drive_turn``), kept across an
    approval's resume, and carried on every memory row the turn produces.
    ``""`` in a checkpoint from before 2026-12."""

    turn_tasks: dict[str, Any]
    """The long tasks that are this turn's (``agent/turn_tasks.py``):
    ``{"turn": <turn_uid>, "live": [task ids seen running or waiting],
    "ended": [{"id", "done", "total", "unread"}]}`` -- the ended ones by its
    opening, because no turn drove them. Read only under this turn's id, so
    an earlier turn's value is never this one's: a stopped task's summary
    replaced the answer of every later turn (2026-12). Codes and counts
    only. Must be declared: LangGraph drops undeclared keys."""

    _post_turn_memory: dict[str, Any]
    """Signal that post-turn memory work is pending for this thread.

    Written by ``respond_node`` (session_id/turn/tenant_id) and consumed by
    the gateway handler AFTER the graph reaches terminal state. Must be a
    declared state key — undeclared fields are dropped by LangGraph and the
    gateway's ``result_state.get("_post_turn_memory")`` would always see
    None, silently disabling post-turn memory (episode mirror + belief
    extraction + micro-consolidation).
    """

    intent_route: str
    """Intent engine route for this turn: constrain | loop | ""."""

    intent_acts: list[dict]
    """Serialized IntentAct dicts from the intent engine."""

    intent_reason: str
    """Human-readable reason for the intent engine's route decision."""

    mission_rounds_used: int
    """Cumulative tool rounds already consumed in mission mode (wave tracking)."""

    mission_hard_rounds: int
    """Mission safety wall (from long_task / env). 0 = not in mission."""

    recovery_probes: int
    """Count of this turn's tool calls that query session/checkpoint/audit
    stores hunting for the assistant's own prior output (S2-3 recovery
    spiral). At ≥3 the tool worker forces an honest RESPOND. Reset each turn."""

    context_compacted: dict[str, Any]
    """Set by the supervisor when deterministic trim dropped user/assistant
    turns or stubbing collapsed a prior tool chain (S3-1). Shape:
    ``{"detail": str, "dropped_user": int, "dropped_assistant": int,
    "stubbed_segments": int}``. Read by the SSE/WS transports to emit a UI
    chip so the user learns the context was compacted instead of wondering
    why the agent forgot."""

    _gateway: dict[str, Any]
    """Internal gateway transport metadata (platform, delivery_target, display_name).
    Carried in the internal routing block so tools can capture it for later async
    delivery without leaking platform IDs into graph state (AGENTS.md §2).
    Declared state key so LangGraph does not drop it across node boundaries."""


# ── Factory ─────────────────────────────────────────────────────────────


def initial_supervisor_state(
    *,
    thread_id: str | None = None,
    max_iterations: int | None = None,
    tenant_id: str | None = None,
) -> SupervisorState:
    """Create a fresh SupervisorState with sensible defaults.

    Args:
        thread_id: Stable conversation thread ID.  Auto-generated if omitted.
        max_iterations: ReAct loop ceiling. If None, reads from ConfigStore
            key ``agent.max_iterations`` (default 15). Settable via the
            Web UI Settings page. Clamped to 5-100.
    """
    # Settings baseline. A preset does not raise it. Callers also use
    # resolve_turn_budgets for the LangGraph hop count.
    if max_iterations is None:
        try:
            from kazma_core.agent.long_task import resolve_turn_budgets

            max_iterations = resolve_turn_budgets(thread_id)["max_iterations"]
        except Exception:
            try:
                from kazma_core.config_store import get_config_store

                max_iterations = int(get_config_store().get("agent.max_iterations", 15))
            except Exception:
                max_iterations = 15
    try:
        max_iterations = max(5, min(100, int(max_iterations)))
    except (TypeError, ValueError):
        max_iterations = 15
    from kazma_core.agent.task_runtime_config import task_runtime_enabled
    from kazma_core.spaces.scope import require_space_id

    now = datetime.now(UTC).isoformat()
    _runtime_fields: dict[str, Any] = {}
    if task_runtime_enabled():
        _runtime_fields = {
            "exit_cause": "",
            "no_plan_bounce": 0,
            "task_check_nudge": False,
        }
    return SupervisorState(
        messages=[],
        next_node=NodeName.SUPERVISOR,
        iteration=0,
        max_iterations=max_iterations,
        tool_calls_pending=[],
        tool_calls_done=[],
        tool_results={},
        needs_compaction=False,
        last_model="",
        last_tokens=0,
        last_cost_usd=0.0,
        turn_tokens=0,
        turn_budget_stopped=False,
        turn_token_budget_granted=0,
        **_runtime_fields,
        own_keys_only=False,
        thread_id=thread_id or str(uuid.uuid4()),
        # A state made with no tenant is in the space of the work bound now
        # (Spaces S1-02): the owner's while Spaces is not enforced, a refusal
        # with nothing bound once it is.
        tenant_id=tenant_id or require_space_id(),
        snapshot_id="",
        snapshot_iteration=-1,
        created_at=now,
        consecutive_tool_failures=0,
        test_fail_retries=0,
        circuit_breaker_tripped=False,
        consecutive_refusals=0,
        refused_signatures=[],
        tool_signatures=[],
        auto_continue=False,
        task_status=TaskStatus.IDLE,
        task_goal_summary="",
        intent_mode="normal",
        active_goal="",
        active_attachments=[],
        hard_constraints=[],
        scratchpad={},
        force_synthesis=False,
        plan_only_continues=0,
        tool_argument_rechecks=0,
        outside_text={},
        _research_depth_nudged=False,
        _research_pipeline_nudged=False,
        turn_failed=False,
        error_message="",
        mission_rounds_used=0,
        mission_hard_rounds=0,
        recovery_probes=0,
        context_compacted={},
        turn_tasks={},
        _gateway={},
    )
