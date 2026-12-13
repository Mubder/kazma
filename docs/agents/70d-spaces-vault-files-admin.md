<!-- AGENTS.md, piece 70d-spaces-vault-files-admin. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Vault scope**

- Classify exclusively through `secret_scope`. Declare unbound install secrets, backup credentials, settings and app registrations. Treat connected accounts and agent secrets as space-owned (`tests/test_vault_space_scope.py`).
- Use `INSTALL_ACCOUNT_SECRETS` for registrations. Bind owner space explicitly for owner grants. Keep legacy mail and calendar rows owner-only (`tests/test_vault_space_scope.py`).
- Prefer bound space over tenant. Read only matching secrets without fallback under enforcement. Treat tenantless space rows as owner's (`tests/test_vault_space_scope.py`).
- Reject missing or mismatched write scopes via `NoSpaceBound` or `VaultScopeError`. Never fall back to plaintext in settings (`tests/test_vault_space_scope.py`).
- Scope listings, every deletion and duplicate scans. Use `sample_opens` for global drills and `SecretVault.for_space` for explicit scope. Never pass tenant arguments (`tests/test_vault_space_scope.py`).
- For owner secrets without embedded space, synchronize existing tenantless and default rows. Without enforcement, synchronize only owner X and GitHub settings (`tests/test_owner_secret_one_value.py`).
- Keep last writer across twins under one vault lock and transaction. Delete both together. Never create missing twins or include install names (`tests/test_owner_secret_one_value.py`).
- Declare every secrets writer and consistency reason. Require positive `owners_copies_hold` alongside equality before skipping writes or declare exceptions (`tests/test_owner_secret_one_value.py`).
- Plant split test data using `_owners_twin` with `_NO_TWIN` (`tests/test_owner_secret_one_value.py`).

**Plaintext migration and key verification**

- Migrate on read and boot through `_migrate_config_secret` and `SecretVault.migrate_plaintext`. Register all migration calls in MIGRATION_WRITERS (`tests/test_plaintext_meets_vault.py`).
- Permit only unbound or owner work. Return member vault values for space secrets without exposing or moving owner plaintext (`tests/test_plaintext_meets_vault.py`).
- Consider all install-name rows, explicitly named space rows or owner twins according to secret scope. Ignore caller space for destinations (`tests/test_plaintext_meets_vault.py`).
- Read plaintext and `updated_at` together bypassing cache. Rank YAML, malformed and over-five-minute future dates lowest. Preserve migrated source dates and MIGRATED marks (`tests/test_plaintext_meets_vault.py`).
- Seal key checks with first value. Before writes without checks, judge every install-key row or unwrapped space keys when no such rows exist (`security/vault.py`).
- Require clear majority for proof. Distinguish empty vault, zero successes and undecided results. Seal proven checks and reread concurrent winners (`security/vault.py`).
- When proven only by rows, skip and warn before overwriting newer unreadable copies during migration, settling or consolidation (`tests/test_plaintext_meets_vault.py`).
- Reject writes, migration, settling and consolidation on wrong or undecided keys. Return bilingual 503 `vault_key_wrong` for settings saves (`tests/test_plaintext_meets_vault.py`).
- Emit `security.vault_key_wrong` once with counts after publication and lock release. Return None for reentrant construction (`security/vault.py`).
- Judge copies read-only. Require confirmation and majority or explicit force for CLI resealing. Never reseal when no value opens (`scripts/vault_key_judge.py`).
- Select newest readable value. Break ties by save, migration, plaintext. Preserve winning stamp and mark when repairing copies or creating the first (`tests/test_plaintext_meets_vault.py`).
- Use BEGIN IMMEDIATE for checks and writes, owner settling and install consolidation. Refresh saved migrated values and timestamps even on equality (`tests/test_plaintext_meets_vault.py`).
- Compare-and-set only unchanged plaintext rows. Never restore deleted cached rows. For absent rows require actual YAML. Return resolved pointer values after migration (`tests/test_plaintext_meets_vault.py`).
- Migrate structured leaves individually, rewriting changed rows only and retaining dates. Leave failures as plaintext, list affected keys and continue (`tests/test_plaintext_meets_vault.py`).

**Files, tools and machine access**

- Resolve every writer through `space_folder` under `spaces/<id>`. Preserve install paths for owner and unenforced work (`tests/test_space_files.py`).
- Use `sandboxed_files_root` before workspace resolution. Restrict `check_path_access` to space home despite grants, switches, roots or skills. Refuse missing or unknown scope (`tests/test_space_files.py`).
- Check `in_another_spaces_folder` through `is_kazma_store` even for owner, including external documents and marked library pages. Allow personal databases and environment files in files/ (`tests/test_space_erase_leftovers.py`).
- Declare separated data entries in SPACE_PLACES or OWNERS_FOLDERS (`tests/test_space_erase_leftovers.py`).
- Resolve shared files and uploads locally. Forbid machine Python in sandboxes. Close browser pages before changing spaces. Keep research in working folders (`tests/test_space_files.py`).
- Pass `jobs_here` as `within=` for external crawl journal readers or declare install work. Hide foreign job IDs (`tests/test_crawl_jobs_by_space.py`).
- Group tools as DEVELOPMENT, ADMIN, SPACE or OUTSIDE. Treat unknown MCP tools as development. Preserve unenforced behavior (`tests/test_host_tools_absent.py`).
- Check `host_allowance` at every offer and execution including workers and MCP. Deny host tools without scope or in sandboxes (`tests/test_host_tools_absent.py`).
- Reserve admin tools for owner space. Require Development grants in owner or shared project spaces. Use `clone_env` without machine credentials outside owner space (`tests/test_host_tools_absent.py`).
- Register Development routes in DEVELOPMENT_ROUTE_RULES. Return 403 `host_only` elsewhere. Gate sidebar and page calls using rendered Development flags without extra reads (`tests/test_development_routes_asked_where_offered.py`).
- Bind machine entry points as owner. Resolve optional `--space` membership off-loop before running. Use `local_api.auth_headers` for owner personal space requests (`tests/test_machine_work_acts_as_the_admin.py`).

**Runs, decisions and model calls**

- Stamp every Run with space and asker from source records. Treat empty legacy or install records as owner's. Declare maintenance separately (`tests/test_gates_and_runs_spaces.py`).
- Read all spaces through adapters, chat titles in thread scope. Reserve `everyone` for supervisor. Apply `visible_here` to surfaces and preserve unenforced multi-user refusal (`tests/test_gates_and_runs_spaces.py`).
- Hide foreign runs as gone. Require asker or space owner through `may_act`, honoring stricter kind checks. Return 403 `not_yours` otherwise (`tests/test_gates_and_runs_spaces.py`).
- Stamp incidents and scope recent, live, bell and decision surfaces. Require chat bindings. Preserve unenforced admin decisions (`tests/test_gates_and_runs_spaces.py`).
- Suppress foreign install notices again at delivery, recovery and diagnosis. Run runbooks only as owner on owner work (`tests/test_gates_and_runs_spaces.py`).
- Stamp `register_gate` with bound asker and missing tenant. Scope pending lists and show MCP sampling only where Development applies (`tests/test_gates_and_runs_spaces.py`).
- Make calls inside work scope. Capture space and asker in caller context via `llm_ledger._whose`. Leave install, unbound and legacy calls unattributed (`tests/test_ledger_names_the_asker.py`).
- Expose `spend_by_person` counts and spend only to admins without text. Show Dashboard card after two spenders or enforcement (`tests/test_ledger_names_the_asker.py`).
- Stamp traces from bound scope. Scope recent entries, stats, totals, running turns and socket subscriptions. Verify Dashboard handshake membership. Preserve unenforced global views (`tests/test_ledger_names_the_asker.py`).

**Settings and administration**

- Declare each key as install, space or account. Resolve by longest pattern via `_scope_of_key`. Treat tenant prefixes as space-owned (`tests/test_settings_scope.py`).
- Apply `install_writer_refusal` and restore classification to generic install writes. Reject scoped keys and records with 400 or `RefusedBeforeEffect`. Require dedicated routes (`tests/test_settings_scope.py`).
- Show members My account, password, sessions and This space. Omit Install, API tokens and platform users. Preserve unenforced settings (`tests/test_settings_scope.py`).
- Register tabs in `_tabArea` and matching `components/settings_nav.html` groups (`tests/test_settings_nav_groups.py`).
- Route user words at INFO or higher through `words_for_log` or `args_for_log`. Report lengths under enforcement. Always stamp `asker=` on finished turns (`tests/test_admin_signals_hold_no_content.py`).
- Count turns, other-person chat activity and open problems by person without content, chat IDs or tools. Detail only owner-space problems (`tests/test_admin_signals_hold_no_content.py`).
- Limit Langfuse to owner space under enforcement. Check logs, alerts, digests and weekly reports for member content (`tests/test_admin_signals_hold_no_content.py`).
- Require membership on every route and socket including admin access. Restrict identity changes to People under enforcement. Otherwise retain legacy routes and hide People (`tests/test_admin_cannot_open_a_space.py`).
- Create sandboxed personal spaces with accounts. End sessions on reset or deletion. Remove memberships and close deleted personal spaces with `account_deleted_at` (`tests/test_admin_cannot_open_a_space.py`).
- Append hash-chained identity events atomically with every change. Show reset notice once on next page load (`tests/test_admin_cannot_open_a_space.py`).

**Space keys**

- Store salt, wrapped keys and sealed rows together in vault. Generate random IDs and 32-byte keys bound to ID and space (`tests/test_space_keys.py`).
- Wrap via AES-256-GCM with dedicated HKDF-derived vault wrapping key. Record wrap method. Keep owner and install rows under vault key (`tests/test_space_keys.py`).
- Create nonowner keys on registry additions when enforced or transactionally with first sealed write. Never add sealing without enforcement (`tests/test_space_keys.py`).
- Read and write `key_id` with encrypted values. Always follow stored ID, including unenforced reads. Fail missing, foreign or unwrappable keys with `SpaceKeyMissing` (`tests/test_space_keys.py`).
- Open only via `_open`, seal via `_seal` or `_reseal`. Use explicit transactional seal, unseal and rotation with readback before writes (`tests/test_space_keys.py`).
- Carry keys with rows through migration and backup. Fail drills on missing keys. Export only secret names under password protection (`tests/test_backup_restore_spaces.py`).
- Rotate and verify atomically. Refuse owner, absent or erasing spaces, unavailable vaults, damaged rows and foreign references. Never delete referenced keys (`tests/test_space_key_rotation.py`).
- List IDs only. Record `space_key_changed`. Name blocking rows and continue other spaces under `--all` (`tests/test_space_key_rotation.py`).
- Destroy obsolete keys during rotation and erase with secure_delete and WAL truncation. Warn on blocked truncation. Sweep restored keys only for recorded erasures (`tests/test_space_key_rotation.py`).

**Switch and account preconditions**

- Declare every PRECONDITIONS row with switch, account or both timing, coded failure and BREAKS control. Fail unavailable checks. Accept explicit inapplicability (`tests/test_second_account_preconditions.py`).
- Add every space resolver to unbound enforced PROBES. Match fallback ratchet. Check divergent secrets, functioning limits and features, owner deploy token and space keys (`tests/test_second_account_preconditions.py`).
- Reject configured plaintext offsite copies through `_universal_copy_settings`. Declare every switch reader. A destinationless switch alone enables no copy (`tests/test_plain_copies_refused.py`).
- Reject legacy accounts at switch. Require armed Postgres second lock for new accounts. Keep SQLite exempt (`tests/test_second_account_preconditions.py`).
- Check structural drift every 15 minutes against CREATEDB reference. Treat login-owner changes as detectable. Exclude superuser control from isolation guarantees (`db/row_security.py`).
- Use only `switch_on` for enforcement and `people.create_person` for accounts. Return 409 `preconditions_missing` with bilingual reasons for unmet account checks (`tests/test_second_account_preconditions.py`).
- Run migration checks and dry runs via `read_only_diagnostic`. List switch checks before account-only checks. Refuse incomplete switch-on (`tests/test_second_account_preconditions.py`).
- Require owner approval for live migration or switching. Copy vault first and journal steps in `system.spaces.migrate` (`spaces/preconditions.py`).
- Settle copies without deleting rows, key and seal spaces, then create protected owner API token. Deployment uses it before shared-secret fallback (`spaces/preconditions.py`).
- Use `real_preconditions` for precondition tests. Otherwise rely on conftest's simulated success (`tests/test_second_account_preconditions.py`).
