<!-- AGENTS.md, piece 15f-memory-findable. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**F. Memory storage, search and recovery**

- Store complete episode fields via `limits.episode_text`. Warn and truncate only beyond `EPISODE_TEXT_MAX` (2 MiB). Preserve ID hash prefixes (`tests/test_memory_keeps_all_text.py`).
- Match text by stripped 4,000-character `limits.turn_key` for reconciliation, forget hashes and summaries. Support both archive forms and legacy recovery prefixes (`forget._scrub_legacy_copies`, `rehydrate`).
- After reconcile, `text_fill.py` repairs unmarked, remembered `e_` fields exactly 4,000 characters long from one same-tenant chat/spool match by prefix and ID.
- Recheck forgets transactionally, compare text and tier before writing, propagate index and mirror triggers and re-embed only changed inputs (`text_fill.py`).
- Mark filled, whole or unavailable once. Expose `findability.cut_text` including unfillable results and summaries (`tests/test_memory_keeps_all_text.py`).
- Use `limits` constants for every memory slice. Embed the first `EMBED_TEXT_CHARS` (4,000), keyword-index everything (`tests/test_memory_keeps_all_text.py`).

**Passages and relevance**

- Gate `episode_passages` on `passages.in_use()`, default off. Cover unembedded sides and tails in whole sentences around 256 tokens with 32 overlapping (`memory/passages.py`).
- Store only memory ID, space, side, offsets, vector and model. Invalidate on deletion, forget, text change or move (`tests/test_memory_passages.py`).
- Run `write_passages` after the main vector, compare text after encoding, repair 200 per pass via `fill_passages` and require complete `benchmark.fill_passages_whole` seeds.
- Passage matches supply reranking candidates and `display_at(anchor=)` excerpts only. Never raise cosine evidence with passage scores (`tests/test_memory_passages.py`).
- Gate `recall._by_relevance` on `reranker.in_use()`, default off. Use pinned local `reranker.MODEL` without remote code inside `_rank_by_evidence`. Exclude facts.
- Batch the top 20 and passage candidates within shared `reranker.BUDGET_S`. Take the better opening or passage score (`tests/test_memory_rerank.py`).
- Combine evidence and model score through per-kind logistic `reranker.CALIBRATION`. Enforce floors and gaps from best. Fit first benchmark set via `scripts/memory_rerank_calibrate.py`.
- Rank unread candidates afterwards by normal evidence. Report whole or partial in `RecallResult.rerank`. Warn once on missing model, retry after ten minutes.
- Replay `memory_bench.py rerank-scores` measurements with `benchmark.ReplayReranker`. Refuse absent pairs (`tests/test_memory_rerank.py`).

**Display and reading**

- Keep `RECALL_FOCUS_READ` characters per side plus remaining lengths in the asker's tenant (`_keep_sides`). Expand only strong conversations with sides; joined lines keep recall's line (`_roomy`).
- Another member's two-sided turn takes room under the labels recall kept (`_labelled_again`, `tests/test_recall_room_by_rank.py`).
- Give the lead 1,500 characters and others 500 via `recall._room_by_rank`. Center excerpts on greatest `query_terms.word_term` coverage.
- Prefix distant excerpts with the opening sentence and ellipsis unless overlapping. Limit opening to 120 characters and half the allowance (`episode_text.display_at`).
- Shrink others before the lead to their respective minima. Choose widest step retaining minimum-width counts per kind (`tests/test_recall_room_by_rank.py`).
- Count actual frame, speakers, rules, fence and whole lines in fact, conversation, summary order against 1,500 tokens (`summarizer.estimate_text_tokens`) (`tests/test_recall_block_budget.py`).
- Show omitted count and `memory_read` in the memory's language (`episode_text.more_note`). Cap search and probe at `MEMORY_SHOW_MAX` (1,500).
- Fence tenant-scoped read-tier `memory_read` pages of `MEMORY_READ_PAGE` characters. Avoid trailing whitespace to preserve exact concatenation (`memory/episode_read.py`).
- Offer whole text via `GET /api/memory/v2/episodes/{id}/text` only for truncated list and probe previews. Derive `more` from `display_parts` (`tests/e2e/test_memory_page_browser.py`).
- Bound deep-pass questions/answers at 1,500/800 characters and weekly summaries at 400/600 per turn (`tests/test_memory_keeps_all_text.py`).

**Search and repair**

- Search every nonzero vector matching size and model, accepting blank legacy versions. Use read-only `vec_distance_cosine` or chunked NumPy. Limit only by distance (`vector_engine.py`).
- Always search meaning across all current facts with belief evidence thresholds (`recall._recall_beliefs`, §15 G).
- Repair absent, wrong-size or wrong-model vectors in place newest first every 15 minutes and during `global_reconsolidation`. Avoid idle model loads (`reembed.run_vector_repair_pass`).
- Every 15 minutes `rehydrate.run_rehydrate_pass` checks same-row backups, chats, spool, checkpoints, noted beliefs and resumable `memory_store` calls for missing text.
- Require matching `_archive_stub` and agreement. Nonbackup sources must reproduce episode ID. Never overwrite text. Leave unreadable sources pending. Expose verdicts through `memory_findability`.
- Only `kazma_ui.turn_runtime.close_turn` calls `consolidator.remember_turn` once per finished, unpaused turn with matching post-turn index. Restrict scheduling likewise (`tests/test_memory_every_turn.py`).
- Pair questions only with their own answers in `extract_turn_texts`. Number episodes by `user_turn_index` (`tests/test_memory_every_turn.py`).
- Persist fact attempts. After three consecutive failures warn, mark `metadata.facts_failed` and advance. Propagate lock errors (`tests/test_memory_lifecycle_cas.py`).
- Refresh rebuild backups, load the model first and replace vectors in place. Compare tier and last touch before `macro_sleep` moves (`tests/test_memory_lifecycle_cas.py`).
- Every 15 minutes `turn_reconcile.run_turn_reconcile_pass` writes missing turns older than ten minutes via `mirror_episode` with original times and IDs.
- Match stored IDs against memory and forget ledger. Count repeats and stubs, advancing through settled sessions only. `turn_reconcile.py`
- Extract reconciled facts immediately and queue up to 60 `micro_consolidation` tasks per pass at turn time. Track rowid via `facts_after`.
- Keep `memory_reconcile_state` in `memory_state.db`. Scan all chats when absent. Apply forget journal then reconcile immediately after `memory.backup.restore_memory_backup` (`tests/test_memory_restore_drill.py`).
- Exercise killed cycles and restores in private stores via `scripts/memory_soak.py`. Check every cycle (`tests/test_memory_soak_harness.py`).
- Inject Knowledge text without memory promotion or recovery. Clear old copies without ledger writes using `forget.retire_knowledge_promotions`. Offload `mirror_episode` (`tests/test_memory_kb_never_in_memory.py`).
- Never rebind `kazma_core.paths` or reset shared `dual_write` in production. Run golden evaluations off-loop using private `recall(conn=...)` only (`tests/test_memory_every_turn.py`).
- Recover `episodes_archive` as archived rows preserving ID, text, vector, tenant and time. Skip duplicate IDs and tenant texts (`memory/legacy_tables.py`).
- Leave legacy tables and archived entities untouched. Count stranded rows in health (`memory/legacy_tables.py`).

**Conversation history**

- Use `memory/chat_history.py` for recovery and fallback. Overlay spool on tenant-filtered Postgres or SQLite sessions and score every session in SQL.
- Search non-English-letter terms through `documents.arabic.spelling_pattern` derived from `fold_for_search` across stores, spool and snippets. Confirm by folding (`tests/test_past_chats_search.py`).
- Rank chats matching `at_least` terms before loading text. Confirm batches of 15 until enough pass (`search_sessions`).
- Rank `arabic.folded_otherwise` chats last on one term and fold affected words. Search words beyond `LONGEST_SPELLED` (64) literally without caching.
- Read at most 500 texts, best then newest. Log caps at INFO and failures at WARNING via `described_error` (`tests/test_past_chats_search.py`).
- Exclude system rows from search and `export_session` (`tests/test_past_chats_search.py`).

