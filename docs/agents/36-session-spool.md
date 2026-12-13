<!-- AGENTS.md, piece 36-session-spool. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 36. Durable chat saves

- Save only through `SessionManager._write_durably`. On any primary failure spool the whole session beside sessions in SQLite `chat_sessions_spool.db`, including on Postgres (`kazma_ui/session_spool.py`).
- Treat spooled saves as durable. Raise and alert only when both stores fail (`tests/test_session_spool.py`).
- Overlay spool entries through `_session_from_row`. Include spool-only sessions in `_load_one_from_db`, `list_all` and `get_by_thread_id` (`tests/test_session_spool.py`).
- Clear entries on accepted primary save, delete, clear or eviction. Retry outstanding entries at startup via `_drain_spool`. Include spool in migrations (`tests/test_session_spool.py`).
- Restrict `_upsert_db` to `_write_durably` and `_drain_spool`. Write `kazma_chat_sessions` only from `session_manager.py` (`test_chat_saves_go_through_the_spool`).
- Persist streaming progress incrementally. Distinguish unsaved reply tails after crashes from checkpointed answers (`session_manager.py`).

