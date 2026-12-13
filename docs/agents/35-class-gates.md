<!-- AGENTS.md, piece 35-class-gates. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 35. Class gates

- Enumerate siblings from production sources, plant negative controls and fix violating code without weakening gates (`tests/test_static_gates.py`, §28).

**Shared decisions**

- Parse whole and interrupted fences only through `kazma_core.safety.prompt_fence.fence_spans` (`tests/test_fence_one_reader.py`).
- Use fail-closed `kazma_ui.auth.admin_decision` with existing response shapes. Detect additional accounts via `spaces.identity.accounts_besides_owner` and handle `IdentityUnavailable` explicitly (`tests/test_second_account_preconditions.py`).
- Load environment files only at entry points via `kazma_core.env_files.load_env_files`. Include scripts importing Kazma or declare exemptions with reasons (`tests/test_env_loading.py`).
- Parse untrusted XML through `kazma_core.security.safe_xml`. Apply child limits via `kazma_core.security.rlimits` without `preexec_fn`. Check UI writes through `window.kazmaSave`.
- Resolve process starts solely via `kazma_core.process_start`. Store owner stamps alongside start times. Match Linux boot IDs and ticks exactly including guard parity (`tests/test_process_start.py`).
- On macOS/BSD stamp current process, tolerate other starts within ten seconds and defer uncertain matches to leases. Allow Windows two milliseconds (`start_verdict`, `tests/test_process_start.py`).
- Resolve GitHub tokens and sources together via `github_client._token_and_source`, reading each source once. Return corresponding halves through `get_github_token` and `github_token_source` (`tests/test_github_token_source.py`).

**Route ownership**

- Declare owner, admin, combined or session rules for every thread/chat/session route, including body fields and handlers. Compare built routes with source (`tests/test_thread_route_policy.py`).
- Fail closed off-loop through `kazma_ui.thread_ownership`. Check session then thread record via `thread_ownership.caller_chat` before access. Use `refused_chat` for enforced whole-chat mutations (`tests/test_chat_memory_route_owner.py`).
- Scope research via `research_session.session_here` or `session_to_change` and sign-ins via `web_sessions.end_one_session`. Return indistinguishable localized 404s without disclosing foreign identifiers (`tests/test_chat_route_owners.py`).
- Check message, status and deletion ownership. Treat empty shells as missing under enforcement. Explain new-chat replacement only on explicit navigation (`tests/test_chat_reads_not_mine.py`).
- Scope every memory route to caller tenant and add a request case per route (`tests/test_memory_routes_tenant_scope.py`).
- Keep memory GETs write-free. Initialize schema once via `memory_api._conn()`. Avoid graph diagnostic access bumps (`test_a_memory_get_route_writes_nothing`).

**Asynchronous code**

- Bind loop variables through defaults or method arguments for deferred closures (`test_no_deferred_closure_reads_loop_rebound_names`).
- Preserve ContextVars via `asyncio.to_thread`, never `run_in_executor`. Make handlers without awaits synchronous. Offload blocking route, façade and tool bodies (`tests/test_static_gates.py`).
- Offload DNS through patchable `validate_url` outside owned acquisition paths (`test_no_blocking_dns_in_async_functions`). Pass threaded boot `shared_ssl_context()` to async HTTP clients (`test_async_http_clients_share_the_tls_context`).
- Exercise Knowledge and chat session routes with loop-detecting stores (`tests/test_kb_api_routes.py`, `tests/test_chat_session_routes_off_loop.py`).

**Interfaces and imports**

- Derive tool schemas from signatures via `kazma_core.agent.tool_schema`. Type list records with TypedDict keys, types and Annotated descriptions. Document dynamic mapping arguments (`tests/test_tool_parameters_name_their_keys.py`).
- Define document records in `kazma_core.documents.payloads`. Verify every key reaches rendered output (`tests/test_document_tool_records.py`).
- Require production reachability for modules or justify allowlisting (`tests/test_orphan_modules.py`). Import before every read across branches and exceptions, treating third-party imports as fallible (`tests/test_unbound_local_imports.py`).
- Avoid common parameter declarations in advanced PowerShell scripts. Require UTF-8 BOM for non-ASCII and redirect native stderr under Stop only through `Invoke-Native` (`tests/test_powershell_scripts_start.py`).
- Exercise `setup.ps1` in empty folders and past sync under Windows PowerShell using stderr-producing stand-ins (`tests/test_powershell_scripts_start.py`).

**SQLite**

- Keep connections autocommit or wrap every synchronous write in `with conn:`, including alternate opens and failures. Reserve saver connections for LangGraph (`tests/test_sqlite_kept_connections.py`).
- Require autocommit for retained aiosqlite connections. Serialize grouped `BEGIN IMMEDIATE` writes through `db.sqlite_session.write_transaction`. Roll back every explicit transaction on error (`tests/test_kept_connection_error_paths.py`).
- Read live SQLite through `db.sqlite_session.connect_read_only` using `mode=ro` regardless of WAL presence. Reserve `snapshot=True` for unwritten files, always pairing immutable with read-only (`tests/test_read_only_opens.py`).
- Justify every read-only URI and immutable snapshot through `DECLARED` and `SNAPSHOT` (`tests/test_read_only_opens.py`).

**Debt and stalls**

- Ratchet blind/silent handlers, `async_inline_db_calls` and `async_tools_never_await` downward including untracked files. Lower baselines alongside fixes (`tests/test_debt_ratchet.py`).
- Dump all threads after 15-second stalls, loop first. Rank first caller above storage such as `postgres_pool.execute` and count weekly (`kazma_core.observability.loop_stall`).
- Add blocking helpers to `_LOOP_STALL_HELPERS` and offload every async caller. Include workspace resolution, provider switching, credentials, chat writes via `store.transact` and MCP (`test_loop_stall_helpers_are_not_called_on_the_loop`).
- Offload path lookup and authorization together through `path_policy.resolve_and_check` or `tool_scope.resolve_in_scope`, including file-tool wrappers. Thread indexing and grant writes (`tests/test_static_gates.py`).
- Infer private synchronous wrappers transitively via `_module_stall_wrappers`. Require every product module in an area (`test_every_product_module_is_in_an_area`).
- Follow imported bindings, module attributes, self, cls and methods to fixed point through `_qualified_stall_helpers`. Exclude threaded nested definitions from parent calls (`test_an_area_reaches_no_helper_through_another_module`).
- Justify loop-aware helpers with proving tests in `_OFF_THE_LOOP_WHEN_ON_IT` and read-free sites in `_CALLS_THAT_READ_NOTHING_HERE`. Check unresolved receivers manually (`tests/test_static_gates.py`).
- Offload every settings access, including direct, bound and attribute receivers. Seed stall detection from store use (`test_the_settings_store_is_not_used_on_the_loop`).

