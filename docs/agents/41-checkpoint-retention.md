<!-- AGENTS.md, piece 41-checkpoint-retention. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 41. Checkpoint retention (`kazma_core/checkpoint_retention.py`)

- Keep newest 200 checkpoints per thread/namespace, ten when idle past `checkpoints.retention_days` (30 default). Override via `KAZMA_CHECKPOINT_RETENTION_DAYS`. Zero disables pruning (`tests/test_checkpoint_retention.py`).
- Determine age via uuid6 ID. Skip chats written within ten minutes and run every 15 minutes on maintenance cadence (`kazma_core/checkpoint_retention.py`).
- Delete corresponding writes on both backends. Remove Postgres blobs only when unreferenced and retained checkpoints reference a newer channel version (`tests/test_checkpoint_retention.py`).
- Transact per chat, rolling back and warning by chat on failure. Continue pruning others. Verify retained states and next turn (`tests/test_checkpoint_retention.py`).
- Forbid `DeltaChannel` graph state until retention preserves delta prerequisites (`tests/test_checkpoint_retention.py`).

