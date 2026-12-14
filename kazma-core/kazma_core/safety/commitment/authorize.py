"""authorize_effect — the single policy gate (Commitment Layer §3.4 / §4 / §R2.6).

Phase 1: audit-only (still the path used by the ``LocalToolRegistry.execute``
choke, which has no turn context). Phase 2 adds the full decision logic for the
``remind`` act — the reference implementation (plan §3.7). Other acts stay
audit-only until their Phase 4 resolvers ship; the memory act's corruption
half is already blocked at the data layer (``mutate_belief`` source-trust gate).

Decision mapping (§3.4):
  - read-only                                   → allow (audit)
  - remind, unambiguous + memory anchor         → **allow + rewrite** (the gate
                                                  computes the correct fire_at
                                                  via resolve_remind and rewrites
                                                  the tool args — this is what
                                                  makes the CoPilot schedule path
                                                  impossible to get wrong)
  - remind, ambiguous (relative + nearby event) → **clarify** (persist a
                                                  needs_clarify commitment; the
                                                  tool_worker interrupts on it)
  - remind, unsatisfiable                       → deny
  - fail-closed unregistered mutator (opt-in)   → deny

Every decision persists a :class:`Commitment` row (the §8.2 "silent allows must
still audit" rule) — allows as ``ready`` (the caller flips to ``committed`` on
successful execution), clarifies as ``needs_clarify`` (24h TTL).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from kazma_core.safety.side_effects import OUTBOUND_TARGET_FIELDS as _OUTBOUND_TARGET_FIELDS
from kazma_core.safety.side_effects import (
    SecurityTier,
    SemanticTier,
    ToolEffectProfile,
    get_effect_profile,
    is_read_only,
)

logger = logging.getLogger(__name__)

__all__ = ["EffectDecision", "authorize_effect"]


@dataclass
class EffectDecision:
    """Outcome of authorizing one tool effect.

    ``decision`` ∈ {"allow", "deny", "clarify", "confirm"}:
      * allow    — execute (with ``rewritten_args`` if present, else the original).
      * deny     — do not execute; return an error to the model.
      * clarify  — interrupt with a targeted question (a pending commitment is
                   persisted; the tool_worker suspends via interrupt()).
      * confirm  — interrupt for explicit OK (critical acts); Phase 3 wires the
                   combined-card UX. Treated like clarify until then.
    """
    decision: str
    reason: str
    profile: ToolEffectProfile
    audit: dict[str, Any] = field(default_factory=dict)
    commitment_id: str | None = None
    rewritten_args: dict[str, Any] | None = None
    clarify_question: str | None = None
    # Phase 3: when decision is clarify/confirm, the options shown on the
    # unified HITL card. Each option carries a slots_patch applied on resume
    # (plan §4.3). An empty list → free-text clarify (no discrete choices).
    # Each option is structured (``kind``, an ISO instant ``at`` and its
    # ``zone``, a ``job_id``) so a page words it in its own language with
    # the date AND time; ``label`` is the English for chat apps
    # (Scheduled audit SCH-S08).
    options: list[dict[str, Any]] = field(default_factory=list)
    # The question for the PERSON, as a catalog key a page words in its
    # language ("remind_when", "cancel_which"); ``clarify_question`` stays the
    # model's diagnostic.
    question_kind: str = ""


def _nearest_belief_hint(timing: str, memory_beliefs: list[dict[str, Any]]) -> str:
    """`` (nearest: <predicate> = <object>)`` for a conflict message, or ``""``.

    A denial that says "conflicts with memory" and stops is only half an
    answer -- the operator still has to go and find which belief. Naming it
    turns a dead end into a one-step fix.
    """
    try:
        from .relative_time import parse_absolute_timing, parse_belief_date

        when = parse_absolute_timing(timing)
        if when is None:
            return ""
        best = None
        for b in memory_beliefs or []:
            bd = parse_belief_date(str(b.get("object", "")))
            if bd is None:
                continue
            gap = abs((when - bd).total_seconds())
            if best is None or gap < best[0]:
                best = (gap, b)
        if best is None:
            return ""
        b = best[1]
        return f" (nearest: {b.get('predicate')} = {b.get('object')!r})"
    except Exception:  # pragma: no cover - a hint must never break a denial
        return ""


def _args_digest(args: dict[str, Any] | None) -> str:
    if not args:
        return ""
    try:
        h = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()
        return h[:12]
    except Exception:
        return ""


def authorize_effect(tool_name: str, args: dict[str, Any] | None = None, **kwargs: Any) -> EffectDecision:
    """Authorize one tool effect, and count the gate's decision.

    The decision is :func:`_authorize_effect`'s. A policy decision -- any but a
    plain allow, and an allow that resolved a commitment -- is counted here,
    where it is made (``kazma_commitment_decisions_total``, FA-257). Arguments
    are :func:`_authorize_effect`'s.
    """
    decision = _authorize_effect(tool_name, args, **kwargs)
    if decision.decision != "allow" or decision.commitment_id:
        try:
            from kazma_core.metrics import record_commitment_decision

            record_commitment_decision(decision.decision)
        except (ImportError, ValueError):  # a metric must never change a decision
            logger.debug("[commitment] decision metric not recorded", exc_info=True)
    return decision


def _authorize_effect(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    # Phase 2 resolution inputs (only the tool_worker gate supplies these):
    user_text: str | None = None,
    request_at: datetime | None = None,
    memory_beliefs: list[dict[str, Any]] | None = None,
    thread_id: str | None = None,
    turn_id: str | None = None,
    tenant_id: str | None = None,
    # Phase 1 knobs:
    enforce_unknown_mutators: bool = False,
    cfg: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    # Aliases accepted for caller compatibility:
    tool_args: dict[str, Any] | None = None,
    intent_desc: str | None = None,
    requested_at: datetime | None = None,
    constraints: list[dict[str, Any]] | None = None,
    enforce_unknown: bool | None = None,
) -> EffectDecision:
    """Authorize one tool effect.

    Phase 1 callers (``LocalToolRegistry.execute``) pass only ``tool_name`` /
    ``args`` / ``enforce_unknown_mutators`` → audit-only. The Phase 2
    ``tool_worker`` gate additionally passes ``user_text`` / ``request_at`` /
    ``memory_beliefs`` / thread context → full remind-act resolution kicks in.
    """
    if args is None and tool_args is not None:
        args = tool_args
    if user_text is None and intent_desc is not None:
        user_text = intent_desc
    if request_at is None and requested_at is not None:
        request_at = requested_at
    if memory_beliefs is None and constraints is not None:
        memory_beliefs = constraints
    if enforce_unknown is not None:
        enforce_unknown_mutators = enforce_unknown

    profile = get_effect_profile(tool_name)
    ctx = context or {}
    audit = {
        "tool": tool_name,
        "effect": profile.effect.value,
        "security_tier": profile.security_tier.value,
        "semantic_tier": profile.semantic_tier.value,
        "act": profile.act,
        "registered": profile.registered,
        "read_only": is_read_only(tool_name),
        "source": ctx.get("source", "unknown"),
        "thread_id": thread_id or ctx.get("thread_id"),
        "args_digest": _args_digest(args),
    }

    # Kill-switch (AGENTS.md §20E): ``KAZMA_COMMITMENT_ENABLED=0`` must disable
    # the WHOLE layer. The graph-side gate (tool_worker_node) already honors it;
    # without this, ``LocalToolRegistry.execute`` (the registry/IDE/swarm choke)
    # kept enforcing exec/config/outbound resolvers + swarm-scope even after the
    # operator set the kill-switch — so the layer could not actually be turned
    # off. Audit-only allow (no enforcement) when disabled.
    try:
        from .constraints import is_commitment_enabled
        if not is_commitment_enabled():
            audit["kill_switch"] = "disabled"
            return EffectDecision(
                decision="allow",
                reason="commitment layer disabled (KAZMA_COMMITMENT_ENABLED=0)",
                profile=profile, audit=audit,
            )
    except Exception:  # noqa: BLE001
        # Fail-open: never let the kill-switch check itself block tool exec.
        logger.debug("[commitment] kill-switch check failed; continuing enabled")

    # The space this effect is in (Spaces S1-02): the caller's, else the
    # bound scope's -- the registry and a handoff name none, and recorded the
    # decision, and read the scheduled jobs, under the owner's space.
    if not tenant_id:
        from kazma_core.spaces.scope import require_space_id

        tenant_id = require_space_id()

    # Phase 1 enforcement: fail-closed unregistered mutators.
    # Config default is ON (get_commitment_config); callers must pass the
    # live flag. The function default stays False only so a forgotten
    # keyword does not surprise a unit test that constructs authorize_effect
    # with no config.
    if (enforce_unknown_mutators
            and not profile.registered
            and profile.security_tier == SecurityTier.UNSAFE):
        logger.warning(
            "[commitment] DENY %s — unregistered mutator (fail-closed) source=%s",
            tool_name, ctx.get("source", "unknown"),
        )
        return EffectDecision(
            decision="deny",
            reason="unregistered mutator (fail-closed); not in side-effect registry",
            profile=profile, audit=audit,
        )

    # Phase 5 swarm scope-token (§3.11): a worker mutator outside its inherited
    # scope is denied — the privilege-escalation guard. Only active when a
    # worker scope is bound (current_scope() is None for the main agent) AND
    # agent.commitment.swarm_scope_enforce is on (default ON since 2026-08-15).
    from .scope import current_scope, is_act_within_scope
    _scope = current_scope()
    if _scope is not None:
        try:
            from .config import get_commitment_config
            if bool(get_commitment_config().get("swarm_scope_enforce")):
                _ok, _why = is_act_within_scope(
                    profile.act, profile.semantic_tier, _scope)
                if not _ok:
                    logger.warning("[commitment] DENY %s — worker scope: %s", tool_name, _why)
                    audit["scope_denied"] = _why
                    return EffectDecision(
                        decision="deny", reason=f"worker scope: {_why}",
                        profile=profile, audit=audit,
                    )
        except Exception:
            logger.warning(
                "[commitment] swarm scope check failed — deny (not fail-open)",
                exc_info=True,
            )
            return EffectDecision(
                decision="deny",
                reason="worker scope: verification failed closed",
                profile=profile,
                audit=audit,
            )

    # Phase 2: act-specific resolution. Remind is the reference impl (§3.7);
    # resolve_remind was measured at 0 false-allow on held-out goldens (G2).
    if (profile.act == "remind"
            and user_text
            and request_at is not None
            and memory_beliefs is not None):
        return _resolve_remind_act(
            profile, tool_name, args or {}, user_text, request_at, memory_beliefs,
            audit=audit, thread_id=thread_id, turn_id=turn_id,
            tenant_id=tenant_id, cfg=cfg, source=ctx.get("source", "unknown"),
        )

    # Phase 4: cancel_job resolver — verify the job_id is a real pending job on
    # this thread (catches hallucinated / wrong-thread / already-terminal ids).
    # Only the graph path supplies thread_id; the registry choke stays audit-only.
    if profile.act == "cancel_job" and thread_id:
        return _resolve_cancel_job_act(
            profile, tool_name, args or {}, audit=audit,
            thread_id=thread_id, tenant_id=tenant_id, cfg=cfg,
            source=ctx.get("source", "unknown"),
        )

    # Scheduled audit SCH-S03/E03: an edit names a live job of the caller's
    # tenant, and a new absolute time passes the same memory guard a booking
    # does. (It was audit-only: any id, any time.)
    if profile.act == "edit_job" and thread_id:
        return _resolve_edit_job_act(
            profile, tool_name, args or {}, audit=audit,
            thread_id=thread_id, tenant_id=tenant_id, cfg=cfg,
            memory_beliefs=memory_beliefs, user_text=user_text, request_at=request_at,
            source=ctx.get("source", "unknown"),
        )

    # Phase 4 expand: exec / send_outbound / config_change semantic resolvers.
    # These add a denylist/allowlist/protected-key check BEFORE the security HITL
    # card (the gate runs first, then the HITL split). mutate_fs (containment in
    # IdeService.resolve) and delegate (HMAC trust at skill-load) stay audit-only.
    if profile.act == "exec" and args is not None:
        return _resolve_exec_act(
            profile, tool_name, args, audit=audit,
            thread_id=thread_id, tenant_id=tenant_id, cfg=cfg,
            source=ctx.get("source", "unknown"))
    if profile.act == "send_outbound" and args is not None:
        return _resolve_send_outbound_act(
            profile, tool_name, args, audit=audit,
            thread_id=thread_id, tenant_id=tenant_id, cfg=cfg,
            source=ctx.get("source", "unknown"))
    if profile.act == "config_change" and args is not None:
        return _resolve_config_change_act(
            profile, tool_name, args, audit=audit,
            thread_id=thread_id, tenant_id=tenant_id, cfg=cfg,
            source=ctx.get("source", "unknown"))

    # Everything else: audit-only allow (memory corruption is gated at
    # mutate_belief; other acts' resolvers arrive in Phase 4).
    logger.info(
        "[commitment] allow %s tier=%s/%s act=%s (audit-only) source=%s",
        tool_name, profile.security_tier.value, profile.semantic_tier.value,
        profile.act, ctx.get("source", "unknown"),
    )
    return EffectDecision(
        decision="allow",
        reason=("read-only" if profile.semantic_tier == SemanticTier.NONE
                else "audit-only (act resolver pending)"),
        profile=profile, audit=audit,
    )


def _effective_mode(cfg: dict[str, Any] | None, thread_id: str | None) -> str:
    """Resolve the commitment mode, honoring the per-thread security YOLO.

    Security YOLO ("stop asking me", per-thread + TTL) is the user's explicit
    opt-out of approval prompts; the commitment gate's clarify/confirm cards
    ARE approval prompts, so an active YOLO must silence them too — otherwise
    the user approves once and the next semantic check interrupts again
    (incident 2026-08-16: "YOLO keeps asking for permission").

    Scope of the bypass: remind / cancel_job, and the empty-outbound
    allowlist path. The exec denylist, a *populated* outbound allowlist,
    and config protected-keys keep enforcing. The memory source-trust
    gate (belief_mutation) is independent — the overwrite class stays blocked.
    """
    from .config import get_commitment_config

    mode = (cfg or {}).get("mode") if isinstance(cfg, dict) and cfg.get("mode") else (
        get_commitment_config().get("mode", "balanced"))
    if mode != "yolo" and thread_id:
        try:
            # A window that holds for the person now: one a person with
            # approvers opened themself does not (hitl.yolo_holds, N4).
            from kazma_core.safety.hitl import yolo_holds

            if yolo_holds(thread_id):
                return "yolo"
        except Exception:
            logger.debug("[commitment] yolo bridge check failed", exc_info=True)
    return mode


def _build_remind_clarify_options(res, *, zone=None, zone_name: str = "") -> list[dict[str, Any]]:
    """Build the discrete options for a remind clarify card (plan §4.3).

    Each option carries a ``slots_patch`` (a partial args dict) the tool_worker
    applies on resume. For remind the slot is ``timing`` -- an ISO instant in
    the operator's zone (SCH-E03). The resolver computed both candidate
    fire_ats; the card offers both + cancel.

    Each option names its instant in full (date, time and zone): two
    candidates on the same day read identically when the label showed only
    the date (SCH-S08). ``kind``/``at``/``zone`` let a page word it in its own
    language; ``label`` is the English for chat apps.
    """
    from datetime import UTC

    zone = zone or UTC
    zone_name = zone_name or "UTC"

    def _when(dt: datetime) -> str:
        return dt.astimezone(zone).strftime("%Y-%m-%d %H:%M") + f" {zone_name}"

    opts: list[dict[str, Any]] = []
    fa = getattr(res, "option_fire_ats", {}) or {}
    ma = fa.get("memory_anchor")
    fn = fa.get("from_now")
    if ma is not None:
        opts.append({"id": "memory_anchor", "kind": "remind_at", "anchor": "memory",
                     "at": ma.astimezone(UTC).isoformat(), "zone": zone_name,
                     "label": f"Remind me at {_when(ma)} (from the date in memory)",
                     "slots_patch": {"timing": ma.astimezone(zone).isoformat()}})
    if fn is not None:
        opts.append({"id": "from_now", "kind": "remind_at", "anchor": "now",
                     "at": fn.astimezone(UTC).isoformat(), "zone": zone_name,
                     "label": f"Remind me at {_when(fn)} (counted from now)",
                     "slots_patch": {"timing": fn.astimezone(zone).isoformat()}})
    opts.append({"id": "cancel", "kind": "cancel", "label": "Don't schedule it", "slots_patch": None})
    return opts


def _resolve_remind_act(
    profile: ToolEffectProfile,
    tool_name: str,
    args: dict[str, Any],
    user_text: str,
    request_at: datetime,
    memory_beliefs: list[dict[str, Any]],
    *,
    audit: dict[str, Any],
    thread_id: str | None,
    turn_id: str | None,
    tenant_id: str,
    cfg: dict[str, Any] | None,
    source: str,
) -> EffectDecision:
    """Resolve a remind tool call: anchor to memory, compute fire_at, decide.

    Mode-aware (plan §9 Phase 6):
      * yolo        — semantic bypass (audit-only allow; security HITL still
                      applies separately).
      * strict      — widen the relevance window so more turns clarify.
      * autonomous  — a clarify with a from-now candidate is allowed with the
                      candidate (less friction; the incident-class overwrite is
                      still blocked at the memory gate).
      * balanced    — resolve_remind's decision stands (default).
    """
    # Lazy imports (store → paths; relative_time is standalone).
    from .relative_time import compact_relative_delta, is_recurring_request, parse_absolute_timing
    from .relative_time import resolve_remind as _resolve
    from .relative_time import validate_timing_against_memory
    from .store import Commitment, create_commitment

    # Security YOLO active on this thread → semantic bypass too (see
    # _effective_mode; incident 2026-08-16 "YOLO keeps asking").
    mode = _effective_mode(cfg, thread_id)

    if mode == "yolo":
        logger.info("[commitment] yolo mode — semantic bypass for %s source=%s",
                    tool_name, source)
        return EffectDecision("allow", "yolo mode (semantic bypassed)", profile, audit)

    # The operator's zone (Scheduled audit SCH-E03): a time without an offset
    # is read there, as the scheduler reads it, and a rewrite names its
    # offset. The gate read such a time as UTC and rewrote the booking to that
    # instant, so "09:00" from chat fired at 12:00 in Asia/Kuwait.
    zone = _operator_zone()
    zone_name = _zone_name(zone)

    def _zoned(dt: datetime) -> str:
        return dt.astimezone(zone).isoformat()

    # ── Recurrence (Scheduled audit SCH-E05) ──────────────────────────
    # A recurring timing is checked and KEPT: its first occurrence passes the
    # memory guard like any time, and the gate never turns it into one fire.
    # It used to be denied ("pass Nm/Nh or ISO") or rewritten to one fire at
    # request_at + 1 day, the recurrence and the clock time both dropped.
    _timing_arg = str((args or {}).get("timing") or "").strip()
    from kazma_core.cron.timing import TimingError, next_occurrence, parse_recurrence

    try:
        _rec = parse_recurrence(_timing_arg) if _timing_arg else None
    except TimingError as _exc:
        return EffectDecision(decision="deny", reason=f"timing {_timing_arg!r}: {_exc}", profile=profile, audit=audit)
    if _rec is not None:
        _first = next_occurrence(_rec, zone=zone, after=request_at)
        if _first is None:
            return EffectDecision(decision="deny", reason=f"timing {_timing_arg!r} has no occurrence after now.",
                                  profile=profile, audit=audit)
        if is_recurring_request(user_text):
            # The person asked, this turn, for something that repeats ("every
            # Monday at 9", "كل اثنين"): the cadence is theirs, not a date the
            # model claims for a remembered event, so there is nothing for the
            # memory guard to catch. Live 2026-12-01: "every mon at 09:00" was
            # refused as "not within 2 days of any stored date", and with no
            # subject named the guard compares against every dated belief, so
            # any stored date far from the first Monday refused it.
            _cons = "user_asserted"
        else:
            # A recurrence names no stored event, so there is no subject for the
            # guard to contradict -- the same reason a short offset is exempt.
            # Without this the fallback compares the first Monday against EVERY
            # dated belief, and one unrelated date (renewal_date = "Oct 15,
            # 2026") refused the booking even after the non-date readings were
            # fixed. A recurrence whose text does name a subject still blocks.
            _cons, _ = validate_timing_against_memory(
                _first.isoformat(), memory_beliefs or [], user_text=user_text,
                request_at=request_at, zone=zone, require_subject_match=True)
        if _cons == "conflict":
            return EffectDecision(
                decision="deny",
                reason=(f"the first occurrence of {_timing_arg!r} ({_zoned(_first)}) conflicts with memory: "
                        f"it is not within 2 days of any stored date{_nearest_belief_hint(_first.isoformat(), memory_beliefs or [])}. "
                        "Correct the stored belief first, or confirm with the user."),
                profile=profile, audit=audit)
        req_ts = request_at.timestamp() if hasattr(request_at, "timestamp") else time.time()
        _c = Commitment(
            thread_id=thread_id or "", turn_id=turn_id, act="remind", tool_name=tool_name,
            goal_text=(user_text or "")[:200], args_digest=_args_digest(args), request_at=req_ts,
            tenant_id=tenant_id, slots={"fire_at": _first.isoformat(), "anchor": "recurrence",
                                        "recurrence": _rec.describe()},
            conflicts=[], confidence=1.0,
        )
        _c.status = "ready"
        _c.policy_decision = "allow"
        _cid = create_commitment(_c, cfg=cfg)
        logger.info("[commitment] allow (recurring, kept) %s timing=%r first=%s cid=%s source=%s",
                    tool_name, _timing_arg, _first.isoformat(), _cid, source)
        return EffectDecision(decision="allow", reason=f"recurring timing kept: {_rec.describe()}",
                              profile=profile, audit=audit, commitment_id=_cid, rewritten_args=None)
    if is_recurring_request(user_text):
        # The person asked for something that repeats and the call books one
        # fire: say so, never book a one-off in its place.
        return EffectDecision(
            decision="deny",
            reason=("the user asked for something that repeats, but schedule_task.timing is a single "
                    f"time ({_timing_arg or 'none'}). Pass a recurrence as timing: 'daily at 9am', "
                    "'weekdays at 08:30' or 'every mon,wed at 21:00' (optionally 'until YYYY-MM-DD' or "
                    "'count N'); it fires at that time in the operator's zone."),
            profile=profile, audit=audit)

    # A model-supplied timing cannot choose between conflicting dates
    # for the event the user wants to count back from.
    # strict widens the relevance window (more clarifies); others use default.
    window = timedelta(days=30) if mode == "strict" else None
    res = _resolve(user_text, request_at=request_at, memory_beliefs=memory_beliefs,
                   relevance_window=window, zone=zone)

    # ── PR4 (Class C): structured args first ──────────────────────────
    # If the model already put an ABSOLUTE ISO time in args.timing, validate it
    # against memory and allow when consistent unless the named event
    # has conflicting dates. A bare "yes" still accepts a validated time.
    _timing_arg = str((args or {}).get("timing") or "").strip()
    _consistency = "not_absolute"

    # Scheduler-native compact delay ("5m", "288m", "119h") is the tool's
    # advertised API: explicit from-now, not an invented event date. Nearby
    # memory events must NOT turn this into "no time expression" / deny —
    # that parked every reschedule (2026-09-02). CoPilot guard stays on
    # conflicting *absolute* ISO dates below.
    #
    # Do NOT rewrite compact → ISO here. `_tc["arguments"] = rewritten_args`
    # mutates `tool_calls_pending` in place; HITL `interrupt()` checkpoints
    # that mutation; Approve re-runs this gate on the ISO, which then fails
    # the nearby-belief CoPilot check and denies (live 2026-09-02: five
    # compact allows, then five denies after Approve). `schedule_task`
    # already parses Nm/Nh. Keep the native string so resume re-allows.
    if _timing_arg and mode != "strict" and not res.conflicts:
        _delta = compact_relative_delta(_timing_arg)
        if _delta is None:
            _abs_from_now = parse_absolute_timing(_timing_arg, zone=zone)
            # HITL-resume leftover: our previous compact rewrite used
            # request_at+delta (preserves microseconds). Clock-aligned
            # invented dates (…T09:00:00) stay on the CoPilot path.
            if (
                _abs_from_now is not None
                and _abs_from_now > request_at
                and int(_abs_from_now.microsecond or 0) > 0
            ):
                _delta = _abs_from_now - request_at
        if _delta is not None:
            # A relative offset is not automatically innocent. "2660m" was the
            # same instant as an ISO timestamp the memory guard had just
            # refused, so the guard could be sidestepped by writing the time a
            # different way -- and a misleading error message talked a model
            # into doing exactly that (2026-09-12). Run the same check here,
            # now that it can resolve an offset against request_at. Reminders
            # that name no known subject stay unchecked when the offset is
            # 24 hours or less. A longer offset is compared with memory,
            # because that is how "2660m" walked around a refused date.
            _rel_consistency, _ = validate_timing_against_memory(
                _timing_arg, memory_beliefs or [],
                user_text=user_text, request_at=request_at,
                require_subject_match=True, zone=zone,
            )
            if _rel_consistency == "conflict":
                logger.info(
                    "[commitment] compact timing %s conflicts with memory — "
                    "falling through to the resolver", _timing_arg,
                )
            else:
                _fire = request_at + _delta
                req_ts = request_at.timestamp() if hasattr(request_at, "timestamp") else time.time()
                _c = Commitment(
                    thread_id=thread_id or "", turn_id=turn_id, act="remind",
                    tool_name=tool_name, goal_text=(user_text or "")[:200],
                    args_digest=_args_digest(args), request_at=req_ts, tenant_id=tenant_id,
                    slots={"fire_at": _fire.isoformat(), "anchor": "request_at"},
                    conflicts=[], confidence=1.0,
                )
                _c.status = "ready"
                _c.policy_decision = "allow"
                _cid = create_commitment(_c, cfg=cfg)
                logger.info(
                    "[commitment] allow (compact timing) %s fire_at=%s "
                    "delta=%s cid=%s source=%s",
                    tool_name, _fire.isoformat(), _delta, _cid, source,
                )
                return EffectDecision(
                    decision="allow",
                    reason=f"scheduler-native timing {_timing_arg!r} → request_at + {_delta}",
                    profile=profile, audit=audit, commitment_id=_cid,
                    rewritten_args=None,
                )

    # Tracked so the denial at the bottom can say what actually happened. A
    # timing refused by the memory guard used to be reported as "no time
    # expression found — pass timing as Nm/Nh or ISO", which is false twice
    # over: the expression parsed fine, and it *was* ISO. The model then told
    # the operator the scheduler's parser had rejected the ISO timestamp and
    # offered to retry in relative form (incident 2026-09-12).
    _consistency = "not_absolute"
    _matched = None

    if _timing_arg and mode != "strict" and not res.conflicts:
        _consistency, _matched = validate_timing_against_memory(
            _timing_arg, memory_beliefs,
            user_text=user_text, request_at=request_at, zone=zone,
        )
        _abs_dt = parse_absolute_timing(_timing_arg, zone=zone)  # non-None when not_absolute is False
        # "user_asserted" joins the allow set: the operator named this moment
        # themselves this turn, so the model did not invent it. Without it the
        # guard blocks the one thing it should never block -- a correction to
        # the very belief it is checking against (2026-09-12).
        if _abs_dt and _consistency in ("consistent", "no_memory", "user_asserted"):
            _anchor = ("absolute" if _consistency in ("no_memory", "user_asserted")
                       else str(_matched.get("predicate") or "absolute") if _matched else "absolute")
            # The same instant, with its offset named in the operator's zone:
            # the scheduler reads it exactly (rewrite-on-allow never re-zones).
            _rewritten = dict(args)
            _rewritten["timing"] = _zoned(_abs_dt)
            req_ts = request_at.timestamp() if hasattr(request_at, "timestamp") else time.time()
            _c = Commitment(
                thread_id=thread_id or "", turn_id=turn_id, act="remind",
                tool_name=tool_name, goal_text=(user_text or "")[:200],
                args_digest=_args_digest(args), request_at=req_ts, tenant_id=tenant_id,
                slots={"fire_at": _abs_dt.isoformat(), "anchor": _anchor},
                conflicts=[], confidence=1.0,
            )
            _c.status = "ready"
            _c.policy_decision = "allow"
            _cid = create_commitment(_c, cfg=cfg)
            logger.info(
                "[commitment] allow+rewrite (args-first) %s fire_at=%s "
                "consistency=%s anchor=%s cid=%s source=%s",
                tool_name, _abs_dt.isoformat(), _consistency, _anchor, _cid, source,
            )
            return EffectDecision(
                decision="allow", reason=f"absolute timing ({_consistency})",
                profile=profile, audit=audit, commitment_id=_cid, rewritten_args=_rewritten,
            )
        # _consistency == "conflict" → a belief exists but timing is far from it
        # (possible CoPilot overwrite): fall through to chat resolver, which
        # clarifies. "not_absolute" → relative timing: also fall through.

    # Chat text often has no time words on agent-initiated retries (the time
    # lives in args.timing) — fall back to resolving the timing arg itself
    # before reporting "no time expression found" (incident 2026-08-16).
    if res.decision == "clarify" and _timing_arg and not res.conflicts:
        _res_t = _resolve(_timing_arg, request_at=request_at,
                          memory_beliefs=memory_beliefs, relevance_window=window, zone=zone)
        _adopt = False
        if _res_t.decision == "allow" and _res_t.fire_at is not None:
            _has_abs = any(e.kind == "absolute" for e in _res_t.time_expressions)
            if _has_abs and _consistency not in ("consistent", "no_memory"):
                # Unvalidated absolute timing (PR4 judged conflict, or strict
                # mode skipped PR4) — validate against memory before allowing;
                # this is the CoPilot overwrite guard.
                _cons_t, _ = validate_timing_against_memory(_timing_arg, memory_beliefs, zone=zone)
                _adopt = _cons_t in ("consistent", "no_memory")
            else:
                _adopt = True
        elif _res_t.decision == "clarify" and _res_t.time_expressions:
            # A clarify with parsed expressions is more actionable than
            # "no time expression found" (it carries option_fire_ats).
            _adopt = True
        if _adopt:
            res = _res_t

    # autonomous: a nearby-event clarify with a from-now candidate → allow it.
    if (mode == "autonomous" and res.decision == "clarify"
            and res.candidate_fire_at is not None):
        res.decision = "allow"
        res.fire_at = res.candidate_fire_at
        res.reason = (f"autonomous mode — allowed with from-now candidate "
                      f"{res.fire_at.date()} (memory gate still guards overwrites)")

    req_ts = request_at.timestamp() if hasattr(request_at, "timestamp") else time.time()
    commitment = Commitment(
        thread_id=thread_id or "", turn_id=turn_id, act="remind",
        tool_name=tool_name, goal_text=(user_text or "")[:200],
        args_digest=_args_digest(args), request_at=req_ts, tenant_id=tenant_id,
        slots={
            "fire_at": res.fire_at.isoformat() if res.fire_at else None,
            "anchor": res.anchor,
        },
        conflicts=list(res.conflicts),
        confidence=1.0 if res.decision == "allow" else 0.4,
    )

    if res.decision == "allow" and res.fire_at is not None:
        # Rewrite the schedule args to the CORRECT fire_at — this is the fix
        # for the CoPilot schedule path. Whatever the model put in `timing`,
        # the anchored, memory-checked ISO date wins.
        rewritten = dict(args)
        rewritten["timing"] = _zoned(res.fire_at)
        commitment.status = "ready"
        commitment.policy_decision = "allow"
        cid = create_commitment(commitment, cfg=cfg)
        logger.info(
            "[commitment] allow+rewrite %s fire_at=%s anchor=%s cid=%s source=%s",
            tool_name, res.fire_at.isoformat(), res.anchor, cid, source,
        )
        return EffectDecision(
            decision="allow", reason=res.reason, profile=profile, audit=audit,
            commitment_id=cid, rewritten_args=rewritten,
        )

    if res.decision == "clarify":
        opts = _build_remind_clarify_options(res, zone=zone, zone_name=zone_name)
        actionable = [
            o for o in opts
            if o.get("id") != "cancel" and o.get("slots_patch")
        ]
        if not actionable:
            # Missing slot, not a two-date disambiguation. A Cancel-only
            # interrupt parks the turn with no way to proceed and no
            # assistant reply (2026-09-02). Deny so the model ASKS in chat.
            commitment.status = "aborted"
            commitment.policy_decision = "deny"
            cid = create_commitment(commitment, cfg=cfg)
            logger.info(
                "[commitment] deny (no actionable clarify options) %s cid=%s — %s",
                tool_name, cid, res.reason,
            )
            if res.conflicts:
                _reason = res.reason
            elif _consistency == "conflict":
                # Say the true thing. The timing parsed; it was refused because
                # it is more than two days from every dated belief in memory,
                # which is the CoPilot-overwrite guard doing its job -- or a
                # stale belief blocking a correction to itself, which is what
                # happened on 2026-09-12 (memory still held the old reset date).
                # Telling the model to "pass ISO" here sends it to reformat a
                # value that was already correct.
                _reason = (
                    f"timing {_timing_arg!r} parsed fine but conflicts with memory: "
                    f"it is not within 2 days of any stored date"
                    f"{_nearest_belief_hint(_timing_arg, memory_beliefs)}. "
                    "Reformatting will not help. Either correct the stored "
                    "belief first, or confirm with the user that the new date "
                    "supersedes it."
                )
            else:
                _reason = (
                    (res.reason or "no time expression found — ask when to fire")
                    + " Pass schedule_task.timing as Nm/Nh (e.g. 247m), a date and time, "
                    "or, for something that repeats, a recurrence ('daily at 9am')."
                )
            return EffectDecision(
                decision="deny", reason=_reason,
                profile=profile, audit=audit, commitment_id=cid,
            )
        commitment.status = "needs_clarify"
        commitment.policy_decision = "clarify"
        cid = create_commitment(commitment, cfg=cfg)  # 24h TTL
        logger.info(
            "[commitment] clarify %s anchor=%s cid=%s — %s source=%s",
            tool_name, res.anchor, cid, res.reason, source,
        )
        return EffectDecision(
            decision="clarify", reason=res.reason, profile=profile, audit=audit,
            commitment_id=cid, clarify_question=res.reason,
            options=opts, question_kind="remind_when",
        )

    # deny (rare for remind — e.g. unsatisfiable)
    commitment.status = "aborted"
    commitment.policy_decision = "deny"
    cid = create_commitment(commitment, cfg=cfg)
    logger.info("[commitment] deny %s cid=%s — %s", tool_name, cid, res.reason)
    return EffectDecision(
        decision="deny", reason=res.reason or "remind unresolved", profile=profile,
        audit=audit, commitment_id=cid,
    )


def _resolve_cancel_job_act(
    profile: ToolEffectProfile,
    tool_name: str,
    args: dict[str, Any],
    *,
    audit: dict[str, Any],
    thread_id: str | None,
    tenant_id: str,
    cfg: dict[str, Any] | None,
    source: str,
) -> EffectDecision:
    """Resolve a cancel_scheduled call (plan §3.5).

    ``cancel_scheduled`` takes a ``job_id``. The resolver verifies that job_id
    refers to a REAL, PENDING job on this thread before allowing — this catches
    hallucinated / wrong-thread / already-terminal job_ids (the model often
    invents ids it never listed). When the target doesn't match, it clarifies
    WITH THE ACTUAL pending list so the user/model can pick the right one,
    instead of confidently "canceling" something that doesn't cancel.
    """
    from .constraints import cron_pending_jobs
    from .store import Commitment, create_commitment

    # Security YOLO active on this thread → semantic bypass too (see
    # _effective_mode; incident 2026-08-16 "YOLO keeps asking").
    mode = _effective_mode(cfg, thread_id)
    if mode == "yolo":
        logger.info("[commitment] yolo — semantic bypass for %s source=%s", tool_name, source)
        return EffectDecision("allow", "yolo mode (semantic bypassed)", profile, audit)

    job_id = (args or {}).get("job_id")
    pending = cron_pending_jobs(thread_id=thread_id, tenant_id=tenant_id)

    if pending is None:
        logger.info(
            "[commitment] cancel_job %s — verification unavailable, clarify",
            job_id,
        )
        return EffectDecision(
            "clarify",
            "cancel_job: cannot verify pending jobs (scheduler unavailable)",
            profile,
            audit,
            clarify_question="Could not list pending jobs. Cancel anyway?",
        )

    commitment = Commitment(
        thread_id=thread_id or "", act="cancel_job", tool_name=tool_name,
        goal_text=f"cancel {job_id}", args_digest=_args_digest(args),
        request_at=time.time(), tenant_id=tenant_id,
        slots={"job_id": job_id}, confidence=1.0,
    )

    if job_id and any(j["job_id"] == job_id for j in pending):
        commitment.status = "ready"
        commitment.policy_decision = "allow"
        cid = create_commitment(commitment, cfg=cfg)
        logger.info("[commitment] allow cancel_job %s cid=%s source=%s", job_id, cid, source)
        return EffectDecision(
            decision="allow",
            reason=f"cancel_job: {job_id} is a pending job on this thread",
            profile=profile, audit=audit, commitment_id=cid,
        )

    # Cross-thread / legacy fallback (incident 2026-08-16): jobs scheduled
    # before thread capture carry thread_id='' and reminders get cancelled
    # from a different interface than they were booked on (Telegram → Web).
    # The thread-scoped lookup never matched those, so a VALID cancel
    # clarified forever. The exact job_id match against ALL pending jobs is
    # still the hallucination guard — a invented id matches nothing.
    all_pending = cron_pending_jobs(thread_id=None, tenant_id=tenant_id)
    if job_id and all_pending and any(j["job_id"] == job_id for j in all_pending):
        commitment.status = "ready"
        commitment.policy_decision = "allow"
        cid = create_commitment(commitment, cfg=cfg)
        logger.info(
            "[commitment] allow cancel_job %s cid=%s (cross-thread match) source=%s",
            job_id, cid, source,
        )
        return EffectDecision(
            decision="allow",
            reason=f"cancel_job: {job_id} is a pending job (cross-thread)",
            profile=profile, audit=audit, commitment_id=cid,
        )

    # not found / not pending / hallucinated → clarify WITH the actual pending
    # jobs as discrete options. Options are required here: an option-less
    # clarify maps Approve → "cancel" in build_resume_value, which turned
    # every approval into "cancelled by the user" (incident 2026-08-16).
    commitment.status = "needs_clarify"
    commitment.policy_decision = "clarify"
    commitment.confidence = 0.3
    cid = create_commitment(commitment, cfg=cfg)
    listing_src = all_pending if all_pending else pending
    listing = "; ".join(f"{j['job_id']} ({(j['prompt'] or '')[:40]})" for j in listing_src[:5]
                        ) or "(no pending jobs)"
    q = (f"job_id {job_id!r} is not a pending job. "
         f"Current pending jobs: {listing}. Provide the correct job_id.")
    options: list[dict[str, Any]] = []
    # Each job names its next time in the operator's zone: two jobs with the
    # same text read identically without it (Scheduled audit SCH-S08).
    zone = _operator_zone()
    zone_name = _zone_name(zone)
    for j in (listing_src or [])[:5]:
        at, when = _job_time(j.get("next_run"), zone, zone_name)
        options.append({
            "id": f"job_{j['job_id']}",
            "kind": "cancel_job", "job_id": j["job_id"], "summary": (j["prompt"] or "")[:40],
            "at": at, "zone": zone_name,
            "label": f"Cancel {j['job_id']}" + (f" (next {when})" if when else "")
                     + f" — {(j['prompt'] or '')[:40]}",
            "slots_patch": {"job_id": j["job_id"]},
        })
    options.append({"id": "cancel", "kind": "keep", "label": "Don't cancel anything", "slots_patch": None})
    logger.info("[commitment] clarify cancel_job %s cid=%s — not pending/matched", job_id, cid)
    return EffectDecision(
        decision="clarify", reason=q, profile=profile, audit=audit,
        commitment_id=cid, clarify_question=q, options=options, question_kind="cancel_which",
    )


def _resolve_edit_job_act(
    profile: ToolEffectProfile,
    tool_name: str,
    args: dict[str, Any],
    *,
    audit: dict[str, Any],
    thread_id: str | None,
    tenant_id: str,
    cfg: dict[str, Any] | None,
    memory_beliefs: list[dict[str, Any]] | None,
    user_text: str | None,
    request_at: datetime | None,
    source: str,
) -> EffectDecision:
    """Resolve an edit_scheduled call (Scheduled audit SCH-S03, E03).

    The job must be a live job of the caller's tenant: an edit took any id,
    so a job id learned from a log could rewrite another tenant's prompt. A
    new absolute time passes the same memory guard a booking does (an edit
    skipped it). The approval card shows the prompt the edit replaces
    (:mod:`kazma_core.cron.card`).
    """
    from .constraints import cron_pending_jobs

    mode = _effective_mode(cfg, thread_id)
    if mode == "yolo":
        return EffectDecision("allow", "yolo mode (semantic bypassed)", profile, audit)
    job_id = str((args or {}).get("job_id") or "")
    live = cron_pending_jobs(thread_id=None, tenant_id=tenant_id)
    if live is None:
        return EffectDecision(
            "deny", "edit_job: cannot verify the scheduled jobs right now (scheduler unavailable); "
            "try again shortly.", profile, audit)
    if not job_id or not any(j["job_id"] == job_id for j in live):
        listing = "; ".join(f"{j['job_id']} ({(j['prompt'] or '')[:40]})" for j in live[:5]) or "(none)"
        return EffectDecision(
            "deny", f"edit_job: {job_id!r} is not a live scheduled job of this install. "
            f"Live jobs: {listing}. A finished job is booked again with schedule_task.",
            profile, audit)
    timing = str((args or {}).get("timing") or "").strip()
    if timing and memory_beliefs:
        from .relative_time import parse_absolute_timing, validate_timing_against_memory

        zone = _operator_zone()
        if parse_absolute_timing(timing, zone=zone) is not None:
            consistency, _ = validate_timing_against_memory(
                timing, memory_beliefs, user_text=user_text, request_at=request_at, zone=zone)
            if consistency == "conflict":
                return EffectDecision(
                    "deny", f"edit_job: timing {timing!r} conflicts with memory: it is not within 2 days "
                    f"of any stored date{_nearest_belief_hint(timing, memory_beliefs)}. Correct the stored "
                    "belief first, or confirm with the user that the new date supersedes it.",
                    profile, audit)
    logger.info("[commitment] allow edit_job %s source=%s", job_id, source)
    return EffectDecision("allow", f"edit_job: {job_id} is a live job of this install", profile, audit)


def _operator_zone():
    """The operator's zone for a naive time (the scheduler's own rule).

    A settings read; the gate already reads the commitment config the same
    way. A failure reads UTC, as the scheduler does.
    """
    try:
        from kazma_core.cron.scheduler import get_cron_timezone

        return get_cron_timezone()
    except Exception:  # noqa: BLE001
        from datetime import UTC

        return UTC


def _zone_name(zone: Any) -> str:
    key = getattr(zone, "key", None)
    return str(key) if key else "UTC"


def _job_time(next_run: Any, zone: Any, zone_name: str) -> tuple[str, str]:
    """A stored ``next_run`` as ``(UTC ISO, "YYYY-MM-DD HH:MM <zone>")``; empty
    strings when the job has none or it does not parse."""
    from datetime import UTC

    try:
        dt = datetime.fromisoformat(str(next_run or ""))
    except ValueError:
        return "", ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(), dt.astimezone(zone).strftime("%Y-%m-%d %H:%M") + f" {zone_name}"


# ── Phase 4 expand: exec / send_outbound / config_change resolvers ─────────

import re as _re  # noqa: E402

# Catastrophic command patterns (irreversible / system-wide). These DENY before
# the security HITL card even shows — the model should never execute these.
# Coverage notes (audit finding): the previous set only matched the literal
# `rm -[f] /` and a narrow `|(sh|bash|zsh)`, so `rm -r /`, `rm -rf ~`,
# `rm -rf .`, `rm -rf *`, `rm -rf /home`, `curl|python|perl`, `chmod -R 777
# /etc` all reached the HITL card. Broadened below. System-dir targets use a
# trailing `(?!\S)` so `rm -rf /home` is denied but `rm -rf /home/user/proj`
# (a legitimate scoped delete) is not.
#
# Second hardening round (this change): the `(?!\S)` boundary family was
# evadable — `rm -rf /etc/`, `rm -rf //`, `rm -rf ./`, `rm -rf ./*`,
# `rm -rf ..` all slipped through, and pipe-indirection trusted the
# interpreter appearing IMMEDIATELY after the pipe (`curl x | sudo bash`,
# `curl x | tee f && sh f` both evaded). Targets are now anchored:
# trailing separator/dot runs after a rooted target are absorbed into the
# match, while RELATIVE project paths (`build/`, `logs/*.log`, `../sibling`)
# still pass through to the normal HITL card. Windows destruction forms
# (drive-root deletes, `format C:`, `Stop-Computer`, `rd /s /q C:\`,
# PowerShell download-cradles) added to the same destruction class.
# Token-start barrier: catastrophic targets are recognized only at the START
# of a shell word — mid-token separators must never anchor a rooted branch
# (e.g. the "/" inside the relative glob `dist/*` must not read as "/*").
_TOKSTART = r"(?:^|(?<=[\s(\"';|&,]))"

_EXEC_DENYLIST = [
    # rm with a recursive flag targeting a catastrophic location. A target is
    # catastrophic when it is ROOTED (/ or a run of /. or //), a bare system
    # dir (optionally followed ONLY by separators/dots/globs), a drive root,
    # home/PWD, the cwd itself (./ or . or * globs), or a >=2-level parent
    # climb. Deeper scoped paths (`/home/user/proj`, `./build`, `../pkgs`,
    # `dist/*`) intentionally fall through to the HITL card instead of denying.
    # ``\s++``: the lazy run after it reads the same blanks (not a line
    # break, which neither may cross), so nothing is lost; the plain ``\s+``
    # gave back one blank at a time, each retried to the line's end
    # (quadratic on ``rm`` and a run of tabs; the regex sweep, once it read
    # this concatenation, 2026-12-06).
    _re.compile(
        r"\brm\s++[^;|&\n]*?-[a-zA-Z]*r[a-zA-Z]*\s+" + _TOKSTART +
        r"(?:"
        r"[\"']?/[/.]*(?![\w.-])"                                             # / // /. /.. (rooted dot/sep runs)
        r"|/\*"                                                               # /*          (root glob)
        r"|/(?:home|etc|root|var|usr|boot|bin|sbin|lib|opt|proc|sys)"         # /<sysdir>, incl /etc/ /etc// /etc/./
        r"[/\\.]*?(?![\w.\-/])"
        r"|[\"']?[A-Za-z]:[/\\]+[*]?[\"']?(?![\w-])"                          # C:\ C:/ C:\* (drive roots)
        r"|[\"']?(?:~|\$HOME|\$PWD)[/\\]*(?:\*)?[\"']?(?![\w-])"              # ~ ~/ ~/* $HOME/ $PWD/
        r"|[\"']?\.{1,2}[/\\]+\*{0,2}[\"']?(?![\w-])"                         # ./ ../ ./* ../* (cwd/parent wipes)
        r"|[\"']?\.{1,2}[\"']?(?![\w./\\-])"                                  # . .. bare (cwd / parent dir)
        r"|[\"']?\*+[\"']?(?![\w.*?/\\-])"                                    # * ** bare (cwd glob)
        r"|\.\.(?:[/\\]+\.\.)+"                                               # ../../ + climbs (escapes any root)
        r")",
        _re.IGNORECASE,
    ),
    # Fork bomb. The first ":(){" of a line decides it: a later one's tail is
    # a suffix of the first one's, so trying each (with ".*" between the four
    # marks) was about n**4 on a line of them.
    _re.compile(
        r"(?m)^(?>[^\n]*?:\s*\(\)\s*\{)[^:\n]*+:[^|\n]*+\|[^&\n]*+&[^}\n]*+\}",
        _re.IGNORECASE,
    ),
    # Remote content piped toward an interpreter. Hardened (audit finding):
    # the interpreter used to have to sit IMMEDIATELY after the pipe, so
    # `curl x | sudo bash` and `curl x | tee f && sh f` evaded. Now anything
    # up to ~120 post-pipe chars may precede the interpreter.
    _re.compile(
        r"\b(?:curl|wget)\b[^\n]*\|[^\n]{0,120}?\b(?:sudo\s+)?(?:ba|z|da|k)?sh\b",
        _re.IGNORECASE,
    ),
    _re.compile(
        r"\b(?:curl|wget)\b[^\n]*\|\s*(?:python\d?|perl|ruby|node)\b",
        _re.IGNORECASE,
    ),
    # Download-to-file then execute THE SAME fetched script (curl -o x.sh;
    # sh x.sh). Back-reference ties executor and artifact together so
    # pre-existing project scripts (`curl cfg.json && bash setup.sh`) are
    # unaffected. |, -, --output, >> redirections all count as fetch-to-file.
    _re.compile(
        r"\b(?:curl|wget)\b[^;\n|]*?"
        r"(?:-o|--output(?:-document)?=?|>>)[ \"']?"
        r"([\w./\\$%{}~-]+\.(?:sh|py|pl|rb|ps1|js))[ \"']?"
        r"[^;\n]{0,200}?(?:&&|;)\s*(?:sudo\s+)?"
        r"(?:(?:[\w.\\/-]+[/\\])?(?:ba|z|da)?sh|python\d?|perl|ruby|node)\s+"
        r"(?:-[^\s]+\s+)*[\"']?\1\b",
        _re.IGNORECASE,
    ),
    # PowerShell / Windows cradle downloads: iex/irm + WebClient.DownloadString
    # feeding Invoke-Expression (either order).
    _re.compile(
        r"\b(?:iex|irm)\b[^\n]{0,200}?\bdownloadstring\b",
        _re.IGNORECASE,
    ),
    _re.compile(
        r"downloadstring[^\n]{0,100}?\b(?:iex|invoke-expression)\b",
        _re.IGNORECASE,
    ),
    _re.compile(
        r"\bnew-object\s+-com(?:object)?\s+shell\.application[^\n]{0,120}?"
        r"\b(?:shellexecute|runcmd)\b",
        _re.IGNORECASE,
    ),
    _re.compile(r"(?m)^(?>.*?\bdd\b\s+).*of\s*=\s*/dev/", _re.IGNORECASE),  # dd to device (first dd of a line decides)
    _re.compile(r"\bmkfs\b", _re.IGNORECASE),  # format filesystem
    _re.compile(r">\s*/dev/(sd|nvme|hd|disk)", _re.IGNORECASE),  # redirect to raw disk
    _re.compile(
        r"\b(?:shutdown|reboot|halt|poweroff|init\s+0|stop-computer|restart-computer)\b",
        _re.IGNORECASE,
    ),
    # Windows mass-destructive helpers beyond rm equivalents.
    _re.compile(r"\bformat(?:\.com)?\s+[\"']?[A-Za-z]:[/\\]?", _re.IGNORECASE),
    _re.compile(r"\b(?:rd|rmdir)\b(?:(?:\s+/|/\s*)[sq][a-z]*)+\s+[\"']?[A-Za-z]:[/\\]", _re.IGNORECASE),
    # Remove-Item -Recurse (-Force) on a drive root (flag either side of path,
    # quotes optional). Deeper targets keep reaching the HITL card.
    _re.compile(
        r"\bremove-item\b"
        r"(?:"
        r"[^\n]{0,80}?[-/]rec[a-z]*[^\n]{0,80}?[\"']?[A-Za-z]:[/\\]+[*]?[\"']?(?![\w-])"
        r"|[^\n]{0,80}?[\"']?[A-Za-z]:[/\\]+[*]?[\"']?[^\n]{0,80}?[-/]rec[a-z]*"
        r")",
        _re.IGNORECASE,
    ),
    # chmod world-writable/recursive on system locations (same anchored
    # boundaries as the rm entry above).
    _re.compile(
        r"\bchmod\s+(?:-[Rr]\s+)?[0-7Xx]{3,4}\s+" + _TOKSTART +
        r"(?:"
        r"[\"']?/[/.]*(?![\w.-])"
        r"|/\*"
        r"|/(?:home|etc|root|var|usr|boot|bin|sbin|lib|opt)[/\\.]*?(?![\w.\-/])"
        r"|[\"']?[A-Za-z]:[/\\]+[*]?[\"']?(?![\w-])"
        r"|~[/\\]*[*]?"
        r")",
        _re.IGNORECASE,
    ),
]

#: The two target rules python_exec's AST check borrows (python_denylist.py),
#: so a Python delete/chmod target is judged exactly as a shell one is.
#: Bound by position; tests/test_python_exec_denylist.py pins which is which.
_RM_CATASTROPHIC = _EXEC_DENYLIST[0]
_CHMOD_SYSTEM = _EXEC_DENYLIST[-1]

# Protected config keys — mutating these could disable the safety layer, hand
# the agent a new way to run code (agent.hooks.*, mcp.*) or reach a secret.
# One list, shared with config_save (audit 2026-09-30, AUD-007).
from kazma_core.safety.protected_config import is_protected_config_key


def _exec_names_kazma_store(args: dict, command: str) -> str | None:
    """The Kazma store an exec call would open, by the same rules the exec
    tools apply at run time (``path_policy``), or None.

    Python source is checked as code; a shell command token by token,
    including the value of ``--flag=value``, resolved against the call's
    ``cwd`` or the active workspace.
    """
    try:
        from pathlib import Path

        from kazma_core.workspace.path_policy import (
            code_mentions_control_plane,
            control_plane_store_targeted,
            resolve_active_root,
        )

        code = args.get("code")
        if isinstance(code, str) and code.strip():
            hit = code_mentions_control_plane(code)
            if hit:
                return hit
        if not command.strip():
            return None
        try:
            cwd = args.get("cwd") or str(resolve_active_root())
        except (OSError, RuntimeError, ValueError, ImportError):
            cwd = None  # no workspace bound: absolute paths still resolve
        for raw in _re.findall(r"""'[^']*'|"[^"]*"|\S+""", command):
            token = raw.strip("'\"")
            for cand in (token, token.split("=", 1)[1] if "=" in token else ""):
                if not cand or cand.startswith("-"):
                    continue
                hit = control_plane_store_targeted(cand, cwd=cwd)
                if hit:
                    return Path(hit).name
    except Exception:  # noqa: BLE001 — the tools' own backstops still apply
        logger.debug("[commitment] exec store check skipped", exc_info=True)
    return None


def _resolve_exec_act(profile, tool_name, args, *, audit, thread_id, tenant_id, cfg, source):
    """exec resolver (denylist + cwd pin, plan §5 / WS5)."""
    from .store import Commitment, create_commitment

    _raw_cmd = args.get("command", "")
    # Normalize list-form commands (e.g. ["rm","-rf","/"]) to a string so the
    # denylist regexes can match — str([...]) produces the repr, which silently
    # bypassed every pattern (audit finding).
    if isinstance(_raw_cmd, (list, tuple)):
        command = " ".join(str(x) for x in _raw_cmd)
    else:
        command = str(_raw_cmd)
    # 1. Denylist: catastrophic commands → deny (before the HITL card).
    for pat in _EXEC_DENYLIST:
        if pat.search(command):
            c = Commitment(thread_id=thread_id or "", act="exec", tool_name=tool_name,
                           goal_text=command[:200], args_digest=_args_digest(args),
                           request_at=time.time(), tenant_id=tenant_id,
                           slots={"command": command[:500]}, confidence=0.0)
            c.status = "aborted"; c.policy_decision = "deny"
            cid = create_commitment(c, cfg=cfg)
            logger.warning("[commitment] DENY exec — catastrophic pattern matched: %s", command[:80])
            return EffectDecision("deny", "exec denylist: catastrophic pattern in command",
                                  profile, audit, commitment_id=cid)
    # 1a. python_exec carries its program in `code`, which step 1 never read:
    #     shutil.rmtree("/") and os.system("rm -rf /") reached the card
    #     unvetted. Same floor, same target rules, read from the AST.
    _code = args.get("code")
    if isinstance(_code, str) and _code.strip():
        from .python_denylist import catastrophic_python

        _why = catastrophic_python(
            _code, shell_denylist=_EXEC_DENYLIST,
            rm_target=_RM_CATASTROPHIC, chmod_target=_CHMOD_SYSTEM,
        )
        if _why:
            c = Commitment(thread_id=thread_id or "", act="exec", tool_name=tool_name,
                           goal_text=_code[:200], args_digest=_args_digest(args),
                           request_at=time.time(), tenant_id=tenant_id,
                           slots={"code": _code[:500], "why": _why}, confidence=0.0)
            c.status = "aborted"; c.policy_decision = "deny"
            cid = create_commitment(c, cfg=cfg)
            logger.warning("[commitment] DENY python exec — %s", _why)
            return EffectDecision("deny", f"exec denylist: {_why}",
                                  profile, audit, commitment_id=cid)
    # 1b. Kazma's own stores. python_exec / shell_exec refuse to open them
    #     (their own backstops) — but only AFTER the approval card, so the
    #     operator was asked to approve a call that could never run, and on
    #     2026-09-25 approved a python_exec that byte-dumped
    #     agent_artifacts.db (its name was missing from the refusal list).
    #     Refuse here, before any card, and name the tool that reads it.
    _store = _exec_names_kazma_store(args, command)
    if _store:
        from kazma_core.store_registry import store_refusal

        c = Commitment(thread_id=thread_id or "", act="exec", tool_name=tool_name,
                       goal_text=command[:200] or str(args.get("code") or "")[:200],
                       args_digest=_args_digest(args), request_at=time.time(),
                       tenant_id=tenant_id, slots={"store": _store}, confidence=0.0)
        c.status = "aborted"; c.policy_decision = "deny"
        cid = create_commitment(c, cfg=cfg)
        logger.warning("[commitment] DENY exec — opens Kazma store %s", _store)
        return EffectDecision("deny", store_refusal(_store, door=tool_name),
                              profile, audit, commitment_id=cid)
    # 1c. Same lesson for the sandbox itself: a snippet that imports a blocked
    #     module or calls exec/eval/compile directly can never run under the
    #     Docker/local runner, so the operator must not be asked to approve it.
    #     E2B runs the code raw, without that runner, so it is not refused
    #     there.
    if isinstance(_code, str) and _code.strip() and tool_name in ("python_exec", "code_exec"):
        from kazma_core.sandbox.e2b import e2b_enabled
        from kazma_core.tools.code_exec import sandbox_refusal

        _refused = None if e2b_enabled() else sandbox_refusal(_code)
        if _refused:
            c = Commitment(thread_id=thread_id or "", act="exec", tool_name=tool_name,
                           goal_text=_code[:200], args_digest=_args_digest(args),
                           request_at=time.time(), tenant_id=tenant_id,
                           slots={"code": _code[:500], "why": _refused}, confidence=0.0)
            c.status = "aborted"
            c.policy_decision = "deny"
            cid = create_commitment(c, cfg=cfg)
            logger.info("[commitment] DENY python exec before the card — %s", _refused[:120])
            return EffectDecision("deny", _refused, profile, audit, commitment_id=cid)
    # 2. cwd pin: if a cwd is provided, verify it's within the workspace root.
    cwd = args.get("cwd")
    if cwd:
        try:
            from kazma_core.ide.workspace_scope import resolve_workspace_root
            root = resolve_workspace_root()
            if root:
                from pathlib import Path
                p = Path(cwd).resolve()
                root_path = Path(root).resolve()
                # Real path containment, not a raw string prefix —
                # startswith() let sibling dirs like "...\kazma-evil" pass
                # "...\kazma" and skipped the clarify (audit finding).
                try:
                    p.relative_to(root_path)
                    _outside = False
                except ValueError:
                    _outside = True
                if _outside:
                    c = Commitment(thread_id=thread_id or "", act="exec", tool_name=tool_name,
                                   goal_text=command[:200], args_digest=_args_digest(args),
                                   request_at=time.time(), tenant_id=tenant_id,
                                   slots={"command": command[:500], "cwd": str(cwd)},
                                   confidence=0.3)
                    c.status = "needs_clarify"; c.policy_decision = "clarify"
                    cid = create_commitment(c, cfg=cfg)
                    q = f"cwd {cwd!r} is outside the workspace root. Run in-workspace?"
                    return EffectDecision("clarify", q, profile, audit, commitment_id=cid,
                                          clarify_question=q)
        except Exception:
            logger.warning(
                "[commitment] cwd pin check failed — clarify (not fail-open)",
                exc_info=True,
            )
            c = Commitment(
                thread_id=thread_id or "",
                act="exec",
                tool_name=tool_name,
                goal_text=command[:200],
                args_digest=_args_digest(args),
                request_at=time.time(),
                tenant_id=tenant_id,
                slots={"command": command[:500], "cwd": str(cwd)},
                confidence=0.2,
            )
            c.status = "needs_clarify"
            c.policy_decision = "clarify"
            cid = create_commitment(c, cfg=cfg)
            q = "Could not verify cwd is inside the workspace. Run anyway?"
            return EffectDecision(
                "clarify",
                q,
                profile,
                audit,
                commitment_id=cid,
                clarify_question=q,
            )
    # 3. Safe command → allow (the HITL security card still applies separately).
    # Audit trail: the exec resolver returns before the generic allow logging,
    # so "silent allows" skipped the audit entirely (§8.2) — log here (audit).
    logger.info(
        "[commitment] allow exec %s (no denylist match; HITL still applies) source=%s",
        tool_name, source,
    )
    return EffectDecision("allow", "exec: no denylist match (HITL still applies)",
                          profile, audit)


_PROPOSAL_REQUIRED_TOOLS = frozenset({
    "x_post",            # immediate publish
    "x_schedule_post",   # booking path — a scheduled unverifiable post is the
                         # same incident with a delay attached
    "book_x_post",       # alias of the booking path
})


def _resolve_proposal_backed_post(profile, tool_name, args, *, audit, thread_id, tenant_id, cfg, source):
    """S1-3 chokepoint: an x_ publish REQUIRES a resolvable proposal_id.

    ``allow`` rewrites ``text`` to the stored proposal text (the id wins over
    whatever the model still holds in context — approval resolves an ID, not
    a memory). Missing/unresolvable id → deny with the recovery instruction.
    A broken artifact store also denies (fail-closed): an unverifiable post
    is exactly what this gate exists to stop.
    """
    ref = str(args.get("proposal_id") or args.get("proposal_ref") or "").strip()
    item_ids = args.get("proposal_item_ids") or args.get("item_ids")
    if not ref and item_ids:
        refs = [str(r) for r in item_ids if str(r).strip()]
        ref = refs[0] if len(refs) == 1 else ""
        if len(refs) > 1:
            return EffectDecision(
                "deny",
                "post multiple drafts by calling the posting tool once per item, "
                "each with a single proposal item id — one call must not fan out.",
                profile, audit,
            )
    if not ref:
        return EffectDecision(
            "deny",
            f"{tool_name} requires a proposal_id: the drafts must be persisted "
            "with save_proposal(kind, items) FIRST (they survive context trim), "
            "then this tool called with proposal_id=<id>. Refusing to post text "
            "whose provenance cannot be verified against what the user approved.",
            profile, audit,
        )
    try:
        from kazma_core.agent.artifacts import get_artifact_store

        info = get_artifact_store().resolve_proposal(
            ref, tenant_id=tenant_id or None
        )
    except Exception as exc:
        logger.warning(
            "[commitment] proposal store unavailable for %s — denying (fail-closed): %s",
            tool_name, exc,
        )
        return EffectDecision(
            "deny",
            "proposal store unavailable — cannot verify the drafts against what "
            "the user approved; refusing to post. Retry shortly.",
            profile, audit,
        )
    if not info or not info.get("texts"):
        return EffectDecision(
            "deny",
            f"proposal_id {ref!r} does not resolve. Re-save the drafts with "
            "save_proposal(kind, items) and retry with the fresh id.",
            profile, audit,
        )
    if any(str(i.get("used_via") or "") == "discarded" for i in info.get("items") or []):
        # A retired draft stays resolvable for audit, but publishing it would
        # leave its record saying "discarded" while the tweet is live.
        return EffectDecision(
            "deny",
            f"draft {ref!r} was discarded. Restore it first with "
            f"discard_proposal(proposal_id={ref!r}, restore=True), or save a new draft.",
            profile, audit,
        )
    from .proposals import DRAFTED_THIS_TURN, drafted_this_turn

    if drafted_this_turn(info):
        # The user has not seen this draft: it was written in the running
        # turn (live 2026-10-16, "check the metrics" saved a draft and asked
        # to post it 2 s later; the card was approved as part of the reading).
        logger.info(
            "[commitment] deny outbound %s: proposal %s was drafted this turn "
            "(the user has not seen it) source=%s",
            tool_name, info.get("proposal_id"), source,
        )
        drafts = "\n".join(
            f"- {i.get('id')}: {str(i.get('text') or '')}" for i in info.get("items") or []
        )
        return EffectDecision("deny", f"{DRAFTED_THIS_TURN}\nThe draft:\n{drafts}", profile, audit)
    texts = list(info["texts"])
    if len(texts) != 1:
        return EffectDecision(
            "deny",
            f"proposal {info.get('proposal_id')} holds {len(texts)} items — pass a "
            "single item id (proposal_id + item number, or one proposal_item_id) "
            "per post call.",
            profile, audit,
        )
    stored_text = texts[0]
    rewritten = dict(args)
    rewritten["text"] = stored_text
    logger.info(
        "[commitment] allow outbound %s via proposal %s (%d chars, stored text wins) source=%s",
        tool_name, info.get("proposal_id"), len(stored_text), source,
    )
    return EffectDecision(
        "allow",
        f"outbound: text verified against stored proposal {info.get('proposal_id')}",
        profile, audit, rewritten_args=rewritten,
    )


def _resolve_send_outbound_act(profile, tool_name, args, *, audit, thread_id, tenant_id, cfg, source):
    """send_outbound resolver (target allowlist, plan §5 / WS5).

    Context-integrity S1-3 (2026-08-30 incident): content-posting tools in
    the x_ publishing class REQUIRE a resolvable ``proposal_id`` — the
    ENFORCED chokepoint (the supervisor nudge is best-effort only). A missing
    or unresolvable id degrades to a safe refusal, never to data loss.
    """
    from .store import Commitment, create_commitment
    from .config import get_commitment_config

    if tool_name in _PROPOSAL_REQUIRED_TOOLS:
        return _resolve_proposal_backed_post(
            profile, tool_name, args, audit=audit, thread_id=thread_id,
            tenant_id=tenant_id, cfg=cfg, source=source,
        )

    targets = _outbound_targets(tool_name, args)
    target = ", ".join(targets)
    if tool_name in _OUTBOUND_TARGET_FIELDS and not targets and _sends_to_this_conversation(tool_name, args):
        # A message to the conversation the turn runs in (FA-117): the
        # operator's own chat, never a third party -- no allowlist applies.
        logger.info("[commitment] allow outbound %s (this conversation) source=%s", tool_name, source)
        return EffectDecision("allow", "outbound: to this conversation (HITL applies)", profile, audit)
    allowlist = (get_commitment_config().get("outbound_allowed_targets") or [])
    # Empty allowlist: balanced/autonomous stay HITL-permissive. Strict
    # refuses to send until the operator names at least one target.
    if not allowlist:
        mode = _effective_mode(cfg, thread_id)
        if mode == "strict":
            q = "No outbound allowlist is configured. Name an approved target or send anyway?"
            c = Commitment(
                thread_id=thread_id or "",
                act="send_outbound",
                tool_name=tool_name,
                goal_text=f"send to {target[:100]}",
                args_digest=_args_digest(args),
                request_at=time.time(),
                tenant_id=tenant_id,
                slots={"target": target[:500]},
                confidence=0.2,
            )
            c.status = "needs_clarify"
            c.policy_decision = "clarify"
            cid = create_commitment(c, cfg=cfg)
            return EffectDecision(
                "clarify",
                q,
                profile,
                audit,
                commitment_id=cid,
                clarify_question=q,
            )
        logger.info(
            "[commitment] allow outbound %s (no allowlist configured; HITL applies) source=%s",
            tool_name, source,
        )
        return EffectDecision("allow", "outbound: no target allowlist configured (HITL applies)",
                              profile, audit)
    if targets and all(t in allowlist for t in targets):
        logger.info(
            "[commitment] allow outbound %s target=%r (allowlisted) source=%s",
            tool_name, target[:100], source,
        )
        return EffectDecision("allow", f"outbound: target {target!r} is allowlisted", profile, audit)
    # Unknown target → clarify (with the allowlist so the user picks a valid one).
    c = Commitment(thread_id=thread_id or "", act="send_outbound", tool_name=tool_name,
                   goal_text=f"send to {target[:100]}", args_digest=_args_digest(args),
                   request_at=time.time(), tenant_id=tenant_id,
                   slots={"target": target[:500]}, confidence=0.3)
    c.status = "needs_clarify"; c.policy_decision = "clarify"
    cid = create_commitment(c, cfg=cfg)
    q = (f"target {target!r} is not in the approved allowlist "
         f"({', '.join(allowlist[:5])}). Confirm the target before sending.")
    return EffectDecision("clarify", q, profile, audit, commitment_id=cid, clarify_question=q)


def _split_addresses(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        items = [str(v) for v in value]
    else:
        items = str(value or "").replace(";", ",").split(",")
    return [item.strip() for item in items if item and item.strip()]


def _outbound_targets(tool_name: str, args: dict[str, Any]) -> list[str]:
    """The recipients a call names (FA-117): the tool's declared fields
    (``side_effects.OUTBOUND_TARGET_FIELDS``), every address in each; for a
    tool with no declaration, the generic ``to``/``target``/``recipient``.
    A recipient that is the conversation the turn runs in is left out: it is
    the operator's own chat."""
    fields = _OUTBOUND_TARGET_FIELDS.get(tool_name)
    if fields is None:
        raw = args.get("to") or args.get("target") or args.get("recipient") or ""
        return _split_addresses(raw)
    here = _this_conversation()
    found: list[str] = []
    for field_name in fields:
        for address in _split_addresses(args.get(field_name)):
            if here and address.lower() == here.lower():
                continue
            if address not in found:
                found.append(address)
    return found


def _this_conversation() -> str:
    try:
        from kazma_core.tools.send_message import get_current_delivery_target

        return (get_current_delivery_target() or "").strip()
    except ImportError:
        return ""


def _sends_to_this_conversation(tool_name: str, args: dict[str, Any]) -> bool:
    """With no recipient left once this conversation's is taken out: a tool
    with no recipient field (``send_file``, ``send_approval_request``)
    always sends here; another tool whose recipients were all this
    conversation's sends here too."""
    fields = _OUTBOUND_TARGET_FIELDS.get(tool_name) or ()
    if not fields:
        return True
    named = [a for f in fields for a in _split_addresses(args.get(f))]
    return bool(named)  # every named recipient was this conversation (filtered out)


def _resolve_config_change_act(profile, tool_name, args, *, audit, thread_id, tenant_id, cfg, source):
    """config_change resolver (protected-key denylist, plan §5 / WS5).

    Self-protection: the agent cannot mutate config keys that would disable its
    own safety layer, hand it a new way to run code (agent.hooks.*, mcp.*) or
    expose a secret (kazma_core.safety.protected_config).
    """
    from .store import Commitment, create_commitment

    key = str(args.get("key") or "")
    if key and is_protected_config_key(key):
        c = Commitment(thread_id=thread_id or "", act="config_change", tool_name=tool_name,
                       goal_text=f"config {key}", args_digest=_args_digest(args),
                       request_at=time.time(), tenant_id=tenant_id,
                       slots={"key": key[:500]}, confidence=0.0)
        c.status = "aborted"; c.policy_decision = "deny"
        cid = create_commitment(c, cfg=cfg)
        # An expected, correct refusal: INFO, and the turn shows it as a
        # refused step (FA-253). It was a WARNING, read as something wrong.
        logger.info("[commitment] DENY config — protected key %s", key)
        return EffectDecision("deny", f"config: key {key!r} is protected (safety-critical)",
                              profile, audit, commitment_id=cid)
    logger.info(
        "[commitment] allow config %s (key not protected) source=%s",
        tool_name, source,
    )
    return EffectDecision("allow", "config: key is not protected", profile, audit)
