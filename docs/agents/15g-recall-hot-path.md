<!-- AGENTS.md, piece 15g-recall-hot-path. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Recall work and storage**

- S4. Read install-root kazma.yaml through `config_loader.install_yaml_section` once per modification time and size. Keep parsing off the hot path (`tests/test_install_yaml.py`).
- S5. Limit FTS update triggers to indexed columns. Upgrade existing triggers through `ensure_primary_schema` (`tests/test_memory_fts_triggers.py`).
- C4. Scope `query_terms.normalised_once` to one recall. Compute `content_terms` per distinct text and `normalised_word` per distinct word. Discard both caches on exit.
- Try Arabic article forms only for eligible initial letters. Verify identical results with and without memoization across benchmark stores (`tests/test_recall_statement_count.py`).
- Read `_memory_cfg` once. Reuse ranked rows via `_remember_rows` and fetch missing display rows together via `_display_rows`.
- Batch access increments by table and count in `flush_access_bumps`. Declare bounded exceptions to the ban on per-hit and per-candidate statements (`tests/test_recall_statement_count.py`).
- Fetch neighbouring turns in groups of `recall._OR_TERMS` (200). Build OR expressions inside `_or_chunks` loops or declare each bound (`tests/test_or_terms_bounded.py`).
- For ID lists on ID-keyed memory tables, use `+tenant_id = ?` with text tenants. Verify primary-key lookup plans (`tests/test_recall_statement_count.py`).
- Cap each result kind and `memory_search` requests at `limits.RECALL_LIMIT_MAX` (100). Limit keyword fallback to `_FALLBACK_WORDS` (900), including Arabic forms (`recall.py`).
- W3. On `/new`, promote via `consolidator.promote_working_memory`. Justify every hard deletion of episodes, facts or entities. Forbid pattern-based cleanup (`tests/test_memory_deletes.py`).
- S2. Register recall, federated search, memory health, transcript search, promotion and golden evaluation in `_LOOP_STALL_HELPERS`. Detect aliases (`tests/test_static_gates.py`).
- Use `asyncio.to_thread` for memory calls including supervisor lookup, probes, tools and health cards. Trace SQLite execution across routes and tools (`tests/test_memory_routes_tenant_scope.py`).
- W2. If extraction threads are busy, unavailable or fail, queue both sides as `post_turn_memory` for retries through `consolidator._run_turn_memory`.
- Preserve tenant, session, turn, speaker, time and outside sources in deferred writes. Warn and count `enqueue_fail` on refusal (`consolidator._defer_turn_memory`).

**Part F. Time, follow-ups, lists and IDs**

- Resolve these questions without model calls. Test English, Gulf Arabic and Modern Standard Arabic through the actual recall path (`tests/test_memory_recall_part_f.py`).

**Periods and historical facts**

- Read past-tense periods in the operator’s zone. Prefer when something was said over a counted stretch describing its topic (`time_words.read_time`).
- Include today through now in rolling spans and current weeks. Anchor month-specific stretches to that month’s final days (`memory/time_words.py`).
- Treat a closing “last month” as part of its stretch. Keep unrelated stretches independent (`memory/time_words.py`).
- Exclude months and years setting the window from content terms. Keep topical dates following “about”, “عن” or an overriding stretch (`time_words.read_time`).
- Exclude recognized period words through `recall._without_time_words` or `_search_words`. Preserve lookalikes such as “the last 3 emails” and “السنة الدراسية” (`tests/test_memory_recall_part_f.py`).
- Treat “how many” and “كم” as questions. Interpret “آخر كم يوم” and “قبل كم يوم” as three days. Exclude noncalendar qualifiers (`memory/time_words.py`).
- For statements made during a period, retain only turns and facts stated then (`_turns_in_time`, `_facts_in_time`).
- For facts true during a period, include earlier values valid then via `_belief_history` and `_held_in`. Prioritize turns from that period (`_turns_in_time`).
- Show dated earlier values before current ones for “at first” or “before we moved”. Exclude routine expressions like “before work” (`tests/test_memory_recall_part_f.py`).

**Follow-ups and shared-space answers**

- Expand a follow-up search with the preceding user message. Follow chains back at most two bounded messages, skipping blanks and small talk (`question_shape.standalone_query`).
- Omit the chat’s turns already visible to the model via `turns_in_context` and `_not_in_context`. Keep turns outside that context eligible (`recall.py`).
- Join stored follow-ups to their preceding turn regardless of author. Include the preceding turn when a follow-up itself matches (`recall._with_neighbours`).
- Join up to one preceding and two consecutive following turns on the same line. Skip already displayed IDs (`recall._with_neighbours`).
- Scope every neighbour query to the asker’s space via `narrowed_to`. Join only recallable tiers in the same session (`tests/test_recall_shared_neighbours.py`).
- Label each shared-space part independently via `_who`. Use “User:” for the asker and other members’ own names for their turns (`tests/test_recall_shared_neighbours.py`).
- Only in enforced shared spaces, use `_answered` to pair adjacent questions and answers in either recall direction (`tests/test_recall_shared_neighbours.py`).
- Require a final “?” or “؟” ignoring trailing whitespace (`question_shape.ends_in_question`). The next turn must contain nonblank user text from another recorded author (`_answered`).
- Require both author IDs and a nonnegative time gap within five minutes (`limits.ANSWER_WITHIN_S`). Accept 300 seconds and reject 301 (`tests/test_recall_shared_neighbours.py`).
- Never call `_answered` in personal spaces or with Spaces off. Ordinary follow-up joins still apply (`tests/test_recall_shared_neighbours.py`).
- Keep joined IDs in metadata, without copying between rows. Forgetting either turn removes it from its neighbour’s line (`tests/test_recall_shared_neighbours.py`).
- Propagate outside-source stamps from joined IDs to the displayed line via `_mark_outside` (`tests/test_recall_shared_neighbours.py`).
- Preserve other members’ labels when resizing two-sided excerpts via `_kept_who`. Keep the original line when relabeling would misattribute it (`_labelled_again`, `tests/test_recall_shared_neighbours.py`).
- On failed neighbour reads, retain available lines, warn and set `RecallResult.beside_unread`. Report incomplete results in the question’s language via `memory_search` (`recall.py`).

**Lists and counts**

- For `asks_for_all`, show compact results up to `limits.LIST_LIMIT` per kind, double the gap and direct the model to `memory_list` (`tests/test_memory_recall_part_f.py`).
- Keep `memory_list` read-tier, fenced and limited to the caller’s tenant. Exclude forgotten records (`memory/memory_list.py`).
- C5 22b. Recognize counts and totals via `question_shape.asks_how_many`. Set `RecallResult.gathering` independently of list detection (`tests/test_memory_gathered_line.py`).
- Center eligible weak lines on matching words or the retrieved passage at `RECALL_OTHER_LEAST`. Preserve joined lines and attribution (`recall._gathered`).
- Never lower admission thresholds or request lists solely because a question counts. Preserve other questions’ blocks byte-for-byte (`tests/test_memory_gathered_line.py`).

**English totals**

- Count “how many”, requested numbers or counts, sums and explicit totals. Exclude unrelated identifiers such as “the phone number of” (`question_shape._COUNT_EN`).
- Recognize totals across money, time and distance. Cover “altogether”, “in all”, “combined” and “overall” in amount questions (`tests/test_memory_gathered_line.py`).
- Accept “total” or “combined” at clause end, before commas, scope, verbs or subjects. Exclude unrelated modifiers like “total eclipse” (`_TOTAL_WORD_EN`).
- Accept “overall” beside amount questions, comma-separated, at the end or before a time range. Exclude unrelated uses (`_TOTAL_WORD_EN`).
- Outside direct amount questions, restrict totals to recognized nouns and positions. Distinguish “in all” from a range such as “in all my trips” (`_TOTAL_EN`, `_BARE_TOTAL_EN`).

**Arabic counts**

- Recognize “كم مرة”, “عدد”, “مجموع”, “الإجمالي” and “إجمالاً” with supported prefixes and possessives. Require a quantified noun before “الكلي” (`question_shape._COUNT_AR`).
- Split folded sentences at each “كم”, “وكم” or “فكم”. Count if any clause qualifies (`_kam_clauses`, `_kam_counts`).
- Read through adverbs like “بالضبط”. Empty clauses ask amounts. Count “من” plus a noun except time and amount phrases (`_kam_clause_counts`).
- Interpret “بال” as a rate only before rate units, currencies or shares. Count “كم بالون” normally (`_kam_clause_counts`).
- Count indefinite nouns. Treat articles, holdings, “حق”, measures, amounts and duration verbs as amount questions. Preserve exceptions like “ألف” and “ألبوم” (`_kam_clause_counts`).
- Strip articles and possessives for measure recognition, restoring feminine endings. Count ambiguous money nouns only bare before verbs or holdings (`_kam_bases`, `_kam_clause_counts`).
- Recognize bare and prefixed amount verbs and past endings. Preserve plurals in “ات” and verb-like nouns followed by verbs or holdings (`_kam_is_verb`).
- Infer bare verbs from following names, relatives, companions or pronouns. Exclude reporting verbs. Allow only time, place or adverbs afterwards (`_kam_verb_by_its_subject`).
- Accept definite subjects only after derived verb shapes. Exclude verbal nouns such as “تقرير” and “استثمار” (`_verb_shaped`).
- Preserve counted people, units, feminine nouns and parts of definite wholes. Keep “كم كتاب أخوي قرأ؟” a count (`tests/test_memory_gathered_line.py`).
- Expect ambiguous short verbs before articles, isolated verbs and extended subject complements to read as counts under `_kam_verb_by_its_subject`.
- Pair every count alternative and Arabic exclusion with English examples. Test clause positions, ownership, articles, unseen words and positive and negative controls (`tests/test_memory_gathered_line.py`).

**Word matching, results and benchmarks**

- W6. Fold query and stored words for memory, belief and entity listings and all three page searches. Combine with FTS using OR (`memory/word_search.py`).
- Match Arabic “my” forms on both sides even alongside exact matches. Protect names and `speakers._AR_NOT_MINE` exceptions. Keep duals, broken plurals and “our” distinct (`tests/test_memory_lists_any_spelling.py`).
- Compose letters with marks before removing marks. Match digits across scripts inside Latin words. Fold only plausible Arabic or numeric candidates (`tests/test_memory_lists_any_spelling.py`).
- Pass columns as bytes to `word_search.holds`. Justify each page or tool comparison using raw LIKE, MATCH or instr on memory text (`tests/test_memory_lists_any_spelling.py`).
- End recalled conversation lines with memory IDs including joined turns. Count single digits only in recall coverage via `content_terms(digits=True)` (`tests/test_memory_recall_part_f.py`).
- Register `recall_incomplete_note` as `memory_incomplete`. Raise primary PostgreSQL search failures through `search_state_episodes(strict=True)` (`tests/test_memory_recall_part_f.py`).
- Check degraded or failed results from `recall` and `search_with_status` or declare exceptions. Reserve failure-suppressing `search` for internal context (`tests/test_memory_recall_part_f.py`).
- Use one background score per question for admission only. Preserve ranking independently (`recall.py`).
- Exercise dense, follow_up, list and temporal categories with feature-removal controls. Record raw follow-up vectors under extended deadlines (`tests/test_memory_benchmark_part_f.py`, `scripts/memory_bench.py`).
- Preserve sealed IDs via `ids_hold_since` and `benchmark.memory_fingerprint`. Mark additions `new_in` so `benchmark.dataset_as_of(data, 5)` reproduces v5 (`tests/test_memory_benchmark_part_f.py`).
- Assign joined or replaced memories their displayed line’s margin. Exclude list questions from edge checks (`tests/test_memory_benchmark_part_f.py`).
- Label new dataset scores local and pgvector floors unverified until `lock-pgvector` identifies a CI run (`scripts/memory_bench.py`).

