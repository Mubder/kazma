<!-- AGENTS.md, piece 24f-knowledge-vectors. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**F. Knowledge Library meaning search**

- Use `knowledge_index_for` as sole constructor, sharing one index per store with Documents. Reopen lost collections by name and retry once (`tests/test_knowledge_vectors.py`).
- Share one telemetry-free Chroma client per directory via `_shared_client`. Report startup causes and retry after five minutes.
- Normalize supplied vectors for writes and searches. Use cosine collections and report true cosine for squared L2 via `_similarity`.
- Embed only the first `_EMBED_MAX_CHARS` (1,500) without Chroma embedding functions. Index whole chunks for keywords (`tests/test_knowledge_meaning_search.py`).
- Embed on ingest. Run `KnowledgeIndex.backfill_vectors` last every 15 minutes for five minutes maximum, removing retired vectors and filling gaps globally shortest-first.
- Open even uncached collections before `delete_library` drops them. Resolve `KAZMA_VECTOR_PATH` or store beside Knowledge. Back up chunks and rebuild vectors (`universal._rebuilt_dirs`).
- Show per-library coverage or keyword-only status through `/api/kb/libraries`. Count chunks on every library SELECT with `_CHUNK_COUNT_SQL`.
- Tag writes through `_chunk_vector_metadata` with actual `embedder_identity` including class, model, size and endpoint digest. Inspect tags in Python via `VectorStore.models`.
- Search only active identities in `_raw_layers`. Re-embed untagged and outdated vectors. Log dimension mismatches once, awaiting repair. Rebuild incompatible dimensions before writing (`VectorStore._fit`).
- Route `scripts/reembed.py` through `reembed.rebuild_embeddings`. Never remove Knowledge vector directories (`tests/test_reembed_keeps_knowledge_vectors.py`).
- Read `knowledge_vector_status` without loading models or collections via `KnowledgeIndex.health`. Expose unknown, ok, rebuilding, unavailable or failed.
- Isolate library failures in `run_repair_sweep`, recording each before raising after the pass. Warn on first unavailability and recovery.
- Alert `knowledge.meaning_search` after three bad passes with six-hour cooldown. Expose metrics, noncritical single-install readiness and digest warnings (`run_repair_sweep`).
- Check keyword coverage every pass. Warn on rebuilds and storage errors, setting `keyword_index_ok` false on errors. Log syntax failures at DEBUG (`stores/knowledge_index.py`).
- Bump `KB_FOLD_VERSION` with `fold_for_search` changes. Persist in `knowledge_meta` and rebuild mismatches on open (`tests/test_knowledge_vectors.py`).

**Local Chroma**

- List folders before reading segments. Remove only unowned UUID folders when catalog reads succeed (`remove_orphan_segment_folders`).
- Clean orphans before first collection, after every `VectorStore._drop_collection` and after repair. Centralize drops (`tests/test_knowledge_vector_lifecycle.py`).
- Embed before taking shared `_Gate` for Chroma calls. Close exclusively to unlock folders, clean and advance generation. Reopen lazily and clean at exit (`memory/chroma_local.py`).
- Initialize `hnsw_cache_size` before `system.start()` via `chroma_local.start_system`. Size 64 shards each for `library_ceiling()` plus `SPARE_COLLECTIONS` (`tests/test_knowledge_vector_text_and_pool.py`).
- Lower the 500-library ceiling for four handles per index. Raise Windows streams to 8,192 or POSIX soft NOFILE toward 10,240 within hard limits (`library_ceiling`).
- Count archives within `KnowledgeStore.create_library` using `BEGIN IMMEDIATE`. Call `ensure_capacity` before crawling or fetching. Return localized 409 `kb_library_limit` on `KnowledgeLibraryLimit`.
- Recover missing indexes via sentinel deletion, replay and retry in `VectorStore._hnsw_read`. Warn and increment `kazma_kb_vector_index_reloads_total`.
- Call `chroma_local.serial_index_inserts` before constructing every client. Default `RAYON_NUM_THREADS=1`, honoring overrides with one warning. Rerun `scripts/chroma_replay_race.py` after upgrades (`tests/test_chroma_serial_inserts.py`).
- Store no documents. Restrict `KEPT_METADATA` to model, library_id, document_id, tenant_id and source. Check metadata and write log per collection/process via `holds_text`.
- Repair text-bearing and outdated graphs through `VectorStore.rebuild_collection`. Copy vectors and permitted keys, compare counts before dropping original and rename replacement (`tests/test_knowledge_vector_text_and_pool.py`).
- Mark possible text deletions via `_note_deleting`. After repair, `compact_vectors` takes exclusive access, purges FTS via `fts5_purge.purge_deleted_rows` and vacuums the catalog.
- Clear `kazma_compaction_due` only after success. Warn and expose `kazma_kb_vector_compaction_pending` on failure (`compact_catalog`).
- Omit model filters only under `VectorStore.only_model(identity)`. Invalidate on different writes and recheck mixed collections after 60 seconds (`KnowledgeIndex._model_filter`).
- Set `_HNSW` to 48 neighbors, construction 400 and minimum search 256. Round one candidate per twelve vectors upward via `vector_store_global.search_breadth`.
- Read `chroma_local.collection_size` without loading indexes. Set breadth before reads and on rebuild. Retain until 20% below step (`tests/test_knowledge_search_breadth.py`).
- Apply changed breadth during repair and reload indexes between calls via `fit_search_breadth` and `reload_vector_indexes` (`tests/test_knowledge_search_breadth.py`).

