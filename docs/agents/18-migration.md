<!-- AGENTS.md, piece 18-migration. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 18. Migration System (`kazma-core/kazma_core/migration/`)

**A. Vault pairing**

- Bundle encrypted `vault.db` with matching `KAZMA_VAULT_KEY` in `meta.env` and irreversible fingerprint in `manifest.json` (`migration/vault_pairing.py`).
- Use `check_vault_key()` to accept matches and initialize empty targets. Refuse mismatches unless `--reset-vault-key` backs up existing vault before replacement (`tests/test_migrate_import_after_reset.py`).

**B. Embedded absolute paths are rewritten to the target root.**

- Map workspace root and data directory in staged copies via `build_path_map`. Limit `importer._PATH_REWRITE_TARGETS` to the following columns (`tests/test_time_travel_bounds.py`).
- Rewrite `workspaces.root_path` before merging workspaces into settings after swap, plus `sessions.messages` and `spool.payload`. `migration/importer.py`
- Rewrite `entities.metadata_json`, `episodes.user_text`, `episodes.assistant_text`, `episodes.summary_text`, `episodes.metadata_json`, `beliefs.object` and `beliefs.metadata_json`. `migration/importer.py`
- Rewrite `procedural_dags.preconditions_json`, `procedural_dags.dag_steps_json`, `procedural_dags.postconditions_json`, `memory_audit_log.reason`, `memory_audit_log.state_before_json` and `memory_audit_log.state_after_json`. `migration/importer.py`
- Rewrite `cron_jobs.prompt`, `agent_artifacts.value`, `task_ledgers.goal`, `task_ledgers.next_action`, `task_ledgers.steps` and `task_ledgers.findings`. Report `rows_rewritten` per database. `migration/importer.py`
- Leave document storage unchanged. `config.yaml` is imported as exported. Time-travel snapshots are not carried at all (`tests/test_time_travel_bounds.py`).
- Apply `PathMap` longest-source-first at path boundaries. Replace text substrings in slash, backslash and JSON-escaped Windows form using target separators and escaping (`tests/test_path_rewrite.py`).
- Preserve originally valid JSON if replacement fails `_parses`. Warn with count. Trigger `notify_root_changed()` for MCP rebinding (`tests/test_path_rewrite.py`).

**C. Import is atomic**

- Stage, verify, rewrite, back up databases via `memory/backup.py:backup_one()` then rename files individually. Preserve staging and target on pre-swap failure (`migration/importer.py:import_bundle`).
- Expire failed staging after 30 days on next import. Mark active folders, always remove own marker on completion and retain uncertain folders (`tests/test_failed_import_staging_expires.py`).
- Preserve and report later `newer_kept` entries before swapping via `_keep_newer_copy`. Install nothing on failure (`tests/test_forget_journal_outlives_restores.py`).
- Verify standalone and dry-run before pausing. Stop through idle guard via `setup._MoveHold`, pass `server_stopped=True` and resume regardless of outcome unless `--force` bypasses hold (`tests/test_migrate_cli_holds_kazma.py`).
- Explain unreadable bundles succinctly via `_refuse_unreadable`. Report post-import key status via `_say_key_written` (`tests/test_migrate_import_after_reset.py`).
- Before restoring SQLite catalogs under auto or unset, persist and announce `KAZMA_DOCUMENTS_METADATA_BACKEND=sqlite` in environment and process. Refuse explicit Postgres before changes (`tests/test_migrate_import_after_reset.py`).
- Close every synchronous Postgres pool through one `postgres_pool.close_at_exit` handler (`tests/test_pools_closed_at_exit.py`).

**Bundle contents and backends**

- Record version, source OS, host, root, hashes, counts and fingerprint in `migration/bundle.py`. Include public URL in `meta.env`, vault references in `config.yaml` and `pathmap.json`.
- Carry `bundle_store_names` SQLite stores and tenant checkpoint files under data regardless of backend. Add custom-format shared-table `data/postgres.dump` for Postgres sources. `migration/exporter.py`
- Resolve Postgres tools from PATH, recorded installation then Docker via `KAZMA_DB_CONTAINER` default kazma-db. Raise `PgToolNotFound` with install guidance (`pg_bridge.py`).
- Restore dumps into `KAZMA_DATABASE_URL` using `pg_restore --clean --if-exists` before SQLite restore. Reject dumps on SQLite targets. Never translate between backends. `migration/importer.py`
- Check `store_registry.carried_in_bundle` on export and import. Preserve registered assets verbatim and include worker registry and templates even with `--no-assets`.
- Reject planted databases, installation IDs and backups. Back up replaced files, fail restore errors and reject exports with unreadable files in `verify` (`migration/importer.py`, `migration/bundle.py`).
- Resolve `documents.backup.installed_document_backends` from service or configuration. Carry catalog and referenced content, copying after Postgres dump. Refuse Postgres catalog with SQLite queue. `migration/exporter.py`
- Record missing content and refusals under `_document_store`. Fail verification and propagate document restore failures (`migration/bundle.py`, `migration/importer.py`).

