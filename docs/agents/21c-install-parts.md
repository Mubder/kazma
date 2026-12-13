<!-- AGENTS.md, piece 21c-install-parts. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 21c. Express, Full and Custom (`kazma_core/install_components.py`)

**Parts and execution**

- Declare extras, system dependencies, prerequisites, capabilities, omissions and platform defaults in `COMPONENTS`. Assign every extra or justify `EXTRA_ALIASES`. Keep quickstart synchronized (`tests/test_install_modes.py`).
- Default to OS-specific `express_ids`, universal subset without OS. Derive `full_ids` from all parts. Start Custom from Express and toggle dependencies transitively (`tests/test_install_modes.py`).
- Use test extra for tests and dev for checkouts. Detect dev only through mypy via `_EXTRA_MARKERS` (`tests/test_setup_extras_run_the_suite.py`).
- Check every part including already-present unselected parts. Preflight disk, network, administrator and `system_deps.docker_readiness` before changes. Explain virtualization requirements. Install missing WSL2 first (`tests/test_install_modes.py`).
- Show one plan, ask once unless `-y` and retry failures. Stop only dependents. Record chosen outcomes, mode, Custom selections and explicit exclusions for resumption (`tests/test_install_modes.py`).
- Use checkout `uv sync --inexact --project <checkout>` or install each extra's requirements via uv pip without package-name resolution (`kazma_cli/install.py`).
- Record every line, command, state and omission in plain `.kazma/install.log`. Print details on check or dry-run, otherwise summarize by part via `_say_summary`.
- Show version, commit and opening guide sentence. Discard typeahead before prompts. Use `_TONES` only on color-enabled terminals, honoring `NO_COLOR` (`tests/test_install_modes.py`).
- Wait for installed service counting actual attempt times and open setup through `_finish` (`tests/test_install_modes.py`).
- Support `setup.sh` options after -- and `setup.cmd` via space-split -InstallOptions. Forward mode, consent and all parameters through elevation, single-quoting options inside command (`tests/test_setup_passes_install_options.py`).
- Use `setup.ps1` terminal elevation unless -NoElevate. Permit uv-managed Python, sync base and delegate. Use packages-only noninteractively (`tests/test_install_modes.py`).
- Publish Windows instructions using `setup.cmd`. Require CRLF, change to script directory and forward arguments and exit code with process-only policy override respecting Group Policy (`tests/test_windows_setup_command.py`).
- Pin matching uv releases and archive SHA-256 in both scripts. Verify before unpacking, displaying mismatched hashes. Never execute downloaded scripts or use unverified fallbacks (`tests/test_setup_downloads_verified.py`).
- Use .NET download, hash and unzip in `setup.ps1`. Install uv under `~/.local/bin` and add Windows user PATH. Pin Dockerfile bases and monitor via Dependabot (`tests/test_setup_downloads_verified.py`).
- Exercise clean Express on Ubuntu and Windows excluding model downloads and Windows containers. Verify install, liveness and readiness in `.github/workflows/ci.yml`.
- Use `scripts/linux_drill.py` with checksum-verified private Ubuntu WSL, systemd and lingering. Exercise install, reboot, update and uninstall preserving data. Exclude models and containers (`tests/test_linux_drill.py`).

**Problem reports**

- Collect note, origin, build, system, parts, readiness, problem titles and recent errors. Redact credentials, home, email and IP via `support/problem_report.py` (`tests/test_problem_report.py`).
- Exclude memory, documents, settings and secrets. Include chat only by opt-in with bounded recent user and assistant messages via `_chat_excerpt` (`tests/test_problem_report.py`).
- Preview all parts on CLI, admin web and admin chat. Send or save exactly previewed report. Bind ten-minute hold to requester, expiring 409 (`tests/e2e/test_problem_report_browser.py`).
- Post to `support.report_url` within `MAX_PER_HOUR`. Save failures under data problem_reports and tell user where. Identify destination host and developer status bilingually via `problem_report.destination`.
- Show destination in Settings. Offer reporting for failed or empty turns, stuck work, errors and `/report`. Include `REPORT_HINT` in unhealthy diagnostics and incomplete setup (`tests/test_problem_report.py`).
- Limit size and rate in `src/reports.js`. Store in D1, protect inbox behind Access and send linked email and page. `deploy/observer/test/reports.test.mjs` `deploy/observer/test/report_inbox.test.mjs`

**Uninstall**

- Show `build_plan` and require acceptance first. Stop through guard, end KazmaAgent before service removal and remove owned refresh jobs, containers, engine and environment (`tests/test_uninstall.py`).
- Check `_service_folder` first. Never remove another installation's service or shared components. Use `Machine.spawn` for deferred Windows environment removal (`tests/test_uninstall.py`).
- Keep data and home by default. Only `--remove-data` removes volumes and moves data to dated home recovery folder. Require typed delete for `--purge` (`tests/test_uninstall.py`).
- Back up managed database before dropping it and role. Abort removal on dump failure. Retain system packages, fonts, PostgreSQL, uv and source (`tests/test_uninstall.py`).
- Show retained programs and removal commands through `kazma_cli/uninstall.py`. Confirm service and environment removal without data loss (`tests/test_linux_drill.py`).

**Container services**

- Include Docker, private search and Neo4j in Windows/Linux Express only. Reserve locked worker for Full by default. Report unavailable best-effort parts without failing (`tests/test_install_modes.py`).
- Return `EXIT_NOT_DONE` for failed steps and `EXIT_RESTART` (3) for Windows WSL restart. Explain rerun. Preserve explicit exclusions (`tests/test_install_modes.py`).
- Declare each service in `kazma_core/container_services.py` with compose identity, secrets, environment and readiness address. Check configured services before starting duplicates (`tests/test_container_services.py`).
- Preserve existing secrets, generate missing values, start compose using same environment file, configure endpoints and await readiness. Request idle guard reload for running installations (`tests/test_install_modes.py`).
- Require Neo4j password, bound heap and page cache in `deploy/docker-compose.neo4j.yml`. Enable `KAZMA_NEO4J_DEFAULT` as graph copy with SQLite authoritative (`tests/test_container_services.py`).
- Prefer setup credentials only with `KAZMA_NEO4J_DEFAULT` and matching local server and port via `memory.backends._apply_neo4j_env_defaults`. Preserve other credentials (`tests/test_neo4j_setup_password_wins.py`).
- Disable service telemetry. Pin every external compose image by version and digest and track through Dependabot (`tests/test_container_services.py`).
- Show newly available Express parts excluding named omissions through `install_overview` with setup command. Never install them during update (`tests/test_install_modes.py`).

**Port**

- Resolve port via `server_port.server_port` from shell, install ladder excluding cwd then 9090. Keep guard's stdlib `install_port` equivalent. Disallow other hardcoded defaults (`tests/test_server_port.py`).
- Reject ports below 1024, service or broker reservations, Windows exclusions and other listeners via `port_problem`. Permit own listener. Exclude application port from broker selection.
- Ask once after mode. Preserve configured or existing legacy port. Default 9090. Noninteractive runs announce first usable alternative. Write `KAZMA_PORT` only after consent (`tests/test_server_port.py`).
- Support `--port` and `kazma setup port [N] [--check]`. Reload when idle and identify stale public URL, tunnel, sign-in and bookmark references (`tests/test_server_port.py`).
- Re-read before each start via `Guard._follow_port`. Wait on current probe through `_recorded_health` (`tests/test_server_port.py`).

**Embedding models**

- Require locally cached selected model for local meaning search. Download via `embedder.download_local_model` and check via `embedder.local_model_downloaded`. Skip remote downloads (`tests/test_install_modes.py`).
- Pin every shipped load, download and cache check via `embedder._model_revision`. Re-embed on revision changes. Use local pin on fallback. Pin custom models only explicitly (`tests/test_embedding_model_pinned.py`).
- Keep revision with corresponding environment, YAML or Settings model via `_read_embedding_config`. Clear stored revision on page saves (`tests/test_embedding_profiles.py`).
- Define Standard (bge-m3, 1024) and Light (Granite multilingual, 384) via `memory/embedding_profiles.py`. Store ordinary embedding settings only through `profile_settings` without revision (`tests/test_embedding_profiles.py`).
- Pin Light via `LIGHT_MODEL_REVISION` and apply `embedder._load_kwargs` on every SentenceTransformer load for float32 (`tests/test_embedding_model_pinned.py`).
- Never switch automatically. Suggest Light below 8.5 GB RAM or without usable GPU below four cores, avoiding torch imports (`suggest_profile`) (`tests/test_embedding_profiles.py`).
- Publish measured RAM, disk and rebuild figures from `scripts/embedder_compare.py evidence`. Match localized explanation, thresholds and reason codes across installer, CLI and pages (`tests/test_memory_model_setup.py`).
- Tag, filter and repair by running model and dimension. Refuse both rebuild routes during pending switches. Rebuild mismatched dimensions regardless of model name (`tests/test_embedding_profiles.py`).
- Scale entity merges via `scaled_unit_l2`, roll-up thresholds via `scaled_similarity` and drift separately via `scaled_cosine_distance`. Use unity for unmeasured models (`tests/test_embedder_scale.py`).
- Declare thresholds as `SCALED` or `KEPT` with reasons. Preserve recall, Knowledge and swarm thresholds (`tests/test_embedder_scale.py`).
- Offer standard or light once via CLI, scripts, installer and shared guide/Settings picker. Enter accepts suggestion. Silent defaults Standard unless explicitly overridden (`tests/test_memory_model_setup.py`).
- Preserve existing choices via `embedding_profiles.chosen_before` including effective overrides, nondefault YAML, settings and embedded rows. Skip Custom without meaning search. Report unreadable choices (`tests/e2e/test_memory_model_setup_browser.py`).
- Persist selection via `keep_profile` and `settings_manager.write_embedder_settings`. Download chosen model. Verify Settings in both languages (`tests/e2e/test_embedder_profiles_browser.py`).

