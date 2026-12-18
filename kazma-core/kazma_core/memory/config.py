"""Memory configuration — single source of truth.

Precedence (highest wins):
  1. ConfigStore keys (``memory.*``) — TUI / Settings / runtime toggles
  2. ``kazma.yaml`` ``memory:`` block — file defaults
  3. Hard-coded defaults

All chat-memory gates (enabled, per-turn RAG, auto-store, top-k) MUST read
through :func:`read_memory_cfg` so the TUI ``memory.enabled`` toggle is real.
"""

from __future__ import annotations

import logging
import math
from typing import Any

__all__ = [
    "DEFAULT_MEMORY_CFG",
    "RELEARN_EMPTIED_FACTS_KEY",
    "memory_auto_store_enabled",
    "memory_auto_store_mode",
    "memory_enabled",
    "memory_per_turn_enabled",
    "memory_retrieval_top_k",
    "memory_v2_enabled",
    "read_memory_cfg",
    "set_memory_flag",
]

logger = logging.getLogger(__name__)

DEFAULT_MEMORY_CFG: dict[str, Any] = {
    "enabled": True,
    "per_turn_retrieval": True,
    "auto_store": True,
    "auto_store_mode": "both",
    "tenant_mode": "shared",
    "retrieval_top_k": 5,
    "max_context_tokens": 1_000_000,  # token_counter.DEFAULT_CONTEXT_WINDOW
    "provenance": True,
    "consolidation": {
        "enabled": True,
        "use_llm": True,
        "min_user_chars": 24,
        "every_n_turns": 1,
        "skip_adapter_if_auto_stored": True,
        "skip_llm_if_auto_stored": True,
        "skip_llm_in_demo": True,
    },
    # ── Memory V2 cognitive engine (bi-temporal beliefs + tiers + PPR) ──
    # All keys flow through ConfigStore so the TUI/Settings panel can
    # surface and toggle them (AGENTS.md §8 single-source-of-truth rule).
    # use_new_stack=True: V2 is the active stack. Flip to False only disables
    # V2 injection/post-turn (V1 RRF stack was removed — no legacy rollback).
    "v2": {
        "use_new_stack": True,
        # Phase A: bump access_count on successful recall hits
        "access_bump_enabled": True,
        # Phase A: score boost for same-session episodes (RRF units)
        "session_boost": 0.35,
        # Phase B: tag hit sources (fts5/dense/ppr/session_boost) in metadata.
        # Industry default ON so operators see chat Memory context without a hunt.
        "explain_recall": True,
        # Archived memories stay recallable, their fused score times this
        # (0.1-1.0). Fused scores are reciprocal ranks 1.6 % apart at the top:
        # 0.98 is about one place behind an active memory that matches as well.
        # (The 400-row dense_belief_candidate_cap is gone: every belief is scored.)
        "archived_recall_weight": 0.98,
        # How long a recall waits for the question's embedding (seconds,
        # 0.5-60): past it, keyword search only, marked degraded (Memory audit
        # M16 -- a hanging embedder could hold a turn for minutes).
        "recall_deadline_s": 5.0,
        # The Postgres mirror: each 15-minute pass pushes what changed (the
        # outbox); every this many hours (1-168) it compares every row too
        # (Memory audit M31).
        "mirror_verify_hours": 24,
        # Working-tier TTL (hours) — macro_sleep demotes stale working → episodic
        "working_ttl_hours": 24,
        # Merge Knowledge Library into chat path (inject labeled KB + memory)
        "merge_knowledge_into_chat": True,
        # Source trust weights (memory.provenance: a fact the user stated
        # yields only to the user's own words; the weights rank recall)
        "trust_weight_user": 1.0,
        "trust_weight_user_stated": 0.90,
        "trust_weight_tool": 0.85,
        "trust_weight_agent": 0.65,
        "trust_weight_llm": 0.60,
        # The V_retention blend weights and decay λs lived here. No rule read
        # them, and the λs were per-second (a "general" memory's usage term
        # halved every ~70 s); removed with compute_retention on 2026-09-23.
        # memory_class derivation thresholds (resolution #4) — a label on
        # belief metadata; memory_class is DERIVED, no schema column.
        "identity_min_importance": 4,
        "ephemeral_max_importance": 2,
        # Tier TTLs (days)
        "recall_ttl_days": 90,
        "episodic_ttl_days": 30,
        "recall_demote_idle_days": 30,     # no access → demote recall→episodic
        "archive_after_days": 180,         # superseded belief → beliefs_archive
        # Tier promotion/demotion rules
        "promote_to_recall_min_importance": 3,
        "promote_to_recall_min_access": 2,
        # Procedural DAG confidence (Laplace §4.2)
        "procedural_quarantine_threshold": 0.40,
        "procedural_quarantine_min_trials": 3,
        # Local Ego-Graph PPR (§5.1)
        "ppr_alpha": 0.15,
        "ppr_max_iter": 15,
        "ppr_max_nodes": 200,
        "ppr_seed_k": 10,
        # BFS neighborhood for belief multi-hop (HippoRAG-style; 3 captures A→B→C)
        "ppr_hop_radius": 3,
        # LLM extraction cost-gate. The micro_consolidation queue task runs
        # the LLM belief extractor; these knobs throttle it so it doesn't
        # fire on every single turn (one extra LLM call per turn is costly
        # at scale). extraction_every_n_turns=1 = every turn; 3 = every 3rd.
        # skip_llm_if_heuristic_extracted=True skips the LLM pass when the
        # sync heuristic extractor already found ≥1 belief this turn.
        "extraction_every_n_turns": 1,
        "skip_llm_if_heuristic_extracted": False,
        # Weekly topic summaries (plan C2, topic_summaries.py): once a week has
        # ended, one model call per topic of at least summaries_min_turns
        # turns, at most summaries_max_per_week topics a week (largest first).
        "summaries_enabled": True,
        "summaries_min_turns": 4,
        "summaries_max_per_week": 24,
        # Entity resolution (§5.2 micro-consolidation)
        "entity_vector_merge_threshold": 0.12,
        # The "memory old turn damage" sweep counts facts another turn's
        # forget emptied by number while their own turn is remembered
        # (memory/old_turn_damage.py). On, it queues that turn's deep fact
        # pass again, a few a pass: one model call each. Off unless the owner
        # turns it on.
        "relearn_emptied_facts": False,
    },
}

# ConfigStore keys ↔ nested yaml fields
_STORE_KEYS = (
    "enabled",
    "per_turn_retrieval",
    "auto_store",
    "auto_store_mode",
    "tenant_mode",
    "retrieval_top_k",
    "max_context_tokens",
    "provenance",
)


def _read_yaml_memory() -> dict[str, Any]:
    """The install's ``memory`` block (``config_loader``: cached, install root)."""
    try:
        from kazma_core.config_loader import install_yaml_section

        return install_yaml_section("memory")
    except Exception:
        logger.debug("[memory.config] yaml read failed", exc_info=True)
    return {}


def _read_store_overlay() -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        for key in _STORE_KEYS:
            val = store.get(f"memory.{key}")
            if val is not None:
                out[key] = val
        # Nested consolidation flags (TUI Settings Phase 3)
        cons: dict[str, Any] = {}
        for sub in (
            "enabled",
            "use_llm",
            "min_user_chars",
            "every_n_turns",
            "skip_adapter_if_auto_stored",
            "skip_llm_if_auto_stored",
            "skip_llm_in_demo",
        ):
            val = store.get(f"memory.consolidation.{sub}")
            if val is not None:
                cons[sub] = val
        if cons:
            out["consolidation"] = cons
        # Nested v2 flags — every tunable is ConfigStore-readable so the
        # TUI/Settings panel can surface them (AGENTS.md §8). The critical
        # one is `use_new_stack` (the dual-write → V2 recall rollback flag).
        v2: dict[str, Any] = {}
        for sub in (
            "use_new_stack",
            "access_bump_enabled",
            "session_boost",
            "explain_recall",
            "archived_recall_weight",
            "recall_deadline_s",
            "mirror_verify_hours",
            "working_ttl_hours",
            "merge_knowledge_into_chat",
            "trust_weight_user",
            "trust_weight_user_stated",
            "trust_weight_tool",
            "trust_weight_agent",
            "trust_weight_llm",
            "identity_min_importance",
            "ephemeral_max_importance",
            "recall_ttl_days",
            "episodic_ttl_days",
            "recall_demote_idle_days",
            "archive_after_days",
            "promote_to_recall_min_importance",
            "promote_to_recall_min_access",
            "procedural_quarantine_threshold",
            "procedural_quarantine_min_trials",
            "ppr_alpha",
            "ppr_max_iter",
            "ppr_max_nodes",
            "ppr_seed_k",
            "ppr_hop_radius",
            "extraction_every_n_turns",
            "skip_llm_if_heuristic_extracted",
            "entity_vector_merge_threshold",
            "relearn_emptied_facts",
        ):
            val = store.get(f"memory.v2.{sub}")
            if val is not None:
                v2[sub] = val
        if v2:
            out["v2"] = v2
    except Exception:
        logger.debug("[memory.config] ConfigStore overlay failed", exc_info=True)
    return out


def _coerce(cfg: dict[str, Any]) -> dict[str, Any]:
    """Normalize types for known keys."""
    out = dict(cfg)
    for bool_key in ("enabled", "per_turn_retrieval", "auto_store", "provenance"):
        if bool_key in out:
            v = out[bool_key]
            if isinstance(v, str):
                out[bool_key] = v.strip().lower() in ("1", "true", "yes", "on")
            else:
                out[bool_key] = bool(v)
    cons = out.get("consolidation")
    if isinstance(cons, dict):
        c2 = dict(cons)
        for bk in (
            "enabled",
            "use_llm",
            "skip_adapter_if_auto_stored",
            "skip_llm_in_demo",
        ):
            if bk in c2:
                v = c2[bk]
                if isinstance(v, str):
                    c2[bk] = v.strip().lower() in ("1", "true", "yes", "on")
                else:
                    c2[bk] = bool(v)
        out["consolidation"] = c2
    if "retrieval_top_k" in out:
        try:
            out["retrieval_top_k"] = max(1, int(out["retrieval_top_k"]))
        except (TypeError, ValueError):
            out["retrieval_top_k"] = DEFAULT_MEMORY_CFG["retrieval_top_k"]
    if "max_context_tokens" in out:
        try:
            out["max_context_tokens"] = max(1024, int(out["max_context_tokens"]))
        except (TypeError, ValueError):
            out["max_context_tokens"] = DEFAULT_MEMORY_CFG["max_context_tokens"]
    mode = str(out.get("auto_store_mode", "both") or "both").strip().lower()
    if mode not in ("durable", "turns", "both"):
        mode = "both"
    out["auto_store_mode"] = mode
    # Tenant isolation mode: shared (default) | per_platform | per_user
    tmode = str(out.get("tenant_mode", "shared") or "shared").strip().lower()
    if tmode not in ("shared", "per_platform", "per_user"):
        tmode = "shared"
    out["tenant_mode"] = tmode
    _coerce_v2(out)
    return out


# ── V2 tunable coercion ───────────────────────────────────────────────────

# Booleans (use_new_stack is the dual-write → V2 recall rollback flag)
_V2_BOOL_KEYS = (
    "use_new_stack",
    "skip_llm_if_heuristic_extracted",
    "relearn_emptied_facts",
    "access_bump_enabled",
    "explain_recall",
    "merge_knowledge_into_chat",
)
# Floats (trust weights, thresholds)
_V2_FLOAT_KEYS = (
    "trust_weight_user",
    "trust_weight_user_stated",
    "trust_weight_tool",
    "trust_weight_agent",
    "trust_weight_llm",
    "procedural_quarantine_threshold",
    "entity_vector_merge_threshold",
    "ppr_alpha",
    "session_boost",
    "archived_recall_weight",
    "recall_deadline_s",
)
# Integers (TTLs, days, counts, iteration caps)
_V2_INT_KEYS = (
    "identity_min_importance",
    "ephemeral_max_importance",
    "recall_ttl_days",
    "episodic_ttl_days",
    "recall_demote_idle_days",
    "archive_after_days",
    "promote_to_recall_min_importance",
    "promote_to_recall_min_access",
    "procedural_quarantine_min_trials",
    "ppr_max_iter",
    "ppr_max_nodes",
    "ppr_seed_k",
    "ppr_hop_radius",
    "extraction_every_n_turns",
    "working_ttl_hours",
    "mirror_verify_hours",
)


def _to_bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _to_float(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _to_int(v: Any, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _coerce_v2(out: dict[str, Any]) -> None:
    """Type-normalize the nested ``v2`` config block in place."""
    v2 = out.get("v2")
    if not isinstance(v2, dict):
        return
    c2 = dict(v2)
    defaults = DEFAULT_MEMORY_CFG.get("v2") or {}
    for bk in _V2_BOOL_KEYS:
        if bk in c2:
            c2[bk] = _to_bool(c2[bk])
    for fk in _V2_FLOAT_KEYS:
        if fk in c2:
            c2[fk] = _to_float(c2[fk], _to_float(defaults.get(fk), 0.0))
    for ik in _V2_INT_KEYS:
        if ik in c2:
            c2[ik] = _to_int(c2[ik], _to_int(defaults.get(ik), 0))
    out["v2"] = c2


def extraction_policy(cfg: dict[str, Any]) -> tuple[bool, int]:
    """The model pass must satisfy both independently configured cost limits."""
    cons = cfg.get("consolidation") or {}
    v2 = cfg.get("v2") or {}
    enabled = _to_bool(cons.get("enabled", True)) and _to_bool(cons.get("use_llm", True))
    every = max(1, _to_int(cons.get("every_n_turns"), 1))
    v2_every = max(1, _to_int(v2.get("extraction_every_n_turns"), 1))
    return enabled, math.lcm(every, v2_every)


def read_memory_cfg() -> dict[str, Any]:
    """Merged memory config: defaults ← yaml ← ConfigStore."""
    merged = dict(DEFAULT_MEMORY_CFG)
    # Deep-copy nested consolidation defaults
    merged["consolidation"] = dict(DEFAULT_MEMORY_CFG.get("consolidation") or {})
    # Deep-copy nested v2 defaults
    merged["v2"] = dict(DEFAULT_MEMORY_CFG.get("v2") or {})
    yaml_block = _read_yaml_memory()
    yaml_cons = yaml_block.pop("consolidation", None) if isinstance(yaml_block, dict) else None
    yaml_v2 = yaml_block.pop("v2", None) if isinstance(yaml_block, dict) else None
    merged.update(yaml_block)
    if isinstance(yaml_cons, dict):
        base = dict(merged.get("consolidation") or {})
        base.update(yaml_cons)
        merged["consolidation"] = base
    if isinstance(yaml_v2, dict):
        base = dict(merged.get("v2") or {})
        base.update(yaml_v2)
        merged["v2"] = base
    store_overlay = _read_store_overlay()
    store_cons = store_overlay.pop("consolidation", None) if isinstance(store_overlay, dict) else None
    store_v2 = store_overlay.pop("v2", None) if isinstance(store_overlay, dict) else None
    merged.update(store_overlay)
    if isinstance(store_cons, dict):
        base = dict(merged.get("consolidation") or {})
        base.update(store_cons)
        merged["consolidation"] = base
    if isinstance(store_v2, dict):
        base = dict(merged.get("v2") or {})
        base.update(store_v2)
        merged["v2"] = base
    return _coerce(merged)


def memory_enabled(cfg: dict[str, Any] | None = None) -> bool:
    c = cfg if cfg is not None else read_memory_cfg()
    return bool(c.get("enabled", True))


def memory_per_turn_enabled(cfg: dict[str, Any] | None = None) -> bool:
    c = cfg if cfg is not None else read_memory_cfg()
    if not memory_enabled(c):
        return False
    return bool(c.get("per_turn_retrieval", True))


def memory_auto_store_enabled(cfg: dict[str, Any] | None = None) -> bool:
    c = cfg if cfg is not None else read_memory_cfg()
    if not memory_enabled(c):
        return False
    return bool(c.get("auto_store", True))


def memory_auto_store_mode(cfg: dict[str, Any] | None = None) -> str:
    c = cfg if cfg is not None else read_memory_cfg()
    mode = str(c.get("auto_store_mode", "both") or "both").strip().lower()
    if mode not in ("durable", "turns", "both"):
        return "both"
    return mode


#: The setting that chooses the isolation mode (validated in settings_validation).
TENANT_MODE_KEY = "memory.tenant_mode"

#: The switch that lets the "memory old turn damage" sweep queue a turn's
#: deep fact pass again when another turn's forget emptied its facts
#: (``memory/old_turn_damage.py``; validated in settings_validation). Off.
RELEARN_EMPTIED_FACTS_KEY = "memory.v2.relearn_emptied_facts"


def memory_tenant_mode(cfg: dict[str, Any] | None = None) -> str:
    """The stored tenant mode of an install from before Spaces. **Retired**
    (Spaces S1-09): the space is the memory tenant, and nothing can choose a
    mode any more (``settings_validation`` saves ``shared`` only).

    - ``"shared"`` (every install's default): one memory for the install.
    - ``"per_platform"`` / ``"per_user"``: an older install that chose one
      keeps it while it does not enforce Spaces, so its memory is still
      found where it was written; :func:`legacy_tenant_mode` says so, and
      memory health counts its tenants. Once Spaces is enforced the mode is
      not read at all.
    """
    c = cfg if cfg is not None else read_memory_cfg()
    mode = str(c.get("tenant_mode", "shared") or "shared").strip().lower()
    if mode not in ("shared", "per_platform", "per_user"):
        return "shared"
    return mode


def legacy_tenant_mode() -> str | None:
    """``"per_platform"`` or ``"per_user"`` when this install still runs on
    one of the retired modes (stored before Spaces, Spaces not enforced);
    None otherwise. Blocking: a settings read."""
    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        return None
    mode = memory_tenant_mode()
    return mode if mode != "shared" else None


def memory_tenant_enforced() -> bool:
    """Whether memory is isolated by tenant: Spaces enforced,
    ``KAZMA_MEMORY_ENFORCE_TENANT``, production, or multi-user (a failed
    probe counts as enforced). The one answer for turns and memory surfaces
    (Memory audit M07)."""
    import os

    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        # The space is the tenant, always (Spaces S1-09).
        return True

    if str(os.environ.get("KAZMA_MEMORY_ENFORCE_TENANT", "")).strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        from kazma_core.tenant_isolation import multi_user_or_production

        return bool(multi_user_or_production())
    except Exception:
        # Audit F-05: a failed probe used to silently disable isolation.
        logger.warning("[tenant] multi-user probe failed — enforcing isolation", exc_info=True)
        return True


def resolve_tenant_id(
    platform: str,
    sender_id: str = "",
    session_id: str = "",
    *,
    auth_user_id: str = "",
    prefer_context: bool = True,
) -> str:
    """Resolve the tenant_id for the current request based on the active mode.

    Called by the 3 entry points (gateway store.py, SSE, WS) to centralize
    the mode → tenant_id mapping. The result flows into every V2 memory
    read/write as the SQL ``WHERE tenant_id = ?`` filter.

    Args:
        platform: Platform name (``"telegram"``, ``"discord"``, ``"web"`` …).
        sender_id: Platform-prefixed sender identity (``"telegram:12345"``).
        session_id: The Web/browser session ID (empty for gateway paths).
        auth_user_id: Authenticated user id when available (SaaS binding).
        prefer_context: When True and mode is ``per_user``, honor
            ``get_current_tenant_id()`` if set by auth middleware (JWT/principal).
    """
    from kazma_core.spaces.scope import require_space_id, spaces_enforced

    if spaces_enforced():
        # The space is the memory tenant, always: the scope the turn is bound
        # to (a turn with none is refused, never filed under the owner's).
        # No mode is read (Spaces S1-09).
        return require_space_id()
    if memory_tenant_enforced():
        # Under enforcement a turn's memory belongs to its principal's tenant,
        # in every mode: the Memory page, Forget, Export, "Don't remember" and
        # About me act on that tenant (Memory audit M07 -- turns wrote under
        # "default" and the page under the principal, so a user's own memory
        # read as not found). A chat-app turn with no principal bound follows
        # the mode below.
        from kazma_core.tenant_context import get_current_tenant_id  # a ContextVar read: never raises

        ctx = (get_current_tenant_id() or "").strip()
        if ctx and ctx != "default":
            return ctx
    mode = memory_tenant_mode()
    if mode == "shared":
        return "default"
    if mode == "per_platform":
        return platform or "default"
    # per_user: auth-bound identity first (SaaS), then ContextVar, then sender/session
    if auth_user_id and str(auth_user_id).strip():
        uid = str(auth_user_id).strip()
        return f"{platform}:{uid}" if platform else uid
    if prefer_context:
        try:
            from kazma_core.tenant_context import get_current_tenant_id

            ctx = (get_current_tenant_id() or "").strip()
            if ctx and ctx != "default":
                return ctx
        except Exception:
            pass
    return sender_id or (f"{platform}:{session_id}" if session_id else "default")


def memory_retrieval_top_k(cfg: dict[str, Any] | None = None) -> int:
    c = cfg if cfg is not None else read_memory_cfg()
    try:
        return max(1, int(c.get("retrieval_top_k", 5)))
    except (TypeError, ValueError):
        return 5


def memory_v2_enabled(cfg: dict[str, Any] | None = None) -> bool:
    """True when the V2 cognitive memory stack is active.

    Requires both ``memory.enabled`` (master switch) AND
    ``memory.v2.use_new_stack``. The legacy 4-layer RRF stack has been
    removed — V2 (``recall()``) is now the sole read path. Setting
    ``use_new_stack=False`` disables V2 injection + post-turn
    consolidation only; there is no legacy fallback.
    """
    c = cfg if cfg is not None else read_memory_cfg()
    if not memory_enabled(c):
        return False
    v2 = c.get("v2") or {}
    return bool(v2.get("use_new_stack", False))


def set_memory_flag(key: str, value: Any, *, category: str = "memory") -> None:
    """Persist a memory.* flag to ConfigStore (used by TUI/settings)."""
    if key.startswith("memory."):
        store_key = key
    else:
        store_key = f"memory.{key}"
    from kazma_core.config_store import get_config_store

    get_config_store().set(store_key, value, category=category)
