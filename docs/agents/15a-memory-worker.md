<!-- AGENTS.md, piece 15a-memory-worker. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 15. V2 Memory Worker & Schedulers (`kazma-core/kazma_core/memory/worker_bootstrap.py`)

**A. Boot**

- Isolate `start_memory_worker()` failures at `app.py` startup. Register handlers, start the durable worker and launch every scheduler there.
- Include session purge, daily digest, weekly firing ledger and restore drill in `start_memory_worker()` alongside the four maintenance schedules.

**B0. Restarts**

- Sleep only the remaining interval from the last run (`observability/cadence.py`, ledger and drill stamps).
- Cover every scheduler in `tests/test_scheduler_cadence.py`. Jobs due in 30 minutes must run within 40 on the virtual clock.

**B. Cadences**

- Run `macro_sleep.py:run_macro_sleep` every six hours, first after 60 seconds. Move tiers by TTL, importance and access.
- Archive only episodes stale by creation and last recall. `_ARCHIVE_EPISODE_SQL` fills missing summaries and preserves questions, answers and vectors (`tests/test_memory_nothing_lost.py`).
- Search all `vector_engine.RECALLABLE_TIERS`. Weight archived evidence by `memory.v2.archived_recall_weight` (default 0.98). Restore recalled archives to episodic next sweep.
- Mirror tier moves and retag remote vectors without deletion in `macro_sleep.py`.
- Separately enqueue `native_backup`, `nightly_export` and `native_pg_backup` every six hours, first after 120 seconds (`_BACKUP_EXPORT_INTERVAL_HOURS`).
- Back up both memory databases with `sqlite3.backup()` and only owned Postgres tables via `pg_dump` (§21).
- Page every table into JSONL/GraphML, count each piece, omit vectors, base64 other bytes and fail incomplete exports (`export.py`, `_ExportResult.failed`).
- Enqueue through `worker_bootstrap._enqueue_checked`. Warn and alert `memory.enqueue_failed` on refusal without stopping the cadence.
- Propagate busy databases from repair and recovery. Log two failures at INFO, then warn and degrade health with `sweep_failing` (`tests/test_memory_lifecycle_signals.py`).
- Expose `sweep_health()` outcomes, oldest pending and running ages and last success per task type (`tests/test_memory_lifecycle_signals.py`).
- Run `global_reconsolidation` daily by subject hash for deduplication and re-embedding.
- Register periodic cleanup in `_MAINTENANCE_SWEEPS`. Preserve its order, isolate failures, warn and continue every 15 minutes (`tests/test_swarm_task_retention.py`).
- Treat undated YOLO windows as expired (`safety/yolo.py`). Keep swarm tasks 30 days by default or indefinitely at zero (`swarm.task_retention_days`).

**C. Registration**

- Guard `register_v2_handlers()` and `register_backup_export_handlers()` independently with `_registered` and `_backup_export_registered`. Repeat registration must be harmless.

**D. Durable queue**

- Use short-lived connections to `memory_ops.db` in `task_queue.py`. Keep `enqueue_task` nonthrowing and reclaim processing rows after 300 seconds.
- Separate `MEMORY_LANE` (post-turn writes, deep passes, entity merges, summary rebuilds) from maintenance. Claim only free slots per lane (`tests/test_memory_queue_retries.py`).
- Retry after 30 seconds, quadrupling to one hour (`_retry_delay`, `next_attempt_at`). Mark failed after six memory attempts or three maintenance attempts.
- Purge completed rows only (`purge_completed_tasks`). Keep failures until operator retry or removal. One dead letter degrades health and alerts `memory.dead_letter`.
- Distinguish written, refused and failed in `dual_write.write_episode`. Failures raise `EpisodeWriteFailed`, increment `mirror_fail` and queue `post_turn_memory`.
- Retry missing clients and call failures as `deep_pass_failed`. Empty model answers complete normally (`belief_extractor._llm_extract`) (`tests/test_memory_queue_retries.py`).
- Return `task_queue.failed_because` on failure. Preserve masked thread reasons in task logs, cards, queue and incident notifications (`tests/test_task_failure_reasons.py`).

**D2. Writes**

- Keep embedding, mirrors, graph and vector-index calls outside SQLite writes and belief or episode locks. Apply supersessions after commit (`tests/test_memory_io_outside_locks.py`).
- Embed once with `encode_vector`. Use `write_local_vector` only for unchanged eligible rows missing vectors. Commit only transactions it opened.
- Use `index_remotely` after local writes. Remove remote vectors after concurrent forgets. Never upsert through `LocalSqliteVectorBackend` (`tests/test_memory_io_outside_locks.py`).
- Limit `recall.flush_access_bumps` lock waits to 50 ms. Retain busy counts for next recall or `macro_sleep`.

**D3. Shutdown**

- Use named `spawn_background` tasks for polling, renewal, handlers and schedulers. `drain_background` cancels loops before `stop_memory_worker` and bounds handler waits (`tests/test_memory_tasks_are_retained.py`).

**E. Database isolation**

- Keep beliefs, episodes, entities and procedural DAGs in `memory_state.db`. Queue and audit writes belong exclusively in `memory_ops.db` (`task_queue.py`).

