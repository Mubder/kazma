<!-- AGENTS.md, piece 39-guard. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 39. Guard supervision (`scripts/service/kazma_guard.py`)

**Reloads and heartbeat**

- Write dated `--reload` requests. Have the running guard handle them within one second even during boot. Clear requests predating child startup (`tests/test_guard_owns_reload.py`).
- Wait for `reload_ack` or later spawn. Start missing guard tasks and withdraw unapplied requests. Limit legacy CLI stops to children predating requests (`tests/test_guard_owns_reload.py`).
- Run `run_reload_preflight` with server interpreter and directory before stopping. Check psycopg, client library, app and Docker unless explicitly skipped (`tests/test_guard_reload_preflight.py`).
- Keep serving on failed or incomplete checks, returning `kept_running` and exit 4. Send one `guard.reload_waits` card per reason (`tests/test_guard_reload_preflight.py`).
- Signal child groups via CTRL_BREAK or SIGTERM, never group zero. Allow `KAZMA_GUARD_GRACEFUL_STOP_S` (60 seconds) before killing, 15 seconds for unhealthy children (`tests/test_guard_integration.py`).
- Respawn immediately after reload stops. Let application announce graceful shutdown, paging reload only when necessary (`tests/test_idle_reload.py`, `tests/test_guard_integration.py`).
- Remember handled request signatures even on deletion failure. Preserve `KAZMA_GUARD_INTERVAL` regardless of wakeups in `_supervise`.
- Update `heartbeat` at least every ten seconds throughout waits. Use state for status and reload liveness. Pass `KAZMA_GUARD_STATE_FILE` to server (`tests/test_guard_integration.py`).
- Read every guard JSON via `_read_shared_text`. Use `kazma_core.atomic_files.read_shared_text` elsewhere, loaded by path in deploy and chaos scripts (`tests/test_guard_files_read_through_replace.py`).
- Replace shared files atomically via `atomic_files.replace_shared` or guard `_write_json_atomic`, retrying 20 times at 50 ms intervals (`tests/test_guard_files_read_through_replace.py`).
- Catch supervision failures, logging `guard.internal_error` with traceback and paging once per kind. Continue supervising the same child (`tests/test_guard_integration.py`).
- Log escaped errors via `_run_supervisor` as `guard.crashed` and native failures to `guard.fault.log`. Keep logger nonthrowing and read clock once per sleep pass.
- Verify recorded PID creation time or Python image before reaping. Prefer exact Linux boot/tick stamps tied to recorded PID for server and broker (`tests/test_process_start.py`).
- Restrict guard proc reads to `_process_started_at` and `_process_start_stamp`. Match `kazma_core.process_start` semantics (`tests/test_process_start.py`).
- Watch only guard-launched servers via `observability/supervisor_watch.check_supervisor`. After five silent minutes page critical `guard.gone` every six hours. Log recovery once.
- Request Settings restarts through `supervisor_watch.request_guard_reload` with heartbeat under one minute. Use `KAZMA_GUARD_RELOAD_FILE` or state sibling (`tests/test_settings_restart_via_guard.py`).
- Refresh only when `/health/live` reports changed `build.started_at` (`tests/js/test_settings_restart_reload.js`).

**Shutdown and service registration**

- Stop adapters concurrently. Close socket readers immediately through `kazma_gateway/adapters/ws_shutdown.closes_on_shutdown` (`tests/test_gateway_prompt_shutdown.py`).
- Use `peek_*` accessors in `_on_shutdown`, closing existing sessions, registry and bus off-loop without building services (`tests/test_shutdown_builds_nothing.py`).
- Time each shutdown step with `shutdown.StopClock` and `_mark_stop`. Log one summary or warn with three slowest steps over `KAZMA_SHUTDOWN_BUDGET_S` (`tests/test_stop_clock.py`).
- Pause idle supervision with self-expiring maintenance reason and heartbeat. On resume wait five minutes for `/health/deep`, paging through guard if unhealthy (`tests/test_maintenance_window.py`).
- Register five-minute repeating task with IgnoreNew and priority 4 via `install_service.py`. Require elevated re-registration for existing boot tasks (`tests/test_windows_task_registration.py`).
- Distinguish absent and unreadable tasks in `registered_task`. Compare state, account, triggers, concurrency, priority and guard path. List fixes, exiting 1 on differences (`tests/test_windows_task_registration.py`).
- Refuse unprivileged replacement of unreadable or boot tasks and cross-folder replacement without `--move`. Explain correction and show status after elevated registration (`tests/test_windows_task_registration.py`).
- Raise CPU, memory and I/O priorities toward interactive levels without lowering. Log inherited values at startup and guard priority changes (`kazma_core/process_priority.py`).
- Keep shared priority helper stdlib-only. Register in `sys.modules` before path loading. Honor `KAZMA_PROCESS_PRIORITY=keep` including lowered test workers (`tests/test_process_priority.py`, `tests/test_guard_integration.py`).

**Readiness and restarts**

- Resolve `health_url` from `KAZMA_GUARD_HEALTH_URL`, recorded URL for commands, then `install_port` or 9090. Read only `KAZMA_PORT` from environment then install file (`tests/test_guard_health_url.py`).
- Restart after three unanswered probes or restart-required failures. Preserve behavior for flagless results. Distinguish answers through `ProbeResult.answered` (`tests/test_guard_probe_answers.py`).
- Record `health.dependency_down` once on answered dependency failure. Page once and wait `KAZMA_GUARD_DEPENDENCY_OUTAGE_S` (600 seconds) before eligible restart (`tests/test_guard_probe_answers.py`).
- List every required failing check. Return 503 with `needs_setup` and instructions only when all required failures need owner action (`tests/test_readiness_needs_setup.py`).
- Count setup waits as up at startup, status and reload without restarting. Page `health.needs_setup` once and record `health.setup_done` on recovery (`_say_needs_setup`).
- Return 503 `waits_for` only for required failures awaiting external dependencies or owners without restart request. Treat as up and suppress restarts (`tests/test_readiness_waits_for_docker.py`).
- Record `health.waiting_for` once. Page after 300 seconds unless `_deps_speaks_for` covers it. Emit `health.wait_over` and, after paging, `health.ready_again` (`tests/test_guard_dependencies.py`).
- Log Docker outage and recovery once via `_say_docker_down`. Let `docker_away` answer Watch dependency and restart incidents (`tests/test_guard_dependencies.py`).
- Log every restart. Page repeated reasons hourly with intervening counts via `notify_restart`. End series at healthy startup through `notify_recovered`.
- Capture server stderr beside guard log, rotating at 2 MB. Enable faulthandler and tracebacks in `serve.py`. Quote `stderr_tail` only for `_ended_by_itself` (`tests/test_guard_integration.py`).

**Document broker**

- Tick `DocumentBroker` on guard thread throughout waits. Contain failures as `broker.internal_error`. Respect `KAZMA_GUARD_DOCUMENT_BROKER` auto/on/off and start requested broker before server (`tests/test_guard_document_broker.py`).
- Restart exited brokers with five-second to five-minute backoff, after three missed probes or on script/image/token changes at spawn (`tests/test_guard_document_broker.py`).
- Retry missing image or Docker every 30 seconds, logging once. Page after three failed starts or ten minutes without Docker unless dependencies own alerts (`DocumentBroker`).
- Page recovery once. Stop gracefully within 45 seconds then kill tree on pause, deselection, shutdown, one-shot completion or crash. Reap orphans (`tests/test_guard_document_broker.py`).
- Scrub via `_BROKER_ENV_KEEP`. Restrict `document_broker.token` to guard account before initial write and each startup. Refuse insecure tokens without logging them (`tests/test_guard_document_broker.py`).
- Prefer pinned `KAZMA_GUARD_BROKER_PORT`, then free recorded port, then scan 20000–29999 from install-derived offset (`tests/test_document_broker_port.py`).
- On exit 7 move unpinned ports immediately up to three consecutive times via `_move_port`. Remember issued addresses and expose `KAZMA_DOCUMENT_BROKER_URL_SOURCE=guard` (`tests/test_guard_document_broker.py`).
- Resolve current loopback URL dynamically through `broker_supervision.broker_url`. Enable SO_REUSEADDR only on POSIX listeners and probes. Reject occupied listeners (`tests/test_document_broker_port.py`).
- Detect departed clients via poll for high descriptors in `worker_broker._readable_now` (`tests/test_broker_sees_a_client_leave.py`).
- Pass URL, token and request paths via `spawn()`. Publish broker readiness, `guard_features` and `guard_code`. Restart guard task for changed guard files (`tests/test_guard_document_broker.py`).

**Docker dependencies**

- Tick `Dependencies` after broker, containing failures as `deps.internal_error`. Respect `KAZMA_GUARD_START_DEPENDENCIES` and report state, feature and status (`tests/test_guard_dependencies.py`).
- After two minutes recover the selected engine (§63). For Desktop on Windows run `KazmaDockerDesktop` interactively with least privilege, IgnoreNew and temporary UTF-16 XML (`tests/test_guard_dependencies.py`).
- Elsewhere use `docker desktop start -d`. Avoid installer overlap, SYSTEM or absent sessions. Nudge running Desktop once without duplicate launch (`tests/test_guard_dependencies.py`).
- After launch failure or 240 seconds without recovery back off 300/900/1800 seconds. Wake immediately on recovery and include `restart_note` (`tests/test_guard_dependencies.py`).
- Page once after `DEPS_PAGE_AFTER_S` (300 seconds), 180 for `DEPS_STUCK_STATES`. Explain sign-in dependency. Suppress duplicate broker pages and send one recovery (`tests/test_guard_dependencies.py`).
- Publish `KAZMA_GUARD_DEPENDENCIES_FILE` on boot and maintenance only when changes are confirmed by responsive Docker (`kazma_core.guard_dependencies._publish_dependencies`).
- Match database, mirror, graph or search loopback ports via `_match_containers`. Require Kazma names for guessed addresses and correct published port for `KAZMA_DB_CONTAINER`.
- Prefer running matches then previous record. Leave ambiguous matches unresolved. Exclude stopped containers when external service answers (`tests/test_guard_dependencies.py`).
- Start only recorded outage-stopped containers observed twice after 60 seconds of engine recovery. Preserve deliberate stops and subsequent stops (`tests/test_guard_dependencies.py`).
- Page after three failed container starts and once on recovery (`tests/test_guard_dependencies.py`).

**Disk and power**

- Check data and separate Docker drives every minute via `DiskWatch` unless `KAZMA_GUARD_DISK_WATCH=off`. Publish levels in state and status (`tests/test_guard_disk_watch.py`).
- Enter low at 15% or 20 GB, critical at 5% or 5 GB. Require both measures clear by 1% and 1 GB (`disk_level`).
- Page each level once naming document 512 MB floor, backups and database risks as applicable. Send recovery only after paging (`tests/test_guard_disk_watch.py`).
- Carry `pause_announced` signature across restarts until resume. Inherit disk announcements younger than six hours and remind afterward (`tests/test_guard_restart_pages_nothing_new.py`).
- Check batteries and USB UPS every 30 seconds via `PowerWatch`. Ignore absent batteries or `KAZMA_GUARD_POWER_WATCH=off`. Page battery operation once (`tests/test_guard_power_watch.py`).
- Pause gracefully at 30% without expiry or overwriting existing pauses. Lift only power pauses on restoration including reboot. Page each transition once (`tests/test_guard_power_watch.py`).

**Outside observer**

- Enable `OutsideWatch` only with restricted `.kazma/observer.key` of 32+ characters. Honor `KAZMA_GUARD_OUTSIDE_WATCH=off`. Use HTTPS except machine-local HTTP (`tests/test_observer_heartbeat.py`).
- Post every minute via one daemon sender, five-second timeout and skip while pending. Send `GUARD_USER_AGENT` on every guard request via `_request` (`tests/test_observer_heartbeat.py`).
- Allowlist `heartbeat_body` state, numbers, check names, commit, database, Docker, cloudflared, disk, power and receipts. Exclude details, chats, identities, paths and errors.
- Restrict `receipts_allowlist` to catalogued internal opening keys, timestamps and acceptance. Match `deploy/observer/src/receipts.js` (`tests/test_observer_heartbeat.py`).
- Log delivery state changes once. Show reached, rejected or unreachable in guard state and status. Resolve default state via `outside_watch._guard_state_path`.
- Combine pull and heartbeat in `deploy/observer/src/diagnose.js`. Flag missing heartbeats after 90 seconds. Supersede five-minute readiness failures with ready heartbeats 45 seconds later.
- Page third failed minute, remind hourly and recover once. Silence maintenance and retry unsent pages (`deploy/observer/src/incidents.js`).
- Protect status via Access and Worker token verification, denying unset configuration (`deploy/observer/test/observer.test.mjs`).
- Pair only after acceptance. Restrict empty file before storing install ID, key and address. Declare `store_registry.SECRET_FILE_NAMES` and share `OutsideWatch._load_key` format (`tests/test_outside_watch.py`).
- Sign Settings and digest summary reads without exposing key. Verify Worker behavior using D1 stand-in (`tests/test_outside_watch.py`).
- Provision personal Cloudflare via pinned `WRANGLER_VERSION`, initialize D1 and deploy `worker_source` from packaged Worker or checkout. Pass secrets through stdin (`tests/test_watch_setup.py`).
- Vault install-scoped `PAIRING_TOKEN_NAME`. Pair at `/v1/pair` using Bearer code, send timezone and test page. Preserve existing database, token and bot (`tests/test_watch_setup.py`).
- Keep `--update` noninteractive. Require `--move` for other pairings. With empty `PULL_URL` watch only paired heartbeats (`tests/test_watch_setup.py`, `deploy/observer/test/heartbeat_only.test.mjs`).
- Sign heartbeat, summary, settings, test and leave requests with `X-Kazma-Signature` v2 HMAC-SHA256 over newline-delimited version, timestamp, method, path then body (`deploy/observer/src/verify.js`).
- Require empty GET bodies and newline-free methods and paths. Match `signed_message` and `outside_watch._sign` against `tests/fixtures/observer/heartbeat_vector.json` (`tests/test_observer_heartbeat.py`).
- Reject cross-route signatures and v1 before reading keys for v1 requests. Keep `ACCEPT_V1` false (`deploy/observer/test/observer.test.mjs`, `deploy/observer/test/watch_settings.test.mjs`).
- Limit public report versions via `VERSION_RE`. Clean notes to 160 single-line characters without controls, direction marks, invisibles, active links or mentions (`deploy/observer/src/reports.js`).
- Mark reports unverified. Send cleaned plain-text email with ID/version subject and Telegram notice. Keep only report link active (`deploy/observer/src/reports.js`).
- Prefer `REPORTS_EMAIL_TO`, then owner alert email then `EMAIL_TO`. Prefer `REPORTS_TELEGRAM_CHAT_ID` over `TELEGRAM_CHAT_ID` (`deploy/observer/src/reports.js`).
- Group by leading error signature. Keep `report_triage` separate for rerunnable schema. Require Access, same origin and form HMAC for status writes (`deploy/observer/test/report_inbox.test.mjs`).
- Compare secrets as UTF-8 through `secret_compare.same_secret`. Reserve direct digest comparisons for stdlib document broker (`tests/test_secret_compare.py`).

