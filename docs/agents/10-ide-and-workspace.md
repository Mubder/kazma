<!-- AGENTS.md, piece 10-ide-and-workspace. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 10. IDE Subsystem (`kazma-core/kazma_core/ide/`)

**A. Workspace and file access**

- Resolve every tool, IDE, page and environment root by task scope, active row, configured pin, `KAZMA_WORKSPACE`, then data sandbox (`workspace.binding.resolve_active_root`).
- Seed from safe `KAZMA_WORKSPACE` or projects, never working directory. Validate and protect install-scoped `workspace.home`. Default to ~/kazma-workspace unless `KAZMA_WORKSPACE_HOME` overrides it (`workspace/projects_folder.py`).
- Call `path_problem` on create, selection and switching. Reject installation and data overlap including containing code. Suggestions may traverse ancestors only (`root_policy.validate_root`).
- Give each clone or implicit project one unique projects subfolder. Normalize names, use owner-repo fallback and increment collisions without overwriting (`new_project_dir`).
- Enforce separate nonowner roots. Use sandbox files or validated host projects. Recheck at use. Reject missing roots and shared overlap with owner projects (`spaces/project_folder.py`).
- Ask bilingually across installers, setup and settings. Preserve prior choices and elevation arguments. Announce unattended defaults. Skip upgrades (`tests/test_projects_folder.py`).
- Alert once naming every workspace inside the install. `move_to` activates the chosen folder and unregisters affected rows without moving or deleting files (`report_at_boot`).
- Pin tools and rebind workspace-bound MCP servers on active changes using `${KAZMA_ACTIVE_WORKSPACE}` (`notify_root_changed`).
- Normalize every read and write. Restore binding markers and placeholders for legacy sandbox arguments. Drop runtime fields. Display resolved commands (`mcp_servers_store._canonical_server`).
- Match exact shipped versions across YAML, catalog and registry. Pin bare stored commands, preserve explicit versions and declare shipped retirements (`tests/test_mcp_shipped_servers_pinned.py`).
- Write settings and runtime config. Batch removal markers with server lists, clear on readdition and restrict YAML rewriting to `move_plaintext_secrets` (`tests/test_mcp_servers_store.py`).
- Resolve unpinned workspace bindings off-loop. Preserve unrelated reconnect errors. Redact failures and remove stopped entries (`AsyncMCPManager.connect_from_config`).
- Share `server_enabled` and live start/stop methods across pages and commands. Apply saved changes immediately on the server loop (`tests/test_mcp_servers_live.py`).
- Keep MCP binding process-wide. Refuse mismatched task roots with guidance unless `KAZMA_MCP_SCOPE_GUARD=0` (`mcp/manager.py:execute_mcp_tool`).
- Normalize traversal, check symlink and junction containment and refuse stores and secrets even inside roots. Use write mode before mutations including external paths (`IdeService.resolve`).
- Probe all IDE readers including subprocesses, helpers, MCP, preview and public services. Recheck held paths during review and count omissions (`tests/test_ide_reads_refuse_kazma_files.py`).
- Screen before reading and purge existing protected entries on every `ensure_index` (`indexer._kazmas_own`).
- Resolve relative tool, skill, SQL and shell paths against active workspace. Refuse workspace root or ancestor deletion (`binding.resolve_tool_path`).
- Read exact text and preserve existing line endings through edits and restores. Use platform defaults for new files (`tools/text_newlines.py`).
- Restore only held files after write checks. Share `hunks.file_diff` across review and restore. Include newly created files (`tests/test_ide_checkpoint_hunks.py`).

**Git reads**

- Admit only `CARD_LESS` forms across IDE and agent tools. Send all other verbs, options, values and operands to exact-command `shell_exec` approval (`ide/git_policy.py`).
- Keep history formats bounded. Require cards for notes, reflogs, remote URLs, pathspec magic, noncommit objects and combined graph patches (`tests/test_git_reads_print_no_kazma_file.py`).
- Reject protected operands before execution. Never resolve network or device operands locally (`kazma_operand_refusal`).
- Use `READ_GLOBALS` without lazy fetch or replacement objects. Strip inherited Git variables. Bound child trees via `run_git` (`safety/git_read.py`).
- Apply shared environment overrides to reads and preapproval checks. Disable hooks, fsmonitor, pager, signature programs, external attributes, mailmap and all configured filter drivers (`read_config_env`).
- Classify Git settings against fixtures. Force `STATUS_SHAPE`, `NO_SUBMODULE_TREES`, `BLAME_SHAPE`, `SECTION_SHAPE` and `NO_NOTES` including dirty-submodule exclusion and ignored-revision reset (`tests/test_git_settings_start_nothing_and_quote_no_file.py`).
- Require accepted worktrees for contents. Restrict revisions to reachable branch, remote, tag or HEAD commits without shared notes history. Require existing safe blame targets (`run_card_less`).
- Exclude protected paths across worktrees before execution. Filter protected sections afterwards, count both exclusions bilingually and preserve pathless history with `--full-history --sparse` (`store_registry.kazma_exclude_pathspecs`).
- Route repository-dependent approvals through `/api/ide/run` or chat/TUI cards. Give agents the command. Return stdout, localized failures or diff differences. Log only masked stderr (`tests/test_git_reads_print_no_kazma_file.py`).

**B. IDE approvals**

- Delegate mutations, execution and gated Git to `LocalToolRegistry.execute()`. Prefer `file_apply_patch` for existing files (`IdeService._call_tool`).

**C. Environment notes**

- Include workspace, cached or remote repository, branch, GitHub authentication and tools. Keep the open file separate as `ide_context` (`build_env_context`).
- Use one current note per turn from web or supervisor iteration zero. Exclude base prompts. Give workers their own notes (`graph_helpers._ensure_environment_note`).
- Await threaded environment construction and include it in task context (`IdeService.send_to_swarm`).

**D. Task workspace**

- Propagate `workspace_id` through dispatch metadata and bind `workspace_scope` around `worker.dispatch()`. Default to global active workspace (`worker_dispatch.py`).
- Capture current root on new turns at both UI and core entries. Restore checkpoint scope for approvals and compaction (`agent.turn_workspace.turn_workspace`).
- Reject missing, invalid or legacy roots with fresh-turn guidance. Never infer from arguments or current selection (`tests/test_turn_workspace_resume.py`).

**E. Repository identity**

- Migrate identity columns idempotently. Persist URL, owner, repo, default branch and GitHub flag. Prefer `repo_for` cache (`stores/workspaces.py`).
- Use lazy shared `GitHubClient` with OAuth, PAT then environment fallback (`git_github_manager/tools.py`).
- Remove pull requests before limiting. Compare empty results with `open_issues_count` and warn about possible missing permissions (`github_list_issues`).

**E1b. History tools**

- Fence read-tier status, logs and diffs. Limit logs to 100. Require Git 2.44+, `tool_child_env()` and disabled fsmonitor (`tests/test_git_read_tools.py`).

**E2. Project files**

- Share tracked and nonignored files and `GENERATED_DIRS` across search, recent files and indexing. Walk for missing Git, nonrepositories or explicitly ignored roots (`tests/test_project_files.py`).
- Skip generated and dot folders for indexing and security reports. Keep search coverage of .github. Ignore AppData (`project_files.iter_project_files`).

**F. Transports**

- Share IDE services across `/ide`, TUI `EditorScreen` and `_try_ide_command` after swarm interception. Reuse `/api/chat/stream` for file-aware chat (`ide_api.py`).

