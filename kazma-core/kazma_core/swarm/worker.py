"""Worker abstractions for the SwarmManager.

One concrete implementation:

* **InProcessWorker** — calls the LLM directly via ModelRegistry for fast,
  in-process dispatch (shared model registry, token/cost tracking).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from kazma_core.swarm.blackboard import SwarmDispatchContext
from kazma_core.swarm.handoff import (
    HANDOFF_TOOL_NAME,
    HandoffCall,
    HandoffRequest,
    HandoffTarget,
    current_handoff_offer,
    handoff_call,
    handoff_policy_refusal,
    handoff_tool_definition,
)
from kazma_core.swarm.middleware import TruncationMiddleware
from kazma_core.swarm.task import WorkerCapabilities

__all__ = ["InProcessWorker", "SwarmWorker"]

logger = logging.getLogger(__name__)

# Module-level tool-output truncator for the worker ReAct loop (Audit AC6).
_TRUNCATOR = TruncationMiddleware()


#: A worker's tool rounds when its task came from a chat under
#: ``/unrestricted`` (``agent.unrestricted``): a 100-shop data collection ran
#: out of the 40 Research rounds in six minutes (live 2026-11-14). The task's
#: time limit still bounds it.
UNRESTRICTED_WORKER_ROUNDS = 400
#: How much of each tool result such a worker reads (the default is
#: ``middleware.MAX_TOKENS``): at 2,000 characters it read every page and
#: file in pieces, again and again.
UNRESTRICTED_TOOL_RESULT_CHARS = 16000


def worker_iteration_budget(thread_id: str | None = None) -> int:
    """Swarm worker ReAct ceiling from Settings / long-task, capped at Research (40).

    Workers must not inherit a 500-round mission wall — that would multiply
    cost across every dispatched worker. House default (often 15) applies;
    Research (40) is the hard cap -- except for a task the owner sent from a
    chat under ``/unrestricted``: :data:`UNRESTRICTED_WORKER_ROUNDS`. Reads
    settings: call it off the event loop.
    """
    from kazma_core.agent.unrestricted import is_unrestricted

    if is_unrestricted():
        return UNRESTRICTED_WORKER_ROUNDS
    try:
        from kazma_core.agent.long_task import resolve_turn_budgets

        # Research's old 40-round ceiling. A worker must not inherit a
        # Settings value above it (a 100-round chat times every worker).
        n = int(resolve_turn_budgets(thread_id)["max_iterations"])
        return max(5, min(40, n))
    except Exception:
        return 20


def _prompt_in_this_space(worker_name: str, prompt: str) -> str:
    """A worker's prompt as the space it runs in may see it (Spaces S1-15).

    Once Spaces is enforced: the prompt's own text; the lessons kept in the
    prompt itself (learned before Spaces was enforced: the owner's work) only
    in the owner's space; and the lessons this worker learned in this space
    (``self_improvement.worker_lessons``). With no space bound, no lessons.
    The caller fences every lesson. Blocking (the settings store).
    """
    from kazma_core.skills.self_improvement import worker_lessons
    from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound, require_space_id

    marker = "[SelfImprovement]"
    base, found, kept = prompt.partition(marker)
    try:
        here = require_space_id()
    except NoSpaceBound:
        return base.rstrip()
    lessons = [b.strip() for b in kept.split(marker) if b.strip()] if found and here == OWNER_SPACE_ID else []
    lessons += worker_lessons(worker_name, space=here)
    return base.rstrip() + "".join(f"\n\n{marker} {lesson}" for lesson in lessons)


def _utc_now_iso() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def _effect_state_for(task_id: str, context: str | SwarmDispatchContext) -> dict[str, Any]:
    """The state a worker's dispatch *task_id* runs its tools' receipts
    under (``effect_journal.execute_effect``): its own thread and turn. A job
    a chat's dispatch started keys its calls by that dispatch
    (``metadata["effect_scope"]``, ``effect_journal.delegation_scope``): a run
    of it again after a restart cut it reads what the first run sent as the
    same work, and asks (the run-5 review)."""
    from kazma_core.agent.effect_journal import EFFECT_JOB_KEY, EFFECT_SCOPE_KEY
    from kazma_core.spaces.scope import require_space_id

    state: dict[str, Any] = {"thread_id": task_id, "tenant_id": require_space_id(), "created_at": task_id}
    scope = str((context.metadata or {}).get("effect_scope") or "") if isinstance(
        context, SwarmDispatchContext) else ""
    if scope:
        job = str(getattr(context, "task_id", "") or "") or task_id
        state.update({"thread_id": f"swarm-dispatch-{scope}", EFFECT_SCOPE_KEY: scope, EFFECT_JOB_KEY: job})
    return state


def _note_progress(context: str | SwarmDispatchContext, what: str) -> None:
    """Stamp the dispatching task's progress for the run supervisor.

    The engine's events (worker started / completed) are the only other
    stamps, so a single worker working through many model calls and tool
    rounds looked idle between them: the run supervisor judged a busy task
    "stalled" 600 s after its worker started (audit 2026-10-26 AUD-043).
    Each model reply and each finished tool round is meaningful progress.
    A dispatch outside the engine (no task id) stamps nothing.
    """
    task_id = context.task_id if isinstance(context, SwarmDispatchContext) else ""
    if not task_id:
        return
    from kazma_core.runs import progress

    progress.note(f"swarm_task:{task_id}", what)


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

@dataclass
class SwarmWorker(ABC):
    """Abstract base for all swarm workers."""

    name: str
    role: str = ""
    model: str = ""
    provider: str = ""
    system_prompt: str = ""
    capabilities: WorkerCapabilities = field(default_factory=WorkerCapabilities)
    added_at: str = field(default_factory=_utc_now_iso, init=False)
    busy: bool = field(default=False, init=False)
    # Dispatches running now (Swarm audit SW-E12: busy was a bool, so a
    # short dispatch's end cleared it under a long one and the autoscaler
    # reaped the worker mid-dispatch). ``busy`` is ``in_flight > 0``.
    in_flight: int = field(default=0, init=False)
    last_task: str | None = field(default=None, init=False)
    last_heartbeat: str | None = field(default=None, init=False)
    logs: list[str] = field(default_factory=list, init=False)
    #: The space of each line of :attr:`logs` ("" for none), and of
    #: :attr:`last_task` (Spaces S1-15): a worker serves every space, and a
    #: line quoting one space's task is shown in that space only.
    log_spaces: list[str] = field(default_factory=list, init=False)
    last_task_space: str = field(default="", init=False)
    _running: bool = field(default=False, init=False, repr=False)

    @abstractmethod
    async def dispatch(
        self,
        task: str,
        context: str | SwarmDispatchContext = "",
    ) -> dict[str, Any]:
        """Send a task to this worker and return a result dict.

        Returns::

            {
                "worker": str,
                "task_id": str,
                "status": "success" | "error" | "timeout",
                "output": str,
                "error": str | None,
            }
        """
        ...

    @abstractmethod
    async def start(self) -> None:
        """Start / warm-up the worker."""
        ...

    @abstractmethod
    async def stop(self) -> None:
        """Shut down the worker gracefully."""
        ...

    async def status(self) -> dict[str, Any]:
        """Return health information."""
        return {
            "name": self.name,
            "role": self.role,
            "model": self.model,
            "provider": self.provider,
            "running": self._running,
        }

    @property
    def worker_type(self) -> str:
        """Return the UI-facing worker type label."""
        return "worker"

    def mark_dispatched(self, task: str, *, space: str = "") -> None:
        """Record dispatch metadata for status and logs; *space* is the
        task's (Spaces S1-15)."""
        self.in_flight += 1
        self.busy = True
        self.last_task = task
        self.last_task_space = str(space or "")
        self.last_heartbeat = _utc_now_iso()
        self._log(f"[{self.last_heartbeat}] Task dispatched: {task[:80]}", space)

    def mark_completed(self, status: str, *, space: str = "") -> None:
        """Record completion metadata for status and logs."""
        self.in_flight = max(0, self.in_flight - 1)
        self.busy = self.in_flight > 0
        self.last_heartbeat = _utc_now_iso()
        self._log(f"[{self.last_heartbeat}] Task completed with status={status}", space)

    def _log(self, line: str, space: str = "") -> None:
        # The two lists stay the same length: a line and its space.
        while len(self.log_spaces) < len(self.logs):
            self.log_spaces.insert(0, "")
        self.logs.append(line)
        self.log_spaces.append(str(space or ""))
        if len(self.logs) > 100:
            del self.logs[:len(self.logs) - 100]
            del self.log_spaces[:len(self.log_spaces) - 100]

    def logs_for(self, space: str) -> list[str]:
        """The log lines of *space* and those of no space (Spaces S1-15)."""
        spaces = [""] * (len(self.logs) - len(self.log_spaces)) + list(self.log_spaces)
        return [line for line, of in zip(self.logs, spaces, strict=True) if of in ("", space)]


# ---------------------------------------------------------------------------
# In-process (sub_agent)
# ---------------------------------------------------------------------------

class InProcessWorker(SwarmWorker):
    """Delegates tasks via :class:`kazma_core.agent.sub_agent.SubAgentManager`.

    Args:
        name:     Worker identifier.
        role:     Semantic role (e.g. ``backend_core``).
        manager:  A ``SubAgentManager`` instance (or ``None`` to use the
                   global singleton via ``get_sub_agent_manager``).
    """

    def __init__(
        self,
        name: str,
        role: str = "",
        model: str = "",
        provider: str = "",
        capabilities: WorkerCapabilities | None = None,
        manager: Any = None,
        system_prompt: str = "",
    ) -> None:
        super().__init__(
            name=name,
            role=role,
            model=model,
            provider=provider,
            system_prompt=system_prompt,
            capabilities=capabilities or WorkerCapabilities(role=role),
        )
        self._manager = manager

    def _get_manager(self) -> Any:
        if self._manager is not None:
            return self._manager
        # Lazy import to avoid circular deps
        from kazma_core.agent.sub_agent import get_sub_agent_manager
        mgr = get_sub_agent_manager()
        if mgr is None:
            raise RuntimeError(
                "SubAgentManager not initialised. "
                "Call set_sub_agent_manager() at app startup or pass manager= explicitly."
            )
        return mgr

    async def start(self) -> None:
        self._running = True
        logger.info("[InProcessWorker:%s] started", self.name)

    async def stop(self) -> None:
        self._running = False
        logger.info("[InProcessWorker:%s] stopped", self.name)

    @property
    def worker_type(self) -> str:
        """Return the UI-facing worker type label."""
        return "in-process"

    def _own_ref(self, registry: Any, client: Any) -> str:
        """The worker's own model as a reference, from the client it runs
        on: its provider row (the client's, else the one the registry built
        it for, else the worker's) and its model (the client's, else the
        worker's). "" when no model is known: nothing is pinned."""
        from kazma_core.model_refs import format_ref

        model = (str(getattr(getattr(client, "config", None), "model", "") or "").strip()
                 or str(self.model or "").strip())
        if not model:
            return ""
        named = getattr(client, "provider_name", "")
        provider = named if isinstance(named, str) and named else ""
        if not provider:
            lookup = getattr(registry, "provider_for_client", None)
            try:
                provider = str(lookup(client) or "") if callable(lookup) else ""
            except Exception as exc:  # noqa: BLE001 - a peek; the worker's own provider stands in
                logger.warning("[InProcessWorker:%s] could not read its client's provider (%s); "
                               "pinning its own provider name", self.name, type(exc).__name__)
        return format_ref(provider or self.provider or "", model)

    def _answering_ref(self, response: Any, client: Any) -> str:
        """The model that answered *response* as a reference: the name the
        provider answered with, else the client's model, else the worker's
        own; with the worker's provider when it has one (the resolver finds
        the provider row of a bare name)."""
        from kazma_core.model_refs import format_ref

        model = (str(getattr(response, "model", "") or "").strip()
                 or str(getattr(client, "model", "") or "").strip()
                 or str(self.model or "").strip())
        return format_ref(self.provider or "", model)

    async def _handoff(
        self,
        offer: Any,
        targets: tuple[HandoffTarget, ...],
        call: Any,
        calls_in_response: int,
        *,
        task: str,
        tokens_used: int,
        cost: float,
    ) -> dict[str, Any]:
        """Answer one ``handoff_to_worker`` call: raise the request, or return
        the tool's refusal for the model (the worker then carries on).

        A handoff is refused beside other tool calls (their results would be
        lost with the worker), for an unknown worker, without a reason, when
        the commitment layer's worker scope refuses the ``delegate`` act, and
        when the engine's cycle guard refuses the hop."""
        if calls_in_response > 1:
            return {
                "content": (
                    f"Error: call {HANDOFF_TOOL_NAME} on its own, after the other tools you "
                    "need have returned. The other calls in this response ran."
                ),
                "is_error": True,
                "outcome": "policy",
            }
        outcome = handoff_call(offer, targets, call.arguments, task=task)
        if isinstance(outcome, HandoffCall):
            refused = await asyncio.to_thread(handoff_policy_refusal, dict(call.arguments or {}))
            if refused is None:
                logger.info(
                    "[InProcessWorker:%s] hands off to '%s': %s",
                    self.name, outcome.worker, outcome.reason[:120],
                )
                raise HandoffRequest(
                    target_worker=outcome.worker,
                    task=outcome.task,
                    context=outcome.context,
                    reason=outcome.reason,
                    tokens_used=tokens_used,
                    cost=cost,
                )
            outcome = f"Handoff refused: {refused.rstrip('.')}. Finish the task yourself."
        return {"content": outcome, "is_error": True, "outcome": "policy"}

    async def dispatch(
        self,
        task: str,
        context: str | SwarmDispatchContext = "",
    ) -> dict[str, Any]:
        """Dispatch a task to the LLM with tool-calling support.

        The worker runs a lightweight ReAct loop: it calls the LLM with
        available tools, executes any tool calls returned, feeds the results
        back into the conversation, and repeats until the model produces a
        final text response (or the iteration limit is reached).

        Dispatched by the engine, the model may also hand the task to another
        worker (``handoff_to_worker``, Swarm audit SW-E13): the worker then
        raises :class:`HandoffRequest` instead of returning, and the engine
        runs the target (``SwarmEngine._handle_handoff``).
        """
        import json as _json

        MAX_ITERATIONS = await asyncio.to_thread(worker_iteration_budget)  # a settings read (audit 2026-10-26 AUD-111)
        from kazma_core.agent.unrestricted import is_unrestricted

        truncator = (TruncationMiddleware(UNRESTRICTED_TOOL_RESULT_CHARS)
                     if await asyncio.to_thread(is_unrestricted) else _TRUNCATOR)
        task_id = f"swarm-{self.name}-{uuid.uuid4().hex}"
        from kazma_core.agent.effect_journal import EffectUncertain, execute_effect

        effect_state = _effect_state_for(task_id, context)
        logger.info("[InProcessWorker:%s] dispatching %s (model=%s)", self.name, task_id, self.model or "default")

        # This dispatch reads as a reader of its own: its "[ALREADY READ THIS
        # TURN]" notes are about its own reads, never the chat's or another
        # task's (FA-111), and they are dropped when it ends.
        from kazma_core.tools.file_read import enter_read_scope, leave_read_scope

        read_scope = enter_read_scope(task_id)
        # The model this worker's tools report as "the model I run on"
        # (context_info, config_read("model")): the worker's own answering
        # model, never the parent chat's pin or the install's default.
        from kazma_core.runtime.turn_model import (
            bind_answered_model,
            pin_turn_model,
            reset_answered_model,
            reset_turn_model,
        )

        answered_token = None
        pin_token = None

        # Initialize variables before try block so exception handler can access them safely
        total_tokens = 0
        total_cost = 0.0
        last_content = ""
        dispatch_started = time.monotonic()
        try:
            from kazma_core.model_registry import get_model_registry
            registry = get_model_registry()

            # Resolve the correct provider for this worker's model.
            # Priority: (1) worker's self.provider, (2) explicit model search
            # across all providers, (3) best-model-for-task when auto-spawned
            # with no model configured, (4) active/default provider fallback.
            provider = None
            if self.provider:
                provider = registry.get_client_by_provider(
                    self.provider, model=self.model or None
                )
            if provider is None and self.model:
                try:
                    provider = registry.get_model(self.model)
                except Exception:
                    logger.debug(
                        "[InProcessWorker:%s] get_model(%s) failed, falling back to get_client",
                        self.name, self.model, exc_info=True,
                    )
                    provider = registry.get_client(model=self.model)
            # (3) Auto-spawned worker with no model configured: classify the task
            # and pick the best AVAILABLE model for that task kind (user-defined
            # task default → heuristic best-match). Falls through to the active
            # profile if nothing suitable is found.
            if provider is None and not self.model and not self.provider:
                try:
                    from kazma_core.models.selection import select_provider_for_task

                    # The model defaults are settings reads (audit 2026-10-26 AUD-111).
                    chosen = await asyncio.to_thread(select_provider_for_task, registry, prompt=task)
                    if chosen is not None:
                        provider = chosen
                        logger.info(
                            "[InProcessWorker:%s] auto-selected model for task kind (prompt-classified)",
                            self.name,
                        )
                except Exception:
                    logger.debug(
                        "[InProcessWorker:%s] best-model selection failed, using active profile",
                        self.name, exc_info=True,
                    )
            if provider is None:
                # The person's own model when they have one (Spaces S2-03):
                # an identity read, off the loop.
                provider = await asyncio.to_thread(registry.get_client)

            if provider is None:
                return {"worker": self.name, "task_id": task_id, "status": "error", "output": "", "error": "No provider available"}

            # The worker's own model is this run's pin: the parent chat's pin
            # rode in with the context (detached_context), so its tools' own
            # model calls (running_client: mail analysis, research,
            # translation) went to the chat's model -- a worker on a local
            # model for a private task sent the mail to the chat's cloud
            # provider (the recheck of f13357c70). get_client, running_model
            # and running_client now agree on the worker's model.
            pin_token = pin_turn_model(self._own_ref(registry, provider))

            # NOTE: do NOT mutate provider.config.timeout here. The provider is a
            # process-wide cached singleton shared by the main agent, every other
            # worker, compaction, and cron — mutating its config permanently
            # raised every LLM call's timeout to 180s and was never restored
            # (audit finding). It was also ineffective: the httpx client bakes
            # config.timeout in at first construction (_get_client) and is then
            # cached, so by the time a worker runs the client already exists
            # with the original timeout. A per-worker longer timeout would need
            # a dedicated provider instance; until then the configured timeout
            # applies uniformly and safely.

            # ── Tool definitions ──────────────────────────────────────
            tool_defs: list[dict[str, Any]] = []
            tool_registry = None
            try:
                from kazma_core.agent.tool_registry import get_tool_registry
                tool_registry = get_tool_registry()
                all_defs = tool_registry.get_tool_definitions()
                allowed = getattr(self.capabilities, "tools", None) or []
                if allowed:
                    allowed_set = set(allowed)
                    tool_defs = [
                        td for td in all_defs
                        if td["function"]["name"] in allowed_set
                    ]
                else:
                    tool_defs = all_defs
                # A worker runs in its task's space: no host tool it may not
                # have there is offered (Spaces S1-20); its call is refused too.
                from kazma_core.spaces.scope import spaces_enforced

                if spaces_enforced():
                    from kazma_core.spaces.tools import offered_here

                    unfiltered, tool_defs = tool_defs, []  # fail closed: no list, no tools
                    tool_defs = await asyncio.to_thread(offered_here, unfiltered)
            except Exception:
                logger.debug(
                    "[InProcessWorker:%s] tool registry unavailable, proceeding without tools",
                    self.name, exc_info=True,
                )

            # ── Handoff (Swarm audit SW-E13) ──────────────────────────
            # Offered while the engine dispatches this worker and another
            # worker could take the task on; a tool whitelist must name it.
            handoff = current_handoff_offer()
            handoff_targets: tuple[HandoffTarget, ...] = ()
            whitelist = getattr(self.capabilities, "tools", None) or []
            if handoff is not None and (not whitelist or HANDOFF_TOOL_NAME in whitelist):
                handoff_targets = handoff.targets()
            if handoff_targets:
                tool_defs = [*tool_defs, handoff_tool_definition(handoff_targets)]

            # ── Build initial messages ─────────────────────────────────
            messages: list[dict[str, Any]] = []
            system_prompt = None
            context_text = ""
            if isinstance(context, SwarmDispatchContext):
                system_prompt = context.system_prompt
                context_text = context.text
            elif context:
                context_text = str(context)

            if not system_prompt and self.system_prompt:
                system_prompt = self.system_prompt

            from kazma_core.spaces.scope import spaces_enforced

            if spaces_enforced():
                # A worker serves every space: its lessons are the space's
                # it runs in, never another's (Spaces S1-15).
                system_prompt = await asyncio.to_thread(_prompt_in_this_space, self.name, system_prompt or "")

            if system_prompt:
                # The worker Soul may carry accumulated [SelfImprovement] deltas
                # derived from UNTRUSTED tool/web output. Split the trusted base
                # prompt from the deltas and fence only the untrusted deltas, so
                # a poisoned delta can't be obeyed as an instruction. (Audit AC2
                # — previously the whole prompt, deltas included, was injected
                # raw.)
                _SI_MARKER = "[SelfImprovement]"
                if _SI_MARKER in system_prompt:
                    base_soul, _, deltas = system_prompt.partition(_SI_MARKER)
                    base_soul = base_soul.rstrip()
                    if deltas.strip():
                        from kazma_core.safety.prompt_fence import format_untrusted_block

                        fenced = format_untrusted_block(
                            _SI_MARKER + deltas, source="self_improvement"
                        )
                        system_prompt = f"{base_soul}\n\n{fenced}" if base_soul.strip() else fenced
                messages.append({"role": "system", "content": system_prompt})

            # Branding + product family (short) so Arabic replies use كاظمه.
            try:
                from kazma_core.product_knowledge import identity_line

                messages.append(
                    {
                        "role": "system",
                        "content": (
                            f"{identity_line()} You are a swarm worker named "
                            f"{self.name} inside the Kazma framework. Prefer "
                            "workspace tools and accurate product terminology."
                        ),
                    }
                )
            except Exception:
                logger.debug(
                    "[InProcessWorker:%s] product identity injection skipped",
                    self.name, exc_info=True,
                )

            # ── Environment awareness (IDE/workspace/repo/tools) ──────
            # Inject a dedicated env-context system message so the worker
            # knows where the workspace is, what repo/branch it's in, and
            # which tools it has. Without this, workers get stuck on
            # discovery — they had the tools but no prompt ever told them.
            try:
                from kazma_core.ide.env_context import build_env_context

                # Honor per-task workspace_id (Phase 3) if present on the
                # dispatch context metadata.
                ws_id = None
                if isinstance(context, SwarmDispatchContext):
                    ws_id = context.metadata.get("workspace_id")
                env_block = await build_env_context(workspace_id=ws_id)
                if env_block:
                    messages.append({"role": "system", "content": env_block})
            except Exception:
                logger.debug(
                    "[InProcessWorker:%s] env context injection skipped",
                    self.name, exc_info=True,
                )

            user_content = task
            if context_text:
                user_content = f"{task}\n\n--- Context ---\n{context_text}"
            messages.append({"role": "user", "content": user_content})

            # ── ReAct loop ────────────────────────────────────────────
            final_output = ""
            executed_tools: dict[str, str] = {}  # Track "tool_name:sorted_json_args" -> result_content
            _circuit_breaker_tripped = False
            _consecutive_tool_failures = 0
            # Refused before anything ran: counted on their own allowance
            # (tool_loop_breaker.REFUSAL_ALLOWANCE), never as hard failures.
            _consecutive_refusals = 0
            _refused_signatures: list[str] = []

            for iteration in range(1, MAX_ITERATIONS + 1):
                # Resilient LLM call: transient retries + model failover chain
                # + per-call ledger (audit: swarm workers previously had only
                # a fixed 2s/4s retry and no failover).
                from kazma_core.agent.resilient_chat import resilient_chat

                response = await resilient_chat(
                    provider,
                    messages=messages,
                    tools=tool_defs if tool_defs else None,
                    model=self.model or None,
                    max_attempts=3,
                    backoff_base=2.0,
                    thread_id=task_id,
                    iteration=iteration,
                    label=f"InProcessWorker:{self.name}",
                )
                _note_progress(context, "worker_model_reply")
                reset_answered_model(answered_token)
                answered_token = bind_answered_model(self._answering_ref(response, provider))

                # Accumulate token/cost across all iterations.
                # Sum ONLY prompt_tokens + completion_tokens — NOT
                # total_tokens (which equals their sum, causing ~2x
                # over-counting if summed alongside them).
                # The one reading (token_counts): Gemini's thinking is beside
                # its completion and billed as output.
                from kazma_core.token_usage import token_counts

                counts = token_counts(getattr(response, "usage", {}) or {})
                total_tokens += counts.prompt + counts.completion
                total_cost += getattr(response, "cost_usd", 0.0) or 0.0

                # No tool calls → final response
                if not response.tool_calls:
                    final_output = response.content or last_content
                    break

                # Track any content the model produced alongside tool calls
                # so partial progress isn't lost on a later-iteration failure.
                if response.content:
                    last_content = response.content

                logger.info(
                    "[InProcessWorker:%s] iteration %d — %d tool call(s): %s",
                    self.name, iteration, len(response.tool_calls),
                    [tc.name for tc in response.tool_calls],
                )

                # Append the assistant message (with tool_calls block).
                # tool_calls is guaranteed truthy here (we checked above).
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.content or None,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": _json.dumps(tc.arguments),
                            },
                        }
                        for tc in response.tool_calls
                    ],
                }
                messages.append(assistant_msg)

                # Execute each tool call; score breaker once per round (batch).
                from kazma_core.agent.tool_loop_breaker import tool_signature, update_breaker

                batch_results: list[dict[str, Any]] = []
                batch_meta: list[tuple[Any, dict[str, Any]]] = []

                for tc in response.tool_calls:
                    effect_state["iteration"] = iteration
                    if handoff_targets and tc.name == HANDOFF_TOOL_NAME:
                        # Not a registry tool: the worker stops here and the
                        # engine dispatches the target (worker_dispatch).
                        result = await self._handoff(
                            handoff, handoff_targets, tc, len(response.tool_calls),
                            task=task, tokens_used=total_tokens, cost=total_cost,
                        )
                    elif _circuit_breaker_tripped:
                        logger.warning(
                            "[InProcessWorker:%s] Circuit breaker is active! Bypassing tool execution for '%s'.",
                            self.name, tc.name
                        )
                        result = {
                            "content": "SYSTEM OVERRIDE: Tool blocked due to consecutive hard tool failures. Synthesize final answer now.",
                            "is_error": True,
                        }
                    else:
                        tc_args_str = _json.dumps(tc.arguments, sort_keys=True)
                        tc_key = f"{tc.name}:{tc_args_str}"

                        # 1. Loop-Prevention Intercept
                        if tc_key in executed_tools:
                            prev_res = executed_tools[tc_key]
                            logger.warning(
                                "[InProcessWorker:%s] Loop detected! Tool '%s' called with identical args.",
                                self.name, tc.name
                            )
                            result_content = (
                                f"System Note: You already executed '{tc.name}' with these identical arguments. "
                                f"The previous result was: '{prev_res}'. "
                                f"Repeating this call is forbidden and will not change the outcome. "
                                f"Please either try a different search query variation, use an alternative tool, "
                                f"or formulate your final response using available knowledge."
                            )
                            # Loop intercept is policy/control, not tool death
                            result = {
                                "content": result_content,
                                "is_error": True,
                                "outcome": "policy",
                            }
                        else:
                            # 2. Fresh Tool Execution
                            if tool_registry is None:
                                result = {
                                    "content": "Tool execution unavailable: registry not loaded.",
                                    "is_error": True,
                                }
                            else:
                                try:
                                    # Per-tool wall-clock timeout (audit:
                                    # workers previously awaited tools with
                                    # no bound — a hung tool stalled the whole
                                    # swarm task until the engine reaper).
                                    import asyncio as _aio

                                    from kazma_core.agent.graph_helpers import _resolve_tool_timeout

                                    _t = await _aio.to_thread(_resolve_tool_timeout, tc.name)  # audit 2026-10-26 AUD-111
                                    if _t and _t > 0:
                                        async with _aio.timeout(_t):
                                            result = await execute_effect(tool_registry, effect_state,
                                                                          {"id": tc.id, "name": tc.name},
                                                                          tc.arguments)
                                    else:
                                        result = await execute_effect(tool_registry, effect_state,
                                                                      {"id": tc.id, "name": tc.name}, tc.arguments)
                                    executed_tools[tc_key] = result.get("content", "")
                                except EffectUncertain as exc:
                                    raise exc.for_call(tc.name, tc.arguments)
                                except TimeoutError:
                                    from kazma_core.safety.side_effects import is_read_only

                                    if not is_read_only(tc.name):
                                        raise EffectUncertain(
                                            "A mutating tool timed out. Its effects are unknown; inspect the target.",
                                            kind="timeout",
                                        ).for_call(tc.name, tc.arguments) from None
                                    logger.error(
                                        "[InProcessWorker:%s] tool %s timed out",
                                        self.name, tc.name,
                                    )
                                    result = {
                                        "content": (
                                            f"Error: Tool '{tc.name}' timed out and was aborted. "
                                            "Do NOT retry the identical call — narrow the scope or "
                                            "choose a different tool."
                                        ),
                                        "is_error": True,
                                    }
                                except Exception:
                                    logger.exception(
                                        "[InProcessWorker:%s] tool %s execution failed",
                                        self.name, tc.name,
                                    )
                                    result = {
                                        "content": f"Tool execution error: {tc.name}",
                                        "is_error": True,
                                    }

                    batch_results.append(result)
                    batch_meta.append((tc, result))

                # 3. Typed breaker — max +1 hard credit per iteration batch
                if batch_results and not _circuit_breaker_tripped:
                    _keyed = [
                        {**r, "tool_call_id": r.get("tool_call_id") or str(tc.id or i)}
                        for i, (tc, r) in enumerate(batch_meta)
                    ]
                    bstate, stamped = update_breaker(
                        _consecutive_tool_failures,
                        _keyed,
                        previous_refusals=_consecutive_refusals,
                        previous_refused_signatures=_refused_signatures,
                        signatures_by_id={
                            str(r["tool_call_id"]): tool_signature(tc.name, tc.arguments or {})
                            for (tc, _), r in zip(batch_meta, _keyed, strict=True)
                        },
                    )
                    _consecutive_tool_failures = bstate.consecutive_hard_rounds
                    _consecutive_refusals = bstate.consecutive_refusal_rounds
                    _refused_signatures = bstate.refused_signatures
                    if bstate.tripped:
                        logger.warning(
                            "[InProcessWorker:%s] Circuit breaker tripped (%s): %d hard rounds, %d refused rounds.",
                            self.name,
                            bstate.tripped_by or "hard",
                            _consecutive_tool_failures,
                            _consecutive_refusals,
                        )
                        _circuit_breaker_tripped = True
                    batch_results = stamped
                    batch_meta = [
                        (tc, stamped[i]) for i, (tc, _) in enumerate(batch_meta)
                    ]

                for tc, result in batch_meta:
                    # Audit AC6: centrally truncate tool results before they
                    # enter the worker's ReAct loop. TruncationMiddleware caps
                    # at MAX_TOKENS chars so an unbounded tool output (file
                    # read, web crawl) can't overflow the worker context or
                    # cause a re-compact loop. The supervisor path already
                    # truncates via truncate_tool_result; this brings the swarm
                    # worker to parity.
                    _raw = result.get("content", "")
                    _truncated = truncator.process(tc.name, _raw)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": _truncated.output,
                    })
                _note_progress(context, "worker_tool_round")

            else:
                # Iteration limit exhausted — make one final LLM call WITHOUT
                # tools to force a text answer from whatever was collected.
                logger.info("[InProcessWorker:%s] Max iterations hit — forcing final synthesis", self.name)
                from kazma_core.agent.resilient_chat import resilient_chat

                try:
                    _final_msgs = list(messages) + [{"role": "user", "content": "Provide your complete final answer now based on all the research above. Do not call any tools. Write the full report."}]
                    # Through resilient_chat like every turn of the loop:
                    # the per-call ledger row (the task's id as thread),
                    # transient retries and the failover chain. A bare
                    # ``provider.chat`` here wrote no ledger row, so this
                    # call's cost was missing from the ledger, and one
                    # transient error lost the answer (audit 2026-10-26
                    # AUD-119).
                    _final_resp = await resilient_chat(
                        provider,
                        messages=_final_msgs,
                        tools=None,
                        model=self.model or None,
                        max_attempts=3,
                        backoff_base=2.0,
                        thread_id=task_id,
                        iteration=MAX_ITERATIONS + 1,
                        label=f"InProcessWorker:{self.name}:final",
                        # The whole report is the answer: hidden reasoning
                        # spent half of a 16,384-token limit and cut it off
                        # (live 2026-11-14). resilient_chat passes the switch
                        # only to a client that takes it.
                        reasoning="off",
                    )
                    final_output = _final_resp.content or last_content or "Max tool-use iterations reached without a final answer."
                    _final_usage = getattr(_final_resp, "usage", {}) or {}
                    from kazma_core.token_usage import token_counts

                    _final_counts = token_counts(_final_usage)
                    total_tokens += _final_counts.prompt + _final_counts.completion
                    total_cost += getattr(_final_resp, "cost_usd", 0.0) or 0.0
                except Exception as exc:
                    logger.warning(
                        "[InProcessWorker:%s] final answer at the iteration limit failed (%s); "
                        "returning the last partial answer",
                        self.name, type(exc).__name__,
                    )
                    final_output = last_content or "Max tool-use iterations reached without a final answer."

            return {
                "worker": self.name,
                "task_id": task_id,
                "status": "success",
                "output": final_output,
                "error": None,
                "tokens_used": total_tokens,
                "cost": total_cost,
                "duration_seconds": time.monotonic() - dispatch_started,
            }
        except HandoffRequest:
            raise  # the engine hands the task on (worker_dispatch catches it)
        except EffectUncertain as exc:
            # The task ends on the person's answer: what was tried, what may
            # or may not have happened, how to check -- in the language of
            # the task (agent.unknown_outcome, 2026-12: the note alone, in
            # English). Never retried (``retry_safe`` False).
            from kazma_core.agent.unknown_outcome import unknown_outcome_answer

            logger.error("[InProcessWorker:%s] effect withheld for %s: %s", self.name, exc.tool or "a tool", exc)
            answer = await asyncio.to_thread(unknown_outcome_answer, exc.tool, exc.arguments, exc.kind,
                                             user_text=task, reason=exc.reason)
            return {
                "worker": self.name, "task_id": task_id, "status": "error",
                "output": "", "error": answer, "retry_safe": False,
                "tokens_used": total_tokens, "cost": total_cost,
                "duration_seconds": time.monotonic() - dispatch_started,
            }
        except Exception as exc:
            logger.exception("[InProcessWorker:%s] dispatch failed", self.name)
            # Preserve partial progress: if the ReAct loop accumulated
            # any content before the exception, return it rather than
            # discarding everything.  The accumulated tokens/cost are
            # also retained for accurate accounting.
            return {
                "worker": self.name,
                "task_id": task_id,
                "status": "error",
                "output": last_content if last_content else "",
                "error": str(exc)[:500],
                "tokens_used": total_tokens,
                "cost": total_cost,
                "duration_seconds": time.monotonic() - dispatch_started,
            }
        finally:
            reset_answered_model(answered_token)
            reset_turn_model(pin_token)
            leave_read_scope(read_scope)
