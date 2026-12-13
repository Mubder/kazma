<!-- AGENTS.md, piece 70b-spaces-chat-memory-docs. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Chat, checkpoints and messages**

- Always stamp space and author. Enforce isolation only with Spaces on. Keep existing stored values otherwise (`spaces/threads.py`).
- Use `thread_home`, `thread_refusal` and `require_thread` for thread stores. Assign legacy threads to owner. Let unbound maintenance act for each thread (`spaces/threads.py`).
- Filter caller keys inside stores through `keys_of_space`, including deletes and forgets. Honor memory queue payload tenants (`tests/test_forget_store_space_gates.py`).
- Use thread savers when enforced and tenant savers otherwise. Hide foreign checkpoints and raise `ThreadInAnotherSpace` on writes (`stores/checkpoint.py`).
- Warn for recorded crossings, existing legacy state or unreadable homes. Refuse new unrecorded empty reads quietly at DEBUG (`tests/test_checkpoint_refusal_warns_only_across.py`).
- Filter shared listings in SQL before limits. Fetch `space_threads` once per listing or clear. Include otherwise unrecorded threads for owner (`stores/checkpoint.py`).
- Resolve unnamed operations via `listing_space` or raise `NoSpaceBound`. Install scans cover all spaces. Dashboard lists and clears require space scope (`tests/test_checkpoint_listing_names_a_space.py`).
- Check rewind and fork via `_in_this_space`. Record forks before writes. Refuse missing scope and warn on unavailable records with 503 (`tests/test_chat_state_spaces.py`).
- Localize refusal codes on chat apps and Time Travel. Stop deletion for unknown chats. Remove thread records last, only after verified complete deletion (`tests/test_chat_state_spaces.py`).
- Use `scope.space_of_state` for drafts, scratchpads, receipts and memory. Preserve state tenants without enforcement. Require matching threads for plans (`tests/test_chat_state_spaces.py`).
- Cache thread space on `record_of` to avoid loop reads. Scope A2A tasks and conversations by space (`tests/test_chat_state_spaces.py`).
- Bind chat and voice sockets with `space_for_socket` and `bound_to` after membership checks. Close refusals with 4003 and code (`tests/test_chat_state_spaces.py`).
- Hash space, asker and chat into rooms. Name participants by asker. Limit joins to five minutes. Reject changed token names (`tests/test_livekit_rooms.py`).
- Stamp `reply_sink.authored` rows. Resolve other members' names off-loop only when enforced. Show in history and user frames (`tests/js/test_message_author.js`).
- Exercise separate spaces via sidebar in two tabs in English and Arabic (`tests/e2e/test_two_tabs_two_spaces.py`).
- Scope spool drains and listings by row. Apply move copies and undo in destination. Run startup, approval watchdog and retention scans as install (`tests/test_chat_rows_in_their_space.py`).
- Import history as uploader while a member. Stop on departure, retain files through identity outages and localize failure codes (`tests/test_chat_rows_in_their_space.py`).
- Raise on refused reads by chat or thread. Warn and alert on lost chat-app saves. Never index Postgres pool rows positionally (`tests/test_chat_rows_in_their_space.py`).

**Memory**

- Use `tenant_view` for visibility and ledger scope. Only install work and unenforced owner scope see every tenant. Declare unrelated default comparisons (`tests/test_memory_default_is_a_space.py`).
- Save only shared mode. Honor stored legacy modes until unified or enforced. Under enforcement resolve memory to the bound space (`tests/test_memory_default_is_a_space.py`).
- Generate owner-plain and tenant-salted IDs through `episode_ids` or `bridge_episode_ids`. Pick existing or collision-free IDs transactionally. Search both forms with tenant (`tests/test_memory_spaces.py`).
- Pass tenants explicitly or resolve before recording outcomes, bridging or importing. Reject unbound enforced writes and `NO_TENANT` rows. Stamp operator trails from middleware (`tests/test_memory_spaces.py`).
- List memory tenants and spaces owner-first through `memory_tenants` and `_queue_per_tenant`. On failure warn without queueing or stamping (`tests/test_memory_spaces.py`).
- Declare tasks exactly once in TENANT_TASKS, ROW_NAMED_TASKS or INSTALL_TASKS. Bind full enforced scopes or install work. Preserve unenforced nonowner payload tenants (`task_queue._task_binding`).
- Queue returned episode IDs. Bind turn tasks by asker, then said_by, then episode metadata. Apply that person's models and limits (`tests/test_memory_tasks_bind_their_person.py`).
- Defer disabled or over-limit deep passes without spending attempts. Skip departed members' model work while retaining their messages as install work (`tests/test_memory_tasks_bind_their_person.py`).
- Apply `recall._own_episodes` before candidate reads. Propagate database errors and report recall failure (`tests/test_memory_spaces.py`).
- Constrain ID queries with `tenant_view.narrowed_to` in WHERE or declare function, count and isolation reason. Always name each swept row's tenant (`tests/test_memory_id_only_statements.py`).
- Include tenant directly for request and model IDs, including edits, undo, invalidation, detail, recall, forgetting, fact sources and summaries (`tests/test_memory_id_scoped_statements.py`).
- Count outside-space tenants in health without merging. Register external copies in `EXTERNAL_SPACE_RULES` (`tests/test_memory_spaces.py`).
- Scope mirror and vector writes and deletes by row. Name tenant on deletion and verify no ID remains (`tests/test_space_doors_postgres.py`).
- Use separate install connections for schema. Run cross-space chat sweeps, mirror sync and forget convergence as install (`tests/test_space_doors_postgres.py`).

**Lessons**

- Pass space to every reader and writer. Resolve via `soul_space` to owner without enforcement, named or bound space otherwise. Refuse missing scope (`tests/test_lessons_per_space.py`).
- Keep owner `self_improvement.agent_evolution` separate from `self_improvement.space_evolution` by space. Read inside one `atomic_update` under `_agent_evo_lock` (`tests/test_lessons_per_space.py`).
- Pass turn tenant through learning. Bind turn person or `identity.acting_account` in that space when enforced. Otherwise preserve closing context (`tests/test_lessons_per_space.py`).
- Add one current fenced Soul at the supervisor's first step. Scope lesson listings and forgets by tenant except install replay (`tests/test_lessons_per_space.py`).
- Mint space commitments. Confirm or reject only local `soul_delta` from `needs_confirm` atomically. Return 409 `not_held` for decisions already made (`tests/_lesson_space_cases.py`).

**Documents and Knowledge**

- Use the space's asker across surfaces. Allow enforced chat and agent processing in space folders. Preserve root copies for rollback (`tests/test_documents_run_in_their_space.py`).
- Bind jobs before heartbeat through completion. Return identity failures and moving spaces without spending attempts. Fail unknown spaces after checking `importing_spaces` (`tests/test_documents_run_in_their_space.py`).
- Recover and reconcile by row. Warn once per failure, propagate outages and stop after three consecutive store failures. Retry interrupted unleased intakes (`tests/test_documents_run_in_their_space.py`).
- Start loops unbound via `install_loops`. Keep fair claims, leases and intake queues install-wide. Preserve unenforced exceptions (`tests/test_documents_run_in_their_space.py`).
- Use target scope and same person for moves and undo. Handle departures and admin counts per space. Warn on failed audit writes (`tests/test_space_rows_from_a_page.py`).
- Declare LISTINGS and enter each row's space. Run collection and totals install-wide. Scope page runs locally and unbound runs globally (`tests/test_row_work_gates.py`).
- Preserve legacy multi-user refusal through `kb_refusal`. Reject unbound enforced access (`tests/test_knowledge_spaces.py`).
- Keep owner library IDs. Suffix others with dot and eight hex digits. Preserve dots in collections and folders via `library_name_part` (`tests/test_knowledge_spaces.py`).
- Resolve once via `own_library_id` or `library_id_for` and use resolved IDs for every route, tool and `/kb` operation (`tests/test_knowledge_spaces.py`).
- Filter reads and publication by bound space. List all libraries for maintenance via `all_library_ids` and `library_space` (`tests/test_knowledge_spaces.py`).
- Filter install crawl journals by enforced membership independently of tenant filters. Resume under library scope. Defer unknown spaces individually. Isolate owner canaries (`tests/test_knowledge_spaces.py`).
- Check space and install quotas. Measure `space_used_bytes` on a separate connection outside locks and cache only for `_SPACE_BYTES_TTL_S` (`tests/test_knowledge_spaces.py`).

**Scheduled work**

- Preserve legacy multi-user refusal. Refuse unbound enforced access. Stamp tenant and creator, scope every operation and hide foreign jobs (`tests/test_cron_spaces.py`).
- Resolve `_fire_binding` inside error handling. Use creator or designated acting account. Reject unknown spaces, recheck features and pause disabled creators (`tests/test_cron_spaces.py`).
- Require members' eligible linked addresses at booking and firing. Return `no_own_address` otherwise. Restrict sibling targets to the same tenant (`cron/scheduler.py`).
- Allow others only pending one-off rescheduling to another one-off time. Return 403 `not_yours` for prompts, reruns, recurrence and in-flight changes (`tests/test_cron_spaces.py`).
- Pin permitted versions via `_change_rule`. Require pending status on others' changes. Return conflict for intervening claims or updates (`tests/test_cron_spaces.py`).
- Hold claims at the same occurrence during reported outages or SQLite contention. Pause enforced reminder polling during outages. Fail other identity errors once (`tests/test_cron_spaces.py`).
- Apply firing checks to missed jobs. Record refused misses without sending notices (`tests/test_cron_spaces.py`).
