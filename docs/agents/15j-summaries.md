<!-- AGENTS.md, piece 15j-summaries. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**J. Weekly topic summaries and roll-ups**

**Topics**

- Queue completed weeks after one day's grace, two weeks concurrently at most. Write one summary per topic via durable `topic_summaries` (`tests/test_memory_topic_summaries.py`).
- Group chats reaching `memory.v2.summaries_min_turns` (four) across both `chat_history.chat_ids`. Attach questions under two content words to preceding chat turn (`tests/test_memory_topic_summaries.py`).
- Cluster remaining short chats, legacy singles and notes by average linkage above tenant-wide 90th percentile pair similarity (`tests/test_memory_topic_summaries.py`).
- Detect legacy copies by question and answer prefix via `legacy_tables.legacy_copies`. Exclude and empty duplicates via `forget.retire_copy` preserving facts and ID without ledger (`tests/test_memory_legacy_copies.py`).
- Retire obsolete `_VERSION` summaries before regenerating. Preserve forgotten tombstones and suppress substantially overlapping topics through `_covered` (`tests/test_memory_topic_summaries.py`).
- Track every turn in `memory_summary_sources`. Call `on_turns_forgotten` before commit to empty affected summaries. Queue `topic_summary_rebuild` or retire undersized topics (`tests/test_memory_rollups.py`).
- Fence all turns together after heading via `format_untrusted_block` with `memory_turns` source. Charge fence against `_PROMPT_CHARS` and resample after sanitization (`_turns_shown`) (`tests/test_model_input_fenced_and_keyed.py`).
- Filter output through `prompt_fence.filter_injection` and `_scrub` including colon and phrase credentials via `mask_urls_in_text`. Preserve noncredentials (`tests/test_memory_topic_summaries.py`).
- Recheck sources transactionally in `_store`. Activate only expected status, replace only rebuilding rows, retain changed topics for rebuilding and replace source links (`tests/test_memory_summary_store_cas.py`).
- Keep summaries local even on Postgres. Expose listing, forget and health counts. Recall active tenant summaries only (`tests/test_memory_summary_recall.py`).
- Use median similarity background via `_summary_background` with evidence floor 0.21. Show at most two after history, week and title first, capped at 900 characters (`tests/test_memory_summary_recall.py`).

**Roll-ups**

- Handle `memory_summaries` levels week, month and project uniformly in recall, UI, forget, export and space operations (`tests/test_memory_rollups.py`).
- Assign weeks by Monday. Require settled month, one day's grace and `MIN_PARTS`. Group projects across `PROJECT_MIN_WEEKS` by average linkage (`memory/topic_rollups.py`).
- Use tenant summary-pair 90th percentile bounded below by `PROJECT_BAR_FLOOR` scaled through `embedder.scaled_similarity` (`tests/test_memory_benchmark_rollups.py`).
- Track weekly `memory_summary_parts` and underlying `memory_summary_sources`. Empty roll-ups on source forget, retirement or clearing via `empty_rollups_of` and `on_turns_forgotten`.
- Plan six roll-ups per sweep at most via `plan_rollups`. Wait for pending parts. Use one fenced model call in `rebuild_rollup` (`tests/test_memory_rollups.py`).
- Store only waiting roll-ups with unchanged active parts. Retire undersized sets until eligible. Retry model skips only after parts change (`_retire(skipped=True)`) (`tests/test_memory_rollups.py`).
- Resolve continuations by active, waiting then retired status, most shared weeks then ID (`_project_of`). Require substantial overlap to match forgotten projects (`_forgotten_project_of`).
- Check ownership before `forget_summary` journaling. Consult tenant-scoped `forget_journal.forgotten_summaries` for direct and text forgets via `tenant_view.ledger_reach`.
- Journal project parts only. Combine restored and recorded parts through `forget_journal.forgotten_rollup_parts`. Backfill once per process via `backfill_project_parts` (`tests/test_memory_rollups.py`).
- Never regenerate forgotten months or projects. Reassign conflicting project IDs with known unrelated parts. Hold unknown tombstones, count `held_by_forget` and report once per process.
- Recheck `_forgotten_now` before writing. Retire matches without model calls (`tests/test_memory_rollups.py`).

**Period questions**

- Show `rollup_label` under Summaries. Filter via `_summaries_in_time`. Rank projects by newest day against weekly background. Require overlapping periods for months (`_overlaps`) (`tests/test_memory_benchmark_rollups.py`).
- For `question_shape.asks_what_was_said` rank by period share. Prefer weeks below 20 days, months otherwise, falling back when empty (`_months_said_in`).
- List topics to listing limit with shortened lines and omitted count. Break share ties by recency, turn count and ID (`_said_rank`) (`tests/test_memory_rollups.py`).
- Interpret period keys in operator zone via `topic_rollups.stretch_of`. Use midday for missing keys. Resolve project week keys only via `topic_summaries.project_week_keys` (`tests/test_static_gates.py`).
- Localize `KazmaFormat.weekOfKey` and `monthOfKey` labels using keys. Name projects from `span_keys` or fallback `span_months` via `topic_rollups.stored_project_days`. Avoid browser-zone conversion.
- Use `time_words._START_OF_EN` and `_HISTORY_AR` consistently. Distinguish “at first” from starts of definite periods or months including optional شهر (`tests/test_paired_languages.py`).

