<!-- AGENTS.md, piece 73-guide. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 73. The Kazma Guide (`kazma_core/guide/`)

**Catalog**

- Topics are a closed Python table; ids are never reused. Every check, action, page, docs id, alert and catalog key a topic names exists (`tests/test_guide_catalog.py`).
- Every sentence comes from the `guide` catalog slice in English and Arabic with equal `{slots}` and `{label:<key>}`; labels name existing interface keys (`catalog_problems`).
- An Arabic text ships only after the owner's review, recorded in `ARABIC_REVIEW` (`test_the_arabic_awaiting_the_owners_review_is_listed`).
- Examples are questions only, at least two per style per topic, never equal to a development or sealed question after `normalized` (`example_problems`).

**Routing**

- The router returns a topic, two or three choices, or the menu; never an action, code or sentence. Evidence over the background and margin decide (`guide/router.py`).
- Each model has its own thresholds, chosen by `guide_bench.py sweep --record` on the tuning half; `THRESHOLDS` equals the record (`tests/test_guide_router.py`).
- Changing examples, thresholds or the rule needs new recorded vectors and a new sweep; CI replays them, never loading a model (`tests/test_guide_router.py`).

**Understanding**

- Use Kazma's one embedder only when local, Light or Standard at its pin, released, memory on, breaker closed and on disk; else the menu with its reason (`model_state`).
- Never call `download_local_model`, never send Help to a hosted embedder, never store, recall or log the question (`tests/test_guide_understanding.py`).
- Screen a question with `has_token` before anything reads it; a token-shaped one gets the guard line, unembedded and unlogged (`tests/test_guide_no_secrets.py`).

**Checks**

- A check adapts an existing read-only function inside `read_only_diagnostic`; its code comes from typed fields, never from free text; unknown is inconclusive (`tests/test_guide_checks.py`).
- Members get topic answers only; install check results and install actions are the admin's; space-scoped checks need a bound space (`run_checks`, `Topic.audience`).
- A chat-app Test row that fails names its `reason` from `connector_test.REASONS`; the Guide reads codes, never the English detail (`tests/test_connector_reasons.py`).

**Release**

- Suggestions are on only through `release.suggestions_on`: a passing decided sealed look for that model and the shipped routing digest (`tests/test_guide_release_gate.py`).
- Only `guide_bench.py sealed --look` scores sealed questions; CI checks their shape; a decided look spends the set; the second set is never called held out (`tests/test_guide_sealed.py`).
