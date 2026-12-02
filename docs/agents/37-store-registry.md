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
  migration exporter and importer derive their lists from it.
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
  `is_kazma_store()` (any SQLite file under the data dir except the
  `workspace/` sandbox; `vault.db` / `hitl_gates.db` by name anywhere) is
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
  always passes `--ignore-scripts` (H4: a `file:./x` package's postinstall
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
  network spelling of this machine's file (`safety/local_paths`, H3:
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
  snippet defines itself (review of the follow-ups, H1: matching each known
  writer to its path missed `w = open`, a loop over a list, a lambda,
  `getattr(nt, 'remove')`). A file object carries its path: `f.name` (and
  `.filename`) of a file opened from the install is the install's path. A
  reader is a reader only in a reading mode: numpy's `mmap_mode` other than
  `r` or `c`, a `mode` or `flag` that writes, and any `opener=` (it opens the
  file as it likes) are writers (L-2). A folder holding the install may not be
  moved or deleted. Reading `tests/data.csv` and writing `out.txt`, and
  `names.remove('tests')`, run. Under default deny a missed writer is a
  trusted one, so the gate calls every name the check trusts (readers, pure
  and carrying calls, path makers, listers, copy sources, openers in their
  own mode) found in the standard library's path modules, numpy and pandas
  on a probe file (a CSV and a `.npy`), alone, with a second argument and
  with each keyword that can make a reader write (`mode`, `mmap_mode`,
  `flag`, `opener`), wherever the check's own verdict on that call is "reads",
  in a child with an audit hook: the interpreter's own events, not the
  check's tables, say whether it wrote the probe or started a process (M1,
  L-3; control: trusting `replace` and `remove`, and `numpy.load` with
  `mmap_mode='r+'`). The runner's import blocklist also holds what
  the blocked modules are built on (H2: `nt`, `_winapi`, `_io`,
  `_posixsubprocess`, the path modules, `glob`; gate: every private or system
  module a blocked module imports is blocked or in
  `code_exec._BUILT_ON_BUT_HARMLESS`). Not seen by the text: a path built at
  runtime from parts it does not spell, code the snippet writes and then
  imports. Reads stay open. **The second line, at run time: the install
  guard** (`safety/install_guard`, review H4: every runner of code the model
  wrote on the host went past the text checks). A PEP 578 audit hook, the
  first thing the process runs: `python_exec`'s runner on the host (strict),
  every pytest run Kazma starts (`install_guard_boot.guarded_pytest_command`:
  `run_unit_tests`, the patch set's run, the certifier; the gate on pytest
  runs requires it), pytest and mypy through `shell_exec` (a
  `sitecustomize` on `PYTHONPATH`). It refuses as it happens: a change to the
  install's code (open to write, create, delete, rename, either end of a link
  or junction, mode, times, a copy or archive into it, `CreateFile` with write
  access), a device or share of this machine it cannot map, an argument it
  cannot read as plain text, a move or delete of a folder holding it;
  starting or signalling a process, except, in a test run, a Python of this
  install that carries the guard (its folder on `PYTHONPATH`, no `-I`, `-E`
  or `-S`; judged on `subprocess.Popen`'s event, whose `_winapi.CreateProcess`
  follows unreadable); a call into native code (`ctypes` calls, SQLite
  extensions, loading `_cffi_backend` or pywin32); a registry write; in
  strict mode tracing and the garbage collector's walks. Loading a library is
  allowed (on Windows `import ctypes` loads kernel32, and numpy adds its DLL
  folder). A path is read as the system uses it: exact text (a str or bytes
  subclass through the base type, a path object from its text slot only while
  its type is unpatched), folded and resolved with C functions the guard was
  installed with. **Defence in depth, not a boundary**: the functions it runs
  are copies with empty globals, all state handed to them as immutable
  default arguments (gate: their bytecode reads no global name), its module
  never enters `sys.modules`, replacing their code or defaults is refused,
  and it keeps no re-entry flag (it calls nothing that raises an event). It
  is registered as a method of `_operator.call`: the interpreter traces a
  hook that answers a true `__cantrace__`, which a function takes through its
  `__dict__` with no event, and that builtin takes no attribute. Its
  path decision is held to `is_kazma_install_path`'s answers (gate), and
  every audit event the interpreter raises, read from the standard library's
  source and its binaries, is classified in it (gate; it found
  `_winapi.CopyFile2`). The owner's switch: a call approved on its own card
  gets no roots. Not stopped by the guard: a native extension module the code
  loads, an attack on the interpreter itself, and in a test run a program
  started through `_winapi` directly. The boundary for those is the
  operating system's (the owner's proposal: tool processes at Low
  integrity). **Kazma's own interpreters keep their folder off `sys.path`**
  (H-C): every interpreter the product, its service scripts and `serve.py`
  start passes `-P` or `-I` (gate; the server's start was `python serve.py`
  in the install's folder), a module or package at the checkout's top and
  the base interpreter's whole tree are install code
  (`store_registry.IMPORTABLE_SUFFIXES`, `_package_roots`), and the deploy
  refuses a live checkout holding a module git does not track at its top
  (`deploy_live.untracked_importables`). **The third: a change no check stopped is
  said, never undone** (`safety/install_drift`, H4). After a tool of
  `INSTALL_DOORS` finishes (`agent/effect_journal.execute_effect`, the one
  place every mutating tool of the chat graph and the swarm passes; a look a
  minute at most, in a process that runs the maintenance cadence) and on
  every maintenance pass (`install changes` in `_MAINTENANCE_SWEEPS`), the
  install's code files are hashed here against what `git ls-tree HEAD`
  holds (git asked with no global or system configuration, no index lock, no
  fsmonitor: an exclude, a skip-worktree flag or a clean filter hid a change
  from `git status`, and a filter ran its command in the server; M-2), with
  files HEAD does not hold under a code folder (HEAD's own `.gitignore`
  aside), a module or package git does not track at the top, the caches a
  run leaves there, and the base interpreter's files changed since the
  first look. A
  change is one alert (install.changed, in the catalog, both copies
  regenerated) and a Dashboard problem naming the files, said again when the
  files change, closed by install.restored when the tree is clean. The
  server's environment (`.venv`) is not compared; nothing is reverted (what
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
  likewise). A `shell_exec` child runs git with no hooks (`core.hooksPath`
  at the null device, through `GIT_CONFIG_*`) and uv with no builds
  (`UV_NO_BUILD=1`): both run code a repository or a package brings, and
  neither is Python the guard watches (M-3; `post_hitl.restricted_child_env`).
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
  MCP server started from a workspace (`low_command_env` moves its home into
  the tool home), the clones and `git init` in the projects folder. A runner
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
  empty hooks folder, `--no-verify`, and every event of
  `git_read.HOOK_EVENTS` off (`hook.<event>.enabled=false`,
  `git_read.no_hook_settings`): git 2.5x runs a config-named hook past the
  first two. The gate holds `HOOK_EVENTS` to git's own githooks(5).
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
- **Not covered:** a store named only by a variable (a command that builds
  the path at runtime passes the text checks — the tools' own path rules and
  the operator's card remain the control); per-tenant isolation of a store
  inside one SQLite file is the store's own job, not this registry's.

