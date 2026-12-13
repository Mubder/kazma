<!-- AGENTS.md, piece 62-security-audit-2026-11. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 62. File, credential and sign-in boundaries

**Tools and repositories**

- Restrict extract saves to new plain Markdown or text notes under research or `KAZMA_RESEARCH_DIR`. Otherwise require gated file writes (`tests/test_extract_saves_are_notes.py`).
- Reject colons, protected or loaded names, hidden and generated folders case-insensitively. Check workspace containment (`tools/read_url.py`).
- Resolve every operand including short names, aliases, streams, links and wildcards. Check protected targets before approval and execution (`safety/shell_paths.py`).
- Classify executables in `WALKS` or `NO_WALK`. Screen traversals including implicit roots. Restrict Git subcommands and refuse tar volume scripts and remote archives (`tests/test_shell_exec_kazma_files.py`).
- Check `is_kazma_store` with write mode on every mutation. Protect readable configuration wherever loaded. Use real containment and prune links (`tests/test_kazma_config_files_protected.py`).
- Check all tree-changing Git commands before approval and execution. Refuse protected writes and unreadable change lists. Dry-run staging before commits (`tests/test_git_tree_writes.py`).
- Check fetched upstream before merging by hash and check rebases before push (`switch_refusal`).
- Bind YAML fallback to the install at construction. Treat workspace copies only as content (`tests/test_workspace_yaml_is_not_config.py`).
- Stash all generated markup until final pass. Restore newest first. Require single-token link and image addresses without whitespace, quotes, backticks or angle brackets (`tests/js/test_markdown_no_attribute_injection.js`).
- Parse real Git and uv subcommands after options. Reject unknown globals and blocked abbreviations. Check attached short-option values against path policy (`tests/test_shell_exec_subcommand_and_attached_values.py`).
- Disable external diff, textconv, pager, hooks, signature programs, fsmonitor and filter drivers (`tests/test_git_read_tools_start_no_repo_program.py`).
- Validate refs and revisions. Require configured remotes and separate positional operands with double dash (`tests/test_git_tool_refs_validated.py`).
- Reject network, device, embedded-drive and drive-relative paths before resolution. Recheck absolute results. Accept research download names only (`tests/test_remote_paths_refused_before_touching.py`).

**Secrets**

- Require approval every retrieval, store and delete. Hide and refuse Kazma-owned names including configuration, install and offsite credentials (`tests/test_vault_tools_kazma_secrets.py`).
- Apply registry exclusions by pattern including migration staging. Omit offsite secrets at every depth (`store_registry.kept_out_of_backups`).
- Never extract meta.env. Always remove it after export including retained staging folders (`tests/test_migration_leaves_no_vault_key.py`).
- Share approval redaction across surfaces. Preserve names and hash originals. Hide named and declared secrets and URL passwords (`tests/test_approval_cards_hide_credentials.py`).
- Vault every masked Settings key including install-scoped push credentials (`is_sensitive_config_key`).
- Apply `redact_secrets` to system logs including JSON, authorization credentials and Telegram tokens (`tests/test_system_logs_redact_secrets.py`).
- Restrict install environment files to owner before writing generated keys (`env_files.persist_generated_secret`).

**Access and sessions**

- Limit listing, lookup and takeover to sender-owned sessions. Reserve unowned sessions for admins unless `KAZMA_SESSION_OPEN_TAKEOVER=1` (`tests/test_session_takeover_needs_admin.py`).
- Always enforce authenticated session roles including single-user OIDC. Warn and fail closed on unreadable accounts. Reserve install mail and calendar connections for admins (`tests/test_session_role_always_enforced.py`).
- Compare API token hashes with `hmac.compare_digest`. Serve noninline chat attachments with no-store via `routes_chat_upload.shared_file` (`auth.py`).
- Parse security switches only through shared 1/true/yes/on logic. Require `factory_exposure_refusal` checks on unchecked binds (`boot_guard.env_flag`).
- Reject rebound hosts with authentication disabled. Allow single labels only for localhost, machine names and explicitly trusted hosts (`auth._open_mode_host_refused`).
- Give demo users operator privileges only. Require admin credentials for admin routes (`tests/test_demo_mode_admin_routes.py`).
- Expire sessions on deletion, disablement, role change or password reset (`tests/test_user_changes_end_sessions.py`).
- Match dashboard and voice socket roles to HTTP counterparts (`tests/test_websocket_roles.py`).
- Apply configured email, domain and group allowlists. Reject unverified email. Read all roles. Require nonce and rate-limit starts (`tests/test_oidc_who_may_sign_in.py`).
- Check senders before downloads and transcription (`tests/test_telegram_sender_checked_before_download.py`).
- Perform one PBKDF2 per local login and scope username throttles by address (`tests/test_login_timing_same_for_every_name.py`).
- Use `web_acquire.http.fetch_public` for remote image analysis (`tests/test_vision_fetch_is_pinned.py`).
- Start GitHub, mail and calendar sign-ins by protected POST. Require callback origin before storage. Return 409 with correct origin otherwise (`oauth_sign_in.py`).
- Bound runtime pending hashes. Set per-attempt HttpOnly SameSite=Lax callback cookies for ten minutes. Compare cookies constant-time before reading (`security/oauth_attempts.py`).
- Consume atomically once. Reject mismatched browsers, expired attempts and wrong providers. Localize errors. Follow HTTP(S) only and use `oauth_attempts.safe_return_path` (`oauth_attempts.take`).
- Use same-tab sign-in and same-origin opener policy. Forbid opener messaging. Allow only declared noopener MCP authorization with independent callback (`tests/test_no_popup_sign_in.py`).

**Infrastructure**

- Exclude secret filenames and .kazma directories at all depths (`tests/test_dockerignore_secrets.py`).
- Set explicit resource directives without default-src, HTTPS-only HSTS, resource and permissions policies. Remove Server header. Restrict scripts to self plus inline and Alpine evaluation (`tests/test_security_headers.py`).
- Restrict connections to self, own sockets and enabled validated LiveKit origins including applicable cloud hosts. Cache off-loop and refresh in background (`_livekit_connect_sources`).
- Ship local scripts, styles and modules. Record version, integrity and digest. Preserve bytes via `scripts/vendor_livekit.py`. Explain policy changes apply on reopening (`tests/test_vendor_livekit.py`).
- Match exact MCP preset versions to registry fixtures (`tests/test_mcp_catalog.py`).
- Checksum builds before other tools and recheck before signing. Install nothing in metrics token jobs (`tests/test_release_supply_chain.py`).
- Persist private `SEARXNG_SECRET` before compose startup using explicit environment file. Preserve user values. Treat placeholders and missing keys as incomplete setup (`container_services.ensure_secret`).
- Check running environment then mounted settings for placeholders. Warn at boot without paging and include in security report (`tests/test_searxng_secret_generated.py`).

