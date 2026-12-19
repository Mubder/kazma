"""Kazma's own stores, declared once — and how the model reads each back.

Born 2026-09-25. Asked to "list the remaining posts", the agent spent 67
tool calls and an operator-approved ``python_exec`` byte-dumping
``agent_artifacts.db``: it could SAVE drafts (``save_proposal``) but had no
tool to READ them, and every direct route to its own database is refused.
The SQL tool refused and offered nothing; ``file_read`` returned the raw
SQLite bytes; ``python_exec`` let it through because its list of store
names had never heard of ``agent_artifacts.db``.

That exposed one decision kept as five hand-written answers that had
drifted apart — "is this file one of Kazma's stores?":

- the SQL tool's refusal list (15 names),
- path policy's name list (derived from ``kazma_core.paths``, 12 names),
  behind the approval-card disclosure and the ``python_exec`` refusal,
- path policy's location rule (any database under the data dir),
- the migration exporter's list of files to carry (14 names),
- the migration importer's map of files to restore.

This module is the one answer, in three tables:

``STORES``
    Every database Kazma keeps: what it holds and whether it travels in a
    ``kazma migrate`` bundle. ``tests/test_store_registry.py`` fails when
    product code names a database file that is not declared here.

``DATA_DIR_ENTRIES``
    Everything else Kazma keeps directly in the data dir, and whether a
    bundle carries it (:func:`carried_in_bundle`). Anything undeclared there
    is the operator's own and travels.

``TOOL_WRITES``
    Every tool that can change anything: where its writes land and which
    tools (or which context feeder) give the model that data back. A write
    to a Kazma store MUST name a reader the model can call without an
    approval — no note excuses it. That rule is per WRITER, not per store:
    ``agent_artifacts.db`` always had a reader (the scratchpad is fed back
    into context every turn), and that is exactly why a per-store rule
    would have passed while the drafts half had none.

Every door the model might try — the SQL tools, the file tools,
``python_exec``, ``shell_exec``, the approval card — asks
:func:`is_kazma_store` and answers with :func:`store_refusal`, which names
the reader. A refusal that says only "no" is what sent the model digging.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "CONFIG_FILE_NAMES",
    "CONTEXT_FEEDERS",
    "DATA_DIR_ENTRIES",
    "DYNAMIC_NAME_SITES",
    "INSTALL_CODE_ENTRIES",
    "INSTALL_DEPLOY_RECORD",
    "IMPORTABLE_SUFFIXES",
    "KAZMA_PACKAGES",
    "MIGRATION_DISPOSITIONS",
    "NOT_BACKED_UP",
    "REACHED_BY_WALKING_UP",
    "SPACE_RULES",
    "SPACE_RULE_KINDS",
    "SPACE_TODAY_STATES",
    "STORES",
    "STORE_ARCHIVES",
    "STORE_FAMILIES",
    "TOOL_WRITES",
    "DataDirEntry",
    "SpaceRule",
    "Store",
    "Write",
    "bundle_family_patterns",
    "bundle_store_names",
    "carried_in_bundle",
    "content_columns",
    "distinctive_store_names",
    "install_checkout_root",
    "install_reached_from",
    "install_root_of",
    "install_under",
    "is_config_file_name",
    "is_in_install_tree",
    "is_kazma_config_file",
    "is_kazma_install_path",
    "is_kazma_secret_file",
    "is_kazma_store",
    "is_secret_file_name",
    "kazma_exclude_pathspecs",
    "kazma_excluded_among",
    "kazma_file_under",
    "kazma_files_in",
    "kazma_member",
    "kazma_paths_among",
    "newer_kept_stores",
    "readers_for_store",
    "space_rule",
    "store_name_for",
    "store_refusal",
    "untracked_code_at_top",
]

logger = logging.getLogger(__name__)

#: How a store crosses machines in a ``kazma migrate`` bundle.
MIGRATION_DISPOSITIONS = {
    "bundle": "copied into the bundle and restored on import",
    "settings": "carried inside the settings export (config.yaml + tables)",
    "documents": "carried with the document store export",
    "rebuilt": "not carried: rebuilt from other data or on demand",
    "machine": "not carried: only meaningful on this machine",
    "legacy": "not carried: nothing current writes it",
}


@dataclass(frozen=True)
class Store:
    """One of Kazma's databases."""

    holds: str
    migration: str
    #: Why, whenever migration is not "bundle".
    reason: str = ""
    #: Generic filename (``sessions.db``): recognised by LOCATION only, never
    #: by bare name — a user's own ``sessions.db`` must not trip anything.
    ambiguous_name: bool = False
    #: An older copy put in place -- a universal restore's, a migration
    #: bundle's -- keeps what the copy in place holds beyond it
    #: (``backup.newer_kept``, 2026-12): the forget journal brought back as a
    #: backup had it undid every forget made since, and nothing said so.
    newer_kept: bool = False


def newer_kept_stores() -> tuple[str, ...]:
    """The stores an older copy never takes back (:attr:`Store.newer_kept`)."""
    return tuple(name for name, store in STORES.items() if store.newer_kept)


STORES: dict[str, Store] = {
    # ── the agent's own working state ──────────────────────────────────
    "agent_artifacts.db": Store(
        "saved drafts (save_proposal) and scratchpad findings", "bundle"),
    "task_ledgers.db": Store(
        "task ledgers: each chat's goal, plan steps and findings", "bundle"),
    "tool_effects.db": Store(
        "graph tool invocation receipts and interrupted effects", "bundle"),
    "memory_state.db": Store(
        "long-term memory: beliefs, entities and episodes", "bundle"),
    "memory_ops.db": Store(
        "the memory task queue and the memory audit log", "bundle"),
    "memory_forget_journal.db": Store(
        "every forget, keep-out and summary forget, in order: ids and hashes, never text", "bundle",
        newer_kept=True),
    "knowledge_graph.db": Store("the swarm memory property graph", "bundle"),
    "checkpoints.db": Store("conversation state checkpoints", "bundle"),
    # Time Travel audit TT-05 (2026-10-14): not carried, not backed up
    # (NOT_BACKED_UP below). It was a bundle store and two thirds of a
    # universal backup by volume.
    "snapshots.db": Store(
        "time-travel snapshots of the agent's state", "machine",
        reason="a 30-day view of this machine's chats, each step a full plaintext copy of the "
               "agent's state (tool results and secrets included); a copy elsewhere would bring "
               "back chats deleted or forgotten since. The chats and checkpoints travel"),
    "time_travel_audit.db": Store(
        "the Time Travel audit trail: who restored, forked or cleared which chat (ids, no text)",
        "bundle"),
    # ── conversations and sessions ─────────────────────────────────────
    "chat_sessions.db": Store("chat transcripts; its user_version 1 marks that its cards keep their notes as "
                              "references (session_manager.CARD_NOTES_VERSION)", "bundle"),
    "chat_sessions_spool.db": Store(
        "chat saves the primary transcript store refused", "bundle"),
    "sessions.db": Store(
        "chat-platform session routing (chat ids)", "bundle", ambiguous_name=True),
    # ── scheduling, tasks, research ────────────────────────────────────
    "cron.db": Store(
        "scheduled tasks and reminders", "bundle", ambiguous_name=True),
    "swarm_tasks.db": Store("swarm tasks and their results", "bundle"),
    "pipeline_logs.db": Store("swarm pipeline logs", "bundle"),
    "research_sessions.db": Store("deep-research sessions", "bundle"),
    "council.db": Store("councils of models: seats, messages, points and positions (kazma_core.council.store)",
                        "bundle"),
    # ── X ──────────────────────────────────────────────────────────────
    "x_posts.db": Store(
        "the X post ledger: what was posted (duplicate and cap checks)", "bundle"),
    "x_scheduled.db": Store("scheduled X posts", "bundle"),
    "x_replies.db": Store("the X auto-reply queue and later recipient protections", "bundle", newer_kept=True),
    "x_datasets.db": Store("X human annotation collections, recorded outcomes and split provenance", "bundle"),
    "x_audit.db": Store("the X API audit log", "bundle"),
    "x_publications.db": Store("X publication operations, quota reservations, decisions, hold receipts and projection repairs", "bundle"),
    # ── control plane: decisions, secrets, permissions, evidence ───────
    "hitl_gates.db": Store(
        "approval decisions (the gate registry)", "bundle"),
    "run_incidents.db": Store(
        "stuck or failed runs: what the owner was told and what they decided", "bundle"),
    "thread_scopes.db": Store(
        "which space each chat thread belongs to and which account opened it "
        "(kazma_core.spaces.threads); the lines a shared space keeps for chats taken out "
        "of it (kazma_core.spaces.chat_moves)", "bundle"),
    "shared_files.db": Store(
        "who shared each file into a shared space, and the lines it keeps for files taken out "
        "(kazma_core.spaces.shared_files)", "bundle"),
    "activity.db": Store(
        "every change a person made in a space, under their account: the route, the ids in "
        "its path and the answer, never what was sent (kazma_core.spaces.activity)", "bundle"),
    "vault.db": Store("encrypted secrets", "bundle"),
    "settings.db": Store(
        "settings, workspaces and bookmarks", "settings",
        reason="exported as config.yaml plus its workspace table",
        ambiguous_name=True),
    "knowledge.db": Store(
        "the Knowledge Library: libraries, chunks and their keyword index "
        "(in settings.db until 2026-10-14, Knowledge audit KB-E10), and the closures "
        "to new documents of the libraries being deleted", "bundle"),
    "rbac.db": Store("roles and permissions", "bundle"),
    "audit.db": Store("the audit log", "bundle", ambiguous_name=True),
    "security_audit.db": Store(
        "the retired security audit trail", "legacy",
        reason="nothing ever wrote to it; removed 2026-10-02 (the security report reads "
               "the approval registry); a leftover file is not carried"),
    "disclosure.db": Store("security disclosure reports", "bundle"),
    "certifications.db": Store("skill certifications", "bundle"),
    "llm_calls.db": Store(
        "the model-call ledger: tokens, cost and latency", "bundle"),
    "answer_quality.db": Store(
        "bounded answer-quality flags and turn identity (administrator dashboard; no answer text)", "bundle"),
    # ── documents and mail ─────────────────────────────────────────────
    "documents.db": Store(
        "the document catalog", "documents",
        reason="exported with the document store (migration/exporter.py)",
        ambiguous_name=True),
    "documents-jobs-fallback.db": Store(
        "document jobs when Postgres is unavailable", "documents",
        reason="lives under the document store root, exported with it"),
    "sandbox_emails.db": Store(
        "the sandbox mailbox used when no email account is connected", "bundle"),
    # ── caches and per-machine state ───────────────────────────────────
    "semantic_cache.db": Store(
        "the retired semantic LLM response cache", "legacy",
        reason="removed 2026-09-30 (audit AUD-001: it replayed one turn's answer and "
               "tool calls for later requests); a leftover file is not carried"),
    "security_scan.db": Store(
        "the retired dependency scan history", "legacy",
        reason="nothing read it; the scanner keeps no history since 2026-10-02, a "
               "leftover file is not carried"),
    "file_checkpoints.db": Store(
        "IDE undo checkpoints of edited files", "machine",
        reason="undo history names this machine's absolute file paths"),
    "callbacks.db": Store(
        "chat-platform button callback tokens", "machine",
        reason="tokens expire within a day"),
    "chat_inbox.db": Store(
        "chat-app messages kept while Kazma ran read-only with its database away", "machine",
        reason="kept only until the next normal start answers them; the rows name this "
               "machine's chat-app addresses"),
    "chat_outbox.db": Store(
        "chat-app replies not yet taken by their platform (the chat outbox)", "machine",
        reason="a reply is kept at most two hours, then its text is emptied; the rows "
               "name this machine's chat-app addresses"),
    "registry.db": Store(
        "the skills hub registry (user level, outside the data dir)", "machine",
        reason="user-level hub state, not install data", ambiguous_name=True),
    "vector.db": Store(
        "the swarm memory sqlite-vec index", "rebuilt",
        reason="an index over memory; rebuilt from the memory stores",
        ambiguous_name=True),
    # In vector_memory/: Chroma names the file, Kazma starts the client
    # (memory/vector_store_global.py). Left out of backups for the same reason.
    "chroma.sqlite3": Store(
        "the Knowledge Library's meaning vectors (Chroma, in vector_memory/)", "rebuilt",
        reason="re-embedded from the Knowledge Library's chunks by the "
               "knowledge vector repair sweep",
        ambiguous_name=True),
    "workspaces.db": Store(
        "the workspaces table, as named inside a migration bundle", "settings",
        reason="a bundle-internal copy of settings.db's workspaces table"),
    # ── retired ────────────────────────────────────────────────────────
    "memory.db": Store(
        "the retired V1 FTS5 memory", "legacy",
        reason="read once by the V1→V2 backfill; nothing writes it",
        ambiguous_name=True),
    "kazma.db": Store(
        "an early storage file", "legacy", reason="created, never written"),
    "ops.db": Store(
        "an early operations file", "legacy", reason="created, never written",
        ambiguous_name=True),
    "config.db": Store(
        "an early config file (fallback path only)", "legacy",
        reason="only named on a fallback path when kazma_home is unknown",
        ambiguous_name=True),
    "chat_sessions_test.db": Store(
        "the transcript store of test mode", "machine",
        reason="test mode only; a real install never writes it"),
}

#: Databases the universal backup leaves out, and why
#: (``backup.universal.selectable_databases``). Their disposition above says
#: they do not travel either.
NOT_BACKED_UP: dict[str, str] = {
    "snapshots.db": (
        "Time Travel steps are a 30-day view of the chats; a backup would bring back the "
        "steps of a chat deleted or forgotten since (TT-05), and they were two thirds of a "
        "backup by volume"
    ),
}

#: Stores whose file names are built at runtime, by glob pattern (relative to
#: the data dir). Matched by :func:`store_name_for` like a declared name.
STORE_FAMILIES: dict[str, Store] = {
    "checkpoints_*.db": Store(
        "per-tenant conversation checkpoints (gateway)", "bundle"),
    "code-index/*.db": Store(
        "codebase search indexes, one per workspace", "rebuilt",
        reason="re-indexed from the workspace"),
    "chat_sessions_test_*.db": Store(
        "per-process transcript stores of test mode", "machine",
        reason="test mode only"),
}

#: How long each store keeps what it holds (2026-11, FA-141): the rule that
#: removes rows and where it runs, or "kept:" and why nothing does. Four
#: append-only stores (approval gates, tool receipts, task ledgers, the
#: model-call ledger) and the swarm's pipeline log grew forever with no
#: declaration to notice it. ``tests/test_store_retention_declared.py``
#: requires an entry for every store and family; a sweep named here is one
#: of ``memory.worker_bootstrap._MAINTENANCE_SWEEPS`` (every 15 minutes).
RETENTION: dict[str, str] = {
    "agent_artifacts.db": "the artifact GC sweep: a per-chat cap and an age-out of spent draft sets",
    "task_ledgers.db": "the task ledger retention sweep: done and superseded ledgers after 90 days; "
                       "an active one is kept",
    "tool_effects.db": "the tool receipt retention sweep: receipts and the card answers about them after "
                       "90 days; an unknown outcome no card answered is kept with no words (tool, times, "
                       "space, thread), so the same tool still asks",
    "memory_state.db": "kept: the owner's memory; archival, Forget and the summaries manage it (AGENTS 15)",
    "memory_ops.db": "the task queue purge (completed tasks after 7 days); dead letters until the "
                     "operator clears them; the audit log is kept (the trail of every change)",
    "memory_forget_journal.db": "kept: replayed over a restored older memory database, so it outlives "
                                "every backup",
    "knowledge_graph.db": "kept: written by nothing since the V1 to V2 move; read once by the backfill",
    "checkpoints.db": "the checkpoint retention sweep: 200 newest per chat, 10 once a chat is idle past "
                      "checkpoints.retention_days",
    "snapshots.db": "Time Travel's budgets on every capture: per step, turn, chat and in total",
    "time_travel_audit.db": "RETENTION_DAYS and MAX_ROWS, applied as rows are written",
    "chat_sessions.db": "kept: the owner's chats, until the owner deletes one",
    "chat_sessions_spool.db": "an entry leaves with its session's next accepted save",
    "sessions.db": "chat-platform routing; a session expires five minutes after its last message",
    "cron.db": "finished jobs purged by their finish time (the job retention), hourly",
    "swarm_tasks.db": "the swarm task retention sweep: swarm.task_retention_days (30; 0 keeps all)",
    "pipeline_logs.db": "the pipeline log retention sweep, with the swarm task retention's days",
    "research_sessions.db": "bounded: 256 runs and 128 MiB of research, 1024 rows and 32 MiB of chat "
                            "web searches",
    "council.db": "kept: a council and every row of it until its person deletes it or its space is erased",
    "x_posts.db": "kept: the duplicate and daily-cap checks read every post published",
    "x_scheduled.db": "kept: every scheduled post and its outcome (the daily and monthly caps count them)",
    "x_replies.db": "closed reply content, history and notices by opt-in Space period on the X cycle. Keep deduplication, unresolved outcomes and suppression keys",
    "x_datasets.db": "operator collections. Linked cases follow reply expiry on the hourly X cycle. Keep tuning exclusions",
    "x_audit.db": "kept: the X API audit log (purge_x_audit removes by age on request)",
    "x_publications.db": "ended operations after 90 days, media receipts at expiry (at most one day), hold receipts by purge_x_audit",
    "hitl_gates.db": "the gate retention sweep: decided gates after 90 days; a live one is kept",
    "run_incidents.db": "the run incident retention sweep",
    "thread_scopes.db": "kept while its chat is: one small row of ids per chat thread (no title, "
                        "no text). The chat delete removes it once nothing of the chat is left. "
                        "A shared space's lines for chats taken out of it: its newest 500 "
                        "(Spaces S2-12)",
    "shared_files.db": "a shared file's maker while the file is there: taken out, or erased with its space, and "
                       "once the file is gone by the maintenance sweep (file moves, after an hour); a space's "
                       "lines for files taken out of it: its newest 500 (Spaces S2-12)",
    "activity.db": "90 days and at most 20,000 rows a space, pruned as rows are written "
                   "(kazma_core.spaces.activity._prune); a space's rows go with its erase",
    "chat_outbox.db": "the chat outbox retention sweep: settled rows (their text already emptied) "
                      "after 7 days",
    "chat_inbox.db": "the next normal start: a message handed on keeps no text, and rows a week "
                     "old are removed (read_only_mode.drain_inbox)",
    "vault.db": "kept: the install's secrets, until removed",
    "settings.db": "kept: the settings",
    "knowledge.db": "kept: the libraries, until the owner deletes one (a 1 GiB quota); a delete's "
                    "closure to new documents goes with the library's rows, or when the delete stops, "
                    "or once its process is provably gone (at open and at the next publication)",
    "rbac.db": "kept: roles and permissions",
    "audit.db": "kept: the audit log",
    "security_audit.db": "kept: retired, written by nothing",
    "disclosure.db": "kept: the security disclosure reports",
    "certifications.db": "kept: each certification carries its own validity",
    "llm_calls.db": "the model-call retention sweep: rows after 365 days (a chat's /cost reads a year)",
    "answer_quality.db": "30 days and 10,000 turns, applied as rows are written",
    "documents.db": "the document GC: tombstones, rejected and dead-letter rows by their retention days",
    "documents-jobs-fallback.db": "the document GC, with the document store",
    "sandbox_emails.db": "kept: the test mailbox",
    "semantic_cache.db": "kept: retired, written by nothing",
    "security_scan.db": "kept: retired, written by nothing",
    "file_checkpoints.db": "the 20 newest IDE checkpoints are kept, older ones removed as one is added",
    "callbacks.db": "button tokens expire after 24 hours, removed as one is added",
    "registry.db": "kept: the hub's user-level registry",
    "vector.db": "rebuilt from the memory stores",
    "chroma.sqlite3": "rebuilt from the Knowledge Library's chunks",
    "workspaces.db": "a bundle-internal copy of settings.db's table",
    "memory.db": "kept: retired, written by nothing",
    "kazma.db": "kept: retired, written by nothing",
    "ops.db": "kept: retired, written by nothing",
    "config.db": "kept: retired, written by nothing",
    "chat_sessions_test.db": "test mode only",
    "checkpoints_*.db": "the checkpoint retention sweep, as checkpoints.db",
    "code-index/*.db": "rebuilt from the workspace",
    "chat_sessions_test_*.db": "test mode only",
}


#: Product modules that build a database FILENAME at runtime (an f-string),
#: and the declared family or purpose each one produces. The literal-name
#: gate cannot read an f-string, so every such site is named here instead.
DYNAMIC_NAME_SITES: dict[str, str] = {
    "kazma-gateway/kazma_gateway/stores/checkpoint.py": "checkpoints_*.db",
    "kazma-core/kazma_core/code_index/store.py": "code-index/*.db",
    "kazma-ui/kazma_ui/session_manager.py": "chat_sessions_test_*.db",
    "kazma-core/kazma_core/paths.py": "chat_sessions_spool.db",
    "kazma-core/kazma_core/memory/backup.py": "backup copies (backups dir)",
    "kazma-core/kazma_core/migration/vault_pairing.py": "vault backup before a key reset",
    "kazma-core/kazma_core/spaces/preconditions.py": "vault backup before the Spaces move",
}

@dataclass(frozen=True)
class DataDirEntry:
    """Something Kazma keeps directly in the data dir that is not a database."""

    holds: str
    migration: str
    #: Why, whenever migration is not "bundle".
    reason: str = ""
    #: Carried even by a lean bundle (``kazma migrate export --no-assets``):
    #: small state Kazma reads at boot, not a folder of files.
    state: bool = False
    #: Copied by the universal backup. False for a file the running server
    #: holds locked: the copy fails (a WARNING every backup) and restores
    #: nothing a server could use; and for one an older copy would make
    #: wrong (``outage_pages.json``: restored, it owes notes for pages long
    #: since followed by their recovery).
    backed_up: bool = True
    #: Configuration the server reads (``is_kazma_config_file``): no write
    #: door the model has may change it; reads stay open.
    config: bool = False


#: Every entry product code puts directly in the data dir that is not a
#: database (those are ``STORES``), by name or glob pattern, and how it
#: crosses machines. Anything in the data dir that is neither declared here
#: nor a database is the operator's own -- or the agent's, written there
#: through its file tools (the live install's workspace IS its install
#: folder) -- and a bundle carries it with the files.
#:
#: Until 2026-10-01 a bundle carried five hand-listed folders: the swarm's
#: worker registry and templates, the default workspace and everything the
#: owner kept in the data dir stayed behind. ``tests/test_store_registry.py``
#: fails on an entry product code names that is not declared here.
DATA_DIR_ENTRIES: dict[str, DataDirEntry] = {
    ".runtime-state-id": DataDirEntry("the state volume's identity paired with its HA Postgres database", "bundle", state=True),
    ".runtime-writer.lock": DataDirEntry("the server process's local writer fence", "machine", reason="OS ownership is reacquired after restore; the inode is never copied", backed_up=False),
    "swarm_registry.json": DataDirEntry(
        "the swarm's registered workers", "bundle", state=True, config=True),
    "swarm_templates.json": DataDirEntry(
        "the operator's own worker templates", "bundle", state=True, config=True),
    "attachments": DataDirEntry(
        "files sent in chats and files shared into a web chat", "bundle"),
    "documents": DataDirEntry("documents the agent generated or processed", "bundle"),
    "exports": DataDirEntry("exports the operator asked for", "bundle"),
    "problem_reports": DataDirEntry(
        "problem reports that could not be sent (kazma_core.support.problem_report)", "machine",
        reason="a report describes this machine's install at the moment it was made"),
    "history_import": DataDirEntry(
        "an export kept while it is imported into memory (kazma_ui.history_import_api)", "machine",
        reason="deleted when its import ends, and any left over after an hour"),
    "kazma-watch": DataDirEntry(
        "your own Kazma Watch's code and configuration (kazma observer setup; no secret)", "machine",
        reason="made again by the next kazma observer setup from this build's code"),
    "images": DataDirEntry("generated images and browser screenshots", "bundle"),
    # One small square per account (spaces.photos, UI note 7). Kept while the
    # account lives; it goes with the account (people.delete_person) and its
    # personal space's erase, and into that space's export.
    "photos": DataDirEntry(
        "each person's profile photo, re-encoded to a small square (spaces.photos); kept while "
        "the account lives, removed with it", "bundle"),
    "workspace": DataDirEntry("the default workspace: the files the agent works on", "bundle"),
    # One folder per space other than the owner's (Spaces S1-19,
    # kazma_core.spaces.files): its working folder, uploads, images,
    # generated documents and exports. The owner's space keeps the folders above.
    "spaces": DataDirEntry(
        "each space's own files, one folder per space; .moving, a file between two spaces", "bundle"),
    "document-store": DataDirEntry(
        "the document platform's content-addressed files", "documents",
        reason="carried with the document store export, beside documents.db"),
    # Beside the document store's root, never in it (documents.backup_pg,
    # recheck 9 R9-1): one restore of the root at a time, and what it made.
    ".document-store.restore-lock": DataDirEntry(
        "the OS lock a document restore holds on the document store's folder while it runs", "machine",
        reason="an OS lock belongs to the process holding it; a copy of the file holds nothing",
        backed_up=False),
    ".document-store.restore-journal.json": DataDirEntry(
        "what a document restore that did not finish made, in the document store and its database, "
        "for the next restore to take out", "machine",
        reason="it names this machine's restore target; anywhere else it undoes nothing (the database "
               "it names is not there)", backed_up=False),
    "vector_memory": DataDirEntry(
        "the Knowledge Library's vectors", "rebuilt",
        reason="the knowledge vector repair sweep re-embeds every chunk"),
    "knowledge_provenance": DataDirEntry(
        "each Knowledge Library page's fetched text, by library: removed with its library",
        "bundle"),
    "canary": DataDirEntry(
        "the daily crawl check's private Knowledge store (web_acquire/canary.py)", "rebuilt",
        reason="emptied and filled again by every day's check; it holds one public page"),
    "code-index": DataDirEntry(
        "codebase search indexes", "rebuilt", reason="re-indexed from the workspace"),
    "models": DataDirEntry(
        "the neural OCR engine's models (documents.ocr.engine)", "rebuilt",
        reason="re-installed from their pinned sources with python scripts/ocr_models.py install; "
               "230 MB of downloads, not state"),
    "vuln_cache.json": DataDirEntry(
        "the retired cache of vulnerability lookups", "legacy",
        reason="answers were kept forever and hid new advisories; the scanner asks OSV "
               "each time since 2026-10-02"),
    "backups": DataDirEntry(
        "this machine's backups", "machine",
        reason="the target keeps its own; the source's history stays in its restic repository"),
    "settings_snapshot.yaml": DataDirEntry(
        "the settings' local copy for a start without the database (secrets as vault pointers)",
        "machine", reason="rewritten every 15 minutes from the settings themselves; a bundle "
                          "carries the settings", config=True),
    "setup_record.json": DataDirEntry(
        "what kazma setup postgres installed: the database service and its WAL archive", "machine",
        reason="names this machine's service, ports and folders", config=True),
    "tool_integrity.json": DataDirEntry(
        "whether this machine's tools run at Low integrity, and every label and grant "
        "kazma setup integrity made, with what each path held before (its exact undo)",
        "machine",
        reason="true of this machine's own files and folders only: a label or a grant "
               "means nothing on another machine",
        backed_up=False),
    "install_id": DataDirEntry(
        "this install's identity", "machine",
        reason="two installs must never share one: shared-store peers and the "
               "memory mirror tell installs apart by it"),
    "restored_from_backup.json": DataDirEntry(
        "a restore's note to the restored install's next start: pause X until its account is tested "
        "again, and void an owner override accepted before the restore (backup.restore_marker)", "machine",
        reason="each universal backup writes a fresh one into its own assets and kazma restore postgres "
               "into this data folder; the next start removes it, and a copy of a waiting one would "
               "pause a later install for a restore that never happened there",
        backed_up=False, config=True),
    "outage_pages.json": DataDirEntry(
        "outage pages this process still owes a recovery note "
        "(observability/outage_pages.py)", "machine",
        reason="it names this install's own pages; on another machine, or restored from an "
               "older copy, it would announce a recovery of an outage nobody was told of",
        backed_up=False),
    "pg_tables_seen.json": DataDirEntry(
        "Kazma's tables this install has found in its Postgres", "machine",
        reason="it describes this install's own Postgres: the boot check tells a "
               "dropped table from one a newer build adds by it"),
    "space_doors.json": DataDirEntry(
        "which door each checkout of Kazma's own Postgres went through, by caller "
        "(db/space_doors.py, Spaces S4-01 report mode)", "machine",
        reason="it counts what this install's code did against its own database; "
               "another install starts its own count"),
    "second_lock.json": DataDirEntry(
        "whether Spaces' second lock is armed, as the server's last start and its changes since left it "
        "(db/second_lock.py, S4-01 step 6): what kazma spaces migrate --check reads", "machine",
        reason="it says what this install's running server did; restored, or on another machine, it would "
               "say a lock is armed that no start there armed, and the next start writes it again",
        backed_up=False),
    "kazma.log": DataDirEntry(
        "a log file", "machine", reason="logs stay with the machine that wrote them"),
    "restart.log": DataDirEntry(
        "the log of a restart started from Settings", "machine",
        reason="logs stay with the machine that wrote them"),
    "update-state.json": DataDirEntry(
        "the state of an update in progress", "machine",
        reason="it describes this machine's checkout, part way through an update"),
    # Not backed up (audit 2026-11-10): a staging folder an import or export
    # left behind held the bundle's meta.env -- the vault key in clear --
    # beside a vault.db, and the universal backup copied both into the plain
    # offsite copy. The universal backup matched only exact names here, so the
    # pattern kept nothing out (``kept_out_of_backups`` reads patterns).
    ".migrate-*": DataDirEntry(
        "the migration's own working folders", "machine",
        reason="this machine's staging and pre-import backups", backed_up=False),
    "*.tmp": DataDirEntry(
        "a file being written", "machine", reason="a half-written file is never read"),
    "agent_evolution.json": DataDirEntry(
        "the Soul, before it moved into the settings", "legacy",
        reason="read once into the settings, which the bundle carries"),
    "pending_evolution.json": DataDirEntry(
        "Soul changes waiting for review, before they moved into the settings", "legacy",
        reason="read once into the settings, which the bundle carries"),
    "*.migrated": DataDirEntry(
        "a legacy file already moved into a store", "legacy",
        reason="its content is in a store the bundle carries"),
    # The copies Kazma's own repairs take of the memory database before they
    # change it (FA-254). Each holds memory as it was then, forgotten turns
    # included: carried, a migration brought back what the owner had
    # forgotten since (live 2026-11: all three travelled, and an import
    # restored them). ``REPAIR_COPY_SUFFIXES`` is the list the gate reads.
    "*.pre_entity_key": DataDirEntry(
        "the memory database as it was before the entity-key migration", "machine",
        reason="a repair's undo copy: it holds memories forgotten since"),
    "*.pre_relabel": DataDirEntry(
        "the memory database as it was before the provenance relabel", "machine",
        reason="a repair's undo copy: it holds memories forgotten since"),
    "*.pre_reopen": DataDirEntry(
        "the memory database as it was before list entries were reopened", "machine",
        reason="a repair's undo copy: it holds memories forgotten since"),
    "*.pre_reembed": DataDirEntry(
        "the memory database as it was before an embedding rebuild", "machine",
        reason="a rebuild's undo copy: it holds memories forgotten since"),
}

#: The suffixes Kazma's repairs give the copy they take before changing a
#: database (``<db>.pre_<name>``). Every one is declared above;
#: ``tests/test_repair_copies_stay_home.py`` reads each suffix product code
#: and the repair scripts write and fails on one missing here.
REPAIR_COPY_SUFFIXES: tuple[str, ...] = (".pre_entity_key", ".pre_relabel", ".pre_reopen", ".pre_reembed")

#: Archives of Kazma's stores (2026-12): each holds a copy of every store,
#: the vault and the key that opens it. A pattern with a folder is relative
#: to the data dir (and refused there with the rest of it, by
#: :func:`is_kazma_store`); a bare name pattern is refused wherever the file
#: is (``kazma migrate export`` writes to the operator's home, or to any
#: ``--out``). An archive is also judged by what it holds: every door that
#: extracts one refuses it when a member carries Kazma's name
#: (:func:`kazma_member`; ``safety/shell_paths``). Until 2026-12 a
#: download archive of the universal backup was any file: one approved
#: ``unzip`` card that named only the ``.zip``, and ``file_read`` printed
#: the extracted ``.env``.
STORE_ARCHIVES: dict[str, str] = {
    "backups/universal/*": "the universal backup: every store, the vault and its key (backup.universal)",
    "kazma-bundle-*.zip": "a kazma migrate bundle: every store, the vault and its key (kazma_cli.migrate)",
    ".kazma-bundle-*.zip.partial": "a kazma migrate bundle being written (migration.exporter): the same",
    "kazma-backup-*.zip": "a scripts/backup_kazma.py archive: the data dir with the vault, the key with --include-env",
    ".kazma-backup-*.zip.partial": "a scripts/backup_kazma.py archive being written: the same",
}

# ── how each store keeps a space apart ───────────────────────────────────
#
# Spaces (docs/plans/SPACES_PLAN.md 4.2, item S1-03): several people on one
# install, each in a space of their own. Every store answered "whose row is
# this" in its own way, or not at all. Here each store, family and data-folder
# entry says how it keeps a space apart, and a ``row`` store names the columns
# that hold a person's words. A declaration only: no store reads it yet.
# ``tests/test_store_space_rules.py`` fails on an entry without a rule, and
# checks the named tables and columns against each store's own schema.

#: How a store keeps a space apart.
#:
#: ``row``      a space id on every row (the ``tenant_id`` column)
#: ``folder``   files under the space's folder, ``<data dir>/spaces/<id>/``
#: ``install``  belongs to the install and holds no space content; says why
#: ``derived``  rebuilt from space data, and split the same way
#: ``host``     tied to the machine's files; a host space only
SPACE_RULE_KINDS = ("row", "folder", "install", "derived", "host")

#: What a store does today, before spaces.
#:
#: ``apart``    rows carry a tenant and reads filter by it
#: ``carries``  the tenant is on the row, but not every read asks for it
#: ``whole``    one copy for the install
#: ``refuses``  the part is off once a second login exists
SPACE_TODAY_STATES = ("apart", "carries", "whole", "refuses")


@dataclass(frozen=True)
class SpaceRule:
    """How one store, family or data-folder entry keeps a space apart."""

    kind: str
    #: Required for ``install`` and ``host``; for a ``row`` store with no
    #: content columns it says why there are none.
    why: str = ""
    #: ``row`` stores: table -> the columns that hold a person's words or
    #: files (text they wrote or Kazma wrote for them, titles, prompts,
    #: arguments). Ids, times and states are index columns and are not named.
    content: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: One of :data:`SPACE_TODAY_STATES`.
    today: str = ""


_RETIRED = "retired; holds nothing new"

_CHAT_CONTENT: dict[str, tuple[str, ...]] = {"sessions": ("messages", "title")}

#: LangGraph's saver makes these tables, not Kazma.
_CHECKPOINT_CONTENT: dict[str, tuple[str, ...]] = {
    "checkpoints": ("checkpoint", "metadata"),
    "writes": ("value",),
}

#: memory_state.db. The vectors (``embedding`` columns) are made from these
#: columns and follow their row.
_MEMORY_STATE_CONTENT: dict[str, tuple[str, ...]] = {
    "entities": ("name", "aliases_json", "metadata_json"),
    "entity_merges": ("metadata_json",),
    "entity_merges_archive": ("metadata_json",),
    "beliefs": ("subject", "predicate", "object", "metadata_json"),
    "beliefs_archive": ("original_belief_json",),
    "episodes": ("user_text", "assistant_text", "summary_text", "metadata_json"),
    "memory_profile": ("about",),
    "memory_member_profile": ("about",),
    "memory_changes": ("subject", "predicate", "old_value", "new_value"),
    # The tidy-up's proposals: the things they name and the model's reason.
    "memory_tidy_proposals": ("entity_id", "target", "reason"),
    "memory_summaries": ("title", "summary_text", "metadata_json"),
    "graph_associations": ("group_root", "member", "label", "metadata_json"),
    "procedural_dags": (
        "name", "description", "preconditions_json", "dag_steps_json", "postconditions_json",
        "metadata_json",
    ),
    "episodes_fts": ("user_text", "assistant_text", "summary_text"),
    "beliefs_fts": ("subject", "predicate", "object"),
    "entities_fts": ("name", "aliases_json"),
}

_MEMORY_COPY = SpaceRule(
    "row",
    why="a repair's copy of the memory database: its rows carry the space id as memory_state.db's do",
    content=_MEMORY_STATE_CONTENT,
    today="apart",
)


def _retired() -> SpaceRule:
    return SpaceRule("install", why=_RETIRED, today="whole")


def _install(why: str, today: str = "whole") -> SpaceRule:
    return SpaceRule("install", why=why, today=today)


#: The space rule of every key of :data:`STORES`, :data:`STORE_FAMILIES` and
#: :data:`DATA_DIR_ENTRIES`.
SPACE_RULES: dict[str, SpaceRule] = {
    # ── the agent's own working state ──────────────────────────────────
    "agent_artifacts.db": SpaceRule(
        "row", content={"agent_artifacts": ("value",)}, today="apart"),
    "task_ledgers.db": SpaceRule(
        "row",
        why="a plan is its chat's: it is read and made through its thread, whose record "
            "(thread_scopes.db) is its space",
        content={"task_ledgers": ("goal", "next_action", "steps", "findings", "open_questions", "steer_inbox")},
        today="apart"),
    "tool_effects.db": SpaceRule(
        "row",
        why="a receipt is found by its identity, which is made from the space, the thread, "
            "the turn and the call; the check that an outside action might repeat an earlier "
            "one and the inspection read a thread's receipts in its own space (the space "
            "column); a receipt names whose call it was by account id (person), never words; a "
            "repeat card's answers (tool_effect_answers) name receipts by id, hold no "
            "words and carry their receipts' space (its space column); a forgotten turn's and "
            "chat's and a deleted chat's results go, an unknown outcome kept with no words",
        content={"tool_effects": ("result_json",)}, today="carries"),
    "memory_state.db": SpaceRule("row", content=_MEMORY_STATE_CONTENT, today="apart"),
    "memory_ops.db": SpaceRule(
        "row",
        why="a queued task names its tenant inside its payload; the audit log and the "
            "commitments carry it as a column",
        content={
            "memory_task_queue": ("payload_json", "error_log"),
            "memory_audit_log": ("reason", "state_before_json", "state_after_json"),
            "commitments": ("goal_text", "slots_json", "evidence_json", "conflicts_json", "result_json"),
            "commitment_events": ("payload_json",),
        },
        today="carries"),
    "memory_forget_journal.db": SpaceRule(
        "row", why="ids and hashes of what was forgotten, never text", today="apart"),
    "knowledge_graph.db": _install(
        "written by nothing since the V1 to V2 move; what it holds is from before spaces and "
        "was read once into the owner's memory"),
    "checkpoints.db": SpaceRule(
        "row",
        why="kept by thread, with no space column: the thread's record (thread_scopes.db) is "
            "its space, and the checkpoint manager asks it on every read and write once "
            "Spaces is enforced",
        content=_CHECKPOINT_CONTENT, today="apart"),
    "snapshots.db": SpaceRule(
        "row",
        why="kept by thread, with no space column: a step is reached only through a thread "
            "the asker's space holds (the routes' ownership check, the restore and fork guard)",
        content={"snapshots": ("state_json",)}, today="apart"),
    "time_travel_audit.db": SpaceRule(
        "row", why="ids, counts and outcomes of restores, forks and clears; no chat text",
        today="whole"),
    # ── conversations and sessions ─────────────────────────────────────
    "chat_sessions.db": SpaceRule("row", content=_CHAT_CONTENT, today="apart"),
    "chat_sessions_spool.db": SpaceRule("row", content={"spool": ("payload",)}, today="apart"),
    "sessions.db": SpaceRule("row", content={"sessions": ("context",)}, today="carries"),
    # ── scheduling, tasks, research ────────────────────────────────────
    "cron.db": SpaceRule(
        "row",
        content={
            "cron_jobs": ("prompt", "last_result", "pending_edit", "outside_text"),
            "cron_deliveries": ("body",),
            "cron_events": ("detail",),
            "cron_alerts": ("title", "detail"),
        },
        today="apart"),
    "swarm_tasks.db": SpaceRule(
        "row",
        why="the tenant is inside a task's metadata, not a column; once Spaces is enforced every read "
            "filters by it (S1-15)",
        content={"swarm_tasks": ("prompt", "result", "context", "metadata")},
        today="apart"),
    "pipeline_logs.db": SpaceRule(
        "row",
        why="no tenant column; nothing reads it but its retention sweep (its query helpers have no "
            "caller), so it shows no space anything",
        content={"pipeline_logs": ("message", "metadata", "raw_output")}, today="whole"),
    "research_sessions.db": SpaceRule(
        "row",
        content={"research_sessions": (
            "topic", "message", "log_json", "report_path", "summary", "error", "meta_json")},
        today="apart"),
    "council.db": SpaceRule(
        "row",
        content={"councils": ("title", "subject", "sealed_view", "settings_json"),
                 "council_messages": ("text", "gist", "thinking", "error", "parts_json"),
                 "council_points": ("name", "statement"),
                 "council_positions": ("why", "changed_because")},
        today="apart"),
    # ── X ──────────────────────────────────────────────────────────────
    "x_posts.db": SpaceRule("row", content={"x_posts": ("text_preview",)}, today="apart"),
    "x_scheduled.db": SpaceRule("row", content={"x_scheduled_posts": ("text",)}, today="apart"),
    "x_replies.db": SpaceRule(
        "row",
        content={
            "x_replies": ("parent_text", "summon_text", "draft_text", "reason", "decision_json", "recipient_json"),
            "x_reply_history": ("record_json",),
            "x_reply_opt_outs": ("recipient",),
            "x_reply_opt_out_events": ("recipient", "mention_id", "actor"),
            "x_notification_outbox": ("message",),
        },
        today="apart"),
    "x_datasets.db": SpaceRule(
        "row", why="the space id column is named tenant in these tables",
        content={"x_datasets": ("document",)}, today="apart"),
    "x_audit.db": SpaceRule(
        "row", content={"x_audit_log": ("request_body", "response_body")}, today="apart"),
    "x_publications.db": SpaceRule(
        "row",
        content={
            "x_operations": ("text", "reason", "metadata"),
            "x_operation_events": ("detail",),
            "x_hold_receipts": ("operation_id", "policy_code", "stage"),
            "x_media_receipts": ("digest", "alt_digest", "media_id"),
            "x_decisions": ("record",),
            "x_composers": ("content",),
            "x_composer_history": ("content",),
            "x_threads": ("manifest",),
            "x_notification_outbox": ("message",),
        },
        today="apart"),
    # ── control plane: decisions, secrets, permissions, evidence ───────
    "hitl_gates.db": SpaceRule(
        "row", content={"hitl_gates": ("args_json", "message", "payload_json")}, today="carries"),
    "thread_scopes.db": SpaceRule(
        "row",
        # A thread's record is ids only; the line a shared space keeps for a
        # chat taken out of it holds the title the chat had (S2-12).
        content={"chat_taken_out": ("title",)},
        today="apart"),
    "shared_files.db": SpaceRule(
        "row",
        # A file's path in the space's folder is its name: a person's words.
        content={"shared_files": ("path",), "files_taken_out": ("path",)},
        today="apart"),
    "activity.db": SpaceRule(
        "row",
        why="ids only: a route, the ids in its path, its answer, the space and the account; "
            "never what was sent",
        today="apart"),
    "run_incidents.db": SpaceRule(
        "row",
        content={"run_incidents": (
            "title", "detail", "notify_detail", "outcome_message", "diagnosis")},
        today="refuses"),
    "vault.db": SpaceRule(
        "row",
        why="a space's secrets carry its id (or name it: space:<id>:...) and are read only in "
            "that space once Spaces is enforced; the install's secrets (provider keys, the chat "
            "apps' tokens, every setting that is not a space's connected account) stay the "
            "install's (security.vault.secret_scope). Once enforced a space's rows are sealed "
            "with its own key (S1-26): space_keys holds each key wrapped by the vault key, "
            "no content",
        content={"secrets": ("encrypted_value", "metadata")},
        today="carries"),
    "settings.db": SpaceRule(
        "row",
        why="every key is classed install, space or account; install keys (providers, models, "
            "the guard) stay the install's, and a workspace row belongs to its space "
            "(space_id, S1-34): the owner's name the machine's folders",
        content={"settings": ("value",), "bookmarks": ("name", "target")},
        today="whole"),
    "knowledge.db": SpaceRule(
        "row",
        why="a chunk belongs to its library, and the library carries the space id; a delete's "
            "closure to new documents is ids, a time and the process holding it",
        content={
            "knowledge_libraries": ("name", "description", "seed_url"),
            "knowledge_chunks": (
                "source_url", "document_title", "section_header", "content", "metadata_json"),
            "knowledge_chunks_fts": ("content", "folded", "source_url"),
            "knowledge_pages_gone": ("source_url",),
        },
        today="apart"),
    "rbac.db": _install("who may do what in the install: names of users, divisions and roles"),
    "audit.db": _install(
        "the install's access record: who asked for which resource and what was decided; "
        "names, not their content"),
    "security_audit.db": _retired(),
    "disclosure.db": _install("security reports about Kazma itself, for the admin"),
    "certifications.db": _install("skill certifications; skills are the install's"),
    "llm_calls.db": SpaceRule(
        "row", why="tokens, cost, ids and model names; no words", today="whole"),
    "answer_quality.db": SpaceRule(
        "row", why="flags and turn ids; no answer text", today="whole"),
    # ── documents and mail ─────────────────────────────────────────────
    "documents.db": SpaceRule(
        "row",
        content={
            "documents": ("title", "metadata_json"),
            "document_versions": ("original_filename", "metadata_json"),
            "document_artifacts": ("metadata_json",),
            "document_tombstones": ("reason",),
            "document_chunks": ("source_url", "provenance_json", "metadata_json"),
            "document_audit_events": ("detail_json",),
            "document_jobs": ("error_message",),
            "document_job_events": ("error_message",),
        },
        today="apart"),
    "documents-jobs-fallback.db": SpaceRule(
        "row",
        content={
            "document_jobs": ("error_message",),
            "document_job_events": ("error_message",),
        },
        today="apart"),
    "sandbox_emails.db": SpaceRule(
        "row",
        content={"messages": (
            "subject", "from_addr", "to_addrs", "cc_addrs", "body", "snippet", "labels")},
        today="apart"),
    # ── caches and per-machine state ───────────────────────────────────
    "semantic_cache.db": _retired(),
    "security_scan.db": _retired(),
    "file_checkpoints.db": SpaceRule(
        "host", why="undo copies of the host's files, by absolute path", today="whole"),
    "callbacks.db": SpaceRule(
        "row",
        why="button tokens and the ids they stand for, no words; a button belongs to its chat, "
            "so to that chat's space",
        today="whole"),
    "chat_inbox.db": SpaceRule("row", content={"inbox": ("text", "context")}, today="whole"),
    "chat_outbox.db": SpaceRule("row", content={"outbox": ("payload",)}, today="whole"),
    "registry.db": _install("the skills hub's user-level state, outside the data dir; skills are the install's"),
    "vector.db": SpaceRule(
        "derived", why="an index over memory, split as memory is", today="whole"),
    "chroma.sqlite3": SpaceRule(
        "derived", why="one collection per Knowledge library, split as the libraries are",
        today="refuses"),
    "workspaces.db": SpaceRule(
        "host", why="a bundle's copy of the workspaces table: the host's folders", today="whole"),
    # ── retired ────────────────────────────────────────────────────────
    "memory.db": _retired(),
    "kazma.db": _retired(),
    "ops.db": _retired(),
    "config.db": _retired(),
    "chat_sessions_test.db": SpaceRule(
        "row", why="test mode's transcript store, with chat_sessions.db's table",
        content=_CHAT_CONTENT, today="apart"),
    # ── families ───────────────────────────────────────────────────────
    "checkpoints_*.db": SpaceRule(
        "row", why="a file per tenant today", content=_CHECKPOINT_CONTENT, today="apart"),
    "code-index/*.db": SpaceRule(
        "host", why="an index of a host workspace's files", today="whole"),
    "chat_sessions_test_*.db": SpaceRule(
        "row", why="test mode's transcript stores, with chat_sessions.db's table",
        content=_CHAT_CONTENT, today="apart"),
    # ── the data folder ────────────────────────────────────────────────
    ".runtime-state-id": _install("the state volume's identity"),
    ".runtime-writer.lock": _install("the server process's writer fence"),
    "swarm_registry.json": _install("the install's swarm workers, set by the admin", today="refuses"),
    "swarm_templates.json": _install("worker templates stay the install's", today="refuses"),
    # The owner's space keeps these folders; every other space keeps its own
    # under spaces/<id>/ once Spaces is enforced (spaces.files, S1-19).
    "attachments": SpaceRule("folder", today="apart"),
    "documents": SpaceRule("folder", today="apart"),
    "exports": SpaceRule("folder", today="apart"),
    "spaces": SpaceRule("folder", today="apart"),
    "problem_reports": _install("a report describes the install, for the admin"),
    "history_import": SpaceRule("folder", today="refuses"),
    "kazma-watch": _install("the install's own Kazma Watch code and configuration"),
    "images": SpaceRule("folder", today="apart"),
    "photos": _install(
        "a person's photo is their account's, not a space's: shown only to them, the admin and "
        "the people who share a space with them (photos.may_see); erased with the account and "
        "exported with its personal space", today="apart"),
    "workspace": SpaceRule("folder", today="apart"),
    # Each space's document files under its own folder once Spaces is
    # enforced: the root for the owner's space, spaces/<id> for the others
    # (documents.storage, S1-12). Before, every tenant's files are in the
    # root, one tree, as before Spaces.
    "document-store": SpaceRule("folder", today="whole"),
    ".document-store.restore-lock": _install("the document restore's lock: an empty file"),
    ".document-store.restore-journal.json": _install(
        "what an unfinished document restore made: table names, file paths and the run's id"),
    "vector_memory": SpaceRule(
        "derived", why="the Knowledge Library's vectors, split as the libraries are",
        today="apart"),
    "knowledge_provenance": SpaceRule(
        "derived", why=("a library's fetched pages, in a folder named by the library's id, "
                        "which keeps the id's space mark (knowledge.library_name_part)"),
        today="apart"),
    "canary": _install("the daily crawl check's private store: one public page"),
    "code-index": SpaceRule(
        "host", why="indexes of the host's workspaces", today="whole"),
    "models": _install("downloaded OCR models: programs, not anyone's data"),
    "vuln_cache.json": _retired(),
    "backups": _install("a backup is of the whole install, and holds every space"),
    "settings_snapshot.yaml": _install("the install's settings, for a start without the database"),
    "setup_record.json": _install("what setup installed on this machine"),
    "install_id": _install("the install's identity"),
    "tool_integrity.json": _install("the machine's record of its tool integrity labels"),
    "outage_pages.json": _install("the install's own outage pages"),
    "restored_from_backup.json": _install("a restore's note to the install's next start: when and what "
                                          "was restored, no space's content"),
    "pg_tables_seen.json": _install("the install's own Postgres tables"),
    "space_doors.json": _install("function names and counts of the install's own code: no space's content"),
    "second_lock.json": _install("whether the install's second lock is armed, and why not: no space's content"),
    "kazma.log": _install("the install's log: ids, never a member's words"),
    "restart.log": _install("the log of a restart"),
    "update-state.json": _install("the state of the install's update"),
    ".migrate-*": _install("a migration moves the whole install; these are its working folders"),
    "*.tmp": _install("a half-written file is never read"),
    "agent_evolution.json": _retired(),
    "pending_evolution.json": _retired(),
    "*.migrated": _retired(),
    "*.pre_entity_key": _MEMORY_COPY,
    "*.pre_relabel": _MEMORY_COPY,
    "*.pre_reopen": _MEMORY_COPY,
    "*.pre_reembed": _MEMORY_COPY,
}


def space_rule(name: str) -> SpaceRule:
    """The space rule of a store, family or data-folder entry, by its key.

    Raises ``KeyError`` naming the entry when it declares none.
    """
    try:
        return SPACE_RULES[name]
    except KeyError:
        raise KeyError(f"{name!r} declares no space rule (store_registry.SPACE_RULES)") from None


def content_columns(name: str) -> dict[str, tuple[str, ...]]:
    """Table -> the columns of *name* that hold a person's words or files.

    Empty for an entry that is not a ``row`` store, or holds no content.
    """
    return dict(space_rule(name).content)


#: The names a wrong read or write must never reach, wherever the file sits:
#: the record of what the operator approved, and the secrets.
_ALWAYS_PROTECTED = frozenset({"hitl_gates.db", "vault.db"})

_DB_SUFFIXES = (".db", ".sqlite", ".sqlite3")
_DB_SIDECARS = ("-wal", "-shm", "-journal")

#: A copy of a database named after it: ``memory_state.db.pre_relabel``
#: (the memory repair scripts), ``.pre_reembed`` (a rebuild),
#: ``research_sessions.db.bak-<date>`` (an operator's copy).
_DB_COPY_NAME = re.compile(r"\.(?:db|sqlite3?)[.\-_~]")

#: The first 16 bytes of every SQLite database file.
_SQLITE_HEADER = b"SQLite format 3\x00"


# ── what reads what back ─────────────────────────────────────────────────

#: Data the model never has to fetch: fed into its context every turn.
#: name -> (module, attribute, what it is). The gate imports the attribute and
#: checks the prompt assembler (agent/graph_supervisor.py) uses it.
CONTEXT_FEEDERS: dict[str, tuple[str, str, str]] = {
    "scratchpad": (
        "kazma_core.agent.artifacts", "ArtifactStore.list_scratchpad",
        "scratchpad findings"),
    "task_ledger": (
        "kazma_core.agent.task_ledger", "format_ledger_block",
        "the task ledger"),
}


@dataclass(frozen=True)
class Write:
    """Where a tool's writes land, and how the model gets them back.

    ``targets``: store filenames from :data:`STORES` / :data:`STORE_FAMILIES`,
    or one of ``workspace`` (files, read with the file tools), ``host``
    (processes / the machine), ``none`` (nothing persists: the result IS
    the tool output), ``external:<system>``, ``user:<area>``.

    ``readers``: registered read-tier tool names, or ``context:<feeder>``,
    for THESE targets. Empty only with a ``note`` — and never when a target
    is a Kazma store. ``also`` holds further target groups with their own
    readers (a research run writes a session row AND report files; the
    file reader must not be offered as the way into the database).
    """

    targets: tuple[str, ...]
    readers: tuple[str, ...] = ()
    note: str = ""
    also: tuple[Write, ...] = ()

    def groups(self) -> tuple[Write, ...]:
        return (self, *self.also)


_MEMORY_READERS = ("memory_search", "memory_read", "memory_list", "memory_list_entities", "memory_list_beliefs")
_WORKSPACE_FILE = Write(("workspace",), ("file_read", "file_list"))
_OUTPUT_ONLY = "the result is the tool output; nothing is saved"

TOOL_WRITES: dict[str, Write] = {
    # ── the agent's own state ──────────────────────────────────────────
    "read_my_chats": Write(("none",), note="reads this person's chats in the current space; writes nothing"),
    "save_proposal": Write(("agent_artifacts.db",), ("list_proposals",)),
    "x_draft_posts": Write(("agent_artifacts.db",), ("list_proposals",)),
    "discard_proposal": Write(("agent_artifacts.db",), ("list_proposals",)),
    "update_scratchpad": Write(("agent_artifacts.db",), ("context:scratchpad",)),
    "task_plan": Write(("task_ledgers.db",), ("context:task_ledger",)),
    "wait_for_child_run": Write(("task_ledgers.db",), ("context:task_ledger",)),
    "memory_store": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_link_entities": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_admin": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_delete_entity": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_invalidate": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_forget_mentions": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_merge_entities": Write(("memory_state.db",), _MEMORY_READERS),
    "memory_purge_empty_entities": Write(("memory_state.db",), _MEMORY_READERS),
    "knowledge_create_library": Write(
        ("knowledge.db",), ("knowledge_list_libraries", "knowledge_search")),
    "knowledge_ingest_url": Write(
        ("knowledge.db",), ("knowledge_list_libraries", "knowledge_search")),
    "knowledge_ingest_site": Write(
        ("knowledge.db",), ("knowledge_list_libraries", "knowledge_search", "research_readiness")),
    "config_save": Write(("settings.db",), ("config_read",)),
    "request_path_access": Write(("settings.db",), ("config_read",)),
    "vault_store": Write(("vault.db",), ("vault_list",)),
    "vault_delete": Write(("vault.db",), ("vault_list",)),
    "vault_retrieve": Write(
        ("none",), note="reads one secret behind an approval; writes nothing"),
    # ── scheduling and delegation ──────────────────────────────────────
    "schedule_task": Write(("cron.db",), ("list_scheduled",)),
    "edit_scheduled": Write(("cron.db",), ("list_scheduled",)),
    "cancel_scheduled": Write(("cron.db",), ("list_scheduled",)),
    "dispatch_swarm": Write(("swarm_tasks.db",), ("check_swarm_task",)),
    # A swarm worker's own tool: the handoff lands on its task's result.
    "handoff_to_worker": Write(("swarm_tasks.db",), ("check_swarm_task",)),
    "spawn_agent": Write(("none",), note="the sub-agent's answer is the tool result"),
    "spawn_agents": Write(("none",), note="the sub-agents' answers are the tool result"),
    "cancel_research_session": Write(("research_sessions.db",), ("research_session_status",)),
    "start_deep_research": Write(
        ("research_sessions.db",), ("list_research_papers",),
        also=(Write(("workspace",), ("file_read",)),)),
    "run_research_pipeline": Write(
        ("research_sessions.db",), ("list_research_papers",),
        also=(Write(("workspace",), ("file_read",)),)),
    "plan_research_queries": Write(("none",), note=_OUTPUT_ONLY),
    # ── X ──────────────────────────────────────────────────────────────
    # A publish also marks its saved draft used; that bookkeeping belongs to
    # the tool worker (mark_proposals_posted), and list_proposals shows it.
    "x_post": Write(("external:x", "x_posts.db", "x_publications.db"), ("x_status",)),
    "x_delete_post": Write(("external:x", "x_posts.db", "x_publications.db"), ("x_status",)),
    "x_download_media": Write(("workspace",), ("file_list",)),
    "x_upload_media": Write(("external:x", "x_publications.db"), ("x_api_read",)),
    "x_api_act": Write(("external:x",), ("x_api_read",)),
    "download_image": Write(("workspace",), ("file_list", "analyze_image")),
    "x_schedule_post": Write(("x_scheduled.db", "x_publications.db"), ("x_list_scheduled",)),
    "x_schedule_repost": Write(("x_publications.db",), ("x_list_scheduled",)),
    "x_cancel_scheduled_post": Write(("x_scheduled.db", "x_publications.db"), ("x_list_scheduled",)),
    # ── documents ──────────────────────────────────────────────────────
    "document_import": Write(
        ("documents.db",), ("document_status", "document_read", "document_search")),
    "document_index": Write(("documents.db",), ("document_search", "document_status")),
    "document_convert": Write(("documents.db", "workspace"), ("document_status", "document_read", "read_document", "file_list")),
    "document_redact": Write(("documents.db", "workspace"), ("document_read", "document_status", "read_document", "file_list")),
    "document_cancel": Write(("documents.db",), ("document_status",)),
    "convert_document": Write(("workspace",), ("read_document", "file_list")),
    "ocr_document": Write(("none",), note=_OUTPUT_ONLY),
    "generate_docx": Write(("workspace",), ("read_document", "file_list")),
    "generate_pdf": Write(("workspace",), ("read_document", "file_list")),
    "generate_xlsx": Write(("workspace",), ("read_document", "file_list")),
    "generate_pptx": Write(("workspace",), ("read_document", "file_list")),
    "generate_markdown_doc": _WORKSPACE_FILE,
    "pdf_merge": Write(("workspace",), ("pdf_info", "read_document")),
    "pdf_split": Write(("workspace",), ("pdf_info", "read_document")),
    "pdf_fill_form": Write(("workspace",), ("pdf_info", "read_document")),
    "pdf_redact": Write(("workspace",), ("pdf_info", "read_document")),
    # ── research files ─────────────────────────────────────────────────
    "read_url_to_file": Write(
        ("workspace",), ("list_research_chunks", "read_research_chunk", "file_read")),
    "digest_research_file": Write(("none",), note=_OUTPUT_ONLY),
    "summarize_research_file": Write(("none",), note=_OUTPUT_ONLY),
    "synthesize_from_digests": Write(("none",), note=_OUTPUT_ONLY),
    "export_session": Write(("none",), note=_OUTPUT_ONLY),
    # ── files, code, git ───────────────────────────────────────────────
    "file_write": _WORKSPACE_FILE,
    "file_append": _WORKSPACE_FILE,
    "file_apply_patch": _WORKSPACE_FILE,
    "file_apply_patch_set": _WORKSPACE_FILE,
    "file_delete": _WORKSPACE_FILE,
    "file_restore": _WORKSPACE_FILE,
    "format_code": _WORKSPACE_FILE,
    "git_checkout": Write(("workspace",), ("git_status", "file_read")),
    "git_commit": Write(("workspace",), ("git_status",)),
    "git_merge": Write(("workspace",), ("git_status", "file_read")),
    "git_pull": Write(("workspace",), ("git_status", "file_read")),
    "git_push": Write(("workspace", "external:github"), ("git_status",)),
    "github_create_issue": Write(("external:github",), ("github_list_issues",)),
    "github_comment_issue": Write(("external:github",), ("github_list_issues",)),
    "github_create_pr": Write(("external:github",), ("github_list_issues",)),
    "github_merge_pr": Write(("external:github",), ("github_list_issues",)),
    "github_follow": Write(("external:github", "tool_effects.db"), ("github_read", "github_follow_back")),
    "github_unfollow": Write(("external:github", "tool_effects.db"), ("github_read", "github_follow_back")),
    # ── host execution ─────────────────────────────────────────────────
    "shell_exec": Write(("host",), note="output is the tool result; files it writes are read with file_read"),
    "python_exec": Write(("host",), note="output is the tool result; files it writes are read with file_read"),
    "run_unit_tests": Write(("host",), note="the test report is the tool result"),
    "computer_use": Write(("host",), note="acts on the desktop; screenshots come back in the tool result"),
    "install_python_packages": Write(("host",), ("check_environment",)),
    "install_npm_packages": Write(("host",), ("check_environment",)),
    "mcp_test_server": Write(("none",), note="probes a server; the verdict is the tool result"),
    # ── browser ────────────────────────────────────────────────────────
    "browser_navigate": Write(("external:web",), ("browser_extract_text",)),
    "browser_click": Write(("external:web",), ("browser_extract_text",)),
    "browser_fill_form": Write(("external:web",), ("browser_extract_text",)),
    "browser_eval_js": Write(("external:web",), ("browser_extract_text",)),
    "browser_screenshot": Write(("workspace",), ("analyze_local_image", "analyze_image")),
    # ── media ──────────────────────────────────────────────────────────
    "generate_image": Write(("workspace",), ("analyze_local_image", "analyze_image")),
    "generate_ui_mockup": Write(("workspace",), ("analyze_local_image", "analyze_image")),
    # ── calendar and email ─────────────────────────────────────────────
    "create_event": Write(("external:calendar",), ("list_events", "find_free_slots")),
    "update_event": Write(("external:calendar",), ("list_events",)),
    "delete_event": Write(("external:calendar",), ("list_events",)),
    "email_send": Write(("external:email", "sandbox_emails.db"), ("email_list", "email_get")),
    "email_delete": Write(("external:email", "sandbox_emails.db"), ("email_list",)),
    "email_categorize": Write(("external:email", "sandbox_emails.db"), ("email_list", "email_get")),
    # ── messages to people ─────────────────────────────────────────────
    "send_message": Write(("external:chat",), note="delivered to a chat; nothing to read back"),
    "dispatch_notification": Write(("external:chat",), note="delivered to the operator; nothing to read back"),
    "send_approval_request": Write(
        ("external:chat",),
        note="a question to the operator, not an approval card; the answer comes as their next chat message",
    ),
    "send_file": Write(("external:chat",), note="sends a copy; the file itself stays readable with file_read"),
    # ── skills ─────────────────────────────────────────────────────────
    "activate_skill": Write(("none",), note="returns the skill's instructions in the tool result"),
    "install_agent_skill": Write(("user:skills",), ("list_agent_skills",)),
    "uninstall_agent_skill": Write(("user:skills",), ("list_agent_skills",)),
}


# ── the predicate every door asks ────────────────────────────────────────


def _strip_sidecar(name: str) -> str:
    lowered = name.lower()
    for sidecar in _DB_SIDECARS:
        if lowered.endswith(sidecar):
            return lowered[: -len(sidecar)]
    return lowered


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


# ── Kazma's secret files ────────────────────────────────────────────────
#
# Not databases, but the same rule and the same doors. The install's .env
# holds the vault key, the database DSN and the provider keys; restic.pass
# opens every offsite backup; the broker token commands the document worker
# containers; a migration bundle's meta.env carries the vault key; the
# observer's pairing key (observer.key, resilience plan B1) signs the guard's
# heartbeats and reads the observer's view of this install. Until
# 2026-11-02 only databases were refused, and file_read and file_search
# (read tier, no card) returned the live install's .env and restic.pass
# (audit 2026-11, FA-001).

#: Secret files refused by name wherever they are. ``.kazma-pg-upgrade.json``
#: is the Postgres upgrade's journal beside the compose file (the kept
#: container's definition, its password among them); until 2026-12 it was
#: written owner-only but any tool could read it. Every writer of a secret
#: file (``write_private`` and its kin) is listed by
#: ``tests/test_secret_writers_declared.py`` with what refuses its file.
SECRET_FILE_NAMES: frozenset[str] = frozenset(
    {"restic.pass", "document_broker.token", "meta.env", "observer.key", "postgres_superuser.pass",
     "owner_api.token", ".kazma-pg-upgrade.json"}
)

#: Folders in the system's temporary folder that hold restored secrets for
#: one drill (``backup.restore_drill``: a copy of the vault, a whole restored
#: backup with its ``.env``), each restricted to this account and swept after.
SECRET_SCRATCH_PREFIXES: tuple[str, ...] = ("kazma-vault-drill-", "kazma-cloud-drill-")

#: An env file with one of these endings is a template (``.env.example``),
#: never a secret.
_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")


def _is_env_file_name(lowered: str) -> bool:
    if lowered == ".env":
        return True
    return lowered.startswith(".env.") and not lowered.endswith(_ENV_TEMPLATE_SUFFIXES)


def is_secret_file_name(name: str) -> bool:
    """True when a bare file name is the name of one of Kazma's secret files.

    For checks that only have text (a shell token, a quoted string in
    code); :func:`is_kazma_secret_file` decides for a path.
    """
    lowered = Path(str(name or "")).name.strip().lower()
    return lowered in SECRET_FILE_NAMES or _is_env_file_name(lowered)


def holds_a_secret(name: str) -> bool:
    """True when a file of this name holds a secret or opens the others: one
    of Kazma's secret files (:func:`is_secret_file_name`), the vault, or a
    copy of the vault an import moved aside. Every copy of one in a backup, a
    restore or a bundle is readable by its owner only
    (``file_access.restrict_secret_files``)."""
    lowered = Path(str(name or "")).name.strip().lower()
    if is_secret_file_name(lowered) or lowered == "vault.db":
        return True
    return lowered.startswith(".migrate-vault-backup-") and lowered.endswith(".db")


def _install_env_dirs() -> list[Path]:
    """Folders whose env files are Kazma's own: the home and the install."""
    dirs: list[Path] = []
    try:
        from kazma_core import paths as _paths
    except ImportError:
        return dirs
    for getter in ("user_home", "installed_project_root", "get_project_root"):
        fn = getattr(_paths, getter, None)
        if fn is None:
            continue
        try:
            found = fn()
        except (OSError, RuntimeError, ValueError):
            continue  # an unresolvable root is skipped, never fatal
        if found:
            try:
                dirs.append(Path(found).expanduser().resolve())
            except (OSError, RuntimeError, ValueError):
                continue
    return dirs


def _engine_client_dir() -> Path | None:
    """The folder of the client certificate and key Windows presents to
    Kazma's container engine (``container_engine_setup.engine_client_dir``)."""
    try:
        from kazma_core.container_engine_setup import engine_client_dir

        return engine_client_dir().expanduser().resolve()
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def _secret_folders() -> list[Path]:
    """Folders whose every file is one of Kazma's secrets: the container
    engine's client folder (``key.pem``, a generic name, opens the engine as
    root; 2026-12) and the drills' scratch folders in the temporary folder."""
    found: list[Path] = []
    client = _engine_client_dir()
    if client is not None:
        found.append(client)
    try:
        temp = Path(tempfile.gettempdir()).resolve()
        found.extend(child for child in temp.iterdir()
                     if child.name.startswith(SECRET_SCRATCH_PREFIXES))
    except OSError:
        pass  # a temporary folder that cannot be listed holds no drill
    return found


def _in_a_secret_folder(resolved: Path) -> bool:
    client = _engine_client_dir()
    if client is not None and _under(resolved, client) and resolved != client:
        return True
    try:
        temp = Path(tempfile.gettempdir()).resolve()
    except OSError:
        return False
    if not _under(resolved, temp) or resolved == temp:
        return False
    return resolved.relative_to(temp).parts[0].startswith(SECRET_SCRATCH_PREFIXES)


def is_kazma_secret_file(path: str | Path) -> bool:
    """True if *path* is one of Kazma's own secret files.

    By NAME, anywhere: ``restic.pass``, ``document_broker.token`` and a
    bundle's ``meta.env``. The file ``KAZMA_ENV_FILE`` names. An env file
    (``.env``, ``.env.local``; never ``.env.example``) directly in Kazma's
    home, the install folder or the project root, or at any depth under the
    data dir except the coding sandbox (backups keep copies of ``.env``).
    A ``.env`` in the user's own project is theirs and stays readable. Every
    file in the container engine's client folder and in a drill's scratch
    folder (:func:`_secret_folders`). A file with more than one name (a hard
    link) by every name it has (:func:`_by_another_name`).
    """
    from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

    if remote_path_reason(path):
        return True
    try:
        resolved = resolve_local_path(path, expand_home=True)
    except PermissionError:
        return True
    except (OSError, RuntimeError, ValueError):
        return False
    if _is_secret_here(resolved):
        return True
    return _by_another_name(resolved, _is_secret_here, _store_link_roots)


def _is_secret_here(resolved: Path) -> bool:
    """:func:`is_kazma_secret_file` for this one name of the file."""
    name = resolved.name.lower()
    if name in SECRET_FILE_NAMES:
        return True
    if _in_a_secret_folder(resolved):
        return True
    explicit = (os.environ.get("KAZMA_ENV_FILE") or "").strip()
    if explicit:
        try:
            if resolved == Path(explicit).expanduser().resolve():
                return True
        except (OSError, RuntimeError, ValueError):
            pass  # an unresolvable KAZMA_ENV_FILE names no file
    if not _is_env_file_name(name):
        return False
    if resolved.parent in _install_env_dirs():
        return True
    try:
        from kazma_core.paths import data_dir

        root = data_dir().resolve()
    except (ImportError, OSError, RuntimeError):
        return False
    return _under(resolved, root) and not _a_persons_files(resolved, root)


def in_another_spaces_folder(path: str | Path) -> bool:
    """True when *path* is inside another space's folder
    (``<data dir>/spaces/<id>/``, Spaces S1-19): every door that asks
    :func:`is_kazma_store` refuses it, the owner's file tools and shell too
    -- the machine's workspace can hold the data folder, and the admin opens
    no member's files (decision O1)."""
    try:
        from kazma_core.spaces.files import another_spaces_path

        return another_spaces_path(Path(path).expanduser().resolve())
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def _in_kazmas_part_of_a_space(path: str | Path) -> bool:
    """True when *path* is inside a space's folder and in none of the space's
    own folders (``spaces.files.kazmas_own_in_a_space``): Kazma's own, refused
    to that space's tools too. A space's file tools read and forged a file
    move's record there (review of S2-12, piece 7)."""
    try:
        from kazma_core.spaces.files import kazmas_own_in_a_space

        return kazmas_own_in_a_space(Path(path).expanduser().resolve())
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def _in_a_spaces_files(resolved: Path) -> bool:
    """True when *resolved* is a space's working folder or inside one
    (``<data dir>/spaces/<id>/files``, Spaces S1-19)."""
    try:
        from kazma_core.spaces.files import is_space_files_path

        return is_space_files_path(resolved)
    except ImportError:
        return False


def _a_persons_files(resolved: Path, root: Path) -> bool:
    """True when *resolved*, under the data dir *root*, is in a folder of a
    person's own files and not one of Kazma's: the default coding sandbox,
    or a space's working folder. A database or ``.env`` there is theirs."""
    return _under(resolved, root / "workspace") or _in_a_spaces_files(resolved)


def _a_persons_outputs(resolved: Path, root: Path) -> bool:
    """True when *resolved*, under the data dir *root*, is in a folder of what
    Kazma made for a person (``spaces.files.FOLDER_KINDS``: attachments,
    images, documents, exports): the owner's ``<data dir>/<kind>``, or a
    space's ``spaces/<id>/<kind>``; or is the bound space's own folder
    itself (another space's, and Kazma's part of one, were refused before
    this is asked). Their files are the person's; a database there is still
    Kazma's (the location rule, as before 2026-12)."""
    try:
        from kazma_core.spaces.files import FOLDER_KINDS
    except ImportError:
        return False
    try:
        parts = [os.path.normcase(part) for part in resolved.relative_to(root).parts]
    except ValueError:
        return False
    if parts and parts[0] in FOLDER_KINDS:
        return True
    if len(parts) == 2 and parts[0] == "spaces":
        return True
    return len(parts) >= 3 and parts[0] == "spaces" and parts[2] in FOLDER_KINDS


#: Kazma's home's own skill folders (``paths.agent_skills_dir``,
#: ``paths.installed_skills_dir``; a project's ``.kazma/skills`` when the
#: project is the install): their scripts and references are read by a
#: skill's file reads (``agent.tool_scope``), never written by a tool.
_HOME_SKILL_FOLDERS = ("agent-skills", "skills")


def _in_kazmas_folders(resolved: Path, name: str, write: bool) -> bool:
    """The location rule (2026-12): every file under the data dir and Kazma's
    home is Kazma's, except a person's own folders there. Under the data dir:
    the default coding sandbox and a space's working folder are theirs
    whole; the folders of what Kazma made for them (images, documents...)
    hold their files, and a database there is Kazma's; Kazma's configuration
    there is read (never written). Under the home: the skill folders are
    read (never written)."""
    from kazma_core import paths as _paths

    try:
        root = _paths.data_dir().resolve()
    except (OSError, RuntimeError):
        root = None
    if root is not None and _under(resolved, root):
        if _a_persons_files(resolved, root):
            return False
        if _a_persons_outputs(resolved, root):
            return (
                name.endswith(_DB_SUFFIXES)
                or bool(_DB_COPY_NAME.search(name))
                or _has_sqlite_header(resolved)
            )
        # Kazma's configuration stays readable, never writable (section 62).
        return write or not is_kazma_config_file(resolved)
    try:
        home = _paths.user_home().resolve()
    except (OSError, RuntimeError):
        return False
    if not _under(resolved, home):
        return False
    if write:
        return True
    parts = [os.path.normcase(part) for part in resolved.relative_to(home).parts]
    return not (len(parts) >= 2 and parts[0] in _HOME_SKILL_FOLDERS)


def _is_archive_name(name: str) -> bool:
    """A file named as one of :data:`STORE_ARCHIVES`' bare patterns."""
    return any(
        "/" not in pattern and fnmatch.fnmatch(name, pattern) for pattern in STORE_ARCHIVES
    )


def kazma_member(members: Iterable[str]) -> str | None:
    """The first of an archive's *members* that is one of Kazma's own files
    by its name, or None (the store names worked out once for the list).

    Kazma's by its name: a secret file or the vault (:func:`holds_a_secret`),
    a store whose name is Kazma's alone (:func:`distinctive_store_names`) or
    a copy named after one (``memory_state.db.pre_relabel``), or an archive
    of the stores (:data:`STORE_ARCHIVES`). A generic name (``sessions.db``)
    is Kazma's by location only, never inside an archive. For the doors that
    extract an archive: one that holds such a member is refused whole
    (2026-12)."""
    distinct = distinctive_store_names()
    for member in members:
        name = _strip_sidecar(Path(str(member or "").replace("\\", "/")).name.strip())
        if not name:
            continue
        copy = _DB_COPY_NAME.search(name)
        stem = name[: copy.end() - 1] if copy else name
        if holds_a_secret(name) or _is_archive_name(name) or stem in distinct:
            return str(member)
    return None


def install_secret_files() -> list[Path]:
    """Every secret file of this install that exists, resolved, once each.

    For the security report, which checks who else can read them (2026-11:
    the live ``.env``, ``restic.pass`` and ``vault.db`` were readable by a
    group another program had granted the install folder; the report looked
    at ``restic.pass`` only). The env files directly in Kazma's home, the
    install folder and the project root (never a template), the file
    ``KAZMA_ENV_FILE`` names, every :data:`SECRET_FILE_NAMES` file in those
    folders and in the data dir, the broker token the guard hands Kazma
    (``KAZMA_DOCUMENT_BROKER_TOKEN_FILE``), the vault and the container
    engine's client certificate and key. The restic passphrase can live
    elsewhere (``restic_repo.password_file``); the
    report adds it.
    """
    found: dict[Path, None] = {}

    def _add(candidate: Path) -> None:
        try:
            resolved = candidate.expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            return
        if resolved.is_file():
            found.setdefault(resolved, None)

    folders = list(_install_env_dirs())
    try:
        from kazma_core import paths as _paths

        folders.append(_paths.data_dir())
        _add(Path(_paths.vault_db_path()))
    except (ImportError, OSError, RuntimeError):
        pass  # no data dir: the env folders are still checked
    for folder in folders:
        try:
            children = list(Path(folder).iterdir())
        except OSError:
            continue  # a folder that cannot be listed holds nothing to check
        for child in children:
            if is_secret_file_name(child.name):
                _add(child)
    for variable in ("KAZMA_ENV_FILE", "KAZMA_DOCUMENT_BROKER_TOKEN_FILE"):
        named = (os.environ.get(variable) or "").strip()
        if named:
            _add(Path(named))
    client = _engine_client_dir()
    if client is not None:
        try:
            for child in client.iterdir():
                _add(child)
        except OSError:
            pass  # no engine client folder: nothing of it to check
    return sorted(found)


def kazma_paths_inside(root: str | Path) -> tuple[list[Path], list[Path]]:
    """Kazma's own folders and secret files inside *root*, for a sandbox to hide.

    A container that mounts a workspace sees everything in it. When the
    workspace holds the install -- the live install's workspace IS the
    install folder -- that is the data dir, Kazma's home (``restic.pass``,
    the broker token, the logs) and the install's ``.env``: the 2026-11
    functional audit read the live ``.env`` from ``python_exec``'s container
    at ``/workspace/.env``, on a card whose code never spelled the name.

    Returns ``(folders, files)``, resolved, each existing and strictly inside
    *root*: the data dir and Kazma's home (a folder inside another is left
    out, the outer one hides it), and each file directly in *root* or in an
    install env folder inside it that :func:`is_kazma_store` claims (an env
    file of the install, a secret file by name, ``vault.db``), plus the file
    ``KAZMA_ENV_FILE`` names. Symbolic links are left alone: a container
    cannot follow one out of its mount.
    """
    try:
        base = Path(root).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return [], []
    found: list[Path] = []
    try:
        from kazma_core import paths as _paths
    except ImportError:
        _paths = None
    for getter in ("data_dir", "user_home"):
        fn = getattr(_paths, getter, None) if _paths is not None else None
        if fn is None:
            continue
        try:
            folder = Path(fn()).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if folder != base and _under(folder, base) and folder.is_dir():
            found.append(folder)
    folders = [
        f for f in dict.fromkeys(found) if not any(o != f and _under(f, o) for o in found)
    ]

    def _hidden_by_a_folder(p: Path) -> bool:
        return any(p == f or _under(p, f) for f in folders)

    files: list[Path] = []
    scan = [base] + [d for d in _install_env_dirs() if d != base and _under(d, base)]
    for folder in dict.fromkeys(scan):
        if _hidden_by_a_folder(folder):
            continue
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
            except OSError:
                continue
            if is_kazma_store(entry):
                files.append(entry.resolve())
    explicit = (os.environ.get("KAZMA_ENV_FILE") or "").strip()
    if explicit:
        try:
            named = Path(explicit).expanduser().resolve()
            if _under(named, base) and named.is_file() and not _hidden_by_a_folder(named):
                files.append(named)
        except (OSError, RuntimeError, ValueError):
            pass  # an unresolvable KAZMA_ENV_FILE names no file
    return folders, list(dict.fromkeys(files))


# ── Kazma's own configuration ───────────────────────────────────────────
#
# Not secret, and readable; never writable by a door the model has. On the
# live install the workspace IS the install folder, and an approved
# file_write of kazma.local.yaml (2026-11 review) turned safety.hitl.enabled
# off and added agent.hooks.pre_tool commands that tool_hooks runs before
# every tool call: config_save refused those keys (safety/protected_config),
# the file that sets them was any file.

#: The files the config loader reads (``config_loader.SHIPPED_CONFIG_NAME``,
#: ``LOCAL_CONFIG_NAME``) and the permissions file the RBAC layer reads
#: (``permissions._DEFAULT_CONFIG``), each where Kazma reads it
#: (:func:`_kazma_config_dirs`). ``tests/test_kazma_config_files_protected.py``
#: finds every ``kazma*.yaml`` name product code reads and fails on one
#: missing here.
CONFIG_FILE_NAMES: frozenset[str] = frozenset(
    {"kazma.yaml", "kazma.local.yaml", "kazma-permissions.yaml"}
)


def is_config_file_name(name: str) -> bool:
    """True when a bare file name is one of Kazma's configuration files.

    By name only, for text checks; :func:`is_kazma_config_file` decides for
    a path (a project's own ``kazma.yaml`` elsewhere is the user's).
    """
    lowered = Path(str(name or "")).name.strip().lower()
    if lowered in CONFIG_FILE_NAMES:
        return True
    entry = DATA_DIR_ENTRIES.get(lowered)
    return entry is not None and entry.config


def _kazma_config_dirs() -> list[Path]:
    """The folders Kazma reads its configuration files from, resolved.

    The server's working directory (``ConfigStore`` and ``tool_hooks`` read
    ``kazma.yaml`` / ``kazma.local.yaml`` relative to it), the install and
    project roots (``config_loader.install_yaml_section``), the checkout the
    packages run from (``permissions``, the slash commands) and the folder
    the running settings store reads its YAML from.
    """
    found: list[Path] = []

    def _add(candidate: object) -> None:
        if not candidate:
            return
        try:
            found.append(Path(str(candidate)).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            pass  # an unresolvable folder is no config folder

    try:
        _add(os.getcwd())
    except OSError:
        pass  # a deleted working directory reads no config
    try:
        from kazma_core import paths as _paths
    except ImportError:
        _paths = None
    for getter in ("installed_project_root", "get_project_root"):
        fn = getattr(_paths, getter, None) if _paths is not None else None
        if fn is None:
            continue
        try:
            _add(fn())
        except (OSError, RuntimeError, ValueError):
            continue
    _add(Path(__file__).resolve().parents[2])
    try:
        from kazma_core import config_store as _cs

        live = getattr(_cs, "_config_store", None)
        yaml_path = getattr(live, "_yaml_path", None) if live is not None else None
        if yaml_path is not None:
            _add(Path(yaml_path).expanduser().resolve().parent)
    except ImportError:
        pass  # no settings store module: the other folders still count
    return list(dict.fromkeys(found))


def is_kazma_config_file(path: str | Path) -> bool:
    """True if *path* is one of Kazma's own configuration files.

    A :data:`CONFIG_FILE_NAMES` file directly in a folder Kazma reads it
    from (:func:`_kazma_config_dirs`), or a data-dir entry declared
    ``config`` (the swarm's templates and registry, the settings snapshot,
    the setup record). Readable by every door; no write door may change it
    (``is_kazma_store(path, write=True)``).
    """
    from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

    if remote_path_reason(path):
        return True
    try:
        resolved = resolve_local_path(path, expand_home=True)
    except PermissionError:
        return True
    except (OSError, RuntimeError, ValueError):
        return False
    name = resolved.name.lower()
    if name in CONFIG_FILE_NAMES and resolved.parent in _kazma_config_dirs():
        return True
    entry = DATA_DIR_ENTRIES.get(name)
    if entry is None or not entry.config:
        return False
    try:
        from kazma_core.paths import data_dir

        return resolved.parent == data_dir().resolve()
    except (ImportError, OSError, RuntimeError):
        return False


def _kazma_folders() -> list[Path]:
    """Folders that are Kazma's own throughout: the data dir and Kazma's home."""
    folders: list[Path] = []
    try:
        from kazma_core import paths as _paths
    except ImportError:
        return folders
    for getter in ("data_dir", "user_home"):
        fn = getattr(_paths, getter, None)
        if fn is None:
            continue
        try:
            folders.append(Path(fn()).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            continue
    return folders


_MOVED_STORES = {
    "KAZMA_MEMORY_STATE_DB": "primary_memory_db", "KAZMA_MEMORY_OPS_DB": "memory_ops_db",
    "KAZMA_KNOWLEDGE_GRAPH_DB": "knowledge_graph_db", "KAZMA_VECTOR_DB": "vector_db",
    "KAZMA_FTS5_PATH": "fts5_memory_path", "KAZMA_HUB_DB": "hub_registry_db",
}


#: Every store file, wherever its own variable puts it (``kazma_core.paths``).
_STORE_FILE_GETTERS = (
    *_MOVED_STORES.values(), "memory_forget_journal_db", "vault_db_path", "checkpoints_db",
    "settings_db", "knowledge_db", "snapshots_db", "swarm_tasks_db", "audit_db", "rbac_db",
)


def _moved_stores() -> set[Path]:
    """Only overridden files need separate protection outside the data folder."""
    from kazma_core import paths

    return {Path(getattr(paths, getter)()) for key, getter in _MOVED_STORES.items() if os.environ.get(key)}


def kazma_owned_paths() -> list[Path]:
    """Every folder and store file of Kazma's that a person's folder (a
    shared space's project folder, Spaces S2-12) is never inside and never
    holds (the S2-12 review, finding 9): the data folder, the install and
    Kazma's home; every store wherever its own variable puts it; the vector
    store, the document store and an absolute research folder; what the
    setup record names (the data folder of section 21 G3, Postgres's data,
    WAL archive and base backups, before and after an upgrade) and the
    container engine's disk; the backup folder copy; the admin's extra
    folders. Blocking (the settings store, the setup record). Raises when a
    source cannot be read: a list with a gap is never answered."""
    import os

    from kazma_core import paths as _paths

    found: list[Path] = []

    def add(value: object) -> None:
        text = str(value or "").strip()
        if text:
            path = Path(text).expanduser()
            if path.is_absolute() and path not in found:
                found.append(path)

    add(_paths.data_dir(create=False))
    add(_paths.user_home())
    add(_paths.installed_project_root() or Path(__file__).resolve().parents[1])
    add(os.environ.get("KAZMA_USER_HOME"))
    for getter in _STORE_FILE_GETTERS:
        add(getattr(_paths, getter)())
    for variable in ("KAZMA_VECTOR_PATH", "KAZMA_RESEARCH_DIR"):
        add(os.environ.get(variable))
    from kazma_core.documents.config import get_document_storage_root

    add(get_document_storage_root())
    from kazma_core import data_folder, postgres_service

    add(data_folder.chosen())
    record = postgres_service.read_record().get("postgres")
    for server in (record, (record or {}).get("previous") if isinstance(record, dict) else None):
        if isinstance(server, dict):
            for key in ("data_dir", "wal_archive_dir", "base_backup_dir"):
                add(server.get(key))
    from kazma_core.docker_cli import kazma_engine_disk_dir

    add(kazma_engine_disk_dir())
    from kazma_core.backup.folder_copy import PATH_KEY
    from kazma_core.config_store import get_config_store

    add(get_config_store().get(PATH_KEY))
    from kazma_core.workspace.path_grants import list_durable_roots

    for grant in list_durable_roots():
        add(grant.path)
    return found


#: Folders a search for stray copies never enters (the same list every walk
#: of a project skips, plus git's own folder).
_STRAY_WALK_SKIP = frozenset({".git"})


def kazma_file_under(
    folder: str | Path,
    *,
    recursive: bool = True,
    write: bool = False,
    budget: int = 20_000,
) -> Path | None:
    """One of Kazma's own files at or under *folder*, or None.

    For a command that reads a whole folder (``grep -r``, ``find``, ``tar
    -c``, ``cp -r``, a wildcard): the folder is refused when it holds a
    store or a secret file (and, with *write*, a configuration file).
    *recursive* False looks at the folder's own files only (a wildcard in a
    folder). Recursive: the data dir and Kazma's home count as a whole (the
    data dir's coding sandbox is the user's), the install and config
    folders' own files are asked :func:`is_kazma_store`, and a bounded walk
    (*budget* entries, skipping generated folders) looks for stray copies
    of the files refused by name wherever they are. A folder inside a Kazma
    folder is Kazma's.
    """
    try:
        base = Path(folder).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not base.is_dir():
        return None
    if not recursive:
        found = kazma_files_in(base, write=write, budget=budget, limit=1)
        return found[0] if found else None
    sandbox: Path | None = None
    try:
        from kazma_core.paths import data_dir

        sandbox = (data_dir() / "workspace").resolve()
    except (ImportError, OSError, RuntimeError):
        sandbox = None
    in_sandbox = sandbox is not None and (
        base == sandbox or _under(base, sandbox) or _in_a_spaces_files(base)
    )
    kazma_folders = [f for f in _kazma_folders() if f.is_dir()]
    if not in_sandbox:
        for place in kazma_folders:
            if base == place or _under(base, place):
                return base
    for place in kazma_folders:
        if place != base and _under(place, base):
            return place
    own_dirs = list(_install_env_dirs())
    if write:
        own_dirs += _kazma_config_dirs()
    for place in dict.fromkeys(own_dirs):
        if not (place == base or _under(place, base)):
            continue
        found = kazma_file_under(place, recursive=False, write=write)
        if found is not None:
            return found
    for variable in ("KAZMA_ENV_FILE", "KAZMA_DOCUMENT_BROKER_TOKEN_FILE"):
        named = (os.environ.get(variable) or "").strip()
        if not named:
            continue
        try:
            target = Path(named).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if _under(target, base) and target.is_file():
            return target
    by_name = SECRET_FILE_NAMES | _ALWAYS_PROTECTED
    seen = 0
    skip = {name.lower() for name in _generated_dirs()} | _STRAY_WALK_SKIP
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        kept = []
        for name in dirnames:
            child = here / name
            if name.lower() in skip or any(child == f for f in kazma_folders):
                continue
            if _links_out(child):
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            seen += 1
            if _strip_sidecar(name) in by_name:
                return here / name
        seen += len(dirnames)
        if seen >= budget:
            break
    return None


def kazma_files_in(
    folder: str | Path, *, write: bool = False, budget: int = 20_000, limit: int = 64,
) -> list[Path]:
    """Kazma's own files directly in *folder* (stores, secret files; with
    *write*, configuration too), at most *limit*, looking at *budget* entries."""
    found: list[Path] = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return found
    for entry in entries[:budget]:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        if is_kazma_store(entry.path, write=write):
            found.append(Path(entry.path))
            if len(found) >= limit:
                break
    return found


def _generated_dirs() -> frozenset[str]:
    """The folders every walk of a project skips (read late: import order)."""
    try:
        from kazma_core.workspace.project_files import GENERATED_DIRS

        return frozenset(GENERATED_DIRS)
    except ImportError:
        return frozenset()


def _links_out(folder: Path) -> bool:
    """A symbolic link or junction: a walk that follows it leaves its tree."""
    try:
        from kazma_core.workspace.real_paths import is_linked

        return is_linked(folder)
    except ImportError:
        return os.path.islink(folder)


def is_kazma_store(path: str | Path, *, write: bool = False) -> bool:
    """True if *path* is one of Kazma's databases (or its WAL/SHM sidecar),
    or one of its secret files (:func:`is_kazma_secret_file`); with *write*,
    also one of its configuration files (:func:`is_kazma_config_file`), which
    every door may read and none may change.

    By LOCATION: every file and folder under the data dir and Kazma's home,
    except a person's own folders there (:func:`_in_kazmas_folders`): the
    default coding sandbox (``data_dir()/workspace``) and a space's working
    folder, whose databases are the user's; the folders of what Kazma made
    for a person (images, documents, attachments, exports), where a database
    is still Kazma's (by suffix, a copy named after a database such as
    ``memory_state.db.pre_relabel``, or the SQLite header); and, for a read,
    the home's skill folders. Until 2026-12 only a database counted there,
    so the universal backup's archive (the vault and its key), the logs and
    the settings' snapshot were any file. By NAME, anywhere: the gate
    registry and the vault — a stray copy of either is still the crown
    jewels — and a migration bundle (:data:`STORE_ARCHIVES`).

    The path is resolved first: a Windows short name (``ENV~1``), a trailing
    dot or space, an NTFS stream suffix (``.env::$DATA``), a symbolic link
    or a junction all name the file they open. A file with more than one
    name (a hard link) is judged by every name it has (2026-12).
    """
    from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

    if remote_path_reason(path):
        return True
    try:
        resolved = resolve_local_path(path, expand_home=True)
    except PermissionError:
        return True
    except (OSError, RuntimeError, ValueError):
        return False
    if _is_store_here(resolved, write):
        return True
    return _by_another_name(resolved, lambda name: _is_store_here(name, write), _store_link_roots)


# ── a file with more than one name ──────────────────────────────────────
#
# A hard link is the same file under a second name, and resolving a path
# never follows one: until 2026-12 a hard link made in the workspace to the
# vault, the install's .env or a store was judged by its own name only, and
# file_read opened it as any file (a probe). Each answer here that names
# Kazma's files judges a multiply-linked file by every name it has
# (``security.hard_links``); ``tests/test_hard_links_judged.py`` drives
# every one with a planted link.


def _by_another_name(
    resolved: Path, judge: Callable[[Path], bool], roots: Callable[[], list[tuple[Path, bool]]],
) -> bool:
    """True when the file at *resolved* has another name that *judge* claims,
    or other names that cannot all be found (an index cut short: Kazma's
    then, said in a warning). An ordinary file costs one ``stat``."""
    from kazma_core.security import hard_links

    if hard_links.link_count(resolved) <= 1:
        return False
    # The roots are worked out only here: for a file with more than one name.
    names, complete = hard_links.other_names(resolved, roots())
    if any(judge(name) for name in names):
        return True
    if not complete:
        logger.warning("[store_registry] a file has names that could not all be found; it is refused "
                       "as Kazma's own")
        return True
    return False


def _store_link_roots() -> list[tuple[Path, bool]]:
    """Where another name of one of Kazma's stores or secret files can be
    (POSIX; Windows lists a file's names itself): the data dir and Kazma's
    home throughout, the secret folders, the install's own env and
    configuration folders (their own files), and the files the environment
    names."""
    roots: list[tuple[Path, bool]] = []
    try:
        from kazma_core import paths as _paths

        roots.append((_paths.data_dir().resolve(), True))
        roots.append((_paths.user_home().resolve(), True))
    except (ImportError, OSError, RuntimeError):
        pass  # no data dir: the other folders are still looked in
    roots.extend((path.parent, False) for path in _moved_stores())
    if os.environ.get("KAZMA_VECTOR_PATH"):
        roots.append((Path(_paths.vector_memory_path()), True))
    roots.extend((folder, True) for folder in _secret_folders())
    roots.extend((folder, False) for folder in dict.fromkeys(_install_env_dirs() + _kazma_config_dirs()))
    for variable in ("KAZMA_ENV_FILE", "KAZMA_DOCUMENT_BROKER_TOKEN_FILE"):
        named = (os.environ.get(variable) or "").strip()
        if named:
            try:
                roots.append((Path(named).expanduser().resolve(), False))
            except (OSError, RuntimeError, ValueError):
                continue
    return roots


def _is_store_here(resolved: Path, write: bool) -> bool:
    """:func:`is_kazma_store` for this one name of the file."""
    if is_kazma_secret_file(resolved):
        return True
    if write and is_kazma_config_file(resolved):
        return True
    if in_another_spaces_folder(resolved) or _in_kazmas_part_of_a_space(resolved):
        return True
    name = _strip_sidecar(resolved.name)
    if name in _ALWAYS_PROTECTED or _is_archive_name(name):
        return True
    moved = _moved_stores()
    if resolved in moved or (name and resolved.with_name(resolved.name[:len(name)]) in moved):
        return True
    if os.environ.get("KAZMA_VECTOR_PATH"):
        from kazma_core.paths import vector_memory_path

        if _under(resolved, Path(vector_memory_path())):
            return True
    try:
        return _in_kazmas_folders(resolved, name, write)
    except ImportError:
        # Cannot classify; the callers' own rules still apply.
        return False


# ── Kazma's own install ─────────────────────────────────────────────────
#
# Live 2026-12-01, twice in one turn: asked to book a schedule, the agent
# found a real bug and fixed it by editing
# ``kazma_core/safety/commitment/relative_time.py`` and then ``authorize.py``
# inside its own running install (the workspace there IS the install
# folder), added a test file beside them and ran pytest there. The modified
# tracked files stopped every deploy (``scripts/deploy_live.py`` refuses a
# tree with modified tracked files), and the two folders the test run left
# (``.pytest_cache``, ``.pytest_tmp_run_skills_tests``), readable only by
# its sandbox, broke the deploy's image build until the owner took
# ownership as administrator. The install's stores, secret files and
# configuration were already refused (:func:`is_kazma_store`); its code was
# any file to every write door.

#: Kazma's own Python packages: where each is imported from is part of the
#: install, wherever that is (a checkout, a release tree, site-packages).
KAZMA_PACKAGES: tuple[str, ...] = (
    "kazma_core", "kazma_gateway", "kazma_ui", "kazma_tui", "kazma_cli", "kazma_skills",
)

#: The install's code: the top-level entries of the checkout the server runs
#: from that are Kazma's own. Every entry the repository tracks at its top
#: level (a deploy refuses a tree where any tracked file changed), git's own
#: folder, the virtual environment, and the folders a test or lint run leaves
#: (the 2026-12-01 deploy break). ``tests/test_install_edits_refused.py``
#: reads the repository's index and fails on a tracked top-level entry
#: missing here. Not here, by decision: the data dir (``kazma-data``: Kazma's
#: work, its stores under their own rule), Kazma's home (``.kazma``: its
#: state; an installed agent skill is changed by the skill tools), and
#: anything else the owner keeps in the folder (notes, research, downloads),
#: which the workspace rules govern -- but a module in any folder there that
#: an import can name is code all the same (:func:`_importable_at_top`).
INSTALL_CODE_ENTRIES: frozenset[str] = frozenset({
    # Kazma's packages and its own programs.
    "kazma-core", "kazma-gateway", "kazma-ui", "kazma-tui", "kazma-cli", "kazma-skills",
    "scripts", "deploy", "serve.py", "run.sh", "setup.ps1", "setup.sh", "setup.cmd",
    # Its tests and what they load.
    "tests", "fuzz", "conftest.py", "examples",
    # How it is built, locked, packaged and checked.
    "pyproject.toml", "uv.lock", "Dockerfile", "Dockerfile.demo", "docker-compose.yml",
    "docker-compose.ha.yml", "docker-compose.postgres.yml", "fly.toml", ".dockerignore",
    ".gitattributes", ".gitignore", ".pre-commit-config.yaml", ".github", ".sonarcloud.properties",
    "codecov.yml", "osv-scanner.toml", ".well-known",
    # Its shipped configuration and templates (the live values are protected too).
    "kazma.yaml", "kazma-permissions.yaml", "kazma.local.yaml.example", ".env.example",
    "swarm_templates.json",
    # Its documents (tracked: a change stops a deploy like any other).
    "docs", "README.md", "README.ar.md", "SECURITY.md", "SECURITY.ar.md", "CHANGELOG.md", "changelog.d",
    "CONTRIBUTING.md", "LICENSE", "METRICS.md", "AGENTS.md", "architecture.md",
    "GEMINI.md", ".claude", ".cursor", ".grok",
    # Git, the environment, and what a test or lint run leaves behind (an
    # interpreter's cache of the top's own modules among it).
    ".git", ".venv", ".pytest_cache", ".pytest_tmp_run_skills_tests", ".ruff_cache",
    ".mypy_cache", "__pycache__",
    # What npm makes in the folder it starts in when it finds no package
    # above it (a workspace that is the install's folder, live's).
    "node_modules", "package.json", "package-lock.json",
})


def _package_roots() -> list[Path]:
    """The folder each of :data:`KAZMA_PACKAGES` is imported from, resolved,
    and the virtual environment the server runs on (its packages are the
    install's too). Read where the code is, never from the working
    directory (sections 37, 38)."""
    import importlib.util

    found: list[Path] = []
    for name in KAZMA_PACKAGES:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            continue  # a part not installed is no part of this install
        for location in (getattr(spec, "submodule_search_locations", None) or ()) if spec else ():
            try:
                found.append(Path(location).resolve())
            except (OSError, RuntimeError, ValueError):
                continue
    # The environment and the interpreter under it: its standard library
    # (site.py, every module the server and the guard's boot load) is code
    # the server runs as much as the venv's packages are.
    for prefix in (sys.prefix, getattr(sys, "base_prefix", sys.prefix), sys.exec_prefix,
                   getattr(sys, "base_exec_prefix", sys.exec_prefix)):
        try:
            resolved = Path(prefix).resolve()
        except (OSError, RuntimeError, ValueError):
            continue  # an unresolvable environment adds nothing
        if resolved not in found:
            found.append(resolved)
    return found


#: Endings that make a file at the checkout's top importable by an
#: interpreter that starts there (its folder first on ``sys.path``).
IMPORTABLE_SUFFIXES: tuple[str, ...] = (".py", ".pyc", ".pyd", ".pyw", ".so", ".pth")

#: The deploy's record of the commit and environment it deployed
#: (``safety/install_drift``), relative to the checkout: the drift check
#: trusts it over HEAD, so it is as much the install's as its code.
INSTALL_DEPLOY_RECORD = ".kazma/install_deploy.json"


def _importable_at_top(checkout: Path, parts: tuple[str, ...]) -> bool:
    """Whether *parts* (relative to the checkout) is code an interpreter
    started in the checkout would import: a module at its top
    (``uvicorn.py``), anything a package there holds
    (``kazma_core/__init__.py`` and what is beside it), or a module at any
    depth of any top-level folder an import can name, ``__init__.py`` or not.
    Python imports such a folder as a namespace package (PEP 420), so
    ``from neo4j import GraphDatabase`` runs ``neo4j/GraphDatabase.py``:
    until 2026-12 only a folder that held ``__init__.py`` counted, and a
    module planted in a new folder named as an optional package the server
    imports was the owner's file to every write door. A folder no import
    statement can name (``kazma-data``, ``.kazma``) holds no such module."""
    first = parts[0]
    if len(parts) == 1:
        return first.lower().endswith(IMPORTABLE_SUFFIXES)
    if first.isidentifier() and parts[-1].lower().endswith(IMPORTABLE_SUFFIXES):
        return True
    return parts[1].lower() == "__init__.py" or (checkout / first / "__init__.py").is_file()


def untracked_code_at_top(checkout: Path, tracked: Iterable[str]) -> list[str]:
    """The names at *checkout*'s top that git does not track (*tracked*: the
    top-level names the deployed commit holds) and that are, or hold, code
    an interpreter started there would import (:func:`_importable_at_top`,
    the one rule): the install drift alarm and the deploy ask it. The code
    entries (:data:`INSTALL_CODE_ENTRIES`) are left to their own checks.
    Sorted. Blocking: it walks a folder an import can name, to its first
    module."""
    skipped = {os.path.normcase(n) for n in (*tracked, *INSTALL_CODE_ENTRIES)}
    found: list[str] = []
    for entry in sorted(checkout.iterdir(), key=lambda p: p.name):
        name = entry.name
        if os.path.normcase(name) in skipped:
            continue
        if not entry.is_dir():
            if _importable_at_top(checkout, (name,)):
                found.append(name)
            continue
        if _importable_at_top(checkout, (name, "_")):
            found.append(name)  # a package: what it holds is code, __init__.py first
            continue
        if not _importable_at_top(checkout, (name, "_.py")):
            continue  # no module under it can be: nothing to walk
        for folder, _dirs, files in os.walk(entry):
            rel = Path(folder).relative_to(checkout).parts
            if any(_importable_at_top(checkout, (*rel, file)) for file in files):
                found.append(name)
                break
    return found


def install_checkout_root() -> Path | None:
    """The checkout the server's packages run from (``paths.installed_project_root``),
    resolved; None for an install without one (a release tree, site-packages).
    Never the working directory."""
    try:
        from kazma_core import paths as _paths

        checkout = _paths.installed_project_root()
    except (ImportError, OSError, RuntimeError, ValueError):
        return None
    if checkout is None:
        return None
    try:
        return Path(checkout).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _install_code_roots() -> list[Path]:
    """Every folder that is the install's code throughout: each code entry of
    the checkout (:data:`INSTALL_CODE_ENTRIES`), each package's own folder and
    the server's virtual environment. Named, never listed: an entry not there
    yet (a cache a run would make) is the install's too, and paths compare
    without case where the file system does."""
    roots: list[Path] = []
    checkout = install_checkout_root()
    if checkout is not None:
        roots.extend(checkout / name for name in sorted(INSTALL_CODE_ENTRIES))
        roots.append(checkout.joinpath(*INSTALL_DEPLOY_RECORD.split("/")))
    for found in _package_roots():
        if not any(found == root or _under(found, root) for root in roots):
            roots.append(found)
    return roots


def is_kazma_install_path(path: str | Path) -> bool:
    """True if *path* is part of Kazma's own install's code: inside one of
    the checkout's code entries (:data:`INSTALL_CODE_ENTRIES`), a Kazma
    package's own folder, or the virtual environment the server runs on.
    The one answer every door that writes, deletes, moves or runs asks
    (``safety/install_edits``); reading stays open (Kazma explaining its own
    code is useful). The checkout folder itself and what else the owner keeps
    in it are not code: the workspace rules and :func:`is_in_install_tree`
    govern them.

    The path is resolved first, as :func:`is_kazma_store` does: a short name,
    a link or a junction names the file it opens, and names compare without
    case where the file system does. A file with more than one name (a hard
    link) is judged by every name it has (2026-12): a write through a hard
    link to the install's code changes that code.
    """
    from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

    if remote_path_reason(path):
        return True
    try:
        # Folded as the system folds a name first (abspath: GetFullPathNameW
        # drops a trailing dot or space, so "package.json." is package.json).
        resolved = resolve_local_path(path, expand_home=True, fold_first=True)
    except PermissionError:
        return True
    except (OSError, RuntimeError, ValueError):
        return False
    if os.name == "nt" and ":" in str(resolved)[2:]:
        # A stream of a name (``uvicorn.py::$DATA``) is written as the name is.
        resolved = Path(resolved.anchor, *(part.split(":")[0] for part in resolved.parts[1:]))
    if _is_install_code_here(resolved):
        return True
    return _by_another_name(
        resolved, _is_install_code_here, lambda: [(root, True) for root in _install_code_roots()],
    )


def _is_install_code_here(resolved: Path) -> bool:
    """:func:`is_kazma_install_path` for this one name of the file."""
    checkout = install_checkout_root()
    if checkout is not None and _under(resolved, checkout) and resolved != checkout:
        parts = resolved.relative_to(checkout).parts
        if os.path.normcase(parts[0]) in {os.path.normcase(n) for n in INSTALL_CODE_ENTRIES}:
            return True
        if [os.path.normcase(p) for p in parts] == [
                os.path.normcase(p) for p in INSTALL_DEPLOY_RECORD.split("/")]:
            return True
        if _importable_at_top(checkout, parts):
            return True
    return any(resolved == root or _under(resolved, root) for root in _package_roots())


def is_in_install_tree(path: str | Path) -> bool:
    """True if *path* is inside Kazma's install at all: the checkout folder or
    anything under it other than the data dir, or install code
    (:func:`is_kazma_install_path`). The one answer for the workspace's own
    rules (no workspace inside the install; the notice that one should
    move). The tools refuse only install code; this wider answer is not
    theirs."""
    if is_kazma_install_path(path):
        return True
    checkout = install_checkout_root()
    if checkout is None:
        return False
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    if resolved != checkout and not _under(resolved, checkout):
        return False
    try:
        from kazma_core.paths import data_dir

        data = data_dir(create=False).resolve()
    except (ImportError, OSError, RuntimeError, ValueError):
        return True
    inside_data = (resolved == data or _under(resolved, data)) and data != checkout
    return not (inside_data and _under(data, checkout))


#: What a program looks for in the folder it starts in and every folder above
#: it, so that started outside the install it still reaches it: from the
#: default workspace (``kazma-data/workspace``, inside the checkout) git finds
#: the install's repository, uv its project and environment, pytest its root
#: and configuration, ruff its configuration (and writes its cache beside
#: it), mypy its configuration (whose plugins it imports), npm its package.
#: One group per thing found; the nearest hit of a group is what the program
#: uses. Each program that ``shell_exec`` may run and that writes is here or in
#: ``safety/shell_paths.REACHES_NOTHING_ABOVE`` (the gate in
#: ``tests/test_install_edits_refused.py``).
REACHED_BY_WALKING_UP: dict[str, tuple[tuple[str, ...], ...]] = {
    "git": ((".git",),),
    "uv": (("pyproject.toml",), (".venv",)),
    "pytest": (("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml",
                "tox.ini", "setup.cfg"),),
    "ruff": ((".ruff.toml", "ruff.toml", "pyproject.toml"),),
    "mypy": (("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg"),),
    "npm": (("package.json", "node_modules"),),
}

#: A marker a program takes only when the file holds the program's own
#: section (the openings a line of it starts with): pytest, ruff and mypy
#: pass a ``pyproject.toml`` without their table and walk on, so a project of
#: the owner's with a plain one does not stop them reaching the install's.
_SECTION_NEEDED: dict[str, dict[str, tuple[str, ...]]] = {
    "pytest": {"pyproject.toml": ("[tool.pytest]", "[tool.pytest."),
               "tox.ini": ("[pytest]",), "setup.cfg": ("[tool:pytest]",)},
    "ruff": {"pyproject.toml": ("[tool.ruff]", "[tool.ruff.")},
    "mypy": {"pyproject.toml": ("[tool.mypy]",), "setup.cfg": ("[mypy]",)},
}

#: When no marker of its group holds the program's section, the nearest file
#: of this name still counts (pytest then takes the nearest ``pyproject.toml``
#: as its root and writes its cache beside it).
_TAKEN_WHEN_NONE_FITS: dict[str, str] = {"pytest": "pyproject.toml"}

#: Where a program's walk stops, after looking in that folder: mypy looks no
#: higher than a repository's root.
_WALK_STOPS_AT: dict[str, tuple[str, ...]] = {"mypy": (".git", ".hg")}

#: What a program makes in the folder it starts in when its walk finds
#: nothing: npm its package (``node_modules``, ``package.json``).
_MADE_WHERE_IT_STARTS: dict[str, tuple[str, ...]] = {
    "npm": ("node_modules", "package.json", "package-lock.json"),
}


def _holds_section(path: Path, openings: tuple[str, ...]) -> bool:
    """Whether a line of the file at *path* opens one of *openings* (a
    section name, or a prefix ending in ``.`` for its sub-tables). A file
    that cannot be read is taken as holding it: the program may."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(1_000_000)
    except OSError:
        return True
    for line in text.splitlines():
        line = line.strip()
        for opening in openings:
            if line == opening or (opening.endswith(".") and line.startswith(opening)):
                return True
    return False


def _nearest_marker(program: str, group: tuple[str, ...], folders: list[Path]) -> Path | None:
    """The marker of *group* the program takes, nearest first
    (:data:`_SECTION_NEEDED`, :data:`_TAKEN_WHEN_NONE_FITS`), or None."""
    needed = _SECTION_NEEDED.get(program, {})
    fallback_name = _TAKEN_WHEN_NONE_FITS.get(program)
    fallback: Path | None = None
    for folder in folders:
        for name in group:
            marker = folder / name
            if not marker.is_file() and not marker.is_dir():
                continue
            if name not in needed or _holds_section(marker, needed[name]):
                return marker
            if fallback is None and name == fallback_name:
                fallback = marker
    return fallback


def install_reached_from(program: str, start: str | Path) -> Path | None:
    """The part of Kazma's install *program* reaches by walking up from
    *start* (:data:`REACHED_BY_WALKING_UP`): the marker of a group it takes,
    when that is install code, or what it makes in *start* when it finds
    none (:data:`_MADE_WHERE_IT_STARTS`), when that is; else None. Blocking:
    it looks at the folders and reads a configuration file's sections."""
    groups = REACHED_BY_WALKING_UP.get(program, ())
    if not groups:
        return None
    try:
        here = Path(start).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    folders: list[Path] = []
    for folder in (here, *here.parents):
        folders.append(folder)
        if any((folder / stop).exists() for stop in _WALK_STOPS_AT.get(program, ())):
            break
    found_any = False
    for group in groups:
        hit = _nearest_marker(program, group, folders)
        if hit is None:
            continue
        found_any = True
        if is_kazma_install_path(hit):
            return hit
    if not found_any:
        for name in _MADE_WHERE_IT_STARTS.get(program, ()):
            if is_kazma_install_path(here / name):
                return here / name
    return None


def install_root_of(path: str | Path) -> Path | None:
    """The install code root (:func:`_install_code_roots`) *path* is under, or None."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    for root in _install_code_roots():
        if resolved == root or _under(resolved, root):
            return root
    return None


def install_under(folder: str | Path) -> Path | None:
    """Install code (:func:`_install_code_roots`) that lies inside *folder*:
    a walk of the folder that moves or rewrites what it finds would reach
    it. None when there is none."""
    try:
        base = Path(folder).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    for root in _install_code_roots():
        if root != base and _under(root, base):
            return root
    return None


def kazma_paths_among(root: str | Path, rel_paths: Iterable[str]) -> list[str]:
    """Which of *rel_paths* -- relative to *root*, as git lists a
    repository's index or history -- name one of Kazma's own stores or
    secret files (:func:`is_kazma_store`), sorted.

    For listings of many thousand paths: the predicate resolves its path
    (about a millisecond each), so every path is screened first by what can
    make it Kazma's -- its name (a secret file's, a protected store's, a
    database's or a copy's), its place under the data dir, being the file
    ``KAZMA_ENV_FILE`` names, or lying under a linked folder (a junction or
    a symbolic link, which can lead anywhere: git tracks files through a
    junction), or holding a Windows short name (``KAZMA-~1`` names the
    folder it shortens) -- and only a path the screen keeps is asked. The root is
    resolved once, so a root named through a link screens as its real
    place. The screen is the predicate's own rules read on the text, so it
    narrows the work, not the answer.
    """
    try:
        base = Path(root).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        base = Path(root)
    try:
        from kazma_core.paths import data_dir

        data = os.path.normcase(str(data_dir().resolve()))
    except (ImportError, OSError, RuntimeError):
        data = ""
    named = (os.environ.get("KAZMA_ENV_FILE") or "").strip()
    try:
        env_file = os.path.normcase(str(Path(named).expanduser().resolve())) if named else ""
    except (OSError, RuntimeError, ValueError):
        env_file = ""
    linked: dict[str, bool] = {}

    def under_a_link(rel: str) -> bool:
        parts = rel.replace("\\", "/").strip("/").split("/")[:-1]
        here = ""
        for part in parts:
            here = f"{here}/{part}" if here else part
            if here not in linked:
                linked[here] = _links_out(base / here)
            if linked[here]:
                return True
        return False

    found: set[str] = set()
    for rel in rel_paths:
        if not rel:
            continue
        leaf = rel.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        name = _strip_sidecar(leaf)
        full = os.path.normcase(os.path.normpath(os.path.join(str(base), rel)))
        candidate = (
            is_secret_file_name(leaf)
            or name in _ALWAYS_PROTECTED
            or name.endswith(_DB_SUFFIXES)
            or bool(_DB_COPY_NAME.search(name))
            or (bool(data) and (full == data or full.startswith(data + os.sep)))
            or (bool(env_file) and full == env_file)
            or under_a_link(rel)
            or bool(_SHORT_NAME.search(rel))
        )
        if candidate and is_kazma_store(base / rel):
            found.add(rel)
    return sorted(found)


#: Glob patterns, matched case-insensitively anywhere in a repository, for
#: every name rule of :func:`is_kazma_store`: the secret files by name, the
#: env files (templates too: a pathspec cannot keep them), and the
#: databases, their sidecars and their copies.
_EXCLUDED_NAMES: tuple[str, ...] = (
    *sorted(SECRET_FILE_NAMES),
    ".env", ".env.*",
    *(f"*{suffix}" for suffix in _DB_SUFFIXES),
    *(f"*{suffix}{mark}*" for suffix in _DB_SUFFIXES for mark in (".", "-", "_", "~")),
)
#: A Windows short name (``KAZMA-~1``): it names the folder it shortens.
_SHORT_NAME = re.compile(r"~\d")


def kazma_exclude_pathspecs(top: str | Path) -> list[str]:
    """Git pathspecs that keep every path :func:`is_kazma_store` can accept by
    its name or its place out of a read of the repository at *top*: each name
    rule as ``:(top,exclude,glob,icase)**/<pattern>``, and the data dir and the
    file ``KAZMA_ENV_FILE`` names, when they are inside the repository, as
    ``:(top,exclude,literal)<path>``. :func:`kazma_excluded_among` answers
    the same rules for paths. What only a file's contents decide (a SQLite file
    under a folder linked into the data dir) cannot be a pathspec: a reader
    drops such a section by its path after git runs
    (``safety.git_kazma_files``)."""
    specs = [f":(top,exclude,glob,icase)**/{pattern}" for pattern in _EXCLUDED_NAMES]
    specs += [f":(top,exclude,literal){place}" for place in _excluded_places(top)]
    return specs


def kazma_excluded_among(top: str | Path, rel_paths: Iterable[str]) -> set[str]:
    """Which of *rel_paths* -- paths from the top of the repository at *top*,
    as git prints them -- :func:`kazma_exclude_pathspecs` keeps out of a
    read: the last part matches a name pattern (case-insensitively), or the
    path is a place or lies under one. The places are worked out once. The
    gate checks the two agree with git itself
    (``tests/test_git_reads_print_no_kazma_file.py``)."""
    places = _excluded_places(top)
    patterns = [pattern.lower() for pattern in _EXCLUDED_NAMES]
    found: set[str] = set()
    for rel in rel_paths:
        text = rel.replace("\\", "/").strip("/")
        leaf = text.rsplit("/", 1)[-1].lower()
        if any(fnmatch.fnmatchcase(leaf, pattern) for pattern in patterns) or any(
            text == place or text.startswith(place + "/") for place in places
        ):
            found.add(rel)
    return found


def _excluded_places(top: str | Path) -> list[str]:
    """The data dir and the file ``KAZMA_ENV_FILE`` names, each as a path
    from the repository at *top*, when it lies inside that repository."""
    try:
        base = Path(top).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        base = Path(top)
    places: list[Path] = []
    try:
        from kazma_core.paths import data_dir

        places.append(data_dir().resolve())
    except (ImportError, OSError, RuntimeError):
        pass  # no data dir to keep out; the name rules still hold
    named = (os.environ.get("KAZMA_ENV_FILE") or "").strip()
    if named:
        try:
            places.append(Path(named).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            pass  # an unresolvable KAZMA_ENV_FILE names no file
    return [place.relative_to(base).as_posix() for place in places if place != base and _under(place, base)]


def _has_sqlite_header(path: Path) -> bool:
    """True when *path* is an existing file that starts as a SQLite database.

    A copy of a store is the store whatever it is called: on the live install
    ``memory_state.db.pre_relabel`` held the whole memory database, and the
    suffix rule let file_read (read tier, no card) print it (audit 2026-11).
    """
    try:
        if not path.is_file():
            return False
        with path.open("rb") as fh:
            return fh.read(len(_SQLITE_HEADER)) == _SQLITE_HEADER
    except OSError:
        return False


def store_name_for(path_or_name: str | Path) -> str | None:
    """The declared store (or family pattern) a path or filename belongs to."""
    raw = str(path_or_name or "")
    name = _strip_sidecar(Path(raw).name)
    if name in STORES:
        return name
    rel = raw.replace("\\", "/")
    try:
        from kazma_core.paths import data_dir

        rel = Path(raw).expanduser().resolve().relative_to(
            data_dir().resolve()
        ).as_posix()
    except (ImportError, OSError, RuntimeError, ValueError):
        pass  # not under the data dir: match by name only
    for pattern in STORE_FAMILIES:
        if "/" in pattern:
            if fnmatch.fnmatch(_strip_sidecar(rel), pattern):
                return pattern
        elif fnmatch.fnmatch(name, pattern):
            return pattern
    return None


def distinctive_store_names() -> frozenset[str]:
    """Store filenames specific enough to match as a bare substring.

    For checks that only have text (a command, a code snippet, an approval
    card). Generic names (``sessions.db``, ``audit.db``) are left to the
    location rule so a user's own file of that name is never flagged. Paths
    helpers are still consulted, so a store resolved through
    ``kazma_core.paths`` is covered even under a renamed file.
    """
    names = {n for n, s in STORES.items() if not s.ambiguous_name}
    names.update(_ALWAYS_PROTECTED)
    try:
        from kazma_core import paths as _paths

        for helper in (
            "vault_db_path", "checkpoints_db", "settings_db", "knowledge_db", "snapshots_db",
            "swarm_tasks_db", "audit_db", "rbac_db", "hub_registry_db",
            "primary_memory_db", "memory_ops_db", "memory_forget_journal_db", "knowledge_graph_db",
        ):
            fn = getattr(_paths, helper, None)
            if fn is None:
                continue
            try:
                names.add(Path(str(fn())).name.lower())
            except (OSError, RuntimeError, ValueError, TypeError):
                continue  # an unresolvable helper is skipped, never fatal
    except ImportError:
        pass
    return frozenset(n for n in names if n)


def readers_for_store(name: str) -> tuple[str, ...]:
    """Tools / context feeders that give the model this store's data back."""
    key = store_name_for(name) or _strip_sidecar(Path(str(name)).name)
    seen: list[str] = []
    for write in TOOL_WRITES.values():
        for group in write.groups():
            if key in group.targets:
                for reader in group.readers:
                    if reader not in seen:
                        seen.append(reader)
    return tuple(seen)


def store_refusal(path_or_name: str | Path, *, door: str) -> str:
    """Why *door* will not open this store, and what to use instead.

    ``door`` is how the model tried ("the SQL tools", "file tools",
    "python_exec", "shell_exec"). The reader is named because a bare "no"
    is what sent the model digging through every other door.
    """
    raw = Path(str(path_or_name)).name or str(path_or_name)
    if in_another_spaces_folder(path_or_name):
        return (
            f"{raw} is inside another space's folder; {door} may not open it. "
            "A space's files are its own people's: tell the user it is not "
            "reachable from here instead of looking for another way in."
        )
    if _in_kazmas_part_of_a_space(path_or_name):
        return (
            f"{raw} is Kazma's own, beside this space's files; {door} may not "
            "open it. Nothing in it is meant for you to read; the space's files "
            "are in its files folder."
        )
    if is_secret_file_name(raw) or is_kazma_secret_file(path_or_name):
        return (
            f"{raw} holds Kazma's own secrets (keys, passwords, tokens); "
            f"{door} may not open it. Nothing in it is meant for you to read; "
            "tell the user what you need instead of looking for another way in."
        )
    if is_config_file_name(raw) or is_kazma_config_file(path_or_name):
        return (
            f"{raw} is Kazma's own configuration, which the server reads; "
            f"{door} may not change it. Settings are changed in Settings (or "
            "with config_save, for the keys it allows); tell the user what "
            "should change instead of looking for another way in."
        )
    key = store_name_for(path_or_name)
    store = STORES.get(key or "") or STORE_FAMILIES.get(key or "")
    what = f" ({store.holds})" if store else ""
    kind = "stores"
    if store is None:
        held = _what_kazmas_file_holds(path_or_name)
        if held is not None:
            kind, what = "files", f" ({held})" if held else ""
    readers = readers_for_store(key or raw)
    tools = [r for r in readers if not r.startswith("context:")]
    fed = [
        CONTEXT_FEEDERS[r.split(":", 1)[1]][2]
        for r in readers
        if r.startswith("context:") and r.split(":", 1)[1] in CONTEXT_FEEDERS
    ]
    parts = [f"{raw} is one of Kazma's own {kind}{what}; {door} may not open it."]
    if tools:
        parts.append("Read it with " + ", ".join(tools) + ".")
    if fed:
        parts.append(
            "Already in your context every turn: " + ", ".join(fed) + "."
        )
    if not tools and not fed:
        parts.append(
            "Nothing in it is meant for you to read; tell the user what you "
            "need instead of looking for another way in."
        )
    return " ".join(parts)


def _what_kazmas_file_holds(path_or_name: str | Path) -> str | None:
    """What a file of Kazma's that is not a database holds, for its refusal:
    an archive of the stores (:data:`STORE_ARCHIVES`), or the entry of the
    data dir it is in (:data:`DATA_DIR_ENTRIES`); "" for another file in the
    data dir or Kazma's home; None when it is neither (a database's
    refusal)."""
    from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

    raw = str(path_or_name or "")
    if remote_path_reason(raw):
        return None
    name = Path(raw).name.lower()
    if _is_archive_name(name):
        return next(held for pattern, held in STORE_ARCHIVES.items()
                    if "/" not in pattern and fnmatch.fnmatch(name, pattern))
    try:
        from kazma_core import paths as _paths

        resolved = resolve_local_path(raw, expand_home=True)
        root = _paths.data_dir().resolve()
        home = _paths.user_home().resolve()
    except (ImportError, OSError, RuntimeError, ValueError):
        return None
    if _under(resolved, root):
        rel = resolved.relative_to(root).as_posix()
        for pattern, held in STORE_ARCHIVES.items():
            if "/" in pattern and fnmatch.fnmatch(rel, pattern):
                return held
        first = rel.split("/", 1)[0]
        entry = _data_dir_entry(first) if first not in ("", ".") else None
        return entry.holds if entry is not None else ""
    return "" if _under(resolved, home) else None


def bundle_store_names() -> tuple[str, ...]:
    """Declared stores a migration bundle carries, sorted."""
    return tuple(sorted(n for n, s in STORES.items() if s.migration == "bundle"))


def bundle_family_patterns() -> tuple[str, ...]:
    """Store families (top-level globs) a migration bundle carries."""
    return tuple(
        sorted(p for p, s in STORE_FAMILIES.items() if s.migration == "bundle" and "/" not in p)
    )


def _data_dir_entry(name: str) -> DataDirEntry | None:
    """The declaration of a data-dir entry by its name, or None: the operator's own."""
    if name in DATA_DIR_ENTRIES:
        return DATA_DIR_ENTRIES[name]
    for pattern, entry in DATA_DIR_ENTRIES.items():
        if any(ch in pattern for ch in "*?[") and fnmatch.fnmatchcase(name, pattern):
            return entry
    return None


def kept_out_of_backups(name: str) -> bool:
    """Does the universal backup leave this entry of the data dir out?

    By name or by pattern (``.migrate-*``), the one answer for the asset copy
    and the database walk: an entry declared ``backed_up=False``.
    """
    entry = _data_dir_entry(name)
    return entry is not None and not entry.backed_up


def carried_in_bundle(name: str, *, lean: bool = False) -> bool:
    """Does a ``kazma migrate`` bundle carry this entry of the data dir?

    The one answer for the exporter, which asks it of every entry, and the
    importer, which asks it again of every entry a bundle holds, so a bundle
    cannot plant an install identity or a database through its files.
    Databases are never carried here: the declared stores travel through
    :func:`bundle_store_names`. A declared entry travels when its migration
    is "bundle" -- in a *lean* bundle only if it is state; anything
    undeclared is the operator's own and travels with the files.
    """
    if not name or name in (".", ".."):
        return False
    if _strip_sidecar(name).endswith(_DB_SUFFIXES):
        return False
    entry = _data_dir_entry(name)
    if entry is None:
        return not lean
    if entry.migration != "bundle":
        return False
    return entry.state or not lean
