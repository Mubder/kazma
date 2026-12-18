"""Single source of truth for tool side-effect profiles (Commitment Layer §5).

Replaces the fragmented danger lists — ``CANONICAL_DANGER_TOOLS``,
``TOOL_TIERS``, YAML ``require_approval_for``, swarm ``_EXTENDED_DANGER``,
MCP ``classify_mcp_tool`` patterns — with one registry mapping every tool to a
:class:`ToolEffectProfile`. Both HITL danger-detection and the commitment
gate (Phase 2 ``authorize_effect``) consult this so the policy data plane
cannot drift across paths (plan §5.1).

Design
------
- ``security_tier`` stays consistent with ``CANONICAL_DANGER_TOOLS`` /
  ``TOOL_TIERS`` (structural parity; tested).
- ``semantic_tier`` is the NEW dimension HITL didn't have: how much the
  commitment gate cares about this tool's meaning (not just its risk).
- ``effect`` + ``act`` + ``required_slots`` seed the Phase 2/4 act catalog.
- **Unregistered mutators are classified fail-closed** (plan §5.2): a
  mutator-like name with no profile is treated as ``critical`` / unsafe.
  Classification is always fail-closed; *enforcement* (the actual deny) is
  ``agent.commitment.enforce_unknown_mutators`` (**default ON**). A tool
  that is not in this registry (and not on CANONICAL/TOOL_TIERS) is denied
  on the IDE/swarm ``execute()`` path. Pure reads stay allowed. Add every
  real mutator here — do not flip the flag off to paper over drift.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from kazma_core.safety.hitl import CANONICAL_DANGER_TOOLS, TOOL_TIERS

__all__ = [
    "CARDED_EFFECTS", "EffectKind", "OUTBOUND_TARGET_FIELDS", "READ_ONLY_ARGUMENTS", "Reach", "SecurityTier",
    "SemanticTier", "UNCARDED_EFFECTS",
    "ToolEffectProfile", "get_effect_profile", "classify_mcp_tool_effect",
    "DESTINATIONS", "MCP_DESTINATION_FIELDS", "REACH", "destination_defaults",
    "destination_fields", "is_plain_read", "is_read_only", "reach",
    "read_only_arguments", "requires_semantic_check",
    "requires_security_approval", "writes_only_working_state",
]


class EffectKind(Enum):
    NONE = "none"
    READ = "read"
    #: Writes only the turn's own working state -- the scratchpad, the long
    #: task's plan -- which nothing but the agent's own context reads back
    #: (``store_registry.TOOL_WRITES`` readers all ``context:``), each note
    #: stamped with what its turn had read. Asks nothing after outside-sourced
    #: memory (:func:`writes_only_working_state`, 2026-12-17).
    WORKING_STATE = "working_state"
    WRITE_MEMORY = "write_memory"
    WRITE_FS = "write_fs"
    EXEC = "exec"
    SCHEDULE = "schedule"
    OUTBOUND = "outbound"
    CONFIG = "config"
    DELEGATE = "delegate"
    IDENTITY = "identity"


class SecurityTier(Enum):
    SAFE = "safe"
    WRITE = "write"
    DANGER = "danger"
    UNSAFE = "unsafe"          # always blocked / fail-closed


class SemanticTier(Enum):
    NONE = "none"              # reads, pure Q&A — gate doesn't care
    LOW = "low"
    HIGH = "high"              # memory/schedule/fs — gate resolves slots
    CRITICAL = "critical"      # exec/outbound/config/identity — always confirm


@dataclass(frozen=True)
class ToolEffectProfile:
    name: str
    effect: EffectKind
    security_tier: SecurityTier
    semantic_tier: SemanticTier
    act: str | None = None             # commitment act (plan §3.5) or None for reads
    required_slots: tuple[str, ...] = field(default_factory=tuple)
    registered: bool = True            # False → inferred fail-closed profile


#: Read-tier tools that write only when an argument asks them to, and the
#: values that keep them read-only (2026-11-15). ``crawl_site`` is a read
#: tool, but saved every page it fetched into the workspace unless ``save``
#: was false (its default is true), under a folder its caller chose: a
#: scheduled task with ``read`` tools and an A2A turn wrote files. A read set
#: runs these tools with these values (:func:`read_only_arguments`, applied by
#: ``agent_runner.DeclaredToolExecutor``, which also drops the arguments from
#: the tools it offers), and the MCP server never calls one read-only.
#: ``tests/test_read_tools_never_write.py`` reads every read-tier tool's code
#: for what it can write and holds this table to it: each write it finds sits
#: under a test of one of these arguments.
READ_ONLY_ARGUMENTS: dict[str, dict[str, object]] = {
    "crawl_site": {"save": False},
}


def read_only_arguments(tool_name: str, arguments: dict | None) -> dict:
    """*arguments* for *tool_name* in a read set: the values of
    :data:`READ_ONLY_ARGUMENTS` over whatever the caller passed."""
    forced = READ_ONLY_ARGUMENTS.get(tool_name or "")
    out = dict(arguments or {})
    if forced:
        out.update(forced)
    return out


#: Where each tool that sends a message to someone names its recipients
#: (FA-117): the send_outbound resolver checks exactly these arguments against
#: ``agent.commitment.outbound_allowed_targets``, every address in each. An
#: empty tuple: the tool sends to the conversation the turn runs in only.
#: ``tests/test_outbound_targets_declared.py`` finds every registered tool
#: that takes a recipient or sends a message and fails on one missing here.
OUTBOUND_TARGET_FIELDS: dict[str, tuple[str, ...]] = {
    "email_send": ("to", "cc"),
    "dispatch_notification": ("recipient_id",),
    "send_approval_request": (),
    "send_message": ("target_id",),
    "send_file": (),
}

#: The effects that ask: a tool profiled with one of them, or that names a
#: recipient (:data:`OUTBOUND_TARGET_FIELDS`), is danger tier -- it shows a
#: card -- unless :data:`UNCARDED_EFFECTS` says why it needs none. The tier
#: follows the effect (2026-12): ``send_approval_request`` and
#: ``x_upload_media`` were outbound and ran with no card, while
#: ``send_message`` and ``dispatch_notification``, the same send, asked.
#: ``tests/test_effect_tier_follows.py`` reads every profile and fails on one
#: that does not ask and is not declared.
CARDED_EFFECTS = frozenset({EffectKind.OUTBOUND, EffectKind.EXEC, EffectKind.IDENTITY})

#: The tools with an effect in :data:`CARDED_EFFECTS` that show no card, and
#: why. A tool here names no recipient.
UNCARDED_EFFECTS: dict[str, str] = {
    "send_approval_request": (
        "names no recipient: it asks the asker's own conversation -- the chat "
        "the turn runs in, or for a web turn the person's own linked chat app "
        "(send_message.web_gateway_block) -- never a chat the model names"
    ),
}


# ── explicit profiles (effect, semantic_tier, act, required_slots) ──────────
# security_tier is derived from CANONICAL/TOOL_TIERS for parity (see below).
# Historical records can still name code_exec, run_tests or git_push_pull.
# Keep their effects aligned with TOOL_TIERS even though dispatch retired them.
_PROF: dict[str, tuple[EffectKind, SemanticTier, str | None, tuple[str, ...]]] = {
    # schedule / remind (the CoPilot act)
    "schedule_task": (EffectKind.SCHEDULE, SemanticTier.HIGH, "remind",
                      ("event_ref|event_at", "fire_at|lead", "prompt")),
    "cancel_scheduled": (EffectKind.SCHEDULE, SemanticTier.HIGH, "cancel_job",
                         ("job_id",)),
    # Editing a scheduled job mutates what runs autonomously; HITL gates it.
    # act=edit_job: the resolver checks the id is a live job of the caller's
    # tenant and runs the memory guard on a new absolute time (Scheduled
    # audit SCH-S03/E03; it was audit-only, act=None).
    "edit_scheduled": (EffectKind.SCHEDULE, SemanticTier.HIGH, "edit_job",
                       ("job_id",)),
    # memory (graph cleanup + store — omitting these fail-closes merge/delete)
    "memory_store": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                     "store_fact|revise_fact",
                     ("subject", "predicate", "object")),
    "memory_search": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "memory_read": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "memory_list": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "memory_list_beliefs": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "memory_list_entities": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "memory_invalidate": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                          "store_fact|revise_fact", ("belief_id",)),
    "memory_forget_mentions": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                               "store_fact|revise_fact", ("text",)),
    "memory_merge_entities": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                              "store_fact|revise_fact",
                              ("source_id", "target_id")),
    "memory_link_entities": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                             "store_fact|revise_fact",
                             ("subject", "object")),
    "memory_delete_entity": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                             "store_fact|revise_fact", ("entity_id",)),
    "memory_purge_empty_entities": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                                    "store_fact|revise_fact", ()),
    "memory_admin": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH,
                     "store_fact|revise_fact", ()),
    # filesystem
    "file_write": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs",
                   ("path", "op")),
    "file_apply_patch": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs",
                         ("path", "op")),
    "file_apply_patch_set": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs",
                            ("path", "op")),
    "file_append": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs",
                    ("path",)),
    "file_delete": (EffectKind.WRITE_FS, SemanticTier.CRITICAL, "mutate_fs",
                    ("path", "op")),
    "file_restore": (EffectKind.WRITE_FS, SemanticTier.CRITICAL, "mutate_fs",
                     ("checkpoint_id", "path", "op")),
    "file_read": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "mcp_list_resources": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "mcp_read_resource": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "mcp_list_prompts": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "mcp_get_prompt": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "file_search": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "file_list": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "codebase_search": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "codebase_status": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "send_file": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
                  ("path",)),
    # Path grants expand the FS allowlist (HITL danger).
    "request_path_access": (EffectKind.CONFIG, SemanticTier.CRITICAL, "config_change",
                            ("path", "mode")),
    # exec
    "shell_exec": (EffectKind.EXEC, SemanticTier.CRITICAL, "exec", ("command",)),
    "code_exec": (EffectKind.EXEC, SemanticTier.CRITICAL, "exec", ("command",)),
    "python_exec": (EffectKind.EXEC, SemanticTier.CRITICAL, "exec", ("command",)),
    "run_tests": (EffectKind.EXEC, SemanticTier.HIGH, "exec", ()),
    "browser_eval_js": (EffectKind.EXEC, SemanticTier.HIGH, "exec", ()),
    "computer_use": (EffectKind.EXEC, SemanticTier.HIGH, "exec", ("goal",)),
    # config
    "config_save": (EffectKind.CONFIG, SemanticTier.CRITICAL, "config_change", ()),
    "config_read": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "vault_delete": (EffectKind.CONFIG, SemanticTier.CRITICAL, "config_change", ()),
    "vault_retrieve": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # outbound
    "email_send": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
                   ("target",)),
    "email_delete": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound", ()),
    "email_categorize": (EffectKind.OUTBOUND, SemanticTier.HIGH, None, ()),
    "email_accounts": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "email_list": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "email_get": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "email_analyze": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "x_post": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
               ("text",)),
    "x_delete_post": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
                      ("tweet_id",)),
    "x_status": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "x_account": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # Reads a post's media from X and saves it in the workspace (downloads/x).
    "x_download_media": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "download_image": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    # Scheduling a post is an outbound public write (approve once at booking);
    # cancelling it is the matching outbound mutation. Both ALWAYS-HITL.
    "x_schedule_post": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
                        ("text",)),
    "x_schedule_repost": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound",
                          ("tweet_id",)),
    "x_cancel_scheduled_post": (EffectKind.OUTBOUND, SemanticTier.CRITICAL,
                                "send_outbound", ("post_id",)),
    "x_list_scheduled": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # The whole X API (2026-11-17). A write of any shape -- like, follow,
    # block, a direct message, a list -- always asks on a card that shows the
    # whole call (ALWAYS_HITL_TOOLS); its recipients are path or body values
    # of many shapes, so the outbound allowlist does not judge it (act None).
    # CRITICAL keeps it out of every swarm worker (default_worker_scope).
    "x_api_operations": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "x_api_read": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "x_api_act": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, None, ("operation",)),
    # Uploads a workspace file to X: nothing is published until a post (which
    # asks) carries its media id; X drops an upload no post uses. The file
    # leaves the machine all the same, so the upload asks too (danger tier).
    "x_upload_media": (EffectKind.OUTBOUND, SemanticTier.HIGH, None, ()),
    # git / github
    "git_commit": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "git_push_pull": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "git_push": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "git_pull": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "git_merge": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "github_create_pr": (EffectKind.OUTBOUND, SemanticTier.HIGH, "send_outbound", ()),
    "github_merge_pr": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, "send_outbound", ()),
    # Reads of the linked account. "follow" is not a read token, so without
    # this profile github_follow_back would fail closed as unsafe.
    "github_read": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "github_follow_back": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # Follow and unfollow are outward writes in the owner's name. One card
    # lists every login (ALWAYS_HITL_TOOLS). act is None: the logins are not
    # chat recipients, so the outbound allowlist does not judge them.
    # CRITICAL keeps them out of swarm workers.
    "github_follow": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, None, ()),
    "github_unfollow": (EffectKind.OUTBOUND, SemanticTier.CRITICAL, None, ()),
    # install / delegate
    "install_python_packages": (EffectKind.EXEC, SemanticTier.CRITICAL, "exec", ()),
    "install_npm_packages": (EffectKind.EXEC, SemanticTier.CRITICAL, "exec", ()),
    "install_agent_skill": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    "uninstall_agent_skill": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    # misc
    "sqlite_query": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "current_datetime": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "use_tools": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # Chat-app messages (FA-117). Each names its recipient (``target_id`` /
    # ``recipient_id``: any chat the bot can reach, not only the operator's),
    # so each is send_outbound and the outbound allowlist checks that field
    # (OUTBOUND_TARGET_FIELDS). They were audit-only (act None) "because
    # they reach only the operator": the arguments say otherwise, and an
    # allowlist set in Settings → Safety covered only email.
    # send_approval_request asks a question in a chat app; it is NOT a HITL
    # card (no buttons, no `hitl approve` line, bound to no interrupt: audit
    # 2026-10-26 AUD-060), and decides nothing. Since 2026-12 it names no
    # recipient: it asks in this conversation only (UNCARDED_EFFECTS).
    "send_message": (EffectKind.OUTBOUND, SemanticTier.HIGH, "send_outbound", ("target_id",)),
    "send_approval_request": (EffectKind.OUTBOUND, SemanticTier.HIGH, "send_outbound", ()),
    "dispatch_notification": (EffectKind.OUTBOUND, SemanticTier.HIGH, "send_outbound",
                              ("recipient_id",)),
    "context_info": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "read_my_chats": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # A finding fed back into this chat's own working memory, stamped.
    "update_scratchpad": (EffectKind.WORKING_STATE, SemanticTier.NONE, None, ()),
    # Durable draft persistence (context-integrity S1-3) — effect-free from
    # the commitment layer's view: it only WRITES an artifact row. Its whole
    # purpose is to make the outbound act VERIFIABLE, not to act.
    "save_proposal": (EffectKind.NONE, SemanticTier.NONE, None, ()),
    "x_draft_posts": (EffectKind.NONE, SemanticTier.NONE, None, ()),  # a saved draft, as save_proposal
    "list_proposals": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # Retire/restore unused drafts: internal and reversible, never touches a
    # posted or scheduled one (effect-free from the commitment layer's view).
    "discard_proposal": (EffectKind.NONE, SemanticTier.NONE, None, ()),
    # Internal task-state bookkeeping (mutates only the ledger DB, never the
    # world) — unregistered, the commitment layer denied it as a fail-closed
    # unregistered mutator (2026-08-27 live: the model's add_finding was
    # rejected mid-turn). The plan is fed back into the chat's context only.
    "task_plan": (EffectKind.WORKING_STATE, SemanticTier.NONE, None, ()),
    "wait_for_child_run": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "mcp_test_server": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # knowledge library
    "knowledge_list_libraries": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "knowledge_search": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "knowledge_create_library": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH, None, ()),
    "knowledge_ingest_url": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH, None, ()),
    "knowledge_ingest_site": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH, None, ()),
    # research
    "plan_research_queries": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "critique_synthesis_gaps": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "list_research_papers": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "research_readiness": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "research_session_status": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "cancel_research_session": (EffectKind.WRITE_MEMORY, SemanticTier.HIGH, None, ()),
    "start_deep_research": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    # swarm / sub-agents
    "spawn_agent": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    "spawn_agents": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    "dispatch_swarm": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ()),
    # A swarm worker hands its task to another worker (swarm/handoff.py): the
    # same act as dispatch_swarm, so a worker scope without "delegate"
    # refuses it.
    "handoff_to_worker": (EffectKind.DELEGATE, SemanticTier.HIGH, "delegate", ("worker",)),
    "check_swarm_task": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # the run registry (kazma_core.runs): read only; acting is the owner's
    "list_runs": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "run_status": (EffectKind.READ, SemanticTier.NONE, None, ()),
    # native skills commonly loaded
    "lint_code": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "format_code": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "run_unit_tests": (EffectKind.EXEC, SemanticTier.HIGH, "exec", ()),
    "generate_pdf": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "generate_docx": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "generate_xlsx": (EffectKind.WRITE_FS, SemanticTier.HIGH, "mutate_fs", ()),
    "browser_navigate": (EffectKind.NONE, SemanticTier.LOW, None, ()),
    "browser_click": (EffectKind.NONE, SemanticTier.LOW, None, ()),
    "browser_extract_text": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "browser_screenshot": (EffectKind.READ, SemanticTier.NONE, None, ()),
    "browser_fill_form": (EffectKind.NONE, SemanticTier.LOW, None, ()),
}


# ── security-tier derivation (parity with CANONICAL / TOOL_TIERS) ───────────

_TIER_MAP = {"safe": SecurityTier.SAFE, "read": SecurityTier.SAFE,
             "write": SecurityTier.WRITE, "danger": SecurityTier.DANGER}


def _security_tier(name: str) -> SecurityTier:
    """CANONICAL is the authority for danger; TOOL_TIERS for the rest."""
    if name in CANONICAL_DANGER_TOOLS:
        return SecurityTier.DANGER
    tier = TOOL_TIERS.get(name)
    if tier in _TIER_MAP:
        return _TIER_MAP[tier]
    return SecurityTier.UNSAFE


# ── fail-closed inference for unregistered tools (plan §5.2) ───────────────
# Tokenize snake_case identifiers and match WHOLE tokens (not substrings —
# "widget" must not match "get", "barcommit" must not match "commit").

_MUTATOR_TOKENS = frozenset({
    "write", "save", "delete", "remove", "drop", "exec", "run", "spawn",
    "send", "schedule", "cancel", "config", "install", "deploy", "update",
    "create", "merge", "push", "pull", "commit", "set", "put", "post",
    "apply", "grant", "revoke", "reset", "clear", "wipe", "override",
})
_READ_TOKENS = frozenset({
    "read", "list", "get", "search", "recall", "fetch", "view", "show",
    "query", "status", "info", "check", "has", "is", "count", "describe",
    "inspect", "exists", "find", "lookup",
})


def _infer_unknown(name: str) -> ToolEffectProfile:
    """Fail-closed profile for a tool with no explicit entry.

    Mutator token present → ``critical`` / unsafe (deny by default). Pure read
    tokens → safe. No recognizable token (ambiguous) → fail-closed. The point:
    omission is never free-fire (the dormant-HITL failure mode, AGENTS.md §7).
    """
    tokens = set(re.split(r"[^a-zA-Z0-9]+", (name or "").lower())) - {""}
    is_mut = bool(tokens & _MUTATOR_TOKENS)
    is_read = bool(tokens & _READ_TOKENS)
    if is_read and not is_mut:
        return ToolEffectProfile(name, EffectKind.READ, SecurityTier.SAFE,
                                 SemanticTier.NONE, None, (), registered=False)
    # mutator token OR ambiguous → fail closed
    return ToolEffectProfile(name, EffectKind.NONE, SecurityTier.UNSAFE,
                             SemanticTier.CRITICAL, None, (), registered=False)


# ── public API ─────────────────────────────────────────────────────────────

def classify_mcp_tool_effect(tool_name: str, description: str = "") -> ToolEffectProfile:
    """Classify an MCP tool into a :class:`ToolEffectProfile` (plan §5).

    Reuses :func:`kazma_core.mcp.manager.classify_mcp_tool`'s danger/safe
    name-pattern logic but maps to the registry's security + semantic tiers so
    the commitment gate sees MCP tools (they were previously on a separate
    classification path). MCP tools are never in the explicit registry, so they
    are ``registered=False``; the fail-closed invariant still holds (unknown →
    critical). The optional *description* is accepted for future schema-based
    refinement but currently unused.
    """
    try:
        from kazma_core.mcp.manager import classify_mcp_tool

        cls = classify_mcp_tool(tool_name)
    except Exception:
        cls = "unknown"
    name = tool_name or ""
    if cls == "safe":
        return ToolEffectProfile(name, EffectKind.READ, SecurityTier.SAFE,
                                 SemanticTier.NONE, None, (), registered=False)
    # danger → HITL security applies; unknown → fail-closed unsafe. Both are
    # semantically critical so the gate resolves them.
    sec = SecurityTier.DANGER if cls == "danger" else SecurityTier.UNSAFE
    return ToolEffectProfile(name, EffectKind.NONE, sec, SemanticTier.CRITICAL,
                             None, (), registered=False)


def get_effect_profile(tool_name: str) -> ToolEffectProfile:
    """Return the side-effect profile for *tool_name*.

    Explicit profile → used. Known to CANONICAL/TOOL_TIERS but no explicit
    profile → a danger-tier default. MCP tools (``mcp__server__tool``) →
    :func:`classify_mcp_tool_effect`. Otherwise → fail-closed inference (§5.2).
    """
    name = tool_name or ""
    prof = _PROF.get(name)
    if prof is not None:
        effect, sem, act, slots = prof
        return ToolEffectProfile(
            name, effect, _security_tier(name), sem, act, slots, registered=True)
    # known danger tool without an explicit profile → danger default
    if name in CANONICAL_DANGER_TOOLS or name in TOOL_TIERS:
        return ToolEffectProfile(name, EffectKind.NONE, _security_tier(name),
                                 SemanticTier.HIGH, None, (), registered=True)
    # MCP tools → classify via the MCP name-pattern logic (§5)
    if name.startswith("mcp__"):
        return classify_mcp_tool_effect(name)
    return _infer_unknown(name)


def is_read_only(tool_name: str) -> bool:
    """True if the tool has no durable side effect (read / none / the turn's
    own working state)."""
    p = get_effect_profile(tool_name)
    return p.effect in (EffectKind.READ, EffectKind.NONE, EffectKind.WORKING_STATE) and p.security_tier in (
        SecurityTier.SAFE, SecurityTier.WRITE)


def is_plain_read(tool_name: str) -> bool:
    """True if the tool only reads: its effect is a read (or none) and its
    tier is a read tier (``TOOL_TIERS`` ``read`` or ``safe``). A write-tier
    tool profiled with no effect still saves a file, a draft, a document or a
    skill, so it is not one."""
    p = get_effect_profile(tool_name)
    return p.effect in (EffectKind.READ, EffectKind.NONE) and p.security_tier is SecurityTier.SAFE


def writes_only_working_state(tool_name: str) -> bool:
    """True if the tool writes only the turn's own working state
    (:attr:`EffectKind.WORKING_STATE`, declared by name in this registry) at
    the write tier. ``tests/test_outside_memory_working_state.py`` holds each
    such declaration to the tool's other declarations: what it writes, who
    reads it back, and the stamp on its words."""
    p = get_effect_profile(tool_name)
    return p.registered and p.effect is EffectKind.WORKING_STATE and p.security_tier is SecurityTier.WRITE


class Reach(Enum):
    """How far a call's effect may go (:func:`reach`)."""

    READ = "read"          # it only looks
    LOCAL = "local"        # it changes this machine or Kazma's own records
    MAYBE = "maybe"        # it drives a page or a desktop: it may act outside, or not
    OUTSIDE = "outside"    # it acts outside, or cannot be told apart from a tool that does


#: Tools with no durable effect that only look, or keep Kazma's own notes.
_LOOKS_ONLY = frozenset({"browser_navigate", "task_plan", "update_scratchpad"})
#: Local by their profile, but they reach another machine.
_REACHES_OUT = frozenset({"git_push", "git_push_pull"})
#: Commands: what a command reaches is its own (:func:`_command_reaches_out`),
#: or an external step's: that step acts outside through it.
_COMMANDS = frozenset({"shell_exec", "code_exec", "python_exec"})
#: They drive a page or a desktop, and a click may send or submit.
_DRIVES = frozenset({"browser_click", "browser_fill_form", "browser_eval_js", "computer_use"})
_LOCAL_EFFECTS = frozenset({
    EffectKind.WRITE_FS, EffectKind.WRITE_MEMORY, EffectKind.CONFIG, EffectKind.SCHEDULE, EffectKind.EXEC,
})

#: How far each tool that writes or acts with no effect of its own in the
#: profiles above reaches (known by its tier alone). Every such tool is
#: declared here: ``tests/test_outside_actions_run_once.py`` fails on one
#: that is not (:func:`_reach_declared`).
REACH: dict[str, Reach] = {
    # documents, exports and research: files on this machine
    "activate_skill": Reach.LOCAL, "convert_document": Reach.LOCAL, "digest_research_file": Reach.LOCAL,
    "document_cancel": Reach.LOCAL, "document_convert": Reach.LOCAL, "document_import": Reach.LOCAL,
    "document_index": Reach.LOCAL, "document_redact": Reach.LOCAL, "export_session": Reach.LOCAL,
    "generate_image": Reach.LOCAL, "generate_markdown_doc": Reach.LOCAL, "generate_pptx": Reach.LOCAL,
    "generate_ui_mockup": Reach.LOCAL, "ocr_document": Reach.LOCAL, "pdf_fill_form": Reach.LOCAL,
    "pdf_merge": Reach.LOCAL, "pdf_redact": Reach.LOCAL, "pdf_split": Reach.LOCAL,
    "read_url_to_file": Reach.LOCAL, "run_research_pipeline": Reach.LOCAL,
    "summarize_research_file": Reach.LOCAL, "synthesize_from_digests": Reach.LOCAL,
    # this machine's repository and vault
    "git_checkout": Reach.LOCAL, "vault_store": Reach.LOCAL,
    # a skill folder on this machine
    "install_agent_skill": Reach.LOCAL, "uninstall_agent_skill": Reach.LOCAL,
    # the person's calendar and GitHub
    "create_event": Reach.OUTSIDE, "update_event": Reach.OUTSIDE, "delete_event": Reach.OUTSIDE,
    "github_create_issue": Reach.OUTSIDE, "github_comment_issue": Reach.OUTSIDE,
}

#: The words of a command that send or publish: ``git push``, a ``curl`` or
#: ``wget`` that sends data, ``gh`` that creates, changes or deletes.
_SENDING_METHODS = frozenset({"post", "put", "patch", "delete"})
_CURL_SENDS = frozenset({"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json", "-F",
                         "--form", "-T", "--upload-file"})
_GH_CHANGES = frozenset({"create", "merge", "close", "reopen", "edit", "delete", "comment", "review",
                         "upload", "fork", "transfer", "archive"})
_PUBLISHES = {"npm": "publish", "twine": "upload", "docker": "push", "cargo": "publish", "gem": "push"}


def _segments(command: str) -> list[list[str]]:
    """*command*'s simple commands (split at ``;``, ``&&``, ``||`` and
    ``|``), each its words. Linear: one pass over the text."""
    import shlex

    try:
        lexer = shlex.shlex(str(command or ""), posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = str(command or "").split()
    out: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set(";&|"):
            out.append([])
        else:
            out[-1].append(token)
    return [seg for seg in out if seg]


def _command_reaches_out(command: str) -> bool:
    """Whether a shell command sends, pushes or publishes outside this
    machine (module table above). Unknown words are local."""
    for seg in _segments(command):
        program = seg[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        rest = [w.lower() for w in seg[1:]]
        if program == "git" and "push" in rest:
            return True
        if program == "curl":
            if any(w in _CURL_SENDS or w.startswith(("--data", "--form", "--json")) for w in seg[1:]):
                return True
            for i, w in enumerate(rest):
                method = w[2:] if w.startswith("-x") and len(w) > 2 else (
                    rest[i + 1] if w in ("-x", "--request") and i + 1 < len(rest) else "")
                if method.split("=")[-1] in _SENDING_METHODS:
                    return True
                if w.startswith("--request=") and w.split("=", 1)[1] in _SENDING_METHODS:
                    return True
        if program == "wget" and any(w.startswith(("--post", "--method=post", "--method=put",
                                                   "--method=delete", "--body")) for w in rest):
            return True
        if program == "gh" and (any(w in _GH_CHANGES for w in rest[:3]) or (
                rest[:1] == ["api"] and any(w in ("-x", "--method", "-f", "--field", "--raw-field",
                                                  "--input") for w in rest))):
            return True
        if program in _PUBLISHES and _PUBLISHES[program] in rest:
            return True
        if program in ("ssh", "scp", "sftp", "rsync") and (program != "rsync" or any(":" in w for w in rest)):
            return True
    return False


def _reach_declared(tool_name: str) -> bool:
    """Whether *tool_name*'s reach comes from a declaration: a profile with an
    effect of its own, the tables above, or the MCP rule -- never a guess."""
    name = tool_name or ""
    if name in REACH or name in _LOOKS_ONLY or name in _REACHES_OUT or name in _COMMANDS or name in _DRIVES:
        return True
    profile = get_effect_profile(name)
    if name.startswith("mcp__") or profile.effect != EffectKind.NONE or name in _PROF:
        return True
    return profile.security_tier == SecurityTier.SAFE


def reach(tool_name: str, *, step_kind: str = "", arguments: Any = None) -> Reach:
    """How far a call of *tool_name* (with *arguments*) may reach, for a plan
    step of *step_kind*.

    The one answer to "may this call have acted outside this machine": the
    effect receipts never repeat an :attr:`Reach.OUTSIDE` call by themselves
    (``agent.effect_journal``), and a plan step names the calls that can
    prove it by it (``agent.step_proof``). Each tool's reach is declared
    (:func:`_reach_declared`); an MCP server's write reaches outside (another
    program, often another service). A tool nothing declares -- a plugin
    registered at run time -- is :attr:`Reach.MAYBE`: never held back as an
    outside action, never refused as a local one.
    """
    name = tool_name or ""
    if name in REACH:
        return REACH[name]
    profile = get_effect_profile(name)
    effect = profile.effect
    if name in _LOOKS_ONLY or effect == EffectKind.READ or (
        effect == EffectKind.NONE and profile.security_tier == SecurityTier.SAFE
    ):
        return Reach.READ
    if name in _REACHES_OUT or effect in (EffectKind.OUTBOUND, EffectKind.IDENTITY, EffectKind.DELEGATE):
        return Reach.OUTSIDE
    if name in _COMMANDS:
        command = arguments.get("command") or arguments.get("code") if isinstance(arguments, dict) else ""
        sends = _command_reaches_out(str(command or ""))
        return Reach.OUTSIDE if sends or str(step_kind or "").strip().lower() == "external" else Reach.LOCAL
    if name in _DRIVES:
        return Reach.MAYBE
    if effect in _LOCAL_EFFECTS or (effect == EffectKind.NONE and name in _PROF):
        return Reach.LOCAL
    if name.startswith("mcp__"):
        return Reach.OUTSIDE
    return Reach.MAYBE


#: Where a call of each tool that reaches outside goes: the argument fields
#: naming who or what receives it -- recipients, a chat, an issue, an event,
#: a post, a remote -- each a parameter the tool takes. A done call is asked
#: about only within its own turn, plan task or scheduled occurrence, and
#: there where it goes decides whether a second call is the same work
#: (``effect_journal.Fence``); a call naming none is compared by its tool. A
#: command's destination is the command. Every tool that may reach outside is
#: declared (:func:`_destinations_declared`), each field a parameter of the
#: tool (``tests/test_outside_actions_run_once.py``).
DESTINATIONS: dict[str, tuple[str, ...]] = {
    # messages and mail
    "email_send": ("to", "cc", "message_id"),
    "email_delete": ("message_id",), "email_categorize": ("message_id",),
    "send_message": ("target_id", "backend"),
    "dispatch_notification": ("channel", "recipient_id"),
    "send_file": (), "send_approval_request": (),
    # the person's calendar: a new event has no guests, only the calendar
    "create_event": (), "update_event": ("event_id",), "delete_event": ("event_id",),
    # GitHub and git remotes
    "git_push": ("remote", "branch"), "git_push_pull": ("remote", "branch"),
    "github_create_issue": (), "github_comment_issue": ("number",),
    "github_create_pr": ("head", "base"), "github_merge_pr": ("number",),
    "github_follow": ("users",), "github_unfollow": ("users",),
    # X
    "x_post": ("reply_to_id", "quote_tweet_id"), "x_schedule_post": ("reply_to_id", "quote_tweet_id"),
    "x_delete_post": ("tweet_id",), "x_schedule_repost": ("tweet_id",),
    "x_cancel_scheduled_post": ("post_id",), "x_upload_media": (), "x_api_act": ("operation", "path"),
    # work handed to another worker: the work itself is the destination
    "dispatch_swarm": (), "handoff_to_worker": (), "spawn_agent": (), "spawn_agents": (),
    "start_deep_research": (),
    # commands, when they send or serve an external step
    "shell_exec": ("command",), "code_exec": ("code",), "python_exec": ("code",),
}

#: The value a destination field takes when a call leaves it out: the
#: tool's own default, so ``send_message(target_id="42")`` and the same with
#: ``backend="telegram"`` go to one chat.
_DESTINATION_DEFAULTS: dict[str, dict[str, str]] = {
    "send_message": {"backend": "telegram"},
    "git_push": {"remote": "origin"}, "git_push_pull": {"remote": "origin"},
    "github_create_pr": {"base": "main"},
}

#: An MCP server's write (its tools are named at run time): the argument
#: fields that name its destination. A call's field is read without case,
#: ``_`` or ``-`` (``teamId`` is ``team_id``: ``outside_request._field_name``).
MCP_DESTINATION_FIELDS: tuple[str, ...] = (
    "to", "cc", "bcc", "recipient", "recipients", "email", "attendees", "phone", "phone_number",
    "channel", "channel_id", "chat_id", "thread_ts", "user_id", "team_id", "conversation_id", "recipient_id",
    "target_id", "space_id", "page_id", "database_id", "parent", "parent_id", "block_id", "document_id",
    "file_id", "folder_id", "spreadsheet_id", "sheet_id",
    "repo", "repository", "owner", "number", "issue_number", "pull_number", "issue_id", "issue_key",
    "ticket_id", "project_id", "project_key", "board_id", "list_id", "card_id",
    "calendar_id", "event_id", "payment_intent", "charge", "customer", "customer_id", "invoice",
    "subscription", "account_id",
    "url", "id",
)


def destination_fields(tool_name: str) -> tuple[str, ...] | None:
    """The argument fields naming where a call of *tool_name* goes
    (:data:`DESTINATIONS`, :data:`MCP_DESTINATION_FIELDS` for an MCP write);
    ``()`` for a tool that names none; None for a tool nothing declares."""
    name = tool_name or ""
    if name in DESTINATIONS:
        return DESTINATIONS[name]
    if name.startswith("mcp__"):
        return MCP_DESTINATION_FIELDS
    return None


def destination_defaults(tool_name: str) -> dict[str, str]:
    """The defaults of *tool_name*'s destination fields
    (:data:`_DESTINATION_DEFAULTS`)."""
    return dict(_DESTINATION_DEFAULTS.get(tool_name or "", {}))


#: The destination field naming the chat platform a chat-sending tool's
#: chat is on: ``send_message(target_id="telegram:42")`` and
#: ``send_message(target_id="42", backend="telegram")`` go to one chat
#: (``outside_request._chat_place``).
_DESTINATION_PLATFORM: dict[str, str] = {"send_message": "backend", "dispatch_notification": "channel"}


def destination_platform_field(tool_name: str) -> str:
    """The destination field of *tool_name* naming its chat's platform
    (:data:`_DESTINATION_PLATFORM`); "" for a tool that has none."""
    return _DESTINATION_PLATFORM.get(tool_name or "", "")


def _destinations_declared(tool_name: str) -> bool:
    """Whether a tool that may reach outside -- by itself, or as the command
    of an external step -- says where its calls go (:data:`DESTINATIONS`)."""
    if reach(tool_name, step_kind="external") != Reach.OUTSIDE:
        return True
    return destination_fields(tool_name) is not None


def requires_semantic_check(tool_name: str, *, enabled: bool = True) -> bool:
    """Whether the commitment gate should resolve this tool (plan §5.2).

    ``semantic_tier >= LOW`` AND the layer is enabled. Reads short-circuit.
    """
    return enabled and get_effect_profile(tool_name).semantic_tier != SemanticTier.NONE


def requires_security_approval(tool_name: str, hitl_enabled: bool) -> bool:
    """Whether the existing HITL security gate should prompt (plan §5.2).

    ``security_tier == DANGER`` AND HITL enabled. Mirrors the existing
    ``requires_approval`` rule but read from the registry.
    """
    return (hitl_enabled
            and get_effect_profile(tool_name).security_tier == SecurityTier.DANGER)
