<!-- AGENTS.md, piece 37-store-registry. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 37. Kazma's own stores: declared once, read back by a tool, refused raw, carried whole (`kazma_core/store_registry.py`)

Live 2026-09-25: asked "list me all remaining posts", the agent spent 67 tool
calls and an operator-approved `python_exec` byte-dumping
`agent_artifacts.db`. It could SAVE drafts (`save_proposal`) but had no tool
to READ them; the SQL tool refused with "pass a workspace SQLite file",
`file_read` returned raw SQLite bytes, and `python_exec`'s refusal list had
never heard of the file. Underneath: posting ONE draft stamped its whole set
`proposal_posted`, so 7 of 11 drafts vanished from X Studio and sat on the
14-day age-out meant for spent sets. And "is this one of Kazma's stores?"
had five hand-kept answers (SQL tool, path-policy names, path-policy
location rule, migration exporter, importer) — the bundle silently left
`agent_artifacts.db`, `x_scheduled.db`, `x_posts.db`, `hitl_gates.db`,
`task_ledgers.db`, `rbac.db`, `audit.db` and `llm_calls.db` behind.

- **`STORES` is the one declaration** of every database Kazma keeps: what it
  holds and how it crosses machines (`bundle` / `settings` / `documents` /
  `rebuilt` / `machine` / `legacy`, with a reason when not `bundle`).
  Runtime-named files are `STORE_FAMILIES` + `DYNAMIC_NAME_SITES`. The
  migration exporter and importer derive their lists from it. A store marked
  `newer_kept` (the forget journal) is one an older copy never takes back: the
  universal restore and the migration import keep in the copy they put in
  place what the one in place holds beyond it (`backup/newer_kept.py`, one
  keeper per store, both ways; §15 I).
- **`DATA_DIR_ENTRIES` declares everything else in the data dir** (2026-10-01):
  the registry and templates JSON, the asset folders, the install id, logs,
  caches, the migration's own folders, with the same dispositions; anything
  undeclared is the operator's own and travels. Gate 10 in
  `tests/test_store_registry.py` reads every `<data dir> / "name"` product
  code builds (aliases, wrappers, module constants, f-strings) and fails on
  an undeclared one; a round trip proves what arrives and what stays.
- **`TOOL_WRITES`: every tool that can change anything declares where the
  write lands and which tool reads it back** — per WRITER, not per store
  (`agent_artifacts.db` always had a reader: the scratchpad context feed; the
  drafts half had none). A write to a Kazma store must name a read-tier tool
  or a `CONTEXT_FEEDERS` entry; no note excuses it. Adding a write-tier or
  danger tool without an entry fails CI.
- **One predicate, every door, and the refusal names the reader.**
  `is_kazma_store()` (every file under the data dir and Kazma's home but a
  person's own folders there, since 2026-12, below; `vault.db` /
  `hitl_gates.db` and a migration bundle by name anywhere) is
  what the SQL tools, the file tools (reads AND writes — reads were open
  until this), `python_exec`, `shell_exec`, the commitment exec resolver
  (before the approval card), the card disclosure and every IDE read (the
  web IDE and its LSP, the IDE MCP server, the TUI preview: section 10) all ask;
  `store_refusal()` says what the store holds and which tool reads it. A
  path grant cannot open a store, so the file refusal never offers one.
- **Kazma's secret files and store copies are stores too** (2026-11
  functional audit, FA-001 and siblings). On live the workspace is the
  install folder: `file_read(".env")` and `file_search("restic")` (read
  tier, no card) returned the vault key and restic's password,
  `file_read` printed `memory_state.db.pre_relabel` (a copy of the memory
  database), and an approved `python_exec` read `/workspace/.env` in its
  container. `is_kazma_store` also answers for the install's `.env`
  family, `restic.pass`, the broker token, any `.env` under the data dir
  (`is_kazma_secret_file`), a name that continues a database suffix
  (`.db.bak-...`) and any file under the data dir that starts with the
  SQLite header. Every tool that resolves a path asks it
  (`tests/test_kazma_secret_files_refused.py`, a class gate over the
  tools). The python_exec container shows Kazma's folders (data dir,
  user home) and secret files inside the workspace empty
  (`code_exec._workspace_mounts` through
  `store_registry.kazma_paths_inside`; a list that cannot be worked out
  mounts no workspace), and the text check before the card reads
  `/workspace/...` as the workspace (`path_policy.sandbox_workspace_target`).
  Only `_workspace_mounts` spells a container bind mount, besides the move
  from Docker Desktop re-creating a container's own binds (`engine_move._mount_args`,
  section 63) (`tests/test_sandbox_hides_kazma_files.py`, each with its
  negative control, a real Docker run where the image is present).
- **Drafts carry per-item state.** `used_at` / `used_via` / `used_ref` on the
  item; the row's `kind` is derived (`proposal_posted` only when every item
  is used). Marking requires the posting tool's own `"ok": true`. A startup
  heal re-derives sets the old whole-set rule stamped, from Kazma's X
  records (post ledger, schedule) — and leaves a set with no evidence alone.
  `list_proposals` is the reader; `stored_text_for` answers only a ref that
  names ONE draft (the chat gate's rule, now X Studio's too).
- **`{"ok": false}` is a failed tool call** (`tool_registry._json_reports_failure`),
  not only `Error:` / `⚠️` / `Safety:` prefixes.
- **Gates:** `tests/test_store_registry.py` (every DB name in the code
  declared; every writer declares its readback; store writes have a
  no-approval reader; context feeders wired; every store's migration
  disposition, both directions and a real export→import round trip; every
  door refuses every store and names the reader, the user's sandbox DB passes
  every door; no store path built from the process CWD; no
  `with sqlite3.connect()` — it commits and never closes, which is why
  `kazma migrate import` failed on Windows at its first swap until
  2026-09-25). Behaviour: `tests/test_saved_drafts_readback.py`.
- **Kazma's own install is changed by no tool** (live 2026-12-01: asked to
  book a schedule, the agent fixed a real bug by editing
  `safety/commitment/relative_time.py` and `authorize.py` in its running
  install, added a test there and ran pytest there; the modified tree and
  the folders the run left, readable only by its sandbox, stopped every
  deploy). Two answers in `store_registry`, beside `is_kazma_store`:
  `is_kazma_install_path` (the install's CODE: the checkout's
  `INSTALL_CODE_ENTRIES` -- every entry the repository tracks at its top
  level, `.git`, `.venv`, the caches a test or lint run leaves -- each Kazma
  package's own folder, the server's virtual environment; the checkout from
  `paths.installed_project_root`, never the working directory; a data dir
  set at or above the install changes nothing) and `is_in_install_tree` (the
  checkout and anything in it but the data dir: the one answer for the
  workspace's own rules -- where a workspace may be set, the notice that one
  should move -- which the tools do not ask). By decision the checkout folder itself, the owner's
  files in it, the data dir and Kazma's home (`.kazma`: an installed agent
  skill is the skill tools') are not code. `safety/install_edits.install_refusal`
  is what every door that writes, deletes, moves or runs asks, before it
  acts and before its card (`call_preflight.INSTALL_PREFLIGHT_TOOLS`): the
  path policy's write mode (file tools, IDE saves, MCP file tools),
  `shell_exec` (`shell_paths._only_reads`: a plain reader or a git read may
  read the install; any other program may not run in its code, name a value
  there, create a file there or move a folder that holds it), the git tools,
  `run_unit_tests`, the package installers, the downloads and the research
  saves. **A program is judged by what it reaches by walking up**
  (`store_registry.REACHED_BY_WALKING_UP`: git its repository, uv its project
  and environment, pytest its root, ruff its configuration, npm its package;
  `git init` makes its own): from the default workspace
  (`kazma-data/workspace`, inside the checkout) git found the install's
  repository and `uv lock` wrote the install's `uv.lock`. Git children also
  get `GIT_CEILING_DIRECTORIES` at the data dir (`with_git_ceiling`, in
  `post_hitl.restricted_child_env` and `git_auth.git_command_env`), and
  pytest runs held to the workspace (`pytest_isolation_args`: no cache,
  `--rootdir` and `--confcutdir` there; `run_unit_tests` and the patch set's
  test run, which also keep pytest's temporary folders out of every
  project); ruff runs in the workspace with `--no-cache`. `python_exec` in its
  container or on E2B is left to that boundary (the workspace mounted
  read-only); on the host a snippet that writes and names a path in the
  install (absolute, `\\?\`, `~`, or relative to the workspace, read from
  its string literals) is refused, and a path built at runtime is not seen.
  Reads stay open. The refusal is in English and Arabic and says the work
  belongs in the developer's own checkout; the IDE says it in the reader's
  language from the catalog. A workspace that is the install's folder (live's,
  until it moves) keeps working on what is not code. **The owner's switch** `safety.install_edits_allowed` (Settings ->
  Safety; a `safety.` key, so `config_save` never writes it; admin routes;
  strict bool) lets a change through only for a call a human approved on its
  own chat card (`install_edits._card_approved_call`: the graph's consumed
  call authority, for that tool). Before the card, a call from the tool
  registry (the swarm bus, the IDE, `kazma mcp`: `call_refusal` without
  `user_text`, which only the chat graph passes) is refused; one a YOLO
  window, a grant or approvals off let skip its card is refused by the tool
  (no approval of its own). The check reads no standing approval, so it
  lets nothing skip a card (`tests/test_digest_ran_without_asking.py`); it
  reads the authority through `call_authority.claimed_tool`, which claims
  nothing. Gate:
  `tests/test_install_edits_refused.py` (every writing tool -- effect
  `write_fs`/`exec` or `TOOL_WRITES` in the workspace or on the host -- in
  `INSTALL_DOORS`, each driven at a planted install in live's layout and the
  sandbox's, or in `NOT_INSTALL_DOORS` with why; every tracked top-level
  entry in `INSTALL_CODE_ENTRIES`; the graph's `user_text`; each with a
  planted negative control, and the check turned off as the control that the
  live edit goes through). Not covered: a path a program builds at runtime on
  the host; an MCP tool whose path or write the MCP gate does not read as one
  (`mcp/manager._path_arguments`, `_mcp_path_mode`).
- **Kazma's folders are Kazma's whole, archives of the stores are stores**
  (2026-12). Under the data dir only a database counted, so the universal
  backup's download archive (`backups/universal/<ts>.zip`: the vault and its
  key) was any file: after one approved `shell_exec unzip` card that named
  only the `.zip`, `file_read` printed the extracted `.env` and the SQL tools
  opened the extracted `settings.db`; `cp <zip> research/x.zip` and a
  `request_path_access` card for `kazma-data` (live 2026-12-06) were open
  too. Now `is_kazma_store` claims every file and folder under the data dir
  and Kazma's home (`_in_kazmas_folders`) except a person's own folders: the
  coding sandbox and a space's `files/` (theirs whole), the folders of what
  Kazma made for them (`spaces.files.FOLDER_KINDS`: their files; a database
  there is still Kazma's), Kazma's configuration there for a read (section
  62), and the home's skill folders for a read. `STORE_ARCHIVES` declares
  the universal backup's folder and the migration bundles (`kazma-bundle-*.zip`,
  by name anywhere); their refusal says what they hold. An archive is also
  judged by what it holds: `shell_exec` refuses `unzip` (but its listings),
  `tar --extract`/`--get` and `gunzip`/`gzip -d` of one whose member carries
  Kazma's name (`store_registry.kazma_member`: a secret file or the vault, a
  store whose name is Kazma's alone or a copy of one, a bundle;
  `shell_paths._archive_refusal`, before the card and where it runs). The
  text checks (`python_exec`, the exec check before the card) resolve every
  token with a folder in it, not only a store's name
  (`path_policy._names_a_folder`). No folder grant reaches Kazma's folders,
  and no card offers one: `path_grants.grant_refusal` is asked before the
  card (`call_preflight`), by `request_path_access` and by the Settings'
  extra folders; `grant_session_path` stays the low-level writer, and a grant
  written there still opens no store. Gates in `tests/test_store_registry.py`
  (11: a planted `<ts>.zip` holding `.env` and `settings.db` refused at every
  door, copies outside the data dir never extracted, every caller of
  `grant_session_path` asks `grant_refusal`; the old location rule and a
  user's own archive as negative controls).
- **A hard link is the file it names** (2026-12). Resolving a path never
  follows a hard link, and a probe read a store through one made in the
  workspace. `is_kazma_store`, `is_kazma_secret_file` and
  `is_kazma_install_path` judge a file with more than one name by every name
  (`_by_another_name`, `security/hard_links.py`: Windows lists the names;
  elsewhere an index of the multiply-linked files under Kazma's folders, kept
  a minute; an index cut short by its budget refuses, said in a warning). An
  ordinary file costs one `stat`. Gate: `tests/test_hard_links_judged.py`
  (both ways of finding the names; every public path predicate asks every
  name or is declared; a link between the user's own files and the check
  turned off as controls).
- **Not covered:** a store named only by a variable (a command that builds
  the path at runtime passes the text checks — the tools' own path rules and
  the operator's card remain the control); per-tenant isolation of a store
  inside one SQLite file is the store's own job, not this registry's.

