<!-- AGENTS.md, piece 31-turn-delivery. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 31. Turn Delivery V2

**A. Completion**

- Resolve open, waiting or done only via `kazma_ui/turn_runtime.py:close_turn`. Backfill unregistered pauses, preserve pending gates and avoid client timeouts (`tests/test_turn_runtime.py`).
- Save only text after the latest user message via `_helpers._this_turn_assistant_text` (`test_an_aborted_turn_is_never_saved_with_the_previous_answer`).
- Close both abort paths via `turn_runtime.close_aborted_turn`, retaining partial text or cancellation notes to prevent `turn.stuck_open`. Answer aborted requests via `steer.abort_messages` (`tests/test_abort_leaves_no_pending_request.py`).

**B. Projection**

- Paint from TurnDocument and `_serverGateViews` in `chat.js`. Append token deltas and replace only on `turn_complete`. Forbid `tokenAccum` dual painting.

**C. Catch-up**

- Resume from journal cursor and gate status on reconnect or refresh. Avoid replaying appended content (`tests/test_delivery_cursor_gap.py`).
- Leave ended turns out of a socket resume; their record is /messages (`TurnBroker.catch_up`, `tests/test_ws_delivery_v2.py`, `tests/e2e/test_text_follows_its_language.py`).

**D. Transports**

- Run SSE and `agent_handler/graph.py` through the same `close_turn` contract. Refuse WebSocket turn actions with `_HTTP_ROUTE_FOR` directing sends/approvals to SSE and controls to HTTP.
- Restrict `ws_chat.py` to pending cards, cursor resume, ping and orphan-clock reset. Send no chat-store frames (`tests/test_ws_chat_is_telemetry_only.py`).
- Fan one stamped frame to SSE and WebSocket. Mirror every `streaming.js` dispatch in `agentStore.handleSocketMessage`, sharing `chat.applyJournalFrame` and `chat.ingestGateViews` with attach callbacks (`tests/test_journal_frame_parity.py`).

**E. Presentation and lifecycle**

- Keep one persistent block per turn with integrated header, chronological narration and tools, thinking and one final answer. Preserve approval authority (`docs/plans/UNIFIED_TURN_BLOCK.md`, `tests/test_turn_render_boundary.py`).
- Update delivery and gate contracts with protocol extensions. Verify release claims against phase evidence including limitations in `docs/plans/UNIFIED_TURN_BLOCK_PHASE5.md` (`tests/e2e/test_unified_turn_app_graph.py`).
- Require lifecycle and all required checks before merge. Fix red main immediately and retain deletion/force-push protection (`KazmaLatestRule`, `docs/docs/ops/branch-protection.md`).
- Compile changelog fragments and refresh metrics together in one refresh PR (`scripts/refresh_repository.py`). Synchronize `metrics.json` daily through one verified open site PR using `scripts/sync_site_metrics.py`.
- Derive in-block status solely through pure `modules/turn_presentation.js`. Avoid page-level status or independently supplied phases (`tests/test_turn_render_boundary.py`).
- Change disclosure only from gestures through `modules/turn_preferences.js`. Promote every keyed map when renaming live turns via `turn_view.js:promote`.
- Keep one keyed gate region above the answer, preserving ask order across state changes. Count header and group using `turn_presentation.gateRows()`.
- Build regions in `chat.js` and order once through `turn_view.js`. Forbid secondary painters including `ensureProgressPanel` (`tests/test_turn_render_boundary.py`).
- Verify `interrupt_id` against registry before `/api/approve` resumes (§30 B2). Spin only explicitly running rows in `_activityRowsHtml` (`test_sequential_allow_tool_in_one_bubble`).
- Stamp every frame through `delivery._with_turn_id`, preserving supplied IDs, then bound turn or open reply. Leave between-turn frames unnamed (`tests/test_frames_name_their_turn.py`).
- Adopt the live document on first named frame via `applyTurnEvent` and `_retagDoc` (`tests/test_frames_name_their_turn.py`).
- Document every emitted SSE event, timing and field in `docs/docs/guide/api-and-extension-points.md` and `sse_chat` docstring. Cover browser dispatch (`tests/test_sse_event_contract.py`).
- Include `content` in every `done` frame. Store journaled instant replies separately with `capacity` to prevent replay and broadcasts (`tests/test_instant_reply_frames.py`, `tests/e2e/test_instant_reply_closes.py`).
- Serialize `reply_sink.CLIENT_ROW_FIELDS` through both history routes. Justify server-only fields in `SERVER_ROW_FIELDS`. Stamp `closed_at` once via `_write_lifecycle` (`tests/test_history_row_fields.py`).
- Feed terminal stats through `_paintTurnStatsFor` from both transports. Keep `_paintMetaTail` sole metadata writer, preserving delivery time elements (`chat.js`).
- Persist `memory_explain` as `turn_document.memory_part` before publishing via `_streaming._note_memory`. Draw through `_memoryRowHtml` without running state on both transports (`tests/test_turn_memory_row.py`, `tests/js/test_memory_row.js`).
- Separate provider thinking from answers in `StreamDelta.thinking` and `LLMResponse.thinking`. Use `reasoning_text.thinking_text` across parsers and filters to exclude duplicated answers (`tests/test_thinking_text_capture.py`).
- Read `agent.show_thinking` once per segment. Emit batched `on_chat_model_thinking` at `THINKING_FRAME_S` only to opted-in consumers. Store nothing when disabled (`tests/test_thinking_text_capture.py`).
- Journal content and segment per stretch with new paragraphs after tools. Persist bounded `THINKING_KEEP_CHARS` head/tail on answer cadence including crashes (`DurablePresentation.note_thinking`).
- Merge longer thinking stretches. Render on both transports above answer only when present and enabled, plain auto-direction text outside activity, memory and app replies (`tests/test_thinking_part.py`).
- Test thinking visibility and reload in English and Arabic (`tests/js/test_thinking_part.js`, `tests/e2e/test_thinking_block_browser.py`). Exercise sequential approvals through graph and browser (`tests/e2e/test_unified_turn_browser.py`).

**Accounting and limits**

- Bind `turn_id` in `_stream_langgraph_events`. Ledger every model call including synthesis. Sum usage across segments via `llm_ledger.turn_usage`, charging sessions incrementally (`tests/test_turn_usage.py`).
- Measure duration from question via `turn_started_epoch`. Compute `kazma_ui.turn_usage.turn_rate` over measured generation only, one decimal or null. Match stored and terminal rates (`tests/test_turn_rate.py`).
- Tick `llm_stream.GenerationClock` on streamed text, reasoning and tool argument characters. Measure first-to-last with at least four chunks over 250 ms (`tests/test_turn_rate.py`).
- Prorate output after first chunk by characters, excluding hidden reasoning. Ledger `generation_ms_of` and `generation_tokens_of` on each answered call (`tests/test_turn_rate.py`).
- Render localized rate in its own bidi-isolated element via `_rateText` and `_paintMetaTail` (`tests/js/test_reply_rate_label.js`, `tests/e2e/test_reply_rate_browser.py`).
- Resolve `KAZMA_TURN_TIMEOUT_SECONDS` before `agent.turn_timeout_seconds` via `resolve_turn_budget`. Zero or unset removes segment limits. A running or waiting runtime task, even one created mid-segment, uses its own budget; a `/long` preset alone does not (`tests/test_turn_budget.py`).
- Wrap graph readers and resumes in `turn_segment_budget`, including recovery and excluding approval waits. Exempt only `/compact` (`tests/test_turn_budget.py`).
- Cancel timed-out turns like Stop. Checkpoint final failure without pending work, matching reply, terminal frame and reload. Page `turn.timed_out` once (`tests/e2e/test_turn_time_limit.py`).
- Count all calls including failover and nudges into `SupervisorState.turn_tokens`. Default `agent.turn_token_budget` to 500,000. Disable for zero or active `/long` (`tests/test_turn_token_budget.py`).
- Add call-local `budget_check` from 70%. At limit set `turn_budget_stopped`, respond in user language with available material and skip synthesis (`tests/test_turn_token_budget.py`).
- Start fresh budgets on every new message including continuations. Clear `turn_token_budget_granted` (`tests/test_turn_token_budget.py`).
- Default `agent.daily_cost_limit_usd` off. Measure `llm_ledger.usage_since` operator-local midnight, refuse before model calls at limit and alert `cost.daily_limit` once daily at 80%.
- Offload budget reads and tolerate store outages. Report unmeasurable spend once without refusing. Expose Settings limits and admin Dashboard spending (`tests/test_turn_token_budget.py`).

**Restart and evidence**

- Scan newest checkpoints 30 seconds after startup for incomplete turns within 30 minutes without pending approvals. Finish listing before reading states (`kazma_ui/turn_resume.py`).
- Implement async graph, history, listing and deletion methods across checkpoint wrappers. Exercise actual `CheckpointManager` (`tests/test_checkpointer_wrappers.py`, `tests/test_turn_resume.py`).
- First stop departed askers' tasks and children as `asker_left` without prompting or resuming (`tests/test_departed_work_does_not_resume.py`).
- Auto-resume safe turns into Web journal or originating chat with localized notice. Offer Continue/Close for uncertain calls without repeating effects (`tests/test_turn_resume.py`).
- Ingest plans only for `_isRunningDoc` (`tests/e2e/test_plan_fence_reload.py`). Share Python/JavaScript projection cases under `tests/fixtures/unified_turn/`.
- Write identity before lifecycle runs. Upload four-gate recordings regardless of outcome plus failure traces and screenshots under `test-artifacts/unified-turn` (`.github/workflows/ci.yml`).

**Streaming and cursor recovery**

- Keep event/data/id per stream until blank line via `KazmaStream.createSseParser`. Accept arbitrary cuts and CR/LF/CRLF (`tests/js/test_sse_parser.js`).
- Isolate JSON and handler failures to one frame via `onFrameError`, resyncing once. Test proxy rechunking through `RechunkedStreams` (`tests/e2e/test_chunked_stream_browser.py`).
- Require explicit history flags through `_frame_from_journaled` and `_sse_attach_stream`. Never mark live tails replayed.
- Journal `user_message` with content, turn ID and client ID before capturing head. Deduplicate sender, initialize watchers through `chat.beginObservedTurn` and skip replay (`REPLAY_SKIP_TYPES`).
- Attach through `_pageDeliveryCursor` using socket tracker then persisted cursor. Avoid SSE-only `_lastSeqSeen` (`tests/e2e/test_return_to_running_turn.py`).
- Log gaps. Adopt server head on all cursors via `KazmaDeliveryCursor.adoptHead` for SSE resync and socket resumed gaps, including sequence resets (`tests/test_delivery_cursor_gap.py`).
- Skip `_checkpoint_backfill_unanswered` for running turns, paused turns or snapshots with next nodes.

