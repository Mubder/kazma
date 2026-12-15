<!-- AGENTS.md, piece 37-store-registry. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 37. Store registry and install protection (`kazma_core/store_registry.py`)

**Store declarations**

- Declare every database in `STORES` with contents and migration disposition. Explain settings, documents, rebuilt, machine and legacy exceptions to bundle (`tests/test_store_registry.py`).
- Register runtime filenames in `STORE_FAMILIES` and `DYNAMIC_NAME_SITES`. Derive migration export and import lists from registry and verify round trips (`tests/test_store_registry.py`).
- Preserve newer records such as forget journals through one keeper per `newer_kept` store across universal restore and migration import (`backup/newer_kept.py`).
- Declare every other data-directory entry in `DATA_DIR_ENTRIES`, including dynamic paths, folders and caches. Carry undeclared user content (`tests/test_store_registry.py`).
- Declare destinations and readback per write/danger tool in `TOOL_WRITES`. Require read-tier tools or wired `CONTEXT_FEEDERS` for store writes (`tests/test_store_registry.py`).
- Build paths from `kazma_core.paths` independently of working directory. Close SQLite explicitly instead of relying on connection context managers (`tests/test_store_registry.py`).

**Path boundaries**

- Check `is_kazma_store()` on SQL, file, execution, approval and IDE paths including LSP, MCP and TUI. Explain contents and reader via `store_refusal()` (`tests/test_store_registry.py`).
- Protect all data and home contents via `_in_kazmas_folders` except personal sandbox, space files, generated user files and permitted configuration and skill reads.
- Preserve database protection within `spaces.files.FOLDER_KINDS`. Protect vault, gates and migration bundles by name anywhere (`tests/test_store_registry.py`).
- Protect install environment variants, restic password, broker token and data-directory environment files through `is_kazma_secret_file`. Include database copies and data-directory SQLite signatures (`tests/test_kazma_secret_files_refused.py`).
- Check every resolved tool path. Interpret `/workspace/` through `path_policy.sandbox_workspace_target` before approval and resolve all folder-bearing execution tokens via `path_policy._names_a_folder`.
- Hide protected workspace folders and secrets using `store_registry.kazma_paths_inside`. Mount nothing when enumeration fails. Centralize binds in `code_exec._workspace_mounts` except `engine_move._mount_args` (`tests/test_sandbox_hides_kazma_files.py`).
- Declare universal backups and migration bundles in `STORE_ARCHIVES`. Inspect archive members via `store_registry.kazma_member` for secrets, vaults, distinctive store names, copies and bundles.
- Refuse protected unzip, tar and gzip extraction before approval and execution, preserving listings (`shell_paths._archive_refusal`, `tests/test_store_registry.py`).
- Ask `path_grants.grant_refusal` before approval, access requests and Settings additions. Never offer grants for stores or allow `grant_session_path` to override protection (`tests/test_store_registry.py`).
- Check all hard-link names through `_by_another_name` for store, secret and install predicates. Declare exceptions (`tests/test_hard_links_judged.py`).
- Enumerate Windows links directly. Cache other protected link indexes for one minute. Warn and refuse on incomplete indexes (`security/hard_links.py`).
- Keep per-tenant enforcement in each store. Apply runtime checks alongside textual checks that cannot see dynamically constructed paths (`tests/test_store_registry.py`).

**Drafts and results**

- Record `used_at`, `used_via` and `used_ref` per item only on explicit posting success. Derive `proposal_posted` only for fully used sets (`tests/test_saved_drafts_readback.py`).
- Reconcile legacy sets on startup only with post or schedule evidence. List via `list_proposals`. Require one draft per `stored_text_for` reference across chat and Studio.
- Treat negative JSON success flags like error, warning and safety prefixes through `tool_registry._json_reports_failure`.

**Install boundaries**

- Identify code via `is_kazma_install_path` and `paths.installed_project_root` regardless of data-root placement. Cover tracked top-level entries, git metadata, environments and caches in `INSTALL_CODE_ENTRIES`.
- Protect package roots, base interpreter tree and top-level importables via `_package_roots`, `store_registry.untracked_code_at_top` (namespace folders included) and `IMPORTABLE_SUFFIXES`. Preserve ordinary owner files, checkout folder itself and noncode work (`tests/test_install_edits_refused.py`).
- Use `is_in_install_tree` only for workspace placement and move notices, excluding data. Keep separate data, home and skill access rules (`store_registry.py`).
- Declare filesystem, execution, workspace and host writers in `INSTALL_DOORS` or justify `NOT_INSTALL_DOORS`. Test installed and sandbox layouts (`tests/test_install_edits_refused.py`).
- Require `safety/install_edits.install_refusal` before approval and effect across writes, deletion, moves, execution, git, tests, installers, downloads, research and IDE/MCP (`call_preflight.INSTALL_PREFLIGHT_TOOLS`).
- Explain refusals in both languages with developer-checkout guidance. Use localized IDE catalog messages (`tests/test_install_edits_refused.py`).
- Allow install reads through `shell_paths._only_reads`. Refuse other programs entering, naming, writing or moving install code or moving/deleting containing folders (`tests/test_install_edits_refused.py`).
- Classify every writable shell program under `store_registry.REACHED_BY_WALKING_UP` or `shell_paths.REACHES_NOTHING_ABOVE`. Resolve git repositories, uv projects/environments, pytest roots, ruff/mypy configuration and npm packages.
- Respect `_SECTION_NEEDED` for pyproject discovery, pytest nearest fallback and mypy repository boundaries. Check creation folders for npm and git init (`tests/test_install_edits_refused.py`).
- Add `GIT_CEILING_DIRECTORIES` at data root through `with_git_ceiling` in `post_hitl.restricted_child_env` and `git_auth.git_command_env`.
- Refuse npm package options and always use `--ignore-scripts` in `install_npm_packages`. Run workspace Ruff without cache (`tests/test_install_edits_refused.py`).
- Disable uv project builds via `UV_NO_BUILD=1`. Add `--no-build` to uv pip via `shell_arguments.shell_uv_argv` and refuse explicit builds (`tests/test_install_edits_refused.py`).
- Run every product pytest via `pytest_isolation_args`. Disable caching, root in workspace, suppress install configuration and cut off install conftests (`tests/test_install_edits_refused.py`).
- Reject test collection containing install code via `collected_install_refusal`. Guard unit runs, patch verification and skill certification via `install_guard_boot.guarded_pytest_command`.
- Restrict `safety.install_edits_allowed` to strict admin boolean, default off. Exclude `config_save`. Require consumed human approval for that call via `install_edits._card_approved_call`.
- Refuse registry-only calls before cards and skipped cards at execution, including YOLO, grants and disabled approvals. Inspect `call_authority.claimed_tool` without claiming (`tests/test_digest_ran_without_asking.py`).

**Python write classification**

- Mount container/E2B workspaces read-only. Default-deny host snippets using install paths except proven readers, comparisons, printing and data transport (`safety/python_writes`).
- Follow composed literals, paths, formatting, names, containers, loops, comprehensions, local functions, returns and file-object names through `safety/python_writes`.
- Resolve absolute, home-relative, workspace-relative, Windows device, local-volume and local UNC forms, including alternate streams, through `safety/local_paths` and `is_kazma_install_path`.
- Recognize local shares by machine names, DNS suffix, own interfaces and loopback spellings. Avoid remote resolution. Restrict unmappable local devices/shares to reads (`safety/local_paths`).
- Refuse unrecognized calls, aliases, attribute/class writes, link operands and snippet-defined overrides. Treat dump destinations as writes (`safety/python_writes`).
- Recognize reader modes only, permitting numpy mmap r/c. Classify writing modes, flags and custom openers as writes (`tests/test_install_edits_refused.py`).
- Probe trusted standard, numpy and pandas calls against CSV and array files with positional and mode variants. Verify child audit events (`tests/test_install_edits_refused.py`).
- Block underlying system/private modules unless justified by `code_exec._BUILT_ON_BUT_HARMLESS`. Block unobservable native writers and permit glob only via `code_exec._CONTAINER_IMPORT_ROOTS`.

**Host execution**

- Install `safety/install_guard` audit hook first in strict host Python and guarded pytest. Inject via sitecustomize for shell pytest/mypy. Omit roots only for individually approved calls.
- Deny install mutations including metadata, archive/copy destinations, writable Windows access, multiply named files, unmapped devices/shares, unreadable arguments and parent deletion/moves (`safety/install_guard`).
- Deny new links and junctions. Judge removals by removed name. During concurrency refuse ascending relative paths and working-directory changes threatening install paths (`safety/install_guard`).
- In strict concurrent runs forbid all working-directory changes. Refuse process starts and signals except guarded install Python children in tests (`safety/install_guard`).
- Parse child options using platform Python semantics. Reject startup isolation bypasses and file-reading extended options. Preserve guard-only PYTHONPATH and PYTHONNOUSERSITE (`safety/install_guard`).
- Validate inherited or plain-text dictionary environments immediately before launch. Protect loader values, startup variables and drive working directories. Refuse nested virtual environments (`install_guard._HARMLESS_START`).
- Permit Windows process creation only through checked Popen arguments. Limit native calls to `install_guard.NATIVE_READS`, allowing library loading while refusing SQLite extensions (`safety/install_guard`).
- Classify interpreter extensions via `install_guard.EXTENSION_MODULES`; strict runs load site extensions only from `SITE_EXTENSIONS` packages. Block `NATIVE_BRIDGES` at import and loader. In strict mode include `STRICT_BRIDGES`, otherwise judge SQLite file targets (`tests/test_install_edits_refused.py`).
- Protect builtin/dynamic loaders and original code constants. Restrict `ConnectPipe` to named pipes. Prevent duplicate loads through `LOAD_ONCE` (`safety/install_guard`).
- Refuse registry writes, additional audit hooks and garbage-collector walks. Block tracing and other threads' frames in strict mode (`safety/install_guard`).
- Delegate native and registry controls to Windows only on token-confirmed Low integrity. Preserve file and process checks. Treat interpreter defenses as supplemental (`safety/install_guard`).
- Resolve exact base text and unpatched path slots with captured primitives. Keep guard callbacks global-free with deeply immutable defaults and no reentry flag (`safety/install_guard`).
- Protect code, defaults and read-only child bootstrap folder. Keep guard module outside `sys.modules`. Register via `_operator.call` to prevent tracing (`safety/install_guard`).
- Check path parity with `is_kazma_install_path` and classify every interpreter audit event. Exercise strict library compatibility and guarded pytest (`tests/test_install_edits_refused.py`).
- Pass `-P` or `-I` to every shipped interpreter command including scripts, setup and displayed commands. Refuse untracked live top-level importables (`deploy_live.untracked_importables`, `tests/test_install_edits_refused.py`).

**Install drift**

- Check after `INSTALL_DOORS` effects via `agent/effect_journal.execute_effect` at most once per minute in maintenance-enabled processes. Check every maintenance pass through `_MAINTENANCE_SWEEPS`.
- Hash installed code against deployed commit via `git ls-tree` without global/system configuration, index locking or fsmonitor. Report HEAD divergence, falling back only without record (`safety/install_drift`).
- Write protected `store_registry.INSTALL_DEPLOY_RECORD` through `deploy_live.record_deploy` after pull and package update. Preserve progress and report install.deploy_unfinished.
- Report untracked code except ignore files, root importables, caches and interpreter changes (`safety/install_drift`).
- Verify deployed hashes for the environment excluding bytecode, git configuration, attributes and nonsample hooks (`safety/install_drift`).
- Reread size/time changes and all files daily. Normalize line endings only without NUL in first 8,000 bytes (`safety/install_drift`).
- Daily verify current code bytecode against source, comparing bytes then compiling in a child (`safety/install_drift`).
- Before pulling run `python -P -m kazma_core.safety.install_drift --check`. Distinguish clean (0), changed (10), indeterminate (11) and unsupported legacy installs (`deploy_live.py`).
- Halt and page on drift before deployment. Disable deployment git hooks and fsmonitor via `deploy_live.GIT_PROGRAMS_OFF`.
- Report changed files on Dashboard and via install.changed when set changes. Close through install.restored when clean. Never auto-revert drift (`safety/install_drift`).

**Windows integrity**

- Default `security.tool_integrity` off. Prohibit agent, restore and generic setting writes. Require agreement with setup-owned `tool_integrity.json` marker (`security/low_integrity_marker.py`).
- Apply `low_command` to `low_integrity.RUNNERS` covering untrusted code, workspace consumers, tool hooks, workspace MCP, clones and git initialization. Relocate MCP home (`tests/test_low_integrity_gates.py`).
- Launch via isolated stdlib base interpreter, duplicated Low token, standard handles only, hidden kill-on-close job and propagated exit code (`security/low_integrity_launch.py`).
- Refuse non-Low output folders and missing, unreadable or mismatched controls. Report critical `_LowIntegrityError` without Medium fallback (`tests/test_low_integrity.py`).
- Harden workspace git reads through `safety/git_read` and writes through `git_auth.git_command_env`. Apply member restrictions to admins whenever Low may apply, including uncertain state (`tool_integrity_active`).
- Refuse program-bearing repository configuration via `MEMBER_REFUSED_SETTINGS`, including SSH, helpers, pack commands, alternate refs and configured hooks (`tests/test_low_integrity_gates.py`).
- Centralize hook disabling through `git_read.no_hook_settings` using absolute null `git_read.NO_HOOKS_PATH` and disabling every `git_read.HOOK_EVENTS` event. Check against git documentation (`tests/test_git_hooks_null_device.py`).
- Harden reads, shell git, member/Low writes and non-owner clones. Preserve ordinary owner git tool and clone hooks. Justify every exception (`tests/test_git_hooks_null_device.py`).
- Run `install_python_packages` from system temp with configuration isolation. Classify product launches as Low, hardened git, handoff, primitive or justified exception (`tests/test_low_integrity_gates.py`).
- Reject below-Medium loopback peers by TCP owner token using `security/peer_integrity`. Check recorded peers inside forwarding middleware when Low may apply, always for broker (`tests/test_low_integrity.py`).
- Protect data directory, `store_registry.install_secret_files` and container client keys with no-read-up labels. Flag remaining Low-readable secrets (`security/integrity_labels`).
- Label only admin projects and tool home Low via `security/low_integrity_setup.py`. Exclude shell, hidden home, PATH and containing folders, Kazma checkouts, links and junctions (`low_integrity_folders.folder_refusal`).
- Restrict scratch labels to fresh direct system-temp `kazma_*` folders via `scratch_refusal`. Create and verify Medium writes into Low folders level by level (`tests/test_low_integrity.py`).
- Grant WRITE_OWNER only on account-owned paths. Remove failed grants immediately. Journal original labels and grants for exact `--undo` restoration (`security/low_integrity_setup.py`).
- Report switch, marker, lost labels, secret exposure and probe through `check_tool_integrity` and open problems. Keep POSIX behavior unchanged (`tests/test_low_integrity.py`).

