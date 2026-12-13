<!-- AGENTS.md, piece 15h2-history-and-outside-text. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**H2. History and outside text**

- Import bounded ChatGPT or Claude ZIP or conversations.json via `memory/history_import.py`. Apply `MAX_JSON_BYTES`. Read visible current-branch ChatGPT text or Claude `chat_messages` only.
- Use `dual_write.write_episode` with original time, `history_import` source and `import-<source>-<id>` chat. Check ledger and duplicates before embedding once. Skip working buffers and facts (`tests/test_history_import.py`).
- Expose `kazma import` and admin-only single-operator `kazma_ui/history_import_api.py`. Serialize imports and delete finished uploads (`tests/e2e/test_history_import_browser.py`).

**Source stamps**

- Stamp episodes by route from the last nonsteer user message onward (`outside_source.turn_sources`). Include fences, images, fetches, recall and Knowledge via `OutsideText.noted`.
- Append steering words to original questions. Carry `STAMP_KEY` through live, deferred, reconciled and `memory_store` paths (`consolidator.extract_turn_texts`).
- Reconstruct stamps from stored fences, file stubs, web tool rows and quoted memory excerpts (`outside_source._saved_tool_rows`, `_saved_memory_lines`). Missing chat-app tools supply no evidence.
- Use preceding turn stamps only for deep filing. Route every fact through `_outside_method`. Declare writers in `FACT_WRITERS` (`tests/test_memory_outside_source.py`).
- Require `users_words_hold` on stamped or fenced turns for user or member facts. Count rejected facts. Mark unsupported others `outside_text` at trust 0.5.
- Compare whole words ignoring spaces and marks or require 60% of content words. Strip Arabic prefixes only on user side via `query_terms.without_prefix`.
- Require four remaining letters except unambiguous `query_terms.SHORT_PLACES`. Stop stripping at any `speakers.Room.all_names` form in filing, tools and relabeling (`tests/test_memory_prefix_rule.py`).
- Keep the short-place exception to parity. Ambiguous three-letter words remain protected even at lower recall (`tests/test_paired_languages.py::test_a_prefix_before_a_short_place_is_a_deliberate_exception_to_parity`).
- For single Arabic words require `documents.arabic.fold_keeping_word_ends` and exclude `outside_source._NEVER_HOLD_WORDS`. Preserve ة/ه distinctions. `tests/test_memory_word_ends.py` `tests/test_paired_languages.py::test_a_final_taa_written_as_haa_is_a_deliberate_exception_to_parity`
- Label tool writes via `agent_write_source` and `outside_text_fetch.current_outside`. Refuse outside links about the user in `memory_link_entities`.
- On unstamped turns reject nonevent, nonending user/member values supported only by assistant replies across current and preceding turns (`belief_extractor._said_by_the_user`).
- Pass both turns including replies from worker and benchmark. Keep unsupported paraphrases at inference trust (`tests/test_model_pass_files_the_users_own_words.py`).
- For complete `outside_source.PROVENANCE_CARRIED` record fences inspect `_outside_parts`. Clean memory stays clean. Mark returned pages, files and forwards as memory.
- Carry `note_stamp` and `note_tag` into subsequent history without restamping later turns. Declare `NOTE_WRITERS` (`tests/test_outside_notes.py`).
- Reserve live `scripts/memory_relabel_provenance.py --outside` for owner. Stamp proven file copies and apply `relabel_turn_facts` consistently (§15 I).
