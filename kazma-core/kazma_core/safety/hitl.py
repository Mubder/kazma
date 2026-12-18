"""Human-in-the-Loop (HITL) tool approval gate.

Classifies tools by risk tier and provides interrupt logic for
LangGraph's HITL mechanism. Config-driven via kazma.yaml:

    safety:
      hitl:
        enabled: true
        require_approval_for: ["file_write", "file_delete", "shell_exec"]
        approval_timeout_seconds: 300
        auto_deny_on_timeout: true
"""

from __future__ import annotations

import contextvars
import logging
import os
import time
from typing import Any

# Module-level, not lazy: this is the owner of the one tenant ContextVar and
# the whole point is that there is no window in which this module has its own.
# ``tenant_context`` imports nothing from kazma_core, so this cannot cycle.
from kazma_core import tenant_context as _tenant_context

__all__ = [
    "ALWAYS_HITL_TOOLS",
    "CANONICAL_DANGER_TOOLS",
    "DEFAULT_APPROVAL_TIMEOUT_SECONDS",
    "DEFAULT_DANGER_TOOLS",
    "FLOOR_REASONS",
    "TOOL_TIERS",
    "approval_deadline_from",
    "get_hitl_config",
    "get_tool_tier",
    "approval_floor",
    "approval_floor_reason",
    "approval_need",
    "approval_need_reason",
    "requires_approval",
    "standing_approval",
    "yolo_holds",
    "set_current_thread_id",
    "reset_current_thread_id",
    "get_current_thread_id",
    "set_current_tenant_id",
    "reset_current_tenant_id",
    "get_current_tenant_id",
]

logger = logging.getLogger(__name__)

# Default auto-deny window. 60s minted a deny-retry card storm when the
# operator stepped away (gateway hitl.py burst suppressor). 5 minutes is
# still fail-closed; Settings clamps 10–600.
DEFAULT_APPROVAL_TIMEOUT_SECONDS = 300

# HITL/CANONICAL drift warning cooldown: the warning repeats at this cadence
# so a narrowed danger list keeps nagging the log instead of scrolling away
# once per process (deep-audit 2026-08-19, finding #10).
_DRIFT_WARN_COOLDOWN_S = 900.0  # 15 minutes
_DRIFT_WARN_LAST: list[float] = [0.0]

#: One-shot latch for the canonical-floor opt-out warning. get_hitl_config is
#: called per tool call, so an unconditional warning here would be log spam.
_FLOOR_OFF_WARNED: list[bool] = [False]

# Thread-safe context var for tracking active session/thread_id
_current_thread_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("_current_thread_id", default=None)


def set_current_thread_id(thread_id: str | None) -> contextvars.Token[str | None]:
    """Set the active thread ID for the current async task context."""
    return _current_thread_id.set(thread_id)


def reset_current_thread_id(token: contextvars.Token[str | None]) -> None:
    """Reset the thread ID context to its previous state."""
    _current_thread_id.reset(token)


def get_current_thread_id() -> str | None:
    """Get the active thread ID for the current context."""
    return _current_thread_id.get()


# Thread-safe context var for the active tenant_id (memory isolation).
#
# THIS IS NOT A SECOND VARIABLE. It is the *same object* as
# ``kazma_core.tenant_context._current_tenant_id``, re-exported here because
# the memory tools import the tenant from this module and the vault imports it
# from that one.
#
# It used to be a genuinely separate ContextVar with a different default
# ("default" here, None there), kept in step by a pair of mirror functions.
# Mirroring is not an invariant — it is two writes that happen to agree, and
# any direct ``_current_tenant_id.set`` on either module desynced them
# silently. When they desynced, a secret stored under tenant 'default' read
# back as absent and the product said "not configured": indistinguishable
# from never having stored the key. That shipped three times (cron 09-12,
# agent turn + `kazma doctor` 09-16, connector-health/backup 09-17) and the
# conftest autouse guard had to know about both names to contain the leak.
#
# One object cannot drift from itself. The only asymmetry left is the
# *contract*: callers here have always been promised a non-None ``str``, so
# ``get_current_tenant_id`` below applies the "default" floor at the read
# rather than storing a floored value that the vault would then see as an
# explicit tenant. Storing the floor was the other half of the old bug.
_current_tenant_id: contextvars.ContextVar[str | None] = _tenant_context._current_tenant_id


def set_current_tenant_id(tenant_id: str | None) -> contextvars.Token[str | None]:
    """Set the active tenant_id for the current async task context."""
    return _tenant_context.set_current_tenant_id(tenant_id)


def reset_current_tenant_id(token: contextvars.Token[str | None]) -> None:
    """Reset the tenant_id context to its previous state."""
    _tenant_context.reset_current_tenant_id(token)


def get_current_tenant_id() -> str:
    """The space this work is in: the bound tenant, else the bound scope's.

    With nothing bound: the owner's space while Spaces is not enforced (one
    operator, as before), and ``NoSpaceBound`` once it is (S1-33: a memory
    tool with nothing bound acted in the owner's space). ``tenant_context``
    itself stores ``None`` for "no tenant installed", which is what the
    vault's scoped resolver needs to tell an explicit 'default' tenant from
    an absent one.
    """
    bound = _tenant_context.get_current_tenant_id()
    if bound:
        return bound
    from kazma_core.spaces.scope import require_space_id

    return require_space_id()


# ── Default tool tiers ────────────────────────────────────────────────

TOOL_TIERS: dict[str, str] = {
    # Read — always allowed
    "file_read": "read",
    "file_search": "read",
    "file_list": "read",
    "codebase_search": "read",
    "codebase_status": "read",
    "memory_search": "read",
    # Reads one memory whole, a page at a time (2026-11-19: memories keep
    # all of their text; lists show them bounded).
    "memory_read": "read",
    "memory_list": "read",
    "sqlite_query": "read",
    "current_datetime": "read",
    # Offers a held-back tool family for the next step (agent.tool_offer).
    "use_tools": "read",
    # The reader of save_proposal's drafts. Read-tier on purpose: reading
    # back what the agent itself saved must never cost an approval (the
    # 2026-09-25 dump needed an approved python_exec to do it).
    "list_proposals": "read",
    # This person's chats in the current space (2026-12-07).
    "read_my_chats": "read",
    # Write — always allowed
    # (`send_message` moved to danger in the F-04 block below — it dispatches
    # to Telegram/Discord/Slack, which is an outbound side effect.)
    "memory_store": "write",
    # Danger — require HITL approval
    # Keep code_exec, run_tests and git_push_pull classified for historical
    # calls only. No built-in registers them. See side_effects._PROF.
    "file_write": "danger",
    "file_apply_patch": "danger",
    "file_apply_patch_set": "danger",
    "file_delete": "danger",
    "file_restore": "danger",
    "shell_exec": "danger",
    "code_exec": "danger",
    "python_exec": "danger",
    "schedule_task": "danger",
    "cancel_scheduled": "danger",
    "edit_scheduled": "danger",
    "vault_retrieve": "danger",
    "vault_delete": "danger",
    "config_save": "danger",
    # pytest imports and runs conftest.py + every collected module: this is
    # arbitrary code execution, not a read (audit 2026-09-16 F-3). The
    # `run_tests` entry below is the pre-rename alias, kept inert.
    "run_unit_tests": "danger",
    "run_tests": "danger",
    "git_commit": "danger",
    "git_push_pull": "danger",
    "github_create_pr": "danger",
    "github_merge_pr": "danger",
    # Follow and unfollow act in the owner's name. Always-ask: one card
    # lists every login (ALWAYS_HITL_TOOLS).
    "github_follow": "danger",
    "github_unfollow": "danger",
    "install_python_packages": "danger",
    "install_npm_packages": "danger",
    "install_agent_skill": "danger",
    "uninstall_agent_skill": "danger",
    # spawn_agent/spawn_agents are delegation tools, not destructive —
    # they run isolated sub-agent graphs. Remove from danger so they
    # don't time out on HITL approval (60s auto-deny killed research).
    "browser_eval_js": "danger",
    "computer_use": "danger",
    "request_path_access": "danger",
    "email_accounts": "safe",
    "email_list": "safe",
    "email_get": "safe",
    "email_analyze": "safe",
    "email_send": "danger",
    "email_delete": "danger",
    "email_categorize": "danger",
    "x_post": "danger",
    "x_delete_post": "danger",
    "x_schedule_post": "danger",
    "x_schedule_repost": "danger",
    "x_cancel_scheduled_post": "danger",
    "x_list_scheduled": "read",
    "x_status": "read",
    "x_account": "read",         # the account's counts (and newest followers) from X
    "x_download_media": "write",   # one X read + files saved in the workspace
    # A workspace file sent to X. Nothing is published until a post uses it,
    # but the file has left the machine: an outbound effect, so it asks
    # (2026-12: it ran with no card, while every other outbound tool asked).
    "x_upload_media": "danger",
    "x_api_operations": "read",    # X's own API catalog, offline
    "x_api_read": "read",          # any read of the X API (one from the read budget)
    "x_api_act": "danger",         # any other write of the X API: always asks
    "download_image": "write",     # one GET + a picture saved in the workspace
    "x_draft_posts": "write",      # X model calls + a saved draft; never sent to X
    # ── Audit F-04: tiers for every remaining registered tool ─────────────
    # `requires_approval` now default-denies anything it cannot classify, so
    # a tool missing from this map is gated rather than silently exempt. That
    # makes the map exhaustive by construction — `test_tool_tier_coverage`
    # fails if a newly registered tool is not listed here.
    #
    # Danger — destructive, externally visible, or credential-touching.
    "file_append": "danger",        # same blast radius as file_write
    "git_push": "danger",           # publishes to a remote
    "git_pull": "danger",           # rewrites the working tree
    "git_merge": "danger",
    "git_checkout": "danger",
    "github_create_issue": "danger",   # public write
    "github_comment_issue": "danger",  # public write
    "send_message": "danger",       # outbound to Telegram/Discord/Slack
    "send_file": "danger",          # outbound attachment
    "dispatch_notification": "danger",
    "vault_store": "danger",        # writes a credential
    "memory_admin": "danger",
    "memory_delete_entity": "danger",
    "memory_invalidate": "danger",
    "memory_forget_mentions": "danger",
    "memory_merge_entities": "danger",
    "memory_purge_empty_entities": "danger",
    "create_event": "danger",       # external calendar write
    "update_event": "danger",
    "delete_event": "danger",
    "browser_click": "danger",      # drives a real, logged-in browser session
    "browser_fill_form": "danger",
    "browser_navigate": "danger",
    "document_redact": "danger",    # destructive, irreversible
    "pdf_redact": "danger",
    "pdf_fill_form": "danger",
    "document_cancel": "danger",
    #
    # Write — internal, reversible state changes. No approval required.
    "update_scratchpad": "write",
    "save_proposal": "write",       # durable draft persistence (S1-3) — makes posting SAFE
    "discard_proposal": "write",    # retire/restore unused drafts — reversible, internal
    "task_plan": "write",
    "memory_link_entities": "write",
    "knowledge_create_library": "write",
    "knowledge_ingest_url": "write",
    "knowledge_ingest_site": "write",
    "document_import": "write",
    "document_index": "write",
    "document_convert": "write",
    "convert_document": "write",
    "generate_docx": "write",
    "generate_pdf": "write",
    "generate_pptx": "write",
    "generate_xlsx": "write",
    "generate_markdown_doc": "write",
    "generate_image": "write",
    "generate_ui_mockup": "write",
    "pdf_merge": "write",
    "pdf_split": "write",
    "ocr_document": "write",
    "read_url_to_file": "write",
    "export_session": "write",
    "format_code": "write",
    "activate_skill": "write",
    "browser_screenshot": "write",
    # Delegation runs isolated sub-agent graphs whose own tool calls are gated
    # independently; gating the spawn itself timed out research at the 60s
    # auto-deny (pre-existing decision, preserved).
    "spawn_agent": "write",
    "spawn_agents": "write",
    "dispatch_swarm": "write",
    # A swarm worker's own tool, never in the registry (swarm/handoff.py): it
    # hands the worker's task to another worker, whose tools then ask the bus
    # as any worker's do. Handing off approves nothing (AGENTS.md §4, §7B).
    "handoff_to_worker": "write",
    "run_research_pipeline": "write",
    "start_deep_research": "write",
    "cancel_research_session": "write",
    "digest_research_file": "write",
    "summarize_research_file": "write",
    "synthesize_from_digests": "write",
    "plan_research_queries": "write",
    # A question to the operator in a chat app: no approval buttons and no
    # `hitl approve` line, so it decides no gate (audit 2026-10-26 AUD-060).
    # It names no recipient: it asks in the conversation the turn runs in
    # (side_effects.UNCARDED_EFFECTS says why that needs no card).
    "send_approval_request": "write",
    "mcp_test_server": "write",
    #
    # Read — no side effects beyond caches and outbound GETs.
    "list_scheduled": "read",
    "browser_extract_text": "read",
    "find_free_slots": "read",
    "list_events": "read",
    "lint_code": "read",
    "execute_db_query": "read",     # SELECT/WITH only, enforced in the tool
    "inspect_db_schema": "read",
    "context_info": "read",
    "get_system_stats": "read",
    "list_active_processes": "read",
    "read_system_logs": "read",
    "document_read": "read",
    "document_search": "read",
    "document_status": "read",
    "read_document": "read",
    "parse_document": "read",
    "pdf_info": "read",
    "git_status": "read",
    "git_log": "read",
    "git_diff": "read",
    "repository_metrics": "read",
    "github_list_issues": "read",
    # A read of the linked account (or the public API). No card.
    "github_read": "read",
    "github_follow_back": "read",
    "knowledge_list_libraries": "read",
    "knowledge_search": "read",
    "mcp_get_prompt": "read",
    "mcp_list_prompts": "read",
    "mcp_list_resources": "read",
    "mcp_read_resource": "read",
    "analyze_image": "read",
    "analyze_local_image": "read",
    "memory_list_beliefs": "read",
    "memory_list_entities": "read",
    "arabic_translate": "read",
    "hijri_convert": "read",
    "insert_diacritics": "read",
    "critique_synthesis_gaps": "read",
    "list_research_papers": "read",
    "list_research_chunks": "read",
    "read_research_chunk": "read",
    "research_readiness": "read",
    "research_session_status": "read",
    "crawl_site": "read",
    "crawl_page": "read",
    "read_url": "read",
    "web_search": "read",
    "web_search_duckduckgo": "read",
    "vault_list": "read",           # names + metadata only, never values
    "list_agent_skills": "read",
    "search_agent_skills": "read",
    "check_swarm_task": "read",
    "wait_for_child_run": "read",
    "list_runs": "read",            # the run registry: what runs, stalled or failed
    "run_status": "read",
    "check_environment": "read",
    "config_read": "read",
    # Unsafe — always blocked (reserved)
}

#: Tiers that execute without human approval. Everything else — including any
#: tool absent from :data:`TOOL_TIERS` — requires it (audit F-04).
AUTO_APPROVED_TIERS: frozenset[str] = frozenset({"read", "write", "safe"})

# Single source of truth for graph interrupt + swarm bus danger tiers.
# Keep in sync with kazma.yaml safety.hitl.require_approval_for (parity test).
CANONICAL_DANGER_TOOLS: tuple[str, ...] = (
    "file_write",
    "file_apply_patch",
    "file_apply_patch_set",
    "file_delete",
    "file_restore",
    "file_append",
    "shell_exec",
    "code_exec",
    "python_exec",
    "schedule_task",
    "cancel_scheduled",
    "edit_scheduled",
    "vault_retrieve",
    "vault_delete",
    "config_save",
    # `run_unit_tests` shells out to pytest, which imports and executes
    # conftest.py and every collected module — arbitrary code execution
    # under a testing name. It was tiered "read" for months because the
    # gate still carried the pre-rename name `run_tests` (which is not a
    # registered tool and so gated nothing), making it the only tool in
    # the registry classified EffectKind.EXEC at the SAFE security tier
    # (audit 2026-09-16 F-3). The dead alias is kept below so an operator
    # who pinned it in their own require_approval_for keeps a valid entry.
    "run_unit_tests",
    "run_tests",  # deprecated alias of run_unit_tests; not registered
    "git_commit",
    # `git_push_pull` is deprecated and deliberately absent from the skill
    # manifest, so it is not registered and gating it protected nothing. The
    # tools that replaced it are gated here instead (audit F-04).
    "git_push",
    "git_pull",
    "git_merge",
    "git_checkout",
    "github_create_pr",
    "github_merge_pr",
    "github_create_issue",
    "github_comment_issue",
    "github_follow",
    "github_unfollow",
    "send_message",
    "send_file",
    "dispatch_notification",
    "vault_store",
    "memory_admin",
    "memory_delete_entity",
    "memory_invalidate",
    "memory_forget_mentions",
    "memory_merge_entities",
    "memory_purge_empty_entities",
    "create_event",
    "update_event",
    "delete_event",
    "browser_click",
    "browser_fill_form",
    "browser_navigate",
    "document_redact",
    "pdf_redact",
    "pdf_fill_form",
    "document_cancel",
    "install_python_packages",
    "install_npm_packages",
    "install_agent_skill",
    "uninstall_agent_skill",
    "email_send",
    "email_delete",
    "email_categorize",
    "browser_eval_js",
    "computer_use",
    # Path grants expand the FS allowlist — also in ALWAYS_HITL_TOOLS.
    "request_path_access",
    # Official X API writes — also in ALWAYS_HITL_TOOLS (YOLO cannot skip).
    "x_post",
    "x_delete_post",
    "x_schedule_post",
    "x_schedule_repost",
    "x_cancel_scheduled_post",
    "x_api_act",
    # A workspace file sent to X (2026-12): an outbound effect.
    "x_upload_media",
)

# Tools that ask every time: no YOLO window, grant or disabled gate skips
# them, and their card takes a one-time approval only.
# Public posts: X ToU / automation rules require a human to approve each
# outbound tweet. Scheduling/cancelling a public post is an outbound X write
# too, so it is gated the same way (approve once at booking). The public ones
# name their action on the card (``safety.public_actions``).
# A folder-access request widens what every file tool may read or write for
# the session: on 2026-10-26 a YOLO window let one through with no card.
# The vault's reads and writes (audit 2026-11-10): a retrieve puts a
# credential into the model's context in clear, a store or delete changes one;
# under a YOLO window or a grant, text the agent had just read could do either
# with no card.
# Every other X API write (x_api_act, 2026-11-17): a like, a follow, a direct
# message, a list -- done with the owner's account, often in public.
# GitHub follow and unfollow (2026-11-30): outward, in the owner's name.
# One card lists every login. YOLO and a grant cannot skip it.
# A forget by text (memory_forget_mentions, 2026-12-02, the recall fixes'
# review): final, and every memory holding the words goes -- a YOLO window,
# a task grant, the card's own "allow for this chat" or HITL turned off ran
# it with no card.
ALWAYS_HITL_TOOLS: frozenset[str] = frozenset({
    "x_post",
    "x_delete_post",
    "x_schedule_post",
    "x_schedule_repost",
    "x_cancel_scheduled_post",
    "x_api_act",
    "github_follow",
    "github_unfollow",
    "request_path_access",
    "vault_retrieve",
    "vault_store",
    "vault_delete",
    "memory_forget_mentions",
})

# Backward-compatible alias used throughout the codebase / tests.
DEFAULT_DANGER_TOOLS: list[str] = list(CANONICAL_DANGER_TOOLS)


def get_hitl_config(raw_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extract HITL config from raw kazma.yaml dict.

    Also checks ConfigStore for runtime overrides (set by the Settings UI).
    ConfigStore keys use the flat ``safety.hitl_enabled`` convention
    (matching SettingsManager), while YAML uses the nested
    ``safety.hitl.enabled`` convention.

    Args:
        raw_config: The full kazma.yaml dict (optional; auto-loads merged YAML if omitted/empty).

    Returns:
        HITL config dict with enabled, require_approval_for, timeout.
    """
    if not raw_config:
        try:
            from kazma_core.config_loader import load_merged_yaml

            raw_config = load_merged_yaml()
        except Exception:
            raw_config = {}

    safety = raw_config.get("safety", {})
    hitl = safety.get("hitl", {})

    enabled = hitl.get("enabled", True)
    require_approval_for = set(
        hitl.get("require_approval_for", DEFAULT_DANGER_TOOLS)
    )
    approval_timeout_seconds = hitl.get(
        "approval_timeout_seconds", DEFAULT_APPROVAL_TIMEOUT_SECONDS
    )
    auto_deny_on_timeout = hitl.get("auto_deny_on_timeout", True)

    # Check YOLO mode for thread ID override: a window that holds for the
    # person now (:func:`yolo_holds` reads their approvers, N4).
    yolo_on = False
    tid = get_current_thread_id()
    if tid:
        try:
            yolo_on = yolo_holds(tid)
        except Exception as exc:
            logger.warning("YOLO check failed in get_hitl_config: %s", exc)

    # Apply ConfigStore overrides (set by SettingsManager.save_safety_settings)
    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        # SettingsManager uses "safety.hitl_enabled" (flat key)
        cs_enabled = cs.get("safety.hitl_enabled")
        if cs_enabled is not None:
            enabled = bool(cs_enabled)
        cs_timeout = cs.get("safety.approval_timeout")
        if cs_timeout is not None:
            approval_timeout_seconds = int(cs_timeout)
        cs_auto_deny = cs.get("safety.auto_deny_on_timeout")
        if cs_auto_deny is not None:
            auto_deny_on_timeout = bool(cs_auto_deny)
        # Settings UI "require_approval_for" → flat key safety.require_approval_for
        # Without this, the Settings danger list is a dead control plane.
        cs_require = cs.get("safety.require_approval_for")
        if cs_require is not None:
            if isinstance(cs_require, str):
                parts = [p.strip() for p in cs_require.split(",") if p.strip()]
                if parts:
                    require_approval_for = set(parts)
            elif isinstance(cs_require, (list, tuple, set)):
                cleaned = {str(x).strip() for x in cs_require if str(x).strip()}
                if cleaned:
                    require_approval_for = cleaned
    except Exception as exc:
        logger.error("ConfigStore overrides read failed in get_hitl_config — using yaml defaults: %s", exc)

    # Canonical floor (deep-audit 2026-08-19 finding #10; made unconditional
    # by audit 2026-09-16 F-5). The effective list can never be NARROWER than
    # CANONICAL_DANGER_TOOLS; operators may still widen it.
    #
    # Why this is no longer opt-in. ConfigStore.reconcile_from_yaml seeds only
    # keys that are ABSENT ("existing DB keys are never overwritten"), so once
    # an installation has a `safety.require_approval_for` row, every danger
    # tool added to CANONICAL/kazma.yaml afterwards never reaches that install
    # — forever, silently, across upgrades. Observed live: a store holding 56
    # of 57 canonical tools, permanently missing `file_apply_patch_set`.
    # Narrowing below CANONICAL was never *effective* anyway (requires_approval
    # default-denies on the TOOL_TIERS `danger` tier since audit F-04), but the
    # graph interrupt and swarm bus read this list DIRECTLY, so an honest
    # effective list is what actually closes the gap.
    #
    # KAZMA_HITL_CANONICAL_FLOOR=0 remains as a deliberate operator opt-out;
    # it is not, and must not become, the default.
    try:
        _floor_raw = os.environ.get("KAZMA_HITL_CANONICAL_FLOOR", "").strip().lower()
        _floor_off = _floor_raw in ("0", "false", "no", "off")
        if not _floor_off:
            require_approval_for = set(require_approval_for or []) | set(
                CANONICAL_DANGER_TOOLS
            )
        elif not _FLOOR_OFF_WARNED[0]:
            _FLOOR_OFF_WARNED[0] = True
            logger.warning(
                "[Safety] KAZMA_HITL_CANONICAL_FLOOR=0 — the effective "
                "require_approval_for list may be narrower than "
                "CANONICAL_DANGER_TOOLS. Canonical tools remain gated by their "
                "TOOL_TIERS tier, but the graph interrupt and swarm bus read "
                "this list directly."
            )
    except Exception:
        logger.debug("[Safety] KAZMA_HITL_CANONICAL_FLOOR check failed", exc_info=True)

    # Phase 0 instrumentation (Commitment Layer §5.1): surface drift between
    # the effective require_approval_for list and CANONICAL_DANGER_TOOLS.
    # The YAML list ships IDENTICAL to CANONICAL (set-parity tested); the
    # effective list may still be narrowed via Settings — this makes the
    # drift visible so danger tools missing from it (which would silently
    # skip approval) are caught. Cooldown-based repeat, not one-shot
    # (deep-audit 2026-08-19, finding #10). Diagnostic; enforcement is the
    # canonical floor above, which is now unconditional — so `_canonical_only`
    # can only be non-empty when an operator set KAZMA_HITL_CANONICAL_FLOOR=0.
    try:
        _now = time.monotonic()
        if _now - _DRIFT_WARN_LAST[0] >= _DRIFT_WARN_COOLDOWN_S:
            _canonical = set(CANONICAL_DANGER_TOOLS)
            _effective = set(require_approval_for or [])
            _canonical_only = _canonical - _effective
            _effective_only = _effective - _canonical
            if _canonical_only or _effective_only:
                # Informational since audit F-04: `requires_approval` now
                # default-denies on the TOOL_TIERS classification, so a
                # canonical tool missing from the effective list is still
                # gated by its `danger` tier. This reports config drift worth
                # correcting, not an open door.
                logger.info(
                    "[Safety] HITL config drift — canonical tools absent from "
                    "the effective require_approval_for list=%s; extra "
                    "configured tools=%s. These are still gated by their "
                    "TOOL_TIERS tier (audit F-04); re-sync kazma.yaml to "
                    "silence this.",
                    sorted(_canonical_only), sorted(_effective_only),
                )
            _DRIFT_WARN_LAST[0] = _now
    except Exception:
        logger.debug("[Safety] HITL/CANONICAL drift check failed", exc_info=True)

    # A YOLO window turns the gate off for this thread. ``yolo`` says the gate
    # is otherwise on, so an always-ask tool still shows its card there
    # (``graph_tool_worker``) instead of being refused as a gate that is off.
    return {
        "enabled": bool(enabled) and not yolo_on,
        "yolo": bool(enabled) and yolo_on,
        "require_approval_for": require_approval_for,
        "approval_timeout_seconds": approval_timeout_seconds,
        "auto_deny_on_timeout": auto_deny_on_timeout,
    }


def approval_deadline_from(created_at: float | None = None) -> float | None:
    """Epoch seconds when an unattended approval auto-denies (watchdog).

    Stamp onto approval payloads/cards so surfaces can show a countdown
    instead of a silent 300s drop (2026-09-02). ``created_at`` is when the
    pause was minted (defaults to now — the SSE interrupt scan calls it at
    the pause moment; registry-derived callers pass the gate row's
    ``created_at``). Returns None when the timeout is disabled (<= 0) or
    the config cannot be read — a card without a deadline simply shows no
    countdown, never a wrong one.
    """
    try:
        cfg = get_hitl_config()
        timeout_s = float(cfg.get("approval_timeout_seconds", 300) or 0)
    except Exception:
        return None
    if timeout_s <= 0:
        return None
    base = created_at if created_at is not None else time.time()
    return base + timeout_s


def requires_approval(tool_name: str, hitl_config: dict[str, Any]) -> bool:
    """Check if a tool requires HITL approval.

    Args:
        tool_name:   Name of the tool being called.
        hitl_config: HITL config from get_hitl_config().

    Returns:
        True if the tool requires approval.
    """
    return approval_need(tool_name, hitl_config)[0]


def approval_need(tool_name: str, hitl_config: dict[str, Any]) -> tuple[bool, str | None]:
    """``(asks a card, the standing approval that lets it run unasked)``.

    The second is set only for a call its card WOULD have asked about, so a
    read tool under YOLO is not "ran without asking" (``safety.unasked``).
    """
    why, by = approval_need_reason(tool_name, hitl_config)
    return bool(why), by


def approval_need_reason(tool_name: str, hitl_config: dict[str, Any]) -> tuple[str, str | None]:
    """:func:`approval_need` with why: ``(the code of the card's note that
    says why the call asks, "" for no card; the standing approval that lets
    it run unasked)``. The one decision, which the chat graph's card words
    (:data:`FLOOR_REASONS`, ``safety.card_notes``)."""
    if tool_name in ALWAYS_HITL_TOOLS:
        return "always_ask", None

    tid = get_current_thread_id()
    by = standing_approval(tid, tool_name) if tid else None
    if by:
        asked = bool(hitl_config.get("enabled", True)) and approval_floor(tool_name, hitl_config)
        return "", (by if asked else None)

    if not hitl_config.get("enabled", True):
        return "", None

    return approval_floor_reason(tool_name, hitl_config), None


def standing_approval(thread_id: str | None, tool_name: str) -> str | None:
    """The standing approval covering *tool_name* on *thread_id*: YOLO, a
    task grant or a tool grant (``safety.unasked.BY_*``), else None.

    The one answer for every gate: the chat graph (:func:`approval_need`),
    the MCP gate and -- through the same three checks -- the swarm bus. A
    settings read: async callers use ``asyncio.to_thread``.
    """
    from kazma_core.safety.unasked import BY_TASK_GRANT, BY_TOOL_GRANT, BY_YOLO
    from kazma_core.spaces.approvals import approvers_now

    if not thread_id:
        return None
    # A person whose cards go to approvers (N4): only a standing approval an
    # approver made holds, read now (the S2-05 second review: YOLO or a grant
    # they made before the admin set approvers kept skipping their cards).
    only_by = approvers_now()

    def made_by_an_approver(by: str) -> bool:
        return only_by is None or by in only_by

    try:
        if yolo_holds(thread_id, only_by):
            return BY_YOLO
    except Exception as exc:
        logger.warning("YOLO check failed in requires_approval: %s", exc)
    try:
        from kazma_core.safety.task_grants import has_task_grant, task_grant_by

        if has_task_grant(thread_id) and made_by_an_approver(task_grant_by(thread_id)):
            return BY_TASK_GRANT
    except Exception as exc:
        logger.debug("Task grant check failed in requires_approval: %s", exc)
    try:
        from kazma_core.safety.hitl_grants import has_tool_grant, tool_grant_by

        if has_tool_grant(thread_id, tool_name) and made_by_an_approver(tool_grant_by(thread_id, tool_name)):
            return BY_TOOL_GRANT
    except Exception as exc:
        logger.warning("Tool grant check failed in requires_approval: %s", exc)
    return None


#: ``yolo_holds``'s "read the approvers now" (a sentinel: None is an answer).
_READ_NOW: Any = object()


def yolo_holds(thread_id: str | None, only_by: Any = _READ_NOW) -> bool:
    """Whether *thread_id*'s YOLO window skips cards now: open, and -- for a
    person whose cards go to approvers (N4) -- opened by one of them, read
    now (*only_by*: ``approvals.approvers_now()``'s answer when the caller
    already has it).

    The one answer for every reader that lets a YOLO window turn a card off:
    the graph's live config (:func:`get_hitl_config`), its re-check before
    a card, :func:`standing_approval` (and so the swarm bus and the MCP
    gate) and the commitment gate's mode. Two of the three gates read the
    window alone (2026-12), so a window a person opened before the admin
    gave them approvers kept skipping their cards. A settings and identity
    read: async callers use ``asyncio.to_thread``.
    """
    from kazma_core.safety.yolo import is_yolo_active, yolo_by

    if not thread_id or not is_yolo_active(thread_id):
        return False
    if only_by is _READ_NOW:
        from kazma_core.spaces.approvals import approvers_now

        only_by = approvers_now()
    return only_by is None or yolo_by(thread_id) in only_by


#: Why the approval floor asks for a tool (:func:`approval_floor_reason`),
#: each the code of the card's note that says so (``safety.card_notes``): an
#: always-asked tool; an MCP tool in a space outside the admin's own; an MCP
#: tool off the operator's allowlist; a tool on Settings' list of tools that
#: require approval; a tool whose risk tier asks; a tool with no tier.
FLOOR_REASONS: tuple[str, ...] = (
    "always_ask", "mcp_outside_space", "mcp_not_allowlisted", "set_to_ask", "risk_tier", "unclassified",
)


def approval_floor(tool_name: str, hitl_config: dict[str, Any]) -> bool:
    """Whether *tool_name* is gated by classification alone: the always-asked
    tools, an MCP tool not on the operator's allowlist, the configured
    ``require_approval_for`` list (which only ADDS), and every tool whose tier
    is not auto-approved -- an unclassified tool included (audit F-04).

    The graph (:func:`requires_approval`, after the thread's YOLO window and
    grants) and the swarm bus (``SafetyMiddleware.is_danger_tool``; its
    ``check`` applies YOLO and grants) both ask this one rule (Swarm audit
    SW-S11: the bus gated only tiers danger/unsafe, so a tool with no tier
    the graph would gate ran from a swarm worker unasked)."""
    return bool(approval_floor_reason(tool_name, hitl_config))


def approval_floor_reason(tool_name: str, hitl_config: dict[str, Any]) -> str:
    """:func:`approval_floor` with why: the code of the card's note that says
    why *tool_name* asks (:data:`FLOOR_REASONS`), "" when the floor lets it
    run. The one rule; the floor is whether it names a reason."""
    if tool_name in ALWAYS_HITL_TOOLS:
        return "always_ask"

    # The install's MCP servers outside the admin's personal space ask,
    # whatever the tier or the allowlist say (2026-12; spaces.tools).
    from kazma_core.spaces.tools import mcp_asks_here

    if mcp_asks_here(tool_name):
        return "mcp_outside_space"

    if tool_name.startswith("mcp__"):
        # The server chooses the name. ``classify_mcp_tool`` still labels
        # ``read_env`` / ``get_file`` as safe, and that label is not a gate.
        # The only name-based skip is the operator's explicit allowlist.
        # ``KAZMA_PRODUCTION`` does not add names to it. A graph-authority
        # flag is not an approval either — that decision lives in the
        # executor, which runs this call only after an interrupt sets
        # ``_hitl_approved_ctx`` or the allowlist already said yes.
        try:
            from kazma_core.mcp.manager import mcp_safe_allowlisted

            if mcp_safe_allowlisted(tool_name):
                return ""
        except Exception as exc:
            logger.warning(
                "MCP allowlist check failed for %r — requiring approval: %s",
                tool_name, exc,
            )
        return "mcp_not_allowlisted"

    danger_tools = hitl_config.get("require_approval_for", set())
    if tool_name in danger_tools:
        return "set_to_ask"

    # Default-deny (audit F-04). This used to end at `tool_name in
    # danger_tools`, so any tool nobody remembered to add ran unapproved —
    # 125 of 153 registered tools, including `file_append` while `file_write`
    # was gated. Approval is now the default and exemption is explicit, which
    # matches how the HTTP layer treats new /api routes.
    tier = get_tool_tier(tool_name)
    if tier in AUTO_APPROVED_TIERS:
        return ""
    if tier != "unknown":
        return "risk_tier"
    logger.info(
        "[HITL] %r has no tier — requiring approval (add it to TOOL_TIERS)",
        tool_name,
    )
    return "unclassified"


def get_tool_tier(tool_name: str) -> str:
    """Get the risk tier for a tool.

    Args:
        tool_name: Name of the tool.

    Returns:
        "read", "write", "danger", "unsafe", or "unknown".
    """
    return TOOL_TIERS.get(tool_name, "unknown")
