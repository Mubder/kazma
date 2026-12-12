<!-- AGENTS.md, piece 30-gate-registry. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 30. HITL Gate Registry (`kazma_core/safety/hitl_gates.py`) — one gate, one row, one truth

Born from the 2026-09-01 chat-card incident chain (ghost cards, pre-approved
stamps, second question hidden on the dashboard). Plan SoT:
`docs/plans/HITL_GATE_REGISTRY_PLAN.md`. Every HITL approval across ALL FOUR
mechanisms (graph interrupt, swarm bus, pipeline checkpoints, semantic cards)
is one row in `kazma-data/hitl_gates.db` with a strict CAS state machine:
`pending → claimed → resuming → settled` (+ `timeout`/`superseded`/`error`).
Kill-switch `KAZMA_GATE_REGISTRY=0` degrades to a **thin execution
fallback**: a live checkpoint interrupt is pending (live card), never an
inferred Approved stamp. That is not a second decision author.

**A. Decision truth vs execution truth (the split is load-bearing).**
The registry owns the DECISION (was this gate answered, by whom); the
LangGraph checkpoint owns EXECUTION (is the graph actually paused). Readers
consult the registry (`hitl_thread_status`, `close_turn`,
`/api/pending-approvals`, chat.js `_serverGateViews` while
`_serverGatesAuth`). Paused + no covering
row is an **unregistered pending gate**: backfill from the snapshot and
keep the turn open — never treat absence as "no question". Auto-deny
uses the registry for *which* is pending and the checkpoint for *how*
(stale row must not resume nothing).

**B. Every transition is a single CAS UPDATE.** Zero rows affected ⇒
`TransitionConflict` carrying the row's actual state — that IS the 409 body.
Idempotent same-decision re-claim returns the row (200 semantics). `pending`
is the ONLY state a card renders live buttons for; the client never infers a
claim.

**B2. A decision names its gate, and the server checks.** `/api/approve`
verifies the body's `interrupt_id` against the registry BEFORE resuming
(`_gate_not_pending`, `routes_direct/misc.py`). Only a `pending` row may
be resumed; `claimed`/`resuming`/terminal answer 409 `not_pending` with
the server's actual view, and a row owned by another thread answers 409
`foreign`. The route resumes only a LIVE approval interrupt
(`_live_hitl_interrupt`: a checkpoint with a next step and no interrupt is
not paused, 409), keyed by that interrupt's id, and a gate the registry
knows that is not the live interrupt answers 409 (`gate_names_interrupt`);
the gate-less "security resume" fallback is gone on the web and the
gateway (2026-10-14, Time Travel audit TT-02: after a restore wrote a
mid-turn step, a still-live card resumed it and ran a call the human had
denied). **No id, no approve** (2026-12): an Approve that names no card
answered whatever card was live, so a retry from a TUI, a script or a lost
200 approved the next card, one nobody had read. The route answers 409
`names_no_card` (catalog `chat.approve_names_no_card`, EN/AR) before
anything is claimed -- its bus-bridge branch too, which decided the
thread's first pending bridge gate whatever the body named and now decides
only the gate named (`_decide_bridge_gate`), and its MCP sampling branch,
whose requests now carry an id (`spec_client.resolve_sampling_hitl`) -- and a chat app's typed `/hitl approve` naming no card
is refused (`gateway.hitl.approve_names_no_card`,
`hitl._approves_no_named_card`); a Deny may still name none. Gate:
`tests/test_no_card_no_approve.py`. An id the registry has no row for can
still reach the live interrupt
for legacy dashboard/TUI/platform clients, but execution now requires
`record_gate_decision(..., require_durable=True)` (2026-10-05). It backfills
the verified gate, strictly claims it once and records resuming before any
projection or drive. Registry off/unreadable answers 503 and stays paused;
a repeated identical claim answers 409. Legacy `claim_gate` idempotency is
retained only for projection callers (`allow_reclaim=True`). **Why (2026-09-20,
`tests/e2e/test_unified_turn_concurrency.py`):** the route's only test
was "is this THREAD paused". A resume pauses again at the next gate, so
a retried Approve — a double-click, a lost 200, a stale tab — decided
the question the human had never seen (approved `file_write`, authorized
`shell_exec`). The 409 translates registry words into client words:
`claimed`/`resuming` leave as `inflight`, because chat.js converges on
that and paints an ERROR on anything else.

**B2b. An answered card decides the calls it showed** (2026-12). A resume
runs the tool worker's step again from its start; the step classified its
calls again first, so a standing approval made while the card waited --
`/yolo` in that chat, an "allow this tool" answer, a grant for a call the
answer left out (`approved_ids`) -- moved the call to the ones that run
unasked, `interrupt()` was never reached, and a Deny or the watchdog's
expiry was never read: the call ran and the record said `denied`/`timeout`.
Now every security resume names the card's calls (`commitment.resume`
`card_calls`, from the live payload), and the step reads the waiting answer
before any classification (`graph_tool_worker._card_answer`, LangGraph's
resume value at the step's next interrupt index, counted past the semantic
gate's): those calls are decided by it, the YOLO re-check never answers it,
and a call that asks now but was not on the card is refused, never approved
unseen (`_not_on_the_card`). An answer that names no calls binds every call
the floor cards. "Allow this tool" grants only the approved calls' tools.
Gate: `tests/test_answered_card_decides_its_calls.py` (a real graph; YOLO,
a tool grant and a left-out call while the card waits; Deny, expiry and
Approve; the step without the binding as the control; every resume built
from a card's payload and every interrupt before the card counted, from the
source, with planted controls).

**B3. A click on a pending card waits for the segment that showed it**
(2026-10-01). A segment journals its approval card and THEN finishes (the
turn's totals, the reply's save); until its task ends the thread counts as
running, and the route refused an Approve sent in that window as "no longer
pending" over a gate that was pending -- the button did nothing. When the
registry has the named gate on record as `pending` (`gate_is_pending`, the
positive question `gate_not_pending` does not answer), the route waits for
that task (`_await_segment_tail`, 10 s), checks the gate again and resumes;
no id, no row or a timeout keeps the old refusal. The lifecycle job caught
it once the route's own checks became faster than that tail.
`test_an_approve_sent_as_the_card_appears_is_taken` holds the tail open for
a second (negative control: the same turn without the wait is refused).

**C. Two-id rule.** `register_gate` is idempotent on both `gate_id`
(LangGraph `intr.id` preferred) and `alias_id` (the deterministic
`make_gate_id` hash) — one pause can never mint two cards. A terminal row
under a HASH id does not eat a NEW ask for the same tool+args (fresh row,
uniquified suffix); a native-id repeat returns the terminal row.

**C2. A row keeps no credential** (2026-11-11). `register_gate` is the one
writer of a row's call (`_record_view`): `args_json` as an approval card
shows it (`security.approval_args`), `payload_json` with every call's
arguments masked (`redacted_gate_payload`), `message` through `redact_text`,
and `args_digest` = `arguments_digest` of the REAL arguments -- the swarm
card's footer and the Swarm page's `describe` show it. A writer passes the
whole real JSON (a text cut before masking no longer parses, and its secrets
stay); the row is bounded after. Twins are matched by `args_digest`, never by
the stored text (two calls differing only in a hidden secret are two calls),
and only between graph rows (the one mechanism registered twice). Rows an
older build wrote are masked once at schema open (`_redact_stored_rows`,
digest from what they held). Execution never reads the row (A). Gate:
`tests/test_gate_records_keep_no_credentials.py` (every `GateRow(` writer
driven with a planted secret and the raw row read; the old storage and the
text twin rule as controls).

**D. Surfaces render; they never mint.** Gate transitions publish through
`GateEvents` into the EXISTING turn journal (`hitl` parts of the same
TurnDocument) — never a parallel event stream. Writer sites: SSE post-stream
scan (primary register, has `intr.id`), `/api/approve` (claim + resuming),
drive terminal (`settle_thread_gates` — settles claimed/resuming, NEVER
pending: a second live question keeps the turn open), gateway pause/resume
(`gate_claimed_for_thread` — platform cards are per-thread), swarm
`safety.check()` (register→bus→claim+settle), pipeline
`checkpoint_manager._gate_register_pipeline`/`_gate_settle_pipeline`.

**D2. A decision has ONE writer:** `kazma_ui/hitl_decision.record_gate_decision`
-- transcript part stamp, registry CAS, THEN the journal `hitl` frame (the
broker stamps the frame's view from the registry; emit-before-CAS painted "No
longer pending", 2026-09-20). The web approve route, the approval-timeout
watchdog (`decision="timeout"`) and platform buttons all call it (the WS
approve path did too, until the socket's graph client was removed, §31 D). Each used to write its own subset: the watchdog never stamped the
transcript, so an auto-denied card stayed `pending` in the chat forever and
the turn reloaded broken (2026-09-26); platform buttons never told the journal,
so a browser watching the thread never saw the decision. It stamps only a turn
the session already has (a minted id would add an empty bubble). Gate:
`tests/test_gate_decision_recorder.py` (every function that builds a resume
with `approved=` calls it; `kazma ask` and `hitl_supersede` are exempt with
reasons).

**E. Reconciler — every crash window has one behavior.**
Approve-on-missing-row backfills (`created_missing`); `close_turn` settles
pending rows whose checkpoint is NOT paused as `orphaned` (in seconds);
`boot_sweep()` holds interrupted claimed/resuming rows as `error`, preserving
the human's decision and actor. The exclusive runtime owner sweeps with zero
grace at startup, so a fresh claim cannot remain stuck forever. It NEVER
touches pending (the card must survive a restart). `display_gates` includes
error rows to override stale Approved transcript stamps; `live_gates` remains
the lifecycle reader. A terminal registry row for the exact checkpoint
interrupt cannot become pending through the thin fallback. TTL sweep rides
the 15-min commitment GC cadence in `worker_bootstrap.py` (no new scheduler
loop). Metrics: `kazma_hitl_gates_total{state,mechanism}`,
`kazma_hitl_gate_parity_mismatch_total{site}` (must trend to zero),
`kazma_hitl_gate_reconciled_total{action}`.

**A chat that goes away ends its gates through `end_gate`** (2026-11-27,
§52): ONE compare-and-set from exactly the state it read -- `pending` ->
`settled` `not_needed`, `claimed` -> `settled` keeping the person's decision,
`resuming` -> `error` keeping it (the drive was cut; the call may have run).
`settle_gate` tries every live state, so it rewrote an Approve that landed
between the read and the write. Only the chat's own mechanisms (`graph`,
`semantic`). Gate: `tests/test_chat_gone_ends_runs.py` (claimed and resuming
through the delete route; the race; two ends at once).
**And no call runs for a chat that is gone; the record says what became of
it** (the review of ec538d779, 2026-11-27). An Approve that won the race ran
its call on the deleted chat (the end read `pending`, the claim landed, the
end's write missed; or the delete landed between the decision and its drive),
and a claimed gate the end took was `settled`/`approve` though its call never
ran. Now: (1) every drive that carries out a recorded decision -- the approve
route, the approval watchdog, a chat app's button (`_drive_decision`) -- asks
`chat_runs_end.begin_drive` AND registers the drive as the thread's running
turn (`register_turn`) in one step, no await between; an end marks its thread
going away and takes each gate's token (`_take`, keyed by the registry's own
gate id: an alias is a hash the next identical question shares, so deciders
pass `real_gate_id`) before its write. One lock decides each gate, so either
the drive started first (the end finds it registered and cancels it, on
every path; the row is `error`, fate `cut`: it may have run) or the end did
(no drive starts, the decider answers 409 `chat_gone` with the catalog's
`chat.decision_chat_gone` / tells the chat, stamps its card `settled`
(`settle_refused_card`: the decision's own stamp may be the card's last word
when the end had no reply turn to stamp by), and the call is recorded as not
run). A chat app's drive registered only inside `invoke_turn`, after the
checkpoint read and two hops: a delete in between found nothing to cancel
and the call ran (review of e916a8f96, M1). Each end also leaves the thread
an "ended at" mark (`drive_clock`): a decision recorded before an end
finished never drives after it, even when the TTL sweep moved its gate out
of the live states before the end read them (L1). (2) the end reads a gate
again when a person's answer moved it meanwhile and ends it from there
(`_end_one`); (3) `end_gate` keeps the person's decision and actor, writes
`ended_reason` (why the chat went away, a column added by
`add_missing_columns`) and words the row per decision in English and Arabic
(`hitl_gates.chat_gone_fate`: `not_needed`, `not_run`, `cut`, `denied`,
`expired`; catalog `runs.gate_fate.<fate>`, which never names the cause:
`runs.ended.<reason>` says it beside it): only a driven approval is an
`error`; an ended Deny or expiry is `settled` -- it was never a failed
resume. Readers ask `ended_fate`: the daily digest counts `not_run` / `cut`
apart from approvals (never `approve` for a call that did not run), a denial
as a denial and an expiry as an expiry; a chat app's late tap is told what
became of the call; the chat page shows the 409's words and paints the card
settled, and the Dashboard's approvals panel says them too (its card's status
and a toast; it said nothing and dropped the card, 2026-12-06).
Gates: `tests/test_chat_gone_race_lows.py` -- the real approve route
with the delete in the step before its drive and with an archive between the
claim and the stamp, the chat app's real drive with the delete in its
checkpoint read, the Approve landing inside the end for every way a chat goes
away (the old one-write end as the control), an expiry before the end, the
alias token; every `begin_drive` held to a `register_turn` in its step and
every function that records a decision and starts its drive held to
`begin_drive` (or a helper that asks it) first, enumerated from the source
(planted controls: no token, an await between, a register after an await);
a gone chat's gates ending only through `end_gate` (planted control).
`tests/test_chat_gone_race_matrix.py` -- the review's seeded race matrix: 36
cases (delete from a thread or the loop, archive x web or chat app x approve,
deny or expiry x with or without the TTL sweep), `KAZMA_RACE_RUNS` runs each,
and the late-register chat app as its control. `/abort` (Stop) still settles
every live gate `aborted`, overwriting a person's decision: Stop is no chat
going away, and it is declared there.

**A chat app's approval words are the catalog's, in the reader's language**
(2026-12-06, the race review's Low; its review's M1, M2): the card, its
buttons, a late tap, a refused press, the chat gone, an expiry -- everything
`agent_handler/hitl.py` sends, and every word of the adapters' approval
builders and press answers -- come from `gateway.hitl.*` and
`gateway.press.*` (`i18n/catalog/chat_app_approvals.py`) and the web card's
own keys (`chat.decision_chat_gone`, `chat.hitl_public_<tool>`,
`runs.gate_fate.<fate>`) through `kazma_gateway/approval_words.py`. The card
and what reaches the asker's chat are in the card's `card_lang`; a press by
someone else (an approver, a member the card refuses) in the presser's own
account language (`hitl._presser_language`, `spaces.account_language`); no
language known: both, Arabic first, each language its own line (the gate
row's two-language message too). A button holds one language, and an
adapter's own answer to a press (Telegram's pop-up, the admin refusal) is in
the install's: neither knows the reader. They were English for everyone. A
server text in two languages is drawn a line per block, each taking its own
direction (`hitl_approval.js` `linesHtml`; UI 1). Gates:
`tests/test_chat_app_approval_words.py` -- no English word, a sentence or a
lone capitalised one, in `hitl.py` or the adapters' approval and press
functions outside the catalog; every key named in both languages; every
worded helper called with its language (each with a planted control);
`tests/js/test_hitl_approval_chat_gone.js`.

**E2. An approval that expires is said for what it is, in the chat it was
asked in** (2026-10-18). Live on Telegram: the watchdog auto-denied a
`file_apply_patch` card nobody had answered in 300 s; the model read "denied by
user", asked for `send_file`, and that card and the turn's answer went to the
web journal only (`_drive_graph_to_journal`): never seen, it expired too, and
the owner was told twice that they had refused. Twelve minutes later a tap on
the first card answered "Already handled -- this approval was applied
earlier". Now: (1) the tool worker gives a timed-out answer (`timed_out` in the
resume) its own result -- "expired unanswered ... the user did not decide",
the watchdog's instruction, outcome `terminal` (`_denied_result`); (2) a chat
app's turn (the checkpoint's `_gateway` routing: platform and
`delivery_target`, never the session store) is resumed by the gateway
(`hitl_timeout.register_chat_app_resumer`, registered by
`create_graph_handler`; `agent_handler.hitl.make_timeout_resumer`) under its
thread lock, and the chat gets a notice, the answer and any next card through
the same `_run_resume` / `_deliver_resume` a tap uses; a turn with no address
stays in the journal; (3) a late tap reads the card's own gate
(`_decided_card_message`): expired, denied, or the approve path. Gate:
`tests/test_approval_timeout_reaches_the_chat.py` (each with its control). **After an approval the chat gets what the resume
added** (`hitl._new_assistant_text`, 2026-10-20): the newest assistant text of
the running turn that the turn had not said before the resume. "The latest
assistant text" over the whole history re-sent the previous turn's failure
after every approval of a step that only called tools.
`tests/test_resume_sends_only_new_text.py` (the old search as the control).

**F. Honesty limits.** `hitl_gates.db` is single-process truth (like the
turn journal) — no multi-replica claims; a Postgres backend goes next to §21
when needed. The registry cannot stop the model narrating while paused —
that is handled by close_turn keeping the turn open on any pending row.

**G. Graph tool receipts (2026-10-06).** `agent/effect_journal.py` reserves a
mutating call before dispatch and commits its result before the graph's next
checkpoint, on `tool_effects.db` (WAL, synchronous FULL; carried in migration
bundles and on the complete state volume). Identity binds tenant, thread,
turn timestamp, iteration, provider call ID and tool; the request hash also
binds arguments and workspace. A completed replay returns the recorded result;
a started receipt, timeout or result-commit failure stops the turn with an
honest assistant warning and no synthesis. **That warning is a plain answer
in the person's language** (2026-12; live 30 Nov a blocked browser fetch
ended a turn on the record's English note alone): every `EffectUncertain`
names its cause (`kind`, `effect_journal.OUTCOME_KINDS`: `withheld` -- not
dispatched, nothing done -- or `replay`, `recorded`, `dispatch`, `receipt`,
`reported`, `timeout`) and its call (`for_call`), and the turn or task ends
on `agent.unknown_outcome.unknown_outcome_answer`: what was tried (the tool,
its target as a card shows it), the tool's own safe reason when it gave one,
that it may or may not have happened and was not run again, how to check (by
the tool's effect: a file, a send, a command, an account, a schedule, a
setting, memory, started work) and that the person may ask again -- catalog
`task.unknown_outcome.*`, EN/AR, `language_lock.in_their_language`. The tool
message keeps the note ("must not be repeated") for the record. Paths: the
chat tool worker (`_exec_one`: web and chat apps deliver its last message)
and the swarm's in-process worker (the task's error, `retry_safe` False);
the IDE and the GitHub follow receipts are declared. Gate:
`tests/test_unknown_outcome_answer.py` (EN and AR; every raise names a cause
and every handler answers through the one builder, re-raises naming its call
or is declared, each with a planted control). **Every answer that says an
outcome is not known says how to check it** (2026-12): the long task's
question after a restart (`task.effect_uncertain`, the step's
`unknown_outcome.check_line`) and a call whose chat went away after it
started (`runs.gate_fate.cut`: Running work, the gate's record, a chat
app's late press, all through `runs.text.gate_fate_word` and
`unknown_outcome.step_check`, the call named). Gate:
`tests/test_unknown_outcome_says_how_to_check.py` reads the catalog -- an
entry whose words say an outcome is not known says how to check in its own
words in both languages, is read only by code that composes the helper's
line (never by a page script), or is declared with why. Never reset an unknown receipt
or enable whole-agent retries on this basis. An unknown receipt of an
idempotent act whose state can be read (GitHub follow and unfollow) is
settled only by reading the target's state, never by sending again blind,
and only by a read sent after the receipt was read: a GET answered before
another process's PUT landed is not evidence about it (2026-12-01,
`safety/github_follow.py`). The in-flight bound is built from the timeout
the write passes, and one login takes one call at a time in a process,
follow and unfollow together, on any loop (a thread lock).
Reads are not cached. Legacy
states without thread/turn scope have no graph receipt. Direct IDE tool calls
and in-process swarm tool loops now use the same receipt engine. The IDE HTTP
boundary binds an `Idempotency-Key` to principal, tenant, payload and captured
workspace; its saved response never dispatches or opens another gate. The browser
retains unresolved IDs in session storage across reload, without storing payloads.
Unkeyed clients receive a generated ID but cannot recover a lost response without
having retained their own key. `tests/test_execution_recovery_scope.py` covers
concurrent requests, changed payload/workspace, denied gates and failed writes.
`tests/test_effect_journal.py`
includes real child-process death, concurrent admission and visible warnings.

`LocalToolRegistry.execute` retries only classified reads. Mutating and unknown
tools have one invocation attempt; a failure after invocation carries
`effect_uncertain=True`, which the journal persists and holds on replay.
Argument validation before invocation is still correctable. Do not turn a
post-invocation error into a retryable ordinary result.
**A refusal before anything ran is not uncertain** (2026-10-18,
`agent/tool_refusal.RefusedBeforeEffect`): a tool raises it only before it
writes, sends or starts anything, and the registry answers it as an ordinary
`Error:` result (`exc.content()`; a JSON `{"ok": false}` answer stays as it
is). Live, two turns in a row on Telegram: an approved `shell_exec` refused by
the host-shell policy, then an approved `browser_navigate` this host cannot
launch, each recorded "effects unknown; must not be repeated" and the turn
failed. **Every tool that is not read-only refuses this way**:
`tests/test_tools_refuse_before_effect.py` reads each one's own body (and the
helper it hands the work to, `DELEGATES`) and fails on an error it RETURNS
outside an exception handler -- an `"Error..."`/`"Safety:"` text, a refusal a
helper built (`denied`, `refusal`...), `{"ok": false}`, or the answer of one of
its module's own helpers that returns one, followed to any depth (2026-10-31:
`generate_docx` returned `_output(...)`, whose "Error:" the name-only rule
missed) -- and on a
`raise RefusedBeforeEffect` that the tool's own `except Exception` would turn
back into a returned error (pass it through with `except RefusedBeforeEffect:
raise`). **A limit that refuses before anything is written is a refusal too,
even when it is caught in a handler** (the many-spaces soak S4-09,
2026-12-04: `schedule_task` at the per-space job cap returned the
scheduler's `CronLimitError` as `{"ok": false}`, and the turn ended "effects
unknown"). `tests/test_limit_refusals_keep_the_turn.py` declares every
exception a limit refuses with (`LIMIT_REFUSALS`, read from the source by
name: "before" anything is written, or why it comes after) and fails on
every place a tool that changes something, or its delegate, reaches a
function that raises a "before" one -- directly, through a function of its
own, through a function it imports by name (read on its own source, three
calls deep: `knowledge_ingest_url` -> `ingest_url` -> `_ensure_library`, the
review's sibling), or through a helper that turns one into another
exception (`share_file`'s `ValueError`, followed as the new exception) --
and returns it from a handler or lets it leave the tool. A pair the read
cannot judge from names is declared with why (`ADMITTED`: `ingest_site` is
handed the admission) and fails the gate once it is no longer met; the old
`schedule_task`, `knowledge_create_library`, `knowledge_ingest_site`,
`knowledge_ingest_url` and `send_file` shapes, planted, are its controls. An error returned from a handler (the action raised) stays uncertain;
one known to come after the action (`send_file`'s "was not sent") is marked
`effect_unknown(...)`. A patch set whose failed hunk was rolled back checks
it: every file hashed as it was before the set is a `KnownEffectError` ("No
file was changed"); only a file the restore did not bring back stays unknown
(2026-10-31: one letter of 19 replace-all patches did not occur, the
checkpoint put the paper back, and the turn failed "effects unknown"). A typed refusal raised
from inside an action counts too: the browser's launch refusal is
`web_acquire.result.BrowserLaunchRefused` (an `AcquisitionError`, rebuilt
whole by Playwright's `type(error)(message)`). A test that calls a tool
directly reads its answer through `tests/_tool_answer.answer`. **A failure
whose effect the tool knows, where a repeat duplicates nothing anyone sees,**
raises `tool_refusal.KnownEffectError` (a `RefusedBeforeEffect`: the registry
answers it as an ordinary error). `generate_pdf`'s check that the requested
text reached the PDF names the incomplete file and asks for a new call;
returned as `effect_unknown` it failed the turn and forbade the retry it asked
for (live 2026-10-20). Every document tool's failed operation is one too
(`document_generator._output`, `document_processor._artifact_output`): the
operation deletes its export, so nothing was written, and the message says to
call again later when the service is down (retryable) or to change the request;
live 2026-10-31 a broker outage ended a `generate_docx` turn as "effects
unknown, must not be repeated". The check also compared table cells raw against
punctuation-free text, so every table with "°C" or "Jun – Sep" failed; cells
and text are normalized alike now (`tests/test_pdf_verification.py`). Never
for a send, a post or a payment. **And a call that cannot run gets no card**: `safety/call_preflight.call_refusal` (shell:
`shell_preflight.shell_refusal`, the policy then an empty command or a shell
metacharacter; the browser tools and `computer_use`:
`browser_isolation.launch_refusal`, the strict network mode's own decision,
off the loop) is asked by the chat tool worker before the commitment gate
(`_refuse_unrunnable_calls`, `outcome="policy"`, the turn goes on) and by the
registry before the swarm bus. The cards had said "BLOCKED: host shell is
disabled" and asked to approve a navigation Windows refuses. The X tools that
publish, delete or book (`X_PUBLISH_TOOLS`) ask `x_api.policy.publishing_refusal`
there (live 2026-11-25: an approved `x_post` while publishing was paused after
a restore), and one that certainly did not happen -- `not_sent`, `rejected`,
`not_on_x`, a booking not made -- is raised as `RefusedBeforeEffect` with its
reason; an unknown outcome stays a failure (`tests/test_x_refused_says_why.py`,
which enumerates the X tools that ask). Gates:
`tests/test_shell_refused_before_card.py`, `tests/test_browser_refused_before_card.py`
(the live URL; the old browser tools give exactly the live `effect_uncertain`;
a launchable or runnable call still gets its card). So does a call whose
arguments the output limit cut off (`_refuse_unrunnable_calls(truncated=)`:
the response ended at max_tokens and the arguments are `{"raw": ...}` or
empty): live 2026-10-31 the owner was asked to approve half a JSON object
that the worker then skipped (`tests/test_truncated_tool_call.py`).
`dispatch_effects` tracks actual local/MCP mutator invocation across the worker
retry boundary, after validation and HITL. An unsuccessful dispatch after such
an invocation carries `retry_safe=False`; keep it on `WorkerResult` through
serialization and stop both retry and fallback chains.
Handoff failures retain earlier invocation evidence on every failed result,
including missing targets, so selecting the chain's final result cannot reopen
task-level fallback. IDE rate admission runs before receipt admission and once
per HTTP request; throttled requests retain HTTP 429 and can retry after expiry.
In-process workers stop
uncertain tool loops with an empty output and no synthesis. This does not qualify
whole-agent Temporal retries or custom workers' external effects outside the tool
registry. Completed effects and unknown effects both make whole-worker replay
unsafe; a successful tool receipt alone does not prove the next worker safe.
`UnifiedToolExecutor` carries the same uncertainty for a failed MCP mutator
dispatch, preserving the original failure through output hooks. Read errors
remain correctable. This does not make the external server transactional.

**A refusal counts on its own allowance, never as tool death** (2026-11-05,
plan D1). Every error the registry and `UnifiedToolExecutor` return before the
tool ran -- unknown or switched-off tool, a hook, commitment, permission or
division refusal, a preflight or approval refusal, missing arguments,
`RefusedBeforeEffect`, a read that answered with an error -- carries
`refused: True`, and `classify_tool_result` makes it `REFUSED` (a
policy-worded one keeps its class; `effect_uncertain` always wins). The
hard breaker neither counts nor resets on it; `update_breaker` counts refused
rounds apart (`REFUSAL_ALLOWANCE` = 6, reset by a success), and the same call
refused twice (`tool_signature`, kept in `SupervisorState.refused_signatures`)
ends the turn at once with the refusal and a stop note, so the model tells the
user what is missing. Live 2026-11-04 three wrong-path refusals ended a
research turn as tool death. The chat tool worker and the swarm worker use
the same breaker. Gate: `tests/test_refusals_stay_correctable.py` (every error
dict either executor builds carries `refused` or is declared post-invocation;
the unmarked results as the negative control).

Tests: `tests/test_hitl_gates.py`, `test_hitl_gate_bridge.py`,
`test_hitl_gate_read_cutover.py`, `test_hitl_gate_swarm_pipeline.py`,
`test_hitl_gate_reconciler.py`.

**Collision recipes** (also in `docs/audits/AUDIT_DEEP_2026-09-01_EXEC.md` —
keep both in sync):

1. **T-4 / `chat.js`:** scrub stays inside `renderTurn`. No second painter.
2. **H-8 / `tool_registry.execute`:** apply `rewritten_args`; `clarify`/`confirm`
   fail closed (“run from chat”). Never mint a second gate row on the web path.
3. **T-2 pipeline timeout:** finalize the task **and** `settle_gate`.
4. **H-9 bus:** `is_danger_tool()` → `approval_floor()` (the `requires_approval()` floor).
5. **H-12 (superseded 2026-10-14):** a bus request has one shared decision
   (`shared_approvals`): the first human Approve or Deny decides, every card
   shows it, timeout/cancel are their own outcomes. Must not retarget web `claim_gate`.

Protected files: `chat.js` (`_paintApprovalGroup`, `_paintHitlSlotCard`,
`renderTurn`, `_hitlAlreadyClaimed`, `_serverGateViews`, `_serverGatesAuth`),
`turn_document.js`,
`turn_runtime.py` (`close_turn`), `hitl_gates.py`, `hitl_status.py`.

**J. Long-task approval wait TTL (2026-12-08, Spec §6).** When
`agent.task_runtime.enabled` is on and a gate is registered for a thread with
an active runtime task (`task_ledgers.task_id != ''`, `task_state` in
`running`/`waiting`), `register_gate` sets the gate's TTL to
`agent.task_runtime.approval_wait_hours` (default 24 hours) instead of the
30-minute default. When that shorter approval timeout elapses,
`hitl_timeout.py` parks the task (`task_state = waiting`,
`waiting_on = {kind: approval, ref: gate_id}`) and sends one paused notice to
the origin chat without denying the card. Only after `approval_wait_hours`
does today's auto-deny expiry run and stop the task (`approval_expired`). With
`agent.task_runtime.enabled` off, the 30-minute TTL and immediate auto-deny
behaviour are unchanged. Gate: `tests/test_long_runs_stage3c_approvals_parking.py`.
A card whose asker may no longer act in its space is never parked (2026-12):
the watchdog closes it on its first pass as a denial nobody pressed
(`record_gate_decision(decision="departed")`, actor `kazma:asker_left`, the
gate ended with `ended_reason` `asker_left`) and stops the task; no person's
answer is carried out on it (section 70 (6) and (7),
`tests/test_departed_cards_close.py`).
The origin chat is written with the task's first save, from the turn that
made it (`task_ledger._first_origin`, from the platform and chat the tool
worker binds; a web task's is `{"platform": "web"}` and tells no chat app):
until 2026-12 it was read by every notice and written by nothing, so no
paused notice, unknown-outcome question or child end note reached a chat
app. Gates: `tests/test_task_notices_reach_their_chat.py` (the real
`task_plan` tool in Telegram, Discord and Slack turns, EN and AR),
`tests/test_task_resume_gates.py` (a task record field read and never
written, with the old origin as the control).


