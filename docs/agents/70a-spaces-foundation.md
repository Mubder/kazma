<!-- AGENTS.md, piece 70a-spaces-foundation. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 70. Spaces and row security (`kazma_core/spaces/`)

**Scope and row work**

- Bind space, asker and tenant together with `bind_scope`. Declare install work with `install_work(reason)` and read no space (`spaces/scope.py`).
- Use `require_scope` or `require_space_id`. Unbound requests resolve to the owner only without enforcement. Otherwise propagate `NoSpaceBound` (`spaces/scope.py`).
- Never add a default tenant fallback. Install work requiring `OWNER_SPACE_ID` must explain why (`tests/test_no_space_no_data.py`).
- Read unscoped stored records as the owner's via `space_of_record`. Resolve omitted parameters with `space_named_or_bound` to owner before enforcement, bound space afterward (`spaces/scope.py`).
- Cache `identity.ENFORCED_KEY` in `spaces_enforced`. Scope lookup reads no settings (`spaces/scope.py`).
- Run each job, recovery or spool row under `work_of` or `work_of_async`. Refuse absent or erasing spaces (`spaces/row_work.py`).
- Keep member askers, otherwise use `acting_account`. For personal acts recheck `resolve_act_of` after waits and refuse departed askers (`spaces/row_work.py`).
- Wrap statements naming the row's space in `statements_of` without rebinding. Use `row_statements` for internal copies (`spaces/row_work.py`).
- Use internal rows' spaces only for install or unbound work. Preserve request scope, report mismatches as `cross` and distrust hidden deletes via `door_hides` (`spaces/row_work.py`).
- Use `install_statements(reason)` only for install queries without request IDs. Start all-space loops in `install_loops` (`spaces/row_work.py`).
- Enter each row's space separately. Never retain scope across `yield`. Leave scope unchanged without enforcement (`spaces/row_work.py`).
- Declare INSTALL, ROWS with space sources, ACTS_FOR_A_SPACE and BINDERS. Never bind from request text (`tests/test_row_work_gates.py`).

**Postgres checkout reporting**

- Call `checkout` first for each local shared, checkpoint, mirror and pgvector connection. Count pool, caller, door and reason without identifiers or rows (`db/space_doors.py`).
- Report without sending or refusing. Count failures, warn once and log each new unbound caller once. Respect `KAZMA_SPACE_DOOR_REPORT=0` (`db/space_doors.py`).
- Append `space_doors.json` during maintenance and shutdown. Review new entries with `scripts/space_doors_report.py --since` after deploys (`db/space_doors.py`).
- Register connections or justified install logins in MADE, callers in CHECKOUTS and forwarding helpers in `space_doors.DOOR_FUNCTIONS` (`tests/test_space_doors_gates.py`).
- Declare unbound callers, checkout functions and remediation step in KNOWN_OPEN. Remove resolved entries (`tests/_space_door_lists.py`).

**Row policies and rights**

- Give every `KAZMA_PG_TABLES` table and configured vector table one RULES entry. Regenerate `deploy/postgres/kazma_app_role.sql` rights with `_role_sql_rights` (`db/row_security.py`).
- Grant install tables nothing. Limit intake mutex rights. Grant space rights only on tables with enabled, unforced PUBLIC `kazma_space_rows` policies (`db/row_security.py`).
- Limit audit and job events to SELECT and INSERT, reservations to SELECT. Deny blob DELETE (`db/row_security.py`).
- Compare rows with `public.kazma_space_id()` using C collation and catalog equality. Map blank row spaces to default and raise 42501 for missing transaction space (`db/row_security.py`).
- Read `_membership` from `pg_auth_members`. Grant `kazma_app` SET without inheritance on `kazma_space`, which belongs to no role (`db/row_security.py`).
- Apply as table owner only, one transaction per table, bounded retries and 300 ms lock waits. Add checkpoint space defaults without bound space (`db/row_security.py`).
- Report unrepairable grants and functions. Keep `Applied.unresolved` incomplete for role, function or schema findings (`db/row_security.py`).
- Revoke PUBLIC execution of `KAZMA_PG_FUNCTIONS` at DDL, apply and every whole restore. Verify revocation and fail on residual access (`pg_backup.revoke_public_execute`).
- Apply policies after `ensure_schema` and checkpointer setup only after process application and database confirmation. Preserve store sessions and avoid extra queries when disabled (`db/row_security.py`).
- Use qualified `_HOLDS_RULES_SQL` and pinned `_apply_table`. Recreate foreign policies and checkpoint defaults by checking definitions and dependency edges (`db/row_security.py`).
- Accept alternate addresses only via `--url-from`. Run full `rows` and `prove` scans when idle. Count missing space columns as owner rows (`scripts/row_security.py`).
- Report unregistered spaces. Prove as the space role. Expose catalog checks through doctor and migration checks separately from runtime arming (`scripts/row_security.py`).

**Space connections**

- When armed, call `checkout_space` before sending. Reject absent or malformed scope with `NoSpaceBound`. Never substitute another store (`db/postgres_pool.py`).
- Send install work through the owner pool. Use an equally sized `kazma_space` pool for spaces only when armed (`db/postgres_pool.py`).
- Append `search_path=public,pg_temp`, empty `kazma.space` and role last after address options. Prove unqualified names resolve to public tables (`row_security.space_conninfo`).
- Verify each connection's role. Begin, set transaction space and read `current_user` together. Close and reject wrong-role connections (`db/postgres_pool.py`).
- Refuse second transactions and expired cursors. Roll back unfinished held connections. Reject nested install and space checkouts without explicit declarations (`db/postgres_pool.py`).
- Only `ConfigStore._pg_access` declares nested settings work. Read mirror region and conflict policy before checkout (`tests/test_pg_space_pool.py`).
- Close cursors, unlisten, release advisory locks, reset settings and role, discard temporary objects. Preserve prepared statements (`row_security.end_space`).
- Report failed space logins, wrong roles and pool exhaustion once per minute separately from owner database outages (`db/postgres_pool.py`).
- Use shared held tuple connections until close for local mirror and pgvector when armed. Keep external connections independent (`tests/test_pg_armed_flows.py`).
- Run worker metrics and full chat cache loads as install work. Without arming, preserve existing shared-pool traffic (`tests/test_pg_space_pool.py`).

**Checkpoint scope and database identity**

- Ask `checkpoint_door` per checkout. With enforcement, stamp space transactions even unarmed. Otherwise preserve ordinary traffic when unarmed (`checkpoints_pg.py`).
- Await unprepared BEGIN and set_config together, then commit or roll back. Never call synchronous senders on the loop (`checkpoints_pg.py`).
- When armed, reject unbound work. Open the async space pool lazily on its loop, verify roles and reset each connection (`checkpoints_pg.py`).
- Reject closed or closing pools before opening either space half, under lock and after opening. Close racing halves and raise `PoolClosed` (`tests/test_checkpoint_doors.py`).
- Restore swallowed pool cancellation once via `_check_kept_cancel`. Preserve timeout semantics (`checkpoints_pg.py`).
- Use thread records for each saver call and bound space for threadless calls. Enter each listing step separately and yield outside scope (`stores/checkpoint.py`).
- Never hold space context across LangGraph yields. Refuse latest-preserving `aprune` in space transactions. Fork moved chats under target scope without restamping (`tests/test_pg_checkpoint_spaces.py`).
- End each whole apply with set-based checkpoint backfill from read-only `thread_scopes.db`. Correct wrong stamps, using NULL for owner (`db/row_security.py`).
- Load records once into temporary storage. Bound statements under schema lock. Check database identity separately outside the lock (`db/row_security.py`).
- Refuse incomplete, missing or unreadable records without changing rows. Warn on uncertain database identity. Report `not_backfilled` elsewhere with remedy and exit 1 (`db/row_security.py`).
- Use only `availability.kazma_database` for backfill, mirror and vector identity. Compare addresses without I/O unless armed or applying with `by_identity=True` (`tests/test_kazmas_own_database.py`).
- Compare alternate databases by matching system identifiers and database names. Physical copies count as local. Reject inconclusive reads and restarts between reads (`tests/test_kazmas_own_database.py`).
- Honor caller timeout and cache failures for 30 seconds. Retain definitive answers only. Never access uncertain targets independently as owner (`tests/test_kazmas_own_database.py`).
- Raise outages for unavailable identity servers. Refuse indeterminate responses separately and retry identification later (`state_backend._store_away`).

**Arming and recovery**

- Call `arm_at_start` once after reading enforcement, via `eventloop.run_where_no_loop`. Deliver alerts through `eventloop.calling_loop` (`db/second_lock.py`).
- Require Postgres, `KAZMA_PG_ROW_SECURITY=1`, stored enforcement, completed apply including backfill, successful proof and sufficient connections before `row_security.arm()` (`db/second_lock.py`).
- Count shared and checkpoint pools with equal space halves, same-server external mirror and ten extra connections. Subtract reserved and other database usage (`db/second_lock.py`).
- Declare every pool size by name. Report budget overages with numbers (`tests/test_second_lock_arming.py`).
- Compare every local memory table against mirror and vector copies. Block arming for mismatched spaces, unscoped memory or uncertain targets (`memory/copy_spaces.py`).
- On failed arming, warn, alert `spaces.second_lock_not_armed` and open a problem. Never arm later during that process (`db/second_lock.py`).
- Record changes under lock in `second_lock.json` with process identity and no address. Treat stale or missing server records as unknown (`db/second_lock.py`).
- Read prior state and `identity.enforcement_enabled` before recording. Alert SWITCH_GONE for missing switches after arming, unreadable records or enforced multi-account installations (`db/second_lock.py`).
- Report unreadable settings or accounts as SWITCH_UNREAD. Retry every 15 minutes and resolve via `identity.accounts_besides_owner`. Keep ordinary owner-only starts quiet (`db/second_lock.py`).
- Disarm only when Spaces switches off. Alert `spaces.second_lock_disarmed` and keep the problem open until a successful restart (`db/second_lock.py`).
- Check rules every 15 minutes while armed. Send space driver errors to `space_right_refused`. Trigger checks for 42501 or mirror rollback once per minute (`db/second_lock.py`).
- Skip checks during outages. Propagate outages to maintenance or notify availability from refusal threads. Never classify outages as drift (`db/second_lock.py`).
- On drift, run whole apply, remove openings and reread. Require a clean check before `spaces.second_lock_put_back` and name repairs (`db/second_lock.py`).
- Report remaining blockers via `spaces.second_lock_not_in_place` and an open problem naming each. Keep enforcement armed (`db/second_lock.py`).
- As owner, warn per repair. Remove foreign permissive policies affecting the space role directly, via memberships or PUBLIC. Preserve unrelated and restrictive policies (`db/row_security.py`).
- Revoke excess role grants, foreign schema usage, schema CREATE, PUBLIC table and column rights, SUPERUSER and BYPASSRLS. Verify revocations (`db/row_security.py`).

**Catalog proof**

- Pin owner reads to `pg_catalog,pg_temp`, qualify catalog relations and scope cursor changes with `_pinned_path`. Flag shadow names and enabled event triggers (`db/row_security.py`).
- Check role, membership, rights including column ACLs, policies by OID, row security, schema CREATE, default privileges, foreign relations and accessible SECURITY DEFINER functions (`db/row_security.py`).
- Check function bodies, language, ownership, volatility, invoker and settings against `KAZMA_PG_FUNCTIONS`. Verify rewrite rules, triggers and dependencies (`db/row_security.py`).
- Compare reference flags, columns, defaults, constraints, indexes, triggers, policies, rules, dependency identities and definitions, inheritance, publications and statistics via `_shape_differences` (`db/row_security.py`).
- Block extra or changed objects. Note absent uncreated objects and flag nonstandard collations separately. Refuse truncated catalog rows and uniquely name query columns (`db/row_security.py`).
- Flag foreign public routines and operators. Trust only Kazma functions and named superuser-owned extension members, including casts, classes, vector types and methods (`db/row_security.py`).
- Qualify advisory locks and hash functions through `pg_catalog` with bigint seeds. Qualify parameterized functions or explicitly cast arguments (`tests/test_row_security_rules.py`).
- Build one reference per process on the same server from template0. Run actual MAKERS on `public,pg_temp`, `apply(mark=False)`, inspect, cache and drop (`db/reference_schema.py`).
- Declare every `ensure_schema` caller in MAKERS or OUTSIDE_THE_RULES. Reuse `make` in tests. Bound statements respecting address timeouts (`db/reference_schema.py`).
- Hold `_MAKERS_LOCK` from creation through drop without idle timeout. At startup and creation remove only disconnected, unlocked references older than ten minutes (`db/reference_schema.py`).
- Treat reference failures including timeouts as coded findings. Require CREATEDB and existing space role. Checks never create roles (`db/reference_schema.py`).
- Require superuser creation from template0 with pgvector. Reject foreign ownership, connections, missing vector or other objects before running makers (`deploy/postgres/kazma_vector_template.sql`).
- Identify template failures with owner or creation script. Carry `REFERENCE_REASONS` through arming, checks, preconditions and bilingual remedies (`tests/test_pg_second_lock_arming.py`).

**Accounts and visibility**

- Check `second_lock.precondition` before each new Postgres account, independently of switching. Require current arming and clean rules. Mark SQLite inapplicable (`tests/test_second_account_preconditions.py`).
- Use server state locally and live process records elsewhere. Give every failure a reason code, `_CLOSES` remedy and English and Arabic wording (`tests/test_second_account_preconditions.py`).
- List missing preconditions under People forms using localized titles and reasons. Use `unchecked` for failed checks and auto-direction server data for unknown codes (`tests/e2e/test_people_page_browser.py`).
- Show requested but unarmed, disarmed and unresolved rules to admins. Localize Dashboard and API reasons. Keep logs and daily digests English (`open_problems._second_lock`).
- Explain residual manual repairs wherever automatic repair is described, in both languages (`test_what_closes_a_rule_not_in_place_stays_true_when_read_later`).
- Show doctor’s bilingual runtime verdict from the live server record alone. Never infer runtime arming from catalog checks (`second_lock.running_kazma`).
- Change accounts, spaces and membership through one `update_registry` atomic update. Always include sole admin owner and default space. Persist nothing for one account (`spaces/identity.py`).
- Keep personal spaces single-member. Raise `IdentityUnavailable` for unreadable registries. Run identity helpers off-loop (`spaces/identity.py`).
- Read legacy accounts through `platform_rbac._load_users_from_store` and update atomically via `platform_rbac._update_users`. Never call its internal saver externally (`tests/test_identity_store.py`).

**Routes, tabs and turns**

- Declare row, folder, install, derived or host scope in `SPACE_RULES` with behavior and content columns (`tests/test_store_space_rules.py`).
- Classify every route in `route_scopes.py` as install, space, account or open (`tests/test_route_scopes.py`).
- When enforced, check install routes through `auth.principal_allows` and `kept_from_the_install`. Require admin even for tokens unless justified in `MEMBER_INSTALL_ROUTES` (`tests/test_member_install_routes.py`).
- Limit exceptions to member-safe pages or explicit space checks. Document pre-role protection. Check `kazmaInstallSettings()` before calling from pages (`tests/test_member_install_routes.py`).
- Map shared secrets, API tokens and loopback login to owner, local sessions to users and OIDC to no account. Refuse unlinked access under enforcement (`tests/test_sign_in_is_an_account.py`).
- Check membership before every handler through `space_for_request`. Return identical 403 `not_a_member` for missing and unauthorized spaces (`tests/test_web_request_space.py`).
- When unenforced, accept unchanged ambient tenants and require membership for other named spaces. With enforced anonymous access, refuse other spaces (`tests/test_web_request_space.py`).
- Require explicit spaces on API and socket requests. Render unnamed page GETs for the first membership. Test page load followed by named requests (`tests/test_web_request_space.py`).
- Only when enforced, name each tab’s space via `X-Kazma-Space` or query. Reload remembered spaces only for matching accounts and listed memberships (`tests/js/test_space_scope.js`).
- Name the space in every address the browser loads itself, through `kazmaSpaceUrl` or `data-space-named` (`tests/test_space_named_addresses.py`).
- Discard other accounts’ remembered spaces and clear on sign-out. Read account and membership metadata from the rendered page (`tests/e2e/test_remembered_space_browser.py`).
- Scope browser location data by account and space via `kazmaSpace.storageKey` or chat ID. Declare each new key (`tests/test_browser_storage_keys.py`).
- Use `refusal_page.answers_with_page` for every middleware refusal. Require both page path and browser navigation. Keep API refusals JSON (`tests/test_refused_page_navigation.py`).
- Localize refusal pages with browser-safe `_same_site_path` exits. Keep open routes reachable without bound asker for unlinked or spaceless accounts (`tests/test_refused_page_navigation.py`).
- Record thread space and opener once. Run every graph inside `turn_segment_budget` using recorded scope. Preserve absent entry tenants (`tests/test_turn_scope_bound.py`).

**Verification**

- Cover each space route and tool or identify its pending plan item. Register CASE_MODULES and lower PENDING_BASELINE together (`tests/test_space_matrix.py`).
- Run enforced real routers behind tenant middleware with stubbed engines. Include armed Postgres and detect every foreign result regardless of fixture origin (`tests/test_space_matrix.py`).
- Run Postgres suites unarmed and on a fresh database with `KAZMA_TEST_SECOND_LOCK=armed`. Reapply and rearm per module without backfill (`tests/test_postgres_suite.py`).
- Verify armed and unarmed differences using cross-space store reads, raw SQL and unbound statements (`tests/test_pg_armed_is_armed.py`).
- Bind realistic scopes for requests, threads and private passes. Seed and inspect as install work. Declare explicit Spaces-off cases (`tests/_as_request.py`).
- Use `not_armed` or `lock_armed` for test overrides. Pair disarmed controls with armed behavior where applicable (`tests/test_armed_state_declared.py`).
- Exercise armed chat moves, role loss, readiness, deep health and audit pruning (`tests/test_pg_second_lock_faults.py`).
- Compare outcomes, warnings and changed rows across isolated armed and unarmed maintenance processes covering three spaces. Include missing declarations as controls (`tests/test_pg_sweeps_armed.py`).
- Use disposable product-created installations with owner, members, shared spaces and links. Require startup arming for Postgres. Restart each cycle without PYTEST variables (`scripts/spaces_soak.py`).
- Exercise real routers, middleware, approved registry tools with stub models, libraries, documents and eligible swarm work in every space (`scripts/spaces_soak.py`).
- After cycles and restarts, scan complete stores and folders, mapping marked rows through `_row_space`. Verify member, nonmember, unnamed and unbound reads (`scripts/spaces_soak.py`).
- Require recent markers in expected rows and reads. Include empty work, wrong writes and per-store cross-space and unbound leak controls (`tests/test_spaces_soak_harness.py`).
