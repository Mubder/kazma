<!-- AGENTS.md, piece 71-windows-file-check. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 71. Windows file checks (`kazma_core/windows_trust.py`)

**Trust and reporting**

- Never suggest disabling Windows protections or describe them as problems. Explain checks, alternatives, healthy PC and unavailable features awaiting signed updates in both languages (`tests/test_windows_trust.py`).
- Keep Windows quotations after Detail separate. Restrict company IT advice to publisher rules. Keep English and Arabic Windows guides aligned (`tests/test_windows_trust.py`).
- Centralize Smart App Control registry state and REFUSAL_CODES for Docker, libpq, guard and prepush. Preserve behavior when off or evaluating (`windows_policy.py`).
- Register native downloads in PARTS or explain NOT_PROBED. Classify PostgreSQL client, Docker, Compose and shutdown service as allowed, alternative, waits or absent (`tests/test_windows_trust.py`).
- Report preferred signed choices, fallback details and successful alternatives at INFO. Warn only for features without signed alternatives. Keep security report passing and informational (`tests/test_windows_trust.py`).
- Show doctor information or warnings without failures. Limit setup notes to changes. Log once at boot and alert `windows.feature_waits` only for waiting parts (`tests/test_windows_trust.py`).
- Prefer recorded PostgreSQL signed libpq when protection applies. Skip refused PATH copies. Default PSYCOPG_IMPL to python without overriding operator choice or loading unsigned libraries (`libpq_reach.reach_libpq`).
- Prefer signed Desktop CLI under active protection. Skip refused binaries, distinguish explicit refusals from missing paths and recheck successful launches after 900 seconds (`docker_cli.py`).
- Use Python module invocations for Windows launches, shortcuts, setup hints and MCP/ACP configurations. Review new launch syntax and include planted controls (`test_kazma_never_starts_its_own_launchers`).
- Select newest valid Python Software Foundation signed interpreter from 3.11.5 through 3.14. Probe launcher and installation folders without automatic installation (`tests/test_setup_signed_python.py`).
- Require explicit `-Yes` or one interactive approval before pinned Python 3.14 winget installation. Explain noninteractive skips and report exit code and final error line (`tests/test_setup_signed_python.py`).
- Pass interpreter to `uv sync --python` only for new environments. Preserve existing interpreters (`tests/test_setup_signed_python.py`).

**Docker routing**

- Resolve all Docker invocations via `docker_command` or `docker_argv` after applying stored engine choice. Use `is_docker_exec` for recognition. Declare independent lookups (`tests/test_docker_route.py`).
- Use signed `wsl.exe` with root and `--exec` for registered Kazma distro, including Compose and buildx. Require no Windows CLI context creation (`tests/test_docker_route.py`).
- Apply `_cli_forced` consistently for DOCKER_HOST, KAZMA_DOCKER_BIN and explicit CLI routing. Use Windows CLI for Desktop, other contexts, shares and removable drives (`tests/test_docker_route.py`).
- Translate only Docker path arguments, including option assignments, volume sources and mount sources. Map fixed drives to slash-letter paths (`tests/test_docker_route.py`).
- Use `_program_start` for run, create and exec boundaries. Parse combined, attached and equals-prefixed short options via `_short_word`. Preserve unknown-option translation behavior (`tests/test_docker_route.py`).
- Carry named environment and Compose variables through WSLENV and `carry_env`, never command lines. Set WSL_UTF8. Preserve absolute build paths and distro Compose labels (`tests/test_docker_route.py`).
- Preserve `route_entries` per invocation in readiness, broker, guard and prepush including by-path functions and module bodies. Declare decision-only functions. Avoid guard environment leakage (`tests/test_docker_route.py`).
- Keep every route setting in `_BROKER_ENV_KEEP`. Propagate KAZMA_DOCKER_ENGINE_BY_CHOICE only for contextless selected distro. Never force Desktop through WSL (`tests/test_docker_route.py`).
- Mark unused Windows Docker and Compose parts as `not_needed` bilingually without probing. Report forced CLI context and reason (`windows_trust.py`).
- Name timed-out execution containers and terminate by name (`code_exec.py`).

**Guard and deployment**

- Before shutdown preflight with server Python and directory. Load local environment outside pytest. Import core, psycopg and UI. Probe selected Docker route without settings (`tests/test_guard_reload_preflight.py`).
- Keep watches and heartbeat active. On failure or timeout after configured default 180 seconds keep server running, record state and log failure (`tests/test_guard_reload_preflight.py`).
- Report one informational `guard.reload_waits` per reason and exit 4. Expose preflight support in status. Explain explicit `--skip-check` consequences (`tests/test_guard_reload_preflight.py`).
- Classify Windows checks before masking. Mask detail by value in child and guard. Withhold it if token definitions cannot load (`tests/test_guard_reload_preflight.py`).
- Read guard exit 4 from state and retain waiting code. Never revert a Windows-held reload (`scripts/deploy_live.py`).
- Try WSL routing first. Treat WSL timeout as engine unavailability. On CLI launch failure recheck OS refusal and choose another allowed CLI (`tests/test_guard_dependencies.py`).
- Report `deps.docker_cli_waits` once without restarting engine or duplicating readiness alerts when no CLI works (`tests/test_guard_dependencies.py`).
- Check broker engine after every subsequent apply. Restart only for changed context and engine-choice pair. Recheck active jobs each apply (`scripts/service/kazma_guard.py`).
- Wait 660 seconds maximum while serving isolated jobs. Keep waiting on lost status. Announce wait once, cancellation or restart with stopped counts or unknown (`scripts/service/kazma_guard.py`).
