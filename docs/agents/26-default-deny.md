<!-- AGENTS.md, piece 26-default-deny. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 26. Default-deny boundaries

**A. Peer trust and request handling**

- Restrict credential-free admin cookies to trusted loopback peers, decided only by `peer_integrity.loopback_peer`. Apply `auth._peer_trust_allowed` equally to `_should_auto_issue_cookie()` and `websocket_is_authenticated()` (`tests/test_audit_2026_08_29_regressions.py`).
- Honor forwarded client and protocol only from `KAZMA_TRUSTED_PROXIES`. Match CIDRs through `auth._is_trusted_proxy`, discarding wildcards.
- Deny proxy peer trust unless `KAZMA_LOOPBACK_AUTOLOGIN=1` explicitly opts in. Preserve direct-client handling (`auth._peer_trust_allowed`).
- Key rate limits, login throttling and audit logs through `auth.client_address(request)`. Require `KAZMA_AUTOLOGIN_HOSTS` listing for local .local, .lan and .test names.
- Latch unexpected forwarded headers via `_note_forwarded_headers()`, revoking peer trust for process lifetime. Expose `proxy_health()` at `/api/auth/status`.
- Disable launcher forwarding via `proxy_headers=False`. Capture `auth.TCP_PEER_SCOPE_KEY` in outermost `kazma_ui/proxy_headers.py` before applying declared proxies. Test real ASGI layers (`tests/test_forwarded_headers_peer.py`).
- Apply one limit before authorization. Reject oversized lengths unread with 413 and stop chunked bodies at limit (`kazma_ui/body_limits.py`).
- Allow 64 KiB before sign-in and 2 MiB authenticated. Declare larger exceptions in `_route_body_limits` (`tests/test_request_body_limits.py`).
- Place `ClientGoneMiddleware` immediately inside forwarded headers. Suppress only isolated `ClientDisconnect` after confirmed disconnect before response completion. Log once at DEBUG (`tests/test_client_gone.py`).
- Propagate cancellation, mixed groups and underlying failures. Re-raise disconnects before broad body catches, remove partial files and record 499 without responding (`tests/test_client_gone.py`).
- Enforce roles on every credential except shared secret, including single-operator mode. Default API tokens to operator and align `admin_decision` (`tests/test_api_token_roles.py`).
- Restrict install-wide credentials, workspaces, folders, chat apps, divisions and model writes through `platform_rbac._ADMIN_WRITE_PREFIXES`. Cover credential, workspace and process sinks (`tests/test_install_wide_writes.py`).
- Reject masked keys paired with changed addresses across profiles, providers and checks via `url_credentials.same_address`.
- Authenticate first. Defer unsupported methods to router 405 across role, demo and space checks using `request_path.method_not_served` (`tests/test_wrong_method_answer.py`).
- Evaluate `request_path.judged_path` throughout. Refuse decoded question marks and hashes (`tests/test_gates_judge_the_routed_path.py`).
- Group IPv6 by /64 with `rate_limit.address_key`. Charge full PBKDF2 per refused local login and cap each throttle table at 4,096 (`tests/test_login_tables_bounded.py`).
- Never allocate on reads. Evict stale keys, then the oldest key of the network holding most (IPv6 /48, IPv4 /24); never refuse for room (`tests/test_login_tables_bounded.py`).
- Ignore attempts lacking password and secret. Count names only with passwords. Separate real `platform_rbac.get_user` accounts and equivalent decoy windows (`tests/test_login_tables_bounded.py`).

**B. Approval**

- Classify every registered tool read, write or danger in `TOOL_TIERS`. Gate unknown tools in `requires_approval()` (`test_every_registered_tool_has_a_tier`).
- Declare destructive, outbound and credential tools danger in `CANONICAL_DANGER_TOOLS` and `kazma.yaml`. Let `require_approval_for` only add requirements (`test_danger_tools_are_gated`).

**C. Program arguments**

- Validate executable and metacharacters in `shell_exec`. Extend `_EXEC_CAPABLE_ARGS` for each allowed binary to reject program-launching options (`tests/test_audit_2026_08_29_regressions.py`).
- Parse via `shell_arguments.split_command_line`. Reject caller git overrides before `git_repo_programs.shell_git_argv` adds `-c core.fsmonitor=false` before every subcommand. Disable hooks via `git_read.no_hook_settings`.
- Disclose configured hook commands, drivers, SSH commands, pagers and invoked shell aliases across approval surfaces. Omit hook files (`tests/test_shell_git_programs.py`).
- Inspect local/worktree configuration off-loop through `_repository_programs` using `git_read.read_env` without executing discovered programs (`tests/test_shell_git_programs.py`).

**D. Secret masking**

- Mask all returned configuration recursively via `settings.mask_deep()`, including `providers.list`, dictionaries, arrays and JSON strings. Match key tokens on dot/underscore boundaries.
- Mask provider keys, extra keys, headers, AWS credentials and address passwords through `security/provider_mask.mask_provider_entry` on every surface (`tests/test_no_get_route_answers_a_provider_key.py`).
- Mask by value and key, including empty-user URL passwords. Probe each new masker in `tests/test_url_credentials.py::test_every_key_name_masker_also_masks_url_passwords`.
- Reject `****` writes via `is_masked_secret_placeholder`. Restore passwords only for unchanged profile, provider and connector URLs. Reject altered masked URLs with 400 (`url_credentials.restore_masked_url`, `tests/test_url_password_round_trip.py`).
- Share `redact_prose_secrets` between `redact_secrets` and `mask_urls_in_text`. Mask the next token after colon, fullwidth colon or equals, including next-line values.
- Handle English and Arabic bare labels and copulas with nonbreaking whitespace but no line breaks. Preserve ordinary words and bare English years (`tests/test_credential_phrases_masked.py`).
- Mask underscores, mixed letters/digits, four-plus digits and hyphenations with three-plus pieces or any piece up to three characters (`redact_prose_secrets`).
- Mask uppercase PIN after separators. Mask all PIN variants after colons or before four-plus digits. Preserve ordinary pin instructions (`tests/test_credential_phrases_masked.py`).
- Cover pin code, pin_code, pin-code and db_pin. Mask any word following الرقم السري or رمز المرور (`tests/test_credential_phrases_masked.py`).
- Prevent values swallowing adjacent keys via `errors._NOT_A_KEY`. Mask quoted Python, JSON and nested JSON members across escapes, respecting subsequent labels (`tests/test_credential_phrases_masked.py`).
- Mask unquoted `token: expired` through `redact_secrets` only. Accept conservative masking of three-part compounds and next-line values (`tests/test_credential_phrases_masked.py`).
- Build possessive patterns by concatenating shared module constants. Exercise every masker with bilingual phrases via `test_token_shapes_masked.PROBES` (`tests/test_credential_phrases_masked.py`).

**E. Event loop and background work**

- Make blocking handlers synchronous or offload blocking calls via `asyncio.to_thread` (`test_no_blocking_db_driver_in_async`).
- Retain named background work through `kazma_core.background.spawn_background`. Avoid bare task creation including loop methods (`test_no_bare_create_task`).
- Bridge synchronous coroutine callers via `kazma_core.eventloop.run_coroutine_sync`, using selector mode for psycopg. Copy context to joined threads when a loop runs.
- Use `run_where_no_loop` for loop-free synchronous work. Async callers await directly or offload. Never nest loops or wait on the calling loop (`tests/test_loops_from_sync_code.py`).
- Dispatch continuing work onto `eventloop.calling_loop()` via `call_soon_threadsafe` in `ops_alerts._dispatch`. Restrict loop creation to helpers, CLI and declared entrypoints/threads (`tests/test_loops_from_sync_code.py`).
- Bound task shutdown via `cancel_and_wait`, `wait_then_cancel` or `wait_for_bounded` outside shared locks. Check stop flags and avoid direct cancellation waits (`tests/test_bounded_cancel.py`).
- Await shielded ordered writes through `observability.llm_ledger.arecord_llm_call` with bounded cancellation joins. Offload switches, reads and `get_nonstop_config` under `_LOOP_STALL_HELPERS` (`tests/test_llm_ledger_off_the_loop.py`).
- Await every client chat (`tests/test_coroutines_are_awaited.py`). Ledger each call including failed memory work through `llm_ledger.ledgered_chat`, retaining bound scope or `memory:<work>` (`tests/test_memory_calls_ledgered.py`).
- Supply usage to `kazma_core.token_usage.token_counts`. Include provider cache reads in prompt totals, even when separate, and report cached tokens alongside every sum (`tests/test_memory_calls_ledgered.py`).

**F. Error responses**

- Return redacted stable codes and correlation IDs via `kazma_core.errors.safe_error`. Log underlying exceptions by ID and use `validation_error` for caller validation failures.
- Return typed refusal codes or redacted `message` via `refusal_message`. Fall back to localized `common.request_refused`. Keep refusal handlers type-specific (`tests/test_codeql_triage_2026_11_26.py`).
- Describe failures via `described_error` without exception text. Preserve actionable mail login, FTP and X replies. Justify exceptions (`tests/test_route_errors_carry_no_exception_text.py`).
- Check indirect carriers including response attributes and reachable backup helpers. Use `restic_repo._not_run` for launch failures, preserving typed cloud and remote refusals (`tests/test_codeql_triage_2026_12_06.py`).

**G. Fenced input**

- Fence fetched pages, searches, research chunks, MCP resources, memory and Knowledge reads with `prompt_fence.fence_untrusted()`. Declare nested tools in `FENCED_TOOL_FUNCTIONS` (`test_no_unfenced_web_tool_output`).
- Keep citation directives outside `knowledge_search` fences. Show display text in `memory_search` and distinguish unavailable recall from empty results (`test_no_unfenced_web_tool_output`).
- Fence screen-derived steps in both native planners via `computer_use._fenced_steps`. Keep the approved goal outside. Fence drafts, weekly turns and backfill memories (`tests/test_model_input_fenced_and_keyed.py`).
- Declare trusted internal model-input fields with reasons in `tests/test_model_input_fenced_and_keyed.py`.

**H. Procedural recorder**

- Use one worker, initialize schema once per process, drop overflow from the bounded queue and drain at exit (`tests/test_truncation_retry.py`).
- Call `read_memory_cfg()` on the originating thread. Default `reset_config_store` to `close=False` and lock explicit closes against readers (`tests/test_config_store_close_race.py`).

**I. Child processes**

- Derive tool, IDE, skill, gateway and UI child environments from `tool_child_env()`, including `run_off_loop` defaults and custom git environments. Exempt server restart (`tests/test_child_env.py`).
- Strip credential names, password-bearing URLs and all `KAZMA_*` variables. Honor `KAZMA_CHILD_ENV_ALLOW` only outside that namespace. Preserve git credential support (`tests/test_child_env.py`).
- Disable workspace git fsmonitor. Pass clone credentials only via `github_client.clone_auth_env` headers. Check closures, threaded launches and unpacked environments (`tests/test_child_env.py`).
- Preserve Windows `SystemDrive` wherever children retain `SystemRoot` (`tests/test_child_env_keeps_system_drive.py`).
- Give shell children persistent workspace-specific home, profile, app-data and temp paths under system `kazma-tool-home/<hash>` via `post_hitl._tool_home_for` (`tests/test_shell_child_home.py`).

