<!-- AGENTS.md, piece 70e-spaces-data-speakers. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Counting, exporting and erasing**

- Require Spaces enforcement and exclude owner personal space. Deny subadmin tokens with 403 `own_sign_in_only` (`spaces_api.py`).
- Allow admin or members counts only. Require space ownership for exports or shared deletion. Reserve closed deleted-account personal erasure for admin (`spaces_api.py`).
- Offer personal exports via password-bearing POST in This space. List closed spaces for erasure in People (`tests/e2e/test_member_rehearsal_browser.py`).
- Seal exports using WinZip AES-256 with user-selected passwords of at least 12 characters. Verify interoperability including ZIP64 (`tests/test_sealed_zip.py`).
- Walk every row store via TABLE_RULES, scoped columns, trigger-maintained FTS or thread IDs. Reject unknown tables with 500. Explain keeps (`tests/test_space_export_erase.py`).
- Create startup and lazy tables through product code. Test isolated exports and complete erasure with distinct markers (`tests/_space_world.py`).
- Preflight dependencies, close via `people.close_space` and deny all membership before deletion. Resume partial erasures. Transact per database (`tests/test_space_export_erase.py`).
- Lift immutable delete guards only inside erase transactions and restore before commit. Use dedicated settings, vault and library APIs (`tests/test_space_export_erase.py`).
- Remove folders last, verify absence before `forget_space` and record `space_erased`. Refuse linked roots before changes. Retry only refused Windows read-only unlink or rmdir (`tests/test_space_export_erase.py`).
- Classify every PostgreSQL table using row-security RULES or justified PG_KEPT. Also locate rows by thread, including unstamped checkpoints (`tests/test_space_data_postgres.py`).
- Walk local SQLite, shared Postgres, mirror and vector databases. Use install owner transactions, set document audit prune guard and collect pipeline task IDs (`tests/test_space_data_postgres.py`).
- Clear Neo4j edges by tenant and recheck. Refuse unreachable copies before closure. Keep cross-install Postgres moves disabled (`tests/test_space_data_postgres.py`).
- Locate X ledgers by space and waiting messages, replies and notices by bound groups, direct accounts including retired links, or `kazma_turn_of` (`tests/test_space_erase_leftovers.py`).
- Keep short-lived ID-only button tokens. Declare exceptions for retained content, space or thread columns, including graph outbox IDs (`tests/test_space_erase_leftovers.py`).
- Erase chat settings first, dependent rows before referenced stores and thread records last. Recover orphan libraries by marked IDs (`tests/test_space_erase_leftovers.py`).
- Count and erase Qdrant points by tenant. Refuse unavailable or unknown vector stores (`tests/test_space_erase_leftovers.py`).
- Use unresolved `space_settings` for every walk and move. Redact pointers and secret-key text as `{"secret":true}`. Declare all reads (`tests/test_space_export_secrets.py`).
- Include space-stamped `swarm.approval.` settings alongside tenant keys and chat state (`tests/test_space_erase_takes_its_approvals.py`).

**Files, copies and restores**

- Use `workspace.real_paths.own_files` for every space walk, backup and bundle. Ignore internal links and junctions. Declare alternative walks in REVIEWED (`tests/test_space_file_walks.py`).
- Follow direct data-folder links. List deeper links in `links_left_out`, warn and alert per omitted link and destination. Record successful paging only (`tests/test_space_file_walks.py`).
- Reject broken database links via `sqlite_snapshot`. Fail scripts and mark incomplete bundles (`tests/test_space_file_walks.py`).
- Carry identity and thread records alongside stores in backups, dumps and migrations. Verify restored isolation in a child pinned to restored data (`tests/test_backup_restore_spaces.py`).
- Exclude other spaces' tenant keys and Souls from enforced Settings exports and restores. With another account allow only encrypted offsite copies (`tests/test_backup_restore_spaces.py`).
- Use `plain_copy_configured` for enabled universal copies and native WAL destinations unless `covers_wal`. Localize encrypted backup, restore proof and plaintext disablement instructions (`tests/test_encrypted_cloud_plain_answer.py`).
- Require `_plain_copy_refused` before every provider upload, rclone copy and WAL push (`tests/test_plain_copies_refused.py`).

**Administrative boundaries**

- Keep threat model, safety design and Spaces guide accurate about activation, machine operator access and independent review (`tests/test_threat_model_accuracy.py`).
- Restrict registry and enforcement writes to dedicated code even before enforcement (`tests/test_settings_scope.py`).
- Describe sandbox-relative files, Python policy and available tools only. Never expose host context for sandboxed or unknown kinds. Preserve owner and unenforced notes (`tests/test_environment_note_per_space.py`).
- Scope acquisition notices by recorded space. Suppress unknown notices and foreign install delivery. Reserve service, requirements, advisory and watcher notices for admin (`tests/test_bell_and_problems_per_person.py`).
- Stamp workspaces by space, assigning legacy rows to owner. Scope switches and clones independently. Change process pin and MCP servers only for owner (`tests/test_host_space_roots.py`).
- Resolve each host's active root or local folder. Confine file tools, IDE, index, undo and MCP guards to that root (`tests/test_host_space_roots.py`).

**Shared memory and authorship**

- Use `room` for member decisions. File by member from first enforced shared turn. Preserve single user without speaker metadata elsewhere. Propagate identity errors (`memory/speakers.py`).
- Map first-person subjects and objects through `Room.filed` to speaker entries. Resolve names and aliases. Never let models write member IDs (`memory/speakers.py`).
- Remember speakerless turns without filing first-person facts. Label others' statements `member_stated` and never replace members' own words with them (`memory/speakers.py`).
- Pass `said_by` or episode metadata through queues, quick and deep extraction, reconcile, imports, tools and every turn writer (`test_every_writer_from_a_turn_passes_its_speaker`).
- Use `Room.writing` for page links, edits and confirmations, assigning subject, label and author together. Refuse missing members. Declare speaker exceptions (`tests/test_memory_writes_name_their_speaker.py`).
- Reject shared `user` facts and unreadable people in `mutate_belief`. Leave shared subjects unanchored. Never merge into member entries or shared hubs (`tests/test_memory_writes_name_their_speaker.py`).
- Use `may_change_fact` for edits, moves, closures and decisions. Require subject member or space owner for member facts. Allow members shared facts (`tests/test_memory_page_writes_per_member.py`).
- Localize `not_theirs`. Attribute owner edits to owner and restore label and author on undo. Track declared `memory_invalidate` exception (`tests/test_memory_page_writes_per_member.py`).
- Build fact embeddings only through `fact_vector_text`, mapping member subjects to user (`test_one_text_for_a_facts_vector`).
- Choose named subjects then self before ranking. Render asker as user and others by name. Keep identity guidance outside fences (`tests/test_memory_asker_forms.py`).
- Test English and Arabic first-person grammar including imperfect, object, possessive, conjunction, لديّ and past forms. Exclude ambiguous pasts with competing names or pronouns (`tests/test_memory_asker_forms.py`).
- Ratchet speaker cases separately. Preserve replay vectors and version additions. Before rebaselining refuse regression on prior version cases through `speakers_as_of` (`scripts/memory_bench.py`).
- Name authors on unanswered, joined and reread turns at creation. Label missing authors Unknown member or عضو غير معروف (`tests/test_memory_speakers.py`).
- Keep About me personal with copying from personal space (`tests/test_memory_speakers.py`).
- Permit turn forgetting by author or space owner, chat exclusion by opener or owner. Journal whole-entry forgets as `entry` (`tests/test_memory_speakers.py`).
- Prevent re-extraction of forgotten claims from others via `metadata.not_again` and disclose retained messages (`tests/test_memory_speakers.py`).
- Show shared-memory membership near composer and on Memory page in both languages (`tests/e2e/test_shared_memory_notice.py`).

**People, notifications and tools**

- Always stamp device accounts. Under enforcement send completion only to enabled member openers, treating legacy threads as owner's. Require thread and device account (`tests/test_push_per_person.py`).
- Pass thread through `_push_terminal`. Send cards only to named enabled accounts. Recheck asker's right to act. Centralize device reads (`tests/test_push_per_person.py`).
- Remove subscriptions on account deletion. Declare surviving settings in KEPT_AFTER_DELETE (`tests/test_deleted_person_leaves_no_devices.py`).
- Create one VAPID pair on first request. Keep private bytes base64url encoded. Localize on, not_installed and no_key including package guidance (`tests/test_push_turns_on.py`).
- Filter settings, slash commands and tools via `echo_view`. Exclude internal records. Declare other `get_all` calls (`tests/test_settings_echo_per_space.py`).
- Show only install keys unbound, personal keys to their person and space keys locally. Treat unprefixed space keys as owner's. Return `not_here` elsewhere (`tests/test_settings_echo_per_space.py`).
- Bind chat scope before handler reads. Reject foreign recorded chats with reply. Run commands through `chat_app_work`. Declare other gateway bindings (`tests/test_chat_apps_once_enforced.py`).
- Use `papers_index_key` with tenant prefix outside owner space. Restrict machine report roots to owner. Freeze job space in policy and reject cross-space resumes (`tests/test_research_papers_per_space.py`).
- Allow machine execution only in owner space when enforced. Require containers elsewhere including unbound work, regardless of lab switch (`code_exec.local_exec_forbidden`).
- Store tenant URL passwords under `cfg:tenant.<id>.` and recognize `cfg-url:tenant.<id>.` equivalently. Share `space_name_prefixes` across vault walks (`tests/test_space_url_secrets.py`).
- Check incident permissions before any claim including dismissal and diagnosis. Recheck run controls at `registry.perform` (`tests/test_gates_and_runs_spaces.py`).
- Use `threads.new_web_thread_id` for stream and live voice. Reuse session IDs in owner space and generate fresh IDs elsewhere (`tests/test_web_thread_ids.py`).
