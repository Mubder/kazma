<!-- AGENTS.md, piece 26-default-deny. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 26. Default-Deny Boundaries (2026-08-29 security audit)

Full report and reproductions: the audit artifact and
`tests/test_audit_2026_08_29_regressions.py`. Four boundaries were
default-OPEN; they are now default-CLOSED, and CI keeps them that way.

**A. Peer address is not a credential behind a proxy.**
- `_should_auto_issue_cookie()` mints an admin session for a loopback client
  with no credential — that is what makes localhost use work with no login.
  Behind a same-host nginx/Caddy, `request.client.host` is `127.0.0.1` for
  EVERY internet visitor, so all of them inherited it (finding F-01).
- `KAZMA_TRUSTED_PROXIES` declares the proxy. `X-Forwarded-For` and
  `X-Forwarded-Proto` are honoured from those addresses ONLY. With a proxy
  declared, a request that arrives THROUGH it never gets peer trust
  (`auth._peer_trust_allowed`); a peer that is not the proxy (a connection
  that bypassed it) keeps it, and `KAZMA_LOOPBACK_AUTOLOGIN=1` is the
  explicit opt-in that keeps it for all. Same rule in
  `websocket_is_authenticated()` — its Origin guard passes when the header
  is absent, so a curl client used to get the agent.
- Anything keying state per client (rate limit, login throttle, audit log)
  must call `auth.client_address(request)`, never `request.client.host`.
- The variable is the operator's CLAIM about the topology, and a wrong claim
  used to fail open (under Docker the proxy is the bridge IP, so `127.0.0.1`
  is the natural guess and it is wrong). `_note_forwarded_headers()` settles
  it from the traffic: an `X-Forwarded-*` header from an undeclared peer
  latches `undeclared_proxy_detected()` and revokes peer trust for the
  process. `proxy_health()` surfaces the state on `/api/auth/status`.
  The latch never clears at runtime — it may only close doors, never open
  them, which is also why spoofing the header gains an attacker nothing.
- **The app applies forwarded headers, not uvicorn**
  (`kazma_ui/proxy_headers.py`, the OUTERMOST middleware): it records the
  TCP peer (`auth.TCP_PEER_SCOPE_KEY`, read by `_peer_host`), then runs
  uvicorn's own `ProxyHeadersMiddleware` for the declared proxies, so routes
  see the same client and scheme as before. Every launcher passes
  `proxy_headers=False`. With uvicorn rewriting first, `_peer_host` read the
  forwarded client as the peer: behind Cloudflare Tunnel (declared
  `127.0.0.1`) the detector flagged the tunnel's own visitors on every boot
  (2026-09-23 to 2026-09-25) and advised trusting a visitor's IP, and
  `_peer_trust_allowed` saw the visitor instead of the proxy. Gate:
  `tests/test_forwarded_headers_peer.py` (real ASGI layers — fake requests
  whose `client` is the peer are why the unit tests never saw it).
  Entries may be CIDR ranges; `auth._is_trusted_proxy` is the ONE answer to
  "is this peer a declared proxy" (every check asks it, never set
  membership), and `*` is dropped so neither layer trusts every peer.
- **One body limit per request** (`kazma_ui/body_limits.py`, 2026-11-15, the
  defensive check before the independent review: the login route read a
  body of any size before sign-in). Outside every gate, a declared length
  past the route's limit is 413 unread and a chunked body stops at it; 64 KiB
  before sign-in, 2 MiB signed in, larger limits declared per route
  (`_route_body_limits`). `upload_limits.UploadSizeLimitMiddleware` is its
  old name. Gate: `tests/test_request_body_limits.py` (the built app's
  routes both ways).
- **A client that went away is not a server error**
  (`kazma_ui/client_gone.py`, 2026-11-25): a page closed while it was sending
  its request was a WARNING, an ERROR with a traceback and uvicorn's
  "Exception in ASGI application". `ClientGoneMiddleware`, outside everything
  but the forwarded headers, ends it with one DEBUG line, only when the
  request's own disconnect message arrived before its answer was complete AND
  the error is `ClientDisconnect` alone: a group with another member, one
  raised over a real failure, and `CancelledError` go on as before. A request
  cut off mid-body is answered nothing, and the activity and memory trails
  note its failure as 499 (what a route did all the same stays done). A `try`
  that reads a body and catches everything re-raises `ClientDisconnect` first
  (the document upload logged it as a failed upload); a body written to disk
  as it arrives is removed when it stops (the history import kept half an
  export). Gate: `tests/test_client_gone.py`.
- **Every credential but the shared secret carries a role** (API tokens: the
  role chosen at creation, operator by default), enforced in every mode, and
  `admin_decision` gives the same answer. A token handed to another agent
  for A2A could add an MCP server on a single-operator install
  (`tests/test_api_token_roles.py`).
- **Install-wide writes are admin** (`platform_rbac._ADMIN_WRITE_PREFIXES`:
  GitHub credentials, the active workspace and its folders, the chat apps,
  division requests, model profiles; `tests/test_install_wide_writes.py`
  finds every write route whose code reaches a credential, workspace or
  process sink). A stored key stays with its address: a masked key posted
  with a changed address is refused for profiles, providers and checks
  (`url_credentials.same_address`).
- **A method no route takes at a path is the router's 405, for every role**
  (2026-12). The role check (`auth._role_refusal`), the demo gate and a
  space's rules (host tools, a feature or a tool switched off) answered before
  the router: a member's GET on an install route that takes POST was
  "Forbidden for your role" where an admin's was 405. Each asks
  `request_path.method_not_served` (Starlette's own matching: a route serves
  the path, none with the method) and leaves that request to the router,
  which runs no handler. Sign-in stays first: no credential is 401 whatever
  the method. Gate: `tests/test_wrong_method_answer.py` walks every served
  path with a method its routes do not take, as a member and as the owner:
  both 405; control: the role asked first.
- **Gates judge `request_path.judged_path`**, the path the router serves,
  never `request.url.path` (a decoded `%3F`/`%23` cut it short); a decoded
  `?` or `#` in a path is refused (`tests/test_gates_judge_the_routed_path.py`).
  The login throttle groups IPv6 by /64 (`rate_limit.address_key`) and
  keeps 4,096 keys a table at most; every refused local sign-in costs one
  full PBKDF2. Since 2026-12 (`tests/test_login_tables_bounded.py`): a read
  of a window never adds a key; a full table drops stale keys, then keys
  below half their limit, and never one at or near it (the new key is
  refused instead, `_reserve`); a request with no password and no secret
  counts nowhere; a name is counted only with a password. The per-account
  window holds real accounts only (`platform_rbac.get_user`), and a name
  with no account is counted alike in a decoy table, so made-up names can
  neither erase a member's window nor tell which names exist. Every
  `len(...)` against a MAX on the sign-in path is declared there with why. `.local`, `.lan` and `.test`
  names are this machine only when `KAZMA_AUTOLOGIN_HOSTS` lists them.

**B. HITL default-denies.**
- `requires_approval()` ends on the `TOOL_TIERS` classification, not on a
  name list. An unclassified tool is GATED. **Every tool you register needs
  a tier** — `read` / `write` / `danger`; anything destructive, outbound, or
  credential-touching is `danger` and also belongs in
  `CANONICAL_DANGER_TOOLS` + `kazma.yaml`.
- A configured `require_approval_for` list ADDS to that floor. It can no
  longer un-gate `shell_exec` by omission.
- CI: `test_every_registered_tool_has_a_tier`, `test_danger_tools_are_gated`.

**C. Allowlisting a binary is not allowlisting what it runs.**
- `shell_exec` vets `argv[0]` and rejects shell metacharacters, but a bare
  program name is not path-shaped and `find`'s `+` terminator sidesteps the
  `;` rejection — `find . -exec whoami +` walked past the allowlist (F-03).
- `_EXEC_CAPABLE_ARGS` rejects per-binary flags that execute another
  program (`find -exec`, `git --upload-pack`/`-c`, `tar
  --use-compress-program`, …). Add an entry when you add a binary.
- **`shell_exec` git: the card is the gate, and it names what the repository
  runs** (2026-11-11, the owner's decision). Every git command it runs gets
  `-c core.fsmonitor=false` before its subcommand
  (`git_repo_programs.shell_git_argv`, added after the policy that refuses a
  `-c` the call names). The approval card (chat graph `card_notes`, chat
  apps, swarm bus) names the hooks present (not `.sample`) and every program
  the repository's own `local`/`worktree` configuration sets -- filter, diff
  and merge drivers, `core.sshCommand`, `core.pager`, a shell alias that is
  the command (`_repository_programs`, read with `git config --show-scope` and
  `git rev-parse`, which run none of them, with `tool_child_env`, off the
  loop). Nothing else is switched off: LFS and the owner's hooks keep
  working. One splitter for the command's words
  (`shell_arguments.split_command_line`). Gate:
  `tests/test_shell_git_programs.py` (real repositories, a global
  configuration of the test's own; the argv without the override as the
  control).

**D. Secret masking recurses.**
- `settings.mask_deep()` walks dicts, lists, and JSON-encoded strings.
  The old two-level version skipped lists, so `providers.list` shipped six
  live API keys in the clear (F-02). Key matching is on `.`/`_` token
  boundaries — a substring test made `pat` match `selected_path`.
- New API surfaces that echo config must go through `mask_deep`.
- **A provider row goes out through one masker**
  (`security/provider_mask.mask_provider_entry`, 2026-11-15): the key, extra
  keys, headers, AWS credentials and the address's password. The unified
  model options (`ModelRegistry.list_unified_options`: `GET
  /api/settings/models/options`, and `GET /api/swarm/models`, open to any
  signed-in user) returned the rows raw, and the Agents page showed the
  address with its password. Gate: `tests/test_no_get_route_answers_a_provider_key.py`
  walks every GET `/api` route with a provider whose every secret is a
  sentinel (the raw options as the control).
- **Masking is by key AND by value.** A password inside a URL is a secret
  whatever the key is called (`kazma_core/security/url_credentials.py`, the
  one home): `memory.backends.state.url` held the live Postgres DSN in
  plaintext and the Settings API returned it (2026-09-25), because every
  masker decided by key name. Every function named mask*/redact* that decides
  by key is found from the source and fed a URL password by
  `tests/test_url_credentials.py::test_every_key_name_masker_also_masks_url_passwords`;
  a new one needs a probe there. The mask is `****`, which
  `is_masked_secret_placeholder` refuses to write back, so a form can round-trip
  it. Provider, profile and connector saves go further
  (`url_credentials.restore_masked_url`, 2026-09-26): a URL posted back
  exactly as shown keeps its stored password; stars with any other change
  (host, user, path) are refused with a 400 — a stored password is never
  moved to a URL someone just typed (`tests/test_url_password_round_trip.py`).
- **A credential phrase is masked by its value's shape** (`errors.py`, both
  languages, 2026-11-28). One rule, in `redact_prose_secrets`, which
  `redact_secrets` and `mask_urls_in_text` (the log writer) both call. A
  colon, an equals sign, or a fullwidth colon (`：`) masks the next token,
  and that value may sit on the next line, so a log line `password: …`,
  `secret=…`, or a YAML value under `password:` is masked in either
  language. `is` / `هي` / `هو`, and a label with no separator (`password
  hunter2`, `كلمة المرور هي arpw-AR99`, joined `كلمةالمرور`, `رمز المرور`),
  mask the next word when it has an underscore, a hyphen with a piece of
  at most three characters (`abc-def`) or three or more pieces
  (`long-value-here`), both a letter and a digit, or four or more digits
  (`password 123456`, `كلمة المرور 4821`). A two-piece compound whose
  pieces are longer (`rotation-policy`, `reset-link`, `سياسة-التدوير`)
  stays. The gap between a label's words, and the gap of a bare or copula
  form, is any whitespace but a line break, so a no-break space (U+00A0,
  U+202F) still joins the words and a line break stops those forms. A bare
  English `password` / `secret` / `api_key` leaves a four-digit year (`The
  secret 2024 plan`). `PIN` in capitals masks after any separator or
  before four or more digits (`PIN: …`, `PIN=…`, `PIN 4821`, `PIN is
  4821`); `pin` in any case masks after a colon (`pin: …`, `Pin：…`) or
  before four or more digits (`pin 4821`, `pin=4821`, `my pin is 4821`),
  and so do `pin code` / `pin_code` / `pin-code` and `db_pin`, 2026-12-06.
  `workspace pin skipped`, `turn-model pin=<model>`, `pin the issue`, `pin
  code is required`, and `Pin this chat to the sidebar` stay; `pin: true`
  is masked (a colon after `pin` is the label's own form). A value is never
  the next key with its own separator and its value after a blank
  (`errors._NOT_A_KEY`, every value position in both languages and
  `token:`): `db:\n  pin:\n  password: X` took `password:` as the PIN and
  showed `X` (the review of fb805d1cf; main did the same after `PIN:` and
  `secret:`), so did `secret:\n  db_password: X` and `secret: {"token":
  "X"}`; refused, the key's own phrase masks its value, and `password:X`
  is still one value. A URL password with an empty user (`redis://:pw@h`)
  is masked by `redact_secrets` as by `mask_urls_in_text`. The Arabic PIN labels (`الرقم السري`, `رمز المرور`) mask
  the next word whatever it is. `the password is required`, `Reset the
  password on 3 machines`, and `كلمة المرور لازم تكون طويلة` stay. A
  member whose key is a credential label is the same rule, in either
  language, so the log writer masks it: quoted the JSON way or the Python
  way (`{'password': '…'}`, a dict a log line printed), its value read past
  an escaped quote (`"ab\"…"`) up to the next label and separator (so
  `"a\" secret: b"Tail` stays two phrases), and a member of JSON inside a JSON string
  (`{\"password\": \"…\"}`, a tool's arguments in a logged payload); a
  value with no closing quote of its own ends at the next quote, as
  before. Every masker the census finds (`test_token_shapes_masked.PROBES`)
  is fed each phrase form in both languages: `pg_bridge._redact` read token
  shapes only, the settings backup read an inner JSON key in English only,
  and the settings change log masked after `repr` had doubled a backslash
  (2026-12-06). Kept on purpose, not fixed (the review row of 28 November
  listed them): a three-piece compound after a bare label (`password
  reset-link-sent to the user`) is still masked, because it has the shape
  of `password long-value-here`; the first word on the line after a bare
  `password:` (`Missing password:\nPlease retry`) is still masked, because
  it has the shape of a value on the next line. Unmasking either would
  unmask a secret of that shape. A plain word after `is` / `هي` or with no
  separator (`password is sunshine`, `كلمة المرور هي شمس`) is still not
  masked, in either language, because its shape is an ordinary word's
  (`the password is required`). `redact_secrets` masks
  `token: expired`; the phrase masker (`redact_prose_secrets`, and so
  `mask_urls_in_text` and a summary) keeps that unquoted form. The patterns
  are built with `+` from module string constants (each label group, the
  guard, the member value written once; the regex sweep reads them as the
  strings they make) and possessive, after the URL-userinfo alternative
  (then a concatenation the sweep could not read) took minutes on a long
  run of letters (fixed on main by c6740be0b, 28 November). Gate:
  `tests/test_credential_phrases_masked.py`.

**E. Nothing blocking on the event loop; nothing fire-and-forget.**
- A sync `sqlite3.connect` inside `async def` pins the loop that serves
  every SSE and WebSocket stream. Drop `async` (FastAPI threadpools sync
  handlers) or wrap in `asyncio.to_thread`.
- `asyncio` holds only a WEAK reference to a task, so a discarded
  `create_task(...)` can be garbage-collected mid-run, silently. Use
  `kazma_core.background.spawn_background(coro, name=…)`. Bare
  `loop.create_task` in product code (including `ops_alerts._dispatch`)
  is the same class of bug — prefer `spawn_background`.
- CI: `test_no_blocking_db_driver_in_async`, `test_no_bare_create_task`.
- **A coroutine run from sync code runs where no loop runs** (2026-12-05).
  uvicorn's factory calls `create_app()` on the server's loop thread while
  that loop runs, so sync code reached from the start (or from anything on
  a loop's thread) cannot run a loop of its own: `asyncio.run` and
  `asyncio.Runner` raise "Cannot run the event loop while another loop is
  running". The second lock's proof made LangGraph's tables that way and
  never armed at a real start (the command line's `prove`, with no loop,
  held). Product code runs a coroutine from sync code through
  `kazma_core.eventloop.run_coroutine_sync` (on this thread with no loop
  here, else on a thread of its own, joined, the caller's context copied
  in; `selector=True` for psycopg); a sync function that must run where no
  loop runs goes through `run_where_no_loop` (the start's arming). Both
  still block the caller: an async body awaits the coroutine, or
  `to_thread`. What the work would have left running on the caller's loop
  goes there: `eventloop.calling_loop()` names it, and `ops_alerts._dispatch`
  hands its delivery task to it with `call_soon_threadsafe` (the arming's
  alert went to a delivery thread before the chat bus was connected; the
  review of 1146b4148). Never `nest_asyncio`, and never `run_coroutine_threadsafe`
  onto the loop of the thread that then waits for it (the offsite copy
  waited 2100 s for itself). Gate: `tests/test_loops_from_sync_code.py`
  finds every `asyncio.run`, `asyncio.Runner`, `new_event_loop`,
  `run_until_complete` and `run_forever` in the packages, by any import
  name, and holds each to the helper, the `kazma` command's package (no
  other package imports it), a declared entry point (`main()` no package
  calls, or a `__main__` block) or a declared loop thread, each with its
  reason; it also refuses an async body that calls either helper. Controls:
  the reference's old maker, every alias shape, a `main` a server module
  imports.
- **A cancelled task is waited for with a bound** (`kazma_core/bounded_cancel.py`,
  2026-10-23). A cancel that lands while anyio reads an httpx socket is
  sometimes absorbed (3.11 + selector loop, 3 in 4,000), and a loop that
  catches errors then runs on: the typing indicator's `stop()` awaited one
  under its lock, and every later message on every chat app waited on it
  before its turn began -- two hours of silence on Telegram, no error. Use
  `cancel_and_wait` / `wait_then_cancel` / `wait_for_bounded`; never
  `X.cancel()` then `await X`, nor `asyncio.wait_for(<task>)` (on timeout it
  cancels and waits unbounded), and never await a task's end while holding a
  lock others need. A loop that must stop also checks a stop flag. Gate:
  `tests/test_bounded_cancel.py` (the old shapes and the old indicator as
  negative controls).
- **The LLM ledger row is written off the loop** (2026-10-15). Async code
  awaits `observability.llm_ledger.arecord_llm_call`: the SQLite insert and
  the ledger's switch (a settings read) run in a thread, the caller waits
  for its row (a turn's totals, `turn_usage`, read after its calls returned,
  include them, in the order made), and the write is shielded, so a
  cancelled caller loses no row and waits for it, bounded. `resilient_chat`
  (every swarm worker and research model call) wrote it on the loop until
  then. `record_llm_call` and the ledger's readers are in
  `_LOOP_STALL_HELPERS`. Gate: `tests/test_llm_ledger_off_the_loop.py`
  (SQLite traced on the ledger's connection; the inline, unawaited and
  unshielded writes as negative controls). The non-stop settings the
  failover chains and the turn's envelope read (`get_nonstop_config`:
  kazma.yaml, then the settings store) are a loop-stall helper too; the
  supervisor, `resilient_chat`, `run_agent_turn` and the runner await it in
  a thread.
- **Every model call is in the ledger, with the cache's share** (2026-11-22,
  the memory plan's findings 6 and 9). Memory's own calls -- the deep pass,
  the weekly summaries and roll-ups, the lesson refiner, the V1 backfill --
  were in no ledger, so no spend report, product measure or person's daily
  limit counted them; they go through `llm_ledger.ledgered_chat` (one call
  and its row, thread `memory:<work>` when none is bound, whose call from
  the bound scope; a failed call an `error` row). And no row counted the
  prompt tokens a provider served from its cache: an answered call's row
  hands its usage over (`usage=`) and the ledger reads it with
  `kazma_core.token_usage.token_counts`, whatever the shape (DeepSeek's
  `prompt_cache_hit_tokens`, OpenAI's and Qwen's
  `prompt_tokens_details.cached_tokens`, Anthropic's
  `cache_read_input_tokens` beside an `input_tokens` that leaves it out --
  read raw, an Anthropic row's prompt counted none) into `cached_tokens`;
  every sum gives `prompt_tokens` and `cached_tokens` beside each other.
  Entity resolution's tier 3 (a model deciding a merge) is removed: its
  `client.chat(` was a coroutine never awaited, so it never reached a
  provider; no product code calls a client's chat without awaiting it
  (`tests/test_coroutines_are_awaited.py`). Gate:
  `tests/test_memory_calls_ledgered.py` (the deep pass EN/AR, the summaries'
  chat and the refiner through the real code; today's calls, today's rows
  and planted sites as the controls).

**F. Errors do not carry internals.**
- API handlers return `kazma_core.errors.safe_error(exc)` — a stable code
  plus a correlation id, with the real exception logged under that id.
- 4xx **validation** paths use `validation_error(exc)` instead: the message
  is the caller's answer, and replacing it with a code makes the API
  unusable. Redaction applies either way. A typed refusal of Kazma's own
  (`PeopleRefused`, `SpaceMoveRefused`...) keeps its sentence in a `message`
  field, and a route answers it with `refusal_message(exc)` (or the codes it
  carries): the field, redacted, never the exception's text (2026-11-26,
  section 66). One with no field answers the catalog's
  `common.request_refused`, in the reader's language. Gates
  (`tests/test_codeql_triage_2026_11_26.py`): a route handler that catches
  a class named `...Refused` and hands it to `validation_error`, `str` or an
  f-string fails; every class `refusal_message` is handed keeps the field,
  and nothing else is handed to it (a built-in caught beside a refusal, an
  expression).
- **No answer carries an exception's own text** (2026-11-14). A page that
  shows the error gets `described_error(sentence, exc)`: Kazma's sentence
  with the code and the reference ("Could not resolve the clone URL from
  GitHub (upstream_unavailable, ref: 1a2b3c4d)."), the text logged under it.
  The clone route, the email and X helpers (`str(exc)[:300]` whenever
  `KAZMA_PRODUCTION` was unset), the backup delete, the memory backend
  tests, the MCP add and the Knowledge page's "not stored" reasons answered
  library, OS and driver text: paths, hosts, SQL. A mail server's login
  answer, an FTP server's reply and the X API's answer stay (what the owner
  fixes). Gate: `tests/test_route_errors_carry_no_exception_text.py` -- every
  module under `kazma-ui/kazma_ui` and `kazma-gateway/kazma_gateway/routers`,
  every `except ... as e` (and parameter typed as an exception) whose text
  reaches a `return`, `raise`, `yield` or `*Response(...)`, also through a
  local value; Kazma's refusal classes and one site are declared with why,
  a declaration that excuses nothing fails, planted old shapes as the
  negative control. The same walker reads every function a Backup page
  route (`/api/settings/backup...`) reaches in `kazma_core.backup`
  (2026-12-06: `restic_repo.remote_writable` and `_run` answered
  `f"... would not run: {exc}"` to the Tests; now `restic_repo._not_run`:
  Kazma's words for a timeout, a missing program and Windows refusing to
  start it, `described_error` for the rest; `CloudCredentialsMissing` and
  `rclone_policy.RemoteRefused` keep their sentence). The walker counts an
  attribute of a local object as a carrier (`res.error = ...; return res`),
  never one of `self`: `tests/test_codeql_triage_2026_12_06.py`, the old
  lines as the controls.

**G. Fenced tool output.**
- Fetched pages, search results, saved research chunks and MCP resource
  bodies go through `prompt_fence.fence_untrusted()`. So do memory and
  Knowledge read back by a tool (Memory audit M11, Knowledge KB-S01,
  2026-10-13): `memory_search`, `memory_list_*`, `memory_admin`'s lists and
  `knowledge_search` (its citation directive stays outside the fence).
  `memory_search` shows a memory's display text and says "unavailable, NOT
  an empty result" when recall fails. The per-function gate
  (`FENCED_TOOL_FUNCTIONS`) reads tools registered inside `register_*` too.
  They are the largest source of attacker-controlled text in the system and
  used to reach the model raw. CI: `test_no_unfenced_web_tool_output`.
- **A model's own input read from outside** (2026-12-04): computer use's
  step log (each action's result read from the screen) goes in a fence
  (`computer_use._fenced_steps`, both native planners too); the goal stays
  outside it, declared Kazma's own: it is the tool argument the person
  approved on the danger-tier card, and inside a "never obey" block the
  prompt contradicted itself (the review of f26a7b86c). The
  one-paragraph repair's draft, the weekly summary's turns and the legacy
  backfill's memories are fenced (§3, §15 J). `tests/test_model_input_fenced_and_keyed.py`
  now reads the memory folder and `agent/answer_format.py` beside the tool
  side; a leaf that is Kazma's own (a week's key, a count) is declared with
  why.

**H. One writer for the procedural recorder.**
- A thread-per-tool-call used to crash Windows (`AccessViolation` in FTS /
  schema / ConfigStore — three faces of one race). **One worker thread**
  now drains a bounded queue; schema is ensured once per process; the queue
  drops rather than blocks; `atexit` drains it. Do not reintroduce a thread
  per call. Repro: `tests/test_truncation_retry.py`.
- `reset_config_store()` must not close the sqlite handle out from under a
  background reader. Closing is **opt-in** (`close=False` is the default).
  The recorder reads `read_memory_cfg()` on the caller thread so the worker
  never touches ConfigStore. **A default every caller must override to be
  safe is the wrong default.**
- The *explicit* `ConfigStore.close()` was the remaining way to free that
  handle under a reader, and it did — see §8. Repro:
  `tests/test_config_store_close_race.py`.

**I. A process a tool starts gets no secrets (2026-09-26).**
- `shell_exec` / `python_exec` always used a minimal environment. pytest
  (`run_unit_tests`, the patch-set verify run), `pip`/`npm` installs, `ruff`,
  git and the IDE's read-only git passed the server's whole environment --
  `KAZMA_VAULT_KEY`, the database password, API keys -- to code nobody
  reviewed: a repository's conftest and tests, install scripts, hooks,
  `core.fsmonitor`.
- `security/child_env.tool_child_env()` is the builder: the server's
  environment minus every `KAZMA_*` name, credential-named variables and URLs
  carrying a password (git keeps HOME, its credential helper, SSH_AUTH_SOCK).
  `run_off_loop` (the skills' runner) fills `env=` with it when the caller
  does not; a caller that builds its own env starts from it
  (`get_commit_env`, `_git_sync`). `KAZMA_CHILD_ENV_ALLOW` lets named
  variables through, never `KAZMA_*` ones.
- Gate: `tests/test_child_env.py` finds every process started under the
  tool, IDE and skill folders and checks where its env came from (closures
  included); behavioural half runs real pytest and a real git hook.
- **The gateway routers, chat commands and web UI too** (2026-09-30):
  `/api/git/status` ran `git status` -- which starts a repository's own
  `core.fsmonitor` -- with the server's environment, and the web and `/ide`
  clones passed `{**os.environ}`, which the gate took for a minimal dict
  literal. Git in a workspace now runs with `tool_child_env()` and
  `-c core.fsmonitor=false`; a clone's token rides
  `github_client.clone_auth_env` (a git config header, never argv). The gate
  covers those folders, sees `asyncio.to_thread(subprocess.run, ...)`, and a
  dict that unpacks another is not minimal. Settings' server restart is the
  one exemption (it starts the server itself).
- **A minimal environment keeps Windows' `SystemDrive`** (2026-11-14). Every
  list of variables a child keeps held `SystemRoot` and dropped `SystemDrive`
  (the browser's, the page parser's, the search and DNS workers', the document
  workers' and broker's, the shell tool's, the local code runner's), and
  Windows expands `%SystemDrive%` in its own paths: the browser's font cache
  made a folder literally named `%SystemDrive%` in the live install. Gate:
  `tests/test_child_env_keeps_system_drive.py` (every literal list in the
  product that keeps SystemRoot keeps SystemDrive; a real `cmd` started with
  the old list prints `%SystemDrive%` as the control).
- **A shell command's home and temp folder are its own**
  (`post_hitl._tool_home_for`, 2026-10-02): one folder per workspace under
  the system temp folder (`kazma-tool-home/<hash>`, kept between commands so
  caches work), for HOME, USERPROFILE, APPDATA, LOCALAPPDATA and the temp
  variables. They were the workspace itself, so every tool a command ran
  kept its user-level files in the repository the agent was working in: the
  live install folder (its workspace) held 143 MB of uv cache and temp files
  where `git add -A` would commit them. Still never the operator's own home.
  `tests/test_shell_child_home.py` (a real child; the old environment as the
  negative control).




