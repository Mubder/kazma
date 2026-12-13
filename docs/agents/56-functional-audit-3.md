<!-- AGENTS.md, piece 56-functional-audit-3. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 56. Results, retention and workflow controls

- Log transcript outcomes, count refused recovery writes accurately, announce model substitutions and log document outages and recoveries once (`tests/test_results_said_as_they_are.py`).
- Return 404 `workers_not_registered` without recording unknown-only dispatches. Print server responses in CLI (`tests/test_results_said_as_they_are.py`).
- Count commitment decisions at decision time and registry transitions once per mechanism (`tests/test_metrics_say_what_they_name.py`).
- Name every model call's work. Derive thread from context and name research by job ID (`tests/test_model_calls_name_their_work.py`).
- Emit start and end for refusals, render failed steps and log expected denials at INFO (`tests/test_refused_call_is_a_step.py`).
- Escape OAuth results. Show health failures by type, code and reference. Log details. Throttle webhook refusal warnings to ten minutes (`tests/test_open_answers_say_no_more.py`).
- Before login return only auth_enabled, authenticated false, mode and oidc (`tests/test_open_answers_say_no_more.py`).
- Keep ≤32 runtime `auth.oidc.pending` attempts for ten minutes via `atomic_update`. Bind path-scoped cookies, compare constant-time and consume once (`tests/test_oidc_sign_in_state.py`).
- Reject oversized chat and voice bodies before reading declared lengths or as streamed limits are crossed (`UploadSizeLimitMiddleware`).
- Use ok=false, error and code for document and scheduled refusals including validation. Never echo input. Return 404 for missing libraries (`error_envelope.py`).
- Return 400 invalid_json for malformed bodies. Handle absent memory GETs as 404 via `tests/test_memory_actions.py` (`json_body.py`).
- Refresh session lists at most once every ten seconds with concurrent cache reads. Group and search locally (`tests/test_session_list_concurrency.py`).

**Retention**

- Declare every store and family with sweep or justified permanent retention. Include gate records in erasure (`store_registry.RETENTION`).
- Sweep settled gates, receipts and task ledgers after 90 days, model calls after 365 and pipeline logs with swarm tasks (`tests/test_store_retention_declared.py`).
- Limit stall dumps to 200 and 30 days. Prune legacy backups before oldest retained verified backup. Keep diagnostics read-only (`tests/test_files_and_maps_stay_bounded.py`).
- Rotate guard logs, write manifests atomically, bound alert and approval maps, cap WALs and compact settings once after Knowledge migration (`tests/test_files_and_maps_stay_bounded.py`).
- Deduplicate attachments by content hash. Isolate file read caches per thread or worker via `tests/test_file_read_cache_per_reader.py` (`tests/test_attachments_stored_once.py`).
- Thread file operations. Resolve bare database names to workspace unless only data holds them via `tests/test_workspace_db_is_the_users.py` (`tests/test_async_tools_file_io_off_the_loop.py`).
- Read PostgreSQL marks by column name. Sweep idle PostgreSQL blobs under SQLite with matching grace and marking (`tests/test_document_idle_catalog_orphans.py`).

**Scheduling and output**

- Persist macro sleep and reconsolidation times. Offload `_distinct_tenants`. Send digest at configured operator time, default 08:00 (`tests/test_scheduler_cadence.py`).
- Apply chat limits live. Stop runtime tasks and children without pausing presets via `stop_task_and_children` (`rate_feedback.follow_rate_limit_settings`).
- Use `shutdown.sleep_or_shutdown` in loops and `spawn_background` with start_after for delays. Avoid asyncio sleep in completing background tasks (`tests/test_background_tasks_end_at_a_stop.py`).
- Print UTF-8 and version. Recognize dotless signatures via `malware._signature_from`. Preserve diff lines per `kazma-core/tests/test_ide_service.py` (`tests/test_cli_prints_utf8_and_version.py`).
- Measure cited paragraphs, source usage, resolution, repetition and topic. Report acquired sources via `tests/test_research_counts_sources_acquired.py` (`tests/test_research_rubric_reads_content.py`).
- List mail over one connection with eight concurrent reads (`tests/test_gmail_listing_one_connection.py`).
- Declare each template's tools and limit worker prompts to them (`tests/test_swarm_worker_prompt_bounded.py`).
- Validate shipped settings at least by type. Refuse unread restore keys (`tests/test_every_shipped_setting_has_a_rule.py`).
- Check owner-only access for all install secret files. Name additional readers. Exclude secret names recursively from zip and rclone via `tests/test_offsite_copy_leaves_env_out.py` (`tests/test_secret_file_access_check.py`).
- Describe cron zone order (setting, KAZMA_TZ, UTC), memory mirror, vault and Knowledge injection accurately (`tests/test_hints_say_what_the_code_does.py`).
- Derive Python descriptions from constants. Cap timeout at 120 seconds (`tests/test_python_exec_description_is_true.py`).
- Ship prompt rules in YAML with `RetiredDefault` migrations. Avoid blanket tool stops after errors (`tests/test_prompt_rules_reach_the_model.py`).
- Localize Knowledge footer to turn language. Give models safe error codes on failure (`tests/test_knowledge_footer_language.py`).

**Build and tests**

- Declare workflow permissions explicitly. Keep CI and skill review read-only. Justify each write (`tests/test_workflow_permissions.py`).
- Attach all assets to drafts before publishing. Refuse published releases (`tests/test_release_supply_chain.py`).
- Pin Actions by SHA and workflow or build uvx/npx tools to tested exact versions including package options (`tests/test_actions_pinned_by_sha.py`).
- Cite real code names. Declare noncode lookalikes with reasons. Preserve routing exceptions per `tests/test_gateway_routing_block.py` (`tests/test_agents_md_names.py`).
- Seed temporary workspace before tests. Pass matching workspace to children sharing session data. Never write into checkout (`tests/test_install_data_shield.py`).
- Restore singleton and workspace rows after each test unless `KAZMA_TEST_WORKSPACE_GUARD=0` (`tests/test_order_independence.py`).

