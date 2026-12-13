<!-- AGENTS.md, piece 15h-facts. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**H. Facts, attribution and changes**

**Time and context**

- Use `mutate_belief(now=...)` for statement time and validity. Keep `ingested_at` and `invalidated_at` for write time (`tests/test_memory_event_time.py`).
- Insert older single-valued statements between neighbours only when distinct and trusted to shorten their predecessor. Mirror history without graph publication (`belief_mutation._record_earlier_statement`).
- Carry turn-close `at` through `post_turn_memory`, episodes, heuristics, `micro_consolidation` and reconciliation (`tests/test_memory_event_time.py::test_every_late_writer_passes_the_turn_time`).
- Build `worker_bootstrap._turn_context` off-loop from operator-local day and previous remembered same-tenant chat turn. Apply `DEEP_PASS_PREVIOUS_QUESTION` and `DEEP_PASS_PREVIOUS_ANSWER` (`tests/test_memory_extractor_context.py`).
- Learn only from this turn in `belief_extractor.turn_message`. Resolve `since` against turn day. Accept real year, month or date, 1900–2199, any digits (`_since_value`).
- Reject future starts via `_started_on`. Store `started` as metadata without changing validity. Fill missing starts only, keeping provenance (`tests/test_memory_extractor_context.py`).
- Display known starts as “since”, otherwise statement month. Use `fact_days` for every date reader (`tests/test_memory_event_lines_review.py`).

**Held facts and names**

- Share one numbered `held_facts.held_facts` list between prompt and writer. Prioritize speaker as user. Exclude other members' entries, other tenants and forgotten facts.
- Accept `replaces` references only for current same-subject facts after filing. Inherit name and kind before checking trust (`_take_replaces`) (`tests/test_memory_held_facts.py`).
- Close replaced list entries only through `provenance.may_overrule`. Count `replace_refused`. Avoid mirror and graph calls on private databases (`_close_replaced_entry`).
- Allocate `DEEP_PASS_HELD_FACTS` via `_SHARES` with ordered leftovers. Use model-visible words, round-robin named subjects capped by `_A_SUBJECT`, frequency then position, previous turn last.
- Include speaker values mentioned verbatim, newest single-valued facts excluding resets, semantic neighbours, two alternate-script facts and newest entries (`tests/test_memory_held_facts_shown.py`).
- Use existing current-model turn and fact vectors only, bounded by `_NEAR_READ` (`worker_bootstrap._stored_vector`). Compare content terms as sets (`tests/test_word_lists_compared.py`).
- Match Arabic whole words, prefixes and joined compound names. Strip articles and possessives only for nonpeople or `_roles`, preserving final ت and ة. `held_facts.py`
- Omit system-only `ego_anchor.ANCHOR_PREDICATE` links. Reserve `_NEWEST_KEPT` and cap values and total by `DEEP_PASS_HELD_VALUE` and `DEEP_PASS_HELD_CHARS` characters (`tests/test_memory_held_facts_shown.py`).
- Use only unambiguous listed Arabic/Latin person pairs in `name_alphabets.py`. Match every word. Require name capitalization for English words (`tests/test_memory_name_alphabets.py`).
- Resolve cross-script replacements and endings only when explicitly referenced, unambiguous among held subjects and outside member names (`belief_extractor._who_is_meant`).
- Use `held_facts._Said` only for selection. Expand cross-script forgets by subject and entity only, excluding free text (`mention_match`) (`tests/test_memory_name_alphabets.py`).
- Call `fact_names.name_to_file` once per extracted fact before forget, denial and pending checks in `_apply_beliefs_to_v2`, outside mutation (`tests/test_memory_one_name_for_a_person.py`).
- Unify speaker and member occupation and age aliases through `ONE_VALUE_NAMES`. Refile existing facts with open changes via `belief_mutation.file_under`. Filter by `_KIND_WORDS`.
- Keep lists, side roles, lower ages, ambiguous job names and others' jobs separate absent explicit replacement. Never merge by meaning (`tests/test_memory_one_name_for_a_person.py`).
- Compare forgotten, denied and ended claims through `fact_names.same_statement`. Use `_SAID_ALIKE` role aliases only for comparison. Declare single-name readers (`tests/test_memory_one_name_for_a_person.py`).
- Apply `fact_names.users_names` before mutation or direct insertion across passes, tools, links, confirmations and backfill. Declare exceptions including benchmark seeds (`tests/test_user_fact_names_every_writer.py`).
- Normalize separators, case and user aliases before mapping home, employer, role and names. Keep plurals as lists. Respect `belief_mutation._established_kind` over model labels.

**Extraction and attribution**

- Fence previous turn, held facts and current turn together as `memory_turn` via `prompt_fence.format_untrusted_block`. Keep date, vocabulary and instructions outside (`tests/test_memory_deep_pass_fenced.py`).
- Reject plain and disguised overrides, injections and fence markers with `_sanitize_belief`. Treat assistant claims as model readings (`tests/test_memory_deep_pass_fenced.py`).
- Restore contiguous folded value matches up to `_SPELLING_WORDS` via `belief_extractor._users_spelling`. Keep subject slugs and trust unchanged (`tests/test_memory_users_spelling.py`).
- Pass `user_text` to extracted-fact writers. File deep readings as `llm_inferred`. Only user statements overrule stated facts, even within-turn (`provenance.may_overrule`) (`tests/test_memory_provenance.py`).
- Compare case, underscores, spacing, Arabic forms and marks folded. User repetition upgrades matching model readings to user trust (`belief_mutation._same_value`) (`tests/test_memory_own_statements.py`).
- Leave only `provenance.USER_SOURCES` untagged. Prefix other readings or unknown sources in the value's language before single-line values (`recall._one_line`) (`tests/test_memory_recall_reading_tag.py`).
- Hydrate Postgres recall methods from local rows via `recall._add_local_methods` without changing rank (`tests/test_memory_recall_reading_tag.py`).

**Events**

- Extract up to eight facts per turn. Keep events separately with past verbs, original names, places, amounts and supported days only (`tests/test_memory_event_lines.py`).
- Use `_read_days` for event list entries under their own predicates, excluding user aliases, first readings and questions. Treat single-value `on` as a start.
- Store `started` and `happened` metadata. Fill missing dates on repeated entries via `_add_named_start`. Show held dates and display events as “on” (`tests/test_memory_event_lines.py`).
- Compare repeated event words folded and include day in nightly merges. Distinct days mean distinct occasions (`belief_mutation._entry_told_again`).
- Accept same-day corrections with `replaces`. Different days require `fact_days.same_thing` and `fact_days.could_have_happened_by` (`tests/test_memory_event_lines_review.py`).
- With one day missing, require nonevent switch, matching thing or explicit denial (`_same_event`). Preserve more precise replaced dates via `_keep_the_day`.
- Track inherited dates through `day_source` and `day_before`. Undo forgotten contributors during direct and ledger passes (`forget._forget_given_days`). Tag inferred dates via `fact_days.days_method`.
- Limit event validity to its day in `recall._held_in`, `memory_list` and `/memory/you`. Show months and years as “in”. Distinguish future and elapsed plans.
- Use `event_text.is_event_name` to distinguish dated events from states. Treat called/named list entries as events unless naming the user (`tests/test_memory_event_lines_second_review.py`).
- Require explicit future wording for plans via `time_words.says_to_come`. File realized plans as occurrences under their own name (`_came_to_pass`).
- Exclude user events only when words appear exclusively in clear pastes or others' speech (`event_text.stands_elsewhere`). Keep doubtful cases as readings (`tests/test_memory_event_lines_third_review.py`).
- Use `memory/pasted_text.py` for fences, blockquotes, forwards, mails, chats, attributed quotations and instruction payloads. Compare both sides with Arabic affixes (`tests/test_memory_event_lines_recheck.py`).
- Require timestamps, numbers, handles or conversation evidence for speaker labels. Names or roles alone are insufficient. Require address or subject for mail. `pasted_text.py`
- Keep subsequent user text, personal captions and pointed-at content. Measure new signals on English, Gulf and MSA `tests/fixtures/memory_events/own_words_openings.json` (`tests/test_paired_languages.py`).
- Drop days stated only in pasted text (`event_text.days_elsewhere`, `time_words.says_day`). Preserve `day_sure` relative dates absent denial (`tests/test_memory_event_lines_second_review.py`).
- Accept explicit `event_text.corrects` with replacement. Require named old values for denials. Protect additions and repetitions except explicit or opening corrections (`puts_right`).
- Exclude “nothing wrong” via `_NOTHING_WRONG`. Read خطأ as correction only in sentence-opening answers (`tests/test_memory_w4_left_list.py`).
- Use `event_text.no_then` only beside replacement references. Require whole-message value and fillers. Exclude additions, negations, bare ambiguous forms and addressees. Scan punctuation linearly.
- Keep Arabic medium labels personal unless attributed elsewhere. Include messages from the speaker or to their relatives (`own_words._MEDIUM_AR`) (`tests/test_memory_w4_left_list.py`).
- Group occasions by `fact_days.event_key` in every lane including Postgres. Show newest plus count, expanding lists and periods after distinct matches (`recall._one_per_event`).
- Prioritize siblings matching question words then newest. Count omissions and fetch metadata in Postgres (`recall._in_order`, `fetch_beliefs`) (`tests/test_memory_event_lines_second_review.py`).
- Reopen replaced entries after forgetting retellings unless a later replacement survives (`forget._reopen_replaced`). Check archives during ledger replay.
- Restore original kind without vector or missing predecessor references. Remove archived copies only after successful insertion (`_from_archive`) (`tests/test_memory_event_lines_second_review.py`).
- Check newest `_FOLDED_ENTRIES` folded and all entries literally on write (`tests/test_memory_event_lines_second_review.py`).

**Statement readers**

- Extract one fact per kind, English first, including mixed Arabic. Reject imperatives, outside subjects, fields as employers and unterminated places (`memory/arabic_facts.py`) (`tests/test_memory_arabic_facts.py`).
- Use `clause_subject.asserted` for both quick passes and deep questions. Reject questions, preceding sentence negation and clause tense or modality (`tests/test_memory_asserted_statements.py`).
- Reset tense at punctuation and both filters at `_NOW_AGAIN` contrasts. Preserve month “May” and صرت. Allow denial and past in `ends_in_own_words`.
- After اسمي exclude negation and `arabic_facts._DESCRIBES_A_NAME` only, preserving participle-shaped names (`tests/test_memory_asserted_statements.py`).
- End place and employer matches through `TIME_AFTER_EN` and `present_ar_words()`. Prefer residence over moves. File employers as `works_at` (`tests/test_memory_time_ends_a_place.py`).
- Treat ambiguous moves as readings, asking before replacing stated homes. Update directly only with explicit home, settlement, place or residence wording (`tests/test_memory_moved_to_asks.py`).
- Read attached Arabic prepositions via `arabic_facts._written_on` and `query_terms.without_prefix`. Protect closed words and ambiguous double ل (`tests/test_memory_closed_word_prefixes.py`).
- Track speaker, others or nobody per word in `clause_subject.py`. Reset at sentence boundaries except named introductions (`tests/test_memory_clause_subject.py`).
- Exclude descriptions, possessions, definite nouns, جاري and standalone object “her” from other-subject triggers (`tests/test_memory_clause_subject.py`).
- Declare each Arabic trigger `_MARKED` or `_UNMARKED`. Require speaker context or time phrase without intervening others for ambiguous triggers (`tests/test_memory_clause_subject.py`).

**Own words**

- Route quick extraction, remember detection and `provenance.agent_write_source` through `own_words`. Never infer preferences from needs (`tests/test_memory_own_words.py`).
- Read up to 2,000 characters ending at a paragraph boundary (`_bounded`). Scan bilingual heads linearly within 80 characters of message, line or sentence starts.
- Exclude fences, attachments, forwards, quoted first-person sentences, reports, pasted chats, mail, examples, roleplay, hypotheticals, questions and instruction payloads (`tests/test_memory_own_words.py`).
- Keep corrections after reports, separate asides, text after targeted URLs, own bios, inch marks and decades. Require named text for ambiguous editing verbs. `own_words.py`
- Exclude multiline quotations and attributed reports with or without colons, including trailing attribution. Preserve speaker-authored speech and questions directed at Kazma. `own_words.py`
- Require named or pointed-at text for questions about subsequent material. Treat second-person thinking verbs addressed to Kazma as questions (`tests/test_memory_event_lines_second_review.py`).
- Strip exported chats and continuations, speaker lines and standalone labels through the next blank line. Preserve own labels, greetings, headings and fields (`_without_speaker_lines`).
- Recognize handles, phones, roles, numbered speakers and timestamps. Extend copy headers, quoted-mail introductions and line-ending reporting heads through message end (`_without_pasted_chats`).
- Strip received-text paragraphs via `_received_at`. Require paired Arabic mail headers. Derive reporting forms from `memory/arabic_verbs.py` and reuse `arabic_facts.first_person_words`.
- Pair English tables with Arabic or justify `EN_ONLY`. Cover reported, conditional, illustrative and attributed claims in both languages (`tests/test_memory_own_words.py`).
- Reject negated remember requests. Treat “don't forget to” as instruction. Allow personal quotes and blockquotes inside explicit remember requests (`remember_request.asks_to_remember`).
- Reserve `user_explicit` for wholly plain personal requests (`own_words.is_plain`). Cap others at `user_stated` and mark named pastes `agent_asserted` (`tests/test_memory_own_words.py`).
- Read last paragraph or final 400 characters from sentence start via `own_words.last_words`. Exclude open fences, forwards, quoted mail and leading instructions.
- Fit head and eligible ending into 1,500 characters via `belief_extractor.deep_pass_question`. Use endings only for readings or questions (`tests/test_memory_own_statements.py`).
- Fence Telegram and WhatsApp forwards including voice transcripts via `kazma_gateway/forwarded.py` and `WaInbound.forwarded` (`tests/test_forwarded_messages.py`).
- Send `text_attachment` separately. Fence files server-side on every surface. Store cleaned filenames only (`agent/attached_text.py`, `file_label`) (`tests/e2e/test_attached_text_browser.py`).
- Exclude attachment stub lines and web stub tails from attribution. Declare all stub writers and fencing. Prohibit page-built stubs (`tests/test_attached_text_fenced.py`).

- Cache up to 4,096 local embeddings for inputs of at most 256 characters (`memory/embedder.py`).

**Visible changes and endings**

- Record cross-turn user replacements atomically via `changes.record_update`. Audit locked `changes.undo` and reject forgotten or subsequently replaced facts (`tests/test_memory_changes.py`).
- Reopen every `also_closed` entry on undo except values held again (`changes._held_again`) (`tests/test_memory_changes.py`).
- Require asserted speaker wording via `clause_subject.names_no_one_else`. Ask only over refused changes to earlier user statements (`changes.record_pending`). Record initial readings without questions (`changes.record_first_reading`).
- Confirm at `user_explicit` atomically via `mutate_belief(confirms_change=)`. Refuse stale readings. Dismiss only current inferred facts with audit (`changes.confirm`, `dismiss_reading`).
- Block re-inference of 500 newest tenant denials via `changes.user_said_not_me`. Permit personal restatement. Answer pending changes on user statements (`changes.answer_pending`).
- Keep one open change per value. Supersede on update, expire after 30 days and retain 200 newest decisions per tenant (`memory/changes.py`).
- Pass `mutate_belief(replaces_users_fact=False)` from memory tools. Ask before replacing stated facts, preserving ordinary additions (`tool_builtins/memory._put_to_the_user`).
- Export changes and erase them with relevant facts, turns, chats or mentions (`tests/test_memory_store_registry.py`).
- Scope `/api/memory/v2/changes` and confirm, dismiss and undo to caller tenant. Return refusal codes with 404/409. Permit operator tokens (`tests/test_memory_changes.py`).
- Show bilingual actions and isolated untranslated values in `loadV2Changes`. Include confirmation, dismissal, Not me and undo (`tests/e2e/test_memory_changes_browser.py`).
- Restrict `slash_commands.MEMORY_CHANGE_WORDS` to gateway admins. Require unique ID prefixes and valid actions via `changes.decide_change`. No model tool decides changes.
- Read `changes.read_changes_note` off-loop at iteration zero for source chat only. Fence values separately from instructions. Call `changes.mark_noted` only after answer.
- Report all updates, no readings and at most one question per turn. Avoid repeat questions within a day (`changes._to_tell`).
- Accept only JSON true endings from deep extraction. Match current reference or same subject, name and value. Never insert endings (`belief_extractor._apply_ending`).
- Close inferred facts under lock at statement time with mirror and graph outboxes (`belief_mutation.end_belief`). Block lower-trust endings (`tests/test_memory_retractions.py`).
- Ask `changes.record_pending_end` only for personal denials through `clause_subject.ends_in_own_words`. Exclude quotes, questions and others' statements (`tests/test_memory_retractions.py`).
- Confirm valueless endings at user trust with undo. Show endings in turn notes, chat commands and bilingual cards (`changes.is_ending`) (`tests/e2e/test_memory_changes_browser.py`).

