<!-- AGENTS.md, piece 14-swarm-autoscaler. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 14. Swarm Autoscaler (`kazma-core/kazma_core/swarm/autoscaler.py`)

- Load templates once lazily. Call `maybe_scale` only from `dispatch_inner.py` after `NoCapableWorkersError` on auto requests (`engine.get_autoscaler`).
- Load coder, researcher and generalist templates from the package install. Replace with operator data-directory templates when present. Leave shipped model and provider empty (`_default_templates_path`).
- Use data-directory registry. Lock all accesses and write atomically. Migrate legacy working or install files once outside temporary stores. Rename originals .migrated (`registry.default_registry_path`).
- Bundle registry and operator templates even with `--no-assets` (`store_registry.DATA_DIR_ENTRIES`).
- Share terminal classification across engine, retention and streams including cancellation (`swarm.task.TERMINAL_STATUSES`).
- Send `task_completed` from stored results despite bus loss. Render only `TaskResult` fields (`swarm_sse._final_event`).
- Count distinct whole-word matches. Break ties by specialist-first file order. Use catch-all last. Language names alone never indicate coding (`WorkerTemplate.match_score`).
- Prefer `KAZMA_MODEL`, then kind defaults, heuristics and active model without changing profiles (`models/selection.py`).
- Refresh five-minute idle timers. Never reap claimed or busy instances. Delete reaped breaker keys. Use per-boot pool tags and template identities for handoffs (`record_activity`).
- Offer auto in both pickers and default to it without registrations. Show On demand for idle available templates (`tests/test_swarm_auto_worker.py`).
- Reuse idle instances first including open breakers. Hold claims through dispatch start, breaker refusal or 60 seconds. Never spawn around breaker limits (`AutoScaler._take`).

