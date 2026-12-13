<!-- AGENTS.md, piece 16-scheduled. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 16. Scheduled reminders and tasks (`kazma-core/kazma_core/cron/`)

**A. Construction**

- Wire Scheduled and `task_scheduler_cron` to `CronScheduler` and `SQLiteCronStore`. Supply `_cron_graph_builder` returning `cron_fire_graph` with declared tools and no checkpointer.
- Fail missing task graphs with counts and alerts. Default reminders deliver stored text without graph or model (`tests/test_cron_capabilities.py`).

**A2. Capabilities**

- Offer read and safe tiers by default, adding write for `read_write`. Exclude MCP and `ALWAYS_HITL`. Refuse undeclared calls via `DeclaredToolExecutor` (`tests/test_cron_capabilities.py`).
- Reserve single delivery for scheduler. Label stored instructions and show effect and prompt changes on approval cards (`cron/card.py`).
- Block tasks without HITL unless operator sets protected `safety.cron_fire_without_hitl` (`tests/test_cron_capabilities.py`).

**A3. Recipes**

- Book read-only tasks through `scheduled_api` using `_book` with fixed days, selected time and page language, preserving approval and delivery rules (`tests/test_automation_recipes.py`).
- Allow email reading only. Exclude send, delete and categorization. `test_a_read_task_reads_email_and_never_sends_it`. Verify gallery booking in `tests/e2e/test_automation_gallery_browser.py`.

**B. Delivery target**

- Bind `get_current_delivery_target()` at gateway entry and restore from `_gateway` in tool worker. Save at booking through `schedule_task` without graph platform IDs.
- Use stored target. Repair malformed or missing destinations from same-thread siblings then session. Persist repairs. Alert immediately if undeliverable. Never guess (`tests/test_cron_delivery_outbox.py`).
- Expose only `destination` labels via `ScheduledJob.to_dict()` in tools and page responses.

**B2. Web replies**

- Use Telegram target from `web_gateway_block` for reminders. Resolve conversation replies through `send_message.get_current_platform()` (`tests/test_web_chat_files.py`).
- Share web files and generated images via `chat_files.py` and Markdown. Restrict `GET /api/chat/files/{id}` to owner, raster inline and other downloads sandboxed (`tests/test_web_chat_files.py`).

**C. Store**

- Keep `SQLiteCronStore` in autocommit. Group claims, completions and delivery outcomes via `db.sqlite_session.write_transaction` with `BEGIN IMMEDIATE` (`tests/test_cron_store_write_lock.py`).

**D. Fire records**

- Claim pending jobs by version via `claim_job`, recording owner, lease, due time and attempt. Commit result, recurrence, status and delivery atomically through `finish_fire`.
- Recover every running row at startup and expired or locally orphaned claims thereafter. Retry same occurrence. Purge by `finished_at` (`tests/test_cron_crash_matrix.py`).
- Treat exceptions, error results and `turn_failed` as failures without delivery. Alert `cron.job_failure` then `cron.job_failed` after three attempts (`tests/test_cron_fire_record.py`).
- Run in fire task under `asyncio.timeout`. Stop cron first, drain within bound and expose `active_fires` to idle reload via `/health/activity` (`tests/test_cron_fire_record.py`).

**E. Delivery outbox**

- Lease each `cron_deliveries` message. Retry known failures six attempts within two hours, doubling 30 seconds to 15 minutes. Acknowledge only `sent:` (`tests/test_cron_delivery_outbox.py`).
- End refused deliveries and jobs undeliverable with one `cron.delivery_failed`. Never resend uncertain outcomes. Record `delivery_unknown` and alert `cron.delivery_unknown` (`tests/test_cron_delivery_outbox.py`).
- Show outcome on job, page and daily digest (`tests/test_cron_delivery_outbox.py`).

**E2. Alert outbox**

- Queue `cron_alerts` in the triggering transaction through `SQLiteCronStore._enqueue_alert`. Alert missed occurrences only through notice delivery (`tests/test_cron_alert_outbox.py`).
- Serialize `CronScheduler._drain_alerts` after fires and deliveries, during polls and startup. Wait before shutdown cancellation. Raise only via `CronScheduler._raise_alert` and `ops_alerts.alert`.
- Mark after alert returns. Retry only failed marks. Warn and back off failed alerts. Retain pending rows and expire raised rows with jobs (`tests/test_cron_alert_outbox.py`).
- Expose pending counts through readiness and `kazma_cron_alerts_pending`. Count crash-window duplicates in `scripts/scheduled_soak.py`.

**F. Missed occurrences**

- Prefer booking window, then `cron.catchup_minutes`, then `KAZMA_CRON_STALE_HOURS`, default 60 minutes. Keep X's five-minute hold (`tests/test_cron_fire_record.py::test_each_lateness_band`).
- Skip expired occurrences, record missed, advance recurrence and enqueue one notice. State due time, zone and delay inside window (`tests/test_cron_fire_record.py::test_each_lateness_band`).

**G. Timing**

- Resolve all surfaces through `cron/timing.py`. Interpret naive values in `cron.timezone`, then `KAZMA_TZ`, then UTC. Honor explicit RFC 3339 offsets.
- Accept relative minutes/hours/days, daily, weekday, weekly and daily/weekly RRULE with BYDAY, BYHOUR, BYMINUTE, UNTIL, COUNT or TZID. Validate published examples (`tests/test_cron_timing_model.py`).
- Refuse past, beyond two years, over 100 characters or ambiguous/nonexistent one-offs, naming zone. Choose earlier fold and shift recurring gaps forward (`tests/test_cron_timing_model.py`).
- Allow X one-offs only. Commitment preserves recurrence and rewrites one-offs only to aware operator-zone instants. Refuse downgraded recurrence (`tests/test_cron_timing_model.py`).

**H. Actions**

- Require read version on edits and cancellation. Return 409 on conflict. Defer during fires with 202 `edit_pending` or `cancel_pending` (`tests/test_scheduled_api.py`).
- Reopen finished jobs only via `POST /api/scheduled/cron/{id}/restore`. Record actor and source for every change in `cron_events` (`tests/test_cron_fire_record.py::test_state_by_action_matrix`).
- Show server-provided actions only. Load full prompts and submit changed fields alone. Use publication operations via `/api/x/queue/{op}/reschedule|cancel` for X (`tests/js/test_scheduled_page.js`).
- Share one status-class map between page and API (`tests/test_scheduled_presentation.py`).

**I. Scope, capacity and checks**

- Refuse all surfaces with platform users through `cron/single_operator.py`. Show page banner, tool explanation and 409 `scheduled_single_operator`. Hide foreign production jobs (`tests/test_scheduled_api.py`).
- Check `cron.max_jobs_per_*` before writes, default 500 per tenant and 50 per thread. Localize `CronLimitError` caps and raise `RefusedBeforeEffect` (`tests/test_limit_refusals_keep_the_turn.py`).
- Limit prompts to 8,000 characters and scheduled requests to 30/minute. Bound tasks by `cron.task_budget_seconds` (`tests/test_scheduled_api.py`).
- Start up to `max(50, max_concurrent * 10)` due jobs per pass under `max_concurrent` semaphore (`tests/test_cron_load.py`).
- Offload zone, tenant policy, destination and graph construction (`tests/test_scheduled_off_loop.py`).
- Degrade readiness after two poll intervals plus 30 seconds without heartbeat. Expose fires, missed, lateness percentiles, outbox and heartbeat. Digest logged outcomes (`tests/test_cron_liveness.py`).
- Use `KazmaFormat` for Scheduled and X dates. Share `kazma_ui/same_origin.verify_same_origin` across Scheduled, X and email.
- Read every clock and poll wait from `CronClock` (`tests/test_cron_clock.py`).
- Run private seven-day simulated `scripts/scheduled_soak.py` with failures and restarts. Validate every occurrence independently (`tests/test_scheduled_soak_harness.py`).

**Memory tenants**

- Enforce principal tenant across turns and surfaces under `KAZMA_MEMORY_ENFORCE_TENANT=1`, production or multi-user via `memory.config.memory_tenant_enforced`. Save only shared mode (`tests/test_memory_tenant_matrix.py`).
- Without enforcement preserve install-wide view, forget exclusions and profiles. Report empty forgets on deletion. Under Spaces restrict default to owner rows (`tests/test_memory_tenant_matrix.py`).
- Restrict memory routes, counts and mutations to request tenant. Hide foreign IDs. Reserve maintenance, queue and evaluation for admins (`tests/test_memory_routes_tenant_scope.py`).
- Key entities, hubs and merge references by tenant and ID. Include tenant in lookups, rewires and ledgers. Declare cross-tenant statements (`tests/test_memory_entity_key.py`).
- Use `entity_key.entity_owner` for ownership. Install-wide views prefer own then sole unambiguous tenant. Require same-space merges. Never mirror entities (`tests/test_memory_entity_tenancy.py`).
- Preserve old-key protections, limiting creation and rename to caller's data. Hide foreign and unused IDs alike. Report key mode in health (`tests/test_memory_entity_key.py`).
- Run `scripts/memory_entity_key.py size` read-only. On `apply --db --yes` back up first, rebuild tables and search atomically preserving rowids, tenants and IDs (`tests/test_memory_entity_key.py`).

