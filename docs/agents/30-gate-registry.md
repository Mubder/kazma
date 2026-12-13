<!-- AGENTS.md, piece 30-gate-registry. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 30. HITL gate registry (`kazma_core/safety/hitl_gates.py`)

- Give graph, swarm, pipeline and semantic approvals one row each in `hitl_gates.db`. Enforce pending → claimed → resuming → settled plus timeout/superseded/error (`tests/test_hitl_gates.py`).
- With `KAZMA_GATE_REGISTRY=0`, expose live checkpoint interrupts as pending without inferring approval (`tests/test_hitl_gate_read_cutover.py`).

**A. Decision and execution**

- Read decisions from registry and execution pauses from checkpoints in `hitl_thread_status`, `close_turn`, `/api/pending-approvals` and authoritative `_serverGateViews` (`tests/test_hitl_gate_read_cutover.py`).
- Backfill uncovered pauses from snapshots and keep turns open. Auto-deny only registry-pending questions with matching execution pauses (`tests/test_hitl_gate_reconciler.py`).

**B. Transitions**

- Use one CAS UPDATE per transition. Return actual state via `TransitionConflict` and HTTP 409 on misses. Render live buttons only for pending rows (`tests/test_hitl_gates.py`).
- Permit idempotent same-decision reclaims only for projections via `claim_gate(allow_reclaim=True)`. Never infer claims client-side (`tests/test_hitl_gate_bridge.py`).

**B2. Card identity**

- Check `/api/approve` interrupt IDs before claiming. Refuse unnamed approvals across graph, bridge, sampling and typed commands. Allow unnamed denials (`tests/test_no_card_no_approve.py`).
- Return localized 409 `names_no_card`. Resolve only the specified bridge gate through `_decide_bridge_gate`. Carry sampling IDs through `spec_client.resolve_sampling_hitl` (`hitl._approves_no_named_card`).
- Reject foreign and nonpending rows with actual 409 views via `_gate_not_pending`. Translate claimed/resuming to inflight (`tests/e2e/test_unified_turn_concurrency.py`).
- Require `_live_hitl_interrupt` and `gate_names_interrupt` before Web or gateway resume. Reject mismatches and bare next steps (`tests/e2e/test_unified_turn_concurrency.py`).
- Backfill verified missing rows. Strictly claim once and record resuming before projection or drive via `record_gate_decision(..., require_durable=True)`. Reject repeats with 409.
- Return 503 and preserve pauses if the registry is disabled or unreadable (`tests/test_gate_decision_recorder.py`).

**B2b. Calls covered by a decision**

- Populate `commitment.resume` card_calls from live payloads. Read `graph_tool_worker._card_answer` before classification, accounting for every preceding interrupt (`tests/test_answered_card_decides_its_calls.py`).
- Bind waiting answers despite later YOLO or grants. Refuse newly gated unseen calls via `_not_on_the_card`. Bind unspecified call sets to all floor-gated calls.
- Grant tools only for approved calls, preserving exclusions, denials and expiries (`tests/test_answered_card_decides_its_calls.py`).

**B3. Pending during segment completion**

- Wait up to ten seconds via `_await_segment_tail` only for recorded named pending gates. Recheck afterward. Refuse timeouts (`test_an_approve_sent_as_the_card_appears_is_taken`).

**C. Two IDs**

- Deduplicate `register_gate` by native interrupt ID and deterministic `make_gate_id` alias. Preserve repeated terminal native rows and suffix new asks colliding with terminal hashes.

**C2. Credential-free records**

- Pass complete real arguments to `register_gate`. Mask before bounding via `_record_view`, `security.approval_args`, `redacted_gate_payload` and `redact_text` (`tests/test_gate_records_keep_no_credentials.py`).
- Compute `arguments_digest` over real arguments. Display on swarm cards and page. Match graph twins only by digest. Never execute from registry rows (`tests/test_gate_records_keep_no_credentials.py`).
- Mask legacy rows once on schema open through `_redact_stored_rows`, digesting original stored arguments (`tests/test_gate_records_keep_no_credentials.py`).

**D. Presentation**

- Publish `GateEvents` as HITL parts in the existing turn journal. Register SSE pauses with native IDs. Keep surfaces read-only (`tests/test_hitl_gate_bridge.py`).
- Settle only claimed/resuming gates at drive completion via `settle_thread_gates`. Keep subsequent pending questions open. Resolve platform claims per thread (`gate_claimed_for_thread`).
- Register around `safety.check()` and bus decisions. Pair `checkpoint_manager._gate_register_pipeline` with `_gate_settle_pipeline` (`tests/test_hitl_gate_swarm_pipeline.py`).

**D2. Single decision writer**

- Use `record_gate_decision` across Web, watchdog timeouts and platform buttons. Stamp existing transcript parts only, CAS registry, then emit registry-backed journal frames (`tests/test_gate_decision_recorder.py`).
- Declare exemptions for `kazma ask` and `hitl_supersede` with reasons (`tests/test_gate_decision_recorder.py`).

**E. Reconciliation**

- Settle unpaused pending rows as orphaned through `close_turn`. At exclusive startup run `boot_sweep()` without grace, preserving pending rows and interrupted decisions/actors as errors.
- Use `display_gates` including errors to override stale stamps and `live_gates` for lifecycle. Never reopen exact terminal interrupts through fallback (`tests/test_hitl_gate_reconciler.py`).
- Sweep TTL with 15-minute commitment GC in `worker_bootstrap.py`. Track `kazma_hitl_gates_total`, `kazma_hitl_gate_parity_mismatch_total` and `kazma_hitl_gate_reconciled_total`. Investigate parity mismatches.

**Chat removal**

- End graph and semantic gates only via `end_gate` CAS against observed state. Reread races in `_end_one`, preserving actor, decision and `ended_reason` (`tests/test_chat_gone_ends_runs.py`).
- Pair `chat_runs_end.begin_drive` with `register_turn` without awaiting across Web, watchdog and platform drives. Lock by `real_gate_id`, excluding aliases (`tests/test_chat_gone_race_lows.py`).
- Mark threads ending before taking gate tokens. Cancel registered drives and block older decisions after removal via `drive_clock`, including TTL races (`tests/test_chat_gone_race_matrix.py`).
- Refuse late drives with localized 409 `chat_gone` and `settle_refused_card`. Record unstarted approvals as not run and pending questions as unnecessary (`hitl_gates.chat_gone_fate`).
- Only interrupted driven approvals become errors. Settle denials and expiries distinctly. Read `ended_fate` separately from the removal reason (`tests/test_chat_gone_race_lows.py`).
- Separate cut and unrun calls from digest approvals. Explain outcomes on late taps, chat cards and Dashboard status and toast (`tests/js/test_hitl_approval_chat_gone.js`).
- Exercise deletion/archive races with platform, decision and TTL variants through `KAZMA_RACE_RUNS`. Preserve `/abort` settling all live gates as aborted (`tests/test_chat_gone_race_matrix.py`).
- Localize cards, buttons, press answers and refusals through `kazma_gateway/approval_words.py`, `gateway.hitl.*`, `gateway.press.*` and shared Web keys (`tests/test_chat_app_approval_words.py`).
- Use `card_lang` for asker messages, `hitl._presser_language` for others and install language for buttons and adapter replies. Show unknown-language text Arabic first (`tests/test_chat_app_approval_words.py`).
- Render bilingual messages one independently directed block per line through `linesHtml` (`tests/js/test_hitl_approval_chat_gone.js`).

**E2. Expiry**

- Treat `timed_out` as terminal unanswered expiry with watchdog guidance via `_denied_result`. Read late taps against their own gate via `_decided_card_message` (`tests/test_approval_timeout_reaches_the_chat.py`).
- Register `agent_handler.hitl.make_timeout_resumer` via `hitl_timeout.register_chat_app_resumer`. Route by checkpoint `_gateway` platform and delivery target. Keep addressless turns in journal (`tests/test_approval_timeout_reaches_the_chat.py`).
- Deliver notices, answers and subsequent cards under thread lock through `_run_resume` and `_deliver_resume`. Send only new current-turn assistant text (`hitl._new_assistant_text`, `tests/test_resume_sends_only_new_text.py`).

**F. Scope**

- Treat `hitl_gates.db` and journal as single-process. Keep turns open through `close_turn` whenever a pending row remains.

**G. Effect receipts**

- Reserve mutations before dispatch. Commit results before next checkpoint through `agent/effect_journal.py`. Keep `tool_effects.db` WAL, synchronous FULL, bundled and on complete state volume.
- Bind tenant, thread, turn timestamp, iteration, provider call ID and tool. Hash arguments and workspace too. Exclude unscoped legacy graph states (`tests/test_effect_journal.py`).
- Replay completed results. Stop on started receipts, timeout or commit failure with warning and no synthesis. Never reset uncertain receipts or retry blindly (`tests/test_effect_journal.py`).
- Name each `EffectUncertain` cause in `effect_journal.OUTCOME_KINDS` and attach its call through `for_call`. Distinguish withheld dispatch from unknown effects (`tests/test_unknown_outcome_answer.py`).
- End chat and swarm tasks through `agent.unknown_outcome.unknown_outcome_answer`. Name tool, masked target, safe reason, uncertainty, non-repetition, verification steps and permission to ask again (`tests/test_unknown_outcome_answer.py`).
- Keep non-repeat warnings in tool messages. Use `language_lock.in_their_language` and `task.unknown_outcome.*`. Declare exceptional handlers including IDE and GitHub follow (`tests/test_unknown_outcome_answer.py`).
- Include effect-specific checks on restarts and interrupted approvals via `unknown_outcome.check_line`, `runs.text.gate_fate_word` and `unknown_outcome.step_check`. Declare catalog exceptions (`tests/test_unknown_outcome_says_how_to_check.py`).
- Reconcile uncertain GitHub follow/unfollow only by uncached target reads initiated after receipt reads. Serialize per login across loops and derive bounds from write timeout (`safety/github_follow.py`).
- Share receipts with IDE and in-process swarm. Bind IDE `Idempotency-Key` to principal, tenant, payload and captured workspace. Replay without dispatch or gates (`tests/test_execution_recovery_scope.py`).
- Retain unresolved browser IDs only in session storage. Generate missing IDs without promising lost-response recovery. Rate-limit once before receipts, retaining retryable 429 (`tests/test_execution_recovery_scope.py`).

**Refusals and retries**

- Retry only classified reads through `LocalToolRegistry.execute`. Invoke mutations and unknown tools once. Preserve `effect_uncertain=True` across replay and allow argument correction before invocation (`tests/test_effect_journal.py`).
- Raise `RefusedBeforeEffect` before writing, sending or starting. Preserve structured errors or return ordinary error text. Reraise before broad handlers (`tests/test_tools_refuse_before_effect.py`).
- Inspect mutators and `DELEGATES` recursively for returned refusal text, helper errors and negative JSON results. Read direct tool answers via `tests/_tool_answer.answer` (`tests/test_tools_refuse_before_effect.py`).
- Declare `LIMIT_REFUSALS` by effect timing. Translate pre-write limits including wrapped and imported exceptions. Justify live `ADMITTED` exceptions (`tests/test_limit_refusals_keep_the_turn.py`).
- Mark ambiguous post-action failures with `effect_unknown`. Preserve typed `web_acquire.result.BrowserLaunchRefused` through Playwright reconstruction (`tests/test_browser_refused_before_card.py`).
- Raise `tool_refusal.KnownEffectError` only for known repeat-safe failures, never sends, posts or payments. Verify every pre-patch hash before declaring rollback complete (`tests/test_tools_refuse_before_effect.py`).
- Delete failed document exports. Distinguish retryable outages from correction requests via `document_generator._output` and `document_processor._artifact_output`. Normalize PDF cells and text alike (`tests/test_pdf_verification.py`).
- Identify incomplete PDFs and request regeneration through `KnownEffectError` (`tests/test_pdf_verification.py`).
- Check `safety/call_preflight.call_refusal` before chat commitment or swarm bus. Refuse disabled, empty or metacharacter commands via `shell_preflight.shell_refusal` without cards (`tests/test_shell_refused_before_card.py`).
- Check browser and computer-use launch policy off-loop through `browser_isolation.launch_refusal`. Return policy outcomes and continue the turn (`tests/test_browser_refused_before_card.py`).
- Check `X_PUBLISH_TOOLS` through `x_api.policy.publishing_refusal`. Explain definite rejections via `RefusedBeforeEffect`, preserving unknown outcomes (`tests/test_x_refused_says_why.py`).
- Suppress cards for empty or raw arguments truncated at token limit via `_refuse_unrunnable_calls` (`tests/test_truncated_tool_call.py`).
- Track actual local/MCP mutations after validation and approval via `dispatch_effects`. Preserve `retry_safe=False` across serialization and failed handoffs including absent targets (`WorkerResult`).
- Stop retry and fallback after completed or uncertain mutations. End uncertain in-process worker loops with empty output and no synthesis (`dispatch_effects`).
- Preserve original failed MCP mutation uncertainty through `UnifiedToolExecutor` output hooks. Keep reads correctable without assuming external transactionality or safe whole-agent replay.
- Mark pre-execution failures and read errors `refused: True` across executors. Prioritize uncertainty and preserve policy classification through `classify_tool_result` (`tests/test_refusals_stay_correctable.py`).
- Keep refusals neutral to hard breaker state. Share `update_breaker` across chat and swarm, counting six refused rounds separately and resetting on success (`REFUSAL_ALLOWANCE`).
- End immediately on second identical refused `tool_signature`, reporting reason and stop note. Track `SupervisorState.refused_signatures` (`tests/test_refusals_stay_correctable.py`).

**Integration**

- Keep scrubbing inside `renderTurn`. Preserve `_paintApprovalGroup`, `_paintHitlSlotCard`, `_hitlAlreadyClaimed`, `_serverGateViews` and `_serverGatesAuth` in `chat.js` with `turn_document.js` as shared representation.
- Apply `rewritten_args` in `tool_registry.execute`. Refuse clarify/confirm outside chat without creating duplicate Web rows (`tests/test_hitl_gate_bridge.py`).
- Finalize timed-out pipeline tasks and `settle_gate`. Route `is_danger_tool()` through `approval_floor()` and `requires_approval()` (`tests/test_hitl_gate_swarm_pipeline.py`).
- Let first human approval or denial settle all bus cards via `shared_approvals`. Preserve timeout and cancellation separately without redirecting Web `claim_gate`.

**J. Long-task approvals**

- For enabled running or waiting runtime tasks with IDs, `register_gate` uses `agent.task_runtime.approval_wait_hours` (default 24 hours). Otherwise retain 30-minute TTL (`tests/test_long_runs_stage3c_approvals_parking.py`).
- On earlier timeout, park eligible tasks waiting on approval gate ID. Notify origin once and preserve card until expiry stops task with `approval_expired` (`hitl_timeout.py`).
- Deny immediately on timeout when runtime disabled. Never park departed askers. Close on first watchdog pass via `record_gate_decision(decision="departed")` and stop tasks (`tests/test_departed_cards_close.py`).
- Record `kazma:asker_left` and `asker_left` without executing human answers (`tests/test_departed_cards_close.py`).
- Capture platform and chat on first save via `task_ledger._first_origin`. Send task notices to originating apps only, excluding Web (`tests/test_task_notices_reach_their_chat.py`, `tests/test_task_resume_gates.py`).

