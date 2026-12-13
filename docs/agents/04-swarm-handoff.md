<!-- AGENTS.md, piece 04-swarm-handoff. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 4. Swarm Handoff Cycle Detection (`kazma-core/kazma_core/swarm/engine.py`)

- Bind `HandoffOffer` on dispatch with other registered workers, templates and current guard. Expose `handoff_to_worker` only to in-process workers (`swarm/handoff.py`).
- Require write tier, delegate scope, known target, reason, solitary call and guard approval. On refusal finish locally. Target tools ask independently (`handoff_to_worker`).
- Propagate `HandoffRequest` before generic handling. Thread `_visited` and `_depth` through dispatch and handoff (`dispatch_worker`).
- Refuse hops at depth five and visits beyond two per `_handoff_identity`. Count pooled instances by template (`_handle_handoff`).
- Prefer registered workers before spawning templates (`_resolve_worker`).
- Release source counts on every exit including refusal (`_release_handoff_source`).
- Preserve metadata, task ID and workspace with or without blackboards. Record `handoff` events and `kazma_swarm_handoffs_total` (`build_handoff_context`).

