<!-- AGENTS.md, piece 08-config-store. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 8. ConfigStore Singleton + Atomicity (`kazma-core/kazma_core/config_store.py`)

- Share one process instance with SQLite WAL and `busy_timeout=5000`. Use `batch_set` for atomic multi-key writes. Avoid SQLite-only `transaction()` (`get_config_store`).
- Read inside the updater. Lock PostgreSQL keys transactionally with `_ATOMIC_UPDATE_LOCK_PREFIX` before reading even absent rows (`atomic_update`).
- Hold `_lock` from `_get_conn()` through live statements including `_stored_raw` preparation. Lock close too. Reopen lazily (`tests/test_config_store_close_race.py`).
- Disable every background cadence under pytest unless `KAZMA_TEST_BACKGROUND_SCHEDULERS=1` (`worker_bootstrap.background_schedulers_enabled`).
- Match get semantics. Omit prefixes missing from both database and YAML (`ConfigStore.snapshot`).
- Delete evicted revision keys before job rows (`crawl_jobs._forget_job_keys`).
- Invalidate only written keys, ancestors and descendants. Clear everything for raw transactions, full resets or YAML reloads (`ConfigStore._invalidate_key`).
- Resolve nested pointers without migrating plaintext. Limit lazy `vault.store` migration to the requested string key. Keep `providers.list` credentials separate (`_resolve_vault_value`).
- Accept only existing same-place pointers, locally derived cfg or cfg-url names, or authorized restore/move pointers under `carrying_stored_pointers()`. Reject others with 400 (`_prepare_value_for_storage`).
- Resolve only the setting's own secrets. Warn and return nothing otherwise. Space rows may omit their tenant prefix but never reference install secrets (`_pointer_belongs_to`).
- Register every vault reader including aliases in `VAULT_RESOLVERS`. External resolvers must guard with `is_own_vault_pointer` first (`tests/test_vault_pointer_place.py`).
- Refuse internal names in agent tools. Other readers may construct names or check presence only. Never parse supplied pointers manually (`tests/test_vault_pointer_siblings.py`).
- Declare changed defaults via `RetiredDefault` with key, old values, date and reason, or justify `NEW_INSTALLS_ONLY` (`config_defaults.py`).
- Apply declared matching retirements once against valid raw shipped mappings before seeding missing merged local and shipped values. Preserve stored choices thereafter (`reconcile_from_yaml`).
- Refresh the shipped fixture with declared changes (`scripts/shipped_defaults.py --write`).

