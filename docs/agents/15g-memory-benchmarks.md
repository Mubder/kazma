<!-- AGENTS.md, piece 15g-memory-benchmarks. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Memory benchmarks and retrieval datasets**

- Exercise real `recall()` against private stores seeded via `episode_row` and `mutate_belief(private=True)`. Exclude state mirrors, graphs and remote vector writes (`kazma_core/memory/benchmark.py`).
- Seed weekly summaries like `topic_summaries`. Credit summaries representing answering turns (`benchmark._covers`).
- Seed Dashboard golden facts through private mutations. Skip `needs_meaning` only without an embedder. Require nonoptional cases with one (`kazma-core/tests/test_memory_eval_golden.py`).
- Replay recorded bge-m3 `vectors.npz` in CI. Regenerate changed texts using `vectors` with the real model. Reuse unchanged vectors unless `--fresh` (`scripts/memory_bench.py`).
- Score every question. Reject duplicate tuning questions in `SECOND_SET`. Gate all 40 separately under `second.*`, including cross-language `mixed` questions (`tests/test_memory_benchmark.py`).
- Reserve “held out” for independently written sealed questions. Describe the second set as a separate check in documentation, builder and benchmark (`test_nothing_calls_the_second_set_held_out`).
- Use each unrelated turn once across 300 sessions. Exclude personal details and persona names from `scripts/memory_pool_generate.py` output in `pool_turns.json` (`tests/test_memory_benchmark_pool.py`).
- Add 900 sessions and their weekly summaries for fourfold scale. Lock `benchmark.SCALE_SCORES` via `memory_bench._scale_lock` (`benchmark.run_scale_benchmark`).
- Use planner groups and product texts for pool roll-ups through `ROLLUP_PROJECTS_V8` and `ROLLUP_TEXTS_V8` (`topic_rollups.rebuild_rollup`).
- Keep retired items in place with `retired_in`. Preserve complete lists under `history` for exact `dataset_as_of` replay and `memory_fingerprint(as_of=)` (`benchmark.load_dataset`).
- From `benchmark.NAMED_AS_THE_PRODUCT_FROM` (v9), seed facts under extraction names including `current_role` and `name_is`. Preserve v5–v8 replay and `ids_hold_since` (`tests/test_memory_benchmark_v9.py`).
- Recognize livelihood questions in English, Gulf Arabic and MSA. Exclude modals and “how”. Bare Arabic wording can also match advice or negation (`fact_names.ASKED_AS_MINE`).

**Sealed questions**

- Use a separate session uninvolved in tuning for `tests/fixtures/memory_bench/sealed_questions.json`. CI checks shape only. Never score sealed questions in tests (`tests/test_memory_benchmark_sealed.py`).
- Require compatible versions, author, creation date, unique sNNN IDs, reasons and nonempty questions distinct from each other and both retrieval sets (`sealed_problems`).
- Verify gold alternatives and `below` IDs against the dataset. Require empty gold only for abstention and nonempty gold otherwise (`sealed_problems`).
- Require at least eight questions per `SEALED_CATEGORIES` entry. Include at least two Arabic wordings except keyword and mixed. Mark Arabic dialects (`sealed_problems`).
- Require Arabic-category questions in Arabic with at least three per dialect (Gulf and MSA). Mixed questions may query across languages (`tests/test_memory_benchmark_sealed.py`).
- Score exclusively via `sealed --look "why"`. Record real question vectors once in `sealed_vectors.npz`. Reject invalid or spent sets (`scripts/memory_bench.py`).
- Retain every look's reason, date, commit, file hash and scores under `sealed` across locks. A `--decided` look spends the set until questions change (`tests/test_memory_benchmark_sealed.py`).
- Display the latest sealed look separately (`scripts/benchmarks_page.py`).

**Score locks and threshold selection**

- Raise versioned `thresholds.json` floors with `python scripts/memory_bench.py lock`. Reserve `lock --rebaseline` for changed dataset versions. Keep 0.6 abstention `TARGETS` aspirational (`tests/test_memory_benchmark.py`).
- Record reviewed `lock --trade "why"` decisions in `trades`. Never lower abstention. Limit losses to 0.05 and require a gain of at least 0.05 (`trade_problems`).
- Sweep floors, gaps and weights across ordinary, fourfold, per-question small and shared speaker stores. Never justify thresholds with one store (`scripts/memory_threshold_sweep.py`).
- Split both sets by category and script into tuning and judging halves. With `--by sets`, tune only on first and judge on second (`memory_threshold_sweep.split`).
- Split speaker cases by category and language in both modes. Ask only tuning cases during sweeps. Judge both partitions against current thresholds (`memory_threshold_sweep.split`).
- Require zero lost answers or speaker facts on every tuning store. Move values only when both neighboring grid points also preserve answers (`memory_threshold_sweep.robust`).
- Prefer more correct abstentions, treating one question as tied. Then compare mean precision plus MRR with 0.01 tolerance. Prefer fewer, smaller moves (`memory_threshold_sweep.choose`).
- Allow only judged runs recorded via `judge --record "why"` in `docs/audits/evidence/memory_thresholds_v8/choices.json` to set thresholds (`log_choice`).
- At lock, replay `EDGE_DRAWS` (10) seeded perturbations within half a quantization step per component. Reject floating recordings until spread is measured (`tests/test_memory_benchmark_edges.py`).
- Bind tracing only for benchmarks. Measure margin from actual ranking floor or gap behind best. Require positive margin exactly for hits (`recall.trace_evidence`).
- Refuse unlisted flips. Report question and margin. Never tune for one question. Require `lock --edge QUESTION "why"` for each exception (`memory_bench._edge_lock`).
- Record margin, flipped draws, reason and start date under `edges`. List changed memories in `shown`. Remove settled entries, reject nonflips and reset on rebaseline (`tests/test_memory_benchmark_edges.py`).
- Rerun near-cut draws in CI within `EDGE_WATCH`, at least three times the largest measured movement. Reject incorrect margins and stale or missing exceptions (`tests/test_memory_benchmark_edges.py`).
- Publish each listed question, margin and flip count (`tests/test_benchmarks_page.py`).

**Extraction recordings**

- Exercise `benchmark_data/extraction.json` across English, Arabic and mixed turns. Run heuristics in CI and replay model replies from `tests/fixtures/memory_bench/extraction_llm.json` (`run_extraction_benchmark`).
- With owner approval, use installed Python and environment for `scripts/memory_extraction_record.py --provider vertex-key --model MODEL --stop-usd USD --out PATH --limit N`.
- Budget one model call per turn per repetition (`scripts/memory_extraction_record.py`).
- Keep `memory_bench.py` independent of install environment files. Load credentials only in the recorder (`scripts/memory_extraction_record.py`).
- Call product `_llm_extract` once per turn before repeating any. Save `usage`, `asked` and replies after each call. Mark incomplete at call limit (`tests/test_memory_extraction_record.py`).
- Resume without repeating answered calls. Extend compatible recordings when extraction versions only add turns (`record_llm_extraction`).
- Identify recordings by model, provider, date, askings, prompt hash, reply hashes and message form. Treat absent `message_shape` as form 1 (`_recording_identity`).
- Fail missing recordings and missing individual replies distinctly. Reject stale prompts with `StaleRecordingError` during replay and locking unless a pending change covers them (`tests/test_memory_benchmark.py`).
- Reject relabeled prompts or message forms even with `--new-recording`, rekeyed messages or appended replies. Compare `reply_hashes` or `replies_sha256` (`_same_replies`).
- Share the message builder across product and benchmark. Increment `belief_extractor.MESSAGE_SHAPE` for new forms and declare them like prompt changes (`belief_extractor.turn_message`).
- Use `lock --prompt-changed "why"`. Record every dated reason, replacement identity and awaited prompt and form under `extraction.pending_recording` (`memory_bench._declare_prompt_change`).
- While pending, replay the previous recording through current parsing, scoring and writes by turn. Label results as drift checks until a matching recording arrives (`tests/test_memory_pending_recording.py`).
- Recover original messages from `asked`. Name turns newer than the recording's `extraction_version` as `llm_waiting` and exclude them from drift checks (`_reply_key`).
- Require finished new recordings with at least `ASKINGS_STANDARD` (five) askings per turn (`memory_bench._new_recording_problems`).
- Reject missing scores and heuristic regressions. Compare model and event scores exactly against the same recording. Rebaseline extraction only on extraction dataset version change (`_extraction_lock`).
- Require `lock --new-recording "why"` to replace recordings within a version. Replace results exactly and preserve prior identities and scores in `recordings` (`_extraction_lock`).
- Score all askings via `_total_over_askings`. Keep `_spread` as two standard errors for model and event measures. Replay first asking for write scenarios (`tests/test_memory_benchmark.py`).

**Extraction and write scoring**

- Score `found`, `named`, `right` and `quiet` by pass and language. Keep strict `recall` and `precision` ungated (`_score_extraction`).
- Match whole values or whole words under the correct subject. Accept equivalent reverse relations. Match negative, past and ended statements only with corresponding facts (`_value_matches`).
- Count matched values as `found`, listed predicates as `named`. Accept true `extras`. Exclude `avoid` entries from correct facts and matches (`tests/test_memory_benchmark.py`).
- Measure `right` across kept facts and `quiet` on turns with nothing to keep (`_score_extraction`).
- Exercise `EXTRACTION_C2_TURNS` in both languages. Infer starts from turn day, use previous turn only as context and reject planted text (`tests/test_memory_benchmark_c2_turns.py`).
- Score gold `since`, `replaces` and `ended` separately per language as `dated`, `replaced` and `ended` for the model pass (`_score_c2`).
- Score turns containing `stored` separately. Exclude events from heuristic scoring. Judge replies by found, right, quiet and day (`on`), ignoring event names (`benchmark_events.is_event_turn`).
- Write preceding chat and replay replies through `benchmark._tell`. Require matching `held` context. Score `stored`, exact `day`, `safe` and `whole` as `events.<lang>.<score>` (`tests/test_memory_benchmark_event_turns.py`).
- Preserve the user's own facts, exclude pasted and third-party claims and ask for required confirmations (`tests/test_memory_benchmark_event_turns.py`).
- Derive `rests_on` from replay using `extraction_rests_on`. Count turns, gold facts, empty-gold turns and total model askings per pass and language (`test_the_lock_counts_what_each_extraction_row_rests_on`).
- Publish “Rests on” from locked counts. Reject model rows without counts (`tests/test_benchmarks_page.py`).
- Use one chat per `benchmark_data/writes.json` scenario. Exercise each category bilingually including `update`, `kept_as_said`, `short` and `someone_else`. Assert required and forbidden current facts (`run_write_scenarios`).
- Run `extract_and_apply_beliefs_sync` before `extract_beliefs_for_turn` and `_apply_beliefs_to_v2`. Preserve turn time, in-use names and private writes. Use same-text recordings or scripted replies (`benchmark._tell`).
- Lock shares by category and language plus failing IDs. Never trade passing scenarios for failures on identical recordings. Follow intentional recording changes (`_writes_lock`).
- Change expectations only in a new scenario version with `lock --rebaseline --why "reason"`. Retain version, date and reason (`writes_versions`).

**PostgreSQL and pgvector**

- Measure primary keyword retrieval separately and stay within `PRIMARY_DELTA` of local results (`tests/test_memory_pg_primary.py`).
- Install `ci-light` for both PostgreSQL 18 and digest-pinned pgvector 0.8.7-pg18 jobs. Allow both markers on one test (`.github/workflows/ci.yml`).
- Select jobs through `scripts/postgres_suite.py --marker`. Parse JUnit with `safe_xml`. Fail missing, skipped or failed `MUST_RUN` cases (`tests/test_postgres_suite.py`).
- Compare product and exact search for every question. Disable index scans only on the exact test connection via `EXACT_OPTIONS`. Emit both under `PGVECTOR_MEASUREMENT` (`tests/test_memory_benchmark_pg.py`).
- Report unverified pgvector floor differences. Fail deviations either way against verified mode floors. Require both search measurements (`tests/test_memory_benchmark_pg.py`).
- Use `lock-pgvector --from LOG --run "run"` to verify matching dataset floors. Keep the alternate search's scores for page comparison (`scripts/memory_bench.py`).
- Report both backends, second set and extraction under “Benchmark report”. Distinguish measured limits at 10× and 100× (`tests/test_memory_scale_bench.py`).

**Product measurements and real use**

- Check product measures before external scores. Report English and Arabic separately with recorded vectors. Include small stores, fourfold unrelated chat and realistic conversation lengths (`scripts/memory_product_measures.py`).
- Measure exactly the supervisor's `format_recall_block` without optional line changes. Show retrieval channels only in the interface's Memory used row (`tests/test_recall_block_is_what_is_measured.py`).
- Account for excerpt bounds with `scripts/recall_block_bounds.py`. Check whole-block budgets and retained openings for strong hits (§15 F, `tests/test_recall_room_by_rank.py`).
- Count complete blocks via `summarizer.estimate_tokens`, including rules and fences within 1,500 tokens. Split counts by strongest evidence and unanswerable questions (`tests/test_memory_product_measures.py`).
- Update deterministic token counts in `product_measures.json` alongside block changes. Measure recall, `--real-embedder` timing and first-token overhead (`tests/e2e/test_first_token_latency.py`, `tests/test_memory_product_measures.py`).
- Derive `live_lengths.json` percentiles only from immutable native backups via `live-lengths`. Never open live memory. Pad after original text with stopwords (`tests/test_memory_product_measures.py`).
- Run each stage manually with a priced model and embedder. Use temporary data and strip Kazma and credential variables (`scripts/memory_real_use.py`).
- Navigate from sidebar in both languages. Teach two facts, ask across chats, paraphrase, update, forget all matching memories on page and check abstention (`tests/test_memory_real_use.py`).
- Judge with LongMemEval prompts. Retain outcomes and tokens under `docs/audits/evidence/memory_real_use/`. Exclude replies from committed reports (`tests/test_memory_real_use.py`).
- Keep optional transcripts and retained memory outside the checkout (`scripts/memory_real_use.py`).

**Scale and latency**

- Build private synthetic stores matching recorded lengths at 1×, 10× and 100× episode counts. Insert `episode_row` with batch-encoded vectors, bypassing `write_episode` (`scripts/memory_scale_speed.py`).
- Include `extract_and_apply_beliefs_sync(private=True)` in `fill_s`. Disable deep extraction, mirrors and passages. Refuse 100× when sampled fill predicts two hours or more (`scripts/memory_scale_speed.py`).
- Use separate embedder wrappers and one untimed warmup per size. Measure fixed bilingual questions with real `recall()`, p50, p95, paid calls and tokens (`tests/test_memory_scale_speed.py`).
- Keep recall `local_only`. Limit network guard claims to httpx. Report failed priority reductions as “not lowered” in `size` and `run` (`tests/test_memory_scale_speed.py`).
- Use `run --keep DIR` to reuse filled databases, operations databases and per-size metadata including fill time. Time a fresh copy per run (`scripts/memory_scale_speed.py`).
- Stream LongMemEval-M one question at a time via `scripts/longmemeval_bench.py size`. Count rounds, tokens and distinct nonempty texts without retrieval or answering (`tests/test_longmemeval_m_size.py`).
- Estimate embedding from a length-stratified sample of those same distinct texts. Disclose padding across quartiles versus retrieval's similar-length batches (`tests/test_longmemeval_m_size.py`).

**LongMemEval inputs and runs**

- Keep untrusted datasets outside Git under `--data`. Verify SHA-256. Commit IDs, measurements and metadata only. Never commit question, conversation or answer text (`scripts/longmemeval_bench.py`).
- Stratify 100 of 500 questions deterministically by hash. Keep IDs in `sample.json`. Add 100 answerable questions for development. Reserve 300 for reporting in `split.json` (`tests/test_longmemeval_harness.py`).
- Choose on development only. Before reading report histories for extraction, writing, retrieval or answering, require `--look "why"` and log in `report_looks.json` (`tests/test_longmemeval_report_looks.py`).
- Record report-result reviews without runs via `log-reading`, naming the report files read (`log_reading`).
- Seed one dated memory per round. Run `retrieve` with real recall and no reader. Measure every answering session, `answer_in_shown` and `answer_in_block` separately (`tests/test_longmemeval_harness.py`).
- Compare whole rounds ranked by bge-m3 cosine and BM25 within median and p95 block budgets, at equal round counts and at ten (`plain_scores`).
- Use one reader for the block, whole retrieved rounds, full history, oracle and both top-ten baselines. Label truncation. Publish only with both baselines (`scripts/longmemeval_bench.py`).
- Respect `--conditions`. Isolate cache and results per `--run`. Budget reasoning (default low). Count truncation. Retry refusals next run without caching (`answer_entry`).
- Run `kazma_turn` serially through `scripts/longmemeval_turn.py` with supervisor, base prompt, question date, actual recall block and run reasoning level. Use question time throughout (`tests/test_longmemeval_turn.py`).
- Allow only `memory_search`, `memory_read` and `memory_list` for three tool rounds maximum. Skip post-turn writes. Record calls, tokens, tool requests and seconds (`tests/test_longmemeval_turn.py`).
- Use LongMemEval judge prompts. Apply `--judge2` to every answer when supplied and report agreement. Never judge refused calls (`tests/test_longmemeval_harness.py`).
- Key verdicts by judge model. Reject positional caches until `tag-judges` assigns models. Reorder cached verdicts with `rejudge`. Request missing verdicts only via `judge` (`verdict_of`).
- Measure flips with `noise` across two runs of one build. Prioritize judge disagreements in `reading-sheet` and label `model-read` reviews separately (`scripts/longmemeval_bench.py`).
- Write one compact result row per question via `dump_result` and `compact_row`. Pack verdicts and tokens in `row_lists` order with `pack_answer_run` (`tests/test_longmemeval_harness.py`).
- Unpack every answer file consistently, including page generation. Test round trips on all committed files (`tests/test_longmemeval_harness.py`, `read_answer_run`).

**Parallel language checks**

- Select up to 200 answerable non-preference development questions. Retain first 40. Report shortfall and all excluded IDs and reasons via `parallel_shortfall` (`parallel_ids`).
- Use one store for answer conversations translated into Gulf Arabic and Modern Standard Arabic. Ask each question in English and both Arabic varieties (`score_parallel`).
- Reuse cached translations. On malformed JSON retry per message. Leave truncated, refused or empty results uncached except repeated content-filter refusals (`translate_session`).
- Record refusal only when `content_refusal` identifies filtering on every attempt. Exclude dependent questions with IDs and reasons. Refuse sessions missing for any other reason (`parallel_scope`).
- Publish parallel exclusions, reasons, unanswered questions and actual denominators. Report 95% targets per wording and maximum three-point spread for expanded runs (`tests/test_benchmarks_page.py`).
- Write `reading-check` sheets for new questions outside Git in all three wordings. Import correct/incorrect counts with reader attribution into `parallel.json` (`scripts/longmemeval_bench.py`).

**Written histories and replay**

- Use identical seeding for `kazma`, `kazma_whole` and `kazma_turn`. Select question-specific stores with `answer --written LABEL` (`longmemeval_bench.seed_from`).
- Copy each facts store from `longmemeval_facts_pilot.py extract` or offline `scripts/longmemeval_replay.py`. Refuse missing facts. Run `queue_due_work` and actual queued tasks at question time (`scripts/longmemeval_written.py`).
- Run `run_global_reconsolidation` with product cadence parameters once per spanned night after facts. Disclose import-style timing, whole-history meaning thresholds and patched UTC zone (`tests/test_longmemeval_written.py`).
- Validate stored data and step metadata. Refuse missing question times, failed merges, duplicate current facts on the same day, pending weeks or rebuilds (`store_unfinished`).
- Check due weeks through `_due_periods` and detect deleted completed summaries. Verify planned monthly and project roll-ups via `plan_rollups` on disposable copies at question time (`tests/test_longmemeval_written.py`).
- Distinguish unsettled `--sweeps` from failed calls. Leave outages unwritten. Permit repeatedly filtered weeks only as failed entries listed in `weeks_refused` (`tests/test_longmemeval_written.py`).
- Report `weeks_unsummarized` on answer rows and unanswered deep passes beside measurements. Keep evidence limited to IDs, counts and measurement descriptions (`written_with`).
- Record extraction maps. Resolve replacement references by subject, value and `fact_names.same_statement`. Supply held but unshown facts and count cross-name matches (`tests/test_longmemeval_replay.py`).
- Report `refs_added`, `refs_lost` and `no_reply`. Use null for unmeasured counts (`tests/test_longmemeval_replay.py`).
- Never shrink conversation excerpts for summaries that cannot fit. Derive summary labels and months from stored period keys across zones (`tests/test_recall_room_by_rank.py`).

**External comparisons and publication**

- Map LoCoMo conversations to shared spaces with both speakers and an asker. Leave assistant replies empty. Score original and audited answers via `scripts/locomo_bench.py` (`tests/test_locomo_bench.py`).
- Keep reader prompt and data outside Git. Budget for repeated extraction when regenerated fact identifiers change on resume (`scripts/locomo_bench.py`).
- Use one personal space per BEAM conversation with user as operator. Pair each user message with its following reply in `scripts/beam_bench.py` (`tests/test_beam_bench.py`).
- Anchor rounds at UTC midnight. Start unanchored sessions one day after the previous session. Separate rounds by one minute (`scripts/beam_bench.py`).
- Average met rubric points for each ability. Omit whole-history comparisons. Require denominators, unanswered and failed extraction counts, tier and CC BY-SA 4.0 attribution (`tests/test_beam_bench.py`).
- Represent Healthcare as one shared space with one store per channel. Merge for single recall via `scripts/groupmembench_bench.py` (`tests/test_groupmembench_bench.py`).
- For BEAM and GroupMemBench `written`, copy conversation or merged domain stores. Add weekly summaries, roll-ups and tenant-aware nightly merge at question time (`longmemeval_written.write_rest`).
- Identify `answer --written` with `WRITTEN_ALL` and `summaries_written`. Disclose batched post-fact processing. Verify summaries in store and block (`tests/test_beam_bench.py`, `tests/test_groupmembench_bench.py`).
- Generate numbers from committed results. Identify omitted conditions. Emit `W9_UNMEASURED` only for missing files and remove notices once results exist (`benchmarks_page._w9`).
- Run four matched-budget baselines on LongMemEval, LoCoMo, MemoryAgentBench, BEAM and GroupMemBench. Fit both plain rankings to observed median and p95 block sizes (`longmemeval_bench.EQUAL_SIZE`).
- Always include first memory. Add whole nearest memories while rendered text fits. Record `size_budgets` and validate against real blocks via `equal_size_problems` (`fit_budget`).
- Record evidence hits, every evidence session and answer phrases per retrieval condition. Support model-free `proxies` runs. Keep `kazma_answer_in_shown` alongside block matches (`PROXY_FIELDS`).
- Use LoCoMo evidence IDs, BEAM source chat IDs and MemoryAgentBench's matcher. Limit BEAM and GroupMemBench phrases to eight words (`phrase_words`).
- Preselect 300 questions by category for LoCoMo, MemoryAgentBench and BEAM 100K turn runs. Commit only IDs in `turn_sample*.json`. Report rates over samples (`draw_by_category`).
- Use `longmemeval_turn.run_turn` with LoCoMo's asker bound. Keep calls scoped to the selected run (`ask_turns`).
- Allow supported judge endpoints. Use Google's thinking configuration and reserve `THINKING_ROOM` for each judge. Retry empty verdicts via `usable_verdict`. Bill reasoning through `billed_output` (`tests/test_longmemeval_harness.py`).
- Divide LongMemEval rates by answered questions per condition (`<condition>_n`). Reject rates without counts in `benchmarks_page.RECALL_FIXES_RUNS` (`tests/test_benchmarks_page.py`).
- Support `--bound` and `--level` for deep writes and `--rounds N` for BEAM and GroupMemBench. Time write calls in `calls-<model>.jsonl` without text (`longmemeval_facts_pilot.deep_pass_bound`).

**Evidence retained by the reader**

- Read displayed episode IDs from rendered English and Arabic block lines. Recognize `(memory ID)` and truncated-line `memory_read("ID")` markers. Ignore IDs inside memory content (`longmemeval_bench.kept_ids`).
- Report retrieval `kept` and `every_answer_session_kept` separately from returned rounds. Run model-free `kept` on written LongMemEval stores and `memoryagentbench_bench.py` (`tests/test_bench_block_lines.py`).
- Compare returned and retained lines with block verdicts. Classify lost answer text as strong or weak, truncated or omitted, or spread across memories (`cut_line`).
- Use `turn-tools` with matching run cache only. Compare tool use against block and turn verdicts. Keep `tool_calls` arguments and response sizes outside Git (`tests/test_bench_block_lines.py`).
