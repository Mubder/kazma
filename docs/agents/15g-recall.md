<!-- AGENTS.md, piece 15g-recall. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**G. Recall by evidence**

**Ranking and limits**

- Rank local and Postgres-primary turns and facts through `recall._rank_by_evidence`. Combine similarity above background with content-word coverage. Reject position-only ranking (`tests/test_memory_relevance.py`).
- Average similarity ranks 4–15, filling missing samples up to five with 0.5. Apply measured small-store adjustments only where eligible (`recall._question_background`).
- Apply benchmarked per-kind floors, strength thresholds and maximum gaps behind the best match. Return nothing when no candidate qualifies (`_evidence_rules`, `recall._rank_by_evidence`).
- Label weak matches “possibly related”. Use recency and fact standing for ordering. Never demote frequently accessed facts (`tests/test_memory_relevance.py`).
- Score keyword hits by stored vectors too. Implement `VectorBackend.similarities` for every backend. Merge hybrid hits by ID, preferring local scores (`HybridVectorBackend.search`).
- Without comparable vectors require at least half the question's content words. Apply the same floor to mirror additions, excluding locally judged rows (`tests/test_memory_relevance.py`).
- Run past-chat search when recall finds nothing. Require more than half the question's content words (`transcript_recall.search_transcripts`).
- Gather facts by keywords, meaning, graph proximity and retrieved turns' `source_session`/`source_turn` provenance. Avoid substring links. Expand subject slugs for display (`recall._recall_beliefs`).
- Seed from all entity names. Read neighboring facts hop by hop, one round beyond the radius to include outer edges (`recall._belief_neighbourhood`).
- Extract only the latest user text via `turn_input.extract_latest_user_text(messages, image_marker=False)`. Exclude image payloads from recall, routing and language selection (`tests/test_memory_question_bounds.py`).
- Keep 2,000 characters across both ends plus separator. Limit graph seeds to 32 distinct terms. Bound FTS spellings at `2 * _QUESTION_MAX_TERMS` (`recall._fts_match_words`).
- Compare Python calls and SQLite steps for 2,000 versus 20 words. Require at most double. Remove bounds for the negative control (`tests/test_memory_question_bounds.py`).
- Memoize each embedding including failures once per recall via `_QUERY_MEMO`. Limit `_embed_within` to two daemon workers until `memory.v2.recall_deadline_s`, default five seconds.
- On embedding timeout or failure return keyword results, mark `RecallResult.degraded` and describe incomplete tool searches even with no matches (`tests/test_memory_recall_deadline.py`).
- Use `embedder._EmbedderBreaker` for both embedders. Double cooldown from 30 seconds to ten minutes. Log once per opening, suppress calls and report embedder_unavailable.

**English and Arabic search terms**

- Share `memory/query_terms.py` across keyword search, coverage, mirrors and transcript fallback. Filter English, Gulf and MSA stopwords. Fold Arabic via `documents.arabic.fold_for_search`.
- Separate underscores, normalize light plurals and articles, and match whole-word prefixes through `mentions`. Never count “out” inside “about” (`tests/test_memory_relevance.py`).
- Use `query_terms.text_words` for keyword indexing, list queries, passage spans and event forms. Declare every alternate tokenizer, including `held_facts` positions (`tests/test_memory_contractions.py`).
- Strip English 've, 're, 'll, 'd, 'm and 's after letters across straight, curly and modifier apostrophes (`query_terms.text_words`).
- Expand n't into verb and “not”, handling can't, won't, shan't and ain't. Preserve other apostrophe tokenization and the apostrophe-free fast path (`tests/test_memory_contractions.py`).
- Keep `content_terms` on its declared token rule for evidence shares. Measure contraction changes separately against precision locks (`tests/test_memory_contractions.py`).
- Apply bilingual clause and MSA function stopwords while retaining عدد، به، بها and إذا (`query_terms.py`).
- Exclude “now” and الحين from content. Keep “these days” and هالأيام (`tests/test_memory_fact_languages.py`).
- Use `query_terms.any_word_match` for facts and things searches. Match content words, falling back to literal text for common-word-only queries (`tests/test_memory_search_common_words.py`).
- Pass `asked=` explicitly to `query_terms.coverage` and `search_terms`. Supply original questions for turns and space member names through `names=` (`tests/test_memory_asked_word_forms.py`).
- Use original questions for summary, Knowledge and research coverage. Pass `asked=""` for facts because `fact_names.asked_as_mine` handles possession. Declare every empty-question exception.
- Match Arabic question forms to plain memory words in one direction only. Permit possessive “my” and ل, retaining ب (`query_terms._asked_forms`).
- Preserve names, intrinsic endings and alef maqsura in `word_search._forms`. Remove ل only leaving four letters excluding possessive suffixes, or for `SHORT_PLACES` (`query_terms.without_prefix`).
- Use `query_terms.proclitic` in `mentions`, `word_term`, list and forget matching. Allow articles before at least three letters. Apply bare-prefix limits including و/ف.
- Share one `SHORT_PLACES` list. Declare exceptions for closed prefix lists. Check first-letter slicing and regex character classes across packages (`tests/test_memory_prefix_rule.py`).
- Append original-spelling and folded variants after base words, preserving mirror priority for the first eight. Exclude temporal words and their forms (`recall._search_words`).
- Carry forms through FTS, LIKE fallback, whole-word checks and mirror lookup. Reserve unexpanded searches for precomputed mirror words, transcripts and panel input (`tests/test_memory_asked_word_forms.py`).
- Pass `forms=` through every cut via `RecallResult.focus_forms` and `word_spans`. Count each question word once. Supply space names to `_keep_sides` (`tests/test_memory_asked_word_forms.py`).
- Recognize exact closed-list words first via `query_terms.closed_word`. Allow و/ف, prefixed articles and eligible bare prepositions. Split prefixes for patterns with `closed_words_apart`.
- Derive Arabic time vocabulary from patterns and tables via `_ar_time_words`. Cover prefixed relative phrases, months, openers, pronouns and small talk (`tests/test_memory_closed_word_prefixes.py`).
- Read امبارح, منذ, Gulf من with counts, explicit years and day-before-yesterday phrases bilingually. Recognize Gulf چم/جم as كم (`time_words.py`, `question_shape.py`).
- Write Arabic expressions, comparisons and lookup tables in folded spellings wherever input is folded. Include folded companions or justify raw-text exceptions (`tests/test_arabic_patterns_folded.py`).
- Cover compiled, inline, concatenated, formatted and class patterns, table lookups, aliases and partials. External pattern builders, `content_terms` and translation tables escape this check (`tests/test_arabic_patterns_folded.py`).

**Remembering and filtering turns**

- Use `memory/remember_request.py` for English and folded Gulf/MSA whole phrases with optional و/ف. Require clause opening after only recognized greetings, conjunctions, courtesies or request forms.
- Require explicit asking forms in questions. Exclude recollection, “do/did you remember”, quotations and translation input. Preserve feminine and colon-marked Arabic imperatives (`tests/test_remember_request_opens_its_clause.py`).
- Strip marks from colon labels. Never classify remember requests as speaker labels (`own_words`). Promote requested turns through `episode_row` and treat them as durable cues (`is_filler_turn`).
- Keep `dual_write.mirror_belief` unavailable. Mark processed episodes with `_DEEP_PASS_VERSION` to skip repeats. Construct the embedder singleton once under lock (`tests/test_memory_write_path_items.py`).
- Retain small-talk rows but exclude from local, Postgres and mirror candidates. Skip recall and transcript lookup for small-talk queries (`episode_text.is_small_talk`).
- Require whole-message greetings, thanks or farewells with replies under 1,000 characters. Acknowledgements require replies under 200 to preserve reports (`episode_text.is_small_talk`).
- Check durable cues before classifying filler. Never discard short statements by length. Treat messages over 400 characters as nonfiller without scanning cues (`belief_extractor.is_filler_turn`).
- Match longest whole phrases first, allowing tails only after phrases, plus laughter, pauses and conjunctions in both languages (`episode_text.is_small_talk_words`, `tests/test_memory_short_statements.py`).
- Skip `micro_consolidation` for filler during post-turn and reconciliation. Require every queueing function to check filler or declare an exception (`tests/test_filler_queues_no_deep_pass.py`).

**Fact identity and mutation**

- Give `belief_mutation._classify_predicate` precedence over supplied types. Use `_kazma_name` to recognize reordered or inflected functional, state, favourite and rotating predicates (`tests/test_memory_kazma_class_wins.py`).
- Treat plural names as sets via `_names_a_list`. Preserve verb endings in lives_in and works_at. Keep the_name and is_name singular (`tests/test_memory_kazma_class_wins.py`).
- Preserve user-stated lists for `_LISTABLE` names works_at, active_project and current_role. Require authority to replace all user values together (`tests/test_memory_kazma_class_wins.py`).
- Keep the newest user statement among concurrent single values, otherwise newest overall. Close extras at the survivor's start, never before their own (`belief_mutation._survivor`).
- Preserve established set entries despite single-value extraction labels unless `kazma_classifies` overrides. Never close ordinary lists as duplicate current rows (`belief_mutation._established_kind`).
- Size repairs via `scripts/memory_reopen_lists.py size`, back up before `apply --db --yes`, audit each reopened entry and exclude forgotten rows (`memory/list_reopen.py`).
- Under the mutation lock reuse same-subject, same-type predicates matching words despite order, fillers or plural s. Preserve trust checks. Never merge by similarity (`canonical_predicate`).
- Reconsolidate same-word duplicates by latest statement among equal sources. Preserve disagreements between user statements and inferences (`merge_same_word_predicates`, `tests/test_memory_predicate_names.py`).
- Give the deep pass `predicate_vocabulary`. Request reuse of existing names and exclusion of transient run status and internal IDs (`tests/test_memory_predicate_names.py`).

**Forgetting**

- For `memory_invalidate(forget_source_turn=true)` forget the source episode via `forget.forget_belief_source`. Accept memory IDs. Raise `RefusedBeforeEffect` for unknown IDs (`tests/test_memory_list_stays_a_list.py`).
- Sweep distinctive values across tenant memories only for single tokens of six or more characters containing digits, hyphens or underscores (`forget._distinctive_value`).
- Require one-time approval for `memory_forget_mentions` (§15 I). Require three folded letters or digits, show all forms and honor selected forms (`forget.mention_too_short`, `forget.forget_mentions`).
- Match whole words with forget-specific folding preserving ى/ي and ة/ه. Match slug IDs. Exclude internal person and assistant names (`memory/mention_match.py`).
- Search the tenant's complete memories, current, ended and archived fact fields, summaries, entities, merges, groupings, changes, legacy rows and queued turns (`forget.mentions_inventory`).
- Report matching About me content without editing via `about_me_holds_it`. Journal mentions by ID only, hashing entity IDs (`forget.forget_mentions`).
- Remove matching lessons and history via `self_improvement.lesson_items` and `forget_lessons`. Never append task quotations to lessons (`tests/test_memory_list_stays_a_list.py`).
- For forget operations call `forget.keep_turn_out` only on personal requests, including polite English and Arabic questions. Exclude quotations, other speakers and translations (`memory/forget_request.py`).
- Preserve turns where the model independently retires facts during an update. Allow the quick pass to record replacement facts (`tests/test_forget_only_when_asked.py`).

**Finding facts in English, Gulf Arabic and MSA**

- Define single-sense bilingual questions beside `fact_names.KINDS` in `ASKED_WITH`. Justify meaning-only predicates in `NOT_ASKED_BY_WORDS`. Source favourites from `arabic_facts.favourite_kind_words` (`tests/test_memory_fact_languages.py`).
- Add `asked_words` to fact coverage through `recall._belief_candidate`. Search `kinds_asked` first via `_belief_search_words` locally and on Postgres. Leave fact vectors unchanged.
- Derive kinds from predicate words via `fact_names.fact_kind`, `LISTS`, `_FEW` and role or employer aliases. Add kinds only for measured misses (`tests/test_memory_fact_kinds.py`).
- Keep explicitly named personal facts regardless of evidence on both paths (`recall._named_facts`). Resolve `_ASKER_ENTRY` to user or identified member. Apply `benchmark.NAMED_MARGIN`.
- Require personal references to city or home as the question's target. Exclude modifiers, locations, favourites and unrelated senses (`fact_names.ASKED_AS_MINE`, `kinds_said_of_the_user`).
- Recognize “my city”, “I call home” and Arabic possessives مدينتي, بيتي and ديرتي after question or becoming words (`tests/test_memory_fact_languages.py`).
- Retain all personal facts only when the kind exhausts the question. Respect additional qualifiers. Build possessive patterns from nouns alone (`_kinds_it_is_all_of`, `ASKED_ALONE`).
- Recognize occupation, dietary restriction and marital status phrases through `ASKED_AS_MINE`. Require Arabic personal cues such as خططي or شريت where ownership matters (`fact_names.py`).
- Match doctor nouns and adjacent أراجع only when asking which doctor, excluding treatment qualifiers. Require final أهتم with أي asking about a thing (`test_the_three_ways_ask_alike`).
- Recognize أسوق and زرت/زرتها. Keep ambiguous English “drive” and “visit” out of standalone keyword triggers. Require what/which for driving questions (`tests/test_memory_fact_kinds.py`).
- Recognize personal dog, cat and pet terms including حيواني الأليف. Exclude bare حيواني, “pet peeve” and “pet project”. Recognize متزوج (`tests/test_memory_fact_kinds.py`).
- Match opening “Can I eat” or “أقدر آكل” with a food from `fact_names.DIET_FOODS`. Exclude broad menu, place, time, demonstrative and أتناول questions (`test_the_three_ways_ask_alike`).
- Treat عدد, “places” and الأماكن as request words when isolating a list kind (`fact_names.words_beside_the_kind`).
- Group plans, goals, interests, purchases, attendance, visits and habits by kind across names (`fact_names.LISTS`). Preserve distinct service, tool, ownership and ambiguous travel predicates.
- Expand eligible current facts across names for the same subject and tenant without renaming or merging entries. Respect `_LIST_SIBLINGS_OF` and `_LIST_NAMES` (`recall._list_siblings`).
- Show original predicate entries first. Include other names only for whole-kind requests or matching qualifiers (`recall._asks_the_kind`, `test_a_list_of_some_of_a_kind_shows_its_own_first`).
- Rank sibling entries by question words in names and values before recency. Use event day when available (`recall._named_by`, `recall._list_siblings`).
- Run `benchmark.run_fact_languages` on quick-pass facts in both languages and one- and five-fact stores. Record vectors separately via `scripts/memory_bench.py fact-languages-vectors` (`tests/test_memory_fact_languages.py`).
- Check each kind in English, Gulf and MSA against stores of 1, 5 and 35. Record `scripts/memory_bench.py fact-kinds-vectors` separately (`tests/test_memory_fact_kinds.py`).
- File bilingual turns through quick extraction and scripted deep replies via `_apply_beliefs_to_v2`, including `users_names` and `name_to_file`. Test 1, 5 and 30 facts (`benchmark_kinds.run_fact_languages_kinds`).
- Require every kind's first-person, object-specific and alternate-sense questions in all three forms. Record `scripts/memory_bench.py fact-languages-kinds-vectors` separately. Preserve measured limits and controls (`tests/test_memory_fact_kinds.py`).

**Time and pending changes**

- Format times in the operator's `resolve_cron_zone`. Set turn day from `at` and fact months from validity. Warn and omit unreadable dates (`tests/test_memory_recall_dates.py`).
- Prefer explicit starts and event days. Mark model-interpreted dates on user statements. Keep dates after reading tags and before content on one line (`recall._date_hits`, `_dated_line`).
- For current functional and state facts follow `supersedes_id` within tenant. Include previous value and validity months. Never show forgotten values (`tests/test_memory_recall_dates.py`).
- Attach accessible memory IDs to both changed values using source session and turn via `recall._stated_in`. Omit IDs for unchanged facts (`tests/test_memory_changed_value_sources.py`).
- Fetch newest open, unexpired pending change for each current fact in its tenant via `recall._waiting_changes`. Preserve facts without a change log (`tests/test_memory_waiting_change_in_recall.py`).
- Append `WAITING_CHANGE` with proposed value or `WAITING_ENDED` inside the fence. Outside it instruct the model to present both values and ask (`tests/test_memory_waiting_change_in_recall.py`).

**Display, provenance and quotations**

- Centralize display, matching and embedding in `memory/episode_text.py`. Show question and answer via `display_text`, metadata display and `recall.shown_text` across blocks, tools and probes (`tests/test_memory_episode_text.py::test_every_episode_text_comes_from_one_place`).
- Compare, deduplicate and seed graphs with `match_text` using summary, then question, then answer. Keep question-first ID and deduplication keys exempt (`tests/test_memory_episode_text.py`).
- Embed the first nonblank summary, question or answer within bounds via `episode_text.embed_text`. Retain answers for keyword search and coverage (`tests/test_memory_episode_text.py`).
- Check episodes and joined follow-ups for external stamps. Check summaries and roll-ups via `memory_summary_sources`. Mark all affected entries on read failure (`recall._mark_outside`).
- Apply `outside_source.memory_tag` or `tagged` to blocks, search, lists, each read page, compaction, lessons and past-chat excerpts. Declare renderers in `RENDERERS_DECLARED` (`tests/test_memory_outside_route.py`).
- Prefix stamped memories and facts with distinct tags in their own language. Mark outside quotations via `quote_outside` (`tests/test_memory_outside_source.py`).
- Derive transcript tags from route and shown turns via `transcript_recall._turns_shown`, `outside_source.turn_sources` and `STAMPED_SQL`. Check whole chats when excerpt placement fails.
- Number stored turns like `consolidator.user_turn_index`, counting steers and forgotten or copied-out positions. Skip forgotten episodes while retaining live answer-only entries (`transcript_recall._user_counts`).
- Trust turn number alone only when every live episode matches its numbered question and the question is unique (`transcript_recall._placed`).
- Otherwise tag every matching question, falling back to matching answers. Compare authored text without fences or spaces via `_head` (`transcript_recall._placed`).
- Warn and tag the chat if numbering fails or a stamped episode cannot be placed (`tests/test_memory_outside_route.py`).
- Route all display cuts through `episode_text._cut` or `clip`. Use `outside_source.quotation_spans` to reopen and close quotations at cut edges. Keep labels whole (`tests/test_memory_quotation_cut.py`).
- Include labels and closing marks within limits. Narrow windows and drop lead-ins, then reselect the best fitting span or clip from start (`episode_text._fitted`).
- Draw clipped endings inward via `_within`. Keep opening and focused passage together only when both fit. Declare all cutter callers and centralize ellipses (`tests/test_memory_quotation_cut.py`).
- Use `outside_source.quoted_excerpt` for transcript snippets and forget examples. Preserve complete fence lines and localize labels from the whole text's own words (`tests/test_memory_excerpt_quotation.py`).
- Bind forget receipts to call fingerprints only. Keep example text outside approval identity (`tests/test_memory_excerpt_quotation.py`).
- Blank fence wording without shifting offsets via `prompt_fence.without_fence_wording` before transcript matching. Ignore preamble-only hits. Return empty when no excerpt remains (`tests/test_memory_excerpt_quotation.py`).

**Shared-space attribution**

- Label both sides through `episode_text.labelled`. Label one-sided chat messages by role via `episode_text.speakers`. Keep standalone swarm results, lessons, model notes, V1 and unknown sources bare.
- Declare every writer source in `CHAT_SOURCES` or `BARE_SOURCES`. Reserve separate labels for deep messages, recording forms, summary input and V1 parsing (`tests/test_memory_one_sided_turn_author.py`).
- Resolve shared authors at creation via `speakers.Room.line_author` and `recall._who`. Render missing authors as “Unknown member” or “عضو غير معروف” in the text's language.
- Carry attribution through ranked cuts, joined turns, weekly inputs, lists, previews and `episode_read` with asker. Never relabel afterwards. Keep reranking neutral via `who=None` (`tests/test_memory_one_sided_turn_author.py`).
- Add shared author names via `recall._episode_ranking_text` across local, Postgres and mirror paths. Share `_entry_names` with facts. Preserve personal-space behavior (`tests/test_memory_member_authorship_rank.py`).
- Detect members by every known name through `named_in` but rank using the canonical name. Keep candidate selection and background on the complete question (`tests/test_memory_member_authorship_rank.py`).
- Compare named authors' turns against full and name-stripped questions via `speakers.Room.without_names`. Use the higher paired similarity when both exist (`recall._member_meaning`).
- For questions asking what members said, give other turns the lower paired similarity. Otherwise retain full-question scores for others (`recall._member_meaning`).
- Require named subjects of say, tell or inform, including قال, حكى, أخبر and joined Gulf forms. Exclude ambiguous writing, asking and sharing verbs (`question_shape.asks_what_someone_said`).
- Respect clause boundaries. Exclude addressees, possessives, assistant directives, competing grammatical subjects and first-, second- or plural-person speech (`tests/test_memory_member_authorship_rank.py`).
- For ambiguous تقول، تحكي and أخبرت require recorded female gender and a preceding name or question word. Never infer gender from spelling (`question_shape.py`).
- Require a question word before يقولي, يقولك, أخبر or يخبر for following subject names. For أخبرت or تخبر also require a following recipient (`question_shape.py`).
- Generate positive and negative language pairs across name positions, question words, verb forms, person, pronouns, addressees and recorded genders (`tests/test_paired_languages.py::saying_pairs`).
- Before rebaselining score previous speaker cases at their locked version via `benchmark.speakers_as_of`. Protect individual earlier scores (`tests/test_memory_speakers_lock.py`, `tests/test_memory_member_authorship_rank.py`).
