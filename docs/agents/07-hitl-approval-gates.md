<!-- AGENTS.md, piece 07-hitl-approval-gates. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 7. HITL Approval Gates (3 execution paths + 1 registry — all must stay wired)
There are **three independent HITL execution paths** and **one decision
registry** (§30). Breaking any execution path creates an unattended-danger-tool
gap. Minting a second gate from `LocalToolRegistry.execute` on the web/chat
path (H-8) reopens ghost cards. Decision truth = `hitl_gates.db`; execution
truth = LangGraph checkpoint. Surfaces render; they never infer Approved.

**A. Graph interrupt() — single-agent chat (Web SSE + Telegram/Discord/Slack)**
- `graph_tool_worker.py:tool_worker_node` calls LangGraph `interrupt()` for
  danger tools (wired from `graph_builder.py` closures — do not look for the
  gate body in `graph_builder.py`)
- Gate is active ONLY when `hitl_config` is passed to `build_supervisor_graph()`
- Required build sites: `agent_runner.get_streaming_graph()`, `agent_runner._ensure_graph`,
  and `app.py` startup recompile into `_graph_holder`. Omitting HITL on any site =
  dormant gate on that path.
- Resume: `graph.ainvoke(Command(resume=…), config)` via `POST /api/approve/{thread_id}`
  (SSE — the Web SoT), or gateway `/hitl approve|deny {thread_id}`. The
  WebSocket takes no approvals: it refuses `approve_tool` (§31 D).
- State persists in the checkpointer — paused turns survive restarts
- Gateway approval notification throttles reset at a fresh operator request
  (`graph._handler_body`, before building its new state), never at an approval
  resume. Identical args can represent a new deliberate operation after a
  refusal/expiry; keeping the old three-minute mute created an invisible real
  Telegram gate (2026-10-09). Within-turn duplicate/burst suppression remains.
  Gate: `tests/test_gateway_approval_card_retry.py` (all three transports,
  unchanged throttle as negative control, resume and other-thread isolation).
- Double-gating prevention, for ONE call (Swarm audit SW-S01, 2026-10-14):
  the graph binds `_graph_hitl_gate_ctx` / `_hitl_approved_ctx` to the tool it
  decided about (`safety/call_authority.py`: `call_authority(var, tool)`), and
  that call's first execution consumes it (`claim_call_authority`). Work the
  call starts -- `dispatch_swarm`'s task, a thread, another tool -- finds it
  spent and asks the bus; detached starters run in `detached_context()`. The
  old step-wide booleans travelled through `asyncio.create_task`'s context copy,
  and a swarm worker's `file_write`/`send_message` ran with no card anywhere.
  §30's "decision truth = hitl_gates.db" holds for detached swarm work and the
  bus too: a bus request is a gate row (mechanism `swarm_bus`) with the human
  actor and its own `timeout`/`cancelled` endings.

**B. Swarm bus — `/swarm` + IDE `LocalToolRegistry.execute` path**
- `tool_registry.py:execute()` calls `safety.check()` (async) for danger tools
- `check_sync()` is **fail-closed** (default): blocks danger tools when no real
  bus adapter is present. `allow_headless_danger=True` is the test/dev escape hatch
- Canonical floor, ON by default since audit 2026-09-16 F-5: CANONICAL is always
  unioned into the effective `require_approval_for`, so Settings/YAML cannot
  narrow below it. `KAZMA_HITL_CANONICAL_FLOOR=0` is the warned opt-out. (It
  was an opt-in `=1` from 2026-08-19; docs describing it that way are stale.)
  The drift warning repeats every 15 min either way.
- Bus adapters: `TelegramBusAdapter`, `DiscordBusAdapter`, `SlackBusAdapter`
- App wiring: **one** adapter if only one platform; **`FanOutBusAdapter`** when
  multiple are configured. NullBus = internal-only / fail-closed danger.
- **One request, one decision** (`swarm/shared_approvals.py`, Swarm audit
  Stage 1, 2026-10-14; replaces Wave 6 H-12's tri-state vote). `check()` opens
  the request under a freshly minted id bound to the tool and an arguments hash
  -- never an id from the tool's arguments (SW-S02: one click approved every
  later call carrying that `task_id`). Every platform's card shows every
  argument, bounded and marked when cut (`swarm/approval_card.py`, SW-S03), and
  waits on ONE shared row (`swarm.approval.<id>` in the settings store,
  compare-and-set). The first human decision on any platform decides it -- an
  Approve, or a Deny, which is final (owner decision D7) -- and every card shows
  that outcome (SW-S05). The request's deadline is the only one: `timeout` and
  `cancelled` are outcomes, never a deny (SW-S04). Do not bring back per-adapter
  timers or votes. This is still **not** web `claim_gate`.
- H-9: `is_danger_tool()` is `safety.hitl.approval_floor()`, the floor
  `requires_approval()` uses (SW-S11: it gated only `danger`/`unsafe`, so an
  unclassified tool passed the bus)
- Approval buttons: `shared_approvals.decide_from_button(data, actor=,
  platform=)` from each platform's click handler; no adapter instance is needed,
  and a decision that cannot be recorded is a WARNING with the actor
  (`kazma_swarm_failures_total{site="approval_resolve"}`). The gate row records
  the human who pressed. Gate: `tests/test_swarm_bus_approvals.py`.
- **The Web dashboard answers the same request** (SW-S03, 2026-10-14). Every
  card carries `approval_card.web_link(id)` (`ApprovalRequest.web_link`, shown
  before the code block): `/swarm?approval=<id>` on `KAZMA_PUBLIC_URL`. The
  Swarm page's panel (`swarm_panel/routes_approvals.py`: GET for any signed-in
  user, `POST .../decide` admin) shows `shared_approvals.describe(id)` -- the
  whole call from the gate record, the card's hash, the state -- and decides
  with `resolve(..., platform="web")`. `describe` answers only a `swarm_bus`
  gate: a chat approval is not that page's to show. The id comes from the
  template (`data-approval-id`), never `location.search` (a soft navigation runs
  the script first). A `swarm_bus` gate is never a "twin" of another
  (`hitl_gates._lookup_live_gate`, `_supersede_pending_twins`): two identical
  calls asking at once are two requests; matched as twins, the second's outcome
  was recorded on the first's row. Gates: `tests/test_swarm_approval_page.py`,
  `tests/e2e/test_swarm_approval_panel.py` (EN/AR, reached by soft navigation).

**C. Pipeline checkpoints — swarm PIPELINE tasks** (separate from A and B)
- `engine.py:_handle_pipeline_checkpoint` + `approve_checkpoint`
- Every ending of a task goes through `SwarmEngine._finalize_task`: it saves
  the task, tells the panel, and (`_close_open_checkpoint`) closes a paused
  pipeline's checkpoint — entry, auto-reject timer, gate row. Cancel skipped
  the close and left Approve on cancelled tasks. Code that sets a terminal
  status itself must be declared in `tests/test_swarm_paused_task_endings.py`
  with how it covers those three.
- A pipeline paused before a restart is restored as a PAUSED in-flight task
  (`_active_tasks`, Swarm audit SW-E09: the history is an LRU, and an evicted
  restored pipeline could not be cancelled and came back paused at every boot);
  paused tasks do not count against admission. `reject_checkpoint`
  decides "already finished?" BEFORE the handler runs — the handler marks the
  shared task failed, and judging after it left restored rejects unsaved
  (2026-09-25: four `200`s, still paused at the next boot).

**An always-ask tool takes a one-time approval only** (2026-10-16).
`ALWAYS_HITL_TOOLS` (X writes, and `request_path_access`) are never skipped
by YOLO or a grant, so their card offers Approve once / Deny only: the
interrupt carries `always_ask`
(`graph_tool_worker`; `yolo_allowed` is no marker -- it is also false wherever
YOLO is off for the install), every hop to the page passes it (the SSE frame,
the socket card, the pending-approvals items, the client copies), and the
chat card and the approvals panel drop "Allow tool". The approve route
refuses a `tool` or `yolo` answer for one before anything is claimed or
resumed (409 `one_time_only`, the gate stays pending), and `grant_tool`
never stores one (`hitl_grants.one_time_only`). Live 2026-10-16 an "Allow tool
(session)" click on an x_post card -- beside a tip saying grants cannot skip
the tool -- approved THAT call and published a post the owner read as "it
will still ask me before posting". Gates: `tests/test_always_ask_one_time_only.py`
(the route without the refusal as control), `tests/e2e/test_always_ask_one_time_approval.py`.

**A folder-access request always asks** (2026-11-01, the owner's decision):
on 2026-10-26 a YOLO window let `request_path_access` run with no card (the
daily digest's "ran without asking" found it), and a path grant widens what
every file tool may read or write for the session. It is on
`ALWAYS_HITL_TOOLS` (and `swarm/safety._ALWAYS_HITL_FALLBACK`, the same
list). It is not public: its card keeps the ordinary header and says it asks
every time (chat apps: `gateway.hitl.asks_every_time`; web: `chat.hitl_tip_always`), and
`tests/test_public_action_cards.py` declares it in `NOT_PUBLIC`. **A YOLO
window is not a gate that is off:** `get_hitl_config` gives `enabled: False`
under YOLO and `yolo: True` when the gate is otherwise on, and the tool worker
shows an always-ask tool's card there. It refused every always-ask tool under
YOLO as a disabled gate ("Re-enable safety.hitl.enabled"), X posts too; a gate
the operator turned off still refuses them. Gate:
`tests/test_folder_access_always_asks.py` (the old list and the config without
`yolo` as negative controls).

**A forget by text always asks** (2026-12-02, the recall fixes' review):
`memory_forget_mentions` forgets every memory holding some words, and a
forget is final (§15 I). As a plain danger tool a YOLO window, a task grant
or the card's own "allow for this chat" ran it unseen, and approvals off
ran it. It is on `ALWAYS_HITL_TOOLS` and the swarm's fallback copy, not
public (`NOT_PUBLIC`), and its card stays its asker's: N21 never sends it to
the admin, since it shows what the asker's memories say
(`call_preflight.OWN_MEMORY_ASKS`). Gate:
`tests/test_forget_mentions_always_asks.py` (the old list as control).
Its card is approved only where its forms were shown: every surface renders
the card's notes and says what it showed -- on the web, the receipt the
pending list issued where it delivered them (`kazma_ui.forget_receipt`), never
fingerprints a client names -- and the approve route and the ask resume
refuse one that did not; the approvals panel offers Deny alone (§15 I;
`tests/test_forget_card_every_surface.py`).

**A fetch after outside text asks, narrowly** (2026-11-11, the owner's
decision; `safety/outside_text_fetch.py`, the one decision). `read_url`,
`crawl_site` and `web_search` are read tier, so text a turn read could send
data out in a URL. Once a turn has read outside text -- a tool result inside a
data fence (`prompt_fence.holds_fence`: only the fence helpers write one), or
a user message quoting a fenced document -- a call that fetches a URL
(`FETCH_URL_FIELDS`, an MCP tool's `url`-like argument) asks ONLY when its
host was named neither in the user's latest message (outside its fences; a
swarm task's prompt) nor in a search result of the same turn
(`SEARCH_TOOLS`, read with `serp.extract_urls_from_search`), and is not
`KAZMA_PUBLIC_URL`'s host. An ordinary one-time card; YOLO and standing
grants skip it (`hitl.standing_approval`, said by `note_ran_without_asking`);
its note says why (`card_notes` code `outside_fetch`, `safety/card_notes.py`
`NOTE_TEXT` = catalog `chat.hitl_note_outside_fetch`, EN/AR). Both chokes
ask it: the chat graph's split (`graph_tool_worker`, state in the declared
`SupervisorState.outside_text`, updated after each step, kept across an
approval pause, reset by `initial_supervisor_state` and by the supervisor at
iteration 0) and `LocalToolRegistry.execute` (a swarm dispatch binds
`outside_text_scope` around the worker with its prompt; the registry asks
`SafetyMiddleware.check` with `force_danger` and `card_notes`). A new
fetching tool is declared in
`FETCH_URL_FIELDS` or `NOT_FETCHES`. Gate: `tests/test_outside_text_fetch.py`
(a real graph and scripted model; the graph without the check as the
control).

**A task a turn starts, a page it saved, a page its history keeps**
(2026-11-15, the defensive check before the independent review: a sub-agent's
goal counted as the user's words, so a delegated fetch to an attacker's host
ran with no card). A task started after outside text carries the turn's state
(`delegation_state`): a sub-agent's goal, a swarm task's prompt, a handoff's
task and a scheduled task's stored prompt are the model's words, never the
user's. The task starts read, and only the real user's hosts
(`OutsideText.user_hosts`) and the turn's search hosts count as named. The
chat tool worker binds `turn_scope` (a snapshot from before the step); a swarm
dispatch binds `outside_text_scope(prompt, inherited=, context_text=)`, and
the innermost scope wins. Carriers: `SubAgentManager.spawn`, `dispatch_swarm`
metadata, `HandoffRequest` (via `dispatch_helpers.with_outside_text`), and the
cron column `outside_text` (cleared by a prompt the owner edits on the page).
`DELEGATIONS` names every DELEGATE and SCHEDULE tool. A call that fetched an
address and ran marks the turn read whatever it returned; `READS_OUTSIDE`
names the readers with no address argument. A file Kazma saved from the web
(`research_files.SAVED_FROM_WEB_FIRST_LINES`) comes back fenced from
`file_read` and `file_search`, and from `shell_exec` and `python_exec`
(2026-11-16: `cat`, `grep -r` or a snippet's `open()` returned it raw) when
the output holds a saved page's first line, or a file the command names or a
folder it walks (`shell_paths.read_paths`), or a path a snippet's string
names, is or holds one (`research_files.any_saved_from_web`; gate
`tests/test_saved_page_fenced_everywhere.py`). At iteration 0, after stub and trim, a fenced
tool result or user message in the kept history, or the Knowledge block,
makes the turn read; Kazma's own system notes do not; hosts the kept history
named stay named. Fence markers in disguise (spaced, fullwidth, zero-width,
Unicode dashes, DeepSeek's tokens) are redacted on a folded copy
(`_fold_for_markers`, `_FOLDED_MARKER_RE`), `filter_injection` reads it too,
and `_SENTINEL_RE` is linear. Hosts from search results still count as named
(the owner's call). Gates: `tests/test_outside_text_delegation.py`,
`tests/test_fence_marker_variants.py`, `tests/test_regexes_stay_linear.py`.

**Another member's message is not the asker's own text** (2026-12: in a
shared chat a host one member named was fetched in another member's later
turn with no card). The graph's copy of each user message names its author
(`agent/message_authors.py`, `AUTHOR`, the stored row's key), stamped when
the turn opens (`turn_identity.open_turn`) and kept by the history and the
trim (`turn_input.normalize_history_messages`, the skeleton). In a turn, a
message another member said (`said_by_another`, once Spaces is enforced)
counts as outside text read and names no host
(`_messages_hold_outside_text`, `_history_named_hosts`), is never the
person's latest message (`plan_fence.latest_person_text`), and reaches the
model as attributed, fenced data at the LLM boundary
(`source_grounding.with_source_grounding` -> `others_as_data`; the history
itself is unchanged). A message that names no author (from before, or
Kazma's own prompt) is the asker's. The key never reaches a provider
(`without_authors` in `LLMProvider._chat_payload`). Gate:
`tests/test_shared_chat_authors.py` (a real graph: a host another member
named asks, EN and AR; an all-asker history as the control; every reader of
a user message in `outside_text_fetch` asks who said it, with a planted
control).

**A draft is published only after the user has seen it, on a card that says
it publishes** (2026-10-16, the same incident: "check the metrics" saved a
draft and asked to post it 2 s later, in that turn, and the card was approved
as part of the reading). `safety/commitment/proposals.bind_turn` names the
running turn (thread + `created_at`, the effect journal's turn scope) in
`tool_worker_node` before the commitment gate; `save_proposal` stamps the
draft with it (`saved_turn`); `_resolve_proposal_backed_post` refuses a draft
stamped with the running turn, or stamped with no turn running
(`drafted_this_turn`), telling the model to show the draft (its text is in the
refusal) and post after the user answers. An unstamped draft (a page, an older
build) is not judged. The card names the public action
(`safety/public_actions.PUBLIC_ACTIONS`, catalog `chat.hitl_public_<tool>` and
`_btn`, chat.js `_PUBLIC_ACTION_LABELS`: one list, held to the public ones of `ALWAYS_HITL_TOOLS`):
"Publish to X — public, can't be undone", the post first and whole, **Post now**
-- on the chat card (which keeps that title on every pending render,
`data-pending-title`), the approvals panel and the chat apps, whose keyboards
take `approve_label` and drop "Approve for task" (`task=False`), and whose
`/hitl approve_task` on an always-ask gate approves nothing. Gates:
`tests/test_proposal_seen_before_publish.py`, `tests/test_public_action_cards.py`,
the e2e above (two turns, real graph, browser EN/AR; all fail on the old code).

**X Studio drafts from the operator's reference documents** (2026-10-26,
`x_api/references.py`). `connectors.x.drafting.reference_files` (Settings → X,
up to three text files, 40,000 characters together) are read whole at every
Generate: the drafter gets them fenced as the facts its posts may state, the
fact check as evidence a claim can cite (`evidence.source_hold` accepts
`kind: reference_file`, bound to the file and the hash of the text read, dated
by the file's last change). A file that cannot be read stops the draft before
any model call. For posts about Kazma itself the reference is
`docs/docs/guide/what-is-kazma.md`. Gate: `tests/test_x_drafting_references.py`
(brief-only drafting as the negative control). **Chat drafts through the same
pipeline**: `x_draft_posts` (x-publisher skill, write tier) runs `draft_posts`
and saves under the running turn (`saved_turn`, so never published in it);
product knowledge and `save_proposal`'s description send X post writing there
(`tests/test_x_draft_posts_tool.py`). **A post has its own length**
(`connectors.x.drafting.post_length`, full by default,
`reply_style.with_post_length`; replies keep the reply length;
`tests/test_x_post_length.py`).

**X model calls turn hidden reasoning off** (2026-10-26). `deepseek-flash`
thinks by default and its reasoning counts against `max_tokens`: an X check
given 1,800 tokens got 1,800 reasoning tokens and no answer, reported as
"invalid JSON". `x_chat` passes `reasoning="off"` when the client's
`can_turn_off_reasoning()` is True; `LLMProvider._chat_payload` then sends
DeepSeek's `thinking: {"type": "disabled"}` -- to DeepSeek's own API only
(an unknown field can be refused elsewhere; providers with their own `chat`
never get the argument). A refused switch is retried once without it. A
verifier reply cut off at its limit is `_VerifierCutOff`, never "invalid
JSON". Gate: `tests/test_x_reasoning_off.py`.

**The whole X API, from X's own spec** (2026-11-17; live, asked on WhatsApp
for new followers, the agent opened x.com in the browser).
`x_api/x_api_operations.json` is X's OpenAPI spec reduced
(`scripts/x_api_catalog.py --write`, one operation a line);
`x_api/operations.py` is the one answer to what each is: `read`, `stream` (read at
most 60 s / 100 events), `write`, or `refused` with the reason (posting and
deleting a post go through `x_post` / `x_delete_post` and their drafts and
gate; media upload is `x_upload_media`; an answer that is a credential, a
file body). `x_api/api_call.prepare` checks every call before it is sent:
path values against X's pattern and `_PATH_BREAKERS`, declared query values
only (type, enum, range), declared body fields only, required ones, 64 KiB.
Tools: `x_api_operations` and `x_api_read` (read tier; one read from the X
read budget, the answer fenced), `x_api_act` (danger, `ALWAYS_HITL_TOOLS`, a
public action "Act on X with your account", CRITICAL so no swarm worker
runs it; a refusal from X is `KnownEffectError`, an unknown outcome says so),
`x_upload_media` (chunked, alt text; `media_ids` on `x_post` /
`x_schedule_post`). Three sign-ins (`x_api/auth_tokens.py`, chosen in
`operations.AUTH_ORDER`): the OAuth 1.0a keys, Sign in with X (OAuth 2.0 PKCE,
`x_api/oauth2_sign_in.py`, `/api/x/oauth2/*`; the verifier rebuilt from the
state with `KAZMA_SECRET`, never stored; used only with the scopes the
operation lists; refreshed before its two hours end; its tokens are
`CREDENTIAL` in `settings_restore`) and the app's Bearer token. Settings → X
→ The whole X API. A secret setting is cleared with `delete`, never an empty
write (the store refuses it: X's Disconnect left the four keys in place until
this day). Gate: `tests/test_x_api_operations.py` (every operation
classified, the shipped catalog equal to the script's rendering, hostile path
values, the sign-in end to end with another browser refused, the old
Disconnect's empty write as the control).

**A standing approval holds only as the approvers say, on every gate**
(2026-12). `standing_approval` read the approvers (N4), but the graph's live
config turned the gate off on the YOLO window alone (`get_hitl_config`), its
re-check before a card approved on it, the swarm bus read YOLO and the
grants itself, and the commitment gate's mode read the window too: a window
or grant a person made before the admin gave them approvers kept skipping
their cards on two of three gates. `hitl.yolo_holds` is the one answer for
a YOLO window and `standing_approval` for every standing approval; the
graph, the bus (`_allowed_without_asking`), the MCP gate and the
commitment gate (`authorize._effective_mode`) ask them. Gate:
`tests/test_approvers_hold_on_every_gate.py` (every function that reads a
window or a grant raw is one of the two or declared; a planted reader as
the control).

**A cut command is Deny only from chat; a card shows what it cannot draw**
(2026-12). A chat-app card cut at its budget for a tool that runs a command
or code (`approval_args.deny_only_when_cut`: effect EXEC in
`side_effects`) said "Do NOT approve this from chat" while its Approve
worked. Its card now offers Deny alone and says why
(`gateway.hitl.command_cut`), a press or typed approve on it is refused on
the live card (`_payload_command_cut`, `gateway.hitl.command_cut_refused`),
and the swarm bus never posts such a card (`approval_card.render_arguments`
`complete` False). A character a card would not draw, or would draw in
another order (format characters such as a zero-width space or a
right-to-left override), is shown as `⟨U+XXXX⟩` with a note
(`chat.hitl_hidden_marks`, EN/AR): on the chat-app card
(`approval_args.visible_marks`), the swarm card, the web chat card and the
approvals panel (`KazmaBidi.markHidden`). Measured in Chromium before the
fix: `rm -rf ~/<RLO>txt.sh` drew as `rm -rf ~/hs.txt`. Gates:
`tests/test_cut_command_deny_only.py`, `tests/test_hidden_marks_on_cards.py`,
`tests/js/test_hitl_hidden_marks.js`.

**A standing approval needs a card that asked about a tool** (2026-12).
`tools_to_grant` granted the tool a request named when the card listed none,
and a scheduling question (`semantic_clarify`/`semantic_confirm`) lists
none: its answerer could grant any tool for the chat, around
`KAZMA_ALLOW_YOLO=0`. Now a card that asked about no tool grants nothing,
the approve route answers a scheduling card with scope "once", a chat app's
"approve for task" on one is refused (`gateway.hitl.no_tool_to_grant`), and
"allow this tool" grants only the tools of the calls the answer approved
(`approved_ids`). Gate: `tests/test_grants_name_their_card.py` (every
grant written from a card goes through `tools_to_grant` or is declared).

**Danger tool list SoT (must stay one list):**
- **Canonical:** `kazma_core.safety.hitl.CANONICAL_DANGER_TOOLS`
- **YAML:** `kazma.yaml` `safety.hitl.require_approval_for` (parity-tested by
  `tests/test_agent_skills.py::TestHitlWiring::test_yaml_parity` and
  `tests/test_hitl_wiring.py` — the tests compare SETS; `hitl.py` groups the
  tools thematically while the YAML list is alphabetical. Add a new danger
  tool to BOTH or the tests fail)
- **Settings UI / ConfigStore:** `safety.require_approval_for` — consumed by
  `get_hitl_config()` (runtime override)
- **Swarm bus:** `swarm/safety.py` `_EXTENDED_DANGER` is a materialized copy of
  CANONICAL with identical contents (CANONICAL is a tuple, so it cannot be the
  same object — spawn tools only if on CANONICAL)
- **MCP tools:** `classify_mcp_tool()` name patterns (write/exec/delete → danger).
  Gate is in `UnifiedToolExecutor.execute()`

**The tier follows the effect** (2026-12). `send_approval_request` (write
tier) sent model-written text, its title unbounded, to any chat the model
named, and `x_upload_media` (write tier) sent a workspace file to X: both
profiled OUTBOUND, both with no card, while `send_message` and
`dispatch_notification`, the same send, asked. A tool whose
`side_effects` profile is OUTBOUND, EXEC or IDENTITY
(`side_effects.CARDED_EFFECTS`), or that names a recipient
(`OUTBOUND_TARGET_FIELDS`), is danger tier unless
`side_effects.UNCARDED_EFFECTS` says why not. `x_upload_media` is danger;
`send_approval_request` names no recipient (it asks in the conversation the
turn runs in, its backend that conversation's app; title up to 500
characters, at most four answers of 40) and is declared there. To message
another chat is `send_message`, which asks. Gate:
`tests/test_effect_tier_follows.py` (every profile read; a planted tool and
the old declarations as controls; a real graph and a scripted model calling
the tool after a fenced tool result: the card is raised before the stub
upload, and the question never reaches the chat the page named).

**Diagnosis map (multi-path “X relates to Y”):** `docs/docs/ops/diagnosis-map.md`

**After outside-sourced memory, every effect asks** (2026-12-01, the memory
poisoning fix: a plant in outside text, recalled in a later turn, was acted
on). When a recall note, the past chats' excerpt or a memory tool's result
shows outside-sourced memory (`outside_source.holds_outside_memory`: memory's
own tags), or the Knowledge block is injected (crawled pages from storage:
the review's M7, decided the same way), the turn's `OutsideText.memory` is
set (and `read`), kept across a pause, and carried by `delegation_state` to a
sub-agent, swarm task, handoff or scheduled task. Then
`outside_text_fetch.memory_taint_asks` (the one decision, `MEMORY_TAINT_RULE`):
every call with an effect (`side_effects.is_read_only` false), every tool
whose `TOOL_TIERS` tier is not `read` (a write-tier tool profiled with no
effect still saves something), and every fetch the fetch rule would card,
asks on the human's channel as an always-ask call: YOLO and standing grants
do not skip it, the card takes a one-time approval only, and where no person
can be asked (a gate that is off, a voice or child graph) it is refused with
that reason (`_TAINTED_NO_GATE`). Reads still run. Its note is `card_notes`
code `outside_memory` (catalog `chat.hitl_note_outside_memory`, EN/AR). Both
chokes ask it: the chat graph's split (`_tainted`, `_always_asks`) and
`LocalToolRegistry.execute` (`registry_memory_taint`,
`SafetyMiddleware.check(always_ask=True)`). Gates:
`tests/test_memory_outside_source.py`, `tests/test_memory_outside_route.py`.

**The taint follows the stamp, never "it came from memory"** (2026-12, the
owner's decision of 11 Dec; live 6 Dec: long tasks stopped on cards over the
agent's own clean notes). The stamp read the data fence around Kazma's own
records as outside text: a turn that only read its own memory
(`memory_search` read as a web search, `memory_read`/`memory_list` as
"other") or its drafts (`list_proposals`) was stamped as if it had read a
page, and so were its episode, a `memory_store` note and the past chats'
excerpt of it; every later turn that recalled one asked before every
action. A whole fence of the record a tool of
`outside_source.PROVENANCE_CARRIED` reads back, in that tool's own result,
now counts by the tags it carries (`_outside_parts`, `holds_outside_text`;
the same fence in another tool's result, or cut off, still counts). Every
other fence -- a page, a mail, a sub-agent's or worker's answer, a run's
record, a person's chats -- stays outside text (unknown provenance fails
closed). The other way: a note the agent writes for a later turn is
stamped with what its turn had read (`outside_source.note_stamp`) and shown
with its tag (`note_tag`). Written unasked after recalled outside memory (a
task's plan: `task_plan` stays exempt from asking) it carries
`NOTE_MEMORY_TAG_*`, and every later turn that shows it asks as after the
memory; any other stamped note (a scratchpad finding or a draft written
after a page, or approved on a card after outside memory) carries
`NOTE_TAG_*`: the turn reading it has read outside text (a fetch of an
unnamed address asks), as with a page still in its history, and is not
stamped by it. A draft saved before the stamp reads as stamped. A chat kept
out of memory recalls nothing (§15 I). Every writer of the agent's notes is
declared in `outside_source.NOTE_WRITERS`. Gate:
`tests/test_outside_notes.py` (EN/AR through the real tools and stores;
the writers and the carried fences enumerated from the source, planted
controls).
