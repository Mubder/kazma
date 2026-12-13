<!-- AGENTS.md, piece 27-backups-signals. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 27. Backup and reporting

**A. Write probes**

- Probe rclone and S3 writes through `restic_repo.remote_writable()` before restic. Use SigV4 PUT and DELETE under `locks/` for S3 (`tests/test_restic_s3_write_probe.py`).
- Refuse failed probes via `_run` and report `backup.restic_remote_read_only` (`tests/test_backup_silent_failures.py`).

**B. Passphrases**

- Raise a critical alert for missing passphrases whenever a repository exists (`alert_missing_password()`).

**C. Weekly evidence**

- Emit success lines for snapshots, restores and maintenance. Schedule threaded `run_weekly_sweep` from `start_memory_worker`. Include current and rotated guard and application logs (`_log_paths`).
- Match ledger signatures to emitted logger, alert and summary lines. Count unhealthy `guard.restarting` events separately from probes (`test_every_ledger_signature_matches_a_line_the_code_emits`).
- Show every watched mechanism, problems first. Distinguish symptom, recovery, routine and alerting. Exclude unwatched entries from counts (`firing_ledger.render`).
- Flag routines below 75% weekly schedule. Separate sent alerts from throttled repeats. Group keys and restart reasons (`tests/test_firing_ledger_report.py`).
- Attribute stalls to the first Kazma frame above storage and its caller, identifying older loop threads by `_run_once` (`tests/test_firing_ledger_report.py`).
- Use short `firing_ledger._title`, blank-separated sections, one item per line, nested reasons and marked `weekly_targets.render_targets`. Warn on missed targets and retain scan errors.
- Send through `firing_ledger.BODY_BUDGET`, naming whole sections omitted. Mark line/word truncations with `ops_alerts.CUT_MARK` and bound digest labels with `daily_digest._LABEL_MAX`.
- Read finished turns exclusively through `turn_line.read_turn_line` against real `close_turn` output (`tests/test_weekly_report_reads_turns.py`).

**D. Repository ordering**

- Serialize restic per repository. Include `--retry-lock 10m` even on restore listings. Warn on missed snapshots via `backup.restic_snapshot_failed`, 12-hour cooldown (`tests/test_restic_one_run_per_repo.py`).

**D2. Shutdown**

- Start restic in its own process group. Treat shutdown failures as interrupted, logging INFO without paging and retrying next pass (`tests/test_restic_stop_is_not_a_failure.py`).
- Run `scripts/deploy_live.py` from development after clearance. Inspect logs from `child.spawned` via `new_boot`. Base any revert on `origin/main` in its own worktree (`tests/test_deploy_live.py`).

**D2b. Interrupted backup children**

- Keep pg_dump and pg_basebackup in the server group. Require `STOP_EXIT_CODES` plus shutdown within `STOP_WAIT_S` through `child_stop.ended_by_kazmas_stop` (`tests/test_child_stop.py`).
- Suppress paging on `PgBridgeError(interrupted=True)` and `pg_backup.last_pg_backup_interrupted()`. Raise `child_stop.StoppedByKazma` for interrupted base backups and new alerting tools (`tests/test_child_stop.py`).

**D2c. Missing repositories**

- Route snapshots through `restic_repo.backup`. Initialize only missing install-local repositories and announce once via `backup.restic_local_made` without promising prior snapshots (`tests/test_restic_local_repo_made.py`).

**D3. Restore permissions**

- Restore only via `restic_repo.restore`. Reset rebuilt parent ACLs top-down without recursion, clearing read-only flags while preserving backed-up permissions (`_release_rebuilt_parents`, `tests/test_restic_restore_removable.py`).

- Keep Windows ACL cases in `tests/test_restic_restore_removable.py`, separate from skip-intolerant recovery drills in `tests/test_restic_repo.py`.

**E. Daily digest**

- Read all current and rotated window files via `_window_files`. Parse JSON and local standard logs through `_app_line`, flagging unreadable turn and alert lines.
- Fall back to install YAML logging format on store failure (`tests/test_log_format_without_settings_store.py`).
- Count distinct `close_turn` keys hashing thread, turn number and question across transports. Highlight failed turns (`turn_runtime._note_finished_turn`, `tests/test_daily_digest.py`).
- Read approvals via `hitl_gates.gate_outcomes_since`, excluding superseded twins. Report unavailable registries. Classify watchdog denials as expired unanswered (`hitl_gates.TIMEOUT_ACTOR`).
- Report operator reloads and paired `maintenance.active` and `maintenance.resumed` events as planned work with longest pause (`observability/daily_digest.py`).
- Read alert occurrence logs including throttles. Name all titles or keys when variable, grouping overflow past twelve. List success and info under notices (`tests/test_daily_digest.py`).
- Group YOLO windows, actors, durations and skipped approvals by chat in `cron.scheduler.resolve_cron_zone`. Include legacy bus lines (`tests/test_digest_ran_without_asking.py`).
- Emit one `safety/unasked.UNASKED_LINE` through `note_ran_without_asking` per bypass across graph, defensive YOLO, swarm and MCP. Declare all grant readers (`tests/test_digest_ran_without_asking.py`).
- Use `hitl.standing_approval` for grant decisions. Mark granting cards' own calls `card_answered` across Web, apps and CLI, excluding them from skips (`tests/test_digest_ran_without_asking.py`).
- Await `ops_alerts._deliver` on server loop. Stamp only accepted delivery. Retry failures hourly, waiting until tomorrow without channels (`_deliver_digest`).
- Count delivered digests and verify all digest and guard markers against emitted lines (`tests/_emitted_lines.py`, `tests/test_daily_digest.py`).
- Inject `InjectionTarget.LLM_PROVIDER` within `resilient_chat` attempts, setting `ChaosInjectionError` transient for 408, 429 and 5xx.

