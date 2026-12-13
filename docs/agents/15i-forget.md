<!-- AGENTS.md, piece 15i-forget. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**I. Forgetting and control**

**Tombstones and declarations**

- Use `forget_episode` on every copy. Empty question, answer and summary with empty strings, remove vectors and set immutable forgotten tier. Exclude from `rehydrate.ERASED_SQL`.
- Record tenant, chat keys, turn, identity and question hash in `memory_forgotten`. Turn zero without hash excludes the whole chat (`tests/test_memory_forget.py`).
- Resolve all `chat_keys` at write time. Check `refuses_write` before insertion, embedding or publication, including swarm and legacy restores. Declare every inserter (`tests/test_memory_forget.py`).
- Invalidate source facts including archives. Clear subject, predicate, value, vector, previous edits and nonprovenance metadata via `forget._EMPTIED_FACT_COLUMNS` and `_scrub_archived_rows` (`tests/test_forget_means_gone.py`).
- Finish older tombstones via `forget.finish_old_tombstones`. Mirror tombstones and remove episode and fact vectors remotely (`tests/test_forgotten_fact_leaves_every_copy.py`).
- Declare every internal table and external copy with erasure, export or exclusion reason, retention and bounds in `memory/memory_stores.py` (`tests/test_memory_store_registry.py`).
- Clear queued payloads, archives, legacy rows and index segments via `db/fts5_purge.purge_deleted_rows`. Hash audit content while keeping events (`tests/test_memory_forget_witnesses.py`).
- Drop `unified_items` in `ensure_ops_schema`. Retain only tool argument names using `procedural.strip_argument_values` (`tests/test_memory_store_registry.py`).
- Disclose `ERASURE_HORIZON` in dialog and guide, including backups, dumps, archives, exports, copies, freed pages, logs, migration bundles and external messages.

**Forget by text**

- Require three loosely read letters or digits via `forget.mention_too_short`. Restrict shared-space nonowners to their messages and facts by or about them (`tests/test_forget_means_gone.py`).
- Default only to exact words ignoring marks and elongation (`Form.default`). Resolve bare alef only to unique held hamza spelling (`forget_by_text._settle_alefs`).
- List prefixes, article changes, spelling, accents, joins, handles, digits and cross-script names separately via `mention_match.KINDS`. Use `name_alphabets.forget_spellings` and forget's own fold.
- Separate letter-only words by capitalization class. Resolve sentence-initial capitals against usage elsewhere via `forget_by_text._settle_starts` (`tests/test_forget_means_gone.py`).
- Match IDs exactly by case-insensitive words. Salt other ID hashes by space with `mention_match.id_key`. Show only needle words via `Needle.label`.
- Show up to three examples per form including defaults from distinct memories, preferring different contexts (`forget_by_text._pick`) (`tests/test_forget_means_gone.py`).
- Scan candidate rows once with `kazma_maybe`, checking every column in Python. Apply patterns only after `mention_match.look_text` finds all parts (`tests/test_forgotten_name_said_in_any_spelling.py`).
- Read lessons without migration using `self_improvement.lesson_items`. Delete by ID via `forget_lessons`.
- Keep selected forms per fact turn and chat alias in `memory_fact_keepouts`, outside whole-turn ledger. Store salted ID hashes or word counts and hashes (`forget_by_text.form_mark`).
- Check `forget.fact_kept_out` before mutation for matching subject, name or value. Preserve unchosen turns and unrelated facts. Declare ledger and keep-out readers (`tests/test_forget_means_gone.py`).

**Approval**

- Show form kind, selection and counts including marginal additions. List all chosen forms or explicit none, then retained forms to twelve with remainder count. `forget_by_text.py`
- Explain scope and associated fact removal. Restrict decisions to asker via `approvals._own_memory`. Chat apps show counts and forms, directing examples to web (`tests/test_forget_means_gone.py`).
- Store opaque example references only. Recheck row identity, space and asker during `forget_by_text.render_examples` in `/api/pending-approvals`. Exclude example text from approvals and checkpoints.
- Require `card_notes.forget_card_fits` and `card_notes.forget_shown` on web, chat apps, TUI, CLI and ACP. Refuse truncated or unseen approvals including typed decisions (`tests/test_forget_card_every_surface.py`).
- Accept fingerprints only from rendered notes for that call via `card_notes.forget_note_fingerprints`. Pass `shown_forget` from pending card to `commitment.resume` independently of answers.
- Bind chosen forms and all reached rows via `forget_by_text.fingerprint`. Rebuild and ask again on missing or changed evidence up to three times (`graph_tool_worker._forget_changed`).
- Bind `forget.APPROVED_FORGET` beside call authority outside model arguments. Before journaling rescan, refuse missing or changed approvals via `RefusedBeforeEffect`, then erase scanned IDs (`forget_mentions`).
- Issue `kazma_ui.forget_receipt` only with delivered forms and examples. HMAC chat, calls, fingerprints and session credential digest under process-only key. Expose no pending fingerprints.
- Accept web approval only through `shown_by_receipt` matching live card, chat and session. Wait for receipt. Reject and discard stale receipts as `forget_receipt_stale` (`tests/e2e/test_forget_card_stale_receipt.py`).
- Keep refused cards pending and turns paused. Rebuild with fresh receipts even without interactive registry views. Never freeze or mark errors (`tests/e2e/test_forget_card_stale_receipt.py`).
- Carry notes, language and jail note via `card_notes.card_fields` and `kazmaCardFields` through live frames, pending lists, checkpoint fallback, recovered cards and gate views.
- Send full live notes. Resolve pending references on reload or replay before enabling approval. Explain missing notes. Skip settled lookups (`tests/test_forget_card_every_surface.py`).
- Offer only Deny in approvals panel for forget cards. Direct approvals to chat and surface refusals (`tests/test_forget_card_every_surface.py`).

**Stored cards and fences**

- Use `card_notes.cards_for_storage` on chat, spool and journal after gate stamping. Store codes and forget call/fingerprint only. Keep forms and repository settings in registry.
- Rewrite stored notes in 200-row keyset batches across spaces. Compare original text, count only changed rows and leave loaded chats untouched (`tests/test_chat_card_notes_rewrite.py`).
- Run `store_card_notes_at_start` off-loop using existing store or independent connection. Initialize `get_session_manager` once under lock (`tests/test_pg_armed_flows.py`).
- Warn on unavailable database without consuming attempts. Retry failures three times one minute apart then alert chat.card_notes_unrewritten. Report closure and stop unmarked. `session_manager.py`
- Mark completion inside restored store via `CARD_NOTES_VERSION` in SQLite user_version or Postgres `CARD_NOTES_KEY`. Remove old external marker (`tests/test_chat_card_notes_rewrite.py`).
- Declare `CHAT_ROW_WRITERS` including spool. Clear Postgres marker before importing unmarked SQLite chats within their transaction (`scripts/migrate_sqlite_to_postgres.py`) (`tests/test_chat_card_notes_rewrite.py`).
- Convert incoming chat and spool notes via `space_move._ON_ARRIVAL`. Clear SQLite version transactionally for unreadable imports (`tests/test_chat_card_notes_rewrite.py`).
- Warn, count and track unreadable rows by space/chat alongside completion via `card_notes.CHAT_NOTES_UNREADABLE_KEY`. Clear resolved records (`tests/test_chat_card_notes_rewrite.py`).
- Alert once per unreadable chat including imports. Identify affected chats and deletion or restore options in `card_notes.note_unreadable_chats`.
- Ignore only exact generated fence wording via `prompt_fence.without_fence_wording`. Preserve line breaks, payloads, typed and quoted tags (`tests/test_memory_excerpt_quotation.py`).
- Route every fence reader through linear `prompt_fence.fence_spans`. Require recognized preamble, opening, BEGIN, END and closing lines. Test both stored preambles (`tests/test_fence_one_reader.py`).
- Handle bounded cuts through `_CUT_MARK_RE` from all writers. Preserve payload after BEGIN. Truncated heads contribute nothing through marker or end (`tests/test_fence_one_reader.py`).

**Journal and restores**

- Append all forgets, keep-outs, re-enablement and summary actions to `memory_forget_journal.db` before effects. Restrict journal bypass to forget code (`tests/test_memory_forget_converges.py`).
- Record chat aliases via `keys_detail` and replay through `entry_keys`. Preserve project roll-up parts only, backfilling legacy entries once per process (`backfill_project_parts`).
- Rerun every `forget_episode` step idempotently. Mark `memory_forget_applied` inside memory database only after completion (`tests/test_memory_forget_converges.py`).
- Apply all pending entries in order at boot and before other memory sweeps. Block later same-chat entries on failure, continuing others (`apply_pending`).
- Warn on failed or overdue entries via `forget_journal.health`. Enforce existing ledger on stored copies, excluded chats and summaries. Retry `forget_remote_pending` (`tests/test_memory_forget_converges.py`).
- Check ledger and insert within one `BEGIN IMMEDIATE`. Publish current rows to mirror and remote index (`tests/test_memory_forget_converges.py`).
- Run `backup.newer_kept` for every declared store before restore or import. Preserve subsequent journal order and prefix numbers, report counts and fail closed (`tests/test_forget_journal_outlives_restores.py`).
- Check ledger during recovery and `scripts/scan_old_sessions.py`. Resolve chat or checkpoint space and bind each speaker as live extraction does. Skip departed speakers (`tests/test_scan_old_sessions_spaces.py`).
- Retain note provenance and report pending replays during restore drills (`tests/test_memory_forget_converges.py`).

**Turn identity**

- Mint `turn_uid` once on web or voice acceptance matching reply ID. Assign missing IDs in `task_driver.drive_turn` via `open_turn` (`tests/test_turn_identity.py`).
- Preserve `turn_uid` through state, user rows, history, trim, hydration and post-turn records. Strip before provider requests via `without_uids` or message reconstruction (`tests/test_turn_identity.py`).
- Include `turn_uid` in episode IDs and metadata, facts, closures, day sources, changes, notes, lessons, tasks, tombstones and forgotten provenance (`tests/test_forget_turn_uid_gates.py`).
- Pass ID with every turn number including scans, cleanup, forks, rewinds and replay. Exempt synthetic benchmarks only. Remove matching snapshots (`tests/test_forget_turn_uid_gates.py`).
- Include `turn_uid` in ledger and keep-out primary keys. Preserve unidentified rows with empty IDs during migration (`schema_v2._ledger_keyed_by_turn_uid`, `schema_v2._keepouts_keyed_by_turn_uid`).
- Match identified writes, removals and ledger enforcement by ID alone across numbers. Legacy removals exclude identified rows (`_OF_TURN`, `_NO_UID_SQL`) (`tests/test_forget_by_turn_identity.py`).
- Reconcile identified turns against `_held_uids` in memory and ledger. Exclude forgotten IDs from recovery and history. Count only unclaimed memories for unidentified turns (`tests/test_forget_by_turn_identity.py`).
- Before journaling `forget_chat` read every stored turn or raise. Record IDs and questions in `forget_journal.chat_detail`. Ledger all even when absent after restore.
- Preserve fact IDs of origin in `_keep_outs`, including archives, forks and journal replay. Support four- and five-field entries (`tests/test_fact_keepouts_by_turn_id.py`).
- Match keep-outs by turn ID regardless of number. Fall back to number and question when either ID is missing (`fact_kept_out`) (`tests/test_fact_keepouts_by_turn_id.py`).

**Legacy turns**

- Build `limits.turn_key` and `question_key` from `own_words.message_words` excluding fences and stubs. Stamp file stubs. Compare legacy hashes via `forget._names_question` or `held_question` (`tests/test_forget_turn_identity_gates.py`).
- Block forgotten unidentified questions under any number unless `asked` exceeds held and ledgered occurrences. Count ledgered turns as present (`tests/test_forget_one_turn_one_name.py`).
- Stamp facts, notes and days via `forget.TURN_SHA` from source question or newest matching memory. Spare other remembered questions only (`_SPARED`) (`tests/test_forget_one_turn_one_name.py`).
- Restrict repeated forgets, facts and given days via `forget._ledger_until` to pre-forget writes or late statements predating forget without changed question. Preserve rewind cutoff (`tests/test_memory_undo_reuses_the_turn_number.py`).

**Space, chat and task boundaries**

- Guard snapshot and task writes and scrubs by `spaces.threads.keys_of_space`. Pass explicit space through replay, alias lookup and queue payload filtering (`tests/test_forget_store_space_gates.py`).
- Scope matching to `acting_space` and `Needle.in_text`. Preserve unrestricted behavior with Spaces disabled (`tests/test_forget_stores_keep_to_their_space.py`).
- Scan task records even without memory hits. Decode JSON values individually including `superseded_by`, excluding system codes (`task_ledger.record_text`). Clear replacement text on scrub.
- Stop scrubbed tasks. Cancel children asynchronously on owning loops via `task_stop.stop_children_soon`. End detached research rows (`tests/test_task_record_ends_with_its_chat.py`).
- Check task save results. Refuse plan tools before effects and end checks without routing stale copies (`tests/test_task_record_ends_with_its_chat.py`).
- Journal `forget.forget_fact` by ID even without source turn. After commit propagate every fact scrub through `_facts_gone_everywhere` to mirror, index and audit (`tests/test_forgotten_fact_leaves_every_copy.py`).
- Before re-enabling memory, ledger all intervening stored turns through `_said_while_kept_out` using journal time on replay (`set_chat_remembered`).
- Always exclude approved `memory_forget_mentions` turns. Apply `forget_request` to `memory_invalidate` respecting updates. Read Arabic imperative, erasure and negative forms including courteous requests (`tests/test_paired_languages.py`).
- Use whole-chat ledger for menu and `/memory off`, forgetting past content. Suppress writes, fact extraction and past-chat results including individual forgotten turns (`_run_turn_memory`).
- Check `graph_supervisor._chat_kept_out_of_memory` off-loop, treating unreadable as excluded. Suppress recall and excerpts. Explain disabled reads via `tool_builtins.memory._recall_kept_out`. Preserve tasks and Knowledge (`tests/test_outside_notes.py`).
- Bind `memory_store` and `memory_link_entities` notes and facts to chat and turn. Refuse excluded chats. Erase associated writes with their source (`tests/test_memory_tool_provenance.py`).
- Require latest user wording asking to remember before opening stores. Refuse workers without messages. Scheduled prompts count as user messages (`tests/test_memory_store_only_when_asked.py`).
- Reserve `memory_invalidate` for requested forgetting and incorrect facts. Never use for ordinary changes (`tests/test_memory_store_only_when_asked.py`).
- Pass originating chat and space to `swarm_bridge.store_swarm_result`. Respect exclusions and whole-chat forgets only. Unattached tasks belong to workers (`tests/test_swarm_results_follow_their_chat.py`).
- Preserve memories on chat deletion unless selected. Complete `remember: false, forget_past: true` successfully before deleting when selected (`tests/e2e/test_chat_delete_forget.py`).

- Never write compaction summaries to memory (`kazma_core/compaction.py`).

**Profile, export and access**

- Keep one exported user-authored profile per tenant. Limit `/api/memory/v2/profile` writes to admins. Refuse over 2,000 characters (`tests/test_memory_about_me.py`).
- Read `get_about` off-loop every call. Replace previous copy after system prompt and personality via `graph_helpers._ensure_about_user` (`tests/test_memory_tools_fenced.py`).
- Suggest only current requester-stated facts for their own profile via `_LINES`, using turn language or value script without model calls (`tests/test_about_me_suggestions.py`).
- Exclude existing or dismissed lines. Append only on Add within limit. Store decisions by fact ID alone. Provide bilingual controls (`tests/e2e/test_about_me_suggestions_browser.py`).
- Require `memory_api._EXPORT_QUERIES` to match `memory_stores`. Stream 500 rows per batch. Explain exclusions and show only timestamps for forgotten facts (`tests/test_memory_store_registry.py`).
- Page all memories and summaries with offset and total. Require every content word in some search form (`routes_direct/memory._every_word_match`) (`tests/test_memory_forget_reachable.py`).
- Expose Forget through lists, probe and combined search via `_forgetEpisode` and `_forgetSummary` with one dialog each (`tests/e2e/test_memory_forget_older.py`).

