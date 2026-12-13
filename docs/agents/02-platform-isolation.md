<!-- AGENTS.md, piece 02-platform-isolation. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 2. Platform Isolation (`kazma-gateway/kazma_gateway/agent_handler/`)

- Keep `chat_id`, `user_id` and `message_id` outside graph state. Restore reply routing via `_build_target_id()` (`SessionStore`).
- Limit `_gateway` to `thread_id`, `display_name`, `platform` and platform-prefixed `delivery_target`. Strip platform IDs from forks including legacy checkpoints (`tests/test_gateway_routing_block.py`).
- Share the initialization lock with close. Publish only after pragmas, tables and migrations succeed. Close unpublished connections on failure or cancellation (`SQLiteSessionStore._ensure_db`).

