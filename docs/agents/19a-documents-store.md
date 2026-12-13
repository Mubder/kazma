<!-- AGENTS.md, piece 19a-documents-store. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 19. Document Intelligence (`kazma-core/kazma_core/documents/`)

**A. Boundaries**

- Route durable web, native tool, gateway and TUI operations through `DocumentIngestionService` for actor and tenant permissions, capacity, audit, jobs and indexing.
- Keep sniffing, parsing, OCR and rendering in isolated `DocumentService` workers. Permit `agent_handler/attachments.py` direct use only for transient fenced excerpts.
- Keep gateway and UI independent of `documents.parsers`, `documents.ocr`, `documents.renderers` and low-level workers. Use `documents_api.py` or `DocumentIngestionService`.

**B. Job states**

- Preserve `documents/jobs.py` progression through received, quarantined, validating, ready_to_parse or ocr_required, parsing or ocr_running, normalizing, indexing, verifying and ready.
- Use `retry_wait`, `rejected`, `cancelled` and `dead_letter` for exceptions. Keep product and documentation labels consistent with `documents/jobs.py`.

**B2. Intake**

- Check replay before admission. Reserve queue, rate and tenant byte budgets before reading. Lock briefly via SQLite immediate transaction or Postgres `document_intake_mutex` (`tests/test_document_admission_hardening.py`).
- Stream unlocked. Enforce declared lengths before publication. Reserve maximum for unknown sizes then reconcile actual bytes. Require retry slot and live-document write access. `documents/admission.py`
- Record install, host, PID and process start. Reserve publication IDs before metadata writes. Tag created rows with `intake_token`. Close reservations on publication (`tests/test_document_crash_recovery.py`).
- Undo own failures via `_abandon_own_intake`. Claim stranded work atomically at startup and every minute via `_recover_stranded_intakes` (`tests/test_document_crash_recovery.py`).
- Recover restored intakes, proven dead same-host owners and abandoned local tokens only. Track live reservations and rollback tokens via `admission.is_live` (`tests/test_document_intake_sweep_stop.py`).
- For uncertain owners require expired database-clock lease. Renew `heartbeat_epoch` every quarter of stored `lease_seconds` (default 300). Never reclaim legacy unowned or unstamped rows (`tests/test_document_intake_lease.py`).
- Report stranded legacy reservations in readiness while excluding renewed remote leases. Test paused and disconnected owners (`tests/test_document_intake_lease_containers.py`).
- Check active ownership in `jobs.enqueue(intake_fence=)` under claim mutex within publishing transaction. Never claim published jobs (`tests/test_document_jobs_pg_idempotency.py`).
- Discard fenced rows by token and return 409 `intake_taken_over`. Sweep tagged leftovers for one day after takeover (`tests/test_document_intake_lease.py`).
- Signal stop between intakes. Wait 30 seconds via `wait_then_cancel` before closing stores (`tests/test_document_intake_sweep_stop.py`).

**B3. Capacity and fairness**

- Before body reads check length, enablement, remaining disk floor, queue and tenant budgets via `precheck_upload`. Hold `documents.capacity.max_concurrent_uploads` spool slots while receiving (`tests/test_document_upload_admission.py`).
- Keep spools, staging and run directories under storage root. Sweep scratch via `retention._sweep_scratch`. Defer work below floor with `storage_full` (`tests/test_document_fault_transitions.py`).
- Enforce blob quotas on both backends. Serialize Postgres checks and inserts under tenant advisory lock (`tests/test_document_quota_both_backends.py`).
- Order claims by fewest running per tenant then readiness time including retries via `jobs.fair_claim_order` (`tests/test_document_claim_fairness.py`).
- Use `documents_api._json_body` or delete's `_optional_json_body` exclusively. Reject oversized declared lengths unread, cap streams at 2 MiB, return 422 on invalid/deep JSON (`tests/test_document_json_body_cap.py`).

**B4. Job access**

- Require `actor_id` before every status, events, job listing, cancellation or retry lookup. Reserve `ingestion.SYSTEM_ACTOR` sentinel for preauthorized access (`tests/test_document_job_read_matrix.py`).
- Hide inaccessible jobs as unknown across surfaces. Reject other-actor replay as `idempotency_conflict`. Require write for cancellation and retry, admin for audit (`tests/test_document_job_read_matrix.py`).

**B4b. Principal**

- Resolve page, chat and tools via `documents.principal.surface_scope`. Enforced Spaces requires bound member. Use space as tenant and ingesting account as owner (`tests/test_document_spaces.py`).
- Use owner's account in bound single-operator tenant. With platform users outside Spaces, use individual page names and refuse chat and agent (`tests/_document_space_cases.py`).
- Grant missing owner ACLs through `DocumentIngestionService.grant_member_access` without changing ownership. Audit `grant_member` and refresh per member/space minutely or immediately after local creation.
- Build service before scope lookup even on first tool call. Offload scope, grants and single-operator `owner_actor`. Never pass literal actors (`tests/test_document_spaces.py`).
- Resolve chat through `_chat_document_scope` using `resolve_tenant_id` including legacy modes. Warn on unavailable settings and retain owner behavior only outside enforcement (`tests/test_document_spaces.py`).

**B4c. Space storage**

- Access content only via `ContentAddressedStorage.for_space(tenant)`. Write root until enforcement, then root for owner and `spaces/<id>` for others via `storage.writes_folder`.
- Read space first then root via `storage.blob_rels` and `manifest_rels`. Preserve root references across all tenants including unnamed rows. Recheck space folders per tenant (`tests/test_document_space_files.py`).
- On every enforced startup copy missing files via `documents.space_files.copy_into_space_folders`. Journal copying before and moved after digest-checked rename. Resume interrupted copies.
- Warn and continue on missing tenant, missing file, read failure or digest mismatch (`tests/test_document_space_files.py`).
- Record actual locations via `backup._held_rel` and `backup_pg.held_paths`. Verify either layout and discard copy journal on import (`tests/test_document_space_files.py`).

**B6. HTTP statuses**

- Use `documents_api._STATUS_BY_CODE` everywhere. Return 503 with Retry-After for disabled writes, required scanner outages and isolation errors. Check `malware_blocks_intake` before body (`tests/test_document_api_statuses.py`).

**B5. Outages**

- Reject content only. Retry scanner, storage and metadata outages within budget then dead-letter. Refuse unavailable required scanners before upload publication (`tests/test_document_fault_transitions.py`).
- Leave failed stage-outcome writes leased for recovery and keep workers running (`tests/test_document_fault_transitions.py`).

**C. Configuration**

- Use nested document keys and `get_document_config()`. Support declared aliases including `documents.worker.lease_seconds` only. Require readers outside configuration for every field (`tests/test_document_config_fields_read.py`).
- Capture strict immutable `DocumentPolicy` per operation from one `ConfigStore.snapshot("documents")`. Share with execution, rendering, capacity, knowledge and GC. Keep explicit configs fixed (`tests/test_config_store_snapshot.py`).
- Detach startup context and refresh per worker stage. Refuse invalid or unavailable policy, never enable writes during outages and recheck before remote uploads (`tests/test_document_live_policy.py`).
- Pin root, committed-reference quota, concurrency, lease, heartbeat and retry timing until reconstruction. Report configured/effective differences and stamp intake versions and manifests with policy hash (`tests/test_document_live_policy.py`).
- Resolve installed storage root via `get_document_storage_root` without constructing offline services. Follow installed catalog via `backup.installed_document_backends`. Never substitute SQLite for Postgres.
- Declare document Postgres tables in `db.pg_backup.KAZMA_PG_TABLES` and `backup_pg.DOCUMENT_PG_TABLES`. `tests/test_pg_backup.py::test_kazma_pg_tables_covers_document_ddl` `tests/test_document_pg_tables.py`

**D. Replicas**

- Default jobs to install backend unless `KAZMA_DOCUMENTS_JOBS_BACKEND` overrides. Use Postgres `FOR UPDATE SKIP LOCKED` in `jobs_pg.py`.
- Default metadata to jobs backend unless `KAZMA_DOCUMENTS_METADATA_BACKEND` selects SQLite or Postgres. Require pool for both Postgres stores (`repository_pg.py`).
- Report actual metadata replica capability. SQLite is single-replica. Degrade only for unintended fallback, preserving ready status on deliberate SQLite selection (`tests/test_document_operations_phase9.py::test_readiness_status_means_a_configured_backend_is_serving`).

