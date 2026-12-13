<!-- AGENTS.md, piece 44-database-outage. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 44. Database outages

**Readiness and connection recovery**

- Keep database waits off-loop and release settings locks before waiting. Run capped readiness checks concurrently, isolating failures and promptly naming missing dependencies with 503 (`tests/test_readiness_answers_in_time.py`).
- Apply `pool_connection_kwargs` to shared and checkpoint pools. Default connection timeout to five seconds unless DSN specifies otherwise. Validate at checkout (`tests/test_pg_pool_recovery.py`).
- Ride out answered outages through `KAZMA_GUARD_DEPENDENCY_OUTAGE_S`. Restart earlier only for unanswered probes or `restart_required`, including volatile settings (§39, `tests/test_guard_probe_answers.py`).
- Check `pg_helpers.no_other_store_on_refusal` before SQLite fallback. With Spaces enforced, log and rethrow missing scope and policy refusals, preserving other behavior (`tests/test_no_fallback_store_on_a_refusal.py`).
- Match database name through `is_kazma_database`, extending to server via `or_its_server` for mirror outages. Use `install_statements` for probes/schema and `session_user` for role (`tests/test_install_probes_say_so.py`).
- Count pool and checkpointer access first through `space_doors.checkout` without I/O or raised errors. Declare independent connections (`tests/test_space_doors_gates.py`).

**Shared availability**

- Report only own-server failures via `note_failure`. Traverse causes for SQLSTATE 08/28, 57P01–03, 53300, 3D000, pool timeouts or `PostgresUnreachable`. Exclude query errors and SQLite (`is_outage`).
- Run one prober per outage every `PROBE_EVERY_S`, replacing stale threads. Warn once, filtering pool noise only while away (`kazma_core/db/availability.py`).
- Recheck guard ownership each probe. Page `database.away` at `PAGE_AFTER_S` unless covered. Emit `database.back` only after delivered page, otherwise settle receipt (`tests/test_database_availability.py`).
- Pause database-dependent loops via `wait_while_away` or skip passes via `is_away`. Declare awareness or justify exceptions in `AWARE` and `DECLARED` (`tests/test_database_availability.py`).
- Requeue interrupted memory work without spending attempts via `task_queue._ack(outage=True)`. Mark sweeps `waiting_for_database`. Hold scheduled tasks while preserving independent reminders (`tests/test_database_availability.py`).
- Wait indefinitely for guarded settings startup. Write `KAZMA_GUARD_BOOT_FILE` via `config_availability.write_boot_status`. Read through `read_boot_status` and expose `database_availability`, preventing duplicate guard pages (`app_watches_database`).

**Read-only startup**

- Snapshot settings locally every 15 minutes with vault pointers only for secrets. Resolve only matching pointers via `is_own_vault_pointer` (`kazma_core/settings_snapshot.py`).
- After one minute unavailable start read-only from snapshot unless `KAZMA_READ_ONLY_START=0`. Without snapshot keep waiting (`wait_for_settings_store(on_wait=read_only_after)`, `tests/test_read_only_start.py`).
- Show outage start, report unready with active database watch and reject writes with 503 `database_away_read_only` including `SnapshotSettings` mutations (`kazma_ui/read_only_mode.py`).
- Build chat apps from snapshot, notify each chat once and retain every message in `chat_inbox.db`. Request guard reload after successful database login (`tests/test_read_only_start.py`).
- Drain in order on normal startup via `drain_inbox`, clearing text from delivered rows (`tests/test_read_only_start.py`).

