<!-- AGENTS.md, piece 40-checkpoint-serde. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 40. Strict checkpoint serialization (`kazma_core/checkpoint_serde.py`)

- Construct serializers only via `kazma_checkpoint_serde()`. Rebuild LangGraph safe types and `KAZMA_MSGPACK_TYPES` only. Return other values as raw data (`tests/test_checkpoint_serde.py`).
- Inject `serde=kazma_checkpoint_serde()` into gateway, tenant, Postgres, agent, shared SQLite and CLI savers. Forbid caller-selected serializers in `checkpoints_shared`.
- Allowlist every enum from `kazma_core.agent.state` and `kazma_core.agent.intent.types` including `TaskStatus` and `RouteKind`. Verify typed round trips and rejection of unlisted classes (`tests/test_checkpoint_serde.py`).

