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
  and environment, pytest its root, ruff and mypy their configuration, npm
  its package or, finding none, the folder it makes one in; `git init` makes
  its own), read by each program's own rules: pytest, ruff and mypy pass a
  `pyproject.toml` without their table (`_SECTION_NEEDED`), pytest then takes
  the nearest one, mypy stops at a repository's root. From the default
  workspace (`kazma-data/workspace`, inside the checkout) git found the
  install's repository and `uv lock` wrote the install's `uv.lock`; from a
  workspace that is the install's folder npm made `node_modules` and
  `package.json` at its root (code entries now). `install_npm_packages`
  always passes `--ignore-scripts` (a `file:./x` package's postinstall
  is node running code the model wrote; a call may name no option). A
  project of the owner's that needs its scripts is a separate path, always
  asked, never in the install's folder: not built. Every allowlisted shell
  program that writes is in that table or in
  `shell_paths.REACHES_NOTHING_ABOVE` (gate: mypy was in neither). Git
  children also get `GIT_CEILING_DIRECTORIES` at the data dir
  (`with_git_ceiling`, in `post_hitl.restricted_child_env` and
  `git_auth.git_command_env`). **Every pytest run Kazma starts reads none of
  the install's configuration or `conftest.py`** (`pytest_isolation_args`:
  no cache, `--rootdir` in the workspace, an empty `-c` configuration when
  the one pytest would find walking up from the tests is the install's,
  `--confcutdir` below an install `conftest.py`): `run_unit_tests`, the
  patch set's test run and the skill certifier (gate: every product function
  that starts pytest uses it); `run_unit_tests` refuses a test folder that
  holds the install's code (`collected_install_refusal`). Before this, the
  install's `addopts` applied from both workspaces and, from the install's
  folder, its `conftest.py` ran. ruff runs in the workspace with
  `--no-cache`. `python_exec` in its container or on E2B is left to that
  boundary (the workspace mounted read-only). On the host a path in the
  install that a snippet spells may only be read (`safety/python_writes`,
  default deny): handed to a known reader, compared, printed or carried as
  data. The path is a literal or one made from literals by `+`, `/`, `%`,
  f-strings, `.format`, `.join`, `Path`, `os.path.join`, followed through
  names, containers, loops, comprehensions, the snippet's own functions and
  their returns; absolute, `~`, relative to the workspace, or a device or
  network spelling of this machine's file (`safety/local_paths`:
  `\\?\C:`, `\\.\C:`, a local volume by its GUID or
  `GLOBALROOT\Device\HarddiskVolumeN`, the `\\?\UNC\` form, and a share of
  this machine -- `C$`, `ADMIN$`, a share in the registry -- named by
  `localhost`, its host name, its DNS suffix's name, any address of its own
  interfaces, a loopback form such as `127.1`, or the
  `-.ipv6-literal.net` form). A device or share of this machine that cannot
  be mapped to a drive (a disk, a pipe, the network redirector, an unknown
  share) may only be read; another machine's share is never resolved (that
  would sign in to it). Anything else is
  refused: a writer, either end of a link, a call the check does not know,
  `open` under another name, an attribute or class member, a name the
  snippet defines itself (review of the follow-ups: matching each known
  writer to its path missed `w = open`, a loop over a list, a lambda,
  `getattr(nt, 'remove')`). A file object carries its path: `f.name` (and
  `.filename`) of a file opened from the install is the install's path. A
  reader is a reader only in a reading mode: numpy's `mmap_mode` other than
  `r` or `c`, a `mode` or `flag` that writes, and any `opener=` (it opens the
  file as it likes) are writers. A folder holding the install may not be
  moved or deleted. Reading `tests/data.csv` and writing `out.txt`, and
  `names.remove('tests')`, run. Under default deny a missed writer is a
  trusted one, so the gate calls every name the check trusts (readers, pure
  and carrying calls, path makers, listers, copy sources, openers in their
  own mode) found in the standard library's path modules, numpy and pandas
  on a probe file (a CSV and a `.npy`), alone, with a second argument and
  with each keyword that can make a reader write (`mode`, `mmap_mode`,
  `flag`, `opener`), wherever the check's own verdict on that call is "reads",
  in a child with an audit hook: the interpreter's own events, not the
  check's tables, say whether it wrote the probe or started a process
  (control: trusting `replace` and `remove`, and `numpy.load` with
  `mmap_mode='r+'`). The runner's import blocklist also holds what
  the blocked modules are built on (`nt`, `_winapi`, `_io`,
  `_posixsubprocess`, the path modules, `glob`; gate: every private or system
  module a blocked module imports is blocked or in
  `code_exec._BUILT_ON_BUT_HARMLESS`), and the shipped modules that write or
  run through C with no event (`tkinter`, `_msi`, `_overlapped`). A snippet
  held to a container may import `glob` (`code_exec._CONTAINER_IMPORT_ROOTS`:
  its `os` reaches only the container), which lists its workspace. The text
  check reads `dump(value, place)` as a copy: the place is written. Not seen by the text: a path built at
  runtime from parts it does not spell, code the snippet writes and then
  imports. Reads stay open. **The second line, at run time: the install
  guard** (`safety/install_guard`: every runner of code the model
  wrote on the host went past the text checks). A PEP 578 audit hook, the
  first thing the process runs: `python_exec`'s runner on the host (strict),
  every pytest run Kazma starts (`install_guard_boot.guarded_pytest_command`:
  `run_unit_tests`, the patch set's run, the certifier; the gate on pytest
  runs requires it), pytest and mypy through `shell_exec` (a
  `sitecustomize` on `PYTHONPATH`). It refuses as it happens: a change to the
  install's code (open to write, create, delete, rename, mode, times, a copy
  or archive into it, `CreateFile` with any access but the reading ones,
  `MAXIMUM_ALLOWED` among them), a write to a file with another name (a hard
  link: uv builds environments of them), a device or share of this machine
  it cannot map, an argument it cannot read as plain text, a move or delete
  of a folder holding it; a Windows stream of a name (`name::$DATA`) is that
  name, here and in `is_kazma_install_path`; while another thread runs, a
  move of the working folder (`python_exec`'s runner: any; a test run: into
  or above the install, so a timer thread like pytest-timeout's leaves the
  rest alone) and a relative path that climbs (`..`): a path judged in one
  folder was read in another; making any link or junction (one
  changed between the guard's look and the system's use pointed a judged
  path elsewhere), while a removal is judged by the name it removes (a link
  as itself); starting or signalling a process, except, in a test run, a
  Python of this install that carries the guard: its options read as Python
  reads them (an option's value, a quoted option; no `-I`, `-E`, `-S`, and
  no `-X` but those that read no file; on Windows the line as its C runtime
  reads it: a leading blank ends the program's name, `os.spawnv`'s words are
  joined with no quotes), and its environment this process's
  or one whose only `PYTHONPATH` entry is the guard's folder (a plain dict
  of plain text, judged as a copy that the mapping is compared with last,
  with nothing of Python after it before the child starts), with
  `PYTHONNOUSERSITE`, no other start-up variable that reads a file
  (`install_guard._HARMLESS_START`), no loader variable but as this process
  started with it (a CI runner's Python starts with `LD_LIBRARY_PATH`; a
  guarded process cannot change one) and no virtual environment of its own; `_winapi.CreateProcess`, whose event is
  unreadable, is judged on what `Popen._execute_child` hands it and refused
  from any other caller; the guarded process may not change those
  variables, nor a drive's own working folder (`=C:`); a native call, judged by the function it calls: one of
  `install_guard.NATIVE_READS` (the console, the clock, this process's own
  state -- colorama asks the console its size at pytest's start, rich and
  click use the console) runs, any other `ctypes` call and a SQLite
  extension are refused; a module that bridges to native code or makes a
  second interpreter, or a C-API test module (`NATIVE_BRIDGES`, any part of
  the name: Tcl, which opens files and starts programs itself, and an MSI
  database among them; `_sqlite3` in strict mode, `STRICT_BRIDGES`, while a
  test run judges the database a connection names, a `file:` address by its
  file; gate: every module the interpreter ships is refused or classified,
  `install_guard.EXTENSION_MODULES`, with why), refused at the import and at
  the module loader
  `importlib.util.module_from_spec` reaches with no import event
  (`_imp.create_builtin`/`create_dynamic` are the guard's: the originals are
  constants of their code, whose reading is refused; `_overlapped`'s
  `ConnectPipe`, which opens any existing file to read and write with no
  event, is the guard's too, opening a named pipe only, and a second copy of
  that module is refused, `LOAD_ONCE`); a write to the
  registry (reading it, `ConnectRegistry` included, runs: dateutil reads the
  time zones as pandas imports); another audit hook and the garbage
  collector's walks; in strict mode tracing and other threads' frames.
  Loading a library is allowed (on Windows `import ctypes` loads kernel32,
  and numpy adds its DLL folder). **At Windows' Low integrity** (a tool
  process started at that level; no runner starts one yet)
  Windows refuses every write to the install, native code's and the
  registry's included: the guard reads Low from its own process's token
  (not from a setting, so a tool started another way keeps every refusal)
  and then leaves native calls and the registry to Windows; files and
  processes stay judged. Behaviour tests run pandas in python_exec, the
  ordinary libraries under the strict guard and a guarded pytest with
  colorama on an interpreter that audits each native call. A path is read as the system uses it: exact text (a str or bytes
  subclass through the base type, a path object from its text slot only while
  its type is unpatched), folded and resolved with C functions the guard was
  installed with. **Defence in depth, not a boundary**: the functions it runs
  are copies with empty globals, all state handed to them as default
  arguments that are tuples and frozensets to their leaves (gates: their
  bytecode reads no global name; every leaf is immutable -- a read-only view
  of a dict, read out of a frame, handed its live dict to a comparison), its
  module never enters `sys.modules`, replacing their code or defaults is
  refused, and it keeps no re-entry flag (it calls nothing that raises an
  event). The folder that carries it into a child is read-only and held as
  the install's own (a write, mode change, move or delete is refused). It
  is registered as a method of `_operator.call`: the interpreter traces a
  hook that answers a true `__cantrace__`, which a function takes through its
  `__dict__` with no event, and that builtin takes no attribute. Its
  path decision is held to `is_kazma_install_path`'s answers (gate), and
  every audit event the interpreter raises, read from the standard library's
  source and its binaries, is classified in it (gate; it found
  `_winapi.CopyFile2`). The owner's switch: a call approved on its own card
  gets no roots. Not stopped by the guard: a native extension module the code
  loads, and an attack on the interpreter itself. The boundary for those is the
  operating system's (the owner's proposal: tool processes at Low
  integrity). **Kazma's own interpreters keep their folder off `sys.path`**:
  every interpreter command in the repository -- the product, its
  scripts, its setup and shell scripts, a command printed for the person to
  run -- passes `-P` or `-I` (gate, which names an interpreter by what the
  code calls it, `self._python` and `live_python(live)` included; the
  server's start was `python serve.py` in the install's folder), a module or
  package at the checkout's top and
  the base interpreter's whole tree are install code
  (`store_registry.IMPORTABLE_SUFFIXES`, `_package_roots`), and the deploy
  refuses a live checkout holding a module git does not track at its top
  (`deploy_live.untracked_importables`). **The third: a change no check stopped is
  said, never undone** (`safety/install_drift`). After a tool of
  `INSTALL_DOORS` finishes (`agent/effect_journal.execute_effect`, the one
  place every mutating tool of the chat graph and the swarm passes; a look a
  minute at most, in a process that runs the maintenance cadence) and on
  every maintenance pass (`install changes` in `_MAINTENANCE_SWEEPS`), the
  install's code files are hashed here against what the deployed commit
  holds (`git ls-tree`; git asked with no global or system configuration, no
  index lock, no fsmonitor: an exclude, a skip-worktree flag or a clean
  filter hid a change from `git status`, and a filter ran its command in the
  server). The deployed commit is the deploy's record
  (`store_registry.INSTALL_DEPLOY_RECORD`, `.kazma/install_deploy.json`,
  written by the live install's own code right after each pull and after
  the package update, `deploy_live.record_deploy`; held as install code; it
  also holds the deploy's progress, which the writer keeps and an unfinished
  deploy is said by: install.deploy_unfinished, see
  server-deploy-details): code that got past the
  checks could commit its change or move the branch, so HEAD is not trusted
  and a HEAD that is not the deployed commit is said (an install no deploy
  recorded is compared with HEAD). Also named: files the commit does not
  hold under a code folder (its own `.gitignore` aside), a module or package
  git does not track at the top, the caches a run leaves there, the base
  interpreter's files changed since the first look, and the server's
  environment (`.venv`, bytecode caches aside) against the hashes the record
  holds (a `.pth` there runs at the server's start), and git's own programs
  (`.git/config`, `.git/info/attributes`, every hook but git's samples)
  against the record's hashes. On the daily pass, each `__pycache__` file of
  a code folder whose header says it is current (the interpreter then loads
  it without reading the source) is compared with its source's code: by
  bytes, then in a child that compiles the source (marshal does not give the
  same bytes twice). Before it pulls, the deploy asks the live install's own
  check (`python -P -m kazma_core.safety.install_drift --check`: 0 as
  recorded; 10 changed, the changes printed, nothing is deployed and the
  owner is paged; 11 cannot tell; an install deployed before the check goes
  on, said), so the next record never takes a change in. The deploy's git
  runs no hook and no fsmonitor (`deploy_live.GIT_PROGRAMS_OFF`). A file is re-read when
  its size or time changes and every file once a day whatever they say (a
  rewrite of the same size with its time set back), and line endings are
  folded only for a text file (git's test: no NUL in its first 8000 bytes).
  A
  change is one alert (install.changed, in the catalog, both copies
  regenerated) and a Dashboard problem naming the files, said again when the
  files change, closed by install.restored when the tree is clean. Nothing
  is reverted (what
  changed may be the owner's, and undoing it is the owner's call). The refusal is in English and Arabic and says the work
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
  live edit goes through; the walk-up, pytest-run and python-writer gates
  likewise). A `shell_exec` child runs git with no hooks
  (`git_read.no_hook_settings`: `core.hooksPath` at the null device by its
  absolute name, and every event of `git_read.HOOK_EVENTS` off with
  `hook.<event>.enabled`, which also stops a hook the repository's
  configuration names; the card names no hook file, since none runs -- an
  LFS repository's `pre-push` upload included, which `git lfs push` does by
  name -- and names `hook.<name>.command` too) and uv with
  no builds (`UV_NO_BUILD=1` for its project commands; its pip commands read
  only `--no-build`, put in their words by `shell_arguments.shell_uv_argv`;
  `uv build` is refused by its words): both run code a repository or a
  package brings, and neither is Python the guard watches.
  Not covered: what the guard does not stop (above); another program
  `shell_exec` runs that runs code it is handed and is not Python; a
  name that reaches this machine only through DNS or the hosts file (an
  alias the check does not resolve, never contacting the network); an MCP tool
  whose path or write the MCP gate does not read as one
  (`mcp/manager._path_arguments`, `_mcp_path_mode`).
- **The operating system's line: tools at Low integrity**
  (`kazma_core/security/low_integrity.py`, the owner's trial of 2 Dec 2026;
  switch `security.tool_integrity`, off by default, a credential-class key no
  agent, restore or generic settings save writes). While it is on and this
  machine's marker is armed (`security/low_integrity_marker.py`, the data
  folder's `tool_integrity.json`, written by setup outside the settings store),
  every start of code Kazma did not write, or of a program that reads a folder
  such code may have written, puts `low_command`'s launcher in front of its
  command (`security/low_integrity_launch.py`: the base interpreter, `-I -S`,
  stdlib only; duplicates its token, sets the Low label, `CreateProcessAsUserW`
  with the three standard handles only, no window, a kill-on-close job, exit
  code passed on). Windows then refuses the child and all it starts every write
  to the install, the data folder and the interpreter, native code and second
  interpreters included. The runners are `low_integrity.RUNNERS`: python_exec,
  pytest, shell_exec, npm, ruff check and format, the operator's tool hooks, an
  MCP server started from a workspace (the launcher's `--home` moves its home
  into the tool home), the clones and `git init` in the projects folder. A runner
  starts nothing when a folder its child writes in is not Low, or the switch
  and the marker disagree or cannot be read (`_LowIntegrityError`, a
  `RefusedBeforeEffect` and an `OSError`, and a critical problem); it never
  falls back to Medium.
  **Kazma's own Medium processes never follow what a Low process planted**
  (review of the trial, H1: the Workspace page's `git status` ran a planted
  clean filter, the admin's `git_commit` a planted hook). Every git Kazma
  runs in a workspace is hardened: reads through `safety/git_read`, writes
  through `git_auth.git_command_env`, which while tools may be at Low
  (`tool_integrity_active`, an unreadable switch or marker counting as yes)
  gives the admin the member's hardening and refuses a repository whose own
  config names a program (`MEMBER_REFUSED_SETTINGS`, now with ssh commands,
  credential helpers, upload/receive-pack and alternate refs commands, and a
  hook the config names, `hook.<name>.command`). No hook runs there: the
  null device as the hooks path, `--no-verify`, and every event of
  `git_read.HOOK_EVENTS` off (`hook.<event>.enabled=false`,
  `git_read.no_hook_settings`): git 2.5x runs a config-named hook past the
  first two. The gate holds `HOOK_EVENTS` to git's own githooks(5).
  Every git Kazma runs for a tool with no hook (a read, a git tool's
  command of a member or at Low, a clone outside the owner's space, a shell
  child) takes `git_read.no_hook_settings`, the one copy; only `git_read`
  sets a hooks path. The hooks path is `git_read.NO_HOOKS_PATH`, the null
  device by its absolute name (`\\.\nul` on Windows): until 12 Dec 2026 an
  empty folder in the system temp folder, which any program of the account
  could find by name and plant a hook in, and for a shell child
  `os.devnull`, which on Windows is `nul`, a folder of the work tree to git
  (it found a hook planted there through `\\?\`). The owner's own git tool
  commands and clones keep their hooks (the repository's are the owner's: a
  secret-scanning pre-commit, an LFS pre-push). Gate
  `tests/test_git_hooks_null_device.py`: every git start in the product
  takes a builder that carries the setting, or is declared (Kazma's own
  install; a `git config` or `git init` that runs no hook), with a planted
  hook as the behaviour and planted controls.
  `install_python_packages` (Kazma's own venv) runs from the system's temp
  with `--no-config` / `--isolated`. Gate `tests/test_low_integrity_gates.py`
  reads every process start in the product and requires a runner whose start
  takes `low_command`'s result, hardened git, a hand-off, a primitive, or a
  declaration with why (a "no workspace" one may name no workspace source);
  planted controls for each rule.
  **Low code reaches no Medium service by a socket** (H2): a loopback request
  whose peer process is below Medium is refused (`security/peer_integrity`,
  the TCP table and the peer's token; `kazma_ui/lower_integrity_peers`, just
  inside the forwarded-headers layer and reading the TCP peer it records,
  while tools may be at Low; the document broker always).
  **Low code reads no secret**: setup labels Kazma's data folder, each secret
  file of `store_registry.install_secret_files` and the container engine's
  client keys no-read-up (`security/integrity_labels`: `S:(ML;OICI;NRNWNX;;;ME)`);
  the report flags any secret file a Low process can still read.
  `kazma setup integrity` (`security/low_integrity_setup.py`) labels Low only
  the admin's projects folder (`workspace.home`) and the tool home:
  `low_integrity_folders.folder_refusal` is an allow-list (inside the projects
  folder; never a shell folder, a hidden folder of the home, a PATH entry or a
  folder holding one, a git checkout of Kazma, a junction or link on its path,
  or anything holding Kazma's own folders). Each run's fresh temp folder is
  labelled as it starts (`scratch_refusal`: a `kazma_*` folder directly in the
  system's temp). Kazma's own Medium writes into a Low folder (the tool home)
  are made level by level and read back as real folders. On a drive whose
  root keeps Windows' default ACL the owner lacks WRITE_OWNER: setup grants it
  on a path the account owns, records it, and removes it at once when the
  label still fails. Every label and grant is journalled in the marker with
  what was there before; `--undo` puts back exactly that. The security report
  (`check_tool_integrity`) and the open problems list say the switch and the
  marker, a folder that lost its label, a secret Low can read, and a probe.
  Gate and behaviour: `tests/test_low_integrity.py` (real Low children; both
  review routes; the API; the POSIX no-op).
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

