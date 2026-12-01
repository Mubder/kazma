<!-- AGENTS.md, piece 10-ide-and-workspace. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 10. IDE Subsystem (`kazma-core/kazma_core/ide/`)

The IDE is a transport-agnostic coding backend (Web, TUI, all chat platforms).
It is the **single source of truth** for file/exec/git/swarm operations on a
workspace. Three new modules; understanding their interaction is essential.

**A. Workspace root resolution — ONE ladder (binding SoT)**
- Public API: `kazma_core.workspace.binding.resolve_active_root()` (also
  `file_write._get_workspace` / `configure_workspace` for compat).
- Used by: all `file_*` tools, IdeService, workspace UI API, env_context.
- **Resolution precedence:** per-task `workspace_scope` ContextVar →
  **active WorkspaceStore row** → `configure_workspace()` pin →
  `KAZMA_WORKSPACE` env → `{data_dir}/workspace` default sandbox. A fresh
  store seeds its first active row from `KAZMA_WORKSPACE` (unless it is
  inside Kazma's install), else the projects folder (below): never the
  working folder. The row outranks everything after it, so a guess seeded
  once is kept for good (2026-11, §56; 2026-12-01, below).
- **The projects folder** (`workspace/projects_folder.py`, 2026-12-01). The
  owner's intent from the start: the workspace is the folder where Kazma
  creates and clones projects. On live it was the install folder (the first
  row, seeded 2026-07-17 from the server's working folder, rung 2), and on
  1 Dec Kazma's tools edited its own running code twice, ran pytest there
  and left folders that blocked deploys. One setting, `workspace.home`
  (validated, `settings_restore` SETTING, `workspace.` INSTALL scope,
  protected from the agent's config tools); with none, `default_folder()`:
  `~/kazma-workspace` (`KAZMA_WORKSPACE_HOME` moves the default: the test
  run's temporary folder; the container uses `/home/kazma/kazma-workspace`
  on the compose volume `kazma_projects`). One rule, `path_problem`: never
  inside the install (`store_registry.is_in_install_tree`: the checkout
  folder or anything in it but the data folder, and the install's code --
  the install block's wider answer, kept for these rules; the tools
  themselves refuse only code, `is_kazma_install_path`), never holding its
  code (`install_under`), never the data folder, in it or holding it
  (`inside_data`: on Windows and live the data folder is in the install
  folder; the 538b42073 review, L4). `root_policy.validate_root` asks it for every
  create, select and switch (suggestions pass `listing=True`: a folder
  holding the install may be walked through, never into). Every clone
  (`/api/github/repos/clone`, `/ide repo clone`) and every new project with
  no path (`/api/workspaces/create`, `init_git` for a repository) is a
  folder of its own in it (`new_project_dir`: a counter, never written
  over; any name maps to one folder, `.github` to `github`, and a clone
  falls back to `<owner>-<repo>`, so `con` is `octo-con`). With Spaces
  enforced, a space other than the owner's has its own folder as its
  projects folder and may not change the install's: a sandboxed space its
  files folder; a host space its project folder, its first workspace row
  checked by `spaces/project_folder.problem` (never its files folder under
  the data folder, which `check_at_use` refuses at every resolve: the
  review's H1), and with none a clone or create is refused
  (`no_space_folder`). A shared space's folder may not be in or hold the
  owner's projects folder (L5). Every
  install path asks with `EXPLANATION` (EN and AR): `kazma setup install`
  (after the port; `--workspace-folder`; `-y` takes the default and says
  where), `setup.ps1 -WorkspaceFolder` / `setup.sh --workspace-folder`
  (passed through, the elevation window too), the Windows installer's page
  (Browse; inside or holding `{app}` refused; skipped on an upgrade, which
  passes no folder), the `/setup` guide's step,
  and later the Workspace page and Settings -> System (one card,
  `components/projects_folder.html`) or `kazma setup workspace`. A workspace
  inside the install is said once at boot (`report_at_boot`, the alert
  `workspace.inside_install`, EN and AR, naming every registered workspace
  and where) and moved with one click (`move_to`: the folder kept and made
  the active row, the rows inside the install unregistered; no file moved
  or deleted). A folder chosen before is never replaced by an install run
  (`workspace_setup.choose_for_install` says how to change it). Until the
  move, the owner's own files in that workspace are worked on as before; the
  install block refuses only Kazma's code there. Gates: `tests/test_projects_folder.py` (a planted install
  root, never the real one; every clone site enumerated from the source,
  the old `~/kazma-repos` line as the control; the setup question in each
  install path; the words in both languages).
- **Binding bus:** `WorkspaceStore.set_active_workspace` →
  `notify_root_changed(root)` → pin tools + MCP rebind for
  `workspace_bound` servers (`${KAZMA_ACTIVE_WORKSPACE}` in command).
- MCP filesystem must NOT stay on a static `kazma-data/workspace` fossil
  after Switch Repo / clone. **Nor in storage** (2026-10-02): every read and
  write of the MCP store passes `mcp_servers_store._canonical_server` (a
  workspace-bound server is marked `workspace_bound: true`, and an old
  sandbox path in its folder argument goes back to the placeholder;
  `mcp_rebind.is_legacy_sandbox_arg` knows each spelling, the bare
  `kazma-data/workspace` included). The live settings held a pre-placeholder
  copy that won over kazma.yaml's by name, the MCP page showed it, and the
  next MCP edit wrote it over kazma.yaml. The page shows the command as it
  runs (`KazmaAgent.get_mcp_servers`). `tests/test_mcp_servers_store.py`
  (identity canonicalizer as the negative control). Storage holds
  configuration only: `_canonical_server` drops the runtime fields
  (`_RUNTIME_FIELDS`: status, connected, tool counts...), which `upsert`
  wrote into kazma.yaml for every server.
- **Every MCP server Kazma ships runs an exact version** (2026-11, supply
  chain). kazma.yaml ran `@modelcontextprotocol/server-filesystem` through
  `npx -y` with no version: each start ran whatever npm served. kazma.yaml,
  the catalog and `mcp_servers_store.SHIPPED_PACKAGE_VERSIONS` name one
  version (held equal, the catalog held to the registry record). The first
  boot copied kazma.yaml's list into the settings store, which wins by name,
  so installs follow two ways: a store still holding that copy takes today's
  at boot (`config_defaults` retires `mcp.servers`), and any stored command
  naming a shipped package bare is pinned by `_canonical_server`
  (`_pinned_command`), which every read and write passes; a version the
  owner wrote stays. Gate: `tests/test_mcp_shipped_servers_pinned.py` (every
  npx/uvx command in a shipped config pinned; the old kazma.yaml line, the
  canonicalizer without the pins and the boot without the declaration as
  negative controls).
- **The running server never writes kazma.yaml's MCP servers**
  (2026-10-02): it is a tracked file, and every page's MCP change left the
  live checkout modified, so a `git pull` touching kazma.yaml refused to
  merge (the swarm templates' lesson, §14). Writes go to the settings store
  (`mcp.servers`) and config.raw; a kazma.yaml server removed from a page is
  named in `mcp.removed_servers` (written in the same `batch_set`) and left
  out of the merge, and adding it again clears it. The one write left is
  `move_plaintext_secrets` swapping typed secrets for pointers
  (`_write_everywhere(rewrite_yaml=...)`, the file's own list kept). Gate:
  `test_only_the_secrets_mover_rewrites_kazma_yaml`
  (`tests/test_mcp_servers_store.py`).
- **The manager's connect pins, and keeps failures per server**
  (`AsyncMCPManager.connect_from_config`, 2026-10-02). A workspace-bound
  config no caller pinned (no `_resolved_workspace`) starts on the active
  workspace, read off the loop; the reconnect sweeper and Settings' Test
  passed the stored config and started the filesystem server on the literal
  placeholder. A call changes `connection_errors` only for its own servers:
  boot connects one server per call, each call cleared them all, and the
  sweeper -- which retries what is named there -- never retried an early
  failure. A stop drops the server's entry; the text is `redact_secrets`'d.
  One Start/Stop: `KazmaAgent.start_mcp_server` / `stop_mcp_server`, for
  the MCP page, Settings' switch (saved AND applied now) and `/config tools
  toggle` (run on the server loop from the resolver's thread). One "is it
  on": `mcp_servers_store.server_enabled`. `tests/test_mcp_servers_live.py`.
- **Per-task scope guard (deep-audit 2026-08-19):** MCP rebind is
  PROCESS-GLOBAL — a per-task `workspace_scope` does NOT rebind servers.
  `mcp/manager.py:execute_mcp_tool` fail-closes with an actionable error
  when a per-task scope targets a different root than the bound MCP root
  (kill-switch `KAZMA_MCP_SCOPE_GUARD=0`). Per-workspace MCP instances
  remain future work.
- Path-traversal protection: `IdeService.resolve()` does a string-level
  `normpath` `..` check + containment backstop (symlink/junction-aware).
- **Containment is not the store rule: every IDE read asks
  `is_kazma_store` too, inside the workspace** (2026-11-26, the review of
  that day's code-scanning triage). `resolve` asked the path policy only for
  a path outside the workspace, and the LSP request read a path inside it
  whole: on live the workspace is the install folder, and code completion
  offered the words of `.env`. Code scanning had reported that read (#53);
  it was dismissed because `resolve` "contains" it. `resolve` now refuses
  Kazma's stores and secret files wherever they are; the IDE MCP server's
  `read_file` / `search_code` and the TUI's file preview ask the same
  predicate. A save, a patch or a delete resolves with `write=True`, so
  Kazma's configuration (readable by every door) is refused before the
  tool and its card run. **Git with no card** (the IDE's git:
  `/api/ide/git`, the chat command `/ide git`, the TUI; the agent's
  `git_status`, `git_log`, `git_diff`) is an allowlist of forms, and
  everything outside it goes to the approval card (`shell_exec`, danger
  tier), which shows the exact command: an unknown verb, option, value or
  operand is asked, not refused (2026-11-27).
  `ide/git_policy.CARD_LESS` lists the forms: status; branch and tag
  listings; rev-parse; ls-files; describe, rev-list, shortlog, version;
  `stash list` without patches; log (a `--format` only of the placeholders
  it bounds: no `%N`, `%G`, `%g`, `%(...)`; a built-in pretty name only),
  diff, show and `blame` of one work-tree file. `remote` (its URLs can carry
  a password), `stash show`, `rev:path`, `:path`, a reflog selector,
  pathspec magic, `log -p --all` and `--graph` with a patch go to the card.
  A word that names one of Kazma's files is refused before anything runs
  (`kazma_operand_refusal`, the one predicate); a network or device operand
  is never resolved here. `safety/git_kazma_files.run_card_less` runs a
  form, every question with the read's own argv and environment
  (`safety/git_read.py`: `READ_GLOBALS`, `--no-lazy-fetch` and
  `--no-replace-objects`; the settings in the environment, never as `-c`,
  through one helper, `read_config_env`, which both doors and the check
  before a git command's card (`git_tree_writes`) use: `read_settings()`
  -- no hooks, fsmonitor or pager, each signature program a path that
  cannot start (`NO_PROGRAM_KEYS`), no attributes file or mailmap from the
  settings -- and each filter driver key the configuration lists, taken
  whole and emptied; status and the diff family with
  `--ignore-submodules=dirty` on the command line (`NO_SUBMODULE_TREES`,
  `STATUS_SHAPE`), which no `ignore` setting overrides, so no submodule's
  work tree is looked into; blame with `BLAME_SHAPE`,
  `--no-ignore-revs-file` among it; each git command run by `run_git`,
  whose timeout holds for the programs git starts; git's own variables
  dropped), and first judges one that prints contents: only in a work tree
  git itself accepts; every revision of a diff or show, and of a log with a
  patch, a commit (`<rev>^{commit}`) reachable from HEAD, a branch, a tag
  or a remote-tracking branch and sharing no history with a notes ref (a
  tree, a blob, a note, a stash entry or a commit no ref holds goes to the
  card); `blame` of a file that is
  on disk and not Kazma's at any work tree; a path the read names, not
  Kazma's. Kazma's paths are excluded at the source
  (`store_registry.kazma_exclude_pathspecs`: each name and place rule of
  the predicate as a `:(top,exclude,...)` pathspec, at every work tree;
  `kazma_excluded_among` answers the same for paths), every section whose
  path `kazma_paths_among` accepts is dropped after the run (what only
  contents decide, such as a SQLite file reached through a junction or a
  short name), and a line in the reader's language counts the items left
  out: the same read's names, without the exclusions, judged by both. A log
  or show with no path of its own keeps every commit it walks
  (`--full-history --sparse`). The shape is fixed (`SECTION_SHAPE`:
  `--no-color`, `--default-prefix`, `--no-relative`, `--submodule=short`,
  `--no-ext-diff`, `--no-textconv`, `--ignore-submodules=dirty`; `NO_NOTES`
  for log and show). The web
  route admits a card-less form as a read (`ide_effects`), so a read the
  repository check sends on comes back `needs_approval` and the page sends
  its command through `/api/ide/run`; chat and the TUI go to the card
  directly, and the agent's tools answer with the command to ask for. The
  answer is what git printed on its output; a read that fails says so in a
  sentence (`ide.git_read_failed`, EN and AR; the agent's tools give the
  exit code), and git's own error text goes to the log only, masked by
  shape (it can quote what a file holds). A diff asked with `--exit-code`
  or `--quiet` that finds differences answers them with a sentence
  (`ide.git_read_differences`), not a failure. Gates:
  `tests/test_git_reads_print_no_kazma_file.py` (the allowlist enumerated
  from `CARD_LESS`; every verb git lists and every option outside it asks;
  each way a file reaches what git prints, both doors; the old rule, each
  piece, a planted extra form and each dropped force flag as controls) and
  `tests/test_git_settings_start_nothing_and_quote_no_file.py` (git's own
  list of settings as data, `tests/fixtures/git_config_keys.json`, each
  that names a program or a file classified from git's documentation; all
  of them planted at once with signed commits of each format, every
  card-less form and the agent's tools run; then, by behaviour rather than
  by name, every setting git lists at once, at a program and at the Kazma
  file (those git refuses a text value for are data); filter drivers of
  names `-c` cannot carry, through both doors and the check before the
  card; the settings that reopen a submodule's work tree, from the
  configuration, an included file and `.gitmodules`; a submodule's own
  settings, a partial clone, settings that move what git reads; a read
  that never ends, cut with what it started; the installed git's list
  checked against the data; each override dropped as a control, the `-c`
  form, a bare timeout and the old answer as controls).
  The costs of the settings switched off, said plainly: a read that fails
  shows the sentence and its exit code, not git's reason (that is in the
  log); a project's `.git-blame-ignore-revs` is not applied by card-less
  blame; a submodule with changes inside it does not show as modified; the
  user's own `mailmap.file` and global attributes file are not applied (the
  work tree's `.mailmap` and `.gitattributes` are); the agent's reads need
  git 2.44 or newer.
  The cost: a user's own `.env`, databases and secret-named files are
  hidden from card-less reads too, and counted. The census counts as a read a
  process an IDE module starts (called or handed to a thread) and a call of
  a helper of the packages that reads a file itself (`read_exact` and its
  kin). Paths read again later ask again: the checkpoint review
  (`FileCheckpointStore.review`, `check_path_access` before each held path
  is read; `not_shown` counts what it leaves out, and the page says so),
  and the code index (`indexer._kazmas_own` before a file is read, not at
  every stat: about a millisecond a file; every `ensure_index` drops what it
  already held of a Kazma file, screened). A path
  `resolve` answers outside the workspace is asked in the caller's mode, a
  save's in write mode. Gate: `tests/test_ide_reads_refuse_kazma_files.py`
  (a census of every file read in `kazma_core/ide/` and every module that
  drives `get_ide_service()`, each declared with a probe that plants
  Kazma's secret files in the workspace; every public IdeService method is
  probed or declared with why it is no door; the control blinds the
  predicate and every probe finds the secret).
- **A relative path an agent tool is given means the active workspace**
  (`binding.resolve_tool_path`), the directory `shell_exec` runs in — never
  the server process's CWD. Every file tool, `check_path_access` and the
  skill tools resolved against the CWD until 2026-09-26; it only looked
  right because the live workspace IS the install folder. After a Switch
  Repo, `file_read("README.md")` read the install's README. Gate:
  `tests/test_tool_paths.py` (every tool that builds a path from its own
  parameter, behavioural runs from a CWD holding a same-named decoy).
  `file_delete` refuses the workspace root and its ancestors. The SQL tools
  (`sqlite_query`, `execute_db_query`, `inspect_db_schema`) joined them on
  2026-10-02 (`database_client._checked_sqlite_file`): their path parameter
  is `db_uri`, which the gate's name pattern did not match, and they opened
  it with `sqlite3.connect`, which was not on its list of openers; both are
  now.
- **File tools keep a file's own line endings**
  (`tools/text_newlines.py`): read exact, write `newline=""` in the file's
  existing style; a new file takes the platform default. Text mode turned
  every patched LF file into CRLF on Windows, and the checkpoint rollback
  wrote CRLF files back as `\r\r\n`. Tests: `tests/test_text_newlines.py`
  (bytes, both styles).
- **A checkpoint restore writes only a file the checkpoint holds**
  (`FileCheckpointStore._held_file`, 2026-10-01): the whole-file and the
  per-hunk reject (`restore_one`, `restore_hunk`) both take the file through
  the checkpoint's own list and `check_path_access(..., "write")`, and keep
  its line endings. `POST /api/ide/checkpoints/{id}/restore-hunk` wrote any
  path the request named, itself, in text mode. The review diffs exact text
  (`hunks.file_diff`, the one diff for review and restore, so a hunk index
  means the same hunk in both) and lists a file created after the checkpoint.
  `tests/test_ide_checkpoint_hunks.py`.

**B. HITL routing — no parallel write/exec path**
- All mutating/exec IDE operations (`write_file`, `apply_patch`, `delete_file`,
  `run`, `run_file`, `git`) delegate to `LocalToolRegistry.execute()` via
  `IdeService._call_tool()`. The HITL gate lives in `tool_registry.py:execute()`
  (§7B). Never call the underlying tool functions directly from the IDE layer.
  Prefer `file_apply_patch` for edits to existing files (not whole-file write).

**C. Awareness injection — `ide/env_context.py`**
- `build_env_context()` resolves workspace root, repo slug (from WorkspaceStore
  cache or `git remote`), branch, GitHub auth, and available tools into a
  markdown block.
- It is the turn's `environment` note, current, ONE copy a call: the web
  transport adds it (`sse_chat/` package, voice), and the supervisor builds it
  at iteration 0 for a turn that arrives without one -- the chat apps, a
  scheduled task, a child graph (`graph_supervisor`,
  `graph_helpers._ensure_environment_note`). Workspace switches take effect at
  the next turn (a turn note since 2026-09-29, §43). It is never part of the
  base prompt: `agent_runner.py` baked the block it saw at server start into
  the base prompt until 2026-11-15 -- a second copy on the web, and the chat
  apps' only copy, stale after Switch Repo. Every dispatched worker prompt
  gets its own (`worker.py`). The IDE chat's open file is its own turn note
  (`source="ide_context"`), never glued to the question.
- `IdeService.send_to_swarm()` attaches the env block to the task `context` —
  never drop this or workers lose workspace awareness. It awaits the
  threaded `build_env_context` (2026-10-02): it ran the blocking builder (two
  git probes of up to 4 s, a store read) on the event loop "on purpose" from
  2026-08-27. `_build_env_context_sync` is a loop-stall helper now, so no
  async code calls it again (`tests/test_ide_send_to_swarm.py`).

**D. Per-task workspace targeting — `ide/workspace_scope.py`**
- `workspace_scope(workspace_id)` is an async context manager backed by a
  `ContextVar`. `worker_dispatch.py` wraps `worker.dispatch()` in it when a
  `SwarmTask` carries `workspace_id`.
- `_get_workspace()` consults the scope FIRST, so concurrent tasks can target
  different repos. `SwarmTask.workspace_id` (None = global active workspace)
  propagates through `SwarmDispatchContext.metadata`.
- `ContextVar` propagates across `await` points within one asyncio task;
  `asyncio.create_task` copies the context (var travels with it).

- **Approval resumes keep the turn's workspace** (2026-10-07):
  `agent.turn_workspace.turn_workspace` captures the resolved root at turn
  entry into the declared `SupervisorState.workspace_root`. Both UI entry
  points (`turn_runtime.invoke_turn` / `astream_events`) and core `_ainvoke`
  use it. A `Command` reads that checkpointed root and restores a path scope
  for execution; the approval request's context and global active row cannot
  redirect a paused turn. A new turn captures the current scope afresh;
  `/compact` maintenance keeps the checkpoint's root instead.
  Legacy checkpoints without the root, invalid roots and missing directories
  fail closed with a public instruction to start a fresh turn. Never infer a
  legacy root from a pending tool's arguments. Gate:
  `tests/test_turn_workspace_resume.py` (reopened SQLite saver, both entries,
  concurrent scopes, exactly one effect, old unscoped resume as negative control).

**E. Repo identity — `WorkspaceStore` persistence**
- `stores/workspaces.py` has repo-identity columns (`repo_url`, `owner`,
  `repo`, `default_branch`, `is_github`) added via idempotent `ALTER TABLE`.
- `repo_for(root_path)` returns cached identity (avoids `git remote` per turn);
  `set_repo_identity()` persists it. `env_context` prefers the cache.
- Native GitHub tools (`git_github_manager/tools.py`) use the shared
  `GitHubClient` (OAuth→PAT→env token) via lazy import, with env-var fallback
  for headless mode. Don't revert to `os.getenv("GITHUB_TOKEN")`-only.
- **An empty list from GitHub is not "none".** GitHub filters an endpoint
  to what the token may read (a fine-grained token without "Issues" gets
  `[]`, not a 403), so `github_list_issues` checks an empty answer against
  the repository's `open_issues_count` and says the token may lack the
  permission; on the live install the agent reported "no open issues" over
  #20 (2026-09-28). Pull requests are dropped BEFORE the list is cut.
  `tests/test_github_list_issues.py`.

**E1b. Git history has read-only tools** (2026-10-19): `git_log` (count up
to 100, path, oneline) and `git_diff` (uncommitted, a commit or a range,
path, stat) beside `git_status`, read tier, git run with the tool child
environment and `core.fsmonitor` off, output fenced (commit messages are
whoever committed them). With host shell off and the Python sandbox refusing
subprocess, "git log -3 --oneline" had no way to run on live (Telegram).
`tests/test_git_read_tools.py`.

**E2. A project's files are what its repository keeps**
(`workspace/project_files.git_project_files`, 2026-10-02): tracked files
plus untracked ones `.gitignore` does not exclude, for the agent's
`file_search`, the code index and the Workspace page's recent files. Git
runs with `tool_child_env()` and `core.fsmonitor` off. `None` = walk: no
work tree, git missing, or the folder itself ignored and named as the path
(the default sandbox inside the install's checkout). The search and the
index walked every folder off a skip list: on the live install (workspace =
install folder) a 4.7 GB clone, ignored by `.gitignore`, took one search
13.9 s and could take the code index's whole 4,000-file budget. The three
walks also share ONE skip list (`GENERATED_DIRS`; they kept three), and the
repository ignores `AppData/`. `tests/test_project_files.py` (the old walk
as the negative control; the lists compared by identity). The code index and
the security report (§49) read `project_files.iter_project_files` (git's list,
else a walk; never a generated or dot folder); the search keeps its own walk
because it searches `.github`.

**F. Transports**
- Web: `/ide` page + `/api/ide/*` router (`ide_api.py`); file-aware AI chat
  reuses `/api/chat/stream` (no parallel path).
- TUI: `editor.py` `EditorScreen` (pushed from `files.py`).
- Chat: `/ide` slash commands in `commands.py:_try_ide_command`, wired in
  `graph.py` after the swarm intercept.

