"""Bind a held reply to its reviewed account, policy and generation pipeline."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from kazma_core.x_api.governance import REASONS


def capture_basis(reply_config: Any) -> dict[str, Any]:
    """Capture before generation; inability to bind leaves a review-only draft."""
    from kazma_core.x_api.account_binding import credential_revision
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.model_selection import _read_selection, current_x_selection, validate_selection
    from kazma_core.x_api.qualification import pipeline_fingerprint

    cfg = get_x_config()
    if not cfg.account_id:
        return {}
    selected = current_x_selection()
    if selected is not None and selected != validate_selection(_read_selection()):
        return {}
    return {"version": 1, "account_id": cfg.account_id,
            "credential_revision": credential_revision(cfg.credentials),
            "pipeline": pipeline_fingerprint(reply_config), "expires_at": time.time() + 86400}


def binding_hold(basis: Any) -> str:
    """Read current state; never infer a legacy draft's missing approval basis."""
    from kazma_core.x_api.account_binding import credential_revision
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.qualification import pipeline_fingerprint
    from kazma_core.x_api.stance import get_reply_config

    if (not isinstance(basis, dict) or basis.get("version") != 1
            or type(basis.get("expires_at")) not in (int, float)
            or not time.time() < basis["expires_at"] <= time.time() + 86401):
        return REASONS["approval"]
    cfg = get_x_config()
    if (not cfg.account_id or basis.get("account_id") != cfg.account_id
            or basis.get("credential_revision") != credential_revision(cfg.credentials)):
        return REASONS["identity_changed"]
    try:
        current = pipeline_fingerprint(get_reply_config())
    except (OSError, sqlite3.Error, RuntimeError):
        return REASONS["unavailable"]
    if basis.get("pipeline") != current:
        return REASONS["pipeline"]
    return ""


def _cited(decision: dict[str, Any]) -> tuple[dict[str, dict[str, Any]] | None, int]:
    """The stored sources a reply states facts from, by id (None when one of
    them was not kept), and the age in days its subject allows them."""
    from kazma_core.x_api.stance import get_reply_config

    checks = decision.get("checks", [])
    claimed = {ident for check in checks if check.get("check") == "evidence"
               for claim in check.get("claims", []) if claim.get("kind") == "fact"
               for ident in claim.get("source_ids", [])}
    if not claimed:
        return {}, 0
    kept = {source.get("source_id"): source for source in decision.get("evidence", {}).get("sources", [])}
    if claimed - kept.keys():
        return None, 0
    subject = get_reply_config().subject_by_id(str(decision.get("subject_id") or ""))
    return {ident: kept[ident] for ident in claimed}, subject.evidence_max_age_days if subject else 30


def source_age_notice(decision: dict[str, Any]) -> dict[str, str]:
    """``{"en", "ar"}``: what the person approving this reply is told of the age
    of its sources, or empty. A post's sources are told the same way
    (``references.draft_notice``)."""
    from kazma_core.x_api.evidence import source_age
    from kazma_core.x_api.governance import source_notice

    try:
        sources, limit = _cited(decision)
        days = max((source_age(source, max_age_days=limit) for source in (sources or {}).values()), default=0)
    except (AttributeError, KeyError, TypeError):
        return {}  # a damaged record: approving it says why it is refused
    return source_notice({"days": days, "limit": limit} if days else {})


def evidence_binding_hold(decision: dict[str, Any], *, automatic: bool = True) -> str:
    """A reviewed factual citation must still be authorized, dated and unchanged.

    One past its age holds an automatic reply. A person approving is told the
    age (:func:`source_age_notice`) and decides. Under the owner's override a
    source's age, or that a page says none, holds nothing.
    """
    import hashlib

    from kazma_core.stores.knowledge import get_knowledge_store
    from kazma_core.x_api.evidence import STALE_EVIDENCE, source_hold
    from kazma_core.x_api.owner_override import active_override
    from kazma_core.x_api.ownership import x_tenant_id

    sources, limit = _cited(decision)
    if sources is None:
        return REASONS["source_access"]
    if not sources:
        return ""
    store, tenant = get_knowledge_store(), x_tenant_id()
    current = store.get_chunks_by_ids(list(sources))
    dated = active_override() is None
    for ident, source in sources.items():
        hold = source_hold(source, max_age_days=limit if automatic else None, dated=dated)
        if hold:
            return REASONS["source_stale"] if hold == STALE_EVIDENCE else REASONS["source_access"]
        library = store.get_library_for_tenant(source["library_id"], tenant)
        row = current.get(ident)
        if (not library or library.get("archived") or row is None
                or any(row.get(key) != source[key] for key in ("library_id", "document_id", "version_id"))
                or hashlib.sha256(str(row.get("content") or "").encode()).hexdigest() != source["content_hash"]):
            return REASONS["source_changed"]
    return ""
