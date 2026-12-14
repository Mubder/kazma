"""Memory V2 schema — bi-temporal cognitive state + operational queue.

Two SQLite databases, deliberately split so background consolidation
writes never cause WAL contention with live chat reads:

* **Primary** (:func:`kazma_core.paths.primary_memory_db`) → ``memory_state.db``
  - ``beliefs``          — bi-temporal knowledge graph (functional/set/state)
  - ``episodes``         — 4-tier episodic memory (working/episodic/recall/archived)
  - ``entities``         — canonical entity registry + aliases, keyed by
    ``(tenant_id, id)`` (Memory audit M21, ``memory/entity_key.py``)
  - ``entity_merges``    — quarantine merge ledger (3-tier resolution audit trail)
  - ``entity_merges_archive`` — preserved merge rows after entity DELETE (M-14)
  - ``procedural_dags``  — parametric action skills (Laplace-smoothed confidence)
  - ``beliefs_archive``  — cold storage for superseded beliefs (>180 days)

* **Operational** (:func:`kazma_core.paths.memory_ops_db`) → ``memory_ops.db``
  - ``memory_task_queue`` — durable async consolidation queue (crash-resilient)
  - ``memory_audit_log``  — immutable mutation audit trail

Both databases use WAL + ``synchronous=NORMAL`` via the shared
:func:`kazma_core.config_store.apply_sqlite_pragmas` helper — never
reinvent the pragma set here.

Resolution of blocking items (2026-07-31):
* ``source_session`` / ``source_turn`` are **nullable** — the post-turn
  hook may not always have provenance available, and the build must never
  fail on a missing session id (resolution #3).
* ``embedding_model_version`` defaults to the **current live model**
  (``BAAI/bge-m3``) — so existing vectors remain valid and no re-index
  migration is required at rollout (resolution #2). The column enables a
  *future* model swap per-row; write sites stamp it explicitly (see
  ``dual_write`` / ``belief_mutation``) so rows stay accurate even when a
  database was created before a model switch.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.db.sqlite_columns import add_missing_columns
from kazma_core.spaces.scope import space_of_record

__all__ = [
    "ENTITIES_INDEX_DDL",
    "ENTITIES_TABLE_DDL",
    "ENTITY_MERGES_INDEX_DDL",
    "ENTITY_MERGES_TABLE_DDL",
    "PRIMARY_DDL",
    "OPS_DDL",
    "RECONCILE_STATE_DDL",
    "ensure_ops_schema",
    "ensure_primary_schema",
]

logger = logging.getLogger(__name__)

# Default model version — MUST match memory/embedder.py DEFAULT_MODEL so
# existing vectors stay valid. See module docstring (resolution #2). New
# databases get this DEFAULT; write sites stamp the LIVE model explicitly.
_DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"


# ── Primary cognitive-state DDL (memory_state.db) ─────────────────────────

#: Where turn reconcile has read the chat store up to (memory/turn_reconcile.py,
#: 2026-10-14). In this file for the forget marks' reason: a restored older
#: copy carries the cursor of its own moment, so the chats changed since are
#: read again and their newer turns become memories again -- in the settings
#: store the cursor had already passed them. Its own statement, because the
#: reconcile pass makes sure of it on a database an older build left.
RECONCILE_STATE_DDL = """
CREATE TABLE IF NOT EXISTS memory_reconcile_state (
  id          INTEGER PRIMARY KEY CHECK (id = 1),
  state_json  TEXT NOT NULL,
  updated_at  REAL NOT NULL
);
"""

#: The canonical entity registry, keyed by ``(tenant_id, id)`` (Memory audit
#: M21, memory/entity_key.py): each tenant holds its own ``kazma`` and its own
#: ``user`` hub. A store made before then keeps ``id`` as its key until
#: ``scripts/memory_entity_key.py`` migrates it; every statement works on both.
ENTITIES_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS entities (
  id              TEXT NOT NULL,                             -- canonical slug (entity_resolution.slug)
  tenant_id       TEXT NOT NULL DEFAULT 'default',
  type            TEXT NOT NULL,                             -- person|project|tool|concept|location
  name            TEXT NOT NULL,                             -- display label
  aliases_json    TEXT DEFAULT '[]',
  is_high_stakes  INTEGER DEFAULT 0,                         -- 1 = quarantine before merge
  is_protected    INTEGER DEFAULT 0,                         -- 1 = operator-marked undeletable/unmergeable (F3)
  is_major        INTEGER DEFAULT 0,                         -- 1 = operator-marked major node (bigger + distinct color)
  metadata_json   TEXT DEFAULT '{}',
  PRIMARY KEY (tenant_id, id)
)"""

ENTITIES_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_entities_tenant_type ON entities(tenant_id, type)",
    # Name lookup for entity search (Phase 3 perf -- LIKE fallback path).
    "CREATE INDEX IF NOT EXISTS idx_entities_tenant_name ON entities(tenant_id, name)",
    # An id across tenants (the install's view, entity_key.entity_owner): the
    # key leads with the tenant.
    "CREATE INDEX IF NOT EXISTS idx_entities_id ON entities(id)",
)

#: Quarantine merge ledger -- full audit trail of every identity decision. Its
#: entities are its own tenant's: the key above.
ENTITY_MERGES_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS entity_merges (
  id                TEXT PRIMARY KEY,
  tenant_id         TEXT NOT NULL DEFAULT 'default',
  source_entity_id  TEXT NOT NULL,
  target_entity_id  TEXT NOT NULL,
  status            TEXT NOT NULL DEFAULT 'pending',         -- pending|approved|rejected|auto_merged
  merge_tier        TEXT NOT NULL,                           -- tier1_exact|tier2_vector|tier3_llm
  confidence        REAL NOT NULL,
  requested_at      REAL NOT NULL,
  resolved_at       REAL,
  metadata_json     TEXT DEFAULT '{}',
  FOREIGN KEY (tenant_id, source_entity_id) REFERENCES entities(tenant_id, id),
  FOREIGN KEY (tenant_id, target_entity_id) REFERENCES entities(tenant_id, id)
)"""

ENTITY_MERGES_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_entity_merges_status ON entity_merges(tenant_id, status)",
)

PRIMARY_DDL = """
-- Bi-temporal belief graph.
-- Tracks real-world validity time (valid_from/valid_until) separately from
-- system ingestion time (ingested_at/invalidated_at). Functional predicates
-- are single-valued: an incoming mutation supersedes the prior active row
-- via supersedes_id. Set-valued predicates append; state predicates log a
-- transition. See belief_mutation.py for the mutation rules.
CREATE TABLE IF NOT EXISTS beliefs (
  id                      TEXT PRIMARY KEY,
  tenant_id               TEXT NOT NULL DEFAULT 'default',
  agent_id                TEXT NOT NULL DEFAULT 'kazma_core',
  visibility              TEXT NOT NULL DEFAULT 'private',   -- private|swarm_shared|global

  subject                 TEXT NOT NULL,                     -- canonical entity slug
  predicate               TEXT NOT NULL,
  predicate_type          TEXT NOT NULL,                     -- functional|set|state
  object                  TEXT NOT NULL,                     -- fact payload

  confidence              REAL NOT NULL DEFAULT 0.5,         -- 0.0..1.0 (LLM certainty)
  structural_importance   INTEGER DEFAULT 1,                 -- 1..5
  source_trust_weight     REAL NOT NULL DEFAULT 1.0,         -- user=1.0 tool=0.85 llm=0.60

  -- Bi-temporal timestamps (Unix epoch seconds)
  valid_from              REAL NOT NULL,
  valid_until             REAL,                              -- NULL = currently valid
  ingested_at             REAL NOT NULL,
  invalidated_at          REAL,                              -- system invalidation ts

  supersedes_id           TEXT,                              -- replaced belief pointer
  source_session          TEXT,                              -- nullable (resolution #3)
  source_turn             INTEGER,                           -- nullable (resolution #3)
  extraction_method       TEXT NOT NULL DEFAULT 'llm_inferred',  -- memory.provenance: user_explicit|user_stated|system_tool|agent_asserted|llm_inferred
  embedding_model_version TEXT DEFAULT '%s',
  metadata_json           TEXT DEFAULT '{}',

  FOREIGN KEY (supersedes_id) REFERENCES beliefs(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_beliefs_active
  ON beliefs(tenant_id, subject, predicate)
  WHERE valid_until IS NULL AND invalidated_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_beliefs_temporal
  ON beliefs(subject, valid_from, valid_until);

CREATE INDEX IF NOT EXISTS idx_beliefs_tenant_predicate
  ON beliefs(tenant_id, predicate, valid_until);

-- Covering indexes for entity belief_count / degree (Phase 3 perf). The
-- operator /memory page computes these per-row via correlated subqueries;
-- these partial indexes let the count queries scan only active rows scoped
-- by tenant + endpoint (subject or object) instead of the full table.
CREATE INDEX IF NOT EXISTS idx_beliefs_active_obj
  ON beliefs(tenant_id, object)
  WHERE valid_until IS NULL AND invalidated_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_beliefs_active_subj
  ON beliefs(tenant_id, subject)
  WHERE valid_until IS NULL AND invalidated_at IS NULL;

-- Tiered episodic memory.
CREATE TABLE IF NOT EXISTS episodes (
  id                      TEXT PRIMARY KEY,
  tenant_id               TEXT NOT NULL DEFAULT 'default',
  session_id              TEXT NOT NULL,
  turn_number             INTEGER NOT NULL,

  user_text               TEXT,
  assistant_text          TEXT,
  summary_text            TEXT,                              -- compacted summary (post-consolidation)

  tier                    TEXT NOT NULL DEFAULT 'episodic',  -- working|episodic|recall|archived
  structural_importance   INTEGER DEFAULT 1,                 -- 1..5
  access_count            INTEGER DEFAULT 0,
  last_accessed           REAL,
  created_at              REAL NOT NULL,
  expires_at              REAL,                              -- per-tier TTL
  embedding_model_version TEXT DEFAULT '%s',
  metadata_json           TEXT DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_episodes_tier_expires
  ON episodes(tenant_id, tier, expires_at);

CREATE INDEX IF NOT EXISTS idx_episodes_session_turn
  ON episodes(session_id, turn_number);

%s
%s
-- Quarantine ledger archive — entity DELETE used to DROP merge rows (FK),
-- wiping the identity-decision trail. Rows land here first (M-14).
CREATE TABLE IF NOT EXISTS entity_merges_archive (
  id                TEXT PRIMARY KEY,
  tenant_id         TEXT NOT NULL DEFAULT 'default',
  source_entity_id  TEXT NOT NULL,
  target_entity_id  TEXT NOT NULL,
  status            TEXT NOT NULL,
  merge_tier        TEXT NOT NULL,
  confidence        REAL NOT NULL,
  requested_at      REAL NOT NULL,
  resolved_at       REAL,
  metadata_json     TEXT DEFAULT '{}',
  archived_at       REAL NOT NULL,
  archive_reason    TEXT NOT NULL DEFAULT 'entity_delete'
);

CREATE INDEX IF NOT EXISTS idx_entity_merges_archive_tenant
  ON entity_merges_archive(tenant_id, archived_at);

-- The forget ledger (memory/forget.py, plan U1): turns the user took back
-- and chats kept out of memory. The chat store still holds those
-- conversations, so every writer that rebuilds memory from it reads this.
-- turn_number 0 with an empty question_sha is the whole chat. A chat has two
-- keys (its session id and its thread id), and a row is written for each.
-- turn_uid names the turn (agent/turn_identity.py, 2026-12): two turns of one
-- chat may share a number and a question, never an id; '' for a turn from
-- before ids, named by its question.
CREATE TABLE IF NOT EXISTS memory_forgotten (
  tenant_id     TEXT NOT NULL DEFAULT 'default',
  session_key   TEXT NOT NULL,
  turn_number   INTEGER NOT NULL DEFAULT 0,
  question_sha  TEXT NOT NULL DEFAULT '',
  episode_id    TEXT,
  forgotten_at  REAL NOT NULL,
  turn_uid      TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (tenant_id, session_key, turn_number, question_sha, turn_uid)
);

-- What a forget by text forgot from a turn it kept (memory/forget.py
-- fact_kept_out): the turn held the words in a form the person did not
-- choose, so it stays, and no writer may learn a fact holding a chosen form
-- from it again. Never a forgotten turn: the ledger above is, and every
-- reader of it would forget the kept turn's other facts. fact_key marks a
-- chosen form (forget_by_text.form_mark: an id's salted hash, or the number
-- and hash of a text form's words), never the words; turn_uid the kept
-- turn's id (agent/turn_identity.py, 2026-12), which names it whatever
-- number a writer counts; question_sha the turn's question then, for a
-- keep-out from before ids (a turn number reused after an undo is another
-- turn).
CREATE TABLE IF NOT EXISTS memory_fact_keepouts (
  tenant_id     TEXT NOT NULL DEFAULT 'default',
  session_key   TEXT NOT NULL,
  turn_number   INTEGER NOT NULL,
  fact_key      TEXT NOT NULL,
  forgotten_at  REAL NOT NULL,
  question_sha  TEXT NOT NULL DEFAULT '',
  turn_uid      TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (tenant_id, session_key, turn_number, fact_key, turn_uid)
);

-- Which entries of the forget journal (memory_forget_journal.db, outside
-- this file) this database has applied (memory/forget_journal.py, Memory
-- audits M08/M10). It lives HERE on purpose: a restored older copy of this
-- file lacks the marks of the forgets made since, and they are applied again.
CREATE TABLE IF NOT EXISTS memory_forget_applied (
  seq         INTEGER PRIMARY KEY,
  applied_at  REAL NOT NULL
);

-- "About me" (plan C1, memory/profile.py): what the user wants Kazma to know
-- about them, in their own words, shown to the model on every call. One row
-- per tenant; an empty text removes it.
CREATE TABLE IF NOT EXISTS memory_profile (
  tenant_id   TEXT PRIMARY KEY,
  about       TEXT NOT NULL,
  updated_at  REAL NOT NULL
);

-- "About me" of each member of a shared space (Spaces S1-11, N31): one text
-- per member per space, shown only in that member's own turns and edited
-- only by them. A personal space keeps memory_profile.
CREATE TABLE IF NOT EXISTS memory_member_profile (
  tenant_id   TEXT NOT NULL,
  account     TEXT NOT NULL,
  about       TEXT NOT NULL,
  updated_at  REAL NOT NULL,
  PRIMARY KEY (tenant_id, account)
);

-- The user's answers to the About-me lines Kazma suggests from facts they
-- stated (memory/profile_suggestions.py, the memory framework audit's F13,
-- decision 10): added or dismissed, kept by the fact's id -- no value is
-- stored. account is '' in a personal space, the member in a shared one.
CREATE TABLE IF NOT EXISTS memory_profile_suggestions (
  tenant_id   TEXT NOT NULL DEFAULT 'default',
  account     TEXT NOT NULL DEFAULT '',
  belief_id   TEXT NOT NULL,
  decision    TEXT NOT NULL,
  decided_at  REAL NOT NULL,
  PRIMARY KEY (tenant_id, account, belief_id)
);

-- Weekly topic summaries (plan C2, topic_summaries.py): what one week of
-- conversations said about one topic, written by the model from those turns.
-- Derived memory: memory_summary_sources names the turns, and forgetting one
-- empties the summary (status 'rebuild') until it is written without it.
-- status: active | rebuild | retired | forgotten (a tombstone, never rewritten).
CREATE TABLE IF NOT EXISTS memory_summaries (
  id                      TEXT PRIMARY KEY,
  tenant_id               TEXT NOT NULL DEFAULT 'default',
  period_key              TEXT NOT NULL,
  period_start            REAL NOT NULL,
  period_end              REAL NOT NULL,
  title                   TEXT NOT NULL DEFAULT '',
  summary_text            TEXT NOT NULL DEFAULT '',
  status                  TEXT NOT NULL DEFAULT 'active',
  turn_count              INTEGER NOT NULL DEFAULT 0,
  chat_count              INTEGER NOT NULL DEFAULT 0,
  first_turn_at           REAL,
  last_turn_at            REAL,
  model                   TEXT,
  created_at              REAL NOT NULL,
  updated_at              REAL NOT NULL,
  queued_at               REAL,
  embedding               BLOB,
  embedding_model_version TEXT,
  metadata_json           TEXT DEFAULT '{}',
  -- week | month | project: a roll-up above the weekly summaries
  -- (topic_rollups.py, the memory framework audit's F13).
  level                   TEXT NOT NULL DEFAULT 'week'
);
CREATE INDEX IF NOT EXISTS idx_memory_summaries_tenant
  ON memory_summaries(tenant_id, status, period_start);

-- The weekly summaries a month or project roll-up was written from
-- (topic_rollups.py): forgetting, retiring or emptying one empties the
-- roll-up until it is written again without it.
CREATE TABLE IF NOT EXISTS memory_summary_parts (
  rollup_id   TEXT NOT NULL,
  part_id     TEXT NOT NULL,
  PRIMARY KEY (rollup_id, part_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_summary_parts_part
  ON memory_summary_parts(part_id);

CREATE TABLE IF NOT EXISTS memory_summary_sources (
  summary_id  TEXT NOT NULL,
  episode_id  TEXT NOT NULL,
  PRIMARY KEY (summary_id, episode_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_summary_sources_episode
  ON memory_summary_sources(episode_id);

-- What changed in the user's facts, and what waits for the user
-- (memory/changes.py, the memory framework audit's F1). kind: update (a fact
-- the user stated was replaced; Undo reopens it) | pending (a refused
-- correction the user confirms or dismisses). state: open | confirmed |
-- dismissed | undone | superseded | expired. Forget takes a row with the
-- fact or the turn it names.
CREATE TABLE IF NOT EXISTS memory_changes (
  id              TEXT PRIMARY KEY,
  tenant_id       TEXT NOT NULL DEFAULT 'default',
  kind            TEXT NOT NULL,
  state           TEXT NOT NULL DEFAULT 'open',
  subject         TEXT NOT NULL,
  predicate       TEXT NOT NULL,
  old_belief_id   TEXT,
  old_value       TEXT NOT NULL DEFAULT '',
  new_belief_id   TEXT,
  new_value       TEXT NOT NULL DEFAULT '',
  source_session  TEXT,
  source_turn     INTEGER,
  created_at      REAL NOT NULL,
  decided_at      REAL,
  decided_by      TEXT,
  noted_at        REAL,
  also_closed     TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_memory_changes_tenant
  ON memory_changes(tenant_id, state, created_at);

-- The memory tidy-up's proposals and the person's rejections
-- (memory/tidy_store.py). kind: type | major | link | merge | retire |
-- forget. state: open | accepted | rejected | applied | failed | stale.
-- Ids and the model's one-line reason, never a fact's text; every journaled
-- forget drops its space's open ones (tidy_store.drop_after_forget). A
-- rejection is a salted hash, never text.
CREATE TABLE IF NOT EXISTS memory_tidy_proposals (
  id          TEXT PRIMARY KEY,
  tenant_id   TEXT NOT NULL DEFAULT 'default',
  run_id      TEXT NOT NULL,
  kind        TEXT NOT NULL,
  state       TEXT NOT NULL DEFAULT 'open',
  fingerprint TEXT NOT NULL,
  entity_id   TEXT NOT NULL DEFAULT '',
  target      TEXT NOT NULL DEFAULT '',
  predicate   TEXT NOT NULL DEFAULT '',
  fact_ids    TEXT NOT NULL DEFAULT '[]',
  reason      TEXT NOT NULL DEFAULT '',
  source      TEXT NOT NULL DEFAULT 'model',
  sensitive   INTEGER NOT NULL DEFAULT 0,
  created_at  REAL NOT NULL,
  decided_at  REAL,
  decided_by  TEXT NOT NULL DEFAULT '',
  applied_at  REAL,
  outcome     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_memory_tidy_proposals_tenant
  ON memory_tidy_proposals(tenant_id, state, kind);
CREATE TABLE IF NOT EXISTS memory_tidy_rejections (
  tenant_id   TEXT NOT NULL DEFAULT 'default',
  fingerprint TEXT NOT NULL,
  rejected_at REAL NOT NULL,
  PRIMARY KEY (tenant_id, fingerprint)
);

-- One row per tenant and week the summaries were queued for.
-- status: queued | done | failed (queued too many times without finishing).
CREATE TABLE IF NOT EXISTS memory_summary_periods (
  tenant_id     TEXT NOT NULL DEFAULT 'default',
  period_key    TEXT NOT NULL,
  period_start  REAL NOT NULL,
  period_end    REAL NOT NULL,
  status        TEXT NOT NULL DEFAULT 'queued',
  queued_at     REAL,
  finished_at   REAL,
  attempts      INTEGER NOT NULL DEFAULT 0,
  turns         INTEGER NOT NULL DEFAULT 0,
  summaries     INTEGER NOT NULL DEFAULT 0,
  detail_json   TEXT DEFAULT '{}',
  PRIMARY KEY (tenant_id, period_key)
);

-- Graph groupings — operator-defined VIEW-ONLY associations for the /memory
-- canvas. Lets the operator cluster nodes (e.g. "kazma_app belongs under
-- kazma") and tier them (main/major/sub/leaf) for tree layout + per-tier
-- colors WITHOUT mutating beliefs. recall/extraction NEVER read this table;
-- it is purely advisory for the operator graph. See
-- docs/plans/MEMORY_GRAPH_GROUPING_PLAN.md.
CREATE TABLE IF NOT EXISTS graph_associations (
  id            TEXT PRIMARY KEY,                       -- assoc_<uuid>
  tenant_id     TEXT NOT NULL DEFAULT 'default',
  group_root    TEXT NOT NULL,                          -- parent node id (entity id or virtual-fact text)
  member        TEXT NOT NULL,                          -- grouped node id
  member_tier   INTEGER DEFAULT 1,                      -- 0=main(hub),1=major,2=sub,3=leaf
  label         TEXT,                                   -- optional operator note
  created_at    REAL NOT NULL,
  created_by    TEXT DEFAULT 'operator',
  metadata_json TEXT DEFAULT '{}',
  UNIQUE(tenant_id, group_root, member)
);
CREATE INDEX IF NOT EXISTS idx_graph_assoc_root
  ON graph_associations(tenant_id, group_root);
CREATE INDEX IF NOT EXISTS idx_graph_assoc_member
  ON graph_associations(tenant_id, member);

-- Procedural memory — parametric action DAGs learned from tool execution.
CREATE TABLE IF NOT EXISTS procedural_dags (
  id                      TEXT PRIMARY KEY,
  tenant_id               TEXT NOT NULL DEFAULT 'default',
  name                    TEXT NOT NULL,
  description             TEXT NOT NULL,

  precond_signature_hash  TEXT NOT NULL,                     -- SHA256 of canonical precondition AST
  preconditions_json      TEXT NOT NULL,
  dag_steps_json          TEXT NOT NULL,                     -- parametric steps with $SLOT
  postconditions_json     TEXT NOT NULL,

  success_count           INTEGER DEFAULT 0,
  total_trials            INTEGER DEFAULT 0,
  confidence_score        REAL DEFAULT 0.5,                  -- Laplace smoothed C(d)=(S+1)/(N+2)
  status                  TEXT NOT NULL DEFAULT 'active',    -- active|quarantine|retired

  created_at              REAL NOT NULL,
  last_executed           REAL,
  metadata_json           TEXT DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_procedural_hash
  ON procedural_dags(tenant_id, precond_signature_hash);

-- Cold storage for superseded beliefs older than the archive threshold.
CREATE TABLE IF NOT EXISTS beliefs_archive (
  id                  TEXT PRIMARY KEY,
  tenant_id           TEXT NOT NULL,
  original_belief_json TEXT NOT NULL,
  archived_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_beliefs_archive_tenant
  ON beliefs_archive(tenant_id, archived_at);
""" % (
    _DEFAULT_EMBEDDING_MODEL,
    _DEFAULT_EMBEDDING_MODEL,
    ENTITIES_TABLE_DDL + ";\n" + ";\n".join(ENTITIES_INDEX_DDL) + ";\n",
    ENTITY_MERGES_TABLE_DDL + ";\n" + ";\n".join(ENTITY_MERGES_INDEX_DDL) + ";\n",
)


# ── Operational DDL (memory_ops.db) ───────────────────────────────────────

OPS_DDL = """
-- Durable task queue — replaces volatile in-memory loop.create_task dispatch.
-- Survives crashes: pending rows are reclaimed on worker restart.
CREATE TABLE IF NOT EXISTS memory_task_queue (
  id            TEXT PRIMARY KEY,
  task_type     TEXT NOT NULL,                               -- micro_consolidation|entity_merge|macro_sleep
  payload_json  TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending',             -- pending|processing|completed|failed
  attempts      INTEGER DEFAULT 0,
  max_attempts  INTEGER DEFAULT 3,
  created_at    REAL NOT NULL,
  updated_at    REAL NOT NULL,
  error_log     TEXT,
  -- Lease heartbeat (durability fix): per-claim token; a reclaim rotates it
  -- so a stale handler's late ack is rejected. NULL when not processing.
  lease_token   TEXT,
  -- When a failed task may run again (backoff, Memory audit M12). NULL = now.
  next_attempt_at REAL
);

CREATE INDEX IF NOT EXISTS idx_task_pending
  ON memory_task_queue(status, created_at) WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_mem_queue_status_updated
  ON memory_task_queue(status, updated_at);

-- Immutable memory audit log — every belief mutation, merge, decay, promote.
CREATE TABLE IF NOT EXISTS memory_audit_log (
  id                  TEXT PRIMARY KEY,
  tenant_id           TEXT NOT NULL DEFAULT 'default',
  timestamp           REAL NOT NULL,
  event_type          TEXT NOT NULL,                         -- supersede|transition|merge|quarantine|decay|promote
  target_table        TEXT NOT NULL,
  target_id           TEXT NOT NULL,
  actor               TEXT NOT NULL,                         -- post_turn_worker|macro_sleep_job|user_override
  reason              TEXT NOT NULL,
  state_before_json   TEXT,
  state_after_json    TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_tenant_time
  ON memory_audit_log(tenant_id, timestamp);

CREATE INDEX IF NOT EXISTS idx_audit_event_type
  ON memory_audit_log(event_type, timestamp);

-- What recall showed each turn (the memory framework audit's F14, part H;
-- memory/recall_records.py): the ids shown, never their text; whether it was
-- empty, degraded or failed; how long it took; whether the answer used what
-- was shown (NULL until the turn ends, or when nothing was shown).
CREATE TABLE IF NOT EXISTS memory_recall_records (
  turn_key    TEXT PRIMARY KEY,
  tenant_id   TEXT NOT NULL,
  asker       TEXT NOT NULL DEFAULT '',
  at          REAL NOT NULL,
  shown_json  TEXT NOT NULL DEFAULT '{}',
  shown_count INTEGER NOT NULL DEFAULT 0,
  empty       INTEGER NOT NULL DEFAULT 0,
  degraded    TEXT NOT NULL DEFAULT '',
  failed      INTEGER NOT NULL DEFAULT 0,
  latency_ms  INTEGER NOT NULL DEFAULT 0,
  used        INTEGER
);

CREATE INDEX IF NOT EXISTS idx_recall_records_tenant_at
  ON memory_recall_records(tenant_id, at);

CREATE INDEX IF NOT EXISTS idx_recall_records_at
  ON memory_recall_records(at);

-- Each model deep pass's outcome (part H): when, and whether the model
-- answered. The extraction watch reads it (memory/quality_watch.py).
CREATE TABLE IF NOT EXISTS memory_deep_passes (
  at        REAL NOT NULL,
  tenant_id TEXT NOT NULL,
  ok        INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_deep_passes_at
  ON memory_deep_passes(at);

-- The memory tidy-up's runs (memory/tidy_store.py): work, beside the queue.
-- status: running | done | capped | cancelled | failed | outdated |
-- interrupted. Ids, counts, spend and a stop code.
CREATE TABLE IF NOT EXISTS memory_tidy_runs (
  id            TEXT PRIMARY KEY,
  tenant_id     TEXT NOT NULL DEFAULT 'default',
  asker         TEXT NOT NULL DEFAULT '',
  status        TEXT NOT NULL DEFAULT 'running',
  model         TEXT NOT NULL DEFAULT '',
  started_at    REAL NOT NULL,
  progress_at   REAL NOT NULL,
  ended_at      REAL,
  batches_done  INTEGER NOT NULL DEFAULT 0,
  batches_total INTEGER NOT NULL DEFAULT 0,
  calls         INTEGER NOT NULL DEFAULT 0,
  tokens        INTEGER NOT NULL DEFAULT 0,
  cost_usd      REAL NOT NULL DEFAULT 0,
  cost_known    INTEGER NOT NULL DEFAULT 1,
  max_tokens    INTEGER NOT NULL DEFAULT 0,
  max_cost_usd  REAL NOT NULL DEFAULT 0,
  proposed      INTEGER NOT NULL DEFAULT 0,
  cancel_asked  INTEGER NOT NULL DEFAULT 0,
  stop_reason   TEXT NOT NULL DEFAULT '',
  owner_pid     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_memory_tidy_runs_tenant
  ON memory_tidy_runs(tenant_id, started_at);

-- Memory's own incidents (part H): one row while a condition lasts, paged
-- once when it opens and once when it closes (memory/quality_watch.py).
CREATE TABLE IF NOT EXISTS memory_incidents (
  name       TEXT PRIMARY KEY,
  opened_at  REAL NOT NULL,
  paged      INTEGER NOT NULL DEFAULT 0,
  detail     TEXT NOT NULL DEFAULT ''
);
"""


# ── Schema initialization ─────────────────────────────────────────────────


_LEDGER_COLUMNS = "tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at"


def _ledger_keyed_by_turn_uid(conn: Any) -> None:
    """Give the forget ledger its turn id, in its primary key (2026-12).

    Two turns of one chat forgotten under the same number and question were
    one row (``INSERT OR IGNORE``): the second turn's id was never written,
    and a writer asking by id let it back in. A column added to the table
    could not join the key, so a ledger from before is rebuilt once, in one
    transaction, its rows kept as they were (``turn_uid`` ''). Another
    process that rebuilt it first is seen inside the transaction."""
    if "turn_uid" in {r[1] for r in conn.execute("PRAGMA table_info(memory_forgotten)")}:
        return
    conn.execute("BEGIN IMMEDIATE")
    committed = False
    try:
        if "turn_uid" not in {r[1] for r in conn.execute("PRAGMA table_info(memory_forgotten)")}:
            conn.execute("DROP TABLE IF EXISTS tmp_memory_forgotten")
            conn.execute(
                "CREATE TABLE tmp_memory_forgotten ("
                " tenant_id TEXT NOT NULL DEFAULT 'default', session_key TEXT NOT NULL,"
                " turn_number INTEGER NOT NULL DEFAULT 0, question_sha TEXT NOT NULL DEFAULT '',"
                " episode_id TEXT, forgotten_at REAL NOT NULL, turn_uid TEXT NOT NULL DEFAULT '',"
                " PRIMARY KEY (tenant_id, session_key, turn_number, question_sha, turn_uid))"
            )
            conn.execute(
                f"INSERT INTO tmp_memory_forgotten ({_LEDGER_COLUMNS}) "
                f"SELECT {_LEDGER_COLUMNS} FROM memory_forgotten"
            )
            conn.execute("DROP TABLE memory_forgotten")
            conn.execute("ALTER TABLE tmp_memory_forgotten RENAME TO memory_forgotten")
        conn.execute("COMMIT")
        committed = True
    finally:
        if not committed:
            conn.execute("ROLLBACK")


_KEEPOUT_COLUMNS = "tenant_id, session_key, turn_number, fact_key, forgotten_at, question_sha"


def _keepouts_keyed_by_turn_uid(conn: Any) -> None:
    """Give the fact keep-outs of a forget by text their turn's id, in their
    primary key (2026-12), as :func:`_ledger_keyed_by_turn_uid` did the
    ledger's: two turns of one chat under one number each keep their own
    forms out, and a writer asks by the id. An older table is rebuilt once,
    in one transaction, its rows kept as they were (``turn_uid`` '': the
    number and question rule holds them). Runs after the table has its
    ``question_sha``."""
    if "turn_uid" in {r[1] for r in conn.execute("PRAGMA table_info(memory_fact_keepouts)")}:
        return
    conn.execute("BEGIN IMMEDIATE")
    committed = False
    try:
        if "turn_uid" not in {r[1] for r in conn.execute("PRAGMA table_info(memory_fact_keepouts)")}:
            conn.execute("DROP TABLE IF EXISTS tmp_memory_fact_keepouts")
            conn.execute(
                "CREATE TABLE tmp_memory_fact_keepouts ("
                " tenant_id TEXT NOT NULL DEFAULT 'default', session_key TEXT NOT NULL,"
                " turn_number INTEGER NOT NULL, fact_key TEXT NOT NULL, forgotten_at REAL NOT NULL,"
                " question_sha TEXT NOT NULL DEFAULT '', turn_uid TEXT NOT NULL DEFAULT '',"
                " PRIMARY KEY (tenant_id, session_key, turn_number, fact_key, turn_uid))"
            )
            conn.execute(
                f"INSERT INTO tmp_memory_fact_keepouts ({_KEEPOUT_COLUMNS}) "
                f"SELECT {_KEEPOUT_COLUMNS} FROM memory_fact_keepouts"
            )
            conn.execute("DROP TABLE memory_fact_keepouts")
            conn.execute("ALTER TABLE tmp_memory_fact_keepouts RENAME TO memory_fact_keepouts")
        conn.execute("COMMIT")
        committed = True
    finally:
        if not committed:
            conn.execute("ROLLBACK")


def ensure_primary_schema(conn: Any) -> None:
    """Create all primary cognitive-state tables on a sync connection.

    Idempotent (``CREATE TABLE IF NOT EXISTS``). Applies WAL pragmas via
    the shared helper. Safe to call on every boot.
    """
    from kazma_core.config_store import apply_sqlite_pragmas

    apply_sqlite_pragmas(conn)
    conn.executescript(PRIMARY_DDL)
    conn.executescript(RECONCILE_STATE_DDL)
    _ledger_keyed_by_turn_uid(conn)
    # ── Idempotent column additions for embeddings ───────────────────
    # The VectorEngine reads episode embeddings from a dedicated BLOB
    # column (NOT metadata_json — bytes are not JSON-serializable and
    # stuffing them there was a latent bug). Added via ALTER so existing
    # DBs upgrade in place, matching the schema.py convention.
    add_missing_columns(conn, "episodes", (("embedding", "BLOB"),))
    # The user's other list entries an update closed with the replaced fact
    # (a JSON list of ids): an undo reopens them all (memory/changes.py).
    add_missing_columns(conn, "memory_changes", (("also_closed", "TEXT NOT NULL DEFAULT '[]'"),
                                                 # The id of the turn that made the change
                                                 # (agent/turn_identity.py, 2026-12): a forget
                                                 # of that turn takes it, whatever its number.
                                                 ("source_turn_uid", "TEXT NOT NULL DEFAULT ''")))
    # The kept turn's question, for a keep-out (forget.fact_kept_out), and
    # its id in the key (2026-12).
    add_missing_columns(conn, "memory_fact_keepouts", (("question_sha", "TEXT NOT NULL DEFAULT ''"),))
    _keepouts_keyed_by_turn_uid(conn)
    # Turn ids follow copies across chats. The old keys lead with the
    # session, so a lookup by space and id otherwise scans the whole space.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_forgotten_uid ON memory_forgotten(tenant_id, turn_uid)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_fact_keepouts_uid ON memory_fact_keepouts(tenant_id, turn_uid)")
    from kazma_core.memory.forget import _EPISODE_TURN_UID

    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_episodes_uid ON episodes(tenant_id, {_EPISODE_TURN_UID})")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_beliefs_uid ON beliefs(tenant_id, {_EPISODE_TURN_UID})")
    # A summary's level: week, or a month or project roll-up (topic_rollups).
    add_missing_columns(conn, "memory_summaries", (("level", "TEXT NOT NULL DEFAULT 'week'"),))
    add_missing_columns(
        conn,
        "beliefs",
        (
            ("embedding", "BLOB"),
            # Phase A: access accounting on beliefs (episodes already have these columns)
            ("access_count", "INTEGER DEFAULT 0"),
            ("last_accessed", "REAL"),
        ),
    )
    add_missing_columns(
        conn,
        "entities",
        (
            # The name's vector, stored once (Memory audit M18): tier-2
            # resolution queries the nearest instead of embedding every name.
            ("embedding", "BLOB"),
            ("embedding_model_version", "TEXT"),
            # Phase 3: materialized belief_count / graph_degree on entities so the
            # operator /memory page avoids per-row correlated subqueries. Sentinel
            # -1 = "not computed yet" (distinct from a genuine 0). Backfilled
            # below; maintained on write by entity_counts.recompute_entity_counts.
            ("belief_count", "INTEGER DEFAULT -1"),
            ("graph_degree", "INTEGER DEFAULT -1"),
            # F3: per-entity protection flag — operator-marked undeletable and
            # unmergeable-as-source. Extends the always-protected entities (the hub,
            # the agent, the owner's own names: memory/entity_protection.py) to
            # any entity the operator chooses.
            ("is_protected", "INTEGER DEFAULT 0"),
            # Major node flag: operator-marked important nodes (projects, hubs)
            # that render bigger + distinct color on the canvas.
            ("is_major", "INTEGER DEFAULT 0"),
        ),
    )
    # Phase B: real FTS5 indexes (MATCH + bm25) with LIKE fallback in recall.
    _ensure_fts5(conn)
    _ensure_mirror_outbox(conn)
    _ensure_graph_outbox(conn)
    # The approximate index meaning search narrows by past a size (part H,
    # F15): a code per vector, taken with it by triggers.
    from kazma_core.memory.vector_codes import ensure_codes_schema

    ensure_codes_schema(conn)
    # A memory's passages: vectors of what its own vector misses (the memory
    # plan's W5), taken with it by triggers.
    from kazma_core.memory.passages import ensure_passages_schema

    ensure_passages_schema(conn)
    # What the memory sweeps act on changed, or not (part H, F15): a pass
    # with nothing new reads nothing (memory/sweep_cursors.py).
    from kazma_core.memory.sweep_cursors import ensure_cursor_schema

    ensure_cursor_schema(conn)
    _refuse_rows_with_no_tenant(conn)
    # Phase 3: one-shot backfill of stale entity counts on first boot after
    # the columns are added (rows default to -1). Idempotent — only touches
    # rows still at the sentinel. Safe to re-run; cheap when nothing's stale.
    _backfill_entity_counts(conn)
    # 2026-10-13 (Memory audit M01): procedures recorded before then kept a
    # tool call's argument values; keep their names only.
    from kazma_core.memory.procedural import strip_argument_values

    strip_argument_values(conn)
    # FK enforcement must be set per-connection in SQLite, and outside a
    # transaction: inside one the pragma does nothing. A step above may have
    # written (the sweeps' change counter's first row, part H), so commit
    # first; a fresh database's connection had foreign keys off otherwise.
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    logger.debug("[schema_v2] primary schema ensured")


#: What the Postgres mirror holds of an episode and of a fact: a change to one
#: of these columns queues the row for the next mirror pass. Access counters,
#: vectors and the entity links are left out -- the mirror holds none of them.
_MIRRORED_EPISODE_COLUMNS = "tier, user_text, assistant_text, summary_text, metadata_json, structural_importance"
_MIRRORED_BELIEF_COLUMNS = ("subject, predicate, predicate_type, object, confidence, structural_importance, "
                            "source_trust_weight, valid_from, valid_until, invalidated_at, metadata_json")


#: What a memory route's tenant reads as when it cannot be worked out
#: (``kazma_ui.memory_api._memory_tenant_id``): reads then match nothing.
NO_TENANT = "__unscoped__"


def _refuse_rows_with_no_tenant(conn: Any) -> None:
    """No row is ever written under :data:`NO_TENANT` (Spaces S1-09).

    A route whose tenant cannot be worked out reads under the sentinel and
    finds nothing. Its writes used to go ahead under it: About me, a link or
    a grouping saved for a tenant no one is. A trigger on every table with a
    ``tenant_id`` column refuses the insert (and a change of tenant to it),
    whoever writes. Idempotent.
    """
    tables = [
        str(r[0]) for r in conn.execute(
            "SELECT m.name FROM sqlite_master m JOIN pragma_table_info(m.name) c "
            "WHERE m.type = 'table' AND c.name = 'tenant_id' AND m.sql NOT LIKE 'CREATE VIRTUAL%'")
    ]
    for table in tables:
        for when, event in (("insert", "INSERT"), ("retenant", "UPDATE OF tenant_id")):
            conn.execute(
                f"CREATE TRIGGER IF NOT EXISTS kazma_no_tenant_{when}_{table} BEFORE {event} ON {table} "  # nosec B608 - table names come from this database's own schema; the sentinel is a constant
                f"WHEN NEW.tenant_id = '{NO_TENANT}' "
                "BEGIN SELECT RAISE(ABORT, 'memory: no tenant is bound to this write'); END")


def _ensure_mirror_outbox(conn: Any) -> None:
    """The change outbox the mirror sync drains (Memory audit M31).

    Every 15 minutes the sync read every local memory's full text and every
    mirror digest, and pushed each row on a connection of its own. Triggers
    now name each episode or fact written, or changed in a column the mirror
    holds, in ``memory_mirror_outbox`` -- in the same transaction as the
    change, so no write is missed -- and the sync pushes those; a full
    comparison runs once in ``memory.v2.mirror_verify_hours``. A deleted fact
    is queued too (the mirror's copy is removed, as ``remirror_belief_by_id``
    does); a deleted episode is not (the mirror keeps it, as before). The
    sync empties the outbox on an install with no mirror.
    """
    conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS memory_mirror_outbox (
          seq       INTEGER PRIMARY KEY AUTOINCREMENT,
          kind      TEXT NOT NULL,
          row_id    TEXT NOT NULL,
          attempts  INTEGER NOT NULL DEFAULT 0
        );
        CREATE TRIGGER IF NOT EXISTS episodes_mirror_ai AFTER INSERT ON episodes BEGIN
          INSERT INTO memory_mirror_outbox(kind, row_id) VALUES ('episode', new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS episodes_mirror_au
          AFTER UPDATE OF {_MIRRORED_EPISODE_COLUMNS} ON episodes BEGIN
          INSERT INTO memory_mirror_outbox(kind, row_id) VALUES ('episode', new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS beliefs_mirror_ai AFTER INSERT ON beliefs BEGIN
          INSERT INTO memory_mirror_outbox(kind, row_id) VALUES ('belief', new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS beliefs_mirror_au
          AFTER UPDATE OF {_MIRRORED_BELIEF_COLUMNS} ON beliefs BEGIN
          INSERT INTO memory_mirror_outbox(kind, row_id) VALUES ('belief', new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS beliefs_mirror_ad AFTER DELETE ON beliefs BEGIN
          INSERT INTO memory_mirror_outbox(kind, row_id) VALUES ('belief', old.id);
        END;
    """)


#: What a fact's edge in the Neo4j copy depends on (``graph_sync``): a change
#: to one of these columns queues the fact for the next graph sync pass.
GRAPH_EDGE_COLUMNS = ("subject", "predicate", "object", "confidence", "valid_until", "invalidated_at",
                      "tenant_id")


def _ensure_graph_outbox(conn: Any) -> None:
    """The change queue the graph sync drains (2026-11-13, ``graph_sync``).

    The dual-write to Neo4j is best effort: a fact written, invalidated,
    forgotten or deleted while Neo4j was down never reached it. Triggers name
    each fact written, changed in a column its edge depends on, or deleted, in
    ``memory_graph_outbox`` -- in the same transaction as the change, so no
    write is missed -- and each graph sync pass brings those facts' edges in
    step. The sync empties it on an install whose graph store is not Neo4j.
    """
    changed = " OR ".join(f"old.{c} IS NOT new.{c}" for c in GRAPH_EDGE_COLUMNS)
    conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS memory_graph_outbox (
          seq        INTEGER PRIMARY KEY AUTOINCREMENT,
          belief_id  TEXT NOT NULL,
          tenant_id  TEXT NOT NULL,
          attempts   INTEGER NOT NULL DEFAULT 0
        );
        CREATE TRIGGER IF NOT EXISTS beliefs_graph_ai AFTER INSERT ON beliefs BEGIN
          INSERT INTO memory_graph_outbox(belief_id, tenant_id)
            VALUES (new.id, COALESCE(new.tenant_id, 'default'));
        END;
        CREATE TRIGGER IF NOT EXISTS beliefs_graph_au
          AFTER UPDATE OF {", ".join(GRAPH_EDGE_COLUMNS)} ON beliefs WHEN {changed} BEGIN
          INSERT INTO memory_graph_outbox(belief_id, tenant_id)
            VALUES (new.id, COALESCE(new.tenant_id, 'default'));
          INSERT INTO memory_graph_outbox(belief_id, tenant_id)
            SELECT old.id, COALESCE(old.tenant_id, 'default') WHERE old.tenant_id IS NOT new.tenant_id;
        END;
        CREATE TRIGGER IF NOT EXISTS beliefs_graph_ad AFTER DELETE ON beliefs BEGIN
          INSERT INTO memory_graph_outbox(belief_id, tenant_id)
            VALUES (old.id, COALESCE(old.tenant_id, 'default'));
        END;
    """)


def _backfill_entity_counts(conn: Any) -> None:
    """Compute belief_count/graph_degree for rows still at the -1 sentinel.

    Runs once per DB on first boot after the Phase 3 columns are added. The
    per-entity subqueries are the same shape the read path falls back to when
    a count is stale; with the Phase 3 partial indexes (idx_beliefs_active_*)
    these are index scans over active rows only. Best-effort: never raises.
    """
    try:
        stale = conn.execute(
            "SELECT COUNT(*) FROM entities WHERE belief_count = -1"
        ).fetchone()[0]
        if not stale:
            return
        logger.info("[schema_v2] backfilling %d stale entity counts", stale)
        from kazma_core.memory.entity_counts import recompute_entity_counts

        stale: dict[str, list[str]] = {}
        for tenant, eid in conn.execute(
            "SELECT tenant_id, id FROM entities WHERE belief_count = -1 LIMIT 5000"
        ).fetchall():
            stale.setdefault(space_of_record(tenant), []).append(str(eid))
        # Recompute in batches to bound transaction size on large memories.
        for tenant, stale_ids in stale.items():
            for i in range(0, len(stale_ids), 500):
                recompute_entity_counts(conn, stale_ids[i : i + 500], tenant_id=tenant)
        conn.commit()
    except Exception:
        logger.debug("[schema_v2] entity count backfill skipped", exc_info=True)


def _ensure_fts5(conn: Any) -> None:
    """Create episodes_fts + beliefs_fts + entities_fts and keep them in sync.

    External-content FTS5 over ``episodes`` / ``beliefs`` / ``entities`` so
    lexical search uses ``MATCH`` + ``bm25()`` instead of multi-term ``LIKE``.
    Idempotent. On first create (or empty index with existing rows) runs a
    rebuild. ``entities_fts`` indexes name + type + aliases_json so the
    operator entity search matches display names AND aliases (the JSON array
    string tokenizes to its members under unicode61).
    """
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                user_text,
                assistant_text,
                summary_text,
                content='episodes',
                content_rowid='rowid',
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS beliefs_fts USING fts5(
                subject,
                predicate,
                object,
                content='beliefs',
                content_rowid='rowid',
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
                name,
                type,
                aliases_json,
                content='entities',
                content_rowid='rowid',
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
    except Exception:
        logger.debug("[schema_v2] FTS5 create failed (engine may lack fts5)", exc_info=True)
        return

    # The update triggers fire only when an INDEXED column changes. They used
    # to fire on any column, so every recall's access bump, every archive
    # move and every re-embed deleted and re-inserted those rows' index
    # entries (Stage 2 S5). CREATE ... IF NOT EXISTS never replaces a trigger,
    # so an install still carrying the any-column form gets it dropped here
    # and recreated below.
    for name in ("episodes_fts_au", "beliefs_fts_au", "entities_fts_au"):
        try:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
            ).fetchone()
            if row and " UPDATE OF " not in " ".join(str(row[0] or "").upper().split()):
                conn.execute(f"DROP TRIGGER {name}")
                logger.info("[schema_v2] %s now fires only on indexed columns", name)
        except Exception:
            logger.debug("[schema_v2] trigger upgrade check failed for %s", name, exc_info=True)

    # Sync triggers — external content tables require explicit maintainence.
    for sql in (
        """
        CREATE TRIGGER IF NOT EXISTS episodes_fts_ai AFTER INSERT ON episodes BEGIN
          INSERT INTO episodes_fts(rowid, user_text, assistant_text, summary_text)
          VALUES (new.rowid, new.user_text, new.assistant_text, new.summary_text);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS episodes_fts_ad AFTER DELETE ON episodes BEGIN
          INSERT INTO episodes_fts(episodes_fts, rowid, user_text, assistant_text, summary_text)
          VALUES ('delete', old.rowid, old.user_text, old.assistant_text, old.summary_text);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS episodes_fts_au
        AFTER UPDATE OF user_text, assistant_text, summary_text ON episodes BEGIN
          INSERT INTO episodes_fts(episodes_fts, rowid, user_text, assistant_text, summary_text)
          VALUES ('delete', old.rowid, old.user_text, old.assistant_text, old.summary_text);
          INSERT INTO episodes_fts(rowid, user_text, assistant_text, summary_text)
          VALUES (new.rowid, new.user_text, new.assistant_text, new.summary_text);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS beliefs_fts_ai AFTER INSERT ON beliefs BEGIN
          INSERT INTO beliefs_fts(rowid, subject, predicate, object)
          VALUES (new.rowid, new.subject, new.predicate, new.object);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS beliefs_fts_ad AFTER DELETE ON beliefs BEGIN
          INSERT INTO beliefs_fts(beliefs_fts, rowid, subject, predicate, object)
          VALUES ('delete', old.rowid, old.subject, old.predicate, old.object);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS beliefs_fts_au
        AFTER UPDATE OF subject, predicate, object ON beliefs BEGIN
          INSERT INTO beliefs_fts(beliefs_fts, rowid, subject, predicate, object)
          VALUES ('delete', old.rowid, old.subject, old.predicate, old.object);
          INSERT INTO beliefs_fts(rowid, subject, predicate, object)
          VALUES (new.rowid, new.subject, new.predicate, new.object);
        END
        """,
        # entities: aliases_json is indexed as an FTS column so the JSON array
        # string tokenizes to its members (e.g. ["Mubder","You"] → mubder, you).
        """
        CREATE TRIGGER IF NOT EXISTS entities_fts_ai AFTER INSERT ON entities BEGIN
          INSERT INTO entities_fts(rowid, name, type, aliases_json)
          VALUES (new.rowid, new.name, new.type, new.aliases_json);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS entities_fts_ad AFTER DELETE ON entities BEGIN
          INSERT INTO entities_fts(entities_fts, rowid, name, type, aliases_json)
          VALUES ('delete', old.rowid, old.name, old.type, old.aliases_json);
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS entities_fts_au
        AFTER UPDATE OF name, type, aliases_json ON entities BEGIN
          INSERT INTO entities_fts(entities_fts, rowid, name, type, aliases_json)
          VALUES ('delete', old.rowid, old.name, old.type, old.aliases_json);
          INSERT INTO entities_fts(rowid, name, type, aliases_json)
          VALUES (new.rowid, new.name, new.type, new.aliases_json);
        END
        """,
    ):
        try:
            conn.execute(sql)
        except Exception:
            logger.debug("[schema_v2] FTS trigger create failed", exc_info=True)

    # Rebuild when index is empty but base table has rows (upgrade path).
    # Empty-index upgrade path only. Partial desync (some rows indexed,
    # others not) is M-10 — `fts_health.fts_drift_check` on the 6h sweep.
    # COUNT(*) on the FTS virtual table follows the content table, so we
    # read ``*_docsize`` (the indexed-rowid shadow) when present.
    def _fts_n(name: str) -> int:
        try:
            return int(conn.execute(f"SELECT COUNT(*) FROM {name}_docsize").fetchone()[0])
        except Exception:
            return int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])

    try:
        ep_n = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
        if ep_n and not _fts_n("episodes_fts"):
            conn.execute("INSERT INTO episodes_fts(episodes_fts) VALUES('rebuild')")
            logger.info("[schema_v2] rebuilt episodes_fts (%d rows)", ep_n)
    except Exception:
        logger.debug("[schema_v2] episodes_fts rebuild skipped", exc_info=True)
    try:
        bel_n = conn.execute("SELECT COUNT(*) FROM beliefs").fetchone()[0]
        if bel_n and not _fts_n("beliefs_fts"):
            conn.execute("INSERT INTO beliefs_fts(beliefs_fts) VALUES('rebuild')")
            logger.info("[schema_v2] rebuilt beliefs_fts (%d rows)", bel_n)
    except Exception:
        logger.debug("[schema_v2] beliefs_fts rebuild skipped", exc_info=True)
    try:
        ent_n = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        if ent_n and not _fts_n("entities_fts"):
            conn.execute("INSERT INTO entities_fts(entities_fts) VALUES('rebuild')")
            logger.info("[schema_v2] rebuilt entities_fts (%d rows)", ent_n)
    except Exception:
        logger.debug("[schema_v2] entities_fts rebuild skipped", exc_info=True)


def ensure_ops_schema(conn: Any) -> None:
    """Create all operational tables on a sync connection.

    Idempotent. Separate from :func:`ensure_primary_schema` so the ops DB
    can be initialized independently (e.g. by the task queue worker).
    """
    from kazma_core.config_store import apply_sqlite_pragmas

    apply_sqlite_pragmas(conn)
    conn.executescript(OPS_DDL)
    # Retired 2026-10-13 (Memory audit M01): ``unified_items`` copied every
    # fact and Knowledge chunk, had no delete path, and federated search
    # served it -- a forgotten fact or a deleted library stayed findable.
    # Recall and the Knowledge index already search their own sources.
    conn.execute("DROP TABLE IF EXISTS unified_items")
    # claim_space (Spaces S4-04, N37): the space the memory lane takes turns
    # by; never a reading of whose data a task is (the space walk reads the
    # payload's tenant).
    add_missing_columns(conn, "memory_task_queue", (("lease_token", "TEXT"), ("next_attempt_at", "REAL"),
                                                    ("claim_space", "TEXT")))
    _refuse_rows_with_no_tenant(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    logger.debug("[schema_v2] ops schema ensured")
