<!-- AGENTS.md, piece 73-guide. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 73. The Kazma Guide (`kazma_core/guide/`)

**Catalog**

- Topics are a closed Python table; ids are never reused. Every check, action, page, docs id, alert and catalog key a topic names exists (`tests/test_guide_catalog.py`).
- Every sentence comes from the `guide` catalog slice in English and Arabic with equal `{slots}` and `{label:<key>}`; labels name existing interface keys (`catalog_problems`).
- An Arabic text ships only after the owner's review, recorded in `ARABIC_REVIEW` (`test_the_arabic_awaiting_the_owners_review_is_listed`).
- Examples are questions only, at least two per style per topic, never equal to a development or sealed question after `normalized` (`example_problems`).

**Routing**

- The router returns a topic, two or three choices, or the menu; never an action, code or sentence. Evidence over the background and margin decide (`guide/router.py`).
- Each model's `THRESHOLDS` equal its tuning-half `guide_bench.py sweep --record`; new examples, thresholds or rule need new recorded vectors, which CI replays without a model (`tests/test_guide_router.py`).
- A reply is of the router decision's kind, so the bench scores what is shown (`test_every_development_question_is_shown_as_it_is_scored`).

**Understanding**

- Encode only with a local instance, Light or Standard at its pin, loaded or on disk, released, memory on, breaker closed; else the menu (`_instance_problem`).
- Load and encode only through `understanding._admitted`: a free slot, then `load_from_disk` (local files, model lock) and encode, the slot freed on every return (`test_every_load_and_encode_goes_through_the_admitted_loader`).
- Never call `download_local_model` or a hosted embedder; never store, recall or log the question; stores keep `guide_command.kept_text` (`tests/test_guide_understanding.py`, `tests/test_read_only_start.py`).
- Screen a question with `has_token` before anything reads it; a token-shaped one gets the guard line, unembedded and unlogged, and leaves the panel's box (`tests/test_guide_no_secrets.py`, `tests/js/test_guide_panel.js`).
- Any ordinary failure Help reads stops at `guide.boundary.contained`, logged by type; `BaseException` passes (`tests/test_guide_understanding.py`, `tests/test_guide_checks.py`).

**Chat apps**

- Read `/help` as the command parser reads commands and answer it before any turn state; adapters log message text only through `receive_log.logged_text` (`tests/test_gateway_guide_help.py`).
- A Help answer goes to the chat its `/help` came from (`guide_command.help_place`); "direct" is decided from that place, never a stored one (`tests/test_gateway_guide_help.py`).
- Every adapter receive path, declared in `RECEIVE_PATHS`, asks `guide_command.help_as_typed` before media work; a typed Help request goes on as typed, nothing fetched or transcribed (`tests/test_gateway_receive_paths.py`).

**Checks**

- A check adapts an existing read-only function inside `read_only_diagnostic`; it starts, connects and creates nothing; codes come from typed fields; unknown or malformed is inconclusive (`tests/test_guide_checks.py`).
- An OK needs positive evidence; a check reads the setup record once, only True, False or None count, and a contradiction is inconclusive (`tests/test_guide_checks.py`).
- Checks open databases read-only (`mode=ro` URIs); the only file effect allowed is SQLite's `-shm` and an empty `-wal` beside an existing store (`test_the_installs_files_are_left_as_they_were`).
- Only the admin runs checks, on the web or in a direct chat; anyone else reads answers; space-scoped checks need a bound space (`run_checks`).
- A chat-app Test row that fails names its `reason` from `connector_test.REASONS`; the Guide reads codes, never the English detail (`tests/test_connector_reasons.py`).
- Check again and Test share one request generation; a late result of either is dropped (`tests/js/test_guide_panel.js`).

**Release**

- Suggestions are on only through `release.suggestions_on`: that model's passing decided sealed look, each style at least a sealed set's counts, and the shipped routing digest (`tests/test_guide_release_gate.py`).
- A look's counts must be possible: right plus wrong at most in scope, abstained at most off topic (`tests/test_guide_release_gate.py`).
- Only `guide_bench.py sealed --look` scores sealed questions; CI checks their shape; a decided look spends the set; the second set is never called held out (`tests/test_guide_sealed.py`).
