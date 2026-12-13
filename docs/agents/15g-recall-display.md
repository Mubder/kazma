<!-- AGENTS.md, piece 15g-recall-display. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Which recall instructions to show**

- Budget candidate lines against the longest applicable rules in `_assemble`. Omitting unused instructions must never widen excerpts or admit more lines (`tests/test_recall_rules_only_when_needed.py`).
- Show the `memory_read` truncation instruction only for retained lines ending with that note. Explain IDs only when conversations appear (`recall._rules`).
- For list requests, keep the matched count and require `memory_list` before counting or listing. Explain empty results in the query language (`recall._rules`, `_nothing_listed`).
- Test each conditional instruction with and without its corresponding content. Use unconditional rendering as a negative control (`tests/test_recall_rules_only_when_needed.py`).

**Time and event order**

- Recognize dates, elapsed time, before/after, first, last and sequence questions in English, Gulf Arabic and Modern Standard Arabic (`question_shape.asks_about_time`, `tests/test_recall_time_order.py`).
- Use `closed_words_apart` for Arabic conjunctions and prepositions. Exclude “first of all”, “أول شي”, introductory “أولاً” and sentence-final “بعد” meaning “yet” (`tests/test_recall_time_order.py`).
- Set `RecallResult.time_question` for time questions, named periods and historical truth. Select lines and allocate space by score before sorting retained episodes oldest first (`format_recall_block`).
- Preserve score order for other questions. Chronological display must never increase the block budget (`tests/test_recall_time_order.py`).
- Identify event order and elapsed spans with `question_shape.asks_order_or_span`. Exclude “between you and me”, “بيني وبينك” and “من أول” (`tests/test_recall_two_events.py`).
- Score turns and summaries by the better coverage of the whole question or individual `order_parts`. Preserve fact scoring, thresholds and gaps (`tests/test_recall_two_events.py`).
- Keep dated occurrences distinct via `_by_event`. Return up to `limits.ORDER_LIMIT` (8) per kind, presenting retained conversations oldest first (`tests/test_recall_two_events.py`).
- Recognize “in which order”, “the order in which” and requests for “the order of” or “ترتيب” in both time and order readers (`tests/test_recall_order_of.py`).
- Require multiple items for “order of” requests. Recognize conjunctions, commas, counts, demonstratives, sound plurals and supported broken plurals (`_more_than_one_en`, `_more_than_one_ar`).
- Exclude single-event schedules, tidying and team rankings. Split joined Arabic “و” like English “and” via `_and_apart`. Keep “وصلت” intact (`tests/test_recall_order_of.py`).
- Pair positive and negative questions across all three language variants. Verify both events through real recall with recognition disabled as control (`tests/test_recall_two_events.py`, `tests/test_recall_order_of.py`).

**List requests and excerpt lengths**

- Exclude frequencies following “every” or “كل”, including mornings, weekdays and weekends (`question_shape._EVERY_SPAN_EN`, `question_shape._EVERY_SPAN_AR`, `tests/test_recall_lists_step5.py`).
- Share list space evenly through `_room_by_rank`. Give the first item no extra allowance (`tests/test_recall_lists_step5.py`).
- Center bounded `memory_list` excerpts on requested words only when the opening contains fewer matches (`episode_text.display_parts`, `tests/test_recall_lists_step5.py`).
- Test each English list expression in Gulf and standard Arabic, with frequency exclusions and negative controls (`tests/test_recall_every_time.py`).
- Recognize “كل مرة”, “كل واحد”, “كل وحدة”, “كل شي”, “كل شيء”, demonstratives and “قوائم”. Exclude “قبل كل شي” (`question_shape._ALL_AR`).
- Support possessive endings after “كل”. Accept masculine “ه” only in the sound plural “اته” to avoid confusing folded feminine endings (`tests/test_recall_every_time.py`).
- Use `_ALL_CLOSED_AR` for “و”, “ف” and articles. Preserve prepositions in “بكل” and “لكل”. Avoid treating every bare noun after “كل” as a list (`tests/test_recall_every_time.py`).

**Arabic matching and long questions**

- Apply the shared one-letter prefix rule to stored words in `query_terms.coverage`. Match “ودبي” to “دبي” without splitting “وجه” (`tests/test_memory_prefix_rule.py`).
- For question words ending in “ات”, derive singulars only when four or more letters remain. Match “اشتراكات” to “اشتراك”, never “بنات” to “بن” (`query_terms._one_of`, `tests/test_memory_arabic_and_plural.py`).
- Expand contractions before tokenization except when measuring recall evidence coverage (§15 G, `query_terms.py`). Keep `recall._ARABIC_LIFT_SCALE` at 1.0 under `scripts/memory_threshold_sweep.py sweep --arabic`.
- For overlong inputs use `belief_extractor.deep_pass_question` alone. Fit opening, “[…]” and eligible final words within `limits.DEEP_PASS_QUESTION` (1,500 characters). Match held facts against that excerpt.
- Extract tails only from the user’s own words. Exclude open code fences, forwarded messages, quoted mail and leading instructions (`own_words.last_words`).
- Test bilingual personal and third-party endings separately. Declare the message-form-1 replay exception and catch independent slices with a planted control (`tests/test_deep_pass_head_and_tail.py`).

**Reader comparisons**

- Compare identical-build runs on shared questions per condition. Record scores and IDs whose verdicts changed (`longmemeval_bench.noise`, `tests/test_longmemeval_harness.py`).
- Report per-question gains and losses alongside the net change for paired blocks (`longmemeval_bench.pair_changes`).
- Keep a change only with two gains per loss. Prove time steps on the cheap reader once and gemini-3.8-flash twice per arm (`longmemeval_bench.pair_changes`).
- Count a question moved only when both runs agree against both baselines. Revert only when losses exceed noise on untouched questions (`longmemeval_bench.noise`).
