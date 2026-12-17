<!-- AGENTS.md, piece 09-swarm-engine. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 9. SwarmEngine structure

- Preserve public constructors, delegates, `_workers`, `_task_handles` and `_metrics_collector`. Keep reliability in `reliability_registry.py` and fenced named dispatch through `phonebook.py` (`engine.py`).

**Admission and persistence**

- Register one run per task ID before awaiting. Admit by `TaskStore.admit` compare-and-set on generation and run ID (`_run_owned`).
- Enforce terminal transitions. Retain stale writes as `orphan_results`. Order threaded writes per task starting with admission (`persist_task`).
- Record interruption, invoked tools and outcome. Fail uncertain runs. Require `acknowledge_unknown` for retries. Skip journaled steps on resume (`tests/test_swarm_interrupted_effects.py`).
- Handle admission stops as interruptions. Restore PAUSED and rearm interrupted approvals after confirmed admission or failure. Leave competing owners untouched (`tests/test_swarm_stop_at_admission.py`).
- Retain claims with unresolved writes until startup checks stored rows (`_approval_stopped_at_admission`).
- Retry transient store errors using `_WRITE_RETRY_WAITS`. Count lost task, journal, worker and breaker operations. Recognize own previously committed admissions (`_store_error_passes`).
- Never execute without durable RUNNING. Free refused slots, report locally to history and stream and return retryable localized 503 with Retry-After (`_store_refused`).
- Return 503 `approval_not_recorded` without resuming failed approvals. Finalize unrun durable dispatches via `durable._not_run` (`_admit_to_store`).
- Report failed with `unsaved`, `store_error` and `result_status` to caller, history and stream. Treat remaining RUNNING rows as unknown on restart (`_unsaved_ending`).
- Exclude pauses. Hold slots through ending writes including retries. Release on completion, failure or cancellation callback. Release unadmitted attempts immediately (`_release_admission_slot`).
- Hide ended tasks from active APIs, metrics, cancellation and reaping even while slots remain occupied. Report unstoppable cancellations as unknown and return false (`task_has_ended`).
- Mark `_endings_recorded` before cleanup. Preserve prior endings. Save handler-stamped rejections. Release exceptional endings only when no write remains (`tests/test_swarm_slot_matches_store.py`).
- Initialize elapsed age once per start stamp then use monotonic time. Restamp on resume (`tests/test_swarm_reaper_steady_clock.py`).
- Accept only newer breaker states. Same-generation refreshes update counters and settings only (`refresh_from_shared`).

**Durable execution**

- Use one Temporal workflow per run including generation-specific resumes. Execute one registered activity on the admitting process queue in its original context (`swarm/durable.py`).
- Run `_run_admitted` or `_resume` with engine deadlines and later Temporal bounds from the same budget. Disable activity retries and sticky caches (`swarm/durable.py`).
- Heartbeat, use TRY_CANCEL and stop local work before cancelling workflows. Settle deadlines, worker loss and Temporal cancellation with execution outcome (`swarm/durable.py`).
- Return summaries only. Store results separately. Bound closing by `WORKFLOW_CLOSE_WAIT_S` and count failures. Journal pipeline steps from the first run (`swarm/durable.py`).

**Execution and routing**

- Warn and `record_swarm_failure` for lost decisions or evidence. Declare quiet handlers. Count each worker result once (`tests/test_swarm_boundaries_and_signals.py`).
- Keep swarm and cron work in caller tasks with `asyncio.timeout`. Justify every nonwork `wait_for` (`tests/test_work_deadlines_stay_in_the_task.py`).
- Fence worker results before model use including checks, handoffs, pipelines, refinement and synthesis. Register stored result builders (`tests/test_swarm_boundaries_and_signals.py`).
- Route nonworker model calls through `call_task_model` with task ID, bounded `resilient_chat`, ledger and synthesis costs included in task totals (`swarm/task_model.py`).
- Refine successful pipelines once including resumes. Budget another watchdog step. Keep report, last output and worker results separate. Warn and count failures without placeholders (`tests/test_swarm_refiner.py`).
- Compare task and profiles exactly in-process using Kazma's embedder off-loop within `SEMANTIC_DEADLINE_S`. Require `MATCH_FLOOR`. Fall back to keywords then autoscaling (`swarm/semantic_router.py`; the shared cosine is in `memory/meaning_match.py`).
- Warn once on unavailable semantic routing. Record only dispatched workers in `task.workers` and candidates in diagnostics. Rerecord vectors after profile, dataset or model changes (`tests/test_swarm_semantic_routing.py`).
- Use `RoleCheckedRoute` for authenticated GET and admin mutations. Refuse every swarm surface with 409 on multi-operator installs (`tests/test_swarm_route_roles.py`).
- Sanitize Discord and Slack bus posts and edits through shared helpers. Disable Discord mention parsing (`sanitize_outbound`).
- Keep 120-second default, research and ingestion minimum 1500 seconds and crawl minimum 900. Honor disabled bounds and overall turn budgets (`graph_helpers.LONG_RUNNING_TOOLS`).
- Wait 60 seconds by default, at most 90. Return immediately on completion (`check_swarm_task`).
- Exclude only `WAITING_TOOLS` results starting with `tool_loop_breaker.STILL_RUNNING_PREFIX`. Keep task and turn budgets (`stagnation_signatures`).
- After grace deliver unclaimed nonpaused endings to matching originating chat apps only. Send oversized results as Markdown files (`swarm.chat_delivery.deliver_finished_task`).
- Keep `UNRESTRICTED_WORKER_ROUNDS` and `UNRESTRICTED_TOOL_RESULT_CHARS` scoped to unrestricted dispatch (`tests/test_unrestricted_swarm_runs.py`).
- Bind persisted unrestricted scope for 1–6 hours with expanded rounds and results. Disable forced-report reasoning. Preserve gates and network isolation (`tests/test_unrestricted_swarm_runs.py`).
- Prompt clarification for unfilled English or Arabic templates (`turn_input.unfilled_blanks`).
- Strip PostgreSQL parameter NULs. Use SQLite FULL synchronization. Align metric retention with tasks (`swarm/task_store.py`).
- Measure load excluding restarts. Check slots across restarts and rows by commit order. Report wall-clock overlap separately and distinguish unsaved endings (`scripts/swarm_soak.py`).
- Bound shutdown flushing. Warn and count outstanding writes. Fail soaks on unfinished shutdown writes or premature slot release (`_flush_stopped_writes`).

