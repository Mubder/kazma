<!-- AGENTS.md, piece 29-context-integrity. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 29. Context integrity

**A. Scratchpad**

- Merge `SupervisorState.scratchpad` via `merge_scratchpad`. Limit 24 keys and 4,000 characters each, evict oldest and reset only via `SCRATCHPAD_CLEAR`.
- Omit scratchpad from all transport inputs including `build_turn_working_memory()`. Never replace checkpoint contents (`tests/test_context_integrity.py`).

**B. Artifacts**

- Persist findings and proposals by tenant, thread and key in `agent/artifacts.py`. Read drafts from rows, treating graph state as cache.
- Open backed-up data-directory SQLite through `apply_sqlite_pragmas()`. Collect expired artifacts with commitment GC in `worker_bootstrap.py`.

**C. Proposal enforcement**

- Require resolvable `proposal_id` for `x_post`, `x_schedule_post` and `book_x_post`. Deny store failures and replace submitted text with stored text (`safety/commitment/authorize.py:_resolve_proposal_backed_post`).
- Pass only calls verified in this pass through `_commitment_resolve_gate`, refusing unchecked calls even with commitment disabled (`tests/test_x_post_proposal_gate.py`).
- Keep supervisor nudges advisory. Present stored text through `renderHitlCard` and `_build_approval_prompt` (`test_a_verified_publish_stops_at_the_approval_card`).
- Rebook cancelled, failed or expired bookings with new key revisions and times. Return `booking_conflict` for different live times (`tests/test_x_rebook_and_fire_cycle.py`).
- Report stored booking time and state, returning success only when scheduled (`tests/test_x_rebook_and_fire_cycle.py`).

**D. Trimming**

- Call `inject_summary_of_dropped` whenever trim drops turns. Name dropped content, using heuristic summaries below roughly 2K tokens (`tests/test_context_integrity.py`).
- Track fired and missed summaries with `kazma_context_trims_total` plus `kazma_context_trim_dropped_messages_total`. Investigate missed summaries.
- Budget 95% of context via `turn_input.resolve_trim_token_budget`. Clamp explicit `agent.trim.token_budget` between 4,000 and 95%. Avoid competing fixed caps (`tests/test_no_fixed_context_cap.py`).
- Resolve `token_counter.resolve_context_window` from `models.context_window.<model>`, `context.max_context_tokens`, `memory.max_context_tokens` then `DEFAULT_CONTEXT_WINDOW` (1,000,000). Retire prior defaults via `config_defaults.RETIRED_DEFAULTS`.

**E. Topic changes**

- Suppress recall and supersede tasks only on `shift_explicit` or legacy `shift`. Require named topic pivots or opening dismissal in `turn_input._TOPIC_SHIFT_RE` (`tests/test_topic_shift_own_past.py`).
- Rerank only on `shift_inferred`. Preserve recall and complete assistant prose while collapsing tool payloads via `stub_prior_tool_chains(..., keep_assistant_prose=True)`.
- Exclude English and Arabic check-ins via `is_interrogative_checkin` before embedding. Require 25 characters and content words for drift classification (`tests/test_context_integrity.py`).

**F. Stream recovery**

- Emit supervisor deltas only on attempt one through `invoke_llm_chat`. Suppress failover deltas and replace appended text via `turn_complete` (`tests/test_s32_stream_duplication.py`).
- Track `_emitted_any` in `LLMProvider.chat_stream`. Yield only final response deltas on blocking recovery after emission (`tests/test_s32_stream_duplication.py`).

**I. Conversation context and X tools**

- Fit up to 16 previous requests and plain replies newest-first between anchors and latest input. Limit each to 1,500 characters, excluding tools (`turn_input._with_conversation_skeleton`, `tests/test_trim_keeps_the_conversation.py`).
- Show `x_status` creation times and operator timezone (`tests/test_x_status_pages.py`). Fetch requested metrics once via budgeted `XClient.get_public_metrics`. Distinguish missing metrics and errors from zero.
- Return X-weighted lengths from `save_proposal` via `text_length.validate_text` (`tests/test_x_post_metrics_and_draft_length.py`).
- Use one budgeted `XClient.get_media` read. Restrict `web_acquire.http.fetch_public` to `_MEDIA_HOSTS`, selecting best MP4 under 50 MB (`tests/test_x_download_media.py`).
- Save `x_download_media` files under gitignored workspace `downloads/x` for `send_file`. Raise `KnownEffectError` on failures (`tests/test_x_download_media.py`).

**H. Tool outputs**

- Prune earlier outputs first to 250, then cap remaining long ones at 1,500. Stop once context fits (`summarizer.prune_tool_outputs`).
- Prune running-turn outputs since last user message only afterward, oldest first above 8,000 characters (`kazma-core/tests/test_prune_tool_outputs.py`).

**G. Recovery limits**

- Force RESPOND after three cumulative self-recovery probes into sessions, checkpoints or audits. State missing information and ask one concrete question (`tool_loop_breaker.count_recovery_probes`).

**J. Outside provenance**

- Stamp findings and draft sets through `memory.outside_source.note_stamp`. Show `note_tag` in working memory and `list_proposals`. Treat unstamped legacy drafts as outside (`tests/test_outside_notes.py`).
- Preserve plan provenance via `TaskLedger.outside` and `format_ledger_block`. Keep clean turns and X Studio generation from briefs and operator documents unstamped (`tests/test_outside_notes.py`).

**K. Long results**

- Keep 32,000 leading characters for ordinary and file tools, 64,000 for research, crawl and execution via `graph_helpers.truncate_tool_result`.
- Put `[truncated N chars]` on its own line, ending cut fences. Explain shown/total sizes and requesting remaining content (`tests/test_research_read_url.py`, `tests/test_tools_quickwins.py`).
