<!-- AGENTS.md, piece 21-postgres-and-backups. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 21. Postgres Shared-State Backup & Schema Assurance (`kazma-core/kazma_core/db/pg_backup.py`)

**A. Table ownership**

- Declare every owned shared-state table in `KAZMA_PG_TABLES`. Filter dumps to those tables, excluding unrelated applications and SQLite stores (`tests/test_pg_backup.py::test_kazma_pg_tables_covers_document_ddl`).
- Require mirror tables only with Postgres memory state via `pg_backup._required_pg_tables`. Coordinate document content and catalog separately through `documents/backup_pg.py` (§19 F2).

**B. Dump pipeline**

- Enqueue `native_pg_backup` every six hours only when `pg_backup_enabled()` permits. Offload `perform_pg_backup()` via `_handle_native_pg_backup`.
- Dump owned tables to temporary file, verify `PGDMP` and atomically rename under `backups/pg/pg_shared_<epoch>.dump` before retention. Return failure for three attempts then dead-letter (`tests/test_pg_backup.py`).

**C. Boot checks**

- Call `verify_required_pg_tables(pool)` before stores recreate tables. Allow startup and report pool failures as unknown. Persist encountered names machine-locally in `pg_tables_seen.json` (`tests/test_pg_tables_seen.py`).
- Report missing known tables CRITICAL with `python scripts/pg_backup.py restore --latest`. Log unseen tables INFO or WARNING without prior record. `report_missing_tables`
- Recheck new tables one minute after startup and warn if still absent via `recheck_new_tables` (`tests/test_pg_tables_seen.py`).

**D. Operator CLI**

- Support backup, list, latest or named restore and dry-run in `scripts/pg_backup.py`. Use `pg_bridge.restore_database` with `--clean --if-exists` limited to dumped tables.
- Load environment relative to `scripts/pg_backup.py`. Never print DSN credentials.

**E. Configuration**

- Read `backups.pg.enabled` and `backups.pg.retention` live without raising. Default to three dumps. Respect `KAZMA_PG_BACKUP_ENABLED=0` and `KAZMA_PG_BACKUP_RETENTION` (`tests/test_pg_backup.py`).

**E2. Tool discovery**

- Prefer PATH, then recorded `pg_bridge._installed_tool` before containers. Resolve Docker via `kazma_core.docker_cli.find_docker_cli()` using `KAZMA_DOCKER_BIN`, PATH and install folders (`tests/test_docker_cli_discovery.py`).
- Check `pg_dump_tool_problem` at boot, alert backup.pg_tools and include redacted `last_pg_backup_failure` in failure reports. Adopt new OS paths on guard reload (§38).

**E3. Schema setup**

- Route all Postgres DDL through `ensure_schema`. Share one transaction advisory lock, create only missing tables, indexes or columns and reject other alterations (`tests/test_pg_schema_setup.py`).
- Apply `db/row_security.apply_made_tables` to new tables transactionally once rules exist in process and database (§70).

**F. Universal backups**

- Back up every data database and durable directory via `kazma_core/backup/universal.py`. Use `_robust_copytree` to isolate disappearing files and skip ephemeral caches.
- Copy live SQLite databases in one unbatched step only through `kazma_core.db.sqlite_snapshot.snapshot_copy` across backups, migration, rebuilds, restores and scripts (`tests/test_sqlite_snapshot.py`).
- Record existing Postgres dump freshness via `_pg_dump_state`. Fail missing or stale manifest items without launching duplicate dumps. Default local retention to seven (`universal.py`).
- Run six-hour `native_backup` and manual background `POST /api/backup/now`. Poll `GET /api/backup/status` every two seconds. Support named deletion, archive and download (`universal.py`).

**Offsite retention**

- Prune only after successful upload via originating provider or rclone. Validate epoch names before requests. Keep newest `backups.offsite.keep` (default seven, zero unlimited) (`tests/test_offsite_retention.py`).
- Require complete paginated listing including new copy. Delete nothing on uncertainty. Treat absent copies as done. Delete permanently within `_PRUNE_BUDGET_S` (`tests/test_cloud_sync.py`).
- Return `pruned`, `prune_error` and `prune_left` without failing backup. Warn backup.offsite_prune_failed before fallback check in `_alert_on_backup_gaps` (`tests/test_offsite_retention.py`).

**Folder copies**

- Copy universal and Postgres backups encrypted into selected folder's kazma-restic repository. Initialize on first copy. Apply per-kind nightly retention, zero unlimited (`folder_copy.keep_policy`) (`tests/test_backup_folder_copy.py`).
- Validate `backups.folder.enabled`, path and keep. Announce absence and return once via `note_presence` without failing backup (`tests/test_backup_folder_copy.py`).
- Use `/api/settings/backup/folder` for settings. Test removable probe, capacity, shared volume, restic and passphrase. Never browse network paths. Localize errors (`tests/e2e/test_backup_folder_browser.py`).
- Reject every `folder_copy.PATH_PROBLEMS` result. Require absolute paths outside data root. Reject devices before opening but allow explicit ordinary network shares (`tests/test_backup_folder_path_rules.py`).
- Check real path and ancestor identities via `folder_copy._identity`. Stop at first inaccessible parent. Compare volumes through `st_dev` (`tests/test_backup_folder_path_rules.py`).

**Encrypted cloud**

- Resolve S3/B2 through `cloud_sync.s3_settings` with vaulted secret. Require scheme and host with optional port, single-segment bucket and kazma-restic suffix (`encrypted_cloud.destination`).
- Use strict `backups.encrypted_cloud.enabled`. Copy every universal backup and Postgres dump encrypted. Initialize cloud repository only on missing-repository exit 10, never manual remotes. `restic_repo._cloud_repo_made`
- Record outcome via `atomic_update`. Validate switch and offsite passphrase acknowledgment together including Test. Require credentials, restic, passphrase, writable bucket and accessible or absent repository. `encrypted_cloud.switch_on_problem`
- Use `restic_repo.child_env` for every invocation. Extend `tool_child_env()` with per-run repository, passphrase and cloud credentials only. Never expose in arguments or parent environment (`tests/test_encrypted_cloud_copy.py`).
- Fail closed on changed, unreadable or mismatched cloud addresses and missing credentials except configured manual remotes. Manual restores may use complete shell credentials (`encrypted_cloud.use_shell_credentials`).
- Sign probes with same key through `_s3_writable`. Report referenced errors safely. Alert read-only only for refused writes or lock deletion via `_refused_as_read_only`.
- Send changed WAL and finished base backups together in `pgwal` snapshots. Include history and partial segments. Exclude in-flight *.part and unfinished base folders (`wal_archive._push_encrypted`).
- Keep segments since older base. Record coverage. Defer busy repositories without waiting, warn and alert snapshot failures, never fall back to plaintext (`tests/test_encrypted_cloud_copy.py`).
- Send nothing on unreadable switch. Use `encrypted_cloud.covers_wal` for both transmission and `universal.plain_copy_configured`. Count zip or uncovered provider. Declare plain senders (`tests/test_encrypted_cloud_plain_answer.py`).
- Tag snapshots by manifest completeness. Keep newest complete universal backup alongside per-kind retention via `encrypted_cloud.snapshots_to_forget` and `restic_repo.forget_ids`. Zero retains all.
- Flag missing prerequisites as failed copies. Raise critical backup.offsite_failed when zip disabled, otherwise missed snapshot via `universal._alert_cloud_copy_failed` (`tests/test_encrypted_cloud_copy.py`).
- Label encrypted history and unencrypted zip accurately. Show plaintext WAL only for configured archives, otherwise distinguish provider-only risk. Offer Test and drill (`tests/e2e/test_backup_encrypted_cloud_browser.py`).

**Restore drills**

- Run `restore_drill.run_cloud_drill` weekly, manually or from page, serialized. Persist `encrypted_cloud.DRILL_KEY`. Restrict scratch to current account before restore or refuse (`tests/test_encrypted_cloud_copy.py`).
- Restore newest generation to scratch, run `verify_backup`, list Postgres dump and require latest complete local generation (`tests/test_encrypted_cloud_copy.py`).
- Sweep abandoned scratch after twelve hours at drill start and nightly via `sweep_drill_leftovers`.
- Check latest `pgwal` continuity from newest base through latest copied segment via `_wal_gaps`. Read back base with `restic_repo.dump_file`, stage via `restore_to` and leave replay manual.
- Use `restore_drill._missing_copy` before failing asynchronous copies. Report copying without alerts within window and reschedule after expiry. Register `copy_window.WRITERS` and `CHECKS` (`tests/test_backup_copy_window.py`).
- Allow running universal backups and queued/running dump copies. Grant newer dumps and newly enabled WAL 45 minutes. Trigger `wal_archive.push_encrypted_now` off-loop on enablement (`tests/test_backup_copy_window.py`).

**G. Service installation and recovery**

- Install boot-starting, restarting localhost service through OS package manager via `kazma setup postgres`. Create database, application and space roles. Enable WAL and record setup (`tests/test_setup_postgres.py`).
- Run `libpq_reach.reach_libpq()` before psycopg imports. For Windows policy refusals 5, 1260 or 4551 without accessible libpq, append newest installed PostgreSQL bin. Warn once (`tests/test_libpq_reach.py`).
- When `postgres_pool.driver_missing()` install package-declared postgres extra first using additive uv pip against current interpreter, including repairs. Report in check. Never write environment on failure (`tests/test_setup_postgres.py`).
- Raise `PostgresDriverMissing` immediately, log once and propagate reason to boot, guard and settings. Exclude from outages and refresh import caches on retry (`tests/test_postgres_driver_missing.py`).
- Protect `KAZMA_DATABASE_URL` and `.kazma/postgres_superuser.pass`. Never print credentials or pass passwords in arguments except temporary Windows installer password immediately replaced through stdin (`tests/test_setup_postgres.py`).
- Keep checks and dry runs read-only. Repair on repeat without reinstalling. Handle winget package-list repair and resolve uv through `find_uv` (`tests/test_setup_postgres.py`).
- During `--move-from-container` hold idle Kazma through guard via `setup._MoveHold`. Dump inside container, restore as kazma_app and compare every owned table count (`tests/test_resilience_postgres.py`).
- Update environment and repoint memory backends through vault via `setup._repoint_memory_backends`. Confirm Kazma signs in before stopping and retaining container (`tests/test_postgres_move_switch.py`).
- Replace earlier copies only after dump with no connections or newer boot via `pg_move._replace_refusal`. Keep Kazma stopped after failed copy into emptied configured database (`tests/test_postgres_move_switch.py`).
- Check recorded service through doctor. Start once per outage, notify at five minutes and recovery. Use port for unreadable state. Report refused starts once (`tests/test_guard_database_service.py`).
- Preserve Highest for administrative S4U boot tasks in `kazma_guard.py` (`tests/test_guard_database_service.py`).

**G2. Upgrades**

- Default new services to `postgres_service.PG_MAJOR` (18). Parameterize service, binaries, setup and emptying by major. Preserve recorded version, history and stored password during repair (`tests/test_postgres_upgrade.py`).
- For `kazma setup postgres --upgrade` install alongside existing service on spare port from 55432 with current role and password. Hold Kazma through guard. `postgres_upgrade.py`
- Use new tools as kazma_app. Restore transactionally, compare every public table count and sequence and respect `pg_move._replace_refusal` (`tests/test_postgres_upgrade_real.py`).
- Journal stages before execution and record incoming service before stops. Suppress guard starts during switching within `postgres_upgrade.SWITCH_HOLD_S` (`tests/test_postgres_upgrade.py`).
- Write port on disk via `postgres_service.port_step`. Stop new then old, disable old startup and start new on original port. Verify version and sign-in (`tests/test_postgres_upgrade.py`).
- Record previous service. Preserve environment and memory addresses. Confirm sign-in on resumed service and take initial base backup. Avoid waiting for inactive Kazma (`tests/test_postgres_upgrade.py`).
- Resume after failed copy. Undo failed or interrupted switches first via `undo_steps`, returning new service to spare port disabled and restoring old startup (`tests/test_postgres_upgrade.py`).
- Mount `kazma_pgdata18` separately at `/var/lib/postgresql` and legacy volume read-only. Refuse empty upgrade startup with exit 78 unless `KAZMA_PG_UPGRADING=1` (`tests/test_postgres_compose_upgrade_real.py`).
- Use `scripts/pg_compose_upgrade.py` to dump running or temporary legacy server. Preserve container definition owner-only. Verify restore. On failure remove new container/volume and recreate old (`tests/test_postgres_compose_upgrade_real.py`).

**H. WAL and point-in-time restore**

- Enable archiving with 300-second timeout via native copy then rename. Monitor `pg_stat_archiver` and alert when failure postdates success or archive exceeds 15 minutes (`tests/test_resilience_postgres.py`).
- On empty or reset statistics inspect newest completed segment off-loop only. Require absolute configured archive directory. Report evidence source and missing archives. `wal_archive.py`
- Take weekly `pg_basebackup -Ft -z -X fetch`. Keep two, discard failed folders and prune only segments older than both require (`tests/test_setup_postgres.py`).
- Upload segments and bases sequentially until failure. Use encrypted repository exclusively when enabled. Isolate archive, base and remote names per major (`tests/test_postgres_upgrade.py`).
- Select generation via `wal_archive.generation_for` and latest preceding base via `wal_archive._base_before`. Interpret naive time locally. Restore only into new folder, leaving live database untouched (`tests/test_setup_postgres.py`).
- Escape every `postgresql.auto.conf` value through `wal_archive._conf_string`. Configure replay to target with archiving disabled (`tests/test_wal_restore_real.py`).

**G3. Windows data folders**

- Record `data_folder.Layout` once for versioned cluster, archive, base and engine. Expand drive-only choices to Kazma folder. Respect record across repairs and upgrades (`tests/test_data_folder.py`).
- Before populating, remove inherited rights. Grant SYSTEM, administrators, service account on data and Kazma SID on base and archive via `data_folder.prepare_steps`.
- Reject non-Windows, relative, network, device, unsafe, system-drive, nonfixed, substituted and nested install/data paths. Require `FRESH_FREE_BYTES` or payload plus `MOVE_MARGIN_BYTES` via `data_folder.folder_problem`.
- Pass chosen data directory to installer, record and port writes through `setup_plan` and `port_step` (`tests/test_data_folder.py`).
- After reset use `setup.cmd` and `setup._reattach_steps` to reattach kept cluster with service access, on-disk archive command and retained password. Refuse missing password (`tests/test_data_folder.py`).
- Grant new account access and register retained disk via `wsl --import-in-place`. Never overwrite kept engine data (`tests/test_data_folder.py`).
- Use `setup._kazma_to_hold` for every move and import. Hold answering server or fresh supervising guard including boot/backoff. Respect unrelated pauses and declare port-only callers (`tests/test_move_hold_counts_a_starting_kazma.py`).
- Reject incompatible running guards. Hold through `_MoveHold`, journal stages first, revert failed parts and recover interrupted moves before resuming and verifying readiness (`tests/test_data_folder.py`).
- Disable and stop service. Compare copied data, archive and base paths, sizes and SHA-256. Update archive command and service directory. `data_folder_move.py`
- Verify running copy via `postmaster.pid` and sign-in before recording folders. Retain originals. Validate fresh installation, migration and reattachment through `scripts/data_folder_drill.py` (`tests/test_data_folder_drill.py`).
- Disable engine task, stop Docker cleanly and terminate distro. Verify disk hash across WSL 2.5+ move. Restart task and verify Docker (`tests/test_data_folder.py`).
- Check exclusive disk access via `data_folder_move._release_disk` before hashing, moving and rollback. After bounded wait shut WSL down only without other running registered distributions (`tests/test_data_folder.py`).
- Suppress starts and database alerts during moves within `data_folder_move.GUARD_HOLD_S`. Resolve registered disk via `docker_cli.wsl_distro_location` and stub in tests (`tests/test_data_folder.py`).

**Database reachability**

- Call `kazma_ui.database_reach.stop_without_the_database` after environment resolution at every entry. For recorded Postgres without URL exit 2 bilingually unless SQLite explicitly chosen (`tests/test_cli_database_reach.py`).
- Keep setup, update, doctor, self-check, uninstall, version, help, completion and docs available via `db/store_reach.py` (`tests/test_cli_database_reach.py`).
