<!-- AGENTS.md, piece 15k-mirrors. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**K. Postgres memory mirror**

**Space and ownership**

- Use `row_work.row_statements` for mirror and vector mutations. Keep request scope on cross-space attempts and report cross. Batch pushes transactionally per space (`tests/test_memory_rows_in_their_space.py`).
- Pass known tenant to `unmirror_belief_to_state` and vector deletes. Scope by tenant with blank resolving to default under enforcement, by ID otherwise (`tests/test_memory_rows_in_their_space.py`).
- Report deletion only when removed or verifiably absent. Return false for foreign or hidden rows (`row_work.door_hides`). Warn once per ID then log DEBUG.
- Keep failed vector deletes journaled. Retry mirror deletes or invalidations through outbox triggers. Exclude invalid copies from reads (`tests/test_memory_rows_in_their_space.py`).
- Create schema on dedicated install connections (`_ensure`, `_ensure_table`). Use `install_statements` for probes, sync, comparison, drift, convergence and all-space chat passes.
- Use shared checkout for armed local mirror and pgvector connections, running tenant statements as `kazma_space` (`state_backend._armed_door`).
- Stamp `metadata.install` on writes. Accept remote-only top-ups through `written_elsewhere` for other installations only. Treat missing tags as local (`tests/test_memory_mirror_sync.py`).
- Read `row_regions` tolerantly. Count foreign conflicts without pushing or spending budget. Keep quietly under `origin_wins`. Warn and alert `memory.region_conflict` under `fail_closed`.

**Synchronization**

- Register mirror tables in `KAZMA_PG_TABLES`. Strip NULs on writes. Remirror every tier or text change via `remirror_episodes`. Support tuple connections (`tests/test_memory_mirror_sync.py`).
- Queue transactional inserts, mirrored-column updates and fact deletes through `schema_v2._ensure_mirror_outbox`. Update triggers with upserts. `test_every_column_the_mirror_holds_queues_its_row`
- Drain each current row once. Retry five failures then defer to comparison. Dequeue and count foreign conflicts. Keep queue through outages only when configured (`tests/test_memory_mirror_incremental.py`).
- Use checked pooled `PostgresStateBackend._connect` and `mirror_episode_rows` batches of 500 with one region read. Remove only successfully pushed entries queued before reading.
- Run `sync_state_mirror` even on primary. Compare IDs, tiers, text MD5, fact currency and values every `memory.v2.mirror_verify_hours` (1–168, default 24) (`tests/test_memory_mirror_sync.py`).
- Push newest differences first, 5,000 per pass. Leave unfinished comparisons unstamped. Count mirror-only rows without copying or deleting. Store runtime findings (`tests/test_memory_mirror_incremental.py`).
- Probe newest sent IDs via `_mirror_went_back`. Force full comparison on missing rows at most hourly (`tests/test_memory_restore_drill_pg.py`).

**Recall**

- Propagate space refusals regardless of strictness. Require strict primary reads. Discard partial top-ups and preserve local answers on outages (`tests/test_recall_mirror_reads.py`).
- Retry configured unavailable backends once per ping window via `state_backend._state_backend_down` (`tests/test_mirror_down_since_start.py`).
- Separate `RecallResult.mirror_unread` from `degraded`. Declare readers. Report both on tools and Memory searches including empty results, excluding mirror outages from quality and turn notes (`tests/test_recall_mirror_reads.py`).
- Limit mirror searches and fetches to `RECALLABLE_TIERS`. Rank keywords by `words_held` then recency. Filter tombstones and ledgered turns via `recall._locally_forgotten` (`tests/test_memory_pg_primary.py`).
- Check shared facts against local tombstones and ledger IDs, including remote-only facts. Match legacy chat/question before forget time (`recall._facts_forgotten_here`). Declare exceptions (`tests/test_memory_pg_primary_forgotten_facts.py`).
- Keep primary and local post-ranking identical for session exclusions, time, duplicates, lists, siblings and joined follow-ups (`_primary_episodes_as_local`, `_primary_beliefs_as_local`) (`tests/test_memory_primary_parity.py`).
- Fetch period rows from mirror via `_primary_period_rows`, historical values and speaker choices locally via `_primary_belief_rows` (`tests/test_memory_primary_parity.py`).
- Read provenance locally via `recall._add_local_methods`. Label mirror-only facts unknown. Before sharing mirrors extend schema, both upserts, recreated update trigger, digest and primary reads.

- Measure recall latency and store limits through the opt-in `tests/test_memory_scale_bench.py`.

**K2. Neo4j graph**

- Run `run_graph_sync` after mirror sync. Queue fact inserts, `schema_v2.GRAPH_EDGE_COLUMNS` changes and deletes transactionally through `schema_v2._ensure_graph_outbox`.
- Compare Neo4j first against every tenant's current facts daily and immediately on new targets, rollback, restore or backlog (`graph_sync.mark_full_due`) (`tests/test_memory_graph_sync.py`).
- Limit `run_graph_sync` to 2,000 writes and 120 seconds. Remove first then push newest, rereading facts immediately before writes. Record `memory.v2.graph_sync`.
- Merge by install tag and include fact ID. Never mutate foreign or unidentified edges. Count unknown untagged edges and occupied keys. `test_real_server_two_installs_share_one_copy`
- Limit dual writes, deletes and clears to owned edges. Seek subject for ID deletes and remove orphan nodes. `test_real_server_a_forget_by_id_seeks_its_subject_and_keeps_to_this_install`
- Warn once per outage, report recovery without sweep failure. Retain 100,000 queued changes then compare fully. Clear queue if disabled (`tests/test_memory_graph_sync.py`).
- Keep Neo4j calls outside writes (`graph_sync._no_write_open`). Expire SQLite fallback after one minute (`graph_backend._FALLBACK_RETRY_S`).
- Run `graph_sync.sync_now` with full comparison from Settings. Show last copy status, backlog, key coverage and hygiene together without live queries (`tests/test_memory_graph_sync.py`).
- Use SHA-256 `graph_backend.entity_key` from node name and unique `kazma_entity_key` on tenant/key. Check constraint first. Keep duplicate keys on highest-degree nodes only (`graph_sync._key_nodes`).
- Stream `graph_sync.KEY_STAMPS_PER_PASS` eligible tenant nodes at most. Require unchanged string name and absent key. Move own edges to keyed twins before removal (`tests/test_memory_graph_sync.py`).
- Retain foreign edges and count `held_elsewhere`. Prefer edges between keyed nodes (`Held.keyed`). Remove only empty duplicates (`tests/test_memory_graph_sync.py`).
- Enable keyed reads and writes only after constraint and complete keying per target (`graph_backend.KEYS_KEY`). Refresh immediately in sync process, otherwise within 30 seconds.
- On incomplete passes revert to name matching. Assign keys only on creation while transitional (`tests/test_memory_graph_sync.py`).
- Use disposable `KAZMA_TEST_NEO4J_URL` for server tests. Require `KAZMA_TEST_NEO4J_THROWAWAY=1` for local 7687 because tests recreate constraints (`tests/test_memory_graph_sync.py`).

