"""Supervisor node — the ReAct brain (extracted from graph_builder)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from kazma_core.agent.answer_quality import (
    TOOL_ARGUMENT_RECHECK,
    looks_like_tool_arguments,
)
from kazma_core.agent.chat_reasoning import chat_reasoning_kwargs
from kazma_core.agent.graph_helpers import (
    _ensure_about_user,
    _ensure_base_prompt,
    _ensure_environment_note,
    _ensure_personality,
    _ensure_space_lessons,
    _memory_explain_cv,
    _rag_top_k,
    is_unusable_assistant_content,
    sanitize_tool_chains,
)
from kazma_core.agent.plan_fence import (
    AUTO_CONTINUE_PROMPT,
    normalize_plan_fence,
    tools_ran_this_turn,
)
from kazma_core.agent.plan_fence import (
    split_plan_and_prose as _split_plan_fence,
)
from kazma_core.agent.source_grounding import with_source_grounding
from kazma_core.agent.state import NodeName, PendingToolCall, SupervisorState
from kazma_core.agent.task_ledger import (
    extract_next_action as _extract_next_action,
)
from kazma_core.agent.task_ledger import (
    format_ledger_block as _format_ledger_block,
)
from kazma_core.agent.task_ledger import (
    get_ledger_store as _get_ledger_store,
)
from kazma_core.agent.task_ledger import (
    resolve_continuation as _resolve_ledger_continuation,
)
from kazma_core.llm_provider import LLMProvider
from kazma_core.llm_stream import invoke_llm_chat
from kazma_core.spaces.scope import bound_asker, space_of_state
from kazma_core.summarizer import _normalize_msg
from kazma_core.turn_notes import note_kind, opens_with

logger = logging.getLogger(__name__)

# Loop breaker floor: never fire before this iteration (early legit bursts
# of similar-shaped calls — batch posts, parallel reads — must not trip).
_LOOP_BREAK_MIN_ITERATION = 6

# ── Failover state (module-level, process-wide) ──────────────────────
# One-off failover clients cached by model id (created only on primary
# failure; never mutate the active profile). Cooldowns give a failing
# provider time to recover before it is tried again.
_failover_clients: dict[str, Any] = {}
_failover_cooldowns: dict[str, float] = {}
_failover_built_for: int | None = None  # the registry generation (FA-106)


def reset_failover_cache() -> None:
    """Forget cached failover clients and cooldowns (a model or provider changed).

    A cached client keeps the base URL and credentials it was built with, so
    a reconfigured or removed provider would go on being used for failover
    until a restart. Callers import this by name: reaching for the dicts
    through a module alias broke silently when the graph was split
    (2026-08-25 to 2026-09-30, ``tests/test_failover_cache_reset.py``).
    """
    global _failover_built_for
    _failover_clients.clear()
    _failover_cooldowns.clear()
    _failover_built_for = None


def _follow_registry(registry: Any) -> None:
    """Drop the failover cache when the providers changed since it was built
    (FA-106): a save in Settings reaches the next failover, whatever path
    made it."""
    global _failover_built_for
    generation = getattr(registry, "generation", None)
    if isinstance(generation, int) and generation != _failover_built_for:
        reset_failover_cache()
        _failover_built_for = generation


_KNOWLEDGE_NOTE = '<kazma:data source="knowledge"'


def _is_knowledge_note(message: Any) -> bool:
    return (isinstance(message, dict) and message.get("role") == "system"
            and str(message.get("content") or "").startswith(_KNOWLEDGE_NOTE))


def _knowledge_inject_for_turn(user_text: str) -> Any:
    """The turn's Knowledge block, or None (blocking: run in a thread).

    None when the Settings switch "Inject Knowledge into chat"
    (``memory.v2.merge_knowledge_into_chat``) is off. The kill switch and
    each library's opt-in are checked by
    :func:`kazma_core.stores.knowledge_index.build_knowledge_inject`. The
    caller removes any Knowledge note already in the messages first: a turn
    carries ONE (KB-S08). None too for a person without Knowledge (Spaces
    S2-11), or whose features cannot be read.
    """
    from kazma_core.spaces.features import grants_here
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        grants = grants_here()
    except IdentityUnavailable:
        return None
    if grants is not None and not grants.has("knowledge"):
        return None
    try:
        from kazma_core.memory.config import read_memory_cfg

        if not ((read_memory_cfg() or {}).get("v2") or {}).get("merge_knowledge_into_chat", True):
            return None
        from kazma_core.stores.knowledge_index import build_knowledge_inject

        return build_knowledge_inject(user_text)
    except Exception:
        logger.warning("[Supervisor] Knowledge Library inject skipped", exc_info=True)
        return None


async def _feature_off_decision(decision: Any, user_text: str) -> Any:
    """*decision*, changed when its primary act asks for work of a feature
    that is off for the person (Spaces S2-11, ``features.intent_feature_plan``):

    * the work would really start -- a constrained decision whose note tells
      the model to say so plainly and start nothing (live 2026-12-05:
      Research off, "research the history of Muscat's port", and the plan
      note sent the model to search and read for ~800k tokens);
    * plain research with Web on -- the plan becomes "one quick search is
      fine", and nobody is told anything is off;
    * anything else (a loose "multi-agent", "fan out") -- the plan is dropped
      and the turn goes on as an ordinary one (review of b8814f3ce, H1).

    No handler in any case. Unreadable grants: the decision as it was (the
    handler's own check refuses the work)."""
    import dataclasses

    from kazma_core.agent.intent.types import RouteKind
    from kazma_core.spaces.features import DROP_PLAN, intent_feature_plan
    from kazma_core.spaces.identity import IdentityUnavailable

    acts = [(a.kind, a.confidence, a.source) for a in decision.acts]
    try:
        plan = await asyncio.to_thread(intent_feature_plan, acts, user_text)
    except IdentityUnavailable:
        return decision
    if plan is None:
        return decision
    kind, note = plan
    logger.info("[Supervisor] Intent Engine: the work asked for is off for this person (%s)", kind)
    if kind == DROP_PLAN:
        return dataclasses.replace(decision, route=RouteKind.LOOP, handler=None, plan_note="")
    return dataclasses.replace(decision, route=RouteKind.CONSTRAIN, handler=None, plan_note=note)


def _last_tool_tests_failed(messages: list[Any]) -> bool:
    """True when the most recent tool result is a failed nearby-pytest verify."""
    for msg in reversed(messages or []):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role == "tool":
            content = str(msg.get("content") or "")
            return "TESTS FAILED" in content
        if role == "user":
            return False
    return False


def _chat_kept_out_of_memory(state: Any) -> bool:
    """Whether the turn's chat is kept out of memory (the chat's Memory
    menu, ``/memory off``): such a chat neither remembers nor recalls
    (2026-12). Blocking (the forget ledger): the caller runs it off the loop.
    A keep-out that cannot be read is taken as one -- nothing is recalled --
    and said at WARNING."""
    import sqlite3

    thread = str(state.get("thread_id") or "")
    if not thread:
        return False
    from kazma_core.memory.forget import chat_remembered

    try:
        return not chat_remembered(thread, tenant_id=space_of_state(state))
    except (sqlite3.Error, OSError):
        logger.warning("[Supervisor] whether this chat is kept out of memory could not be read: nothing is "
                       "recalled this turn", exc_info=True)
        return True


def _recall_turn_key(state: Any, messages: list[Any]) -> str | None:
    """The turn's recall-record key (``recall_records.turn_key``; pure: no
    I/O); None with no thread."""
    from kazma_core.memory.recall_records import turn_key

    return turn_key(state.get("thread_id"), messages)


async def _record_turn_recall(key: str | None, state: Any, result: Any, started: float, *,
                              error: bool = False) -> None:
    """Keep what the turn's recall showed (``memory/recall_records.py``, the
    memory framework audit's F14, part H): the ids, empty, degraded, failed
    (recall answers a failure in its result; *error* when it raised) and how
    long it took. Off the loop; ``record_recall`` never raises, so it never
    fails the turn."""
    if not key:
        return
    from kazma_core.memory.recall_records import record_recall

    await asyncio.to_thread(
        record_recall, key, tenant_id=space_of_state(state), asker=bound_asker() or "",
        result=result, latency_ms=(time.perf_counter() - started) * 1000.0, error=error)


async def _turn_client(
    llm: Any, state: Any, query: str, model_router: Any | None,
) -> tuple[Any, str | None]:
    """``(client, model)`` the turn's model call goes to: the route for
    *query* (``models.defaults.<kind>`` win over keywords), then the live
    client (the turn's pin, the checkpointed model, the route). The one
    answer for the call and for the daily limit's admission (a turn past
    the limit starts only on the person's own key, Spaces S2-04). Never
    raises: a failure keeps *llm*."""
    routed_model = None
    routed_client = None
    if query:
        try:
            from kazma_core.models.selection import resolve_supervisor_route

            # The model defaults and the registry: settings reads (audit 2026-10-26 AUD-111).
            routed_model, routed_client, _profile = await asyncio.to_thread(
                resolve_supervisor_route,
                query,
                model_router=model_router,
            )
            if routed_model:
                logger.info(
                    "[Supervisor] Routed profile=%s model=%s (defaults win over keywords)",
                    _profile,
                    routed_model,
                )
        except Exception:
            logger.debug("[Supervisor] route resolve failed", exc_info=True)
            if model_router is not None:
                from kazma_core.models.router import ModelRouter

                profile = ModelRouter.classify(query)
                model_spec = model_router.route(profile)
                routed_model = model_spec.model

    # Call-time client: never use the compile-time captured ``llm`` when
    # the registry has current credentials. The turn pin is a ContextVar
    # and evaporates on later ReAct iterations of the same turn; checkpointed
    # ``last_model`` is the durable fallback (2026-09-11 DeepSeek 401).
    turn_llm = llm
    try:
        from kazma_core.runtime.live_llm import resolve_live_client

        turn_llm, _chosen = await asyncio.to_thread(
            resolve_live_client, llm, state=state, model=routed_model,
        )
        if _chosen:
            routed_model = _chosen
            routed_client = None
            logger.info("[Supervisor] live client model=%s", _chosen)
        elif routed_client is not None:
            turn_llm = routed_client
    except Exception:
        turn_llm = llm
        if routed_client is not None:
            turn_llm = routed_client
    return turn_llm, routed_model


async def supervisor_node(
    state: SupervisorState,
    *,
    llm: LLMProvider,
    system_prompt: str,
    tool_definitions: list[dict[str, Any]],
    tool_executor: Any,  # LocalToolRegistry or ToolRegistry
    cost_breaker: Any,  # CostCircuitBreaker
    authority: Any,  # ContextAuthority
    tracer: Any,  # KazmaTracer
    model_router: Any | None = None,  # ModelRouter for multi-model routing
    personality_prompt: str | None = None,  # Active personality system prompt
) -> dict[str, Any]:
    """Supervisor node — the brain of the ReAct loop.

    Responsibilities:
      1. Enforce cost circuit breaker.
      2. Check & trigger 80% context compaction.
      3. Call the LLM with conversation + tool schemas.
      4. Route: tool_calls → TOOL_WORKER, text → RESPOND.
    """
    iteration = state.get("iteration", 0)
    messages = [_normalize_msg(m) for m in state.get("messages", [])]
    if iteration > 0:
        # A turn let in past its person's daily limit on their own key keeps
        # to their own keys (S2-04); its first step decides, below.
        from kazma_core.spaces.daily_limits import hold_to_own_keys

        hold_to_own_keys(state)

    logger.info("[Supervisor] iteration=%d messages=%d", iteration, len(messages))

    from kazma_core.agent.task_runtime_config import task_runtime_enabled as _task_rt_enabled

    _task_runtime_on = await asyncio.to_thread(_task_rt_enabled)

    def _ec(cause: str) -> dict[str, Any]:
        return {"exit_cause": cause} if _task_runtime_on else {}

    # Spec section 8 (High 6 / stage 2 review 3): when a forget/abort/rewind
    # scrubbed this thread's ledger (bumping stop_gen), strip any previously
    # injected ledger blocks and drained steer notes from the checkpoint-restored
    # messages before the LLM sees them — whether the switch is on or off — and
    # record the new generation so the cleaned list persists.
    _stop_gen_patch: dict[str, Any] = {}
    _sg_tid = str(state.get("thread_id") or "").strip()
    if _sg_tid:
        import sqlite3

        from kazma_core.db.pg_helpers import store_errors

        try:
            _cur_sg = await asyncio.to_thread(_get_ledger_store().latest_stop_gen, _sg_tid)
        except (OSError, sqlite3.Error, *store_errors()):
            # Main does not read this with the switch off, so a database error
            # there is not fatal. The turn goes on without a scrub.
            logger.warning(
                "[Supervisor] stop generation could not be read; the turn goes on",
                exc_info=True,
            )
            _cur_sg = 0
        if _cur_sg > int(state.get("ledger_stop_gen") or 0):
            from kazma_core.agent.steer import is_steer_note
            from kazma_core.turn_notes import note_kind as _note_kind

            messages = [
                m
                for m in messages
                if _note_kind(m) != "task_ledger" and not is_steer_note(m.get("content"))
            ]
            _stop_gen_patch = {"ledger_stop_gen": _cur_sg}

    # ── Iteration-efficiency nudges (audit 2026-08-15) ──────────────
    # Long tasks burn iterations on one-tool-per-turn patterns (71 of 117
    # calls were python_exec on a calendar reproduction task). Inject a
    # strategy-change hint at milestones so the model course-corrects
    # BEFORE hitting the hard iteration wall.
    _ITER_NUDGE_MARKERS = (20, 40, 60, 80)
    _budget_nudge: dict[str, Any] | None = None
    if iteration in _ITER_NUDGE_MARKERS:
        _max_iter_now = int(state.get("max_iterations") or 15)
        _remaining = max(0, _max_iter_now - iteration)
        _budget_nudge = {
            "role": "system",
            "content": (
                f"SYSTEM BUDGET CHECK: You have used {iteration} iterations "
                f"({_remaining} remaining of {_max_iter_now}). If you are making "
                "steady progress, continue. If you are LOOPING (re-reading files "
                "you already read, writing debug scripts, retrying similar code):\n"
                "- BATCH tool calls: issue MULTIPLE reads/writes in ONE response\n"
                "- Use structured tools (generate_pdf, file_write) not python_exec\n"
                "- Summarize what you have so far and produce the final output NOW"
            ),
        }
        logger.info(
            "[Supervisor] iteration-efficiency nudge injected at iteration=%d "
            "(ephemeral — not checkpointed)",
            iteration,
        )

    # A task turn's cap is the frozen ledger budget. There is no mission
    # wave that resets the iteration counter past Settings max_iterations.

    # ── Reset tool circuit breaker and cost breaker timer on new user turn ──
    # The breaker trips after 2 consecutive empty/failed tool results.
    # Without this reset, the breaker stays tripped permanently across
    # all subsequent turns (state persists in the checkpointer).
    breaker_reset = dict(_stop_gen_patch)
    if iteration == 0:
        from kazma_core.safety.outside_text_fetch import outside_text_at_turn_start

        if (
            state.get("circuit_breaker_tripped", False)
            or state.get("consecutive_tool_failures", 0) > 0
            or state.get("consecutive_refusals", 0) > 0
        ):
            logger.info("[Supervisor] Resetting tool circuit breaker for new turn")
        breaker_reset = {
            **_stop_gen_patch,
            "circuit_breaker_tripped": False,
            "consecutive_tool_failures": 0,
            "consecutive_refusals": 0,
            "refused_signatures": [],
            "tool_argument_rechecks": 0,
            # What the last turn read from outside is not this turn's; a
            # delegated task keeps what its delegating turn carried, a
            # mission's next wave its own; an approval resume keeps it
            # (safety.outside_text_fetch). The pages the kept history still
            # holds are counted below, once the call's messages are final.
            "outside_text": outside_text_at_turn_start(
                state.get("outside_text"), (),
                continuing=False,
            ),
        }
        if cost_breaker and hasattr(cost_breaker, "record_user_interaction"):
            cost_breaker.record_user_interaction()

    # ── Cost breaker gate ──────────────────────────────────────────
    if cost_breaker.should_halt():
        logger.warning("[Supervisor] Cost breaker tripped — forcing respond")
        from kazma_core.agent.turn_input import extract_latest_user_text
        from kazma_core.language_lock import in_their_language

        return {
            **breaker_reset,
            "next_node": NodeName.RESPOND,
            **_ec("budget"),
            "messages": messages
            + [
                {
                    "role": "assistant",
                    # In the user's language (roadmap theme 6): it was Arabic
                    # whatever they wrote.
                    "content": in_their_language(
                        extract_latest_user_text(messages, image_marker=False),
                        "⚠️ This session's budget is spent. Restart it or contact the administrator.",
                        "⚠️ ميزانية الجلسة انتهت. أعد التشغيل أو اتصل بالمسؤول.",
                    ),
                }
            ],
        }

    # ── The turn's token budget and the daily cost limit (plan E1) ─────
    # agent/turn_token_budget.py: every model call of the turn counts; at 70 %
    # the call carries a budget note, at the limit the turn stops with what it
    # has. A turn that starts is refused once today's spend reached the daily
    # limit. Both reads are settings/ledger I/O, so off the loop.
    from kazma_core.agent import turn_token_budget as _ttb

    _token_base = await asyncio.to_thread(
        _ttb.resolve_turn_token_budget, str(state.get("thread_id") or "") or None
    )
    _turn_view: Any = state
    if iteration == 0:
        from kazma_core.agent.turn_input import extract_latest_user_text as _latest_text

        _turn_user_text = _latest_text(messages, image_marker=False)
        _turn_start = _ttb.start_of_turn(state, _turn_user_text, _token_base)
        breaker_reset = {**breaker_reset, **_turn_start}
        _turn_view = {**state, **_turn_start}
        # The own-key rule (S2-04) starts afresh: a checkpoint keeps the last turn's.
        breaker_reset = {**breaker_reset, "own_keys_only": False}
        _turn_view = {**_turn_view, "own_keys_only": False}
        _daily = await asyncio.to_thread(_ttb.daily_limit_check)
        if _daily.get("over"):
            logger.warning(
                "[Supervisor] daily cost limit reached ($%.2f of $%.2f) — turn refused",
                float(_daily.get("spent") or 0.0), float(_daily.get("limit") or 0.0),
            )
            return {
                **breaker_reset,
                    "next_node": NodeName.RESPOND,
                **_ec("budget"),
                "messages": messages + [{
                    "role": "assistant",
                    "content": _ttb.daily_refusal_text(
                        _turn_user_text, float(_daily.get("spent") or 0.0),
                        float(_daily.get("limit") or 0.0),
                    ),
                }],
            }
        # The person's own daily limit (Spaces S2-02): only where Spaces is
        # enforced and a person is bound -- may_apply is a check in memory,
        # so an install with one account reads nothing more here.
        from kazma_core.spaces import daily_limits as _person_limits

        if _person_limits.may_apply():
            _mine = await asyncio.to_thread(_person_limits.verdict)
            # Past the limit the turn still starts when the model its call
            # goes to is one they hold a key of their own for (S2-04): their
            # own-key spend is not counted, and the whole turn then uses
            # their own keys only (LLMProvider._person_call refuses the rest).
            _own_key_turn = False
            if _mine and _mine.get("over"):
                _first_client, _first_model = await _turn_client(
                    llm, state, _turn_user_text, model_router,
                )
                _own_key_turn = await asyncio.to_thread(
                    _person_limits.on_own_key, str(getattr(_first_client, "provider_name", "") or ""),
                )
            if _own_key_turn:
                logger.info("[Supervisor] a person past their daily limit: the turn runs on "
                            "their own key (%s)", _first_model or "")
                _person_limits.hold_to_own_keys({"own_keys_only": True})
                breaker_reset = {**breaker_reset, "own_keys_only": True}
                _turn_view = {**_turn_view, "own_keys_only": True}
            elif _mine and _mine.get("over"):
                logger.warning("[Supervisor] a person's daily limit is reached -- turn refused")
                return {
                    **breaker_reset,
                            "next_node": NodeName.RESPOND,
                    **_ec("budget"),
                    "messages": messages + [{
                        "role": "assistant",
                        "content": _person_limits.refusal_text(_turn_user_text, _mine),
                    }],
                }
    _token_limit = _ttb.effective_limit(_turn_view, _token_base)
    _turn_tokens_used = int(_turn_view.get("turn_tokens") or 0)

    # Mid-turn LLM summarization removed. Oversized contexts are handled
    # later via deterministic trim_messages (after Working Memory is set).
    # ContextAuthority may still run for observability / needs_compaction
    # flag, but we never replace messages with an LLM summary mid-loop.
    try:
        # (A `state_for_check = {**state, "messages": messages}` dict was built
        # here and never read — a leftover from when this block still passed a
        # state to the authority. should_compact takes `messages` directly.
        # Removed 2026-09-16; it copied the whole state on every turn.)
        if authority is not None and hasattr(authority, "counter"):
            if authority.counter.should_compact(messages) or state.get("needs_compaction"):
                breaker_reset = {
                    **breaker_reset,
                    "needs_compaction": True,
                }
                logger.info(
                    "[Supervisor] Context over budget — will apply deterministic trim "
                    "(no LLM summarize)"
                )
    except Exception:
        logger.debug("[Supervisor] budget probe skipped", exc_info=True)

    # ── Ensure system prompt and personality are present ───────────
    # The base system prompt goes first on EVERY call, with the day's date
    # and cultural context, replacing the copy the checkpoint holds; the
    # personality prompt right after it. It was added only when the call
    # held no system message -- never, on a real turn (2026-10-23).
    try:
        from kazma_core.cultural_context_enrichment import daily_prompt_note

        _daily = await asyncio.to_thread(daily_prompt_note)
    except RuntimeError:  # the thread pool is shut down: a call without the date beats none
        logger.debug("[Supervisor] daily note skipped", exc_info=True)
        _daily = ""
    # The lessons are never part of the base prompt: one built by an older
    # Kazma with a Soul baked in has it cut here (the turn's current lessons
    # are added below).
    from kazma_core.skills.self_improvement import without_baked_soul

    system_prompt = without_baked_soul(system_prompt)
    messages = _ensure_base_prompt(messages, system_prompt, daily_note=_daily)
    if personality_prompt:
        messages = _ensure_personality(messages, system_prompt, personality_prompt)

    # ── The user's "About me" (plan C1), on every call of every turn ──
    # Read per call (one SQLite row, off the loop) so an edit in Settings
    # reaches the next call. A read failure costs this call the block, never
    # the turn.
    import sqlite3

    from kazma_core.memory.profile import about_block, about_for_turn

    try:
        # The asker's own text in a shared space (Spaces S1-11, N31).
        _about = await asyncio.to_thread(about_for_turn, space_of_state(state), bound_asker())
    except sqlite3.Error:
        logger.warning("[Supervisor] About me unreadable; this call goes without it", exc_info=True)
        _about = {"about": ""}
    messages = _ensure_about_user(messages, about_block(_about.get("about", "")))

    # ── The lessons of the turn's space (Spaces S1-10) ──
    # The supervisor is the one place a turn's lessons are added, on every
    # surface and every install: one current, fenced copy, read at the start
    # of the turn (it stays in the turn's messages). Any other copy the call
    # holds is dropped. On an install that does not enforce Spaces it is the
    # one Soul; enforced, the step's space's, and a turn with no space reads
    # none. (The transports and the agent's base prompt each added one, so
    # the model saw it twice, the base prompt's copy stale.)
    if iteration == 0:
        from kazma_core.db.pg_helpers import store_errors
        from kazma_core.skills.self_improvement import space_lessons_note
        from kazma_core.spaces.scope import NoSpaceBound

        try:
            _lessons_note = await asyncio.to_thread(space_lessons_note, space_of_state(state))
        except NoSpaceBound:
            logger.warning("[Supervisor] no space is bound to this turn: it reads no lessons")
            _lessons_note = ""
        except store_errors():  # the settings store away, or the thread pool shut down
            logger.warning("[Supervisor] lessons unreadable; this turn goes without them", exc_info=True)
            _lessons_note = ""
        messages = _ensure_space_lessons(messages, _lessons_note)

    # ── The workspace this turn runs in (the "environment" turn note) ──
    # One copy, current, on every surface: the web transport adds it; for a
    # turn that arrives without one (the chat apps, a scheduled task, a child
    # graph) it is built here. Until 2026-11-15 the agent baked the block it
    # saw at server start into the base prompt as well -- a second copy, and
    # a stale one after Switch Repo -- and the chat apps had only that copy.
    if iteration == 0 and not any(note_kind(m) == "environment" for m in messages):
        try:
            from kazma_core.ide.env_context import build_env_context

            _env_block = await build_env_context()  # git probes, off the loop
        except Exception:  # noqa: BLE001 -- a call without the block beats no call
            logger.warning("[Supervisor] workspace block unavailable for this turn", exc_info=True)
            _env_block = ""
        messages = _ensure_environment_note(messages, _env_block)

    # ── What changed in the user's facts since the last reply (the audit's F1) ──
    # An update Kazma made from their words, a correction waiting for their
    # answer (memory/changes.py): the first turn of the chat they came from
    # after they were made is told, once. A read failure costs this turn the
    # note; the Memory page and /memory changes still show them.
    # The changes are marked told only after the model answered (below): a
    # failed call does not spend the note (the third review of F1, item 6).
    _changes_told: list[str] = []
    _changes_tenant = ""
    if iteration == 0:
        from kazma_core.memory.changes import read_changes_note
        from kazma_core.spaces.scope import NoSpaceBound

        try:
            _changes_tenant = space_of_state(state)
            _changes_note, _changes_told = await asyncio.to_thread(
                read_changes_note, tenant_id=_changes_tenant,
                thread_id=str(state.get("thread_id") or ""),
            )
        except NoSpaceBound:
            logger.warning("[Supervisor] no space is bound to this turn: it reads no memory changes")
            _changes_note = ""
        except sqlite3.Error:
            logger.warning("[Supervisor] memory changes unreadable; this turn goes without the note",
                           exc_info=True)
            _changes_note = ""
        if _changes_note:
            messages.insert(1, {"role": "system", "content": _changes_note})

    # ── LLM call ──────────────────────────────────────────────────
    # Extract the latest user message (used by both the model router and
    # per-turn memory retrieval below).
    # The text parts only: ``str(content)`` of a photo turn is the Python
    # repr of the parts, base64 and all -- recall embedded 200,000 characters
    # and built a 6,000-term keyword query (Memory audit M17).
    from kazma_core.agent.turn_input import extract_latest_user_text

    last_user_content = extract_latest_user_text(messages, image_marker=False)

    # Same-session short continuations ("Proceed", "try now") must inherit
    # the prior task — expand recall query + pin a continuity system note.
    # Opposite case: bulk "add this to ShipX memory" after a reminder thread
    # must NOT inherit ZCode/session topics via recall session_boost.
    # Topic shifts drop session boost and supersede the open task focus.
    _recall_query = last_user_content
    _store_intent = False
    _graph_cleanup = False
    _multi_part = False
    _store_focus = ""
    _recall_session_id = state.get("thread_id")
    _intent_mode = "normal"
    # S3-1/S2-1: stub-segment count for the context_compacted chip. Bound
    # BEFORE the intent try-block — an exception in classification must not
    # leave it unbound for the trim block below.
    _stubbed_segments = 0
    # Merged into every supervisor return after classification (focus lifecycle).
    intent_patch: dict[str, Any] = {}
    _decision = None
    _ledger_clarify = False
    try:
        from kazma_core.agent.state import TaskStatus
        from kazma_core.agent.turn_input import (
            classify_turn_intent,
            extract_store_focus_query,
            latest_turn_priority_note,
            prior_substantive_user_texts,
        )

        _prev_status = str(state.get("task_status") or TaskStatus.IDLE)
        _prev_goal = str(state.get("task_goal_summary") or "")
        # The drift check embeds the text; the rules read settings (audit 2026-10-26 AUD-111).
        _intent_mode = await asyncio.to_thread(
            classify_turn_intent,
            last_user_content,
            messages=messages,
            task_status=_prev_status,
            task_goal_summary=_prev_goal,
            use_embedding_drift=(iteration == 0),
        )
        _graph_cleanup = _intent_mode == "cleanup"
        _multi_part = _intent_mode == "multi_part"
        _store_intent = _intent_mode in ("store", "multi_part")
        _is_continue = _intent_mode == "continue"
        # S2-1: only an EXPLICIT shift (user verifiably said so; legacy
        # "shift" from old checkpoints counts) disarms recall and supersedes
        # the task. Inferred drift re-ranks/stubs but never disables recall —
        # turning recall off the instant context is lost is backwards.
        _is_shift = _intent_mode in ("shift", "shift_explicit")
        _is_shift_explicit = _is_shift
        _is_shift_inferred = _intent_mode == "shift_inferred"

        intent_patch["intent_mode"] = _intent_mode

        # ── Intent Engine (§14 of KAZMA_INTENT_ENGINE.md) ─────────────
        # Classify every turn (focus + acts + entities) and write the
        # decision onto SupervisorState. Route is constrain or loop.
        # A clear ask gets a plan note. Nothing runs a handler in place of
        # the turn.
        _decision = None
        if iteration == 0:
            try:
                from kazma_core.agent.intent.classify import classify_turn
                from kazma_core.agent.intent.config import intent_engine_enabled

                if await asyncio.to_thread(intent_engine_enabled):
                    _atts = list(state.get("active_attachments") or [])
                    if not _atts:
                        try:
                            from kazma_core.agent.turn_input import extract_active_attachments

                            _atts = extract_active_attachments(
                                messages, user_text=last_user_content
                            )
                        except Exception:
                            _atts = []
                    _decision = await classify_turn(
                        last_user_content,
                        messages=messages,
                        attachments=_atts,
                        task_status=_prev_status,
                        task_goal_summary=_prev_goal,
                        llm=llm,
                        use_embedding_drift=(iteration == 0),
                        focus=_intent_mode,
                    )
                    _intent_mode = _decision.focus
                    intent_patch["intent_mode"] = _decision.focus
                    intent_patch["intent_route"] = str(_decision.route)
                    intent_patch["intent_acts"] = [
                        {"kind": a.kind, "confidence": a.confidence, "slots": a.slots, "source": a.source}
                        for a in _decision.acts
                    ]
                    intent_patch["intent_reason"] = _decision.reason
                    logger.info(
                        "[Supervisor] Intent Engine: focus=%s route=%s acts=%s reason=%s source=%s",
                        _decision.focus,
                        _decision.route,
                        [(a.kind, round(a.confidence, 2)) for a in _decision.acts],
                        _decision.reason,
                        _decision.source,
                    )
            except Exception:
                logger.debug("[Supervisor] Intent engine failed (non-fatal)", exc_info=True)
                _decision = None
            if _decision is not None:
                # Work of a feature that is off for the person: the turn says
                # so, and nothing stands in for it (2026-12-05).
                _decision = await _feature_off_decision(_decision, last_user_content)
                intent_patch["intent_route"] = str(_decision.route)
            if _decision is not None and _decision.handler:
                # A decision whose work needs a feature the person has not
                # got (Spaces S2-11) is no decision: the turn goes on as an
                # ordinary one, where that feature's tools are not offered.
                from kazma_core.spaces.features import intent_refusal
                from kazma_core.spaces.identity import IdentityUnavailable

                try:
                    _lacking = await asyncio.to_thread(intent_refusal, _decision.handler)
                except IdentityUnavailable:  # unreadable grants: never start the work
                    _lacking = "unknown"
                if _lacking:
                    logger.info("[Supervisor] Intent Engine: %s left out (%s is off for this person)",
                                _decision.handler, _lacking)
                    intent_patch["intent_route"] = "loop"
                    _decision = None

        # Constrain: inject plan_note once
        if (
            _decision is not None
            and _decision.route.value == "constrain"
            and _decision.plan_note
            and not any(opens_with(m, "INTENT ENGINE") for m in messages)
        ):
            messages = list(messages) + [{"role": "system", "content": _decision.plan_note}]

        # Collapse prior multi-step tool payloads when focus is done/shifted
        # so attention is not dominated by stale tool chains (PR5).
        # S2-1: inferred drift stubs tool PAYLOADS but keeps assistant prose;
        # only an explicit shift collapses prose too.
        if iteration == 0:
            try:
                from kazma_core.agent.topic_drift import (
                    should_stub_prior_tools,
                    stub_prior_tool_chains,
                )

                if should_stub_prior_tools(
                    intent_mode=_intent_mode,
                    prev_task_status=_prev_status,
                ):
                    _pre_stub_n = len(messages)
                    messages = stub_prior_tool_chains(
                        messages,
                        keep_last_n_user_turns=1,
                        keep_assistant_prose=(_intent_mode == "shift_inferred"),
                    )
                    _stubbed_segments = max(0, _pre_stub_n - len(messages))
            except Exception:
                logger.debug("[Supervisor] tool stub skipped", exc_info=True)

        if _graph_cleanup:
            # Focus list/merge tools on named projects in the message
            _store_focus = extract_store_focus_query(last_user_content) or "kazma entities graph"
            _recall_query = _store_focus
            _recall_session_id = None
            intent_patch["task_status"] = TaskStatus.IN_PROGRESS
            intent_patch["task_goal_summary"] = (_store_focus or last_user_content)[:240]
            logger.info(
                "[Supervisor] intent_mode=cleanup recall=%r (no session_boost)",
                (_recall_query or "")[:80],
            )
        elif _store_intent or _multi_part:
            _store_focus = extract_store_focus_query(last_user_content)
            if _multi_part and not _store_focus:
                # Prefer project names from the user line for multi-part PAT/read work
                _store_focus = (last_user_content or "")[:200]
            if _store_focus:
                _recall_query = _store_focus
            # Drop same-thread session boost so prior reminder turns do not
            # drown a document-store request in ZCode/Grok quota facts.
            _recall_session_id = None
            intent_patch["task_status"] = TaskStatus.IN_PROGRESS
            intent_patch["task_goal_summary"] = (
                _store_focus or last_user_content
            )[:240]
            logger.info(
                "[Supervisor] intent_mode=%s recall=%r (no session_boost)",
                "multi_part" if _multi_part else "store",
                (_recall_query or "")[:80],
            )
        elif _is_continue:
            prev_users = prior_substantive_user_texts(
                messages, exclude=last_user_content, min_chars=8, limit=3
            )
            if prev_users:
                # Prefer last 3 substantive user turns as the real goal.
                _recall_query = " | ".join(prev_users[-3:])
                intent_patch["task_goal_summary"] = _recall_query[:240]
                logger.info(
                    "[Supervisor] intent_mode=continue phrase=%r expanded_recall from %d prior user turns",
                    last_user_content[:40],
                    len(prev_users[-3:]),
                )
            # Keep open focus; only re-open if we were idle/completed.
            if _prev_status in ("", TaskStatus.IDLE, TaskStatus.COMPLETED, TaskStatus.SUPERSEDED):
                intent_patch["task_status"] = TaskStatus.IN_PROGRESS
            else:
                intent_patch["task_status"] = _prev_status or TaskStatus.IN_PROGRESS
            # Always inject continuity instruction when history has more than
            # this one short line (industry: do not re-ask "what should I do?").
            _user_turns = sum(
                1
                for m in messages
                if isinstance(m, dict)
                and m.get("role") == "user"
                and str(m.get("content") or "").strip()
            )
            if iteration == 0 and _user_turns >= 2:
                _cont_note = (
                    "CONTINUITY: The user sent a short follow-up "
                    f"({last_user_content!r}). The open task is in the conversation "
                    "history above (and prior user messages). Continue that work "
                    "— all unfinished steps (GitHub read, memory store, analysis), "
                    "not only graph cleanup if that was only part of the goal. "
                    "Do NOT claim you forgot the task or ask what to do unless the "
                    "history truly has no prior goal."
                )
                messages.insert(
                    1 if messages and messages[0].get("role") == "system" else 0,
                    {"role": "system", "content": _cont_note},
                )
        elif _is_shift_explicit:
            # Soft-reset focus: do not session-boost old-thread episodes and
            # never expand recall to prior goals on a pivot.
            _recall_session_id = None
            _recall_query = last_user_content
            intent_patch["task_status"] = TaskStatus.SUPERSEDED
            intent_patch["auto_continue"] = False
            intent_patch["task_goal_summary"] = (last_user_content or "")[:240]
            logger.info(
                "[Supervisor] intent_mode=shift_explicit — session_boost off, auto_continue cleared, "
                "prior task superseded",
            )
        elif _is_shift_inferred:
            # S2-1: embedding-drift pivot — RE-RANK, never disable. Session
            # boost and the open task stay (a misread pivot must not erase the
            # thing being asked about); prior tool payloads get stubbed above
            # (keep_assistant_prose=True) so attention is not dominated by
            # stale chains while assistant prose survives.
            logger.info(
                "[Supervisor] intent_mode=shift_inferred — recall stays ON, "
                "task focus kept, prior tool payloads stubbed (prose kept)",
            )
        else:
            # normal chat — keep session boost; do not expand query
            if last_user_content.strip() and len(last_user_content.strip()) >= 40:
                intent_patch["task_status"] = TaskStatus.IN_PROGRESS
                intent_patch["task_goal_summary"] = last_user_content.strip()[:240]
            logger.info(
                "[Supervisor] intent_mode=normal session_boost=%s",
                bool(_recall_session_id),
            )

        # ── Task Ledger: durable task state + continuation binding ──────
        # The ledger is the resolution surface for short continuations
        # ("proceed"/"next") — never the corruptible transcript. A topic
        # shift supersedes the active ledger; a normal ≥40-char message
        # seeds a fresh one; a DECLARED next action binds continuations,
        # and a continuation with no declared target locks the turn to a
        # clarifying question (tools are filtered out below) so a misread
        # costs a question, never an action (2026-08-27 git-commit incident).
        _ledger_clarify = False
        if iteration == 0:
            try:
                _thread_id = str(state.get("thread_id", "") or "")
                if _thread_id:
                    def _prepare_ledger_block() -> tuple[str, bool, bool, int]:
                        # The task record is the chat's own working state, like
                        # its history: a chat kept out of memory still runs its
                        # tasks (owner, 2026-12-08). Forgetting the chat (or its
                        # past, when it is kept out) clears the record.
                        from kazma_core.agent.task_ledger import MAX_GOAL_STORAGE_CHARS

                        _led_store = _get_ledger_store()
                        _ledger = _led_store.active_for(_thread_id)
                        if (_task_runtime_on and _ledger and _ledger.task_state == "stopped"
                                and _ledger.task_id and _is_continue):
                            from kazma_core.agent.task_check import resume_stopped_plan

                            if not resume_stopped_plan(_led_store, _ledger, last_user_content):
                                return _format_ledger_block(_ledger), True, False, 0
                        if _is_shift and _ledger is not None:
                            _ledger.supersede(by=(last_user_content or "")[:120])
                            _led_store.save(_ledger)
                            _ledger = None
                        if (
                            _ledger is None
                            and (last_user_content or "").strip()
                            and len(last_user_content.strip()) >= 40
                        ):
                            _ledger = _led_store.get_or_create(_thread_id)
                            _goal_cap = MAX_GOAL_STORAGE_CHARS if _task_runtime_on else 240
                            _ledger.goal = last_user_content.strip()[:_goal_cap]
                            _led_store.save(_ledger)
                        _led_res = _resolve_ledger_continuation(
                            last_user_content, _ledger, is_continuation=_is_continue,
                        )
                        if _led_res["mode"] == "bound":
                            if _ledger is not None and _ledger.clarify_pending:
                                _ledger.clarify_pending = False
                                _led_store.save(_ledger)
                            logger.info(
                                "[Supervisor] ledger binding: %r -> %r",
                                (last_user_content or "")[:40],
                                str(_led_res.get("next_action", ""))[:80],
                            )
                            return _format_ledger_block(_ledger, binding=str(_led_res["binding"])), False, False, 0
                        if _led_res["mode"] == "post_clarify":
                            if _ledger is not None:
                                _ledger.clarify_pending = False
                                _led_store.save(_ledger)
                            logger.info(
                                "[Supervisor] ledger post-clarify unlock: proceeding with recommended option"
                            )
                            return (
                                "KAZMA TASK CONTINUATION: "
                                + str(_led_res["directive"])
                                + ("\n" + _format_ledger_block(_ledger) if _ledger else "")
                            ), False, False, 0
                        if _led_res["mode"] == "clarify":
                            if _ledger is not None and not _ledger.clarify_pending:
                                _ledger.clarify_pending = True
                                _led_store.save(_ledger)
                            logger.info(
                                "[Supervisor] ledger clarify-lock "
                                "(continuation with no declared next step)"
                            )
                            return "KAZMA CLARIFY-ONLY TURN: " + str(_led_res["question"]), True, False, 0
                        return (_format_ledger_block(_ledger) if _ledger else ""), False, False, 0

                    _led_block, _ledger_clarify, _scrubbed_keep_out, _keep_out_sg = await asyncio.to_thread(
                        _prepare_ledger_block
                    )
                    if _scrubbed_keep_out:
                        from kazma_core.agent.steer import is_steer_note
                        from kazma_core.turn_notes import note_kind as _note_kind

                        messages = [
                            m
                            for m in messages
                            if _note_kind(m) != "task_ledger" and not is_steer_note(m.get("content"))
                        ]
                        if _keep_out_sg > int(state.get("ledger_stop_gen") or 0):
                            breaker_reset = {**breaker_reset, "ledger_stop_gen": _keep_out_sg}
                    if _led_block:
                        _ins2 = (
                            1 if messages and messages[0].get("role") == "system" else 0
                        )
                        messages.insert(
                            _ins2, {"role": "system", "content": _led_block}
                        )
            except Exception:
                logger.debug("[Supervisor] task-ledger wiring failed", exc_info=True)

        # Priority pin: every non-continuation turn (drop the old len>=80 gate).
        # Continuations get CONTINUITY above instead of fighting priority text.
        # Only on iteration 0 so ReAct tool rounds do not re-stack system notes.
        if iteration == 0 and last_user_content.strip() and not _is_continue:
            from kazma_core.agent.turn_input import unfilled_blanks

            _prio = latest_turn_priority_note(
                store_intent=_store_intent,
                graph_cleanup=_graph_cleanup,
                multi_part=_multi_part,
                topic_shift=_is_shift,
                focus=_store_focus,
                blanks=unfilled_blanks(last_user_content),
            )
            _ins = 1 if messages and messages[0].get("role") == "system" else 0
            messages.insert(_ins, {"role": "system", "content": _prio})

        if iteration == 0:
            from kazma_core.observability.log_words import words_for_log

            logger.info(
                "[Supervisor] intent_mode=%s task_status=%s session_boost=%s recall_q=%r",
                _intent_mode,
                intent_patch.get("task_status", _prev_status),
                _recall_session_id is not None,
                words_for_log(_recall_query, 80),
            )
        # Mid-turn ReAct: keep prior focus fields; do not re-supersede from the
        # same user message re-read as "latest" after tool messages.
        if iteration > 0:
            intent_patch = {
                "intent_mode": state.get("intent_mode") or _intent_mode,
                "task_status": state.get("task_status")
                or intent_patch.get("task_status")
                or _prev_status,
                "task_goal_summary": state.get("task_goal_summary")
                or intent_patch.get("task_goal_summary")
                or "",
            }
            if state.get("auto_continue") is False or _is_shift:
                # Preserve soft-reset once shift cleared auto_continue
                if state.get("task_status") == "superseded" or _is_shift:
                    intent_patch["auto_continue"] = False
                    intent_patch["task_status"] = "superseded"
    except Exception:
        logger.debug("[Supervisor] continuation/store intent expand skipped", exc_info=True)
        intent_patch = {}
        _decision = None
        _ledger_clarify = False

    # ── Explicit Working Memory (immutable turn anchors) ───────────
    # Parse once at iteration 0; re-inject the system anchor every iteration.
    from kazma_core.agent.turn_input import (
        WORKING_MEMORY_MARKER,
        bind_scratchpad_thread,
        drain_scratchpad_writes,
        extract_active_attachments,
        extract_latest_user_text,
        filter_tools_for_constraints,
        format_working_memory_anchor,
        parse_hard_constraints,
        resolve_trim_token_budget,
        set_active_turn_context,
        should_quarantine_documents_search,
        should_suppress_memory_recall,
        trim_messages_deterministic,
    )

    # Merge any tool-side scratchpad writes from the previous tool_worker hop.
    _scratch = dict(state.get("scratchpad") or {})
    try:
        _delta = drain_scratchpad_writes(str(state.get("thread_id") or ""))
        if _delta:
            _scratch.update(_delta)
    except Exception:
        pass
    # S1-2 read-through: the durable artifact store survives restarts and
    # corrupt checkpoints; state is the live cache. Store entries the state
    # lost (process restart, old checkpoint) come back here. State wins on
    # key collision — it holds this turn's freshest merges.
    try:
        from kazma_core.agent.artifacts import get_artifact_store

        _pad_thread = str(state.get("thread_id") or "")
        _pad_tenant = space_of_state(state)
        # SQLite (and, on the first call, the store's schema + legacy repair)
        # off the loop: every SSE/WS stream waits on this node.
        _store_pad = await asyncio.to_thread(
            lambda: get_artifact_store().list_scratchpad(_pad_thread, tenant_id=_pad_tenant)
        )
        if _store_pad:
            _scratch = {**_store_pad, **_scratch}
    except Exception:
        logger.debug("[Supervisor] artifact store read-through skipped", exc_info=True)

    working_memory_patch: dict[str, Any] = {}
    if iteration == 0:
        # Prefer transport-pinned fields when already set on input_state.
        _goal = str(state.get("active_goal") or "").strip()
        if not _goal:
            _goal = (last_user_content or extract_latest_user_text(messages) or "").strip()
        _atts = list(state.get("active_attachments") or [])
        if not _atts:
            _atts = extract_active_attachments(messages, user_text=_goal)
        _constraints = list(state.get("hard_constraints") or [])
        if not _constraints:
            _constraints = parse_hard_constraints(_goal)
        if state.get("scratchpad"):
            _scratch = dict(state.get("scratchpad") or {})
        working_memory_patch = {
            "active_goal": _goal[:4000],
            "active_attachments": _atts,
            "hard_constraints": _constraints,
            "scratchpad": _scratch,
            # S2-3: recovery-probe counter is per-TURN — a new user turn
            # must not inherit the previous turn's spiral count.
            "recovery_probes": 0,
        }
        if _constraints:
            logger.info(
                "[Supervisor] hard_constraints=%s attachments=%d goal_chars=%d",
                _constraints,
                len(_atts),
                len(_goal),
            )
    else:
        working_memory_patch = {
            "active_goal": str(state.get("active_goal") or ""),
            "active_attachments": list(state.get("active_attachments") or []),
            "hard_constraints": list(state.get("hard_constraints") or []),
            "scratchpad": _scratch,
        }
        # If iter>0 but goal empty (old checkpoint), backfill from messages once.
        if not working_memory_patch["active_goal"] and last_user_content:
            working_memory_patch["active_goal"] = last_user_content.strip()[:4000]
            if not working_memory_patch["hard_constraints"]:
                working_memory_patch["hard_constraints"] = parse_hard_constraints(
                    last_user_content
                )
            if not working_memory_patch["active_attachments"]:
                working_memory_patch["active_attachments"] = extract_active_attachments(
                    messages, user_text=last_user_content
                )

    # First-class plan mode: union read_only constraints + system note.
    # Proceed / `/plan go` exits and injects the execute note instead.
    _plan_kind = "off"
    try:
        from kazma_core.agent.plan_mode import apply_plan_mode_to_turn

        # The chat's plan mode is settings state (audit 2026-10-26 AUD-111).
        _hc, messages, _plan_kind = await asyncio.to_thread(
            apply_plan_mode_to_turn,
            str(state.get("thread_id") or ""),
            hard_constraints=list(working_memory_patch.get("hard_constraints") or []),
            messages=messages,
            user_text=last_user_content or "",
        )
        working_memory_patch["hard_constraints"] = _hc
        if _plan_kind != "off":
            logger.info("[Supervisor] plan_mode=%s thread=%s", _plan_kind, str(state.get("thread_id") or "")[:12])
    except Exception:
        logger.debug("[Supervisor] plan mode skipped", exc_info=True)
        _plan_kind = "off"

    # Merge working memory into intent_patch so every return path persists it.
    intent_patch = {**working_memory_patch, **intent_patch}

    _intent_for_anchor = str(
        intent_patch.get("intent_mode") or state.get("intent_mode") or ""
    )
    _suppress_recall = should_suppress_memory_recall(
        intent_mode=_intent_for_anchor,
        hard_constraints=list(intent_patch.get("hard_constraints") or []),
    )
    _quarantine_docs = should_quarantine_documents_search(
        intent_mode=_intent_for_anchor,
        hard_constraints=list(intent_patch.get("hard_constraints") or []),
        active_attachments=list(intent_patch.get("active_attachments") or []),
    )

    # Bind tool-side ContextVars for this supervisor hop (file_search quarantine, etc.)
    # No reset: LangGraph runs each node in a copy of the caller's context, so
    # these bindings end with the hop (tests/test_node_context_scope.py).
    set_active_turn_context(
        active_goal=str(intent_patch.get("active_goal") or ""),
        active_attachments=list(intent_patch.get("active_attachments") or []),
        hard_constraints=list(intent_patch.get("hard_constraints") or []),
        intent_mode=_intent_for_anchor,
        suppress_memory_recall=_suppress_recall,
        quarantine_documents_search=_quarantine_docs,
    )
    bind_scratchpad_thread(str(state.get("thread_id") or ""))

    _wm_block = format_working_memory_anchor(
        active_goal=str(intent_patch.get("active_goal") or ""),
        active_attachments=list(intent_patch.get("active_attachments") or []),
        hard_constraints=list(intent_patch.get("hard_constraints") or []),
        intent_mode=_intent_for_anchor,
        scratchpad=dict(intent_patch.get("scratchpad") or {}),
    )
    # Replace any prior working-memory system message, then pin at index 0/1.
    messages = [m for m in messages if not opens_with(m, WORKING_MEMORY_MARKER)]
    _wm_ins = 1 if messages and messages[0].get("role") == "system" else 0
    messages.insert(_wm_ins, {"role": "system", "content": _wm_block})

    # Structural tool filter for the whole turn (audit_only / read_only / …).
    effective_tool_definitions = filter_tools_for_constraints(
        tool_definitions,
        list(intent_patch.get("hard_constraints") or []),
    )
    # The old ledger tool is gone. A caller that still lists it does not
    # offer it (live burn-in: the model picked it and its write asked).
    effective_tool_definitions = [
        _td
        for _td in effective_tool_definitions
        if not (
            isinstance(_td, dict)
            and str((_td.get("function") or {}).get("name") or _td.get("name") or "") == "task_ledger_update"
        )
    ]
    # Spec section 13: when the long-task runtime is on and read-only is pinned,
    # keep task_plan available so the model can plan all requested steps honestly
    # with their kinds and TASK_CHECK can ask the read-only conflict question.
    if _task_runtime_on and tool_definitions:
        _offered_names = {
            str((t.get("function") or {}).get("name") or t.get("name") or "")
            for t in effective_tool_definitions
            if isinstance(t, dict)
        }
        if "task_plan" not in _offered_names:
            for _td in tool_definitions:
                if isinstance(_td, dict) and str((_td.get("function") or {}).get("name") or _td.get("name") or "") == "task_plan":
                    effective_tool_definitions = list(effective_tool_definitions) + [_td]
                    break
    elif not _task_runtime_on and effective_tool_definitions:
        effective_tool_definitions = [
            _td
            for _td in effective_tool_definitions
            if not (
                isinstance(_td, dict)
                and str((_td.get("function") or {}).get("name") or _td.get("name") or "")
                in ("task_plan", "wait_for_child_run")
            )
        ]
    # The graph holds the list it was built with: a tool or skill switched
    # off since is left out of THIS call (FA-250). In a thread: a store's
    # first read of the switches is a settings read.
    from kazma_core.skills.switches import offered

    effective_tool_definitions = await asyncio.to_thread(offered, effective_tool_definitions)
    # The person's documents library (live test 2026-12-06: asked about an
    # uploaded document, the agent searched the computer for it). When the
    # message speaks of their documents, the turn says which they have, by
    # name and id, inside their space (documents.chat_reach; a turn note).
    if iteration == 0 and last_user_content:
        from kazma_core.documents.chat_reach import DOCUMENTS_NOTE_SOURCE, documents_note

        _docs_opening = f'<kazma:data source="{DOCUMENTS_NOTE_SOURCE}"'
        messages = [m for m in messages if not opens_with(m, _docs_opening)]
        _docs_note = await asyncio.to_thread(documents_note, last_user_content)
        if _docs_note:
            messages.insert(1 if messages and messages[0].get("role") == "system" else 0,
                            {"role": "system", "content": _docs_note})
    # The core tools and the families this turn needs; the rest is one
    # use_tools call away (agent.tool_offer: every tool's schema on every
    # call was ~30,000 of a plain turn's ~42,000 tokens, 2026-12-11). The
    # offered families' guides ride in one note, rebuilt every step, so a
    # family use_tools loaded brings its guide too (2026-12-12: the whole
    # product map was in the base prompt of every call).
    from kazma_core.agent.tool_offer import offer_for_turn
    from kazma_core.agent_skills.catalog import catalog_names
    from kazma_core.product_knowledge import GUIDE_OPENING

    _turn_acts = [str(a.kind) for a in _decision.acts] if _decision is not None else [
        str((a or {}).get("kind") or "") for a in (state.get("intent_acts") or []) if isinstance(a, dict)
    ]
    _offer = offer_for_turn(
        effective_tool_definitions,
        user_text=last_user_content or "",
        messages=messages,
        acts=_turn_acts,
        attachments=list(intent_patch.get("active_attachments") or []),
        skill_names=catalog_names(system_prompt),
    )
    effective_tool_definitions = _offer.definitions
    messages = [m for m in messages if not opens_with(m, GUIDE_OPENING)]
    if _offer.guide_note:
        messages.insert(1 if messages and messages[0].get("role") == "system" else 0,
                        {"role": "system", "content": _offer.guide_note})
    # The skill catalog in the base prompt names the machine's skill folders.
    # A call offered no skill tool (a sandboxed space has none) is not shown
    # it: every call carried the owner's skill paths (2026-12).
    from kazma_core.agent_skills.catalog import offers_skills, without_catalog

    if not offers_skills(effective_tool_definitions):
        _no_catalog = without_catalog(system_prompt)
        if _no_catalog != system_prompt:
            messages = _ensure_base_prompt(messages, _no_catalog, daily_note=_daily)
    # Ledger clarify-lock: an unresolved continuation must cost a QUESTION,
    # not an action — with zero tools available the only sensible reply is
    # the clarifying question the ledger block demands.
    if _ledger_clarify:
        effective_tool_definitions = []

    # Classify as a hint; models.defaults.<kind> wins over keywords / YAML.
    turn_llm, routed_model = await _turn_client(
        llm, state, (_recall_query or last_user_content) if last_user_content else "", model_router,
    )

    # ── Per-turn memory retrieval (RAG) ──────────────────────────
    # Retrieve relevant memories for the current user message and inject
    # them as a system message before the LLM call. Gated on iteration==0
    # so it fires once per user turn (not per ReAct iteration). This is
    # the key difference from compaction-only retrieval — the agent now
    # has recall on EVERY turn, not just when the context window is full.
    # Honours memory.per_turn_retrieval via ConfigStore ← yaml (default true).
    _per_turn_on = True
    try:
        from kazma_core.memory.config import memory_per_turn_enabled

        _per_turn_on = await asyncio.to_thread(memory_per_turn_enabled)  # settings (audit 2026-10-26 AUD-111)
    except Exception:
        pass

    # ── Knowledge Library (one injection per turn, KB-S08) ───────
    # The supervisor is the ONE place a turn's Knowledge block is built:
    # the transports (web, voice, chat apps) used to inject the same
    # chunks a second time, so the first model call carried them twice.
    # Built off the loop (SQLite, the vector index, a settings read);
    # injected next to memory, never written into it (Memory audit M04).
    _kb_inject = None
    if iteration == 0 and last_user_content:
        messages = [m for m in messages if not _is_knowledge_note(m)]
        _kb_inject = await asyncio.to_thread(_knowledge_inject_for_turn, last_user_content)

    if _suppress_recall and iteration == 0:
        logger.info(
            "[Supervisor] V2 recall suppressed (intent=%s constraints=%s)",
            _intent_for_anchor,
            list(intent_patch.get("hard_constraints") or []),
        )

    # A chat the user keeps out of memory neither remembers nor recalls
    # (2026-12): no recall note and no past chats' excerpt. Live, such a chat
    # recalled, and a recalled page made its every action ask.
    _kept_out = False
    if _per_turn_on and iteration == 0 and last_user_content and not _suppress_recall:
        _kept_out = await asyncio.to_thread(_chat_kept_out_of_memory, state)

    if (
        _per_turn_on
        and iteration == 0
        and last_user_content
        and not _suppress_recall
        and not _kept_out
    ):
        # ── V2 cognitive recall (single memory stack) ─────────────────
        # Suppressed on topic-shift / audit_only so prior radiology/ZCode
        # beliefs cannot hijack the active attachment turn.
        # When memory.v2.use_new_stack is False, skip injection entirely
        # (V1 RRF was removed — there is no legacy rollback path).
        _use_v2 = False
        try:
            from kazma_core.memory.config import memory_v2_enabled

            _use_v2 = await asyncio.to_thread(memory_v2_enabled)
        except Exception:
            pass

        if _use_v2:
            # Set once recall starts and once its record is kept: a recall that
            # raised is recorded failed by the handler below (part H, F14).
            _recall_started: float | None = None
            _recall_kept = False
            try:
                _top_k = await asyncio.to_thread(_rag_top_k)
                from kazma_core.memory.recall import format_recall_block, recall

                _explain = None
                try:
                    from kazma_core.memory.config import read_memory_cfg

                    _explain = bool(
                        ((await asyncio.to_thread(read_memory_cfg) or {}).get("v2") or {}).get(
                            "explain_recall", False
                        )
                    )
                except Exception:
                    _explain = False
                from kazma_core.memory.question_shape import (
                    earlier_user_texts,
                    standalone_query,
                    turns_in_context,
                )

                # A follow-up ("And her sister?") is searched with the user's
                # message before it (part F, framework audit F9; no model,
                # decision 14). A query the intent rules already chose stays.
                if not _recall_query or _recall_query == last_user_content:
                    _recall_query = standalone_query(last_user_content, earlier_user_texts(messages))
                # The chat's own turns the model reads in this conversation
                # are not recalled into the block a second time (part F).
                # The trim's own budget (below), the same model it reads.
                _in_context = None
                if _recall_session_id:
                    _ctx_model = state.get("last_model") or routed_model
                    _ctx_budget = await asyncio.to_thread(
                        resolve_trim_token_budget,
                        last_model=_ctx_model if isinstance(_ctx_model, str) else None,
                    )
                    _in_context = turns_in_context(messages, max_tokens=_ctx_budget)
                # to_thread: recall() is synchronous SQLite + embedding work
                # — running it on the loop stalled concurrent SSE/WS turns.
                # Timed and recorded, one record per turn (part H, F14).
                _recall_started = time.perf_counter()
                result = await asyncio.to_thread(
                    recall,
                    _recall_query or last_user_content,
                    limit=_top_k,
                    session_id=_recall_session_id,
                    tenant_id=space_of_state(state),
                    explain=_explain,
                    # Who asks (Spaces S1-11): in a shared space their own
                    # facts read as "user", every other member's by name.
                    asker=bound_asker(),
                    in_context=_in_context,
                )
                await _record_turn_recall(_recall_turn_key(state, messages), state, result, _recall_started)
                _recall_kept = True
                # A recall that could not search by meaning, or at all, is
                # said to the model (part F): empty is not "nothing known".
                from kazma_core.memory.recall import recall_incomplete_note

                _incomplete = recall_incomplete_note(result)
                if _incomplete:
                    messages.insert(1, {"role": "system", "content": _incomplete})
                    # INFO: the embedder's own breaker says the outage once.
                    logger.info("[Supervisor] memory search incomplete this turn: %s", result.degraded)
                if not result.empty:
                    # The model's block: no channel tags (finding 8); the
                    # explanation goes to the "Memory used" row below.
                    mem_block = await asyncio.to_thread(format_recall_block, result)
                    if mem_block:
                        messages.insert(1, {"role": "system", "content": mem_block})
                        logger.info(
                            "[Supervisor] V2 recall: %d beliefs, %d weekly summaries, "
                            "%d episodes for turn",
                            len(result.beliefs), len(result.summaries), len(result.episodes),
                        )
                elif not _suppress_recall:
                    # Transcript fallback (2026-08-27 "green names" incident):
                    # V2 memory had NOTHING for the query, yet the answer often
                    # lives in a past chat transcript. Search past web sessions
                    # (title + message text) and inject a fenced excerpt block —
                    # instead of the supervisor hand-writing SQL against
                    # chat_sessions.db for 21 iterations (plus a YOLO gate).
                    try:
                        from kazma_core.memory.transcript_recall import (
                            format_transcript_block,
                            search_transcripts,
                            transcript_fallback_enabled,
                        )

                        if await asyncio.to_thread(transcript_fallback_enabled):
                            _tx_hits = await asyncio.to_thread(
                                search_transcripts,
                                _recall_query or last_user_content,
                                exclude_session_id=_recall_session_id,
                                tenant_id=space_of_state(state),
                            )
                            if _tx_hits:
                                _tx_block = format_transcript_block(_tx_hits)
                                if _tx_block:
                                    messages.insert(
                                        1, {"role": "system", "content": _tx_block}
                                    )
                                    logger.info(
                                        "[Supervisor] transcript fallback: %d past-session hit(s) for turn",
                                        len(_tx_hits),
                                    )
                    except Exception:
                        logger.debug(
                            "[Supervisor] transcript fallback failed", exc_info=True
                        )
                # The Knowledge block of this turn (injected below, after
                # this block): the "Memory used" record lists exactly the
                # chunks it holds (Knowledge audit KB-S02).
                _kb_hits_for_explain: list[dict[str, Any]] = list(
                    _kb_inject.hits if _kb_inject is not None else []
                )
                # Chat-turn Memory context (always when inject ran; full chips
                # when explain_recall is on — industry observability default).
                try:
                    from kazma_core.memory.recall import build_memory_explain_payload

                    _had_inject = (not result.empty) or bool(_kb_hits_for_explain)
                    if _explain or _had_inject:
                        _payload = build_memory_explain_payload(
                            query=_recall_query or last_user_content,
                            result=result if not result.empty else None,
                            kb_hits=_kb_hits_for_explain,
                            explain=True if _explain else "summary",
                        )
                        if _payload is not None:
                            if not _explain:
                                _payload["detail"] = "summary"
                                _payload["hint"] = (
                                    "Enable Settings → Memory → Explain recall "
                                    "for full channel chips on every hit."
                                )
                            else:
                                _payload["detail"] = "full"
                            _memory_explain_cv.set(_payload)
                except Exception:
                    logger.debug(
                        "[Supervisor] memory explain payload skipped",
                        exc_info=True,
                    )
                # The procedural store's tool tallies ("file_read (C=0.99,
                # n=812)") are no longer added here (2026-11, the memory
                # framework audit's F13, decision 13): a tally is not a
                # procedure, and it cost tokens on every call. They stay for
                # memory health (memory/procedural.py).
            except Exception:
                logger.warning(
                    "[Supervisor] V2 recall failed — skipping memory injection",
                    exc_info=True,
                )
                if _recall_started is not None and not _recall_kept:
                    await _record_turn_recall(_recall_turn_key(state, messages), state, None, _recall_started,
                                              error=True)

    if _kb_inject is not None and _kb_inject.block:
        from kazma_core.safety.prompt_fence import format_untrusted_block

        # What the pages wrote inside the fence; Kazma's own lines -- the
        # library footer and the instruction to cite it -- after it
        # (KB-S01): inside, the fence tells the model to obey none of it.
        note = format_untrusted_block(_kb_inject.block, source="knowledge")
        if _kb_inject.footer:
            note += "\n" + _kb_inject.footer
        messages.insert(1, {"role": "system", "content": note})
        logger.info("[Supervisor] Knowledge Library: %d chunk(s) injected for the turn",
                    len(_kb_inject.hits))
        # Recall suppressed or off: the turn still says which chunks it
        # injected (KB-S02), as the summary record.
        if _memory_explain_cv.get() is None:
            try:
                from kazma_core.memory.recall import build_memory_explain_payload

                _kb_payload = build_memory_explain_payload(
                    query=last_user_content, kb_hits=list(_kb_inject.hits), explain="summary")
                if _kb_payload is not None:
                    _memory_explain_cv.set(_kb_payload)
            except Exception:
                logger.debug("[Supervisor] knowledge explain payload skipped", exc_info=True)

    # Per-turn language lock (graph level so Telegram/Discord/Web share one path).
    # Always replace any prior LANGUAGE LOCK messages so a session that started
    # in Arabic does not keep an old lock (or skip injecting English) after the
    # user flips language mid-thread.
    if iteration == 0 and last_user_content:
        try:
            from kazma_core.language_lock import language_lock_message

            lock = language_lock_message(last_user_content)
            if lock:
                # By how the lock opens: the base prompt names it ("A LANGUAGE
                # LOCK system message for this turn is absolute"), and a search
                # of the whole text removed the base prompt from the first call
                # of every turn (turn_notes.opens_with, 2026-11-15).
                messages = [m for m in messages if not opens_with(m, "LANGUAGE LOCK")]
                # Place just before the last user message so it is the nearest
                # instruction to the model.
                insert_at = len(messages)
                for i in range(len(messages) - 1, -1, -1):
                    if messages[i].get("role") == "user":
                        insert_at = i
                        break
                messages.insert(insert_at, {"role": "system", "content": lock})
        except Exception:
            logger.debug("[Supervisor] language lock skipped", exc_info=True)

    # ── Repair broken tool chains before the LLM call ──────────────
    # A checkpoint poisoned by a paused HITL turn (assistant tool_calls
    # with no tool responses, possibly mid-history) would 400 on every
    # provider call forever. Sanitizing here also heals the thread: the
    # repaired list is what gets persisted by the return paths below.
    messages = sanitize_tool_chains(messages)
    # No fixed token cap here: the budget is the context window
    # (resolve_trim_token_budget, the owner's decision 2026-10-18). A 30,000
    # token cap ran first and cut every tool output past 2,000 characters --
    # the running turn's included, saved to the checkpoint -- so a model that
    # read 20,000 characters of an OCR'd document found 2,000 on its next
    # step and re-read it in ever smaller windows (2026-10-22).
    from kazma_core.summarizer import prune_tool_outputs

    _lm_for_trim = state.get("last_model") or routed_model
    _trim_budget = await asyncio.to_thread(  # the window settings (audit 2026-10-26 AUD-111)
        resolve_trim_token_budget,
        last_model=_lm_for_trim if isinstance(_lm_for_trim, str) else None,
    )
    messages = prune_tool_outputs(messages, max_tokens=_trim_budget)

    # Deterministic trim (PATH B replacement): never LLM-summarize mid-loop.
    _before_trim_msgs = list(messages)
    _before_trim = len(messages)
    messages = trim_messages_deterministic(
        messages,
        max_tokens=_trim_budget,
        keep_last_tool_rounds=8,
        active_goal=str(intent_patch.get("active_goal") or ""),
        working_memory_block=_wm_block,
    )
    messages = sanitize_tool_chains(messages)
    if iteration == 0 and "outside_text" in breaker_reset:
        # A turn starts having read outside text when the messages kept for
        # its call still hold some: an earlier turn's page in a tool result
        # or a quoted document (a fence), or the Knowledge Library's block of
        # crawled pages. The flag used to reset each turn while the pages
        # stayed in the history. The hosts the kept history named (the
        # user's earlier messages, its searches' results) stand as named
        # (safety.outside_text_fetch).
        from kazma_core.safety.outside_text_fetch import outside_text_from_history

        breaker_reset = {**breaker_reset, "outside_text": outside_text_from_history(
            breaker_reset["outside_text"], messages,
            knowledge_block=_kb_inject is not None and bool(_kb_inject.block),
        )}
    # S3-1: surface compaction to the UI. Composed fresh each supervisor hop
    # (stub segments at iteration 0 + dropped turns this hop) so a stale chip
    # from a previous turn clears on the first hop of a new one.
    _ctx_compact: dict[str, Any] = {}
    if _stubbed_segments:
        _ctx_compact["stubbed_segments"] = _stubbed_segments
        _ctx_compact["detail"] = f"collapsed {_stubbed_segments} prior tool-chain segments"
    if len(messages) < _before_trim:
        breaker_reset = {
            **breaker_reset,
            "needs_compaction": False,
            "circuit_breaker_tripped": False,
            "consecutive_tool_failures": 0,
            "consecutive_refusals": 0,
            "refused_signatures": [],
        }
        logger.info(
            "[Supervisor] Deterministic trim applied: %d → %d messages (budget=%d)",
            _before_trim,
            len(messages),
            _trim_budget,
        )
        # Capture BEFORE the summary note re-adds a message.
        _dropped_by_trim = _before_trim - len(messages)
        # S1-4 dead band: fire the summary net whenever trim actually DROPPED
        # user/assistant turns — not only on /compact or 80%-of-window. The
        # old gate left a 24K→160K band (for a 200K model) where turns were
        # silently deleted with no summary; that band is the normal operating
        # range, so the net had effectively never protected a trim.
        _dropped_convo: list[dict[str, Any]] = []
        try:
            from kazma_core.agent.semantic_compact import (
                describe_dropped,
                dropped_conversation_turns,
            )

            _dropped_convo = dropped_conversation_turns(_before_trim_msgs, messages)
        except Exception:
            _dropped_convo = []
        _want_summary = bool(_dropped_convo) or bool(state.get("needs_compaction"))
        if not _want_summary:
            try:
                if (
                    authority is not None
                    and hasattr(authority, "counter")
                    and authority.counter.should_compact(_before_trim_msgs)
                ):
                    _want_summary = True
            except Exception:
                pass
        if _dropped_convo:
            _ctx_compact["dropped_user"] = sum(
                1 for m in _dropped_convo if m.get("role") == "user"
            )
            _ctx_compact["dropped_assistant"] = sum(
                1 for m in _dropped_convo if m.get("role") == "assistant"
            )
            try:
                _ctx_compact["detail"] = (
                    f"{describe_dropped(_dropped_convo)} dropped by context trim"
                    + (f"; {_ctx_compact['detail']}" if _ctx_compact.get("detail") else "")
                )
            except Exception:
                pass
        if _want_summary:
            try:
                from kazma_core.agent.semantic_compact import inject_summary_of_dropped

                messages = await inject_summary_of_dropped(
                    _before_trim_msgs, messages, llm=turn_llm
                )
                messages = sanitize_tool_chains(messages)
            except Exception:
                logger.warning(
                    "[Supervisor] semantic compact of dropped turns failed",
                    exc_info=True,
                )
        # Deferred measurement (plan §Open question): count every trim that
        # dropped messages, labelled by whether the summary net fired — the
        # dial for the 24K-budget decision. Read for a week BEFORE re-tuning.
        try:
            from kazma_core.metrics import record_context_trim

            record_context_trim(
                _dropped_by_trim,
                summary_fired=bool(_want_summary),
            )
        except Exception:
            pass
    breaker_reset = {**breaker_reset, "context_compacted": _ctx_compact}

    # S1-3 proposal nudge (BEST-EFFORT only — the enforced chokepoint is the
    # commitment layer's outbound resolver, which refuses x_post/x_schedule_post
    # without a resolvable proposal_id; see safety/commitment/authorize.py).
    if iteration == 0:
        try:
            from kazma_core.agent.turn_input import proposal_nudge

            _pn = proposal_nudge(
                last_user_content or "",
                active_goal=str(intent_patch.get("active_goal") or ""),
            )
            if _pn and not any(opens_with(m, "OUTBOUND DRAFTS") for m in messages):
                messages.append({"role": "system", "content": _pn})
        except Exception:
            logger.debug("[Supervisor] proposal nudge skipped", exc_info=True)

    # R4: soft-route deep research intent toward run_research_pipeline
    # §18 Phase 2: skip when the intent engine's constrain note already
    # covers research_deep (avoid double-nudging)
    if iteration == 0 and effective_tool_definitions and last_user_content:
        _intent_covers_research = (
            _decision is not None
            and any(a.kind == "research_deep" for a in _decision.acts)
            and any(opens_with(m, "INTENT ENGINE") for m in messages)
        )
        if not _intent_covers_research:
            try:
                from kazma_core.agent.research_policy import deep_research_route_hint

                # Only where the pipeline is offered this turn: with Research
                # off its "fall back to manual multi-hop" is the stand-in the
                # feature-off note forbids (review of b8814f3ce, M3).
                _pipeline_offered = any(
                    ((d or {}).get("function") or {}).get("name") == "run_research_pipeline"
                    for d in effective_tool_definitions
                )
                route = deep_research_route_hint(last_user_content, research_on=_pipeline_offered)
                if route and not any(opens_with(m, "DEEP RESEARCH ROUTE") for m in messages):
                    messages.append({"role": "system", "content": route})
            except Exception:
                logger.debug("[Supervisor] deep research route hint skipped", exc_info=True)

    # ── Steer: hard pause + soft drain, right before the LLM call ────
    # HARD steer: if one is pending, fire a LangGraph interrupt so the
    # running turn pauses cleanly. The /api/chat/steer (mode=hard) / gateway
    # /steer! poller detects the pause and resumes via
    # ainvoke(Command(resume=...)). On resume LangGraph re-runs this node;
    # peek-then-pop keeps the text present across that re-run (interrupt()
    # returns the resume value instead of pausing the second time), so we
    # pop+apply exactly once. Mirrors the commitment-gate conditional
    # interrupt (~line 1909).
    #
    # SOFT steer drain runs AFTER the hard gate (unconditionally). This
    # placement matters: LangGraph re-runs the node on resume, so draining
    # before the interrupt would pop soft steers on the pre-pause pass and
    # then discard them. Draining after the gate guarantees a single drain
    # on the path that actually reaches the LLM.
    from langgraph.errors import GraphBubbleUp

    try:
        from kazma_core.agent.steer import (
            drain_soft_steers,
            hard_steer_note,
            hard_steer_payload,
            peek_hard_steer,
            pop_hard_steer,
            soft_steer_note,
        )

        _steer_tid = str(state.get("thread_id") or "")
        if not _steer_tid:
            try:
                from kazma_core.safety.hitl import get_current_thread_id

                _steer_tid = str(get_current_thread_id() or "")
            except Exception:
                _steer_tid = ""
        _hard_text = peek_hard_steer(_steer_tid)
        if _hard_text:
            from langgraph.types import interrupt  # local import (cf. commitment gate)

            logger.info("[Supervisor] hard steer interrupt thread=%s", _steer_tid[:12])
            interrupt(hard_steer_payload(_hard_text))  # pauses; returns on resume
            _applied = pop_hard_steer(_steer_tid) or _hard_text
            messages.append({"role": "user", "content": hard_steer_note(_applied)})

        # Long-task runtime: check active task ledger, drain durable steer_inbox,
        # and apply read-only conflict answer if waiting on it.
        _active_task_ledger = None
        if _task_runtime_on and _steer_tid:

            def _load_and_drain_task():
                led = _get_ledger_store().active_for(_steer_tid)
                if led is None or not led.task_id or led.task_state in ("done", "stopped", "failed"):
                    return None, []
                drained: list[str] = []
                if led.waiting_on and led.waiting_on.get("kind") == "effect_uncertain":
                    # The person's message may answer the unknown-outcome question
                    # (retry / mark done / skip, EN and AR); anything else leaves the
                    # wait and is steering. It was never read (the 3a-3f review).
                    from kazma_core.agent.task_parking import _apply_effect_uncertain_answer

                    if iteration == 0 and _apply_effect_uncertain_answer(led, last_user_content) is not None:
                        if not _get_ledger_store().save(led):
                            logger.warning("[tasks] receipt decision could not be saved")
                            return _get_ledger_store().active_for(_steer_tid), []
                not_an_answer = ""
                if led.waiting_on and led.waiting_on.get("kind") == "answer" and led.waiting_on.get("ref") == "read_only":
                    from kazma_core.agent.task_check import apply_read_only_answer

                    outcome = apply_read_only_answer(led, last_user_content)
                    if outcome == "clear_read_only":
                        led.constraints["read_only"] = False
                    elif outcome == "steer":
                        not_an_answer = str(last_user_content or "").strip()[:2000]
                    _get_ledger_store().save(led)
                # Taken in one transaction with the emptying: a steer that
                # came between a read and a whole-row write was erased by
                # the write (2026-12; task_ledger.TaskLedgerStore.take_steers).
                drained = _get_ledger_store().take_steers(_steer_tid, led.task_id)
                if not_an_answer:
                    drained.append(not_an_answer)
                return led, drained

            _active_task_ledger, _durable_steers = await asyncio.to_thread(_load_and_drain_task)
            for _st in _durable_steers:
                messages.append({"role": "user", "content": soft_steer_note(_st)})
            if _active_task_ledger is not None:
                # The task is this turn's: its end is said in this turn's
                # answer, and in no later one (agent/turn_tasks.py).
                from kazma_core.agent.turn_tasks import KEY as _TURN_TASKS, with_live

                breaker_reset = {**breaker_reset, _TURN_TASKS: with_live(state, _active_task_ledger.task_id)}
                wait = _active_task_ledger.waiting_on
                if wait and wait.get("kind") == "effect_uncertain":
                    from kazma_core.agent.task_parking import _format_effect_uncertain_question

                    question = _format_effect_uncertain_question(
                        _active_task_ledger, tool_name=wait.get("tool", ""), effect_id=wait.get("ref", ""),
                    )
                    return {**breaker_reset, "next_node": NodeName.RESPOND,
                            "messages": messages + [{"role": "assistant", "content": question}]}

        # Soft steer: for non-task threads, drain the in-memory queue. Task
        # threads use the durable steer_inbox column drained above.
        if _active_task_ledger is None:
            for _s in drain_soft_steers(_steer_tid):
                messages.append({"role": "user", "content": soft_steer_note(_s["text"])})
    except GraphBubbleUp:
        raise  # LangGraph owns the pause and resumes this node.
    except Exception:
        _active_task_ledger = None
        logger.exception("[Supervisor] steer gate/drain failed")

    # Long-task runtime: a request with several parts and no task yet is told
    # on the turn's first call to record its steps with task_plan before any
    # other work (the plan card and the step checks need them).
    if _task_runtime_on and _active_task_ledger is None and iteration == 0:
        from kazma_core.agent.intent.heuristics import has_several_asks
        from kazma_core.agent.plan_fence import latest_person_text
        from kazma_core.agent.task_check import plan_first_note

        _person_text = latest_person_text(messages)
        if has_several_asks(_person_text):
            messages.append({"role": "system", "content": plan_first_note(_person_text)})

    if _token_limit and _turn_tokens_used >= _token_limit and _active_task_ledger is None:
        from kazma_core.agent.turn_input import extract_latest_user_text as _latest_text

        logger.warning(
            "[Supervisor] turn token budget reached (%d of %d) — stopping the turn",
            _turn_tokens_used, _token_limit,
        )
        return {
            **breaker_reset,
            **intent_patch,
            "next_node": NodeName.RESPOND,
            **_ec("budget"),
            "turn_budget_stopped": True,
            "turn_tokens": _turn_tokens_used,
            "turn_token_budget_granted": _token_limit,
            "messages": messages + [{
                "role": "assistant",
                "content": _ttb.stop_text(
                    _latest_text(messages, image_marker=False), _turn_tokens_used, _token_limit,
                ),
            }],
        }

    start = time.monotonic()

    async def _record_call_failure(exc: Exception, started: float) -> None:
        # Per-call ledger (observability §A): durable record of the failure.
        # Off the loop: the ledger is a SQLite write per call, and its switch
        # a settings read (arecord_llm_call runs both in a thread).
        try:
            from kazma_core.observability.llm_ledger import arecord_llm_call, provider_of

            await arecord_llm_call(
                thread_id=str(state.get("thread_id", "")),
                iteration=int(state.get("iteration", 0) or 0),
                provider=provider_of(turn_llm),
                model=str(routed_model or ""),
                duration_ms=(time.monotonic() - started) * 1000,
                status="error",
                error_kind=str(getattr(exc, "kind", "") or type(exc).__name__),
            )
        except Exception:
            logger.warning("[Supervisor] Could not record model failure", exc_info=True)

    try:
        from kazma_core.llm_provider import LLMError
        from kazma_core.retry import friendly_llm_error, load_retry_config

        cfg = await asyncio.to_thread(load_retry_config)  # settings
        from kazma_core.model_registry import tool_step_output_limit

        # The output limit of a step that may call tools: the model's own
        # (models.max_output_tokens.<model>), a settings read (plan D2).
        _tool_step_tokens = await asyncio.to_thread(
            tool_step_output_limit,
            routed_model or getattr(getattr(turn_llm, "config", None), "model", ""),
        )
        # Guard: max_attempts <= 0 would make range(1, 1) empty and raise
        # last_exc=None — the LLM would never be called. Clamp to >= 1.
        cfg["max_attempts"] = max(1, int(cfg.get("max_attempts", 1) or 1))
        retryable_exc: tuple[type[Exception], ...] = (ConnectionError, TimeoutError)
        try:
            import httpx

            retryable_exc = retryable_exc + (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.RemoteProtocolError,
                httpx.ReadError,
            )
        except ImportError:
            pass

        _llm_attempts = 0
        _served_by: list[str] = []  # failover bookkeeping: [model] when a chain model answered
        # ... and the client that answered: the ledger names ITS provider
        # (the review of Spaces S2-04: the build-time client's was recorded).
        _served_clients: list[Any] = []
        _llm_messages = list(messages) + ([_budget_nudge] if _budget_nudge else [])
        if _token_limit and _turn_tokens_used >= _token_limit * _ttb.WARN_FRACTION:
            # Call-local, like the recheck below: never kept in the checkpoint.
            _llm_messages.append(_ttb.budget_note(_turn_tokens_used, _token_limit))
        if iteration > 0 and state.get("tool_argument_rechecks") and not tools_ran_this_turn(messages):
            # Call-local guidance: do not make a synthetic user turn the new
            # active goal/language, or retain this reminder in future turns.
            _llm_messages.append({"role": "system", "content": TOOL_ARGUMENT_RECHECK})
        _did_overflow_compact = False

        async def _call_llm_with_retry() -> Any:
            nonlocal _llm_attempts, _llm_messages, messages, _did_overflow_compact
            last_exc: Exception | None = None
            # Per-call max_tokens: tool-call iterations need less output
            # (tool JSON is bounded) — use 8192 to save cost. Content-only
            # turns (no tools) may produce long answers — use the full
            # configured limit (16384 default). This prevents the wasteful
            # truncation-retry loop on content-generation tasks.
            _call_max_tokens = _tool_step_tokens if effective_tool_definitions else None
            # The owner's reasoning level for chat (agent/chat_reasoning.py).
            # Spec 4.2: a TASK_CHECK nudge hop runs with reasoning turned down.
            if state.get("task_check_nudge"):
                from kazma_core.agent.chat_reasoning import nudge_reasoning_kwargs

                _reasoning = await nudge_reasoning_kwargs(turn_llm)
            else:
                _reasoning = await chat_reasoning_kwargs(turn_llm)
            for attempt in range(1, cfg["max_attempts"] + 1):
                try:
                    return await invoke_llm_chat(
                        turn_llm,
                        messages=with_source_grounding(_llm_messages),
                        tools=effective_tool_definitions if effective_tool_definitions else None,
                        model=routed_model,
                        max_tokens=_call_max_tokens,
                        **_reasoning,
                        # S3-2: only the FIRST attempt streams live deltas —
                        # a retry after partial deltas would re-emit from
                        # token 0 and paint the duplicated-prefix incident.
                        emit_deltas=(attempt == 1),
                        thread_id=str(state.get("thread_id") or ""),
                    )
                except retryable_exc as exc:
                    last_exc = exc
                    _llm_attempts = attempt
                    if attempt < cfg["max_attempts"]:
                        wait_time = min(cfg["min_wait"] * (2 ** (attempt - 1)), cfg["max_wait"])
                        logger.warning(
                            "[Supervisor] LLM call attempt %d/%d failed: %s (retrying in %ds)",
                            attempt,
                            cfg["max_attempts"],
                            exc,
                            wait_time,
                        )
                        import asyncio

                        await asyncio.sleep(wait_time)
                    else:
                        raise
                except LLMError as exc:
                    # ``llm.chat`` wraps every failure in LLMError. Only
                    # transient errors (network blips, 429) are worth
                    # retrying; permanent 4xx content/schema errors fail
                    # fast so we don't waste attempts that cannot succeed.
                    is_transient = bool(getattr(exc, "transient", False))
                    last_exc = exc
                    _llm_attempts = attempt
                    if (
                        getattr(exc, "kind", "") == "context_overflow"
                        and not _did_overflow_compact
                    ):
                        _did_overflow_compact = True
                        logger.warning(
                            "[Supervisor] context overflow — semantic compact and retry"
                        )
                        try:
                            from kazma_core.agent.semantic_compact import (
                                semantic_compact_messages,
                            )

                            _llm_messages = await semantic_compact_messages(
                                _llm_messages, llm=turn_llm
                            )
                            messages = list(_llm_messages)
                        except Exception:
                            logger.warning(
                                "[Supervisor] overflow compact failed",
                                exc_info=True,
                            )
                            raise
                        continue
                    # A rate-limit-exhausted 429 is transient (so failover
                    # fires) but the provider already did bounded backoff, so
                    # don't re-retry the SAME provider here.
                    skip_retry = getattr(exc, "kind", "") == "rate_limit_exhausted"
                    if is_transient and not skip_retry and attempt < cfg["max_attempts"]:
                        wait_time = min(cfg["min_wait"] * (2 ** (attempt - 1)), cfg["max_wait"])
                        logger.warning(
                            "[Supervisor] LLM call attempt %d/%d failed (transient): %s "
                            "(retrying in %ds)",
                            attempt,
                            cfg["max_attempts"],
                            exc,
                            wait_time,
                        )
                        import asyncio

                        await asyncio.sleep(wait_time)
                    else:
                        raise
            raise last_exc  # type: ignore[misc]

        # ── Model failover chain (agent.nonstop.failover) ───────────
        # After the primary model exhausts its retries on a TRANSIENT
        # failure (network/429/outage), try each model in the configured
        # chain via a one-off registry client — the active profile is NOT
        # mutated. Permanent 4xx errors never trigger failover (they would
        # fail identically on every model). Per-model cooldown prevents
        # hammering a provider that just failed.
        async def _try_failover_models(last_exc: Exception) -> Any:
            from kazma_core.agent.content_refusal import (
                already_told, is_content_refused, other_vendor, person_text, refusal_line,
            )

            is_transient = isinstance(last_exc, retryable_exc) or bool(
                getattr(last_exc, "transient", False)
            )
            # One vendor's content filter: another vendor's backup may answer.
            refused = is_content_refused(last_exc)
            if not is_transient and not refused:
                return None
            try:
                from kazma_core.agent.nonstop import get_nonstop_config

                ns = await asyncio.to_thread(get_nonstop_config)
            except Exception:
                return None
            if not ns.failover.enabled or not ns.failover.chain:
                return None
            try:
                from kazma_core.model_registry import get_model_registry

                registry = get_model_registry()
            except Exception:
                return None
            _follow_registry(registry)
            now = time.monotonic()
            for fb_model in ns.failover.chain:
                if not fb_model or fb_model == routed_model:
                    continue
                cooled_until = _failover_cooldowns.get(fb_model, 0.0)
                if now < cooled_until:
                    logger.info(
                        "[Failover] %s in cooldown (%.0fs left) — skipping",
                        fb_model,
                        cooled_until - now,
                    )
                    continue
                try:
                    client = _failover_clients.get(fb_model)
                    if client is None:
                        client = registry.get_client(fb_model)
                        _failover_clients[fb_model] = client
                    if refused and not other_vendor(turn_llm, client):
                        continue  # the same filter would refuse it again
                    logger.warning(
                        "[Failover] Primary model '%s' %s — "
                        "trying failover model '%s'",
                        routed_model,
                        "was refused by its provider's content filter" if refused else "failed transiently",
                        fb_model,
                    )
                    response = await invoke_llm_chat(
                        client,
                        messages=with_source_grounding(_llm_messages),
                        tools=effective_tool_definitions if effective_tool_definitions else None,
                        model=fb_model,
                        **(await chat_reasoning_kwargs(client)),
                        # S3-2: the primary attempt already streamed its
                        # partial deltas; the failover must stay quiet — its
                        # answer lands via turn_complete (replace semantics).
                        emit_deltas=False,
                        thread_id=str(state.get("thread_id") or ""),
                    )
                    logger.warning(
                        "[Failover] model '%s' answered after primary failure",
                        fb_model,
                    )
                    _served_by.append(fb_model)
                    _served_clients.append(client)
                    if refused:
                        # Said in the answer, not an alert: nothing is broken.
                        if response.content and not response.tool_calls and not already_told(messages):
                            line = refusal_line(person_text(messages), _primary_model_name(), fb_model)
                            response.content = f"{line}\n\n{response.content}"
                        return response
                    from kazma_core.observability.model_fallback import report_failover

                    report_failover(
                        model=_primary_model_name(), used_model=fb_model,
                        reason=str(getattr(last_exc, "kind", "") or type(last_exc).__name__),
                    )
                    return response
                except Exception as fb_exc:
                    if refused:
                        last_exc.backup_tried = True
                    if not is_content_refused(fb_exc):  # refusing one message is not being down
                        _failover_cooldowns[fb_model] = now + ns.failover.cooldown_seconds
                    logger.warning(
                        "[Failover] model '%s' also failed: %s (cooldown %.0fs)",
                        fb_model,
                        fb_exc,
                        ns.failover.cooldown_seconds,
                    )
            return None

        def _primary_model_name() -> str:
            return str(
                routed_model
                or getattr(getattr(turn_llm, "config", None), "model", "")
                or ""
            )

        async def _call_llm_resilient() -> Any:
            try:
                primary = await _call_llm_with_retry()
            except Exception as primary_exc:
                fb = await _try_failover_models(primary_exc)
                if fb is not None:
                    return fb
                raise
            # The primary answered: a failover it was under is over.
            from kazma_core.observability.model_fallback import report_model_served

            report_model_served(_primary_model_name())
            return primary

        response = await _call_llm_resilient()
        if _changes_told:
            from kazma_core.memory.changes import mark_noted

            try:
                await asyncio.to_thread(mark_noted, tenant_id=_changes_tenant, ids=_changes_told)
            except sqlite3.Error:
                logger.warning("[Supervisor] could not mark the memory changes told; the next turn tells them again",
                               exc_info=True)
    except Exception as exc:
        logger.error("[Supervisor] LLM call failed after retries: %s", exc)
        from kazma_core.agent.content_refusal import person_text
        from kazma_core.retry import friendly_llm_error

        await _record_call_failure(exc, start)

        # Name the endpoint that rejected us. `turn_llm` is the client
        # actually used for this call (registry-resolved, not the compile-time
        # capture), so a 401 says which provider to go fix.
        error_content = friendly_llm_error(
            exc,
            model=str(routed_model or ""),
            base_url=str(
                getattr(getattr(turn_llm, "config", None), "base_url", "")
                or getattr(getattr(llm, "config", None), "base_url", "")
                or ""
            ),
            user_text=person_text(messages),
        )
        # Surface an HONEST failure rather than disguising it as a normal
        # assistant reply. ``turn_failed`` tells respond_node to skip
        # synthesis (no fabricated final answer over the broken turn) — the
        # user gets a clear error they can act on (the "model stopped
        # thinking" symptom's real cause).
        return {
            **breaker_reset,
            **intent_patch,
            "next_node": NodeName.RESPOND,
            **_ec("failed"),
            "turn_failed": True,
            "error_message": error_content,
            "last_model": str(routed_model or state.get("last_model") or ""),
            "messages": messages
            + [
                {
                    "role": "assistant",
                    "content": error_content,
                }
            ],
        }

    async def _account_call(reply: Any, client: Any, duration_ms: float, _served_model: str = "") -> tuple[bool, str]:
        """Charge one response before deciding whether another call is allowed."""
        nonlocal _turn_tokens_used, breaker_reset
        _prev_tokens = _turn_tokens_used
        _turn_tokens_used = _ttb.add_call_tokens(_turn_tokens_used, reply.usage)
        _call_tokens = max(0, _turn_tokens_used - _prev_tokens)
        _call_cost = float(reply.cost_usd or 0.0)
        _cost_known = bool(getattr(reply, "cost_known", True))
        _exempt_cost_breaker = False
        _under_steps = False
        _task_spent = ""
        if _task_runtime_on and _active_task_ledger is not None:
            def _record_task_spend() -> tuple[bool, bool, str]:
                from kazma_core.agent.task_check import (
                    _budget_exceeded_reason,
                    _task_under_step_budget,
                )

                led = _get_ledger_store().active_for(_steer_tid)
                if led is None or not led.task_id:
                    return False, False, ""
                led.spend["steps"] = int(led.spend.get("steps") or 0) + 1
                led.spend["tokens"] = int(led.spend.get("tokens") or 0) + _call_tokens
                led.spend["cost_usd"] = float(led.spend.get("cost_usd") or 0.0) + _call_cost
                if not _cost_known:
                    led.spend["unpriced_calls"] = int(led.spend.get("unpriced_calls") or 0) + 1
                led.touch()
                _get_ledger_store().save(led)
                max_cap = float((led.budget or {}).get("max_cost_usd") or 0.0)
                exempt = max_cap > 0.0 and float(led.spend["cost_usd"]) <= max_cap
                # Spent steps, tokens or cost stop the tool loop here; task_check
                # is not on that loop and would only see it after the extra calls.
                spent = _budget_exceeded_reason(led)
                return exempt, _task_under_step_budget(led) and not spent, spent

            _exempt_cost_breaker, _under_steps, _task_spent = await asyncio.to_thread(
                _record_task_spend
            )
        if not _exempt_cost_breaker:
            cost_breaker.record_cost(reply.cost_usd)
        breaker_reset = {
            **breaker_reset,
            "turn_tokens": _turn_tokens_used,
            "task_check_nudge": False,
            "task_under_step_budget": _under_steps,
        }

        # Per-call ledger (observability §A): durable record of the success,
        # including failover attribution (failover_from = primary model).
        # Off the loop: the ledger is a SQLite write per call, and its switch a
        # settings read (arecord_llm_call runs both in a thread).
        try:
            from kazma_core.observability.llm_ledger import (
                answered_with_own_key,
                arecord_llm_call,
                generation_ms_of,
                generation_tokens_of,
                provider_of,
            )

            await arecord_llm_call(
                thread_id=str(state.get("thread_id", "")),
                iteration=int(state.get("iteration", 0) or 0),
                provider=provider_of(client),
                model=str(reply.model or _served_model or routed_model or ""),
                usage=reply.usage,
                cost_usd=float(reply.cost_usd or 0.0),
                duration_ms=duration_ms,
                status="ok",
                failover_from=str(routed_model or "") if _served_model else "",
                priced=bool(getattr(reply, "cost_known", True)),
                own_key=answered_with_own_key(reply),
                # The call's own generation time, never duration_ms above: that
                # one is the supervisor's clock (retries and their waits too).
                generation_ms=generation_ms_of(reply),
                generation_tokens=generation_tokens_of(reply),
            )
        except Exception:
            logger.warning("[Supervisor] Could not record model usage", exc_info=True)

        # Trace
        tracer.trace_llm_call(
            model=reply.model,
            prompt=str(messages[-1].get("content", ""))[:500],
            response=reply.content[:500],
            tokens=reply.usage.get("total_tokens", 0),
            cost=reply.cost_usd,
            duration_ms=duration_ms,
            priced=bool(getattr(reply, "cost_known", True)),
        )

        logger.info(
            "[Supervisor] LLM responded: model=%s tokens=%d cost=$%.4f duration=%.0fms tool_calls=%d",
            reply.model,
            reply.usage.get("total_tokens", 0),
            reply.cost_usd,
            duration_ms,
            len(reply.tool_calls),
        )

        return _under_steps, _task_spent

    _under_steps, _task_spent = await _account_call(
        response, _served_clients[-1] if _served_clients else turn_llm,
        (time.monotonic() - start) * 1000, _served_by[-1] if _served_by else "",
    )

    # ── Task Ledger persistence: plan steps + declared next action ────
    # Deterministic extraction — no extra LLM call. The reply's plan fence
    # becomes the ledger's steps; its closing "Now I'll …" line becomes the
    # next_action that BINDS the next short continuation.
    try:
        _led_content = (response.content or "").strip()
        if _led_content:
            _thread_id = str(state.get("thread_id", "") or "")
            if _thread_id:
                def _persist_plan_fence() -> None:
                    from kazma_core.agent.task_runtime_config import task_runtime_enabled

                    _led_store = _get_ledger_store()
                    _ledger = _led_store.active_for(_thread_id)
                    if _ledger is None:
                        return
                    _plan_txt, _ = _split_plan_fence(_led_content)
                    if _plan_txt.strip() and not task_runtime_enabled():
                        _items = [
                            ln.strip().lstrip("-*0123456789.) ").strip()
                            for ln in _plan_txt.splitlines()
                        ]
                        _items = [i for i in _items if len(i) >= 3][:12]
                        if _items:
                            _ledger.set_plan(_items)
                    _nxt = _extract_next_action(_led_content)
                    if _nxt:
                        _ledger.declare_next(_nxt)
                    _led_store.save(_ledger)

                await asyncio.to_thread(_persist_plan_fence)
    except Exception:
        logger.debug("[Supervisor] task-ledger persist failed", exc_info=True)

    # ── Route decision ─────────────────────────────────────────────
    if not response.tool_calls:
        content = response.content.strip() if response.content else ""

        # B27-ar: a path dictionary was accepted as a finished file-read task.
        # Ask the model to resolve the ambiguity ONCE with the same tools and
        # safety constraints. Never turn text into a guessed tool invocation;
        # the dictionary could be exactly the deliverable the user requested.
        rechecks = 0 if iteration == 0 else int(state.get("tool_argument_rechecks") or 0)
        if (
            rechecks < 1
            and iteration + 1 < int(state.get("max_iterations") or 15)
            and not tools_ran_this_turn(messages)
            and looks_like_tool_arguments(content, effective_tool_definitions)
        ):
            logger.warning("[Supervisor] Rechecking bare tool-argument text (iteration=%d)", iteration)
            return {
                **breaker_reset,
                **intent_patch,
                    # Retry the original conversation with call-local guidance.
                # Replaying this discarded candidate as an assistant turn
                # loses provider-specific thinking metadata and can make
                # strict providers reject the continuation with HTTP 400.
                "messages": messages,
                "next_node": NodeName.SUPERVISOR,
                "iteration": iteration + 1,
                "tool_argument_rechecks": rechecks + 1,
                "last_model": response.model,
                "last_tokens": response.usage.get("total_tokens", 0),
                "last_cost_usd": response.cost_usd,
            }

        # ── Empty-response recovery ────────────────────────────────
        # Some providers (Groq compound-mini, certain Ollama models, and
        # deepseek-v4-flash on long/summarised contexts) return content=""
        # — either on the final turn after a tool call (large tool result
        # like memory_search JSON) OR on a first-pass reply with no tool
        # calls at all. Without this guard the user sees "Done" with no
        # bubble text. Retry once with an explicit nudge on ANY iteration.
        # (Previously gated on `iteration > 0`, which let iteration=0 empty
        # replies reach respond_node and stream as empty — 2026-07-31.)
        async def _empty_budget_stop() -> dict[str, Any] | None:
            # The empty response can itself exhaust the budget.
            from kazma_core.agent.turn_input import extract_latest_user_text
            from kazma_core.language_lock import in_their_language
            from kazma_core.spaces import daily_limits as _person_limits

            user_text = extract_latest_user_text(messages, image_marker=False)
            refusal = ""
            token_stop = _token_limit and _turn_tokens_used >= _token_limit and _active_task_ledger is None
            if _task_spent or cost_breaker.should_halt():
                refusal = in_their_language(
                    user_text, "The model returned no answer. The budget is spent, so I stopped.",
                    "لم يُرجع النموذج إجابة. توقفت لنفاد الميزانية.",
                )
            elif token_stop:
                refusal = _ttb.stop_text(user_text, _turn_tokens_used, _token_limit)
            else:
                daily = await asyncio.to_thread(_ttb.daily_limit_check)
                if daily.get("over"):
                    refusal = _ttb.daily_refusal_text(user_text, daily["spent"], daily["limit"])
                elif _person_limits.may_apply():
                    mine = await asyncio.to_thread(_person_limits.verdict)
                    if mine and mine.get("over") and not await asyncio.to_thread(
                        _person_limits.on_own_key, str(getattr(turn_llm, "provider_name", "") or ""),
                    ):
                        refusal = _person_limits.refusal_text(user_text, mine)
            if refusal:
                return {
                    **breaker_reset,
                    **_ec("terminal" if _task_spent else "budget"),
                    "next_node": NodeName.RESPOND,
                    "turn_budget_stopped": bool(token_stop),
                    "messages": messages + [{"role": "assistant", "content": refusal}],
                    "last_model": response.model,
                    "last_tokens": response.usage.get("total_tokens", 0),
                    "last_cost_usd": response.cost_usd,
                }
            return None

        if not content:
            stop = await _empty_budget_stop()
            if stop is not None:
                return stop
            logger.warning(
                "[Supervisor] LLM returned empty content "
                "(iteration=%d) — retrying with pruned context nudge", iteration,
            )
            # Prune context specifically for nudge call to prevent sending bloated prompt
            _nudge_tail = (
                "Answer only the latest user request; do not resume a superseded or abandoned prior task."
                if intent_patch.get("intent_mode") in ("shift", "shift_explicit")
                or intent_patch.get("task_status") in ("superseded", "abandoned")
                else (
                    "Based on the conversation and tool results above, tell the "
                    "user what you found and what remains unfinished."
                )
            )
            pruned_nudge_msgs = prune_tool_outputs(messages, max_tokens=14000, keep_recent_tool_outputs=2) + [
                {"role": "system", "content": (
                    "Your previous response was empty. Provide a clear, helpful "
                    "TEXT answer only (no tools, no XML, no DSML, no tool_calls). "
                    + _nudge_tail
                )},
            ]
            nudge_started = time.monotonic()
            try:
                nudge_response = await invoke_llm_chat(
                    turn_llm,
                    messages=with_source_grounding(pruned_nudge_msgs),
                    tools=[],
                    model=routed_model,
                    **(await chat_reasoning_kwargs(turn_llm)),
                    thread_id=str(state.get("thread_id") or ""),
                )
            except Exception as nudge_exc:
                logger.warning("[Supervisor] Nudge retry failed: %s — routing to synthesis fallback", nudge_exc)
                await _record_call_failure(nudge_exc, nudge_started)
            else:
                _under_steps, _task_spent = await _account_call(
                    nudge_response, turn_llm, (time.monotonic() - nudge_started) * 1000,
                )
                # The per-call accounting above is separate. The turn's
                # last-call summary includes both attempts, even two blanks.
                nudge_response.usage = LLMProvider._merge_usage(response.usage, nudge_response.usage)
                nudge_response.cost_usd += response.cost_usd
                response = nudge_response
                if nudge_response.content and nudge_response.content.strip():
                    content = nudge_response.content.strip()
                    logger.info("[Supervisor] Nudge retry succeeded — content recovered (%d chars)", len(content))
                else:
                    stop = await _empty_budget_stop()
                    if stop is not None:
                        return stop
                    logger.warning("[Supervisor] Nudge retry returned empty content — routing to synthesis fallback")

        # Reject leaked tool-call markup / mid-thought stubs (not a real answer)
        if content and is_unusable_assistant_content(content):
            logger.warning(
                "[Supervisor] Unusable assistant content (%d chars) — "
                "forcing synthesis (leak/stub), iteration=%d",
                len(content),
                iteration,
            )
            content = ""

        # Un-glue ```plan fences before we decide (````Saved.`` is not a
        # finished answer until the closer is on its own line).
        if content:
            content = normalize_plan_fence(content)

        max_iter = int(state.get("max_iterations") or 15)

        # Auto-continuation guard for multi-step goals/tasks.
        # Topic shifts / superseded focus never auto-continue the old goal.
        is_auto = bool(state.get("auto_continue", False))
        if "auto_continue" in intent_patch:
            is_auto = bool(intent_patch["auto_continue"])
        if intent_patch.get("task_status") in ("superseded", "abandoned") or intent_patch.get("intent_mode") in ("shift", "shift_explicit"):
            is_auto = False
        if not is_auto and content:
            _content_lower = content.lower()
            if any(marker in _content_lower for marker in ["now section", "proceeding to section", "next section", "proceeding with section"]):
                # Only section-auto when not on a soft-reset pivot
                if intent_patch.get("intent_mode") not in ("shift", "shift_explicit"):
                    is_auto = True

        if is_auto and iteration + 1 < max_iter and content:
            logger.info("[Supervisor] Auto-continue active (iteration=%d/%d) — looping back to supervisor", iteration + 1, max_iter)
            assistant_msg = {"role": "assistant", "content": content}
            continuation_msg = {"role": "user", "content": AUTO_CONTINUE_PROMPT}
            return {
                **breaker_reset,
                **intent_patch,
                    "messages": messages + [assistant_msg, continuation_msg],
                "next_node": NodeName.SUPERVISOR,
                "iteration": iteration + 1,
                "last_model": response.model,
                "last_tokens": response.usage.get("total_tokens", 0),
                "last_cost_usd": response.cost_usd,
            }

        # If content is still empty or unusable after nudge, force synthesis
        if not content:
            logger.warning(
                "[Supervisor] Turn finished with no usable text (iteration=%d) — "
                "forcing respond_node synthesis",
                iteration,
            )
            return {
                **breaker_reset,
                **intent_patch,
                    "messages": messages,
                "next_node": NodeName.RESPOND,
                **_ec("model_done"),
                "force_synthesis": True,
                "last_model": response.model,
                "last_tokens": response.usage.get("total_tokens", 0),
                "last_cost_usd": response.cost_usd,
            }

        # TESTS FAILED after verify=true patch-set: do not synthesize a
        # victory lap. Force another supervisor hop so the model patches again.
        if _last_tool_tests_failed(messages):
            retries = int(state.get("test_fail_retries") or 0)
            if retries < 3:
                note = {
                    "role": "system",
                    "content": (
                        "TESTS FAILED after file_apply_patch_set. Do not answer the "
                        "user yet. Call file_apply_patch_set again to fix the remaining "
                        "failures. Stop only when the tool result contains TESTS PASSED."
                    ),
                }
                assistant_msg = {"role": "assistant", "content": content}
                return {
                    **breaker_reset,
                    **intent_patch,
                            "messages": messages + [assistant_msg, note],
                    "next_node": NodeName.SUPERVISOR,
                    "iteration": iteration + 1,
                    "test_fail_retries": retries + 1,
                    "last_model": response.model,
                    "last_tokens": response.usage.get("total_tokens", 0),
                    "last_cost_usd": response.cost_usd,
                }

        # Pure text response → RESPOND. Mark completed when focus was open
        # and this turn is not mid multi-step tool work.
        _done_patch = dict(intent_patch)
        if _done_patch.get("intent_mode") in ("normal", "shift", "shift_explicit", "shift_inferred") and _done_patch.get(
            "task_status"
        ) not in ("superseded", "abandoned"):
            # Final answer with no tools — focus can rest as completed for
            # short Q&A; multi-part/store stay in_progress until tools finish.
            if _done_patch.get("intent_mode") == "normal" and len(
                (last_user_content or "").strip()
            ) < 120:
                _done_patch.setdefault("task_status", "completed")
        assistant_msg = {"role": "assistant", "content": content}
        return {
            **breaker_reset,
            **_done_patch,
            "messages": messages + [assistant_msg],
            "next_node": NodeName.RESPOND,
            **_ec("model_done"),
            "last_model": response.model,
            "last_tokens": response.usage.get("total_tokens", 0),
            "last_cost_usd": response.cost_usd,
        }

    # Tool calls → build pending list and route to TOOL_WORKER.
    # NOTE: Do NOT convert content to None when it's an empty string.
    # Some providers (Groq compound-mini, certain Ollama models) return
    # content="" alongside tool_calls. Converting to None breaks the
    # message history on the next LLM call (API rejects null content).
    # Keep the original value — empty string is valid per OpenAI spec.
    _tool_hop_content = response.content if response.content is not None else ""
    if _tool_hop_content:
        _tool_hop_content = normalize_plan_fence(_tool_hop_content)
    assistant_msg: dict[str, Any] = {
        "role": "assistant",
        "content": _tool_hop_content,
        "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            }
            for tc in response.tool_calls
        ],
    }

    pending = [PendingToolCall(id=tc.id, name=tc.name, arguments=tc.arguments) for tc in response.tool_calls]

    # ── Repetition loop breaker (2026-08-27 live incident) ─────────────
    # max_iterations is operator-configurable up to 100; a model that locks
    # onto a paging pattern (one python_exec per 40k-hex-char slice of
    # checkpoints.db) burns the ENTIRE budget with no final answer — the
    # user watches tool calls scroll for minutes. detect_tool_loop existed
    # but was never wired. Signatures are digit-normalized so offset paging
    # counts as repetition; distinct real work (different files, different
    # tweet bodies) does not. Breaks to RESPOND exactly like the budget
    # divert: synthetic tool responses keep the message chain valid.
    _next_iter = int(iteration or 0) + 1
    # NOTE: _finish_reason/_tool_patch must be computed BEFORE the divert
    # returns below — the budget-divert return used them while they were
    # still assigned only after it (latent NameError whenever the divert
    # fired; found while wiring the loop breaker, 2026-08-27).
    _finish_reason = getattr(response, "finish_reason", "") or ""
    _tool_patch = dict(intent_patch)
    if _tool_patch.get("task_status") != "superseded":
        _tool_patch["task_status"] = "in_progress"

    _loop_sig = None
    try:
        from kazma_core.agent.tool_loop_breaker import (
            detect_tool_loop,
            normalized_tool_signature,
        )

        if int(iteration or 0) >= _LOOP_BREAK_MIN_ITERATION:
            _sigs: list[str] = []
            for _m in messages:
                if isinstance(_m, dict) and _m.get("tool_calls"):
                    for _tc in _m["tool_calls"]:
                        _fn = _tc.get("function") or {}
                        try:
                            _args = json.loads(_fn.get("arguments") or "{}")
                        except Exception:
                            _args = _fn.get("arguments") or {}
                        _sigs.append(
                            normalized_tool_signature(_fn.get("name") or "", _args)
                        )
            # PendingToolCall is a TypedDict, so `pending` holds plain
            # dicts. Attribute access raised AttributeError on EVERY scan,
            # the bare except below swallowed it, and the loop breaker has
            # therefore never fired -- not "no loop occurred", but "it
            # could not fire". Found 2026-08-28 by driving supervisor_node
            # instead of testing detect_tool_loop in isolation.
            _sigs.extend(
                normalized_tool_signature(
                    p.get("name") or "", p.get("arguments") or {}
                )
                for p in pending
            )
            _loop_sig = detect_tool_loop(_sigs, window=10, max_repeats=4)
    except Exception:
        # WARNING, not DEBUG. This except is what hid the bug above for as
        # long as it existed: a safety mechanism that disables itself must
        # say so somewhere an operator will actually look. Still swallowed
        # -- a failed scan must not take down the turn -- but no longer
        # silent about it.
        logger.warning(
            "[Supervisor] loop-signature scan failed -- the repetition "
            "breaker is INACTIVE for this turn", exc_info=True,
        )

    if _loop_sig:
        logger.warning(
            "[Supervisor] Tool LOOP detected (iteration=%d, sig=%s…) — "
            "breaking to respond with loop-notice",
            iteration,
            _loop_sig[:80],
        )
        _loop_synth = [
            {
                "role": "tool",
                "tool_call_id": p.get("id") or "",
                "content": (
                    f"REPETITION LOOP BREAKER: '{p.get('name') or ''}' was NOT executed — "
                    "the same call shape (modulo numbers) has already run "
                    "repeatedly. Do NOT retry it. Produce the final answer "
                    "NOW from what you already have; if information is "
                    "missing, say so explicitly."
                ),
            }
            for p in pending
        ]
        return {
            **breaker_reset,
            **_tool_patch,
            "messages": messages + [assistant_msg] + _loop_synth,
            "tool_calls_pending": [],
            "tool_calls_done": [],
            "next_node": NodeName.RESPOND,
            **_ec("breaker"),
            "iteration": _next_iter,
            "last_model": response.model,
            "last_tokens": response.usage.get("total_tokens", 0),
            "last_cost_usd": response.cost_usd,
        }

    # Budget-exhausted divert (audit H5): iteration was already advanced for
    # this hop, so when THIS increment reaches the cap the router force-
    # diverts to RESPOND and the sanitizer silently strips the dangling
    # tool_calls — the model lost its final tool round with no explanation.
    # Instead, answer every pending call here with an explicit synthetic
    # tool result and route to RESPOND ourselves, so the chain stays valid
    # AND the model is told its calls were discarded by budget, not lost.
    _soft_max = int(state.get("max_iterations") or 15)
    # A task under its step budget is not cut off at Settings' cap.
    # A task whose own budget is spent stops even under Settings' cap.
    _budget_divert = bool(_task_spent) or (_next_iter >= _soft_max and not _under_steps)
    if _budget_divert:
        _why = (
            f"Task budget spent ({_task_spent})" if _task_spent
            else f"Iteration budget exhausted ({_next_iter}/{_soft_max})"
        )
        if _task_spent:
            logger.warning(
                "[Supervisor] Task budget spent (%s) — answering %d tool "
                "call(s) with budget-exhausted notices and routing to respond",
                _task_spent, len(pending),
            )
        else:
            logger.warning(
                "[Supervisor] Iteration %d == max_iterations — answering %d tool "
                "call(s) with budget-exhausted notices and routing to respond",
                _next_iter, len(pending),
            )
        _synth = [
            {
                "role": "tool",
                "tool_call_id": p.get("id") or "",
                "content": (
                    f"{_why} — "
                    f"'{p.get('name') or ''}' was NOT executed. Work with what you have."
                ),
            }
            for p in pending
        ]
        return {
            **breaker_reset,
            **_tool_patch,
            "messages": messages + [assistant_msg] + _synth,
            "tool_calls_pending": [],
            "tool_calls_done": [],
            "next_node": NodeName.RESPOND,
            **_ec("max_iter"),
            "iteration": _next_iter,
            "last_model": response.model,
            "last_tokens": response.usage.get("total_tokens", 0),
            "last_cost_usd": response.cost_usd,
            "_last_finish_reason": _finish_reason,
        }

    # Truncation detection: finish_reason="length" means the provider cut the
    # response at max_tokens — tool-call JSON is likely severed mid-string.
    # The tool worker reads this to give a truncation-specific corrective
    # error ("write in smaller chunks") instead of a generic schema complaint.
    if _finish_reason == "length":
        logger.warning(
            "[Supervisor] Response TRUNCATED at max_tokens (finish_reason=length); "
            "tool-call arguments may be incomplete"
        )

    # Tools imply an open multi-step focus (unless user already superseded).
    # (_tool_patch computed above with the loop-breaker prelude.)

    return {
        **breaker_reset,
        **_tool_patch,
        "messages": messages + [assistant_msg],
        "tool_calls_pending": pending,
        "tool_calls_done": [],  # reset for this iteration
        "next_node": NodeName.TOOL_WORKER,
        "iteration": iteration + 1,
        "last_model": response.model,
        "last_tokens": response.usage.get("total_tokens", 0),
        "last_cost_usd": response.cost_usd,
        "_last_finish_reason": _finish_reason,
    }
