<!-- AGENTS.md, piece 07-hitl-approval-gates. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 7. HITL Approval Gates (3 execution paths + 1 registry — all must stay wired)

- Read decisions from the registry and execution from checkpoints. Never infer approval from presentation or issue duplicate graph gates (`hitl_gates.db`).

**A. Graph interrupts**

- Interrupt danger calls. Pass `hitl_config` to every graph build including `agent_runner.get_streaming_graph()`, `agent_runner._ensure_graph` and startup recompilation (`graph_tool_worker.py:tool_worker_node`).
- Persist pauses through restarts. Resume via SSE `POST /api/approve/{thread_id}` or gateway `/hitl`. Reject socket approvals (`graph.ainvoke`).
- Reset approval throttles per thread on fresh requests only. Retain within-turn suppression across resumes (`tests/test_gateway_approval_card_retry.py`).
- Bind graph authority to one tool execution. Consume on first claim. Use `detached_context()` for detached starters. Descendants ask independently (`safety/call_authority.py`).

**B. Swarm bus and IDE**

- Await `safety.check()` for danger. Fail closed synchronously without a real adapter except explicit `allow_headless_danger=True` in development or tests (`tool_registry.py:execute`).
- Apply the same floor to unclassified tools, `is_danger_tool()` and `requires_approval()`. Union canonical danger unless `KAZMA_HITL_CANONICAL_FLOOR=0`. Warn about drift every 15 minutes (`safety.hitl.approval_floor`).
- Combine multiple Telegram, Discord or Slack adapters. Use a single adapter directly. NullBus permits only internal work (`FanOutBusAdapter`).
- Mint fresh request IDs bound to tool and argument hash. Never reuse caller IDs or merge simultaneous identical `swarm_bus` gates (`swarm/shared_approvals.py`).
- Use one settings row with compare-and-set. First human approval or denial decides every card. Record actor and terminal outcome in the gate registry (`swarm/shared_approvals.py`).
- Use one request deadline. Distinguish timeout and cancellation from denial. Never vote or use adapter timers (`swarm/shared_approvals.py`).
- Supply platform and actor on clicks. Warn with actor and count `approval_resolve` on recording failure (`shared_approvals.decide_from_button`).
- Show every argument within bounds, flag truncation and place `approval_card.web_link` before code using `KAZMA_PUBLIC_URL` (`swarm/approval_card.py`).
- Show signed-in viewers only bus calls with full arguments, hash and state. Resolve admin POSTs through shared approvals as web (`swarm_panel/routes_approvals.py`).
- Read `data-approval-id` from the template across soft navigation (`tests/test_swarm_approval_page.py`).

**C. Pipeline checkpoints**

- Keep pipeline approval through `approve_checkpoint` independent of graph interrupts and bus decisions (`engine.py:_handle_pipeline_checkpoint`).
- Finalize through `SwarmEngine._finalize_task`. Persist, notify and close checkpoint entry, timer and gate. Declare alternate terminal setters and equivalent protection (`tests/test_swarm_paused_task_endings.py`).
- Restore paused tasks into `_active_tasks` outside capacity. Check terminal status before handlers mutate shared tasks so restored rejections persist (`reject_checkpoint`).

**Approval scope and presentation**

- Carry `always_ask` through every transport and client. Offer only Approve once or Deny. Reject tool or YOLO grants before claiming with 409 `one_time_only` (`tests/test_always_ask_one_time_only.py`).
- Keep `request_path_access` and X writes always-ask in both lists. Show cards during YOLO. Refuse when HITL is explicitly disabled (`tests/test_folder_access_always_asks.py`).
- Keep text forgetting always-ask in both lists. Mark it and folder access `NOT_PUBLIC`. Route memory cards only to their asker via `call_preflight.OWN_MEMORY_ASKS` (`tests/test_forget_mentions_always_asks.py`).
- Render forget forms and notes. Verify displayed forms at approval and resume using server-issued web receipts. Offer only Deny in the panel (`tests/test_forget_card_every_surface.py`).
- Use `hitl.yolo_holds` and `standing_approval` across graph, bus, MCP and commitment so assigned approvers constrain existing grants (`tests/test_approvers_hold_on_every_gate.py`).
- Explain truncated EXEC arguments, allow only denial in chat, refuse typed and button approvals on live cards and suppress incomplete bus cards (`tests/test_cut_command_deny_only.py`).
- Show invisible and reordering marks as `⟨U+XXXX⟩` with bilingual notes across apps, bus, web and panel via `approval_args.visible_marks` and `KazmaBidi.markHidden` (`tests/test_hidden_marks_on_cards.py`).
- Grant only listed calls in `approved_ids`. Tool-free scheduling answers use once scope. Refuse task grants and all standing approvals on tool-free cards (`tools_to_grant`).

**Outside sources**

- Declare fetching tools in `FETCH_URL_FIELDS` or `NOT_FETCHES`, addressless readers in `READS_OUTSIDE` and delegating or scheduling tools in `DELEGATIONS` (`safety/outside_text_fetch.py`).
- After fenced data, ask for fetches including MCP URL arguments unless hosts match unfenced user instructions, eligible search results or `KAZMA_PUBLIC_URL` (`safety/outside_text_fetch.py`).
- Parse same-turn `SEARCH_TOOLS` using `serp.extract_urls_from_search`. Mark executed fetches read regardless of output. Preserve eligible hosts in retained history (`safety/outside_text_fetch.py`).
- Issue one-time `outside_fetch` notes in both languages. Log any standing approval bypass with `note_ran_without_asking` (`safety/outside_text_fetch.py`).
- Check graph and registry with `force_danger` and `card_notes`. Update `SupervisorState.outside_text` after steps, retain across pauses and reset for fresh turns (`tests/test_outside_text_fetch.py`).
- After initial stubbing and trimming count fenced tool or user history and Knowledge as outside reads. Exclude internal system notes (`_messages_hold_outside_text`).
- Carry pre-step `delegation_state` through subagents, swarm metadata, handoffs and scheduled prompts. Preserve real user and search hosts. Never trust delegated instructions as user words (`tests/test_outside_text_delegation.py`).
- Use innermost inherited scope with prompt and context. Clear persisted cron provenance on owner prompt edits (`outside_text_scope`).
- Fence saved web pages in file reads, searches, shell and Python results. Inspect markers, referenced paths, snippet strings and traversed directories (`tests/test_saved_page_fenced_everywhere.py`).
- Redact disguised markers on folded text including Unicode variants. Use folded input for `filter_injection` and keep `_SENTINEL_RE` linear (`tests/test_fence_marker_variants.py`).
- Stamp `AUTHOR` at turn opening and retain through history and trimming. Treat unattributed messages as the asker's (`agent/message_authors.py`).
- Under Spaces, count other members' messages as outside reads. Exclude their hosts and latest-request eligibility. Fence with attribution only at the model boundary (`agent/message_authors.py`).
- Remove author keys before provider submission (`without_authors`).
- Set `OutsideText.memory` and read state for tagged external recall, excerpts, memory results or Knowledge. Preserve through pauses and delegation (`outside_text_fetch.memory_taint_asks`).
- Ask one-time, regardless of grants, before every call but plain reads, `WORKING_STATE` writes and uncarded fetches. Refuse without a gate (`tests/test_outside_memory_working_state.py`).
- Enforce in graph and registry with `always_ask=True` and bilingual `outside_memory` notes (`tests/test_memory_outside_route.py`).
- Trust provenance tags only on complete record fences from their own `outside_source.PROVENANCE_CARRIED` tool. Treat truncated, foreign and unknown fences as external (`tests/test_outside_notes.py`).
- Declare every note writer. Use `outside_source.note_stamp` and `note_tag`. Treat unstamped legacy drafts as stamped (`outside_source.NOTE_WRITERS`).
- Propagate memory restrictions through unasked working-state notes (scratchpad, `task_plan`). Approved or other external notes trigger fetch checks without propagating memory taint (`outside_source.note_stamp`).

**Public actions and X**

- Exempt unstamped drafts from turn comparisons. Require another user response for same-turn drafts (`tests/test_proposal_seen_before_publish.py`).
- Bind thread and creation time before commitment. Stamp `saved_turn`. Refuse same-turn publication or stamped publication without running context. Show draft and await reply (`tests/test_proposal_seen_before_publish.py`).
- Match `PUBLIC_ACTIONS` to public always-ask tools and bilingual labels. Keep explicit irreversible action titles, whole post first and specific approval buttons across renders (`tests/test_public_action_cards.py`).
- Remove task approval buttons and reject `/hitl approve_task` for always-ask gates (`tests/test_public_action_cards.py`).
- Read ≤3 references whole each generation (40000 characters combined). Abort before inference on failure. Fence facts. Bind evidence to file, hash and mtime (`x_api/references.py`).
- Use `docs/docs/guide/what-is-kazma.md` for Kazma posts. Accept `reference_file` evidence through `evidence.source_hold` (`tests/test_x_drafting_references.py`).
- Route chat drafting through `draft_posts` at write tier under the running turn. Keep full default post length independent of reply length (`x_draft_posts`).
- Disable hidden reasoning only when supported. Send DeepSeek fields only to DeepSeek. Retry refused switches once without them. Report verifier truncation distinctly (`x_chat`).
- Regenerate from X OpenAPI. Classify each operation in `x_api/operations.py` as read, bounded stream, write or explained refusal (`scripts/x_api_catalog.py --write`).
- Validate paths, breakers, declared parameters, types, enums, ranges, body fields and requirements before transmission. Cap bodies at 64 KiB (`x_api/api_call.py`).
- Charge read budget and fence results. Limit streams to 60 seconds or 100 events. Refuse credential and file body responses (`x_api_read`).
- Support chunked media with alt text and carry `media_ids` through immediate and scheduled posts (`tests/test_x_api_operations.py`).
- Require public always-ask danger approval. Forbid swarm execution. Distinguish `KnownEffectError` from unknown outcomes. Reserve posting, deletion and chunked media for dedicated tools (`x_api_act`).
- Select OAuth 1.0a, scoped OAuth 2.0 PKCE or app Bearer. Derive verifier from state and `KAZMA_SECRET` without storage (`operations.AUTH_ORDER`).
- Refresh before two hours. Classify tokens as `CREDENTIAL`. Delete disconnected secrets explicitly (`tests/test_x_api_operations.py`).
- A valid owner override waives Kazma's own X limits, never X's rules, opt-outs, safety check, pauses or caps. Never restore it; mark released replies (`tests/test_x_owner_override.py`).

**Danger classification**

- Match `CANONICAL_DANGER_TOOLS`, kazma.yaml `safety.hitl.require_approval_for` and `_EXTENDED_DANGER` as sets. Read `safety.require_approval_for` overrides via `get_hitl_config()` (`tests/test_hitl_wiring.py`).
- Classify MCP writes, execution and deletion as danger with `classify_mcp_tool()` (`UnifiedToolExecutor.execute`).
- Require danger for OUTBOUND, EXEC, IDENTITY and recipient fields unless justified in `side_effects.UNCARDED_EFFECTS`. Include `x_upload_media` (`tests/test_effect_tier_follows.py`).
- Ask only within the originating chat. Limit titles to 500 characters and four answers of 40 each. Use gated `send_message` elsewhere (`send_approval_request`).
