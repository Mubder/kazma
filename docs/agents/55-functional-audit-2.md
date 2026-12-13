<!-- AGENTS.md, piece 55-functional-audit-2. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 55. Secrets, provider results and shutdown

- Probe every Settings GET with secret sentinels. Return `safe_error` on unexpected failures (`tests/test_settings_never_echo_secrets.py`).
- Replace plaintext rows even when vault values already match (`tests/test_plaintext_secrets_move_to_the_vault.py`).
- Treat malformed successes or missing choices as transient unusable answers. Explain empty outcomes with current-turn tools only. Stop after two truncated calls (`tests/test_partial_result_says_what_happened.py`).
- Report `stream_truncated` without DONE or finish reason (`tests/test_stream_cut_off.py`).
- Persist answering model in every save and terminal frame. Preserve `run_model` separately for continuation (`tests/test_reply_keeps_the_answering_model.py`).
- Invalidate failover chains on registry generation changes (`tests/test_failover_follows_provider_changes.py`).
- Return typed `DiscoveryResult` failures as 502 with visible reason (`tests/test_model_discovery_failure_is_said.py`).
- Wait for embedding capacity within recall's deadline (`tests/test_recall_waits_for_an_embedding_slot.py`).
- Raise `VaultWriteFailed` on token storage failure. Lock first construction via `tests/test_vault_first_use.py` (`tests/test_vault_write_failure_fails_the_sign_in.py`).
- Count Discord chunks only on 2xx (`tests/test_chat_send_rate_limited_is_not_sent.py`).
- Journal rewinds before opening databases (`tests/test_rewind_journaled_first.py`).
- Explain MCP test failures without paging (`tests/test_mcp_test_says_why.py`).
- Migrate tool timeout once to agent.tool_timeout_seconds (`config_store._MOVED_KEYS`).
- Validate actual skills. Apply log levels immediately via `logging_config.apply_level`. Show proxy acquisition policy per `tests/test_proxy_names_the_policy.py` (`agent_skills/checkup.py`).
- Protect secret and memory destinations. Honor newly enabled gates via `tests/test_hitl_turned_on_after_build.py`. Require admin for swarm configuration writes via `tests/test_swarm_config_admin_gate.py` (`tests/test_protected_config.py`).
- Check stored values in both languages. Match reports and headings to topics via `research_synthesize.report_language`. Keep Arabic numbers beside words (`tests/test_document_pdf_number_stays_beside_its_words.py`, `tests/test_remember_provenance_in_both_languages.py`).
- Share guard grace minus ten seconds across shutdown steps. Wake waiting streams. Bound cancellation via `cancel_all_and_wait` (`tests/test_shutdown_fits_one_budget.py`).
- End interrupted streams with `stopped_for_shutdown` and visible notice. Isolate stuck sockets via `delivery._fan_out_sockets` (`tests/test_stream_stopped_for_shutdown.py`).
- Return leases without consuming attempts. Exit immediately on fatal errors via `process_exit.exit_after_fatal_error` (`tests/test_document_reload_keeps_the_attempt.py`).
- Run freshclam from PATH or beside scanner with `tool_child_env()` for stale or unknown signatures at most every six hours. Alert only if unresolved (`refresh_signatures`).
- Report age and degrade beyond seven days. Use clamdscan only with responsive daemon (`tests/test_malware_signatures_and_scan_cost.py`).
- Run freshclam daemon with twelve checks as runtime user with owned directories. Report startup failure without blocking boot. Schedule host refreshes (`tests/test_container_signatures_refresh.py`).
- Mark policy-rejected documents failed without retry or page (`tests/test_run_kinds_declared.py`).
- Exclude memory repair copies from bundles (`tests/test_repair_copies_stay_home.py`).
- Route auto through engine. Size research storage with admission and enforce there per `tests/test_research_storage_sized_with_admission.py` (`tests/test_dispatch_swarm_routes_auto.py`).
- Describe six-hour cadence and contents. Derive product claims and always-ask list from code per `tests/test_product_knowledge_is_true.py` (`tests/test_backup_text_says_the_schedule.py`).
- Declare and allowlist every recipient except current conversation. Disable link previews on sends and edits via `outbound_flags.py` (`tests/test_outbound_targets_declared.py`).
- Use configured model for Arabic translation. Enable MyMemory only with explicit environment opt-in, POST, 500 bytes and fencing (`tests/test_native_skill_egress.py`).
- Use one QueueHandler and writer thread. Capture turn IDs and format exceptions before queueing. Drain logs (`tests/test_logging_off_the_loop.py`).
- Write console records to process stdout dynamically. Use process stderr for basicConfig. Reserve `setup_logging` for servers. Keep dependency-free Docker stages standard-library only (`tests/test_console_is_the_process_stream.py`).
- Split and truncate by UTF-16 units. Resplit oversized replies and report incomplete delivery (`tests/test_telegram_units.py`).
- Benchmark application contribution to first-token latency (`tests/e2e/test_first_token_latency.py`).

