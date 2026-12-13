<!-- AGENTS.md, piece 33-alerts. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 33. Operational alerts

**Delivery paths**

- Send guard failures, unhealthy or unready services, crashes and pauses independently through stdlib Telegram `Notifier`. Include last stderr lines on child death.
- Route application problems through `observability/ops_alerts.alert()` with permitted Telegram fallback. Keep model fallback banners supplementary via `AlertDispatcher.post_banner`.
- Send one start/restart card including adapter connections and startup failures through `lifecycle_notifier`. Require explicit settings for starting/shutdown messages (`notifications.lifecycle.events`, `notifications.ops.channels`).
- Keep `deploy/observer` off-machine with independent bot. Deliver run incidents to originating chats with buttons via `send_message`, otherwise ops, plus bell.
- Keep swarm output separate via `/swarm config`. Warn on `SWARM_BOT_TOKEN`. Keep ops pages outside HITL cards and existing senders authoritative (`tests/test_alert_catalog.py`).

**Catalog and formatting**

- Register every ops key, lifecycle event, guard `_page` kind and Watch condition in `kazma_core/observability/alert_catalog.py`. Use placeholders for dynamic components (`tests/_alert_senders.py`).
- Provide severity, bilingual titles, page and same-sender recovery. Identify shared conditions and owners, justifying duplicate internal owners in `SHARED_OWNERS` (`tests/test_alert_catalog.py`).
- Regenerate `scripts/service/alert_catalog.json` and `deploy/observer/src/catalog.js` via `python -m kazma_core.observability.alert_catalog --write`. Verify with `--check` (`tests/test_alert_catalog.py`).
- Log `guard.page_kind_unknown` once and page anyway. Read Watch titles and severities from generated catalog (`deploy/observer/test/observer.test.mjs`).
- Share exact formatting across `alert_card.format_operator_card`, guard and `deploy/observer/src/card.js`. Preserve default output, source, reminder, recovery, duration and link via `tests/fixtures/alert_card/cards.json`.

**Incident ownership**

- Ask `alert_catalog.inside_hold` or guard `_inside_hold` for every shared condition. Defer to available owners and first delivered shared-owner page (`tests/test_one_page_per_problem.py`).
- Log held alerts as `[ops_alert_held]` or once per `guard.page_held` kind. Return false without sending recovery. Recheck database ownership each probe (`availability._held_by_another`).
- Leave guard loss to Watch while heartbeat acknowledgments continue. Keep both ownership implementations aligned through `tests/fixtures/alert_receipts/holds.json`.
- Record `opens_incident` pages by catalog entry, time and acceptance until `closed_by_key` recovery. Settle undelivered receipts with outages via `page_receipts.settle`.
- Serialize application receipts through one writer to `KAZMA_GUARD_PAGES_FILE`, stamping process start. Read only current-server receipts via `PageReceipts.kazma`.
- Keep guard receipts in state and report deferred acceptance via `on_delivered`. Carry both senders' receipts on heartbeats (`tests/test_one_page_per_problem.py`).
- Suppress Watch pages, recoveries and reminders covered by fresh delivered receipts via `ANSWERED_BY`. Persist `held_by` and preserve receipt-free heartbeat handling (`deploy/observer/src/receipts.js`).
- Page Watch-owned conditions and heartbeat loss naming open internal pages. Allow five minutes for missing or undelivered internal pages (`deploy/observer/src/incidents.js`, `deploy/observer/test/one_page.test.mjs`).
- Verify one page and matching recovery by replaying signed heartbeat scenarios through `deploy/observer/test/replay_scenario.mjs` (`tests/test_one_page_per_problem.py`).

**Cloudflare**

- Authenticate `/v1/cloudflare` via constant-time `cf-webhook-auth` against `CF_WEBHOOK_SECRET`. Return 503 when unset. Limit bodies to 16 KiB (`deploy/observer/src/cloudflare.js`).
- Acknowledge without paging SHA-256 duplicates or notices older than three days. Cap delivery at 20 pages hourly. Keep processing outside Kazma (`deploy/observer/test/one_page.test.mjs`).
- Catalog tunnel, Access, Worker and generic events bidirectionally. Strip control/direction characters from fallback messages and cap at 300 characters (`tests/test_one_page_per_problem.py`).
- Join matching incidents via `SAME_CAUSE` or wait `JOIN_WAIT_S` before standalone paging. Record witnesses, suppress duplicate Watch incidents and send one recovery (`deploy/observer/src/cloudflare.js`).

**Settings and receipts**

- Centralize alert controls under admin `/api/settings/alerts` and `?tab=alerts`. Require same-origin writes and atomic validation through `settings_validation` (`kazma_ui/settings_alerts.py`).
- Validate `notifications.ops.channels` against `ALERT_ROUTES`. Separate `ops_alerts.ALERTS_GROUP_KEY` and lifecycle settings from swarm routes (`tests/test_settings_alerts.py`).
- Default `ops_alerts.ALERTS_BOT_KEY` to `chat_bot`. Vault `ALERTS_BOT_TOKEN_KEY` as install-scoped and pair with `ALERTS_BOT_CHAT_KEY`. Never return tokens (`tests/test_alerts_bot.py`).
- Resolve `ops_alerts.alerts_bot` consistently across alerts and start cards. Route chat/group separately through `ops_alerts.telegram_route` and `ops_alerts.group_route`, explicitly choosing `bus_send_targets(skip_telegram=)`.
- Refresh guard `ops_alerts.pager_credentials` after `_NOTIFY_REFRESH_S`. Fall back to chat bot on alerts-bot refusal and retain failed outcome (`tests/test_alerts_bot.py`).
- Validate Telegram before save via `ops_alerts.check_alerts_bot`. Refuse unknown tokens with 400 `bot_refused`. Save and explain inaccessible chats (`tests/e2e/test_settings_alerts_browser.py`).
- Accept numeric or public @name `guard.telegram.chat_id` for guard and fallback. Preserve through settings restore. Record token-free time, outcome, title, chat and credential source (`tests/test_guard_pager_test.py`).
- Include first card line in `notify.sent` and `notify.failed`. Require fresh guard heartbeat and `pager_test` capability before `guard_pager.request_test_page` (`tests/test_guard_pager_test.py`).
- Send one threaded `guard.test_page` via `PagerTest` using refreshed credentials. Poll guard-test outcomes and expire after five minutes without late sending (`tests/test_guard_pager_test.py`).
- Use pairing tokens once without storing, logging or returning. Push `notifications.watch.email_to` and operator timezone via `push_watch_settings` (`tests/test_settings_alerts.py`).
- Bind v2 signatures to settings, test-page and leave routes using `outside_watch._signed_post`. Reject stale requests and throttle tests to 20 seconds (`deploy/observer/test/watch_settings.test.mjs`).
- Unpair on acceptance or `unknown_install` only. Clear install settings on unpair and incidents, notes and Cloudflare notices on forget (`deploy/observer/src/watch_settings.js`).
- Use configured zone or UTC for Watch cards. Apply latest install settings to Cloudflare cards. Email configured recipients when binding exists (`deploy/observer/test/watch_settings.test.mjs`).
- Default `notifications.ops.notices_to_chats` on. When off send info/success to bell only via `AlertDispatcher.post_banner`, always delivering problems and recoveries (`tests/test_settings_alerts.py`).
- Decide notice routing off-loop via `_deliver_from_the_loop`. Acknowledge intentional bell delivery through `on_delivery` (`tests/test_settings_alerts.py`).
- Combine seven days of application receipts, guard logs and Watch `/v1/summary` via `observability/recent_alerts.py`. Exclude held entries and identify unreadable sources (`alert_catalog.entry_for`).
- Report one outcome via `ops_alerts._Receipt` to receipt log, open incident callback then caller. Distinguish delivered, failed, uncertain and intentionally withheld (`tests/test_settings_alerts.py`).
- Keep receipt lines separate from digest markers. Centralize guard send outcomes through `Notifier._heard` for pager state and deferred callbacks (`tests/test_guard_pager_test.py`).
- Flow intact alert cards through up to three CSS columns of at least 320px in `.alerts-grid` (`test_the_alerts_cards_leave_no_holes_at_any_width`).

**Transport failures**

- Route direct Telegram and bus adapter alert/lifecycle sends through `observability/send_retry.py`. Retry only failed connections, DNS, TLS or HTTP 429/502/503/504 (`tests/test_alert_sends_retry_a_short_drop.py`).
- Limit attempts to three, waiting two then five seconds. Respect 429 retry delays through 30 seconds. Never replay uncertain timeouts or resets (`observability/send_retry.py`).
- Log `failure_kind` without exception text. Record attempted failures, exposing undelivered alerts in bell until same-key delivery via `ops_alerts._say_lost` (`tests/test_alert_sends_retry_a_short_drop.py`).
- Bind server loop at startup and unbind last at shutdown via `ops_alerts.bind_server_loop`. Dispatch worker alerts on that loop (`tests/test_ops_alert_delivery.py`).
- Count only explicit platform acceptance. FanOut succeeds on any acceptance, Null always fails. Use permitted Telegram fallback when bus fails (`tests/test_ops_alert_delivery.py`).
- Test saved routes unthrottled through `ops_alerts.send_test_alert` from worker to server loop. Report individual outcomes outside weekly counts. Treat as blocking (`tests/test_ops_alert_delivery.py`).
- Escape backslashes first in `telegram_bus._escape_md` and reverse escaping on plain fallback (`tests/test_telegram_bus_backslash.py`).

**Acquisition monitor**

- Reconcile journals every 15 seconds via `web_acquire.monitor`. Persist CAS observations before `ops_alerts.alert`, merging outcomes and saved-result links into existing bell (`tests/test_acquisition_monitor.py`).
- Detect stalls from stage/count/effect progress, leaving jobs untouched. Separate fresh balances, HTTP failures and allowances without probes. Restrict controls to admins (`tests/test_acquisition_monitor.py`).
- Suppress initial terminal history and `_AGENT_RUN_KINDS`. Settle agent and deleted/evicted job alerts at next scan via `_collect` (`tests/test_acquisition_monitor.py`).
- Remove finished crawls for deleted libraries through `crawl_jobs.forget_library` and `monitor._forget_gone_crawls`. Retain all and report once on unreadable libraries (`_gone_libraries`).
- Page monitor failure with cause after five minutes without successful checks. Follow with `acquisition.monitor_recovered` (`tests/test_acquisition_monitor.py`).
- Persist callback acceptance, refusal or uncertainty. Never replay unknown delivery after crashes. Honor pytest scheduler gate and join before store closure (`tests/test_acquisition_monitor.py`).
- Read research and Knowledge deep links from incoming template attributes before history updates (`tests/js/test_research_alert_visibility.js`, `tests/e2e/test_acquisition_alerts.py`).

**Guard and backup signaling**

- Read environment then settings via `_NOTIFY_LOOKUP` child using install interpreter and folder. Keep application imports and environment loading outside guard. Disable under pytest (`_settings_lookup_allowed`).
- Count `notify.skipped` and `notify.failed` in digest. Hold up to 20 credential-blocked pages and send marked delayed before next page or probe (`Notifier._held`).
- Never raise from `ops_alerts.alert`. Default `KAZMA_OPS_ALERT_COOLDOWN_S` to 900 per key. Keep lifecycle active under `KAZMA_OPS_ALERTS=0`.
- Name failing 503 dependencies via `probe()`. Collapse matching restart pages during cooldown and send one recovery after unhealthy termination (`Notifier`).
- Alert `backup.pg_dump` with reason and `backup.pg_offsite` on failures. Count successes weekly without paging (`tests/test_pg_offsite_fresh_install.py`).
- Copy dumps only to `restic_repo.configured_repos`, requiring remote configuration or local repository/passphrase. Preserve configured destination failures (`tests/test_pg_offsite_fresh_install.py`).

