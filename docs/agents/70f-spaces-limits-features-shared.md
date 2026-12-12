<!-- AGENTS.md, piece 70f-spaces-limits-features-shared. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
- **A daily spending limit per person (S2-02, 2026-11-22; decision N8).**
  Only where Spaces is enforced: an install that does not enforce it reads
  nothing more (`daily_limits.may_apply`, a check in memory).
  - `kazma_core/spaces/daily_limits.py` is the one rule. A limit is tokens
    always (every call, a model of unknown price too) and dollars where the
    price is known (0: none). Whose: a person's own
    (`identity` `policies[account]["daily_limit"]`), else the limit for
    people (`identity` `defaults["daily_limit"]`), else `SHIPPED_DEFAULT`
    (3,000,000 tokens and $1.00: about 40 ordinary turns, from a median turn
    of 71,830 tokens on the live install's ledger in November 2026); the
    admin has none unless one is set for them (the install's own
    `agent.daily_cost_limit_usd` covers the admin and is unchanged).
  - Counted from the ledger by the person the calls were for
    (`llm_ledger.usage_of`, `asker` and `ts`, index `idx_llm_calls_asker_ts`)
    since the local midnight (`cron.timezone`). A spend that cannot be
    counted (the ledger off or unreadable) refuses: a person's limit is
    never taken as unspent.
  - Asked where a model is called for a person: the supervisor refuses a
    turn at iteration 0 before any model call (`verdict`, off the loop,
    after the install's own check), and `resilient_chat` refuses a call
    outside a turn (`call_refusal`: `LLMError(kind="daily_limit")`, a swarm
    worker's, research's), and so does X Studio's `x_chat`
    (`XDailyLimitReached`, the work held), which also writes each answered
    call to the ledger the limit counts. A turn that started under the limit
    runs to its end; its own token budget bounds how far past.
  - **Past the limit, a turn still runs on the person's own key** (S2-04's
    follow-up, 2026-11-23): the supervisor resolves the client the turn's
    call will go to (`graph_supervisor._turn_client`, the one answer for the
    call and the admission) and lets the turn in when they hold a key of
    their own for its provider (`daily_limits.on_own_key`; a store that
    cannot say is no). In that turn every model call goes on their own
    keys: the state's `own_keys_only`, read by every graph node first
    (`hold_to_own_keys`: LangGraph runs a node in a copy of its caller's
    context, and only turns the rule on, so a sub-agent keeps it), and
    `LLMProvider._person_call` refuses a call that would go on the install's
    key (`LLMError` kind `daily_limit`, worded by `friendly_llm_error`) -- a
    respond synthesis on another provider, a failover. A call outside a turn
    stays refused by `call_refusal`. Gate: `tests/test_member_own_keys.py`
    (a real turn on her own key past her limit, one on the install's
    refused, today's refusal and the failover under the limit as the
    controls; every graph node holds the rule, a planted node as the
    control).
  - **A tool that pays another API with the install's key keeps off it in
    such a turn** (the review of de6874f3f, `kazma_core/spaces/install_paid.py`):
    `generate_image`'s paid backends (`INSTALL_PAID_TOOLS`; asked by name,
    refused before the card by `call_preflight` in the person's language and
    at the call; `auto` and the install's default, `KAZMA_IMAGE_PROVIDER`,
    draw with the keyless pollinations: only a paid backend the call names
    is refused), the acquisition policy's remote providers (Tavily, Jina,
    Firecrawl, the proxy: `AcquisitionPolicy.permits` answers no) and E2B
    (`e2b_enabled`). A Knowledge crawl started in such a turn records the
    rule on its journal row (`own_keys_only`), and every resume binds it
    (`kb_api.resume_job`, `daily_limits.own_keys_scope`): auto-resumed after
    a restart it lost it. A document job's remote parse (LlamaParse,
    Reducto: outside any turn) is refused for a job whose asker is past their
    daily limit (`daily_limits.call_refusal(asker)`, read in the stage's
    thread; `extract_salvage.salvage_audit_scope(remote_refusal=)`), and the
    local reading is kept. `PAID_KEY_READERS` declares every tool-reachable
    module that reads an API key from the environment -- by its literal name,
    or from a table (a read whose name is not a literal, in a module whose
    tuple, list or mapping holds a key's name) -- with how such a turn keeps
    off what it pays; a new one fails `tests/test_install_paid_tools.py` (a
    planted tool and a planted table read as controls; outside such a turn
    every path is as before). **The one
    accepted exception**: the remote embedder (`memory/embedder.py`, when the
    owner chose a remote embedding model) embeds the turn's question for
    recall on the install's key -- it costs very little. Speech in and out
    of a turn (`voice/stt.py`, `voice/tts.py`) is outside the turn and was
    never counted by a daily limit.
  - **Every model call is checked or declared**
    (`tests/test_model_calls_checked.py`): each product `.chat(`,
    `.chat_stream(`, `invoke_llm_chat(`, `ledgered_chat(` and each `.chat`
    handed on is in a function that asks `daily_limits.call_refusal` or
    `verdict`, or is declared with why (in a checked turn; Kazma's own work
    after a turn, not refused until S2-07 but in the ledger since the memory
    plan's finding 6, so counted; the admin's own; a client's own retries). A new model call asks `call_refusal` or is
    declared; a planted direct call and `x_chat` without its check are the
    controls.
  - The admin sets limits on People (`people.set_daily_limit`,
    `set_default_daily_limit`, `PUT /api/people/{account_id}/daily-limit`,
    `PUT /api/people/default-limit`), each change an event of the identity
    store's record; `GET /api/people` gives each person's limit and today's
    spend (counts and money, N11). Deleting a person takes their limit.
  - The precondition of a second account (`daily_limits.precondition`,
    S1-33) holds while the ledger counts and every person but the admin
    resolves to a limit.
  - Gates: `tests/test_person_daily_limit.py` (the real supervisor graph and
    `resilient_chat`; the install-wide sum as the control, the checks taken
    out fail seven), `tests/e2e/test_person_daily_limit_browser.py` (by the
    sidebar, EN/AR).
- **Features per person (S2-11, 2026-11-22; plan 4.8, decision N18).** Only
  where Spaces is enforced: an install that does not enforce it refuses
  nothing and reads nothing.
  - `kazma_core/spaces/features.py` is the one table: each feature's pages,
    routes (`kazma_ui.route_scopes` patterns), tools, chat commands,
    background loops and connected accounts; `ALWAYS_ON` (chat, memory, My
    account, with why) and `INSTALL` (the admin's commands, Kazma's own
    loops) declare the rest. A new page, route, tool, command or loop with
    neither fails `tests/test_feature_grants.py` (planted ones as controls),
    and so does a declaration that names nothing.
  - Who has what (`grants_of`): the admin every feature, Development theirs
    to switch off (N28, the switch `identity.holds_development` reads);
    anyone else N18's (`Feature.new_member`: documents, knowledge, research,
    web, images and voice) plus what the admin turned on
    (`identity` `policies[account]["features"]`). People sets them
    (`people.set_features`, `PUT /api/people/{account_id}/features`), an
    event of the identity record each time. A grant never passes S1-20's
    group rule.
  - Refused at every part: the tenant middleware answers a feature's route
    403 `feature_off` (`route_scopes.features_of_route`: a route's own
    feature and `features.ALSO_NEEDS`'s, one thread with the host check,
    `auth._rules_here`; a page is a page in its language,
    `auth._feature_off_response`) and remembers the page's grants for the
    sidebar (`feature_here`); a socket at its handshake
    (`space_binding.space_for_socket`, close 4403 `feature_off`); the
    command palette and shortcuts offer only what the sidebar shows
    (`search_pages.pageOffered`); tools at the offer and the call through
    `spaces.tools.tool_refusal` (host groups and features together:
    `offered_here`, the registry, the MCP branch, the environment note);
    chat commands (`features.command_refusal`, which reads a command as the
    handlers do: a bot's name and a prefix, and every chat-app handler's
    `_command_claimed`); the intent engine (`features.INTENT_HANDLERS`: a
    decision whose work needs a feature the person lacks is dropped).
    Refusals name the feature as People does (`features.NAMES`, held equal
    to the catalog) in the message's language.
  - **A request for work that is off is said, never stood in for**
    (2026-12-05, live: Research off, Web on, "research the history of
    Muscat's port" -- the intent engine's plan note sent the model to search
    and read by hand, ~800k tokens). `features.INTENT_ACTS` maps the intent
    engine's acts to features; when the person lacks one, the supervisor
    (`_feature_off_decision`) reads the primary act with
    `features.intent_feature_plan`: only work that would really start (deep
    research, an act at or above `EXECUTE_MIN`, the feature's command) is
    said to be off -- first, in the person's language, one quick web search
    offered when Web is on, nothing started; plain research with Web on gets
    "one quick search is fine"; a loose word ("multi-agent", "the bee
    swarm") only loses the plan (review of b8814f3ce, H1: new members were
    told "Swarm is off ... Then stop"). Arabic research asks are found as
    English ones are (`research_policy`, paired, M2). The hints that push
    research -- the R4 route hint, the pipeline and more-sources nudges --
    take a required `research_on` and say nothing without Research (M3;
    every caller is held by `tests/test_feature_off_says_so.py`). People says
    what each switch covers (`settings.feature_means.<id>`, EN and AR, one
    per feature: Web's says Research off alone leaves web lookups on).
    Gate: `tests/test_feature_off_says_so.py` (a real turn; the person with
    the feature and the old supervisor as controls).
  - **Checked where the work is admitted** (the S2-11 review):
    `features.ADMISSIONS` names, per feature, the functions every door to
    its work passes -- research's `research_runtime._frozen`, X's
    `book_x_post` and `x_work_scope`, a document stage, a crawl's every page
    and its resume, a swarm dispatch, a scheduled fire, a feature's socket
    -- and each asks `work_refusal` for the person the work is for (a
    booked post records its `booker`; a crawl its `asker`).
    `features.NO_ADMISSION` says why the rest have none. Work that cannot
    run waits (`FeatureOff`): a booked or legacy X post stays due, a crawl
    stops `interrupted` (`feature_off`) for a Resume, nothing held or
    failed; a document job fails with Retry, and an identity outage in its
    stage is retried as `metadata_unavailable`. A new door passes an
    admission or is a new one. A record that names no account (Kazma's
    own, "operator") is left to its space's rules. A feature off keeps the
    person's data.
  - The root conftest gives every test's people -- real accounts only --
    every feature (the admin's Development kept); a test of the features
    themselves is marked `real_features`. `create_app()` reads the stored Spaces switch into the
    process: a test that sets `scope._enforced` imports what builds the app
    at collection, never mid-test.
  - The precondition of a second account (`features.precondition`, S1-33)
    holds while every stored switch names a feature of the table.
  - Gates: `tests/test_feature_grants.py` (the table against the real app,
    the registry, the commands and the loops; X Studio on for Y and off for
    G through routes, the offer, the call, a scheduled job's executor, a
    real swarm worker, `/x` and X's background work; a grant that only hides
    the menu entry as the control), `tests/test_feature_admissions.py` (the
    admission gate with a planted admission and the document stage without
    its call as controls; the intent path through the real supervisor graph;
    research's admission; X booked through Scheduled, the booker, a post that
    waits; a crawl through the real replayed crawl; the real document
    worker; live voice's handshake; every chat-app handler; pages and
    refusals in both languages; Knowledge through Documents -- each with
    its control), `tests/test_feature_grants_in_tests.py`,
    `tests/e2e/test_feature_grants_browser.py` (by the sidebar, EN/AR).
- **Shared spaces come in two kinds (S2-12, piece 1, 2026-11-22; plan 4.11,
  N29).** Only once Spaces is enforced (`spaces_off` otherwise), and only
  the admin makes one (`people.create_shared_space`, `POST
  /api/people/spaces`, Settings -> People -> Shared spaces; recorded
  `space_created`, the admin its owner). A plain space (`sandboxed`, the
  default) never has a host tool, for anyone, the admin too. A space with a
  project folder (`host`) works in that folder (its first workspace row,
  made before the space is recorded and dropped if the record fails).
  - **Nothing of the owner's machine on its Development routes** (2026-12):
    the extra roots and every folder grant are the owner's space's alone
    (`path_grants.machine_folders_refusal`, asked by the extra-roots routes,
    `set_durable_roots`, `grant_refusal` -- the check before the card -- and
    `request_path_access`); the folder suggestions are refused to a person
    other than the admin (`HostAllowance.member`); the tree of a shared space
    is `resolve_active_root`, never the install's selected path; a bookmark
    is its space's (`stores/bookmarks.py`, `space_id`, the WorkspaceStore
    rule, no owner fallback). Gate: `tests/test_shared_space_machine_folders.py`
    (every Development GET route walked as a member, the owner's things
    planted; the old rules as the control).
  - **The folder's rules are one module** (`kazma_core/spaces/project_folder.py`,
    codes `PROBLEMS`, worded `settings.people_err.folder_<code>`): an
    existing absolute local folder (a share or device path refused on its
    text); never Kazma's install folder, data folder or home, the owner's
    machine workspace (the owner's rows, `KAZMA_WORKSPACE`) or another
    space's root, nor inside or holding one. Compared by real path AND by
    identity (`kazma_core/workspace/folder_identity.py`, the backup folder's
    rule, now one home: `backup.folder_copy` aliases it).
  - **Checked again at use**: `resolve_active_root` asks
    `project_folder.check_at_use` for a shared host space's active row every
    time, never swallowed; a folder that became a junction or link into
    Kazma's data after the space was made raises `RefusedBeforeEffect`
    before anything reads or writes through it. The per-task rung too (the
    S2-12 review, finding 10): a swarm task's workspace row and an approval
    resume's root, so another space's root is refused there.
  - **Kazma's folders come from one list** (finding 9):
    `store_registry.kazma_owned_paths` -- the data folder, the install,
    Kazma's home, every store wherever its own variable puts it, the vector
    store, the document store, an absolute research folder, what the setup
    record names (the data folder, Postgres's data, archive and base
    backups, before and after an upgrade), the engine's disk, the backup
    folder copy and the admin's extra folders. A source that cannot be read
    makes the folder `unreachable`, never one that overlaps nothing.
  - **A create is atomic** (finding 10): one at a time from the folder check
    to the record (`people._CREATE_LOCK`), so two creates never take one
    folder; a workspace row of a space the identity store does not hold (a
    create a stop cut off) is dropped before the next create
    (`WorkspaceStore.drop_rows_of_unknown_spaces`) and never counts as a
    space's root (`project_folder._roots_of_spaces`). Gate:
    `tests/test_project_folder_owned_paths.py` (the list, the per-task rung
    and the creates of before as the controls).
  - Gates: `tests/test_shared_spaces.py` (each refusal; the junction made
    after creation, with the check taken out as the control; a loopback name
    of Kazma's data, with the identity taken out as the control; a failed
    record leaves no workspace row), `tests/e2e/test_shared_spaces_browser.py`
    (by the sidebar, EN/AR).
  - **Who is in one (piece 2).** The admin adds a person
    (`people.add_member`, `POST /api/spaces/{space_id}/members`, People);
    they are told at their next page load (`member_added`, with the space's
    name). A member leaves (`people.leave_space`, `POST .../leave`, Settings
    -> This space's data -> Who is in this space); its owner or the admin
    takes one out (`people.remove_member`, `DELETE .../members/{account_id}`;
    told, `member_removed`); the last owner stays (`last_owner`). Each is an
    event of the People record.
  - **What goes with a member (N36)**, leaving, taken out, or their account
    deleted (`delete_person`, every shared space they were in): after the
    membership is gone, `memory.forget.forget_entry` forgets every fact under
    their own entry there (journaled first; their messages stay, the others'
    entries and the space's shared facts too), and their share of its
    documents is taken back (`documents.principal.take_back_access`,
    `revoke_member_access` on both document stores, audited `revoke_member`;
    their own documents stay theirs). A forget that fails is `forget_failed`
    (503), never silent. The confirm dialogs say this first, EN/AR.
  - **The forget is never left unfinished** (the S2-12 review, finding 4).
    It is journaled BEFORE the membership changes (`people._journal_then`:
    the change tried on a copy first, so a refused one journals nothing;
    `forget_entry(journal_seq=)` marks that entry applied), so a stop or a
    failure after the change leaves an entry the forget convergence applies.
    The convergence also forgets every `member_*` entry whose account is no
    longer a member of its space (`forget._forget_departed_entries`: a forget
    never journaled, a deleted account), and a replay never forgets a current
    member's entry (`forget_journal._still_a_member`). The removed member's
    notice says the facts were forgotten only once they were
    (`notices_for` `forgotten`, `forget.entry_forgotten`; else the pending
    wording). Gate: `tests/test_member_forget_converges.py` (the flow of
    before as the control).
  - Gates: `tests/test_space_membership.py` (through the real memory store
    and recall; the flow without the forget call as the control),
    `tests/test_document_listing_queries_are_joined.py` (the take-back on
    SQLite and Postgres), `tests/e2e/test_space_membership_browser.py` (by
    the sidebar, EN/AR).
  - **A departed person's queued work is refused** (the S2-12 review,
    finding 6). `identity.work_scope` raises `identity.AskerLeft` for work a
    person asked for in a space they are no longer a member of (a deleted
    account too: `_was_a_person` reads the accounts and the record); it
    never runs as the space's acting account, which stays for work no person
    asked for and for a principal that never was a person (work from before
    Spaces). A scheduled fire is refused `asker_left` (EN/AR), a swarm
    task's worker does not run, a booked X post is refused as work of no
    space, a crawl is not resumed (`asker_left`), and a document job's stage
    fails `asker_left`. The space's own
    account may still cancel or reject such a task
    (`single_operator._acts_for`). Gate:
    `tests/test_departed_members_work_refused.py` (the rule of before, which
    ran their work as the admin, as the control).
  - **Leaving ends what is open** (the S2-12 review, finding 7). The
    identity store, the one writer of memberships, tells
    `spaces.departures` every change it writes (`departures.note`: a
    membership gone is a departure, one back clears it; in this process, in
    memory). `kazma_ui.live_connections` listens: that person's sockets in
    that space (chat, voice, the dashboard feed: `socket_watched`) are closed
    4403 `not_a_member`, and their attached chat streams (`stream_watched`,
    `sse_chat._sse_attach_stream`) are woken and end. A turn starts only for
    a member of its space (`threads.scope_for_turn`, `_AskerNotInSpace`): a
    request that slipped in before the removal, and a resume of their turn,
    get none. A new socket or stream that names the space is refused by the
    membership check every request passes. Gate:
    `tests/test_departed_connections_closed.py` (the store that does not say
    as the control).
  - **An ended sign-in ends what it held open (2026-12).** Ending a person's
    sessions or resetting their password removed the records only: an open
    socket went on working. Every function of `security/web_sessions` that
    ends a person's sessions tells `departures.signed_out` whose they were
    (`_tell_signed_out`, by `sessions_of_account`'s answer): their sockets
    close in every space (4401 `signed_out`; a page whose session stands
    connects again) and their streams end, unless a session of theirs was
    kept (`departures.signed_out_since`). A deleted person's grants are
    refused everywhere (`features._former_person`: `left`, and their
    background work is no longer read as Kazma's own). Gates:
    `tests/test_space_erase_leftovers.py` (the sign-out of before; every
    session-ending function read from the source; every account check of
    `features`).
  - **One rule of who may act here, and a departure ends everything
    (2026-12).** A member taken out kept their long task running in the
    space (one graph run, every tool call still in it, up to its budget) and
    its chat-app answer reached them; a disabled account kept its Web Push
    and approval pushes, its approvers and owners were still asked, and its
    sockets stayed open: a disable changed no membership, so no departure
    fired. `identity.may_act_here` (pure `_acts_in`, `left_here` for bound
    work) is the one rule: the account exists and is enabled, it is a member,
    the space is not being erased. `is_member` is membership only; every
    other product call asks the rule (declared: a forget replay's
    `_still_a_member`, and a signed-in request's door,
    `space_binding.space_for_request`, as a disabled account holds no
    session). The OAuth callbacks are open routes, so finishing a sign-in
    asks the rule (`oauth_sign_in.attempt_scope`). `departures.note` computes over the pairs that may act,
    so a disable, a deletion and a space closed for erasing are departures
    too. `spaces.departure_ends`, installed on the server's loop at start
    (`app._on_startup`), ends that person's work there:
    `chat_runs_end.end_person_runs` (each turn cancelled with a bound, its
    task stopped `asker_left` with its children, its approvals ended, the
    run recorded ended, `runs.ended.asker_left` EN/AR), their other long
    tasks (`task_stop`), swarm tasks and research sessions
    (`research_session.cancel_sessions_of`); a space being erased is left to
    its erase. Backstops in every process: a tool call bound to a person who
    may no longer act is refused (`features.Grants.left`,
    `features._left_refusal` EN/AR), a chat-app reply of their work is
    dropped, sent now or waiting in the outbox (the gateway stamps the bound
    scope, `TURN_OF_KEY`, and asks `left_here`), Web Push asks the rule
    (`push._recipient`, `_approval_plan`), and approvals skip a disabled
    approver or owner and an asker who may no longer act, for the admin.
    Gate: `tests/test_departure_ends_everything.py` (a runtime task with a
    stub model calling `file_read` in a loop, taken out and disabled; every
    send or push recipient path asks the rule, read from the source, with
    planted paths and the rule of before as the controls).
  - **Their open cards are closed at once, as denied (2026-12).** A
    departure set the person's pending chat cards `not_needed`; the approval
    watchdog did not ask whose a card was until its timeout, and parked a
    long task's card for up to `approval_wait_hours`. Now the departure's
    first part closes every open card of theirs in the space
    (`kazma_ui.departed_cards.close_cards_of`): a chat card through the one
    decision writer as a denial nobody pressed (decision `departed`, actor
    `kazma:asker_left`: the registry row `deny`, the transcript `denied`,
    the journal's frame), its gate ended keeping it with `ended_reason`
    `asker_left` and the catalog's words; a bridge question claimed `deny`;
    a swarm request decided `denied`. The watchdog closes any it finds on
    its first pass, whatever its age and before any park or timeout (also
    with the timeout off; `hitl_timeout._close_departed_cards`), ends the
    turn with a line saying why and stops its long task `asker_left`.
    Gate: `tests/test_departed_cards_close.py` (the departure and one real
    watchdog pass over a parked long task's card, the departure and the
    watchdog of before as controls; the watchdog's order and the
    departure's parts read from the source, a planted order as the
    control).
  - **A start and an expiry ask the rule too (2026-12).** A departure is
    heard in memory only, and the start pass and the approval watchdog
    asked membership alone (`identity.asker_left`), so a disabled person's
    cut turn and running long task went on at a start (tools refused, model
    calls run), and a departed asker's task with a started effect was
    parked and its question sent to their chat. `identity.asker_left` is
    the rule now (`left_here`, the owner's own space included: a principal
    that never was a person still goes on). The start pass
    (`turn_resume._resume_runtime_tasks`) stops a task whose asker may no
    longer act first, running or waiting, with its children
    (`task_stop.stop_task_and_children`, `asker_left`), bound to the task's
    space; it is never parked, asked about, re-attached or continued. A
    task's notices (the paused notice, the unknown-outcome question, a child
    run's end note) reach its chat only while its person may act there
    (`task_parking.notices_reach_person`). Gates:
    `tests/test_departed_work_does_not_resume.py` (disabled, taken out,
    deleted, a space being erased; the person who still acts, and Spaces
    off, as controls), `tests/test_task_resume_gates.py` (every caller of
    the rule driven, the rule over every kind of departure with membership
    alone as the control, every notice sender asks, the departed first).
  - **Queued work asks the rule too (2026-12).** `identity.work_scope`, the
    one answer for every job that runs later, asked membership alone: a
    finished swarm task's lessons called a model as a disabled person, and
    in a space being erased a swarm worker ran, a booked post went out, a
    crawl resumed at start and a memory task's model call ran; a second
    check that caught a disabled person said the wrong thing ("Swarm is
    off"). `work_scope` asks `_acts_in` now and raises `AskerLeft` saying
    why (`why`: `gone`, `erasing`) or `AskerDisabled` (an `AskerLeft`) for a
    disabled person. Booked work of a disabled person waits (S2-07: a
    scheduled job pauses `creator_disabled`, a booked post waits, a memory
    task's model call waits, a crawl waits for Resume); every other job
    stops with the reason in its record (a swarm worker's result, a held
    post's reason, a crawl's code, a dropped memory task). Every caller
    catches the refusal. Gate: `tests/test_departed_queued_work_stops.py`
    (each caller over each departure; the rule over a registry of every
    kind with membership alone as the control; every use of `work_scope`
    inside a `try` that catches it, read from the source, a planted caller
    as the control).
  - **Development per person (piece 3).** In a shared space with a project
    folder `spaces.tools.host_allowance` gives Development to each person
    who holds it (`identity.holds_development`, turned on per person on
    People; the admin's own switch, N28), in that space's own folder; the
    admin's own tools are never there (`why_not_admin`). A plain shared
    space has none, for anyone. People says what turning it on means, and
    asks first (EN/AR).
  - **N21: the admin answers a holder's always-ask cards.** Until S2-05 a
    person other than the admin who holds Development was refused their
    always-ask actions and folder grants in a shared space with a project
    folder, before any card. S2-05 lifted that refusal: the card is made and
    goes to the admin (`spaces.approvals`, below). Their file and git cards
    stay their own.
  - **A person other than the admin runs no project code on the host** (the
    S2-12 review, findings 1, 2 and 8; decision 3: members' code runs only
    in a container, S4-05). `HostAllowance.member` (a holder who is not the
    admin, in a shared space) gets only `spaces.tools.MEMBER_DEVELOPMENT`,
    each tool declared with why it starts no host process that runs the
    project's code; the shell, the test runner, the linter and formatter,
    the metrics and every MCP server are refused, offered or called
    (`_host_refusal`). Their git (`security.git_auth.git_command_env`, every
    git command of the git skill) runs with no hook
    (`git_read.no_hook_settings`: the null device as the hooks path, every
    hook event off), `--no-verify` (`git_auth.no_verify`, read from the environment), no
    fsmonitor, pager, editor, signing, `ext::` or `file://` transport, and
    is refused before anything runs when the repository's own configuration
    names a filter or merge driver, a diff program or an include
    (`git_auth._member_git_refusal`). They write nothing under `.git`
    (`path_policy.check_path_access`, `via="git"`, which no grant opens).
    Outside the owner's space every git command -- the git tools' and the
    shell's (`post_hitl.restricted_child_env`) -- gets none of the machine's
    credentials (`git_auth.drop_machine_credentials`: no agent or askpass,
    every credential helper reset, `NO_KEY_SSH`: no ssh configuration file,
    no key). The filesystem MCP server is refused in a shared space to
    anyone (N27). A new Development tool is refused to members until it is
    declared there. Gate: `tests/test_member_runs_no_project_code.py`
    (planted tools and the allowance of before as controls; real hooks on a
    real repository, the admin's hooks running as the control).
  - **The admin's MCP servers ask outside the admin's own space**
    (2026-12). In a shared space with a project folder, text another member
    wrote could steer the admin's turn to `mcp_read_resource` (read tier) on
    every install-wide server and bring what it read into the shared chat,
    with no card. No server is opted into a space, so outside the admin's
    personal space the four MCP read tools (`spaces.tools.MCP_SERVER_TOOLS`)
    and every `mcp__` tool ask on a card, per call, whatever the tier, the
    MCP allowlist or a server's `trusted` say (`spaces.tools.mcp_asks_here`,
    asked by `hitl.approval_floor` and the MCP branch of
    `UnifiedToolExecutor`). The admin's personal space is unchanged. Each
    Development tool under the admin in a shared space is refused, carded,
    or declared the space's own (`MEMBER_DEVELOPMENT`, or the test's
    `ADMIN_SHARED_OWN`). Gate: `tests/test_member_runs_no_project_code.py`
    (the rule of before and a planted reader as controls; a real graph and
    a scripted model: the card is raised before the server is read).
  - Gates: `tests/test_development_per_person.py` (S1-20's rule and the
    flow without the interim refusal as the controls; N21 over every
    always-ask tool, enumerated from `safety.hitl.ALWAYS_HITL_TOOLS`, at the
    preflight, the graph and the registry: the review's finding 11),
    `tests/test_host_tools_absent.py` (re-pointed), the People confirm in
    `tests/e2e/test_shared_spaces_browser.py` (EN/AR).
  - **The header says where the tab is (piece 4).** `space_scope.js`
    (`showSpace`, from the spaces it already reads) shows the space's kind
    (`#space-kind`: personal, shared, shared with a project), its name when
    there is no switcher, and in a shared space "New private chat"
    (`#new-private-chat`, `kazmaSpace.newPrivateChat`: the tab moves to the
    person's own space with an empty chat, whose thread is recorded there).
    Gates: `tests/js/test_space_scope.js`, the header test in
    `tests/e2e/test_shared_spaces_browser.py` (EN/AR).
  - **Moving one's own document (piece 5).** "Private means in my personal
    space": a person moves their own document from their own space into a
    shared space they are in, or takes it back out (`spaces.moves`: Spaces
    enforced, a member of both, one of the two their own personal space and
    the other shared; `DocumentIngestionService.move_document` checks it is
    theirs). The original goes through the target space's own intake (as an
    upload would), then the source is unindexed and tombstoned; a source
    that cannot be retired takes the copy back, so it is in exactly one
    space. Taking it out leaves the shared space a line (who, when, the
    title it had: `taken_out_documents`, tombstones of reason `taken_out`,
    which only the move writes: a delete refuses `MOVE_REASONS`). A move is
    the person's click on the Documents page (`POST
    /api/documents/{document_id}/move`), never the agent's. A chat moves by
    the same rule (piece 6, below), and so does a file (piece 7).
  - Gates: `tests/test_document_moves.py` (a move that does not retire the
    source as the control), the taken-out read on SQLite and Postgres
    (`tests/test_document_listing_queries_are_joined.py`), the matrix case,
    `tests/e2e/test_document_moves_browser.py` (by the sidebar, EN/AR).
  - **A move is safe at once and across a stop** (the S2-12 review,
    findings 3 and 5). One move of a document at a time, from reading it to
    retiring it (`ingestion._move_lock`); each attempt has its own key
    (`move:<uuid>`), is recorded before it starts in `ingestion.MOVES_KEY`
    (`system.documents.moves`: ids only; a second move of the same document
    is refused `move_in_progress`, 409, while one is recorded) and removed
    when it ends. A failed retire takes back only a copy this attempt made
    (not `reused`) and only while the source is still there. Every start
    settles a move a stop cut off (`DocumentIngestionService.settle_moves`,
    in `start_workers`): its copy is taken back while the source is still
    there; one whose source was retired is done. A document with more than
    one version is refused (`more_than_one_version`, 409): a move never
    leaves its earlier versions behind. Gate:
    `tests/test_document_move_safety.py` (piece 5's move, interleaved, as
    the control: in neither space).
  - **Moving one's own chat (piece 6, 2026-11-24).** The document's rule
    (`spaces.moves.move_rule`), and the chat is the person's own (its
    thread's record names them as opener; a chat from before Spaces is the
    owner's). A chat other members wrote in is never taken out of a shared
    space (`chat_moves.others_wrote`; the page offers "New private chat"),
    and a chat app's chat (`gw-*`, `chat_moves.is_chat_app_chat`) is never
    moved. **A move is a fork into the other space and the ordinary delete
    here, under a NEW session id and a NEW thread id.** Keeping the ids made
    everything that still named the chat -- a tab left open, a message being
    sent, a queued memory write, a saved step, a pending forget -- a way
    back, and it failed review; never move a chat by changing where its
    thread is. **Moving a chat moves the conversation; memory stays where it
    was said.** Three designs that carried memory, or kept it out with
    ledger rows, failed review too: a move writes no ledger row but a
    whole-chat keep-out, and nothing may be added that carries memory.
    - *The copy* (`kazma_ui/chat_move.py`, `_move`, under the thread's
      mutation lock, everything checked again there): the new thread's
      record first, with the moment it was copied (`threads`, `copied_at`)
      and the source's "Don't remember this chat" under the new keys
      (`_record_copy`); Kazma's shared files, each under a NEW id and the
      links renamed (`copy_shared_files`, `relink`; a file that is there is
      never written over; `space_limit`); the state, built from the ROW
      (`thread_rewind.carry_conversation`: each question, one final answer a
      turn, the new thread and the target space, nothing else and nothing
      pending, written by `time_travel.write_turn_boundary`, which is no
      rewind); and, last, the row. Refused: a running turn, a waiting card
      (the checkpoint AND `hitl_gates.live_gates`), a turn cut off half way,
      any of them that cannot be read (`approval_unknown`), a swarm task it
      started that is not over (`swarm_running`), plan mode
      (`plan_waiting`). The rate-limit bucket `chat_move` bounds it.
    - *The handover* (`SessionManager.hand_over`) is one step under both
      chats' locks: only while the chat still holds exactly the messages
      copied, its copy's row is stored, the journal's stage goes from
      `copying` to `copied` at once (`chat_moves.advance_move`, a
      compare-and-set the settling makes too), and the chat here is marked
      deleted. A message that landed meanwhile refuses the move (`changed`),
      nothing changed; one that lands after is refused as a message to a
      deleted chat. The spaces' rule is asked again right before it: one taken
      out of the shared space while the files were copied moves nothing.
      Settling (a start, the sweep, the next move) does not ask: it goes by
      what the two chats hold, and takes back a copy that was not handed over
      unless someone wrote in it.
    - *The fingerprint.* The journal (`chat_moves.MOVES_KEY`) holds what was
      copied -- how many messages, the last one's time, the checkpoint --
      and the copy's own. Compared right before the delete (the row in the
      delete itself, `SessionManager.delete_if`), in the request and at
      settle (`_decide`): the chat unchanged, its copy stands and the delete
      goes on; the chat changed and its copy not, the copy is taken away
      ("try again"), but only while it is exactly the copy; both changed,
      both are kept and said (`kept_both`, a WARNING) -- and so is a chat that
      changed whose copy was deleted, or that its shared space forgot or began
      to forget (`keep_outs`). Nothing is removed
      whose words are nowhere else. A chat kept in the shared space it was
      leaving is remembered there again: the keep-out the move wrote is lifted
      (`_lift_keep_out`), after the forget it began, and never a person's own.
      A chat its person deleted meanwhile stays deleted (`_unmark` asks the
      row). `is_turn_running` is asked again before
      the handover and right before the delete (voice takes no lock).
    - *The delete* (`_STEPS`, each on its own, recorded as it is done): first
      what memory must hold while the words are here (`_before_the_delete`:
      on a share turn reconcile of that one chat, `reconcile_chat`; a
      keep-out under one key is written under both; on a take-out the shared
      space's keep-out and `forget.forget_chat` under the OLD keys), then
      the chat's own delete (`chat_delete.delete_chat`: one function, the
      route's too, its ids and scope from the journal, safe to run twice; a
      checkpoint or step that could not be deleted keeps the thread record),
      then the chat apps' pointers and, on a take-out, the line
      (`chat_moves.record_taken_out`: who, when, the title; only the move
      writes it), the rows of `chat_moves.MOVED_COLUMNS` (drafts, plan,
      confirmations, decided gates) and its web searches (§70 (3)), the
      finished swarm tasks its maker started, with their log
      (`swarm/chat_tasks.py`), the mover's own scheduled jobs, which
      go with them (`chat_moves.follow_jobs`), and the files. On a share all
      of that stays in the person's own space. Either way the old thread's
      grants, YOLO, path grants, `/long` (`space_data.forget_chat_state`),
      steers, frames and completed receipts end. It reopens nothing the
      chat's facts had closed in the shared space, and a fact another chat
      of that space restated can go with it (decided; the guide says so). A
      personal space's memory is never touched, and a turn of a shared chat
      still queued is its own space's. A table that names a thread beside a
      space is declared in `chat_moves` (a gate).
    - *Memory in the target* starts at the copy: turn reconcile, the
      past-chats search and `scripts/scan_old_sessions.py` take only the
      turns asked at or after the thread's `copied_at`
      (`threads.copied_threads`), none without a time, and a turn left out is
      never counted as remembered. A fork of such a chat has its own
      `copied_at`; every other thread has none.
    - *Crash and cancel*: the whole move runs in a task of its own
      (`_move_chat`, shielded: a request that goes away cuts nothing off),
      journaled before it starts (ids, counts, times, the line's title). What
      a stop left is settled (`_settle_one`, the one path) at start, by the
      maintenance sweep "chat moves" and by the next move of the chat, each
      on its own: one whose state does not decode waits, the others do not
      (`_SETTLE_FAILURES`). Never
      in neither space. Gate: `tests/test_chat_move_fifth_review.py` (the real
      app, at start before its chat apps listen; an unmark that does not ask
      as the control).
    - *The page* opens the copy's new id where it lives
      (`kazmaSpace.openChat`) and keeps what this browser held by it (the
      chosen model; the old outbox and cursor go, `_moveBrowserState`); every
      socket and stream of the old one ends (`live_connections.chat_gone`,
      told `moved` or `deleted`) and the page binds or connects to it no
      more. The dialog says what does not come along, per direction. Routes:
      `GET`/`POST /api/chat/sessions/{session_id}/move`,
      `GET /api/chat/taken-out`. Gates: `tests/test_chat_moves.py` (a kill at
      every point both ways, an open tab, a message on its way, another
      member's words; a "private" mark, a handover that does not compare, a
      store that forgets its deletes and a killed move nothing settles as the
      controls), `tests/test_chat_move_decisions.py` (the fingerprint's
      table, at settle and in the request; a settling that does not compare
      and a leftover removed whatever it holds as the controls),
      `tests/test_chat_move_old_ids.py` (the rows, jobs, tasks and grants;
      the tables gate with a planted table),
      `tests/test_chat_move_memory.py` (a copy that does not say when it was
      made, a share that does not reconcile and a take-out that forgets
      nothing as the controls), `tests/_chat_move_space_cases.py`,
      `tests/e2e/test_chat_moves_browser.py` (by the sidebar, EN/AR, a second
      tab left open), `tests/js/test_moved_chat_browser_state.js`,
      `tests/js/test_telemetry_session_binding.js`.
  - **Moving one's own file (piece 7, 2026-11-25).** The Documents page's
    Files panel lists the bound space's own folder (`<space folder>/files`;
    `GET /api/space-files`, `spaces.shared_files.list_files`: bounded and
    paged, an unreadable folder is said, never "no files"), only in a plain
    space. A person moves one file of theirs (`POST /api/space-files/move`,
    `spaces.file_moves.move_file`: the route is its one caller) between their
    sandboxed personal space and a plain shared space they are in; both
    routes are the `documents` feature's. A shared folder records no maker,
    so the move does (`shared_files.db`, made by the first file shared):
    only they take it out, only while its SHA-256 is the same
    (`changed_since`), leaving a line (who, when, the path it had). One
    regular file, its path as the disk spells it (a path typed in another
    case, an 8.3 name or a trailing dot is `not_found`; stored otherwise it
    could never be taken out); a name another system cannot hold is listed
    and stays (`bad_name`).
    - **Copy aside, claim, compare, place, remove.** The copy goes to the
      target's holding folder (`spaces/.moving/<space>/<attempt>`); the source
      is claimed by a rename into its own; what was claimed is compared with
      the copy, and what is not the checked file goes back by the same path;
      the rule is asked again (the account still enabled, too); the copy is
      placed without replacing and without making a folder. Placing is the
      only commit point, and **nothing a person can see in the target is ever
      removed by a move**. Hash-then-unlink lost a write in between, and a
      copy put in place before the decision had to be deleted by its bytes: it
      deleted another member's identical file. A disk with neither a rename
      that never replaces (`renameat2`, `renamex_np`, Windows' own) nor hard
      links is refused before the claim: an empty file that claims a name and
      is replaced can be another program's words by then (the import's helper
      is never used here).
    - **The holding folder is no space's** (`spaces.files.moving_dir`), under
      a name no space can have, so it is "another space's folder" to every
      door, every space and the owner, and no list, count, export or bundle
      meets it. Inside the space's folder the space's own file tools read it
      and forged records in it. And whatever Kazma keeps in a space's folder
      beside the space's own five is refused to that space's tools
      (`files.kazmas_own_in_a_space`, asked by `is_kazma_store`). A record is
      bounded, each field is checked, it is believed only of a move between
      one's own space and a shared one, and no link is followed to it.
    - **One ending** (`_end`), for the move and for one a stop cut off: the
      claimed bytes go only when the target, still a space, holds the very
      file this move put there (`_was_placed`: by which file it is, kept in
      the record; its bytes, or a copy that is gone, are no proof); else they
      go back to their name or beside it as "name (2)". Run at start, by the
      sweep "file moves" and by the next move; a live move is left alone, each
      is ended on its own whatever it raises, and one that cannot be ended is
      said once in ten minutes. The call at start is in its own try.
    - **The record is a file beside what was claimed, never a store's row**:
      the path in it is a person's words, it goes with its space's erase and
      is of the files' moment in a backup. It is written before the target's
      folders are made and again with the ones really made (only those are
      ever taken away), and removed before the copy is.
    - **An erase ends** the moves that left its space, closes it, then
      **waits** for those under way (`file_moves.quiet`); the target keeps
      nothing of a file that did not move. An export ends what is left first.
      An erase or an export that could not wait for a settling (or would miss
      a file still held) is refused, `files_moving`, to be tried again: the
      settling put a file back into the erased space. One holding folder that
      cannot be read stops no other space's.
      A line of a file taken out has an id of its own, never its move's. Who
      shared a file is asked as `not_the_sharer`; `not_yours` is the spaces'
      rule. Failures are
      worded (`_worded`, `space_files_api.REFUSALS`); a lost answer is said
      as what the list then shows. At most two moves at once, never waiting.
    - Gates: `tests/test_file_moves.py`, `tests/test_file_move_crashes.py` (a
      kill at every step both ways; no claim, settling by bytes alone, a
      finish that does not look at the target, a rule asked once and a holding
      folder inside the space's as the controls),
      `tests/test_file_move_review.py`
      (the review of 2026-11-25, through the real tools and routes: every path
      tool on the holding folder, forged and poison records, a stop inside the
      placing),
      `tests/_file_move_space_cases.py`, `tests/js/test_space_files.js`,
      `tests/e2e/test_file_moves_browser.py` (by the sidebar, EN/AR).
    - **Whether a move's files came back from a backup** (2026-12-12) is
      asked in one place, `_restored`, and the file in place answers too: a
      copy of the move's with the time it was written, under another number.
      The held file alone said "untouched" when the restored copy got the
      very number the held file had (Linux hands a freed number to the next
      file, and a copy keeps its time), and the file was given back beside
      the moved one (a CI flake). Gate: only `_restored` compares with a
      move's `source_id`; the reused number is forced in the test.
- **A deleted chat stays deleted (2026-11-24).** On every install, in this
  process. Only a person's delete and a chat move mark one
  (`SessionManager.mark_deleted`: the space and the session id, at most
  `DELETED_CHATS_KEPT`); a delete the database refused or cannot answer, an
  id that is no chat's, and a pruned empty chat, do not. `get` and the list hide one, `put` writes nothing,
  `get_or_create`, `_write_durably`, `update_from_dict`, `transact` and the
  rename, archive and pin raise `ChatDeleted` (their routes: 404
  `chat_deleted`, worded), and `_mutate_session` answers None, never storing
  the copy a request still holds. **Its thread never runs again**
  (`spaces.threads.end_thread`, marked by `forget_thread` too, which only a
  chat's delete calls; a record that goes for another reason -- an import
  taken back, a thread that is no chat's deleted on the Dashboard -- is
  `release_thread`d) unless another chat of the space is on it
  (`SessionManager.another_chat_on`: a chat app's chat and its archived twin;
  deleting one leaves the other and its thread; its state goes only when the
  one deleted showed and only archived ones are left, since what Kazma answers
  from is then the conversation the person deleted):
  `scope_for_turn` and `record_thread` raise `ThreadEnded`, and the delete
  bumps the thread's rewind generation and ends its sockets and streams
  (`chat_delete.end_chat`). The stream refuses it before the graph starts (an
  `error` frame with `code: "chat_deleted"`: the page puts the message in a
  new chat's composer), also when it was deleted while the turn was prepared
  (asked under the thread's lock); so do a voice utterance and a chat app
  whose web chat it was (the sender's next message starts their own; a chat
  app's own chat, named by its sender, begins again with the message that
  comes in, `begin_again`). A closing turn's reply to it is an INFO, never
  "Reply NOT persisted" nor the ops alert (a chat deleted as its turn closed
  paged one on live); a turn not run closes the reply opened for it. **What is
  asked of the store on the event loop waits for no save**: `chat_deleted` and
  its siblings take `_deleted_lock`, never `_lock`, which a save holds (two
  seconds of a slow database were two seconds of the loop); and **every use of
  the store's one SQLite connection holds `_lock`** (`held` without it answered
  "no row" for a chat that is there, for another chat too). A new writer of a
  chat row goes through these, never
  around them. Gates: `tests/test_chat_store_lock_and_loop.py` (every public
  method, its connection watched; what an `async def` asks of the store
  itself), `tests/test_deleted_chat_stays_deleted.py` (a store
  that forgets its deletes as the control: the chat is back, and the reply is
  paged), `tests/test_chat_move_decisions.py` (the thread without its mark
  runs: the control).
- **A space brought back in the same process is its bundle's (2026-11-25).**
  Erasing a space and importing it (S4-06) are told to the chat store by the
  two routes of `spaces_api`, the only callers. `space_erased`: nothing writes
  a chat of the space from here on (one mark for the whole space: a copy held
  by a late writer stored an erased chat again), its threads end, its cached
  chats go, and so does a row or a spooled save written while it was erased.
  `space_arrived`: the marks of chats deleted there go and its threads run
  (`threads.space_begins_again`; what was deleted in another space stays
  deleted), and no cached copy is served or saved (it held what was said after
  the export). Gate: `tests/test_space_back_in_one_process.py` (the routes,
  EN/AR; each call taken out as the controls; a caller that does not tell the
  store, planted). `space_erased` runs before the space leaves the identity
  store (`erase_space(chats_gone=)`): one that fails leaves it there, and the
  second DELETE finishes it (it was refused, and late rows stayed). The
  arrival clears the chat store's own marks first and reads the thread records
  last: the bundle is in by then, and a busy record store left its chats
  refusing every answer while `upsert_reply` said "saved". **`transact` raises
  `ChatDeleted` when the write was refused**: nothing is called saved that was
  not. A copy read before the arrival (`ChatSession._made`, an order, not a
  field) is not written over the bundle. Left: a turn running since before the
  erase reads the chat anew and adds its answer.
