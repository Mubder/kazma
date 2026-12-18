"""Tool-worker node + commitment gate (extracted from graph_builder)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import time
from typing import Any

from kazma_core.agent.effect_journal import EffectUncertain, execute_effect
from kazma_core.agent.raw_document_guard import raw_document_refusal
from kazma_core.agent.graph_helpers import (
    _hitl_message_parts,
    _resolve_tool_timeout,
    _summarize_args_for_hitl,
    truncate_tool_result,
)
from kazma_core.agent.state import (
    NodeName,
    PendingToolCall,
    SupervisorState,
    ToolResult,
)
from kazma_core.spaces.scope import require_space_id, space_of_state
from kazma_core.summarizer import _normalize_msg

logger = logging.getLogger(__name__)

#: Why a call after outside-sourced memory was refused where no person can be
#: asked (a gate that is off, a voice or child graph): the memory poisoning
#: fix's rule, not a tool that always asks.
_TAINTED_NO_GATE = (
    "Tool '{tool}' was DENIED, not executed: memory recalled in this turn quotes a page, a file or a message "
    "someone shared, so every action needs a person's approval, and none can be asked here. Tell the user "
    "what you would do and let them ask for it in their own words."
)


def _record_terminal(decision: str) -> None:
    """Count one terminal commitment outcome. Never raises; never silent.

    This replaces six copies of ``try: record_commitment_terminal(x) except
    Exception: pass`` spread over two functions, each with its own local
    import of the counter. The swallow was deliberate — a metrics failure must
    not abort a deny path that has already decided — but a bare ``pass`` six
    times over means the counter can stop moving with nothing anywhere saying
    so, and these are the counters that tell an operator how often commitments
    are cancelled, denied, or expire unresolved. A flat line then reads as
    "this never happens" rather than "we stopped looking".

    Module level, not nested, because the second copy lived in a different
    function and drifted: it re-imported the counter and had no ``None``
    guard of its own. A helper that only one of two callers can reach is the
    same defect this fixes.

    Note for anyone re-reading the 2026-09-20 audit, which filed this as a
    store write that could leave a commitment row live: it is not a store
    write. ``record_commitment_terminal`` increments a Prometheus counter and
    is a no-op when prometheus-client is absent. The no-late-approve re-check
    that actually guards the row is separate and is not wrapped.
    """
    try:
        from kazma_core.metrics import record_commitment_terminal
    except Exception:  # noqa: BLE001 — metrics are optional
        return
    try:
        record_commitment_terminal(decision)
    except Exception:  # noqa: BLE001 — never abort a decided deny path
        logger.warning(
            "[commitment] terminal metric '%s' not recorded; "
            "COMMITMENT_TERMINAL_TOTAL is now under-counting",
            decision,
            exc_info=True,
        )


# Baked copy of ``PROPOSAL_TOOLS`` for the ImportError path. Parity-tested
# against the module — a fourth publish tool added there must land here too.
_PROPOSAL_PUBLISH_FALLBACK = frozenset(
    {
        "x_post",
        "x_schedule_post",
        "book_x_post",
    }
)

def _last_user_text(state: SupervisorState) -> str:
    """Most recent user message text (the commitment gate anchors relative
    phrases to it). Returns '' if none — the gate then degrades to audit-only."""
    from kazma_core.agent.plan_fence import latest_person_text

    return latest_person_text(state.get("messages") or [])


def _severed_by_truncation(tc: PendingToolCall, truncated: bool) -> bool:
    """The model's response was cut at max_tokens and this call's arguments
    with it: they arrive as ``{"raw": "<partial JSON>"}`` or empty."""
    args = tc.get("arguments") or {}
    return truncated and (not args or set(args) <= {"raw", "_malformed"})


_SEVERED_MARK = "Your previous response was TRUNCATED by the output token"


def _severed_call_message(name: str) -> str:
    return (
        f"Error: {_SEVERED_MARK} "
        f"limit (max_tokens), which severed the '{name}' arguments "
        f"mid-JSON -- the tool was NOT executed, and no approval was asked. "
        f"Do NOT retry the same large call. Instead, write the file in "
        f"SMALLER pieces: call file_write once with the first section, then "
        f"call file_append for each following section (keep each piece under "
        f"~6000 characters). The provider already auto-retried with a doubled "
        f"output limit; if you still see this, the content is simply too "
        f"large for one response."
    )


def _severed_again(state: SupervisorState, refused: list[ToolResult]) -> str:
    """The tool whose arguments the output limit cut off a second time in the
    running turn, or ``""``.

    The model is told each time to write in smaller pieces; live 2026-11-01
    (functional audit C11) it sent the same cut-off ``file_write`` seven times
    in a row, 0.3 s apart, before the turn ended "used tools (file_write)" over
    a call that never ran. The second time is the turn's end (FA-211).
    """
    from kazma_core.agent.plan_fence import running_turn

    now = {str(r.get("name") or "") for r in refused if _SEVERED_MARK in str(r.get("content") or "")}
    if not now:
        return ""
    turn = running_turn(state.get("messages") or [])
    names = {
        str(tc.get("id") or ""): str((tc.get("function") or {}).get("name") or tc.get("name") or "")
        for m in turn if isinstance(m, dict)
        for tc in (m.get("tool_calls") or []) if isinstance(tc, dict)
    }
    before = {
        names.get(str(m.get("tool_call_id") or ""), "")
        for m in turn
        if isinstance(m, dict) and m.get("role") in ("tool", "function")
        and _SEVERED_MARK in str(m.get("content") or "")
    }
    again = sorted(now & before)
    return again[0] if again else ""


def _show_refused_steps(state: dict[str, Any], refused: list[ToolResult]) -> None:
    """A call refused before it ran is a step of the turn too (FA-253).

    The commitment gate's deny, a preflight refusal (a call that cannot run)
    and a constraint block answered the model and showed nothing: the turn's
    block had no row for the call, live or reloaded, so the only trace was
    the model's own wording. Each is now a tool row that ends ``failed`` with
    the refusal as its text -- the same activity a run call emits. Never
    raises: a lost row must not change the refusal.
    """
    if not refused:
        return
    try:
        from kazma_core.llm_stream import emit_tool_activity
    except ImportError:
        return
    thread = str(state.get("thread_id") or "")
    for result in refused:
        name = str(result.get("name") or "tool")
        call_id = str(result.get("tool_call_id") or "")
        reason = str(result.get("content") or "Refused before it ran.")
        emit_tool_activity("start", name, call_id=call_id, inputs={}, thread_id=thread)
        emit_tool_activity("end", name, call_id=call_id, error=reason, thread_id=thread)


async def _refuse_unrunnable_calls(
    pending: list[PendingToolCall],
    *,
    truncated: bool = False,
    user_text: str | None = None,
) -> tuple[list[PendingToolCall], list[ToolResult]]:
    """Take out the calls that cannot run, before any card.

    Live 2026-10-18: an approval card said the host shell was disabled and
    still asked the owner to approve; the approved call was then refused and
    the turn failed. The same day an approved ``browser_navigate`` on a host
    that cannot launch the browser did the same. A refused call here gets an
    ordinary error the model can act on (``outcome="policy"``), and no card
    (``safety/call_preflight``). So does a call whose arguments the output
    limit cut off (*truncated*: the response ended at max_tokens): live
    2026-10-31 the owner was asked to approve ``file_write(raw="{\"path\":
    ...")``, half a JSON object, which the worker then skipped.
    """
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS, call_refusal

    if not truncated and not any(str(tc.get("name") or "") in PREFLIGHT_TOOLS for tc in pending):
        return pending, []
    kept: list[PendingToolCall] = []
    refused: list[ToolResult] = []
    for tc in pending:
        name = str(tc.get("name") or "")
        if _severed_by_truncation(tc, truncated):
            logger.warning("[ToolWorker] %s refused before approval: arguments truncated by max_tokens", name)
            refused.append(ToolResult(
                tool_call_id=str(tc.get("id") or ""),
                name=name,
                content=_severed_call_message(name),
                is_error=True,
                duration_ms=0,
                outcome="policy",
            ))
            continue
        if name in PREFLIGHT_TOOLS:
            reason = await call_refusal(name, tc.get("arguments"), user_text=user_text)
            if reason:
                logger.info("[ToolWorker] %s refused before approval: %s", name, reason[:120])
                refused.append(ToolResult(
                    tool_call_id=str(tc.get("id") or ""),
                    name=name,
                    content=f"Error: {reason} Nothing was run, and no approval was asked.",
                    is_error=True,
                    duration_ms=0,
                    outcome="policy",
                ))
                continue
        kept.append(tc)
    return kept, refused


def _whose_card(tools: Any, *, own: bool = False) -> dict[str, Any]:
    """Who answers a card about *tools* (Spaces S2-05): its asker and the
    accounts that answer it (``spaces.approvals.card_fields``; *own*, a
    repeat card: the asker and the space's owners), once Spaces is enforced;
    nothing before, so the card is as it was. Blocking (the identity store)."""
    from kazma_core.spaces.approvals import card_fields
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return {}
    bound = current_scope()
    if bound is None:
        return {}
    return card_fields(bound.space_id, bound.asker, [str(t) for t in tools], own=own)


def _commitment_resolve_gate(
    state: SupervisorState,
    pending: list[PendingToolCall],
    *,
    allow_interrupt: bool = True,
    asked: list[int] | None = None,
) -> tuple[list[PendingToolCall], list[ToolResult]]:
    """Phase 2.5 (SRP): the semantic commitment gate, extracted from
    tool_worker_node for independent testing + cleaner separation of policy
    (resolve) from execution. Runs authorize_effect per semantic tool, rewrites
    args, holds clarify/confirm (interrupt()), blocks deny.

    *asked* counts the interrupts it makes (``asked[0]``): the step reads
    the answer to its approval card at the next index (``_card_answer``).
    """
    from langgraph.types import interrupt  # not imported at module level
    semantic_blocked: list[ToolResult] = []
    semantic_hold: list[tuple[PendingToolCall, Any]] = []
    # Publish calls the resolver verified against a stored proposal in THIS
    # pass (their text is now the stored text). Keyed by object identity: a
    # provider may send an empty tool-call id. See the proposal check below.
    _proposal_verified: set[int] = set()
    try:
        from datetime import datetime as _dt, timezone as _tz
        from kazma_core.safety.commitment import authorize_effect as _authz
        from kazma_core.safety.commitment.constraints import (
            is_commitment_enabled as _cmt_on,
            load_constraint_beliefs as _load_beliefs,
        )
        from kazma_core.safety.side_effects import requires_semantic_check as _needs_sem
    except Exception:
        _cmt_on = None  # type: ignore[assignment]
        _authz = None; _load_beliefs = None; _needs_sem = None  # type: ignore[assignment]

    def _is_semantic(tool_name: str) -> bool:
        """Fail-closed semantic probe (deep-audit 2026-08-19, finding #9).

        A classifier/profile explosion must classify the tool as SEMANTIC
        (gated), never let it slip past the gate as if it were a read.
        """
        try:
            return bool(_needs_sem(tool_name))
        except Exception:
            return True

    def _block_unhealthy(tool_name: str, tool_id: Any) -> None:
        """Fail-closed deny card for a per-tool commitment-gate failure."""
        semantic_blocked.append(ToolResult(
            tool_call_id=str(tool_id or ""),
            name=tool_name,
            content=(
                f"Commitment gate unavailable for {tool_name} — "
                "blocked while the policy engine is unhealthy. "
                "Do not retry; tell the user what failed."
            ),
            is_error=True, duration_ms=0, outcome="terminal",
        ))

    if _cmt_on and _cmt_on() and _needs_sem and _authz:
        try:
            _sem: list[PendingToolCall] = []
            for _probe in pending:
                if _is_semantic(str(_probe.get("name") or "")):
                    _sem.append(_probe)
            if _sem:
                _tenant = space_of_state(state)
                _req_at = _dt.now(_tz.utc)
                try:
                    _beliefs = _load_beliefs(_tenant) if _load_beliefs else []
                except Exception:
                    # Transient belief-store failure must not skip the whole
                    # gate (that would free-fire every semantic tool) —
                    # authorize without memory anchors instead
                    # (deep-audit 2026-08-19, finding #9).
                    logger.warning(
                        "[ToolWorker] constraint beliefs unavailable — gating "
                        "without memory anchors",
                        exc_info=True,
                    )
                    _beliefs = []
                _user_text = _last_user_text(state)
                _kept: list[PendingToolCall] = [
                    _tc for _tc in pending
                    if not _is_semantic(str(_tc.get("name") or ""))
                ]
                _enforce_unknown = True
                try:
                    from kazma_core.safety.commitment.config import get_commitment_config

                    _enforce_unknown = bool(
                        get_commitment_config().get("enforce_unknown_mutators")
                    )
                except Exception:
                    _enforce_unknown = True
                for _tc in _sem:
                    _tname = str(_tc.get("name") or "")
                    try:
                        _dec = _authz(
                            tool_name=_tname,
                            tool_args=dict(_tc.get("arguments") or {}),
                            intent_desc=_user_text or _tname,
                            requested_at=_req_at,
                            constraints=_beliefs,
                            tenant_id=_tenant,
                            enforce_unknown=_enforce_unknown,
                            # The thread: the cancel_job and edit_job resolvers
                            # run only with it, and nothing passed it, so both
                            # were audit-only on this path (Scheduled audit
                            # SCH-S03).
                            thread_id=str(state.get("thread_id") or "") or None,
                        )
                    except Exception as _exc:
                        # Fail-closed per tool (deep-audit 2026-08-19, finding #9)
                        logger.error(
                            "[ToolWorker] semantic authz crashed for %s: %s",
                            _tname,
                            _exc,
                            exc_info=True,
                        )
                        _block_unhealthy(_tname, _tc.get("id"))
                        continue
                    if _dec.decision == "deny":
                        # A refusal the model can act on, as EffectDecision
                        # says ("return an error to the model"), not a
                        # turn-ender: "terminal" is for an unresolved clarify
                        # card. Live 2026-10-20 a python_exec the sandbox
                        # refused (it imported os) ended "make me a PDF"
                        # report turn before generate_pdf was tried.
                        semantic_blocked.append(ToolResult(
                            tool_call_id=str(_tc.get("id") or ""),
                            name=_tname,
                            content=_dec.reason or f"Semantic policy blocked {_tname}",
                            is_error=True,
                            duration_ms=0,
                            outcome="policy",
                        ))
                        _record_terminal("denied")
                    elif _dec.decision in ("clarify", "confirm"):
                        semantic_hold.append((_tc, _dec))
                    elif _dec.rewritten_args is not None:
                        _tc["arguments"] = _dec.rewritten_args
                        _kept.append(_tc)
                        # For a publish tool, an allow WITH rewritten args is
                        # _resolve_proposal_backed_post having replaced the
                        # text with the stored proposal -- the one outcome
                        # that may post.
                        try:
                            from kazma_core.safety.commitment.proposals import (
                                is_proposal_tool as _is_prop,
                            )

                            if _is_prop(_tname):
                                _proposal_verified.add(id(_tc))
                        except ImportError:
                            # Unverified stays blocked by the check below.
                            logger.error(
                                "[ToolWorker] proposals module missing", exc_info=True
                            )
                    else:
                        _kept.append(_tc)
                pending = _kept
        except Exception:
            logger.error("[ToolWorker] semantic commitment gate failed", exc_info=True)
            _kept = []
            for _tc in pending:
                if _is_semantic(str(_tc.get("name") or "")):
                    _block_unhealthy(str(_tc.get("name") or ""), _tc.get("id"))
                else:
                    _kept.append(_tc)
            pending = _kept

    # Audit H-14: Filter out superseded/dropped tool calls before commitment clarify
    if semantic_hold:
        active_ids = {str(tc.get("id") or "") for tc in pending}
        if active_ids:
            semantic_hold = [
                (tc, dec) for tc, dec in semantic_hold
                if str(tc.get("id") or "") in active_ids or not tc.get("id")
            ]

    # Proposal check: a publish tool runs only if the resolver above verified
    # it against a stored proposal in this pass. That is the designed route
    # (save_proposal -> x_post(proposal_id) -> stored text wins -> approval
    # card). What is left unverified -- the commitment layer switched off, so
    # authorize_effect returned a plain allow -- would post whatever text the
    # model holds, the 2026-08-30 incident, and stays blocked.
    #
    # This used to block EVERY publish call. It was dead code from 2026-09-04
    # (ImportError swallowed) until 2026-09-17, and from then on it refused
    # posts the resolver had just verified: no chat post executed between
    # 2026-09-17 and 2026-09-24, and the model was told to "approve the
    # queued cards", which did not exist.
    if pending:
        try:
            from kazma_core.safety.commitment.proposals import is_proposal_tool
            _still_open = []
            for _tc in pending:
                _tname = str(_tc.get("name") or "")
                if is_proposal_tool(_tname) and id(_tc) not in _proposal_verified:
                    semantic_blocked.append(ToolResult(
                        tool_call_id=str(_tc.get("id") or ""),
                        name=_tname,
                        content=(
                            f"Not posted: {_tname} runs only after the commitment "
                            "layer verifies it against a stored proposal "
                            "(save_proposal, then this tool with proposal_id), and "
                            "it did not verify this call -- the layer may be "
                            "switched off (KAZMA_COMMITMENT_ENABLED=0). Nothing is "
                            "queued for approval. Do not retry; tell the user."
                        ),
                        is_error=True,
                        duration_ms=0,
                        outcome="terminal",
                    ))
                else:
                    _still_open.append(_tc)
            pending = _still_open
        except Exception:
            logger.error(
                "[ToolWorker] proposal-tool filter failed — blocking publish tools",
                exc_info=True,
            )
            _kept = []
            for _tc in pending:
                _tname = str(_tc.get("name") or "")
                _looks_proposal = (
                    _tname in _PROPOSAL_PUBLISH_FALLBACK
                    or "proposal" in _tname.lower()
                )
                if _looks_proposal:
                    semantic_blocked.append(ToolResult(
                        tool_call_id=str(_tc.get("id") or ""),
                        name=_tname,
                        content=(
                            f"Proposal tool '{_tname}' could not be classified "
                            "(filter error) and cannot be invoked directly."
                        ),
                        is_error=True,
                        duration_ms=0,
                        outcome="terminal",
                    ))
                else:
                    _kept.append(_tc)
            pending = _kept

    if semantic_hold:
        if not allow_interrupt:
            # Checkpointer-less guard (audit H6): child/cron/streaming graphs
            # cannot pause for human approval via interrupt(). Degrade clarify/confirm
            # decisions to a terminal deny so the turn completes gracefully without
            # hanging forever.
            for _tc, _dec in semantic_hold:
                _q = _dec.clarify_question or _dec.reason or "needs clarification/confirmation"
                semantic_blocked.append(ToolResult(
                    tool_call_id=str(_tc.get("id") or ""),
                    name=_tc["name"],
                    content=(
                        f"Commitment gate requires confirmation/clarification for '{_tc['name']}' ({_q}), "
                        "but this graph cannot pause for human approval (checkpointer-less / auto_deny). "
                        "Operation was denied. Do not retry; confirm details directly with the user."
                    ),
                    is_error=True,
                    duration_ms=0.0,
                    outcome="terminal",
                ))
                _record_terminal("auto_denied")
        else:
            _items = [{
                "tool_call_id": str(_tc.get("id") or ""),
                "tool": _tc["name"],
                "commitment_id": _dec.commitment_id,
                "question": _dec.clarify_question or _dec.reason or "needs clarification",
                # The question for the person, worded by the page (SCH-S08).
                "question_kind": getattr(_dec, "question_kind", "") or "",
                "options": list(_dec.options) if _dec.options else [],
            } for _tc, _dec in semantic_hold]
            _sem_kind = ("semantic_confirm" if all(d.decision == "confirm" for _, d in semantic_hold)
                         else "semantic_clarify")
            _sem_payload = {
                "type": "hitl_approval", "kind": _sem_kind, "items": _items,
                "message": (_items[0]["question"] if len(_items) == 1
                            else f"{len(_items)} actions need clarification"),
            }
            # Who answers it (Spaces S2-05): this function runs in a thread.
            _sem_payload.update(_whose_card(_tc["name"] for _tc, _ in semantic_hold))
            if asked is not None:
                asked[0] += 1
            _sem_choice = interrupt(_sem_payload)
            _choice_map = (_sem_choice if isinstance(_sem_choice, dict)
                           else {str(semantic_hold[0][0].get("id") or ""): _sem_choice})
            for _tc, _dec in semantic_hold:
                _tcid = str(_tc.get("id") or "")
                _opt_id = _choice_map.get(_tcid) if isinstance(_choice_map, dict) else _sem_choice
                _opt = next((o for o in (_dec.options or []) if o.get("id") == _opt_id), None)
                _patch = (_opt or {}).get("slots_patch")
                if _opt_id == "cancel":
                    semantic_blocked.append(ToolResult(
                        tool_call_id=_tcid, name=_tc["name"],
                        content=("Commitment clarify cancelled by the user. Stop this "
                                 "scheduling attempt; confirm what the user wants instead."),
                        is_error=True, duration_ms=0, outcome="terminal",
                    ))
                    _record_terminal("cancelled")
                elif _patch is not None:
                    # No-late-approve (AGENTS.md §20C): the LangGraph interrupt stays
                    # resumable in the checkpointer long after the commitment's TTL
                    # has passed, and sweep_expired may have already moved it to
                    # 'expired'. The store-level "no late approve" guard only covers
                    # resumes that go through update_status — NOT this clarify path,
                    # which applies slots_patch directly. Re-check liveness here so a
                    # stale fire_at cannot slip through.
                    _alive = True
                    if _dec.commitment_id:
                        try:
                            from kazma_core.safety.commitment.store import get_commitment
                            _c = get_commitment(_dec.commitment_id)
                            if _c is None or _c.status not in ("needs_clarify", "needs_confirm") or (
                                _c.expires_at is not None and time.time() > _c.expires_at
                            ):
                                _alive = False
                        except Exception:  # noqa: BLE001
                            logger.debug("[ToolWorker] commitment liveness check failed; assuming live")
                    if not _alive:
                        semantic_blocked.append(ToolResult(
                            tool_call_id=_tcid, name=_tc["name"],
                            content=("This scheduling clarification has expired — the original "
                                     "timing is no longer valid. Ask the user to confirm the "
                                     "exact date/time again before re-scheduling."),
                            is_error=True, duration_ms=0, outcome="terminal",
                        ))
                        _record_terminal("clarify_expired")
                    else:
                        _tc["arguments"] = {**(_tc.get("arguments") or {}), **_patch}
                        pending.append(_tc)
                else:
                    semantic_blocked.append(ToolResult(
                        tool_call_id=_tcid, name=_tc["name"],
                        content=(f"Commitment clarify unresolved for {_tc['name']}: "
                                 f"{_dec.clarify_question or 'a specific time is required'}. "
                                 "Ask the user for the exact date/time; do not re-call "
                                 "this tool until they answer."),
                        is_error=True, duration_ms=0, outcome="terminal",
                    ))
                    _record_terminal("clarify_unresolved")
    return pending, semantic_blocked


def _confirmed_publish_ref(result: dict[str, Any]) -> str | None:
    """The tweet / booking id when *result* PROVES the publish happened, else None.

    The posting tools answer in JSON and report a refused or failed post as
    ``{"ok": false, ...}`` — which the registry long classified as success,
    so a draft whose post failed was marked used and dropped out of every
    drafts list. Marking now requires the tool's own confirmation.
    """
    if not isinstance(result, dict) or result.get("is_error"):
        return None
    try:
        payload = json.loads(str(result.get("content") or ""))
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    if payload.get("posted") is False or payload.get("scheduled") is False:
        return None
    return str(payload.get("tweet_id") or payload.get("id") or payload.get("post_id") or "")


def mark_proposals_posted(
    tool_calls: list[Any],
    results: list[Any],
    tenant_id: str | None = None,
) -> int:
    """S1-3 audit trail: mark the drafts consumed by SUCCESSFUL posting calls.

    Marks exactly the item each call named (``proposal_id`` is an item id —
    the commitment gate refuses a multi-item ref), with the tool that used it
    and the resulting tweet or booking id. The set stays listed until its
    last item is used, and is kept for audit afterwards, never deleted. A
    failed or refused post marks nothing, so the draft stays available for a
    retry. Returns the number of items marked (0 when nothing matched or the
    store is unavailable — marking must never break turn delivery).
    """
    try:
        from kazma_core.agent.artifacts import get_artifact_store
        from kazma_core.safety.commitment.authorize import (
            _PROPOSAL_REQUIRED_TOOLS as _POST_TOOLS,
        )

        by_id = {
            str(r.get("tool_call_id")): r
            for r in results
            if isinstance(r, dict)
        }
        store = get_artifact_store()
        marked = 0
        for tc in tool_calls or []:
            if not isinstance(tc, dict) or tc.get("name") not in _POST_TOOLS:
                continue
            used_ref = _confirmed_publish_ref(by_id.get(str(tc.get("id") or "")) or {})
            if used_ref is None:
                continue
            ref = str((tc.get("arguments") or {}).get("proposal_id") or "").strip()
            if ref:
                marked += store.proposal_posted(
                    ref,
                    tenant_id=tenant_id or None,
                    via=str(tc.get("name") or ""),
                    used_ref=used_ref,
                )
        return marked
    except Exception:
        logger.debug("[ToolWorker] proposal_posted marking skipped", exc_info=True)
        return 0


def _tc_is_git_write(tc: "PendingToolCall") -> bool:
    """A git WRITE (commit/push/reset/checkout --/…) must always require an
    approval card — even under YOLO. Blast-radius rule from the 2026-08-27
    incident: a misread intent ("proceed with next") must cost a
    confirmation dialog, never a repo mutation. Read-only git (status/log/
    diff) is exempt. Also honored by the swarm/IDE registry path via the
    same kazma_core.agent.task_ledger.is_git_write_command predicate."""
    try:
        if str(tc.get("name", "")) not in ("exec", "shell_exec", "run_command"):
            return False
        args = tc.get("arguments") or {}
        cmd = str(args.get("command") or args.get("cmd") or "")
        if not cmd:
            return False
        from kazma_core.agent.task_ledger import is_git_write_command

        return is_git_write_command(cmd)
    except Exception:
        return False


def _reasons(tc: PendingToolCall, *, repeat: Any = None, unread: bool = False, fetch_host: str = "",
             tainted: bool = False, floor: str = "") -> list[dict[str, Any]]:
    """Why *tc* asks a card, each the note its card says it with
    (``safety.card_notes.REASON_CODES``), in the order the card says them:
    it may repeat an earlier action outside (*repeat*, the receipts'
    ``Repeat``), or whether it does could not be read (*unread*); it fetches
    a host nobody named after outside text (*fetch_host*); the turn's memory
    quotes outside text (*tainted*); it is a git write; the approval floor
    asks (*floor*: ``hitl.approval_need_reason``'s code). ``[]``: no reason.
    Each is the decision's own answer, never a second copy of its rule."""
    out: list[dict[str, Any]] = []
    if repeat is not None:
        out.append(repeat.note())
    if unread:
        out.append({"code": "repeat_unread"})
    if fetch_host:
        out.append({"code": "outside_fetch", "host": fetch_host, "tool": str(tc.get("name") or "")})
    if tainted:
        out.append({"code": "outside_memory"})
    if _tc_is_git_write(tc):
        out.append({"code": "git_write"})
    if floor:
        out.append({"code": floor})
    return out


#: How many times a forget by text's card is shown again when the memory
#: changed between the card and its approval.
_FORGET_ASKS_AGAIN = 3


async def _forget_card_note(tc: Any) -> dict[str, Any] | None:
    """What a forget by text would forget, before it is approved: every form
    with its count and references to its examples, and the fingerprint an
    approval approves (``memory.forget_by_text``). None when it cannot be
    read: the card goes on without it, and the tool then forgets nothing."""
    from kazma_core.memory.forget import forget_mentions_note
    from kazma_core.safety.hitl import get_current_tenant_id

    try:
        return await asyncio.to_thread(  # the memory database
            forget_mentions_note, tc.get("arguments") or {}, tenant_id=get_current_tenant_id())
    except (RuntimeError, ValueError, OSError, sqlite3.Error):
        # No space bound, the members unreadable, the file gone.
        logger.warning("[hitl] could not preview a forget by text for its card", exc_info=True)
        return None


def _forget_changed(approval: Any, fingerprints: dict[str, str]) -> bool:
    """Whether a forget by text in this batch reaches other rows (or forms)
    than the card the person approved: the fingerprint the resume carries
    (``commitment.resume``, from the card) against the one made now."""
    if not fingerprints:
        return False
    shown = approval.get("forget_fp") if isinstance(approval, dict) else None
    shown = shown if isinstance(shown, dict) else {}
    return any(str(shown.get(call) or "") != fp for call, fp in fingerprints.items())


def _approved_forget(tc: Any, approval: Any) -> Any:
    """Within: the fingerprint approved for this forget by text
    (``forget.APPROVED_FORGET``, read by the tool); nothing for another call."""
    if str(tc.get("name") or "") != "memory_forget_mentions":
        return contextlib.nullcontext()
    from kazma_core.memory.forget import APPROVED_FORGET

    shown = approval.get("forget_fp") if isinstance(approval, dict) else None
    approved = str((shown or {}).get(str(tc.get("id") or "")) or "") if isinstance(shown, dict) else ""

    @contextlib.contextmanager
    def bound() -> Any:
        token = APPROVED_FORGET.set(approved or None)
        try:
            yield
        finally:
            APPROVED_FORGET.reset(token)

    return bound()


# ── An answered card decides the calls it showed ──────────────────────────
#
# A resume runs the step again from its start, and LangGraph hands the
# person's answer to the step's next interrupt(). The step used to classify
# its calls again first: a standing approval made while the card waited (a
# /yolo in that chat, an "allow this tool" answer naming other calls of the
# card) moved the call to the calls that run unasked, interrupt() was never
# reached, and a Deny -- or the watchdog's expiry -- was never read: the call
# ran and the record said "denied" (2026-12). The answer is read first now,
# and it decides every call its card showed.


def _card_answer(asked: int) -> dict[str, Any] | None:
    """The answer a person gave to this step's approval card, when the step
    runs again to carry it out; None on a first run, outside a graph run, or
    when what waits is not a security card's answer (a semantic choice).

    Read without taking it: the ``interrupt()`` below takes it. *asked* is
    how many interrupts this run of the step has made before (the semantic
    gate's): the answer for the next one is LangGraph's resume value at that
    index, or the one sent unkeyed.
    """
    try:
        from langgraph.config import get_config

        configurable = get_config().get("configurable") or {}
    except RuntimeError:  # not inside a graph run
        return None
    try:
        from langgraph._internal._constants import CONFIG_KEY_SCRATCHPAD as _PAD_KEY
    except ImportError:  # pragma: no cover - the key's name in langgraph 1.x
        _PAD_KEY = "__pregel_scratchpad"  # noqa: N806 - LangGraph's constant
    pad = configurable.get(_PAD_KEY)
    if pad is None:
        return None
    resumed = list(getattr(pad, "resume", None) or [])
    if asked < len(resumed):
        value = resumed[asked]
    else:
        peek = getattr(pad, "get_null_resume", None)
        value = peek(False) if callable(peek) else None
    return value if isinstance(value, dict) and "approved" in value else None


def _calls_answered(answer: dict[str, Any] | None) -> set[str] | None:
    """The call ids the answered card showed (``commitment.resume`` carries
    them from the card); None when the answer does not name them (an older
    build's, a resume built by hand), and the floor decides which calls the
    card held."""
    calls = answer.get("calls") if isinstance(answer, dict) else None
    if not isinstance(calls, list) or not calls:
        return None
    return {str(c) for c in calls if str(c or "")}


def _not_on_the_card(tc: PendingToolCall) -> ToolResult:
    """A call that asks now but was not on the card the person answered:
    the answer is not about it, so nothing runs and the model may ask."""
    return ToolResult(
        tool_call_id=str(tc.get("id") or ""),
        name=str(tc.get("name") or ""),
        content=(
            f"Tool '{tc.get('name')}' was not on the approval card the user answered, so it was "
            "not run. Call it again and the user will be asked about it."
        ),
        is_error=True,
        duration_ms=0.0,
        outcome="policy",
        refused=True,
    )


def _can_pause() -> bool:
    """Whether this graph run can pause on a card and be resumed: it runs
    under a checkpointer. A child graph or a run with none cannot, and a
    card raised there would never be answered (§7 A, audit F9)."""
    try:
        from langgraph.config import get_config

        configurable = get_config().get("configurable") or {}
    except RuntimeError:  # not inside a graph run
        return False
    try:
        from langgraph._internal._constants import CONFIG_KEY_CHECKPOINTER as _CHECKPOINTER_KEY
    except ImportError:  # pragma: no cover - the key's name in langgraph 1.x
        _CHECKPOINTER_KEY = "__pregel_checkpointer"  # noqa: N806 - LangGraph's constant
    return configurable.get(_CHECKPOINTER_KEY) is not None


def _repeat_card(calls: list[PendingToolCall], repeats: dict[str, Any]) -> dict[str, Any] | None:
    """The repeat card's part of a card's payload: its answers, and the
    earlier receipts each of its calls might repeat, by call id
    (``effect_journal.Repeat``) -- the answer is recorded on those alone.
    None when no call on the card might repeat anything."""
    from kazma_core.agent.effect_journal import DONE_ANSWERS, UNKNOWN_ANSWERS

    on_card = {str(tc.get("id") or ""): repeats[str(tc.get("id") or "")] for tc in calls
               if str(tc.get("id") or "") in repeats}
    if not on_card:
        return None
    kind = "unknown" if any(r.kind == "unknown" for r in on_card.values()) else "done"
    return {"kind": kind, "answers": list(UNKNOWN_ANSWERS if kind == "unknown" else DONE_ANSWERS),
            "calls": {call: list(r.receipts) for call, r in on_card.items()}}


def _repeat_answer(approval: Any, allowed: bool) -> str | None:
    """The person's answer on a repeat card (``effect_journal.CARD_ANSWERS``)
    for a call it showed: the answer the card's surface sent, or "again"
    for its Approve; None for no answer -- an approval that expired, a card a
    new message superseded, a bare Deny. Only an answer is recorded."""
    from kazma_core.agent.effect_journal import CARD_ANSWERS

    if not isinstance(approval, dict) or approval.get("timed_out"):
        return None
    said = str(approval.get("effect_answer") or "")
    if said in CARD_ANSWERS:
        return None if said == "again" and not allowed else said
    return "again" if allowed else None


def _card_named(approval: Any, call: PendingToolCall) -> list[str]:
    """The earlier receipts the answered card showed for *call* (its
    ``effect_card``, carried by its answer: ``commitment.resume``); ``[]``
    when the card the person answered did not say it might repeat one."""
    answer = approval if isinstance(approval, dict) else {}
    named = ((answer.get("effect_card") or {}).get("calls") or {}).get(str(call.get("id") or ""))
    return [str(r) for r in named if r] if isinstance(named, list) else []


def _repeat_unshown(approval: Any, calls: list[PendingToolCall], repeats: dict[str, Any]) -> list[str]:
    """The calls that might repeat an earlier action (*repeats*, read now)
    whose answered card did not say so -- its receipts could not be read when
    it was shown. An answer to that card is never one about the repeat: the
    card is shown again as it is now (2026-12, the run-5 review)."""
    return [str(tc.get("id") or "") for tc in calls
            if str(tc.get("id") or "") in repeats and not _card_named(approval, tc)]


def _keep_repeat_answer(state: Any, call: PendingToolCall, repeat: Any, approval: Any, said: str) -> Any:
    """Record *said* on the receipts the answered card named for *call* --
    the card's own list, carried by its answer, and no other (a card that
    named none was asked again: :func:`_repeat_unshown`) -- as said by who
    pressed (``answered_by``, stamped by the server): an
    ``effect_journal.CardAnswer``, true when taken. Raises ``RepeatUnread``
    when the receipts cannot be read or written. Blocking."""
    from kazma_core.agent.effect_journal import CardAnswer, record_card_answer

    receipts = _card_named(approval, call)
    if not receipts:
        return CardAnswer(why="not_an_answer")
    answer = approval if isinstance(approval, dict) else {}
    return record_card_answer(state, dict(call), receipts, said, by=str(answer.get("answered_by") or ""))


#: How often a card whose answer did not see a repeat is shown again as it is now.
_REPEAT_ASKS_AGAIN = 2


def _repeat_not_asked(tc: PendingToolCall, *, unread: bool) -> ToolResult:
    """A call that might repeat an earlier action, never answered on a card
    that said so: its receipts could not be read (*unread*), or the card
    showing it again was not answered. Nothing was recorded and nothing ran;
    the person is asked when it is called again."""
    why = ("whether it repeats an earlier action could not be read just now" if unread else
           "the card that was answered did not show that it may repeat an earlier action")
    return ToolResult(
        tool_call_id=str(tc.get("id") or ""),
        name=str(tc.get("name") or ""),
        content=(f"Not run: {why}. Nothing was done. Call '{tc.get('name')}' again and the person is asked "
                 "on a card that says when the earlier one ran."),
        is_error=True,
        duration_ms=0.0,
        outcome="policy",
        refused=True,
    )


#: Why a repeat card's answer ran nothing, as the person's catalog words
#: (``task.repeat_answer.*``): by its real cause (the review-6 finding L2).
_ANSWER_WORDS = {
    "not_yours": "task.repeat_answer.not_yours",
    "identity_unavailable": "task.repeat_answer.unread",
    "unread": "task.repeat_answer.unread",
    "gone": "task.repeat_answer.forgotten",
}


def _repeat_answer_words(why: str, tool: str, user_text: str) -> str:
    """Why an answer to the repeat card about *tool* ran nothing, in the
    language of the message the turn answers (both when it says none)."""
    from kazma_core import language_lock
    from kazma_ui.i18n import t

    key = _ANSWER_WORDS.get(why, "task.repeat_answer.not_yours")
    return language_lock.in_their_language(user_text, t(key, "en", tool=tool), t(key, "ar", tool=tool))


def _answer_not_taken(tc: PendingToolCall, why: str, user_text: str) -> ToolResult:
    """A repeat card's answer that ran nothing, by its real cause: it came
    from someone whose call it is not (or who answers could not be read),
    the receipts could not be read or written, or what the card named was
    forgotten while it waited -- then a "no" or "skip" is kept as the call's
    own decision. Nothing ran; the person is asked again when it is called
    (the review-6 findings L2, L3). Blocking (the catalog)."""
    name = str(tc.get("name") or "")
    decided = why == "gone"
    return ToolResult(
        tool_call_id=str(tc.get("id") or ""),
        name=name,
        content=_repeat_answer_words(why, name, user_text),
        is_error=not decided,
        duration_ms=0.0,
        outcome="user_deny" if decided else "policy",
        refused=not decided,
    )


async def tool_worker_node(
    state: SupervisorState,
    *,
    tool_executor: Any,
    tracer: Any,
    hitl_config: dict[str, Any] | None = None,
    allow_interrupt: bool = True,
) -> dict[str, Any]:
    """Tool Worker node — executes pending tool calls (parallel fan-out).

    All pending tool calls are dispatched concurrently via asyncio.gather.
    Results are collected and appended as tool-role messages.

    HITL: If hitl_config is provided, danger-tier tools trigger an
    interrupt() before execution, pausing the graph until the user
    approves or denies via the /api/approve endpoint.
    """
    import asyncio

    from langgraph.types import interrupt

    from kazma_core.safety.hitl import approval_need_reason
    from kazma_core.spaces.daily_limits import hold_to_own_keys

    # A turn let in past its person's daily limit on their own key: a tool's
    # model call uses their own keys only too (Spaces S2-04).
    hold_to_own_keys(state)
    from kazma_core.safety.unasked import BY_YOLO, note_ran_without_asking

    from kazma_core.agent.task_runtime_config import task_runtime_enabled as _tw_rt_fn

    _tw_rt_on = await asyncio.to_thread(_tw_rt_fn)
    pending = state.get("tool_calls_pending", [])
    if not pending:
        logger.warning("[ToolWorker] No pending tool calls — routing back")
        return {"next_node": NodeName.SUPERVISOR}

    # ── Check Circuit Breaker ──────────────────────────────────────
    breaker_tripped = state.get("circuit_breaker_tripped", False) or (state.get("consecutive_tool_failures", 0) >= 3)
    if breaker_tripped:
        logger.warning("[ToolWorker] Circuit breaker is active! Bypassing all execution.")
        results = [
            ToolResult(
                tool_call_id=tc["id"],
                name=tc["name"],
                content="SYSTEM OVERRIDE: Tool blocked due to consecutive failures. Synthesize final answer now.",
                is_error=True,
                duration_ms=0.0,
            )
            for tc in pending
        ]
        # Build tool-role messages for the conversation
        messages = [_normalize_msg(m) for m in state.get("messages", [])]
        tool_messages = [
            {
                "role": "tool",
                "tool_call_id": tr["tool_call_id"],
                "content": tr["content"],
            }
            for tr in results
        ]
        _iter_now = int(state.get("iteration", 0) or 0)
        _ts_now = time.time()
        cumulative = dict(state.get("tool_results", {}))
        for tr in results:
            tr.setdefault("iteration", _iter_now)
            tr.setdefault("completed_at", _ts_now)
            cumulative[tr["tool_call_id"]] = tr

        return {
            "messages": messages + tool_messages,
            "tool_calls_pending": [],
            "tool_calls_done": list(results),
            "tool_results": cumulative,
            "consecutive_tool_failures": state.get("consecutive_tool_failures", 3),
            "circuit_breaker_tripped": True,
            "next_node": NodeName.RESPOND,
            **({"exit_cause": "breaker"} if _tw_rt_on else {}),
        }

    logger.info("[ToolWorker] Executing %d tool calls", len(pending))

    # ── Structural hard_constraints gate (defense in depth) ────────
    # Schema allowlist at supervisor is primary; YOLO cannot expand it —
    # any non-allowlisted tool is blocked here too.
    constraint_blocked_results: list[ToolResult] = []
    _hc_list = list(state.get("hard_constraints") or [])
    from kazma_core.agent.task_plan_tool import (
        reset_current_task_iteration,
        set_current_task_iteration,
    )

    _iter_tok = set_current_task_iteration(int(state.get("iteration", 0) or 0))
    try:
        from kazma_core.agent.turn_input import (
            is_tool_allowed_under_constraints,
            set_active_turn_context,
            reset_active_turn_context,
            bind_scratchpad_thread,
            reset_scratchpad_thread,
            drain_scratchpad_writes,
            should_quarantine_documents_search,
        )

        _turn_tok_tw = set_active_turn_context(
            active_goal=str(state.get("active_goal") or ""),
            active_attachments=list(state.get("active_attachments") or []),
            hard_constraints=_hc_list,
            intent_mode=str(state.get("intent_mode") or ""),
            quarantine_documents_search=should_quarantine_documents_search(
                intent_mode=str(state.get("intent_mode") or ""),
                hard_constraints=_hc_list,
                active_attachments=list(state.get("active_attachments") or []),
            ),
        )
        _sp_tok_tw = bind_scratchpad_thread(str(state.get("thread_id") or ""))
    except Exception:
        _turn_tok_tw = None
        _sp_tok_tw = None
        logger.debug("[ToolWorker] turn context bind skipped", exc_info=True)

    if _hc_list:
        try:
            from kazma_core.agent.turn_input import is_tool_allowed_under_constraints

            allowed: list[PendingToolCall] = []
            for tc in pending:
                name = str(tc.get("name") or "")
                # Spec section 13: when the long-task runtime is on, task_plan stays
                # allowed under read_only/audit_only so the model can record the plan
                # and TASK_CHECK can ask the read-only conflict question.
                if _tw_rt_on and name == "task_plan":
                    allowed.append(tc)
                    continue
                if not is_tool_allowed_under_constraints(name, _hc_list):
                    constraint_blocked_results.append(
                        ToolResult(
                            tool_call_id=tc["id"],
                            name=name,
                            content=(
                                f"BLOCKED by hard_constraints {_hc_list}: "
                                f"tool '{name}' is not on the audit_only allowlist. "
                                "YOLO cannot override this. Use read/inspect tools only."
                            ),
                            is_error=True,
                            duration_ms=0.0,
                        )
                    )
                else:
                    allowed.append(tc)
            if constraint_blocked_results:
                logger.warning(
                    "[ToolWorker] hard_constraints=%s blocked tools: %s",
                    _hc_list,
                    [r.get("name") for r in constraint_blocked_results],
                )
            pending = allowed
        except Exception:
            logger.debug("[ToolWorker] constraint filter skipped", exc_info=True)

    if not pending and constraint_blocked_results:
        _show_refused_steps(state, list(constraint_blocked_results))
        messages = [_normalize_msg(m) for m in state.get("messages", [])]
        tool_messages = [
            {
                "role": "tool",
                "tool_call_id": tr["tool_call_id"],
                "content": tr["content"],
            }
            for tr in constraint_blocked_results
        ]
        cumulative = dict(state.get("tool_results", {}))
        for tr in constraint_blocked_results:
            cumulative[tr["tool_call_id"]] = tr
        try:
            if _turn_tok_tw is not None:
                from kazma_core.agent.turn_input import reset_active_turn_context

                reset_active_turn_context(_turn_tok_tw)
            if _sp_tok_tw is not None:
                from kazma_core.agent.turn_input import reset_scratchpad_thread

                reset_scratchpad_thread(_sp_tok_tw)
        except Exception:
            pass
        return {
            "messages": messages + tool_messages,
            "tool_calls_pending": [],
            "tool_calls_done": list(constraint_blocked_results),
            "tool_results": cumulative,
            "next_node": NodeName.SUPERVISOR,
            "scratchpad": dict(state.get("scratchpad") or {}),
        }

    if not pending:
        logger.warning("[ToolWorker] No pending tool calls after filters — routing back")
        return {"next_node": NodeName.SUPERVISOR}

    # ── Bind session messages to the current async context ─────────
    # Tools such as export_session and context_info need access to the
    # current conversation messages, but the LLM does not pass them as
    # arguments.  We publish the state's messages into a ContextVar so
    # each concurrent graph invocation sees its own messages (no shared
    # module-global list).  The token restores the prior value on exit.
    from kazma_core.tools.export_session import (
        reset_current_session_messages,
        set_current_session_messages,
    )

    session_messages = [_normalize_msg(m) for m in state.get("messages", [])]
    _messages_token = set_current_session_messages(session_messages)
    # The model whose call asked for these tools (the name the reply's footer
    # shows), for a tool that tells the turn which model it is on
    # (runtime/running_model). context_info read the install's default and a
    # chat on a local model answered "deepseek-flash" (live 2026-12-02).
    from kazma_core.runtime.turn_model import bind_answered_model, reset_answered_model

    _answered_token = bind_answered_model(state.get("last_model"))
    # The running turn, for save_proposal's stamp and the outbound resolver:
    # a draft is never published in the turn that wrote it (2026-10-16).
    from kazma_core.safety.commitment.proposals import bind_turn, reset_turn

    _proposal_turn_token = bind_turn(state)

    # ── Bind YOLO/HITL thread id from checkpointed state ────────────
    # Transports (SSE/WS) set the ContextVar, but LangGraph node execution
    # (or a missing transport bind) can leave it empty. state.thread_id is
    # the durable identity used when enabling YOLO/tool grants — without
    # this fallback, YOLO Session behaves like Approve once forever.
    from kazma_core.safety.hitl import (
        get_current_thread_id,
        reset_current_thread_id,
        reset_current_tenant_id,
        set_current_thread_id,
        set_current_tenant_id,
    )

    _state_tid_token = None
    if not get_current_thread_id():
        _state_tid = state.get("thread_id")
        if _state_tid:
            _state_tid_token = set_current_thread_id(str(_state_tid))

    # Bind tenant_id into the ContextVar so stateless memory tools
    # (memory_search / memory_store) can read it without a state handle.
    _state_tenant_token = set_current_tenant_id(space_of_state(state))

    # ── Bind delivery target from the _gateway routing block ───────
    # Authoritative node-level bind (the reliable layer — see the note above
    # about transport-layer ContextVars not crossing into node execution).
    # `schedule_task` reads this so a reminder can route back to the chat it
    # was booked from, even after the SessionStore row is TTL-evicted.
    from kazma_core.tools.send_message import (
        get_current_delivery_target,
        is_valid_delivery_target,
        reset_current_delivery_target,
        reset_current_platform,
        resolve_delivery_target,
        set_current_delivery_target,
        set_current_platform,
    )

    _gw = state.get("_gateway") or {}
    # The conversation's platform, for tools that answer INTO it (send_file
    # and generate_image share into a web chat rather than the delivery
    # target, which a web turn points at the operator's Telegram).
    _platform_token = set_current_platform(
        str(_gw.get("platform") or "") if isinstance(_gw, dict) else ""
    )
    _delivery_token = None
    if not is_valid_delivery_target(get_current_delivery_target()):
        _delivery = _gw.get("delivery_target") if isinstance(_gw, dict) else None
        if not is_valid_delivery_target(_delivery):
            try:
                _delivery = await asyncio.to_thread(resolve_delivery_target)  # settings (audit 2026-10-26 AUD-111)
            except Exception:
                _delivery = None
        if is_valid_delivery_target(_delivery):
            _delivery_token = set_current_delivery_target(str(_delivery))

    # Phase 2.5: the semantic commitment gate is extracted to
    # _commitment_resolve_gate for SRP (policy != execution). Runs INSIDE
    # the try below: the gate can raise GraphInterrupt (clarify/confirm
    # card), and the finally must restore the session/thread/tenant/
    # delivery ContextVar binds on that path too — with the call outside
    # the try, every clarify/confirm interrupt leaked the binds.

    if hitl_config and hitl_config.get("auto_deny"):
        allow_interrupt = False

    try:
        from kazma_core.agent.turn_input import extract_latest_user_text

        pending, preflight_refused = await _refuse_unrunnable_calls(
            pending, truncated=state.get("_last_finish_reason") == "length",
            user_text=extract_latest_user_text(state.get("messages") or [], image_marker=False))
        _cut_twice = _severed_again(state, preflight_refused)
        if _cut_twice:
            state["turn_failed"] = True
            state["error_message"] = (
                f"⚠️ The model's '{_cut_twice}' call was cut off by its output limit "
                "twice in a row this turn, so it never ran. Ask for the work in "
                "smaller pieces, or raise the model's output limit (max tokens) in "
                "Settings > Providers & Connectors."
            )
            logger.warning("[ToolWorker] %s cut off twice by max_tokens — ending the turn", _cut_twice)
        # The gate loads constraint beliefs (SQLite) and authorizes each
        # semantic call against the settings and the stores: off the loop
        # (audit 2026-10-26 AUD-111). Its clarify card is LangGraph's
        # interrupt(), which reads the node's config from the context
        # to_thread copies -- the way a sync node's interrupt runs in a
        # worker thread -- and its GraphInterrupt propagates through the await.
        _asked = [0]  # the interrupts this run made before the approval card
        pending, semantic_blocked = await asyncio.to_thread(
            _commitment_resolve_gate, state, pending, allow_interrupt=allow_interrupt, asked=_asked
        )
        semantic_blocked = [*preflight_refused, *semantic_blocked]

        # ── HITL: separate safe and danger tools ──────────────────────
        safe_tools: list[PendingToolCall] = []
        danger_tools: list[PendingToolCall] = []
        # Why each call the card holds asks, by call id: the card says it
        # (safety.card_notes.REASON_CODES; the owner, 2026-12-18: a card that
        # said only "generate_image · Approve" read as random). A call joins
        # the card only through _ask, with its reasons
        # (tests/test_approval_card_says_why.py holds every place to it).
        _why: dict[str, list[dict[str, Any]]] = {}

        def _ask(tc: PendingToolCall, reasons: list[dict[str, Any]]) -> None:
            if not reasons:
                # Never a call run unasked for it: carded all the same, and said.
                logger.error("[ToolWorker] %s is carded with no reason to show", tc.get("name"))
            danger_tools.append(tc)
            _why[str(tc.get("id") or "")] = list(reasons)

        # The graph is the HITL authority for the calls it classifies here:
        # each runs with ``_graph_hitl_gate_ctx`` bound to that one call
        # (``_exec_one``), so LocalToolRegistry.execute() skips the redundant
        # SwarmMessageBus safety.check() (mechanism B) for it and for nothing
        # else. A step-wide flag reached the work a call started (SW-S01:
        # dispatch_swarm's worker ran danger tools with no card anywhere).
        # Live-read HITL policy when this graph was compiled WITH a gate
        # (audit M-3). A compile-time None still means "this path has no
        # HITL" (child graphs without a checkpointer). Do not invent a gate
        # on those paths. When a snapshot was passed, Settings changes to
        # enabled / require_approval_for apply this turn.
        if hitl_config is not None:
            try:
                from kazma_core.safety.hitl import get_hitl_config as _live_hitl

                # A settings-store read (Postgres on a shared store): in a
                # thread, once per tool call, never on the loop.
                _live = await asyncio.to_thread(_live_hitl, {})
                if isinstance(_live, dict) and _live:
                    # Merge, never replace: the live store owns the POLICY
                    # keys (enabled / require_approval_for / timeouts — a
                    # Settings change applies this turn, audit M-3), but
                    # compile-time-only keys must survive — the old full
                    # replace silently stripped child-graph ``auto_deny``
                    # (§7A), re-opening the unresumable-interrupt class on
                    # checkpointer-less graphs that audit F9 closed
                    # (2026-09-02, caught by TestToolWorkerUnbackedGate).
                    hitl_config = {
                        **_live,
                        **{
                            k: v
                            for k, v in hitl_config.items()
                            if k not in _live
                        },
                    }
            except Exception:
                logger.debug("[ToolWorker] live HITL config read failed", exc_info=True)

        # Truthiness fix (audit F9): ``{"enabled": False}`` is a truthy dict
        # but a DISABLED gate. Treating it as active (a) set the gate
        # ContextVar, suppressing the registry-level SwarmMessageBus gate
        # with no graph gate actually backing the turn, and (b) still routed
        # ALWAYS_HITL_TOOLS into interrupt() — which kills checkpointer-less
        # child graphs. A disabled config must behave exactly like None:
        # no ContextVar, ALWAYS_HITL_TOOLS-only danger split.
        _hitl_active = bool(hitl_config) and bool(hitl_config.get("enabled", True))
        # A fetch after outside text asks when the user's message and this
        # turn's search results named neither its host
        # (safety.outside_text_fetch). Keyed by call id: the card names it.
        from kazma_core.safety.outside_text_fetch import (
            OutsideText,
            fetch_needs_card,
            memory_taint_asks,
            turn_scope,
        )

        _seen = OutsideText.from_state(state.get("outside_text"))
        _user_text = _last_user_text(state)
        # After outside-sourced memory (a recalled page, file or forward),
        # every call with an effect asks on the human's channel, YOLO and
        # standing grants included, one time only (the memory poisoning fix,
        # 2026-12-01): handled as an always-ask call below.
        _tainted: set[str] = {
            str(tc.get("id") or "") for tc in pending
            if memory_taint_asks(tc["name"], tc.get("arguments") or {}, _seen, _user_text)
        }

        # A call that might repeat an outside action done (or perhaps done)
        # earlier: the person is asked on a card bound to the earlier receipts,
        # approvals on or off, YOLO or not (effect_journal.repeat_of, §30 G).
        # One whose receipts could not be read is never run or approved as an
        # ordinary call: it is carded, and asked again once they can be read.
        _repeat: dict[str, Any] = {}
        _unread: set[str] = set()

        def _always_asks(tc: PendingToolCall) -> bool:
            from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS as _ALWAYS

            return (tc["name"] in _ALWAYS or _tc_is_git_write(tc) or str(tc.get("id") or "") in _tainted
                    or str(tc.get("id") or "") in _repeat or str(tc.get("id") or "") in _unread)

        # A card this step showed, answered: its answer decides every call
        # the card showed, before -- and whatever -- the classification below
        # says now (a standing approval made while it waited never answers
        # it; 2026-12). The calls are the ones the answer names
        # (``commitment.resume``), else every call the floor cards.
        _answer = _card_answer(_asked[0]) if hitl_config is not None and allow_interrupt else None
        _named = _calls_answered(_answer)
        # Kazma never decides whether such a call repeats something: the card
        # asks. Where no card can pause the graph (a child graph, one with no
        # checkpointer), the receipts hold the call unrun and unsettled.
        if allow_interrupt and hitl_config is not None and _can_pause():
            from kazma_core.agent.effect_journal import RepeatUnread, repeat_of

            def _repeats() -> tuple[dict[str, Any], set[str]]:
                found: dict[str, Any] = {}
                unread: set[str] = set()
                for tc in pending:
                    try:
                        earlier = repeat_of(state, tc, tc.get("arguments") or {})
                    except RepeatUnread:
                        unread.add(str(tc.get("id") or ""))
                        continue
                    if earlier is not None:
                        found[str(tc.get("id") or "")] = earlier
                return found, unread

            _found, _unread_now = await asyncio.to_thread(_repeats)  # the receipts and the plan
            _repeat.update(_found)
            _unread.update(_unread_now)
        _on_card: set[str] = set()
        if _answer is not None and _named is not None:
            _on_card = {str(tc.get("id") or "") for tc in pending} & _named
        elif _answer is not None:
            from kazma_core.safety.hitl import approval_floor

            def _floor() -> set[str]:
                return {
                    str(tc.get("id") or "") for tc in pending
                    if _always_asks(tc) or approval_floor(tc["name"], hitl_config or {})
                    or fetch_needs_card(tc["name"], tc.get("arguments") or {}, _seen, _user_text)
                    or str(tc.get("id") or "") in _repeat
                }

            _on_card = await asyncio.to_thread(_floor)  # settings reads

        # What this step's calls were written after: a task a call starts
        # (a sub-agent, a swarm task, a scheduled task) carries it.
        _turn_seen = _seen.copy()
        if _hitl_active:
            from kazma_core.safety.hitl import standing_approval

            def _split() -> list[tuple[str, str | None, str, str | None]]:
                out = []
                for tc in pending:
                    floor, unasked_by = approval_need_reason(tc["name"], hitl_config)
                    # Named on a card the floor shows too (each reason is
                    # said); a standing approval skips only a fetch's own card.
                    host = fetch_needs_card(tc["name"], tc.get("arguments") or {}, _seen, _user_text)
                    host_by = standing_approval(get_current_thread_id(), tc["name"]) if host and not floor else None
                    out.append((floor, unasked_by, host, host_by))
                return out

            # The approval floor and the tool grants are settings reads (audit 2026-10-26 AUD-111).
            _needs_card = await asyncio.to_thread(_split)
            for tc, (_floor_why, _unasked_by, _host, _host_by) in zip(pending, _needs_card):
                _cid = str(tc.get("id") or "")
                _now = _reasons(tc, repeat=_repeat.get(_cid), unread=_cid in _unread,
                                fetch_host=_host if (_floor_why or not _host_by) else "",
                                tainted=_cid in _tainted, floor=_floor_why)
                if _now:
                    _ask(tc, _now)
                elif _cid in _on_card:
                    _ask(tc, [{"code": "answered_card"}])
                else:
                    safe_tools.append(tc)
                    # A call a standing approval let skip its card says so
                    # here; the registry's bus check is skipped for it. An
                    # MCP call is said by the MCP gate, which checks again.
                    _by = _unasked_by or _host_by
                    if _by and not str(tc["name"]).startswith("mcp__"):
                        note_ran_without_asking(
                            tc["name"], get_current_thread_id() or str(state.get("thread_id") or ""),
                            _by,
                        )
        else:
            from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS as _ALWAYS_NOW

            for tc in pending:
                # What asks with no gate on (_always_asks), each said.
                _cid = str(tc.get("id") or "")
                _now = _reasons(tc, repeat=_repeat.get(_cid), unread=_cid in _unread, tainted=_cid in _tainted,
                                floor="always_ask" if tc["name"] in _ALWAYS_NOW else "")
                if _now:
                    _ask(tc, _now)
                elif _cid in _on_card:
                    _ask(tc, [{"code": "answered_card"}])
                else:
                    safe_tools.append(tc)
        if _named is not None:
            # A call that asks now but was not on the answered card: the
            # answer is not about it (an Approve never covers a call it did
            # not show). Refused; called again, it gets its own card.
            semantic_blocked.extend(
                _not_on_the_card(tc) for tc in danger_tools if str(tc.get("id") or "") not in _on_card)
            danger_tools = [tc for tc in danger_tools if str(tc.get("id") or "") in _on_card]

        # The person's answers for this step's calls whose effect is unknown
        # (agent.unknown_outcome): the turn ends on them, one per call.
        _unknown_answers: list[str] = []

        async def _exec_one(tc: PendingToolCall) -> ToolResult:
            start = time.monotonic()
            _args = tc.get("arguments") or {}
            # Truncated-response guard: the provider cut the completion at
            # max_tokens (finish_reason="length"), severing the tool-call
            # JSON mid-string. The args arrive as {"raw": "<partial…"} or
            # empty. Don't execute — tell the model exactly what happened and
            # how to recover (smaller chunks), or it will retry the identical
            # oversized call until the circuit breaker trips.
            if _severed_by_truncation(tc, state.get("_last_finish_reason") == "length"):
                result = {"content": _severed_call_message(tc["name"]), "is_error": True}
                duration_ms = (time.monotonic() - start) * 1000
                tracer.trace_tool_execution(
                    tool_name=tc["name"],
                    input_data=tc["arguments"],
                    output_data=result,
                    duration_ms=duration_ms,
                    success=False,
                )
                logger.warning(
                    "[ToolWorker] %s skipped — arguments truncated by max_tokens", tc["name"]
                )
                return ToolResult(
                    tool_call_id=tc["id"],
                    name=tc["name"],
                    content=result["content"],
                    is_error=True,
                    duration_ms=duration_ms,
                    refused=True,
                )

            # Document-generation guard: a PDF, Word file, workbook or deck
            # built by hand in code goes to Kazma's generator for that format
            # instead, BEFORE it runs (kazma_core.agent.raw_document_guard).
            _doc_hint = raw_document_refusal(str(tc["name"]), _args)
            if _doc_hint:
                _dur = (time.monotonic() - start) * 1000
                return ToolResult(
                    tool_call_id=tc["id"],
                    name=tc["name"],
                    content=_doc_hint,
                    is_error=True,
                    duration_ms=_dur,
                    refused=True,
                )
            # Per-tool wall-clock timeout (audit B: fault isolation). A hung
            # tool (deadlocked MCP server, wedged subprocess) previously
            # blocked the whole turn until the outer KAZMA_TURN_TIMEOUT
            # fired. Bound each call individually; a timeout is returned as
            # a HARD tool error so the loop breaker can trip after repeated
            # hangs. Config: ConfigStore agent.tool_timeout_seconds or
            # KAZMA_TOOL_TIMEOUT_SECONDS (default 120s; <=0 disables).
            _tool_timeout = await asyncio.to_thread(_resolve_tool_timeout, tc["name"])  # a settings read (audit 2026-10-26 AUD-111)
            # Phase 0 instrumentation (Commitment Layer): log every tool
            # execution with its side-effect tier + an args digest so mutator
            # traffic is observable before authorize_effect lands (Phase 1/2).
            # Interim tier detection reuses the existing TOOL_TIERS taxonomy
            # (safety.hitl.get_tool_tier); the unified side_effects.py registry
            # (plan §5) replaces this lookup in Phase 1.
            try:
                from kazma_core.safety.hitl import get_tool_tier

                _tier = get_tool_tier(tc["name"])
            except Exception:
                _tier = "unknown"
            from kazma_core.observability.log_words import args_for_log

            logger.info(
                "[ToolWorker] exec name=%s tier=%s args=%s",
                tc["name"], _tier, args_for_log(_args, _summarize_args_for_hitl(_args)),
            )
            # Workbench activity. LangGraph emits no on_tool_* for this
            # worker (it calls the registry directly, not a LangChain tool
            # runnable), so both transports had no producer for tool rows —
            # a finished turn's stored activity carried gate rows and
            # nothing else. emit_tool_activity injects the SAME event both
            # mouths already consume; see llm_stream.emit_tool_activity.
            # Never raises, and never gates execution.
            _activity = None
            try:
                from kazma_core.llm_stream import emit_tool_activity as _activity

                _activity(
                    "start",
                    tc["name"],
                    call_id=str(tc.get("id") or ""),
                    inputs=_args,
                    thread_id=str(state.get("thread_id") or ""),
                )
            except Exception:
                _activity = None
            try:
                from kazma_core.agent.supervisor_watchdog import heartbeat_ticker
                from kazma_core.agent.tool_registry import _graph_hitl_gate_ctx, call_authority
                from kazma_core.bounded_cancel import wait_for_bounded

                # A task this call starts (a sub-agent, a swarm task, a
                # scheduled task) carries what the turn had read
                # (safety.outside_text_fetch.delegation_state).
                _graph_authority = (
                    call_authority(
                        _graph_hitl_gate_ctx,
                        tc["name"],
                        _args,
                        str(tc.get("id") or ""),
                    )
                    if _hitl_active
                    else contextlib.nullcontext()
                )
                with _graph_authority, turn_scope(_turn_seen, _user_text):
                    async with heartbeat_ticker(
                        str(state.get("thread_id") or ""),
                        f"tool:{tc['name']}",
                        deadline_s=_tool_timeout,
                    ):
                        if _tool_timeout and _tool_timeout > 0:
                            result = await wait_for_bounded(
                                execute_effect(tool_executor, state, tc, _args),
                                timeout=_tool_timeout,
                                what=f"tool {tc['name']}",
                            )
                        else:
                            result = await execute_effect(tool_executor, state, tc, _args)
            except (EffectUncertain, asyncio.TimeoutError) as exc:
                duration_ms = (time.monotonic() - start) * 1000
                uncertain_effect = isinstance(exc, EffectUncertain)
                if not uncertain_effect and state.get("created_at") and state.get("thread_id"):
                    from kazma_core.safety.side_effects import is_read_only

                    uncertain_effect = not is_read_only(tc["name"])
                if uncertain_effect:
                    # The record keeps the note (it says the call must not be
                    # repeated); the person is told plainly, in their own
                    # language, what was tried, what may or may not have
                    # happened and how to check (agent.unknown_outcome,
                    # 2026-12: the turn ended on the English note alone).
                    from kazma_core.agent.unknown_outcome import unknown_outcome_answer

                    state["turn_failed"] = True
                    _reason = ""
                    if isinstance(exc, EffectUncertain):
                        _note = f"⚠️ {tc['name']}: {exc}"
                        _kind, _reason = exc.kind, exc.reason
                    else:
                        from kazma_core.agent.effect_journal import unknown_effect_note

                        _note = f"⚠️ Tool '{tc['name']}': " + unknown_effect_note("timeout")
                        _kind = "timeout"
                    from kazma_core.agent.effect_journal import running_step_kind

                    def _said_unknown(_tool: str = tc["name"], _a: Any = _args, _k: str = _kind,
                                      _r: str = _reason) -> str:
                        # Reach is judged with the plan step the call serves
                        # (a command of an external step acts outside).
                        return unknown_outcome_answer(_tool, _a, _k, user_text=_user_text, reason=_r,
                                                      step_kind=running_step_kind(state))

                    _unknown_answers.append(await asyncio.to_thread(_said_unknown))  # the catalog, the plan
                    state["error_message"] = "\n\n".join(_unknown_answers)
                    logger.error("[ToolWorker] effect withheld for %s: %s", tc["name"], _note)
                else:
                    logger.error(
                        "[ToolWorker] %s timed out after %.0fs — returning tool error",
                        tc["name"], _tool_timeout,
                    )
                tracer.trace_tool_execution(
                    tool_name=tc["name"],
                    input_data=tc["arguments"],
                    output_data={"error": "effect_uncertain" if uncertain_effect else "timeout"},
                    duration_ms=duration_ms,
                    success=False,
                )
                if _activity is not None:
                    try:
                        _activity(
                            "end",
                            tc["name"],
                            call_id=str(tc.get("id") or ""),
                            error=_note if uncertain_effect else f"timed out after {_tool_timeout:.0f}s",
                            thread_id=str(state.get("thread_id") or ""),
                        )
                    except Exception:
                        pass
                return ToolResult(
                    tool_call_id=tc["id"],
                    name=tc["name"],
                    content=(
                        _note if uncertain_effect else
                        f"Error: Tool '{tc['name']}' timed out after "
                        f"{_tool_timeout:.0f}s and was aborted. Do NOT retry the "
                        "same call unchanged — narrow the request (smaller scope, "
                        "fewer results) or pick a different tool."
                    ),
                    is_error=True,
                    duration_ms=duration_ms,
                    outcome="terminal" if uncertain_effect else "error",
                )
            duration_ms = (time.monotonic() - start) * 1000

            tracer.trace_tool_execution(
                tool_name=tc["name"],
                input_data=tc["arguments"],
                output_data=result,
                duration_ms=duration_ms,
                success=not result.get("is_error", False),
            )

            logger.info(
                "[ToolWorker] %s → %.0fms (error=%s)",
                tc["name"],
                duration_ms,
                result.get("is_error", False),
            )

            if _activity is not None:
                try:
                    _activity(
                        "end",
                        tc["name"],
                        call_id=str(tc.get("id") or ""),
                        result=str(result.get("content") or "")[:2000],
                        error=(
                            str(result.get("content") or "error")[:500]
                            if result.get("is_error")
                            else ""
                        ),
                        thread_id=str(state.get("thread_id") or ""),
                    )
                except Exception:
                    pass

            # ── Truncation middleware ──────────────────────────────────
            raw_content = result.get("content", "")
            content = truncate_tool_result(raw_content, tool_name=tc.get("name"))
            if len(content) != len(raw_content):
                logger.info(
                    "[ToolWorker] Truncated result from %s (%d → %d chars)", tc["name"], len(raw_content), len(content)
                )

            final = ToolResult(
                tool_call_id=tc["id"],
                name=tc["name"],
                content=content,
                is_error=result.get("is_error", False),
                duration_ms=duration_ms,
            )
            # Refused before anything ran (the registry says so): the loop
            # breaker counts it apart from tool failures (plan D1). Never
            # for a call whose effects are unknown.
            if result.get("refused") and not result.get("effect_uncertain"):
                final["refused"] = True
            if result.get("not_run"):
                # Held by its receipts (effect_journal): it did nothing, so it
                # proves no plan step.
                final["outcome"] = "policy"
            return final

        def _denied_result(tc: PendingToolCall, answer: Any = None) -> ToolResult:
            """The result of a call the approval did not let through.

            An approval that expired unanswered is not a refusal: live
            2026-10-18 the watchdog's timeout reached the model as "denied
            by user", the model told the owner they had refused (they had
            not seen the card), and went on to ask for another approval
            nobody was there to give. A timeout says what happened, carries
            the watchdog's instruction and ends the round (``terminal``).
            It also says the card is closed: live 2026-10-20 the model told
            the owner to "approve the pending card" after it had expired.
            """
            if isinstance(answer, dict) and answer.get("timed_out"):
                reason = str(answer.get("reason") or "").strip()
                return ToolResult(
                    tool_call_id=tc["id"],
                    name=tc["name"],
                    content=(
                        f"Approval for tool '{tc['name']}' expired unanswered. "
                        "Nothing was run; the user did not decide. The card is "
                        "closed: nothing is pending and it can no longer be "
                        "approved; to run it, the user asks again."
                        + (f" {reason}" if reason else "")
                    ),
                    is_error=True,
                    duration_ms=0,
                    outcome="terminal",
                )
            return ToolResult(
                tool_call_id=tc["id"],
                name=tc["name"],
                content=f"Tool '{tc['name']}' denied by user. Operation not executed.",
                is_error=True,
                duration_ms=0,
            )

        # ── HITL: one combined interrupt for the whole danger batch ──
        # (stops N-click floods when the model emits several danger tools
        # in one turn). Scope grants (tool/yolo) are applied by /api/approve
        # *before* resume so later turns skip the gate entirely.
        approved = False
        approved_ids = None
        approval: Any = None
        approval_tools = list(danger_tools)
        approval_mode = "policy"
        # Bound here (not at the safe-tool section below) because the
        # auto_deny block appends deny ToolResults before that section runs.
        results: list[ToolResult] = []
        # Sub-agent auto_deny policy (AGENTS.md §7A): spawned child graphs are
        # built with checkpointer=None, so LangGraph interrupt() cannot persist
        # a pause and the external approval-timeout watcher doesn't cover the
        # ephemeral child thread_ids — the documented "1s auto-deny" never
        # fired, and _graph_hitl_gate_ctx skipped the SwarmMessageBus gate,
        # leaving child danger tools ungated/broken (audit finding). Deny them
        # directly here instead of routing through the non-functional
        # interrupt() path.
        if danger_tools and hitl_config and hitl_config.get("auto_deny"):
            for tc in danger_tools:
                results.append(ToolResult(
                    tool_call_id=str(tc.get("id") or ""),
                    name=tc["name"],
                    content=(
                        f"Tool '{tc['name']}' is a danger tool and was auto-denied "
                        "(this graph runs with auto_deny HITL — it cannot pause "
                        "for human approval)."
                    ),
                    is_error=True,
                    duration_ms=0.0,
                    outcome="hard",
                ))
            _record_terminal("auto_denied")
            danger_tools = []

        # ALWAYS_HITL_TOOLS fail-closed (audit F9): with no ACTIVE gate
        # (hitl_config None or {"enabled": False}) the danger batch above can
        # only contain ALWAYS_HITL_TOOLS. interrupt() is not an option here —
        # the checkpointer is not determinable at this point, and graphs
        # without one (checkpointer-less children, streaming/voice) can
        # never resume the pause. Deny with a clear actionable error
        # instead of minting an unresumable interrupt.
        #
        # A YOLO window is not such a gate: the live config says the gate is
        # off for the thread (``yolo``), the graph still has it, and an
        # always-ask tool shows its card there (the YOLO re-check below), as
        # it would without YOLO. It was refused here as a disabled gate,
        # telling the model to "re-enable safety.hitl.enabled" (2026-11-01).
        _yolo_window = bool(hitl_config) and bool(hitl_config.get("yolo"))
        # An answered card's calls are decided by the answer, even when the
        # gate was turned off while it waited.
        if danger_tools and not (_hitl_active or _yolo_window or _answer is not None):
            # A repeat card is shown whatever the gate says (it can pause:
            # _repeat is empty where it cannot).
            for tc in danger_tools:
                if str(tc.get("id") or "") in _repeat or str(tc.get("id") or "") in _unread:
                    continue
                results.append(ToolResult(
                    tool_call_id=str(tc.get("id") or ""),
                    name=tc["name"],
                    content=(
                        _TAINTED_NO_GATE.format(tool=tc["name"])
                        if str(tc.get("id") or "") in _tainted else
                        f"Tool '{tc['name']}' always requires explicit human "
                        "approval, but the HITL approval gate is disabled on "
                        "this graph — the call was DENIED, not executed. "
                        "Re-enable safety.hitl.enabled to use this tool."
                    ),
                    is_error=True,
                    duration_ms=0.0,
                    outcome="hard",
                ))
            danger_tools = [tc for tc in danger_tools
                            if str(tc.get("id") or "") in _repeat or str(tc.get("id") or "") in _unread]

        if danger_tools:
            from kazma_core.safety.github_follow import approval_text

            tools_payload = []
            _message_note: str | None = None
            for tc in danger_tools:
                _args = tc.get("arguments") or {}
                item = {"id": tc.get("id"), "name": tc["name"], "args": _args}
                _lines = approval_text(str(tc.get("name") or ""), _args)
                if not _lines:
                    # An irreversible X call whose arguments are only an id.
                    # The records are SQLite and the one read is the network:
                    # off the loop (2026-12-07: the card showed the id alone).
                    from kazma_core.x_api.irreversible_card import describe_x_card

                    _lines = await asyncio.to_thread(
                        describe_x_card, str(tc.get("name") or ""), _args)
                if _lines:
                    item["login_lines"] = _lines
                tools_payload.append(item)
            if len(danger_tools) == 1:
                tc0 = danger_tools[0]
                _call_line, _call_note = await asyncio.to_thread(  # the card's notes read settings (audit 2026-10-26 AUD-111)
                    _hitl_message_parts, tc0["name"], tc0.get("arguments") or {}
                )
                message = f"{_call_line}\n{_call_note}" if _call_note else _call_line
                primary_tool = tc0["name"]
                primary_args = tc0.get("arguments") or {}
                # Beside the arguments the line only repeats them: what is
                # left of the message without it (card_notes.card_fields).
                if isinstance(primary_args, dict) and primary_args and not tools_payload[0].get("login_lines"):
                    _message_note = _call_note
            else:
                names = ", ".join(tc["name"] for tc in danger_tools)
                message = (
                    f"Agent wants to run {len(danger_tools)} danger tools: {names}"
                )
                from kazma_core.safety.hitl_grants import tool_batch_label

                # A label, never a tool: the approve route grants only
                # the tools themselves (hitl_grants.tools_to_grant).
                primary_tool = tool_batch_label(len(danger_tools))
                primary_args = {"tools": [t["name"] for t in tools_payload]}

            # S1-3: proposal-backed posts resolve the STORED text onto the
            # card — approve resolves an ID against the durable artifact
            # store, never the model's context memory (2026-08-30 incident).
            try:
                from kazma_core.agent.artifacts import get_artifact_store as _gas

                _tenant = require_space_id()
                for _tcd in tools_payload:
                    _ref = str((_tcd.get("args") or {}).get("proposal_id") or "").strip()
                    if not _ref:
                        continue
                    # SQLite off the loop — the approval card waits on this.
                    _p = await asyncio.to_thread(
                        lambda r=_ref, t=_tenant: _gas().resolve_proposal(r, tenant_id=t)
                    )
                    if _p:
                        _tcd["proposal"] = {
                            "proposal_id": _p.get("proposal_id"),
                            "kind": _p.get("kind"),
                            "items": [
                                {"id": i.get("id"), "text": str(i.get("text") or "")[:600]}
                                for i in (_p.get("items") or [])
                            ],
                        }
            except Exception:
                logger.debug("[ToolWorker] proposal card resolution skipped", exc_info=True)

            from kazma_core.safety.yolo import yolo_allowed as _yolo_allowed
            from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS as _ALWAYS_HITL

            # A one-time card: what asks every time, a grant or YOLO
            # included (_always_asks: a git write too, whose card offered a
            # YOLO window it never honours), takes no standing approval on
            # any surface (hitl_grants.one_time_only reads this mark).
            _batch_always = any(tc["name"] in _ALWAYS_HITL or str(tc.get("id") or "") in _tainted
                                or str(tc.get("id") or "") in _repeat or str(tc.get("id") or "") in _unread
                                or _tc_is_git_write(tc)
                                for tc in danger_tools)
            try:
                from kazma_core.tools.code_exec import jail_note_for_tool as _jail_note

                # Every exec tool in the batch, not just a single-tool card.
                #
                # This was `_jail_note(primary_tool if len == 1 else "")`, and
                # `jail_note_for_tool("")` returns "". So the moment a
                # shell_exec or python_exec was grouped with anything else,
                # the card lost its containment line entirely — the operator
                # approved "4 danger tools: ... shell_exec ..." with no
                # statement that shell_exec runs on the HOST.
                #
                # That is backwards: a batch is when the disclosure matters
                # MOST, because one click authorizes all of it. Observed on
                # 2026-09-21, on a card that contained shell_exec.
                _notes: list[str] = []
                for _tc in danger_tools:
                    _n = await asyncio.to_thread(_jail_note, str(_tc.get("name") or ""))
                    if _n and _n not in _notes:
                        _notes.append(_n)

                # Name Kazma's own databases when a command mentions one.
                #
                # File tools cannot write these at all (path_policy rule 0),
                # but shell_exec and python_exec do not go through path policy
                # — after approval they are host power, which THREAT_MODEL
                # states plainly and this does not change. What it changes is
                # what the operator is looking at when they decide: the
                # difference between `sqlite3 kazma-data/hitl_gates.db "update
                # ..."` and any other sqlite3 invocation is one filename in
                # the middle of a long line, and hitl_gates.db is the record
                # of what they themselves approved.
                #
                # A disclosure, not the block. Exec calls that the tools would
                # refuse to run are refused before this card by the
                # commitment exec resolver (same rules as the tools, from
                # kazma_core.store_registry); this names what is left — a
                # store mentioned in arguments that no rule resolves as one,
                # or any call made with the commitment layer off. A
                # command-string check stays bypassable by a variable or an
                # encoding; the human is the control, and this gives the
                # human the fact — including that Kazma has a way to read the
                # store that needs no approval at all.
                try:
                    from kazma_core.store_registry import (
                        STORES,
                        readers_for_store,
                    )
                    from kazma_core.workspace.path_policy import (
                        control_plane_db_names,
                    )

                    _names = control_plane_db_names()
                    _hits: list[str] = []
                    for _tc in danger_tools:
                        # NOTE: the raw call carries "arguments"; only
                        # tools_payload renames it to "args". Reading the
                        # wrong key here would make this silently never fire,
                        # which is the worst failure mode a disclosure has.
                        _blob = str(_tc.get("arguments") or "").lower()
                        for _n2 in _names:
                            if _n2 in _blob and _n2 not in _hits:
                                _hits.append(_n2)
                    if _hits:
                        _described = [
                            f"{_h} ({STORES[_h].holds})" if _h in STORES else _h
                            for _h in sorted(_hits)
                        ]
                        _note = "This references Kazma's own store(s): " + "; ".join(_described) + "."
                        if "hitl_gates.db" in _hits:
                            _note += " hitl_gates.db is the record of what you have approved."
                        _readable = [
                            f"{_h} through {', '.join(r for r in readers_for_store(_h) if not r.startswith('context:'))}"
                            for _h in sorted(_hits)
                            if any(not r.startswith("context:") for r in readers_for_store(_h))
                        ]
                        if _readable:
                            _note += (
                                " Kazma can read " + "; ".join(_readable)
                                + " without an approval — this call is not needed for that."
                            )
                        _notes.append(_note)
                except Exception:  # noqa: BLE001 — a disclosure must not break the card
                    pass

                # A scheduling call: what the job does when it fires, and the
                # prompt an edit replaces (Scheduled audit SCH-S05, S03).
                from kazma_core.cron.card import scheduling_card_notes

                _notes += await scheduling_card_notes(danger_tools)

                _jail = "\n".join(_notes)
            except Exception:
                _jail = ""
            # Notes every surface words in the card's language
            # (safety.card_notes): first why it asked, each reason the
            # decision gave its calls (_ask) -- a repeat's says when, which
            # tool and where, never what the earlier call returned (the card
            # is kept 90 days; a forget of that turn leaves no copy of its
            # words here) -- then what a repository makes a shell_exec git
            # command run and what a forget by text forgets.
            from kazma_core.safety.card_notes import card_language, reason_notes
            from kazma_core.safety.git_repo_programs import git_card_note

            _unexplained = [str(tc.get("name") or "") for tc in danger_tools if not _why.get(str(tc.get("id") or ""))]
            if _unexplained:
                logger.error("[ToolWorker] the card holds calls with no reason to show: %s", _unexplained)
            _card_notes: list[dict[str, Any]] = reason_notes(
                [(str(tc.get("name") or ""), _why.get(str(tc.get("id") or ""), [])) for tc in danger_tools])
            # Each forget by text's fingerprint, by call: what its card shows
            # (forget_by_text.fingerprint). "" when no card could show it.
            _forget_fps: dict[str, str] = {}
            for _tc in danger_tools:
                _git_note = await git_card_note(str(_tc.get("name") or ""), _tc.get("arguments") or {})
                if _git_note:
                    _card_notes.append(_git_note)
                if str(_tc.get("name") or "") == "memory_forget_mentions":
                    _forget_note = await _forget_card_note(_tc)
                    _forget_fps[str(_tc.get("id") or "")] = str((_forget_note or {}).get("fp") or "")
                    if _forget_note:
                        _card_notes.append({**_forget_note, "call": str(_tc.get("id") or "")})
            from kazma_core.x_api.readd_warning import readd_delete_note

            _readd = readd_delete_note(state.get("messages"), danger_tools)
            if _readd:
                _card_notes.append(_readd)
            _effect_card = _repeat_card(danger_tools, _repeat)
            approval_input = {
                "type": "hitl_approval",
                "kind": "security",  # self-describing (§4.3): every payload carries kind
                # A repeat card: its answers, and the earlier receipts each of
                # its calls might repeat -- the answer binds to them alone.
                **({"effect_card": _effect_card} if _effect_card else {}),
                # Early in the payload: the approval record cuts a long one
                # (hitl_gates._PAYLOAD_MAX), and this is what an approval of
                # a forget by text approves.
                **({"forget_fp": _forget_fps} if _forget_fps else {}),
                "tool": primary_tool,
                "args": primary_args,
                "tools": tools_payload,
                "message": message,
                **({"message_note": _message_note} if _message_note is not None else {}),
                "jail_note": _jail,
                "card_notes": _card_notes,
                "card_lang": card_language(_user_text),
                "yolo_allowed": _yolo_allowed() and not _batch_always,
                # An always-ask tool (X writes) takes a one-time approval
                # only: the card offers no "allow for this chat" either, and
                # the approve route refuses one (live 2026-10-16: that button
                # published a post the owner read as "it will still ask me").
                # `yolo_allowed` is no marker for this -- it is also false
                # wherever YOLO is off for the install.
                "always_ask": bool(_batch_always),
            }
            _login_lines = ""
            for _item in tools_payload:
                if _item.get("name") == primary_tool and isinstance(_item.get("login_lines"), str):
                    _login_lines = _item["login_lines"]
                    break
            if _login_lines:
                approval_input["login_lines"] = _login_lines
            # Who answers it, once Spaces is enforced (S2-05): the card goes
            # to its asker -- or the admin, or the asker's approvers -- and
            # nobody else answers it (spaces.approvals).
            approval_input.update(await asyncio.to_thread(
                _whose_card, [str(tc.get("name") or "") for tc in danger_tools], own=_effect_card is not None))

            # Defense-in-depth: requires_approval() already filtered YOLO/grants
            # when splitting safe/danger above. Re-check here in case grants
            # were applied mid-turn (e.g. YOLO enabled just before resume) --
            # never over a card already answered: its answer decides it, and
            # a window opened while it waited is no answer to it (2026-12).
            # The window holds only as hitl.yolo_holds says (N4: approvers).
            from kazma_core.safety.hitl import yolo_holds

            current_thread = get_current_thread_id() or state.get("thread_id") or ""
            _always = [tc for tc in danger_tools if _always_asks(tc)]
            if (current_thread and not _always and _answer is None
                    and await asyncio.to_thread(yolo_holds, str(current_thread))):
                for tc in danger_tools:
                    note_ran_without_asking(tc["name"], str(current_thread), BY_YOLO)
                approved = True
                approval = {"approved": True, "yolo": True}
                approval_mode = "yolo"
            else:
                # interrupt() pauses the graph — resumes when /api/approve
                # calls graph.ainvoke(Command(resume=...), config)
                approval = interrupt(approval_input)
                approval_mode = "human"
                approved = isinstance(approval, dict) and approval.get("approved", False)
                # A forget by text runs what its card showed (the recall
                # fixes' review, H4): the card was made again above, on
                # resume. When what its forms reach changed since the card
                # the person approved, it asks again with the card as it is
                # now; a memory that keeps changing is not forgotten.
                _asked_again = 0
                while approved and _forget_changed(approval, _forget_fps) and _asked_again < _FORGET_ASKS_AGAIN:
                    _asked_again += 1
                    approval = interrupt(approval_input)
                    approved = isinstance(approval, dict) and approval.get("approved", False)
                if approved and _forget_changed(approval, _forget_fps):
                    approved = False
                    approval = {"approved": False,
                                "reason": "memory kept changing while the forget's card was shown"}
                # A card shown while the receipts could not be read did not
                # say that a call might repeat an earlier action. Read now,
                # one does: an Approve of that card is no answer about it, and
                # the card is shown again as it is now (the run-5 review).
                _asked_repeat = 0
                while approved and _repeat_unshown(approval, danger_tools, _repeat) and (
                        _asked_repeat < _REPEAT_ASKS_AGAIN):
                    _asked_repeat += 1
                    approval = interrupt(approval_input)
                    approved = isinstance(approval, dict) and approval.get("approved", False)
            # Optional selective ids; None/missing → all tools in the batch.
            if isinstance(approval, dict):
                raw_ids = approval.get("approved_ids")
                if isinstance(raw_ids, list):
                    approved_ids = {str(x) for x in raw_ids}

        # ── Execute safe tools in parallel ────────────────────────────
        _show_refused_steps(state, list(constraint_blocked_results) + list(semantic_blocked))
        results.extend(list(constraint_blocked_results) + list(semantic_blocked))
        if safe_tools:
            # return_exceptions (audit M-G2): one raising tool used to
            # propagate out of gather() and discard every sibling result
            # that had already completed — the whole turn errored instead
            # of reporting the one failure. Convert exceptions to error
            # tool results bound to the failing call's id (an orphan ""
            # tool_call_id would 400 on strict providers).
            gathered = await asyncio.gather(
                *(_exec_one(tc) for tc in safe_tools), return_exceptions=True
            )
            for tc, outcome in zip(safe_tools, gathered):
                if isinstance(outcome, BaseException):
                    logger.error(
                        "[ToolWorker] tool %s raised: %s", tc.get("name"), outcome,
                        exc_info=True,
                    )
                    results.append(
                        ToolResult(
                            tool_call_id=str(tc.get("id") or ""),
                            name=str(tc.get("name") or "tool"),
                            content=(
                                f"Tool execution crashed: {type(outcome).__name__}: "
                                f"{str(outcome)[:400]}"
                            ),
                            is_error=True,
                        )
                    )
                else:
                    results.append(outcome)

        # ── Execute/deny danger tools ─────────────────────────────────
        if danger_tools:
            from kazma_core.agent.tool_registry import _hitl_approved_ctx, call_authority

            for tc in danger_tools:
                tc_id = str(tc.get("id") or "")
                allow = approved and (approved_ids is None or tc_id in approved_ids)
                if allow and (tc_id in _unread or (tc_id in _repeat and not _card_named(approval, tc))):
                    # Never run on an answer to a card that did not say it
                    # might repeat an earlier action (its receipts unread now,
                    # or the card shown again left unanswered).
                    results.append(_repeat_not_asked(tc, unread=tc_id in _unread))
                    continue
                # A card that named receipts for this call is answered by its
                # own answers, also when they are gone now (forgotten while it
                # waited): a "no" is kept as the call's own decision.
                _said = (_repeat_answer(approval, allow) if tc_id in _repeat or _card_named(approval, tc)
                         else None)
                if _said is not None:
                    # The repeat card's answer, kept on the receipts it named,
                    # from the person whose call each was (or the space's owner).
                    from kazma_core.agent.effect_journal import ANSWER_GONE, RepeatUnread

                    try:
                        _taken = await asyncio.to_thread(
                            _keep_repeat_answer, state, tc, _repeat.get(tc_id), approval, _said)
                    except RepeatUnread:
                        _why = "unread"
                        results.append(await asyncio.to_thread(_answer_not_taken, tc, _why, _user_text))
                        continue
                    if not _taken and _taken.why == "not_an_answer":
                        results.append(_repeat_not_asked(tc, unread=False))  # its card named nothing
                        continue
                    if _taken.decided or (not _taken and not (_said == "again" and _taken.why == ANSWER_GONE)):
                        logger.info("[ToolWorker] %s not run: its card's answer %s (%s)", tc["name"], _said,
                                    _taken.why or "not taken")
                        results.append(await asyncio.to_thread(_answer_not_taken, tc, _taken.why, _user_text))
                        continue
                    if _taken and _said != "again":
                        from kazma_core.agent.effect_journal import answered_note

                        logger.info("[ToolWorker] %s not run: the person answered %s", tc["name"], _said)
                        _note = answered_note(tc["name"], _said, getattr(_repeat.get(tc_id), "when", ""))
                        results.append(ToolResult(
                            tool_call_id=tc_id, name=tc["name"], content=_note["content"], is_error=False,
                            duration_ms=0, outcome="ok" if _said == "went_out" else "user_deny"))
                        continue
                    # "again": kept on the receipts it named, or nothing left
                    # to repeat (they were forgotten while the card waited).
                    allow = True
                elif tc_id in _repeat:
                    allow = False  # no answer to its card: nothing kept, nothing run
                if allow:
                    logger.info("[ToolWorker] HITL approved: %s", tc["name"])
                    # The approval covers this call, not the work it starts;
                    # a forget by text carries the fingerprint approved for it.
                    with call_authority(
                        _hitl_approved_ctx,
                        tc["name"],
                        tc.get("arguments") or {},
                        tc_id,
                    ), _approved_forget(tc, approval):
                        results.append(await _exec_one(tc))
                else:
                    logger.info("[ToolWorker] HITL denied: %s", tc["name"])
                    results.append(_denied_result(tc, approval))

        # What this step read, before any breaker rewrites the results: the
        # next step's fetches are judged by it (safety.outside_text_fetch). A
        # call that fetched an address read outside text whatever it returned.
        _args_by_call = {str(tc.get("id") or ""): tc.get("arguments") or {} for tc in pending}
        for _tr in results:
            _seen.record(str(_tr.get("name") or ""), _tr.get("content"),
                         is_error=bool(_tr.get("is_error")),
                         args=_args_by_call.get(str(_tr.get("tool_call_id") or "")))

        # S1-3 audit trail: mark the drafts consumed by SUCCESSFUL posts
        # (SQLite read-modify-write under BEGIN IMMEDIATE — off the loop).
        await asyncio.to_thread(
            mark_proposals_posted,
            safe_tools + danger_tools,
            results,
            space_of_state(state),
        )

        # ── Tool-loop breaker (typed outcomes, per-round credit) ─────
        # Policy / HITL deny / empty results do not trip. Parallel hard
        # errors in one batch credit +1 only (not +N). See tool_loop_breaker.
        from kazma_core.agent.tool_loop_breaker import update_breaker

        from kazma_core.agent.tool_loop_breaker import tool_signature as _breaker_sig

        prev_failures = int(state.get("consecutive_tool_failures", 0) or 0)
        breaker_state, results = update_breaker(
            prev_failures,
            list(results),
            previous_refusals=int(state.get("consecutive_refusals", 0) or 0),
            previous_refused_signatures=list(state.get("refused_signatures") or []),
            signatures_by_id={
                str(tc.get("id") or ""): _breaker_sig(tc["name"], tc.get("arguments") or {})
                for tc in safe_tools + danger_tools
            },
        )
        consecutive_failures = breaker_state.consecutive_hard_rounds
        breaker_tripped_now = breaker_state.tripped
        if breaker_tripped_now:
            logger.warning(
                "[ToolWorker] Circuit breaker tripped (%s): %d hard rounds, %d refused rounds.",
                breaker_state.tripped_by or "hard",
                consecutive_failures,
                breaker_state.consecutive_refusal_rounds,
            )

        # PR3 (loop kill): a TERMINAL outcome (unresolved / cancelled / denied
        # commitment clarify) ends the turn immediately. It is classified
        # TERMINAL (not HARD) so it doesn't credit the failure counter; here we
        # just force RESPOND so the model is never handed a retryable tool error
        # for a gate outcome. This is the invariant that makes the permission-
        # card loop class unkillable (incident 2026-08-12).
        _terminal_now = any(str(r.get("outcome", "")) == "terminal" for r in results)

        # ── Semantic stagnation detection ───────────────────────────
        # The hard-failure breaker misses loops of *successful-but-useless*
        # calls (same no-op edit, same denied path, same empty search). Track
        # (tool, canonical-args) signatures over a sliding window; a signature
        # repeated >= threshold times trips the same "stop and synthesize"
        # path with a strategy-change hint for the model.
        from kazma_core.agent.tool_loop_breaker import detect_stagnation, stagnation_signatures, tool_signature

        # Only outcomes that represent real model behaviour feed the window:
        # policy denials / user denies / empties are control-plane signals and
        # must NOT count as stagnation (mirrors the hard-breaker credit rules —
        # repeating a denied call is the model being correctly blocked).
        # A wait that ended "still running" is progress, not a loop
        # (tool_loop_breaker.STILL_RUNNING_PREFIX).
        sigs = stagnation_signatures(state.get("tool_signatures") or [], safe_tools + danger_tools, results)
        stagnant_sig = detect_stagnation(sigs)
        if stagnant_sig and not breaker_tripped_now:
            stagnant_names = [
                tc["name"]
                for tc in (safe_tools + danger_tools)
                if tool_signature(tc["name"], tc.get("arguments") or {}) == stagnant_sig
            ]
            logger.warning(
                "[ToolWorker] Semantic stagnation detected (repeated identical "
                "calls: %s) — forcing synthesis with strategy-change hint",
                sorted(set(stagnant_names)),
            )
            try:
                from kazma_core.agent.long_task import record_long_task_event

                record_long_task_event("tool_loop_break")
            except Exception:
                pass
            breaker_tripped_now = True
            # Stamp this round's results with the strategy-change message.
            stamped_results: list[ToolResult] = []
            for tr in results:
                tr2 = dict(tr)
                tr2["content"] = (
                    "SYSTEM OVERRIDE: You have repeated the same tool call(s) "
                    f"({', '.join(sorted(set(stagnant_names))) or 'identical calls'}) "
                    "multiple times without progress. STOP retrying the identical "
                    "call — change strategy (different tool, different arguments, "
                    "or narrower scope) or synthesize your final answer now."
                )
                tr2["is_error"] = True
                tr2["outcome"] = "hard"
                stamped_results.append(tr2)
            results = stamped_results

        # ── Recovery-spiral breaker (S2-3) ─────────────────────────────
        # N≥3 turn-cumulative queries against session/checkpoint/audit
        # stores hunting the assistant's own prior output → force an honest
        # RESPOND. Digging made the 2026-08-30 incident worse than the loss
        # itself: every recovery query added tool output to the history whose
        # size caused the trim.
        from kazma_core.agent.tool_loop_breaker import (
            RECOVERY_SPIRAL_THRESHOLD,
            count_recovery_probes,
            recovery_honest_message,
        )

        _probes = int(state.get("recovery_probes") or 0) + count_recovery_probes(
            list(safe_tools) + list(danger_tools), list(results)
        )
        if _probes >= RECOVERY_SPIRAL_THRESHOLD and not breaker_tripped_now:
            logger.warning(
                "[ToolWorker] Recovery spiral detected (%d store probes hunting "
                "prior output) — forcing honest RESPOND",
                _probes,
            )
            breaker_tripped_now = True
            _honest = recovery_honest_message(_probes)
            stamped_results = []
            for tr in results:
                tr2 = dict(tr)
                tr2["content"] = _honest
                tr2["is_error"] = True
                tr2["outcome"] = "hard"
                stamped_results.append(tr2)
            results = stamped_results
            # The honest turn must not re-enter the tool loop.
            _probes = 0

        # Build tool-role messages for the conversation
        messages = [_normalize_msg(m) for m in state.get("messages", [])]
        tool_messages: list[dict[str, Any]] = []
        for tr in results:
            tool_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tr["tool_call_id"],
                    "content": tr["content"],
                }
            )

        # Tell the model what the runtime decided, even for a single card or
        # a denial. Tool prose is never a source of approval truth.
        if approval_tools:
            from kazma_core.agent.approval_facts import approval_scope_note

            tool_messages.append(approval_scope_note(
                approval_tools, results, approved=bool(approved),
                approved_ids=approved_ids, mode=approval_mode,
            ))

        # Soft research-depth gate + R4 pipeline prefer (nudge once each)
        try:
            # Imported under another name: a bare `_last_user_text` here would
            # make the module's own helper of that name local to this whole
            # function, and every earlier use of it would fail (ruff F823).
            from kazma_core.agent.research_policy import (
                _last_user_text as _asked_text,
                is_research_intent,
                research_on_here,
                should_nudge_more_sources,
                should_prefer_pipeline,
            )

            already = bool(state.get("_research_depth_nudged"))
            already_pipe = bool(state.get("_research_pipeline_nudged"))
            turn_tools = [str(tc.get("name") or "") for tc in (safe_tools + danger_tools)]
            # Neither nudge for a person whose Research is off: "more sources"
            # by hand is the stand-in the feature-off note forbids (M3). One
            # identity read, off the loop, only for a research request.
            research_on = bool(is_research_intent(_asked_text(messages))) and await asyncio.to_thread(
                research_on_here)
            # Prefer pipeline first when deep intent + manual tools
            pipe_nudge = should_prefer_pipeline(
                messages, turn_tools, research_on=research_on, already_nudged=already_pipe
            )
            if pipe_nudge:
                tool_messages.append({"role": "system", "content": pipe_nudge})
                state = {**state, "_research_pipeline_nudged": True}
            else:
                nudge = should_nudge_more_sources(
                    messages, turn_tools, research_on=research_on, already_nudged=already
                )
                if nudge:
                    tool_messages.append({"role": "system", "content": nudge})
                    state = {**state, "_research_depth_nudged": True}
        except Exception:
            pass

        # Merge into cumulative tool_results, bounded to a recent window —
        # the dict is checkpointed every superstep and previously grew for
        # the thread's whole life (memory + checkpoint bloat on long
        # mission threads). dict order ≈ insertion order, so the tail is
        # the newest entries.
        _iter_now = int(state.get("iteration", 0) or 0)
        _ts_now = time.time()
        cumulative = dict(state.get("tool_results", {}))
        for tr in results:
            tr["iteration"] = _iter_now
            tr["completed_at"] = _ts_now
            cumulative[tr["tool_call_id"]] = tr
        if len(cumulative) > 200:
            cumulative = dict(list(cumulative.items())[-200:])

        def _is_task_plan_claim(tr_obj: Any) -> bool:
            if not isinstance(tr_obj, dict) or tr_obj.get("name") != "task_plan" or tr_obj.get("is_error"):
                return False
            try:
                parsed = json.loads(str(tr_obj.get("content") or ""))
                return isinstance(parsed, dict) and parsed.get("claim_recorded") is True
            except (TypeError, ValueError):
                return False

        _claim_recorded_now = any(_is_task_plan_claim(tr) for tr in results)
        out: dict[str, Any] = {
            "messages": messages + tool_messages,
            "tool_calls_pending": [],  # all consumed
            "tool_calls_done": list(results),
            "tool_results": cumulative,
            "consecutive_tool_failures": consecutive_failures,
            "circuit_breaker_tripped": breaker_tripped_now,
            "consecutive_refusals": breaker_state.consecutive_refusal_rounds,
            "refused_signatures": breaker_state.refused_signatures,
            "tool_signatures": sigs,
            "recovery_probes": _probes,
            "outside_text": _seen.as_state(),
            # If the breaker just tripped or max consecutive failures hit, force RESPOND
            "next_node": NodeName.RESPOND if (breaker_tripped_now or consecutive_failures >= 3 or _terminal_now) else NodeName.SUPERVISOR,
            **(
                {
                    "exit_cause": (
                        "breaker"
                        if (breaker_tripped_now or consecutive_failures >= 3)
                        else ("terminal" if _terminal_now else ("claim_check" if _claim_recorded_now else ""))
                    )
                }
                if _tw_rt_on
                else {}
            ),
        }
        if state.get("turn_failed"):
            out["turn_failed"] = True
            out["error_message"] = state.get("error_message") or "⚠️ A tool effect needs reconciliation."
            out["messages"].append({"role": "assistant", "content": out["error_message"]})
            out["next_node"] = NodeName.RESPOND
            if _tw_rt_on:
                out["exit_cause"] = "failed"
        from kazma_core.agent.effect_journal import SEEN_KEY

        if isinstance(state.get(SEEN_KEY), dict):
            # The outside calls whose results this state now holds (the
            # receipts read it: effect_journal._seen_receipts).
            out[SEEN_KEY] = state[SEEN_KEY]
        if state.get("_research_depth_nudged"):
            out["_research_depth_nudged"] = True
        if state.get("_research_pipeline_nudged"):
            out["_research_pipeline_nudged"] = True
        # Merge typed scratchpad writes from update_scratchpad this hop
        try:
            from kazma_core.agent.turn_input import drain_scratchpad_writes

            _sp = dict(state.get("scratchpad") or {})
            _sp.update(drain_scratchpad_writes(str(state.get("thread_id") or "")))
            out["scratchpad"] = _sp
        except Exception:
            pass
        return out
    finally:
        # Always restore prior ContextVar values, even if a tool raised or
        # the graph was interrupted by HITL.
        reset_current_session_messages(_messages_token)
        reset_answered_model(_answered_token)
        reset_turn(_proposal_turn_token)
        if _state_tid_token is not None:
            reset_current_thread_id(_state_tid_token)
        reset_current_tenant_id(_state_tenant_token)
        if _delivery_token is not None:
            reset_current_delivery_target(_delivery_token)
        reset_current_platform(_platform_token)
        reset_current_task_iteration(_iter_tok)
        try:
            if _turn_tok_tw is not None:
                from kazma_core.agent.turn_input import reset_active_turn_context

                reset_active_turn_context(_turn_tok_tw)
            if _sp_tok_tw is not None:
                from kazma_core.agent.turn_input import reset_scratchpad_thread

                reset_scratchpad_thread(_sp_tok_tw)
        except Exception:
            pass
