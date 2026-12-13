<!-- AGENTS.md, piece 54-functional-audit-1. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 54. Service availability, settings and recovery

- Run PostgreSQL statements outside cache lock. Serialize writes, leave reads unlocked and use write epochs to prevent stale cache fills (`_statement_lock`).
- Hold refused connections down five seconds. Serve cached reads, fail other requests immediately and allow one probe (`_pg_access`).
- Exempt `auth.HEALTH_PROBE_PATHS` from authentication and tenant middleware. Share in-flight readiness checks. Wait up to 13 minutes for boot settings. Recognize document and swarm outages (`tests/test_pg_outage_ridden_out.py`).
- Mark shutdown-interrupted crawls `process_ended` for resumption (`tests/test_crawl_auto_resume.py`).
- Overlay databases on assets, remove sidecars and put dumps under pg. Verify immutable layout through child path resolution. Exclude duplicate databases. Name passphrase file (`tests/test_restore_layout.py`).
- Require an existing install store before settings access and reject empty bundles at verification (`tests/test_migrate_export_needs_an_install.py`).
- Transfer whole settings rows. Import only carried classes. Exclude runtime grants, tasks, cursors and web sessions (`tests/test_migration_carries_no_revoked_state.py`).
- On conflicting pop restore updated code, identify stash and exit 3. Reject unmerged paths (`tests/test_update_reads_its_stash_restore.py`).
- Journal chat and turn exclusions under fork keys before writing. Return 503 on failure (`forget.inherit_ledger`).
- Use `close_turn` only. Reject failed or excluded turns, missing refinements and partial lessons (`tests/test_lessons_only_from_kept_turns.py`).
- Honor Retry-After on streaming 429 with shared bounded retries. Report attempts and wait time (`tests/test_stream_rate_limit.py`).
- Require external readers for each field including expanded sections. Restrict logging, safety and proxy writes. Apply accent everywhere (`tests/test_settings_keys_have_readers.py`).
- Filter disabled skills and tools on every supervisor call and refuse execution at registry (`tests/test_tool_switch_is_real.py`).
- Change checked platform credentials, expire other sessions, explain secret-based authentication and list actual web sessions (`tests/test_settings_account_is_real.py`).
- Use 0.05 glyph-size baseline slack and preserve LTR gaps on Arabic pages (`tests/test_document_pdf_ltr_blocks_on_arabic_pages.py`).
- Find free slots centrally in scheduler zone. Include every overlapping event including all-day, overnight and multiday events. Backends only list (`calendar/backends/base.py`).
- Accumulate OSV fixtures from installed and locked environments via `scripts/record_osv_advisories.py`. Hold fixed minimums and cap untested major upgrades (`tests/test_dependency_floors.py`).
- Declare default providers' base imports with floors. Warn on failed Telegram voice replies (`tests/test_default_voice_providers_declared.py`).
- Inspect containers by name and PostgreSQL roles. Bind compose ports to loopback. Report exposure at boot, in alerts and security checks (`security/service_exposure.py`).
- Grant database creation and explicit object ownership without superuser or role creation. Configure mirror URL independently (`deploy/postgres/kazma_app_role.sql`).
- After pool exhaustion probe once. Log and propagate specific refusal reasons. Check actual application login via `scripts/check_database_login.py` before reload (`postgres_pool.refusal_reason`).

