<!-- AGENTS.md, piece 70f-spaces-limits-features-shared. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Personal daily limits**

- Skip extra reads without enforcement. Apply personal, people-default then shipped limits of 3,000,000 tokens and $1.00. Require explicit personal limits for admins (`spaces/daily_limits.py`).
- Count all tokens and known-price dollars. Zero disables that limit. Read `llm_ledger.usage_of` by asker since `cron.timezone` midnight. Refuse uncountable usage (`spaces/daily_limits.py`).
- Check turn admission off-loop at iteration zero after install checks. Let admitted turns finish within turn budgets. Refuse excess out-of-turn calls (`tests/test_person_daily_limit.py`).
- Enforce `call_refusal` in resilient chat and X Studio. Hold refused X work and ledger answered calls (`tests/test_person_daily_limit.py`).
- Allow over-limit turns only with verified own keys for `_turn_client`. Unreadable credentials grant nothing. Keep standalone calls refused (`tests/test_member_own_keys.py`).
- Apply `hold_to_own_keys` first in every graph node. Preserve restrictions through subagents, synthesis and failover. Refuse install-key calls with localized `daily_limit` (`tests/test_member_own_keys.py`).
- Declare all direct and table-based tool environment key readers in PAID_KEY_READERS with spending controls. Register paid tools in INSTALL_PAID_TOOLS (`tests/test_install_paid_tools.py`).
- In own-key-only turns refuse explicitly paid image providers before approval and execution. Route automatic and default images to keyless providers (`tests/test_install_paid_tools.py`).
- Disable paid acquisition providers, proxy and E2B. Persist `own_keys_only` in crawl journals and restore on every resume (`tests/test_install_paid_tools.py`).
- Check document asker limits before remote salvage. Retain local extraction on refusal. Exempt remote recall embeddings and out-of-turn speech (`tests/test_install_paid_tools.py`).
- Check every model call or forwarded chat method through `call_refusal` or `verdict`, or declare why exempt (`tests/test_model_calls_checked.py`).
- Let admins set individual and default limits in People. Audit changes, expose spend and counts and delete limits with accounts (`tests/e2e/test_person_daily_limit_browser.py`).
- Require functioning ledger and resolved nonadmin limits for additional accounts (`daily_limits.precondition`).

**Features**

- Declare every page, route, tool, command, loop and connected account in `spaces/features.py` or justified ALWAYS_ON or INSTALL groups. Reject stale entries (`tests/test_feature_grants.py`).
- Every People switch closes a door; one with no route, tool or admission names its doors in `SWITCH_DOORS` (`tests/test_feature_grants.py`).
- Grant admins all features except switchable Development. Default members to documents, knowledge, research, web, images and voice. Audit People changes. Preserve host restrictions (`tests/test_feature_grants.py`).
- Skip checks and reads without enforcement. Validate stored switches against feature table before adding accounts (`tests/test_feature_grants.py`).
- Apply route features plus ALSO_NEEDS alongside host checks. Return localized 403 `feature_off` pages. Reject sockets with 4403 at handshake (`tests/test_feature_grants.py`).
- Use rendered grants for sidebar, shortcuts and palette. Check tools on offer and execution including MCP, workers and environment notes (`tests/test_feature_grants.py`).
- Match command handlers including bot names and prefixes. Check claimed commands and INTENT_HANDLERS. Localize refusals with catalog-matched NAMES (`tests/test_feature_grants.py`).
- Map INTENT_ACTS and check primary work via `intent_feature_plan`. Announce disabled deep research, executable acts and explicit commands before work in both languages (`tests/test_feature_off_says_so.py`).
- Offer one quick lookup when Web permits. Never substitute work automatically. Suppress loose plans silently. Require `research_on` for every research hint (`tests/test_feature_off_says_so.py`).
- Explain every switch bilingually in People, including Web access independently of Research (`tests/test_feature_off_says_so.py`).
- Declare ADMISSIONS or reasons in NO_ADMISSION. Check `work_refusal` for recorded asker at research, posting, dispatch, firing, socket and document stage boundaries (`tests/test_feature_admissions.py`).
- Record booker and crawler asker. Recheck every crawl page and resume. Apply space rules to system work. Preserve data when disabled (`tests/test_feature_admissions.py`).
- Leave X posts due, interrupt crawls for Resume and fail documents with Retry. Retry document identity outages as `metadata_unavailable` (`tests/test_feature_admissions.py`).
- Use `real_features` for feature tests. Grant ordinary test accounts all features preserving admin Development. Import app builders before overriding enforcement (`tests/test_feature_grants_in_tests.py`).

**Shared spaces and project folders**

- Require enforced admin creation and record creator as owner. Default to sandbox without host tools. Create project workspace first and remove on registry failure (`tests/test_shared_spaces.py`).
- Require absolute existing local directories. Reject device paths, shares and intersections with owned paths, owner workspaces or other roots by real path and identity (`tests/test_shared_spaces.py`).
- Recheck `project_folder.check_at_use` at every root resolution including task and approval resumes. Propagate `RefusedBeforeEffect` before access. Localize PROBLEMS (`tests/test_shared_spaces.py`).
- Collect install, data, home, custom stores, vectors, documents, research, setup, upgrade, engine, backup and extra roots via `kazma_owned_paths`. Reject unreadable sources (`tests/test_project_folder_owned_paths.py`).
- Serialize checks through recording via `_CREATE_LOCK`. Ignore orphan workspace rows and remove them before creation (`tests/test_project_folder_owned_paths.py`).
- Reserve extra roots and folder grants for owner space including preflight. Restrict suggestions to admins. Scope trees and bookmarks locally without fallback (`tests/test_shared_space_machine_folders.py`).

**Membership and departure**

- Allow admin additions, personal departures and owner or admin removals. Preserve last owner. Audit changes and notify additions and removals (`tests/test_space_membership.py`).
- Explain consequences bilingually before departure, removal or deletion. Forget departing entries across affected spaces. Preserve messages, unrelated facts and owned documents (`tests/test_space_membership.py`).
- Revoke shared document access through both stores after membership removal. Audit `revoke_member` (`tests/test_document_listing_queries_are_joined.py`).
- Validate on a copy, journal forget before changing membership, then mark applied. Return 503 `forget_failed` on failure (`tests/test_member_forget_converges.py`).
- Converge missing or interrupted forgets for departed entries only. Never replay against current members. Announce completion only after `entry_forgotten` (`tests/test_member_forget_converges.py`).
- Use `may_act_here` for enabled existing members of nonerasing spaces. Reserve membership-only checks for declared request and forget paths. Recheck OAuth finishers (`tests/test_departure_ends_everything.py`).
- Notify `departures.note` on identity updates including disablement, deletion, restored access and erase closures. Install `departure_ends` on server loop at startup (`tests/test_departure_ends_everything.py`).
- Bound turn cancellation, stop children and long tasks, end approvals, swarm and research work. Record localized `asker_left`. Leave erasing spaces to erase (`tests/test_departure_ends_everything.py`).
- Recheck tools, immediate and outbox replies via TURN_OF_KEY, push and approval recipients. Skip disabled approvers or owners and route applicable decisions to admin (`tests/test_departure_ends_everything.py`).
- Close departing chat, voice and Dashboard sockets with 4403. Wake attached streams. Check membership on new connections, turn starts and resumes (`tests/test_departed_connections_closed.py`).
- Notify `departures.signed_out` on session termination. End affected streams and close sockets across spaces with 4401, respecting kept sessions. Reject deleted accounts (`tests/test_space_erase_leftovers.py`).
- Close departed cards first. Deny chat through decision writer as `departed` by `kazma:asker_left`. Retain ended gates, journal and transcript with localized reason (`tests/test_departed_cards_close.py`).
- Deny bridge and swarm requests. Run watchdog cleanup before parking or timeout even with expiry disabled. Explain and stop affected turns and tasks (`tests/test_departed_cards_close.py`).
- Check `identity.asker_left` first at startup and expiry, including owner space. Stop running or waiting tasks with children in scope. Never park or resume (`tests/test_departed_work_does_not_resume.py`).
- Check `notices_reach_person` before paused, unknown-outcome or child-ending notices (`tests/test_task_resume_gates.py`).
- Never substitute acting accounts for departed askers. Allow designated task cancellation or rejection. Reserve acting fallback for nonperson work (`tests/test_departed_members_work_refused.py`).
- Catch `work_scope` refusals at every caller. Record departed or erasing reasons. Distinguish `AskerDisabled` (`tests/test_departed_queued_work_stops.py`).
- Pause disabled creators' scheduled jobs, booked posts and memory model tasks. Leave crawls resumable. Stop other work with recorded reasons (`tests/test_departed_queued_work_stops.py`).

**Development and navigation**

- Grant shared Development individually only in project folders. Exclude admin tools. Explain and confirm bilingually. Send always-ask decisions to admin, preserving ordinary approval rules (`tests/test_development_per_person.py`).
- Allow members only justified MEMBER_DEVELOPMENT tools. Block host project execution, shell, tests, formatting, lint, metrics and MCP on offer and call (`tests/test_member_runs_no_project_code.py`).
- Run member Git through `git_command_env` without hooks, verification scripts, fsmonitor, pager, editor, signing or external and file transports (`tests/test_member_runs_no_project_code.py`).
- Reject repository filters, merge drivers, diff programs and includes before execution. Deny member writes under `.git` regardless of grants (`tests/test_member_runs_no_project_code.py`).
- Remove machine credentials, agents, helpers, askpass, SSH keys and configuration from Git and shell outside owner space. Refuse shared filesystem MCP universally (`tests/test_member_runs_no_project_code.py`).
- Check `mcp_asks_here` at approval floor and executor. Outside admin personal space require per-call cards for permitted MCP reads and tools regardless of trust (`tests/test_member_runs_no_project_code.py`).
- Refuse, card or classify each shared admin Development tool through MEMBER_DEVELOPMENT or ADMIN_SHARED_OWN (`tests/test_member_runs_no_project_code.py`).
- Show tab space kind and name without switcher. Offer New private chat from shared spaces, opening an empty personal thread (`tests/js/test_space_scope.js`).

**Document moves**

- Require enforced membership in both spaces via `move_rule`, one personal and one shared. Restrict moves to owners' explicit page actions (`tests/test_document_moves.py`).
- Use target intake, then unindex and tombstone source. Reserve MOVE_REASONS for moves. Record actor, time and former title on removal from shared space (`tests/test_document_moves.py`).
- Lock each document through retirement. Journal unique attempts by ID before work. Return 409 for concurrent moves or multiple versions (`tests/test_document_move_safety.py`).
- Undo only newly created copies while source survives. Settle interrupted moves at worker startup. Remove completed attempts (`tests/test_document_move_safety.py`).

**Chat moves**

- Require opener ownership and `move_rule`. Exclude gateway chats and shared chats with other writers. Fork fresh session and thread IDs. Never transfer memory (`tests/test_chat_moves.py`).
- Rate-limit, shield and journal before work. Recheck under thread mutation lock. Reject active, interrupted, pending-plan or unfinished swarm work (`tests/test_chat_moves.py`).
- Check checkpoint and live approval gates. Refuse unreadable or pending decisions. Recheck running turns before handover and deletion (`tests/test_chat_moves.py`).
- Record thread, `copied_at` and personal keep-out first. Copy shared files under fresh IDs, respect quotas and relink without overwriting (`tests/test_chat_moves.py`).
- Rebuild checkpoint from row questions and one final answer per turn with target identity only. Write boundary then row (`tests/test_chat_moves.py`).
- Recheck permissions immediately before handover. Lock both chats, verify messages, store copy, compare-and-set journal stage and mark source deleted together (`tests/test_chat_move_decisions.py`).
- Reject racing writes or changed messages. Compare counts, times and checkpoints of both sides before deletion and settlement. Use `delete_if` inside deletion (`tests/test_chat_move_decisions.py`).
- Retain valid copies and remove unchanged sources. Retract unhanded or superseded copies only while unchanged. Preserve changed sources and warn on conflicting changes (`tests/test_chat_move_decisions.py`).
- Protect deleted or forgotten copies. Never restore user deletions. Lift only move-created keep-outs after pending forget when retaining shared chat (`tests/test_chat_move_decisions.py`).
- Reconcile source before sharing. Preserve exclusions under both keys. On take-out forget and exclude shared original without reopening superseded facts. Leave personal memory intact (`tests/test_chat_move_memory.py`).
- Limit target reconciliation, search and scans to timestamped turns since `copied_at`. Exclude omitted turns from remembered counts. Stamp copied forks independently (`tests/test_chat_move_memory.py`).
- Journal deletion steps individually. Use idempotent `chat_delete.delete_chat` with recorded scope and IDs. Keep thread records on checkpoint or step failures (`tests/test_chat_move_old_ids.py`).
- Clean chat-app pointers. On take-out record actor, time and title, remove MOVED_COLUMNS, eligible searches, finished tasks and logs. Transfer mover's jobs and files (`tests/test_chat_move_old_ids.py`).
- Keep source extras on sharing. End old grants, YOLO, paths, long mode, steers, frames and completed receipts either way. Declare thread-and-space tables (`tests/test_chat_move_old_ids.py`).
- Settle individually at startup before chat listeners, during maintenance and before subsequent moves. Use stored evidence independently of permission changes. Defer undecodable records (`tests/test_chat_move_fifth_review.py`).
- Open target ID in destination. Transfer model choice. Drop old cursor and outbox. Explain omissions by direction (`tests/js/test_moved_chat_browser_state.js`).
- End old streams and sockets on moves or deletion. Never rebind or reconnect to old IDs. Exercise both languages and concurrent tabs (`tests/e2e/test_chat_moves_browser.py`).

**File moves**

- Limit Documents file routes to plain scoped folders. Bound and paginate listings. Report unreadable folders. Move only by page between personal and shared sandboxes (`tests/test_file_moves.py`).
- Require one regular file with exact disk spelling. List unsupported names but refuse moves. Record sharer and SHA-256. Require original sharer and unchanged content (`tests/test_file_moves.py`).
- Record independent take-out ID, actor, time and previous path. Distinguish `not_the_sharer` and `not_yours`. Localize failures and reconcile lost responses against listings (`tests/test_file_moves.py`).
- Limit to two concurrent moves without waiting. Reject filesystems lacking nonreplacing rename or hardlinks before claiming (`tests/test_file_moves.py`).
- Stage outside every space via `moving_dir`. Exclude holding folders from tools, listings, counts, exports and bundles. Protect internal space files from tools (`tests/test_file_move_review.py`).
- Validate bounded records, fields and personal/shared ownership without following links. Keep records beside claims for erase and backup (`tests/test_file_move_review.py`).
- Record before directory creation and update actual creations afterward. Remove only created directories. Remove records before copies (`tests/test_file_move_review.py`).
- Stage copy, rename source into holding, compare claimed file, restore mismatches and recheck eligibility. Commit by nonreplacing placement without directory creation (`tests/test_file_move_crashes.py`).
- Never remove visible targets. Through `_end`, discard claims only on confirmed placed identity in existing target space. Otherwise restore under original or numbered name (`tests/test_file_move_crashes.py`).
- Use `_restored` alone for source identity and restored-file comparisons including target identity and timestamp. Test reused file numbers (`tests/test_file_move_crashes.py`).
- Settle independently at startup, maintenance and next move. Skip active attempts. Report failures once per ten minutes. Isolate unreadable folders (`tests/test_file_move_crashes.py`).
- Settle before export or erase. Close then await active moves for erase. Refuse `files_moving` if unsettled or held files risk omission (`tests/test_file_move_crashes.py`).

**Deletion and reimport**

- Mark only successful user deletions and moves by space and session, bounded by DELETED_CHATS_KEPT. Exclude empty pruning, missing IDs and uncertain outcomes (`tests/test_deleted_chat_stays_deleted.py`).
- Hide deleted chats, suppress writes and mutations, raise `ChatDeleted` on durable changes and return localized 404 `chat_deleted` (`tests/test_deleted_chat_stays_deleted.py`).
- End and forget threads only for chat deletion. Release unrelated records. Preserve shared threads while siblings remain. Clear deleted visible state before archived-only reuse (`tests/test_deleted_chat_stays_deleted.py`).
- Reject ended thread recording and turns. Increment rewind generation and end connections. Recheck under thread lock before graph, voice or app starts (`tests/test_deleted_chat_stays_deleted.py`).
- Move rejected messages into fresh composers. Restart sender-owned app chats on new messages. Log late replies at INFO without alerts. Close unused replies (`tests/test_deleted_chat_stays_deleted.py`).
- Use `_deleted_lock` for loop deletion checks without waiting for saves. Hold `_lock` throughout every SQLite connection use (`tests/test_chat_store_lock_and_loop.py`).
- Notify chat store on erase and import. Before removing identity, end threads, block writes and purge caches, late rows and spool saves. Retry failures (`tests/test_space_back_in_one_process.py`).
- On arrival clear local deletion marks first, invalidate caches, reject prearrival copies and restart only that space's threads. Read thread records last (`tests/test_space_back_in_one_process.py`).
- Raise `ChatDeleted` on refused transactions. Never report unsaved work as saved (`tests/test_space_back_in_one_process.py`).
