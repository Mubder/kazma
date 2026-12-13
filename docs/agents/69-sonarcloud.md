<!-- AGENTS.md, piece 69-sonarcloud. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 69. Shell, cancellation, logging and accessibility checks

- Exclude Kazma CLI, ps, shells, interpreters and environment dumpers from every execution mode (`shell_paths.NEVER_ALLOWED`).
- Permit own network or public addresses only. Forbid metadata, link-local and allow_private bypasses. Put credentials in headers (`security.ssrf.check_model_server_url`).
- Require admin on both model-discovery routes. Keep model options accessible (`tests/test_model_server_address_rule.py`).
- Run release signing and SBOM from frozen lock groups. Require hashed build constraints. Disable checkout credential persistence and scope tokens to tag push (`tests/test_installs_pinned_by_hash.py`).
- Ship observer lock. Run npm ci --ignore-scripts once per lock then local Wrangler without installation. Match manifest, lock and `watch_setup.WRANGLER_VERSION` (`tests/test_watch_setup.py`).
- Exclude keys, certificates, bundles, local YAML, repair copies and nested data directories (`tests/test_dockerignore_secrets.py`).
- Require discovery and ID token issuer equality with configuration. Fetch signing keys off-loop (`tests/test_oidc.py`).
- Reraise cancellation through handlers or declare file, function and reason. Cancel ACP prompt children and propagate stream cancellations (`tests/test_cancel_not_swallowed.py`).

**Runtime correctness**

- Pass settings store to registry initialization. Export defined symbols or submodules only. Verify graph availability and close SQLite reads (`tests/test_sonar_correctness_2026_11_16.py`).
- Use 0.5 confidence without dialect markers and 0.8 for formal MSA cues. Roll back cancelled transactions. Stop gateway on lifespan failures (`tests/test_sonar_correctness_2026_11_16.py`).
- Allow only internally constructed quoted cmd inputs. Prefer Python filesystem operations. Restrict ownership changes to failed removals. Exclude raw direction controls except declared vendors (`tests/test_sonar_hardening_2026_11_16.py`).
- Validate owner and repository names before building API paths (`routers.github.github_names_ok`).
- Restore caller row factories after recall. Separate pg_restore and Git options from values. Install only wheels in images. Close restart logs. Report teardown cancellation (`tests/test_sonar_hardening_2026_11_16.py`).

**Patterns and logs**

- Fix slow external-text patterns directly. Compare randomized answers and hostile growth. Threads cannot contain blocking matches (`tests/test_sonar_regexes_linear.py`).
- Measure literals and module-constant compositions in children. Justify bounded or contained exceptions and remove stale declarations. Call-built patterns escape this sweep (`tests/test_regex_sweep.py`).
- Scan each reference type independently. Parse code spans linearly via `image_refs` (`documents/resources.py`).
- Escape controls, DEL, U+0085 and Unicode line separators. Indent traceback continuations across formats. Keep console plain. Quote and bound unsigned socket IDs (`_LogQueueHandler.prepare`).
- Use parsed app and guard lines. Match markers only at message starts and guard signatures only against event fields (`observability/log_lines.py`).

**Controls and platform checks**

- Provide unique linked labels or bilingual accessible names. Avoid nested, orphan and placeholder-only labels. Use fieldsets and legends. Identify switches by provider or platform (`tests/test_controls_have_accessible_names.py`).
- Support keyboard import chips and Escape in semantic swarm dialogs. Check accessibility trees on every page and Settings tab (`tests/e2e/test_pages_load_clean.py`).
- Allow external symlink targets only when root owns every component and nobody else can write them (`post_hitl.resolve_shell_binary`).
- Use PostgreSQL 18 for compatible dump and restore checks (`.github/workflows/ci.yml`).
- Classify suites, fuzz and worker tests separately. Exclude vendors, examples and audit evidence. Reserve false-positive decisions for owner (`.sonarcloud.properties`).
- Forbid mutable ContextVar defaults. Isolate recall names via `recall._entry_names()` (`Ruff B039`).
- Reject device paths and data-directory aliases. Report named refusal codes (`tests/test_backup_folder_path_rules.py`).
- Count changes in callers. Return no unused value (`self_improvement._update_soul`).
- Run under bash -s with double-bracket checks (`setup-engine.sh`).

