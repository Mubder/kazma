<!-- AGENTS.md, piece 24g-knowledge-store. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**G. Knowledge storage and interfaces**

- Bundle `paths.knowledge_db` separately. Limit used pages to 1 GiB, refusing fetches with `KnowledgeStorageFull` while retaining reads (`tests/test_knowledge_store.py`).
- Enable foreign keys and shared pragmas on every connection. Use incremental `compact()`, preserving FTS rowids. Lock close operations (`tests/test_knowledge_store.py`).
- Migrate legacy tables through `copy_legacy_knowledge` and `importer._stage_legacy_knowledge` without migration DDL. Copy explicit columns, rebuild FTS and blank non-HTTP seeds (`tests/test_knowledge_migration.py`).
- Retire and insert pages including FTS atomically under `BEGIN IMMEDIATE` through `KnowledgeStore.publish_page`. Refuse deleted libraries and mark failed crawls partial (`tests/test_knowledge_publication.py`).
- Include positions in `make_chunk_id`. Key FTS by rowid, deleting by rowid and chunk ID. Release locks between 500-row library deletion batches (`tests/test_knowledge_store.py`).
- End library deletion with `purge_search_index` merging 1,000 pages per transaction, releasing locks between steps. Allow normal merges for unsearchable replaced text (`tests/test_knowledge_store.py`).
- Verify every FTS5 merge/optimize via `db/fts5_purge.drop_deleted_rows`. Rebuild unless structure proves one segment on the last level, including memory and vector purges (`tests/test_fts5_purge.py`).
- Increment `keyword_purge_due` transactionally per deletion batch. Clear only unchanged counters. Finish pending purges on open, repair and empty deletes (`tests/test_knowledge_store.py`).
- Check complete leaf words excluding live terms via `knowledge_soak._segment_residue`. Treat missing or mismatched vector store IDs as unknown coverage (`chroma_local.vector_store_id`, `tests/test_knowledge_vectors.py`).
- Delete through `knowledge_lifecycle.delete_library`. Return 409 during crawls. Unindex Documents first, then clear vectors, chunks and bundled fetched pages (`tests/test_knowledge_publication.py`).
- Write document rows inside the document's hold with `index_sequence`; record only the publication `held_chunk_ids(publication=)` holds; a gone library answers `library_not_found` (`tests/test_knowledge_one_owner_per_document.py`).
- Replace prior notes at iteration zero. Inject once off-loop through supervisor `_knowledge_inject_for_turn`, never transports. Record exact chunks even with recall suppressed (`tests/test_knowledge_model_boundary.py`).
- Fence page text first, leaving scaffolding, footer and citation guidance outside in `knowledge_search` and `KnowledgeInject.block`. Give federated stores independent budgets (`tests/test_knowledge_model_boundary.py`).
- Enforce HTTP(S) through `validate_web_url` on every write. Render via `safeHref` (`tests/test_kb_api_contract.py`).
- Share `knowledge_index._judge` across tool, command, test search and injection. Combine similarity above ranks 4–15 background with content-word coverage except document-scoped searches.
- Apply evidence floor 0.08 and gap 0.15, falling back to words alone without vectors. Label weak evidence possibly related (`knowledge_index._judge`).
- Embed questions once. Score keyword candidates via `VectorStore.similarities`. Promote sole all-word matches containing unique terms without expanding results (`_sole_exact_match`, `tests/test_knowledge_exact_identifier.py`).
- Benchmark versioned EN/AR/mixed corpora through private production publication, tool and injection paths, hybrid and keyword, separating tuning and held-out questions (`stores/knowledge_benchmark.py`).
- Replay recorded vectors via private `vector_store_global.directory_client`. Forbid lower locked thresholds, permitting rebaseline only on new dataset versions (`scripts/knowledge_bench.py`, `tests/test_knowledge_benchmark.py`).
- Declare `STARTERS` and call `knowledge_ingest._admit_public_seed` before journal or library creation on every surface (`tests/test_knowledge_crawl_admission.py`, `tests/e2e/test_knowledge_outcomes_browser.py`).
- Use `dns_worker.validate_public_url`. Return `security_blocked` for private, loopback or link-local seeds and transient `connect_error` for unresolved hosts (`tests/test_knowledge_crawl_admission.py`).
- Bound `/api/kb/*` bodies to 64 KiB and models explicitly. Localize stable `KB_ERROR_CODES`. Apply `kb_refusal` across surfaces for platform-user installs (`tests/test_kb_api_contract.py`).
- Restrict gateway `/kb add|crawl|refresh|delete` to admins via `changes_global_config`. Report journal results (`tests/test_kb_gateway_commands.py`, `tests/test_knowledge_crawl_journal.py`).
- Reject `{ok: false}` in `window.kazmaSave` and Settings saves. Keep documentation consistent with product behavior (`tests/test_knowledge_docs_claims.py`).
- Test meaning search with fake Chroma in CI and real Chroma with the rag extra (`tests/test_knowledge_meaning_search.py`).
- Measure scale by hardware, size and language. Exercise crawl, refresh, document, delete, model-switch, restore, crash and restart cycles (`scripts/knowledge_soak.py`, `tests/test_knowledge_soak_harness.py`).
- Fail on orphan folders, residual words, false restored coverage and unreadable collections. Count recovered index losses. Reserve tolerance flags for comparisons (`scripts/knowledge_soak.py`).

