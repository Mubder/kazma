<!-- AGENTS.md, piece 15l-graph-and-page. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**L. Entities, graph and Memory page**

**Graph integrity**

- Grow connected groups from hub by belief count then by component weight. Fetch hub links beyond 800 facts and count isolation before trimming (`graph_view.keep_connected`).
- Keep one literal node per fact via `value:<belief id>` and `isValue` (`tests/test_memory_graph_clean.py`).
- Preserve redirect shells and target alias hashes through `entity_resolution._auto_merge`. Create quarantine entities before ledger entries. File facts under resolved IDs (`tests/test_memory_graph_clean.py`).
- Retire automatic shells, ledger and target aliases only after last mention disappears. Preserve operator merges and occupied shells. Check on forget and count repair (`tests/test_forgotten_turn_takes_its_merges.py`).
- Check every spelling through `entity_retire._unsaid` and `mention_match.look_text`. Scan tenant texts once, folding each once (`tests/test_forgotten_name_said_in_any_spelling.py`).
- Scale merge threshold 0.12 through `embedder.scaled_unit_l2`. Store `entities.embedding` at creation, exact match or repair via `repair_entity_name_vectors` (`tests/test_memory_entity_name_vectors.py`).
- Embed only names being resolved. Query `VectorEngine.nearest_entities` for stored vectors (`tests/test_memory_entity_name_vectors.py`).
- Generate all IDs through `entity_resolution.slug` using NFKC, casefolded letters, marks and digits across scripts, underscore separators and 80-character cap (`tests/test_memory_entity_ids.py`).
- Preserve ASCII IDs. Derive symbol IDs from content, reject empty labels and apply `documents.arabic.fold_for_search` only to alias hashes (`tests/test_memory_entity_ids.py`).
- Key entities by tenant and ID for redirects, protection, counts, retirement, service names and hygiene (`tests/test_memory_entity_ids.py`).
- Size then apply `scripts/memory_entity_repair.py` on copies. Quarantine collapsed facts and requeue source turns without guessing. Reserve live repair for owner.
- Suppress work-item entities through `ego_anchor.subject_should_mint_entity` including tickets with three or more digits. Keep facts anchored. Mint objects only beside entity subjects.
- Provide deep extraction with subject and predicate vocabularies through `entity_resolution.entity_vocabulary` (`tests/test_memory_graph_clean.py`).
- Resolve fact values, slugs and names via `entity_counts.entity_ids_named` before counts or retirement. Declare ID-only callers. Keep entities referenced under alternate spellings (`tests/test_entity_goes_with_its_fact.py`).
- Retire only plain unprotected nonmajor low-stakes concepts without remaining facts, extra aliases, metadata, grouping, merge records or redirects (`entity_retire.retire_empty_entities`) (`tests/test_memory_deletes.py`).
- Use `entity_protection.py` for core, hub, self and operator protections. Fail closed on unreadable stores. Allow self merges into hub (`tests/test_memory_entity_protection.py`).
- Never hardcode owner identity or personal projects in product logic (`tests/test_no_owner_identity_in_product.py`).
- Use `entity_retire.plain_empty_shells` for both purges and empty counts. Identify redirects separately. Repair 500 stale counts per pass and recompute neighbours after merges (`tests/test_entity_count_repair.py`).
- Expose read-only empty, isolated, work-item and duplicate examples through `v2_health`. Reuse `predicates._predicate_key` ignoring order, filler and plurals (`tests/test_memory_graph_clean.py`).

**Page and operations**

- Order status, map, knowledge and conversations with folded cleanup and health. Source both languages from `i18n/catalog/memory_page.py`. Honor hidden over display (`tests/e2e/test_memory_page_browser.py`).
- Name summaries with `KazmaFormat` from stored keys and project week endpoints or midday `span_months` (`tests/e2e/test_memory_page_browser.py`).
- Report partial hygiene failures, recallable episode counts, archive limit 2,000 and remainder, pending remote deletions, probe summaries and degradation (`tests/test_memory_page_truth.py`).
- Return error codes with parameters for page localization, including profile length and maximum (`tests/e2e/test_about_me_limit_arabic.py`).
- List only `backup.is_memory_backup_name` matches. Reconstruct paths via `backup.memory_backup_path` from ASCII timestamps. Verify immutable schema before restore, returning 400 for `NotAMemoryBackup` (`tests/test_memory_backups_page.py`).
- Fail empty backups. Show filenames only and identify failed optimization database. Confirm merges and cleanup with scope. Name deletion targets (`tests/test_memory_backups_page.py`).
- Fit settled map without idle animation. Use token colors, ranked nonoverlapping RTL-aware labels, current legend, zoom, pinch and Show all. Distinguish load failures (`tests/e2e/test_memory_page_browser.py`).
- Center hub, space majors evenly inside or substitute five strongest neighbours. Place others across four outer lanes near strongest major. Preserve positions (`tests/e2e/test_memory_map_radial.py`).
- Use ranked sizes and forces, distinct hub and accent majors, spokes and faint orbits. Always label top ranks, trying below, above then beside (`tests/e2e/test_memory_map_radial.py`).
- Supply one-sentence fix and local link to `health._comp` for every warning or failure. Expose problems and actions beside issues (`tests/test_problems_say_how_to_fix.py`).
- Mount `MemoryActionRecorder` for all mutating memory routes. Record route, session actor, tenant, path IDs and status without values at INFO and in audit (`tests/test_memory_actions.py`).
- Map failed operations to 404, 409, 422 or 500 with `safe_error`. Count all outcomes in metrics and forgets in digest (`tests/test_memory_actions.py`).
- Enforce `memory/limits.py` before mutation and edits, links or groups. Refuse oversized subjects (200), predicates (120), objects (4,000) and names (120) (`tests/test_memory_input_bounds.py`).
- Limit streamed and declared bodies to 256 KiB via `memory_api._bounded_body`. Require `/memory off confirm` before chat-app forgetting (`tests/test_memory_input_bounds.py`).
- Escape every database-derived HTML attribute via `_attr` (`tests/e2e/test_memory_hostile_type.py`).
- Serialize GraphML with ElementTree excluding invalid XML characters. Signal truncation in both formats and `X-Kazma-Truncated` (`tests/test_memory_graph_export.py`).
- Scope full-text subqueries before limits. Split tokens including underscores, support ID-only matches and prioritize exact IDs or names (`memory_api._fts_match_expr`) (`tests/test_memory_input_bounds.py`).
- Supplement fact, memory and entity indexes via `memory/word_search.py`. Decode aliases from JSON. Match browser folding to `fold_for_search` (`tests/test_search_fold_js.py`).
- Render only latest requested search results and associated forget controls (`tests/js/test_memory_search_last_asked.js`).

