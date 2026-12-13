<!-- AGENTS.md, piece 06-task-store. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 6. TaskStore WAL Mode (`kazma-core/kazma_core/swarm/task_store.py`)

- Use WAL with `busy_timeout=5000`. Match workers exactly through `json_each()` (`swarm/task_store.py`).
- Migrate every SQLite store at initialization using table metadata. Tolerate only concurrent column creation. Propagate PostgreSQL migration failures too (`kazma_core.db.sqlite_columns.add_missing_columns`).
- Call `pipeline_logger.forget_pipeline_logs` before deleting rows. Never create logs for cleanup. Preserve retryable rows on failure (`TaskStore.delete_task`).

