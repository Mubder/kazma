<!-- AGENTS.md, piece 63-container-engine. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 63. Container engine selection, migration and shutdown

- Prefer explicit engine then setup record then current Docker context. Never select by existence (`container_engine.engine_setting`).
- Honor operator DOCKER_CONTEXT or DOCKER_HOST. Pin before background loops, watch changes and apply at first CLI resolution elsewhere (`docker_cli.apply_engine_choice`).
- Read recorded engine without settings. Pass context to broker. Log job drain and restart on change after at most 660 seconds (`guard_dependencies`).
- Translate fixed drives for managed WSL. Refuse shares, mapped, substituted and removable drives. Keep Windows paths for Desktop (`docker_cli.engine_host_path`).
- For managed engines run KazmaEngine and restart Docker in WSL without starting Desktop. Hold fallback keepalive when task missing or denied (`Dependencies._start_kazma_engine`).
- Include engine with Express and container components. Require explicit Desktop choice. Wait up to 120 seconds for private search (`tests/test_install_modes.py`).

**Setup**

- Preflight forwarding and competing distros. Block only affected components. Install missing steps in order. Verify docker version before recording success (`container_engine_setup.py`).
- Check WSL by version. Install pinned MSI and features for both engines. Defer container steps across required restarts (`_wsl_installed`).
- Pin downloads by URL, size and SHA-256 via `http_tls.open_download`. Import pinned Ubuntu. Send idempotent LF scripts as bytes and require readiness signals (`tests/test_container_engine_setup.py`).
- Verify Docker signing fingerprint. Use HTTPS archives before updates. Hold packages and create TLS keys once. Bind mutual TLS to loopback only (`setup-engine.sh`).
- Maintain attached WSL holder under normal-rights S4U boot task. Use loopback context on port 2376 (`keep-engine.ps1`).
- Prefer launchable managed CLI with Compose or signed Desktop CLI under Smart App Control. Use distro Docker through WSL for managed engine (`tests/test_docker_cli_discovery.py`).
- Report policy refusals once and retry after five minutes, successful binaries after fifteen. Distinguish invalid binaries. Avoid reinstalling responsive Docker (`find_docker_cli`).
- Add CLI to user PATH without setx. Accept managed copies off PATH (`_on_user_path`).
- Use null stdin unless supplying bytes. Enable system Docker on Linux and repair socket permissions by group membership alone (`tests/test_setup_system.py`).
- Refuse removal on unknown status or unrelated containers unless forced (`tests/test_container_engine_setup.py`).
- Derive actual engine from context without spawning. Name it in readiness, guard and isolation reports. Localize recovery actions. Monitor only its disk (`docker_cli.engine_in_force`).
- Use registered location. Import under selected data folder or register retained disks in place. Disable task and verify hashes across moves (`docker_cli.wsl_distro_location`).
- Use clean VM, committed archive, detached full setup and restart continuation. Require install environment before setting strict profile (`scripts/engine_boot_drill.py`).
- Check readiness, guard and search every 15 seconds after unattended reboot. Require readiness within five minutes. Invalidate signed-in runs. Use Desktop as control (`tests/test_engine_boot_drill.py`).

**Moving from Desktop**

- Pin Desktop before recording a standalone engine installation on Desktop systems (`engine_move.keep_desktop`).
- Match only recorded containers. Refuse shared volumes, containerized database, unavailable Desktop, conflicting names or ports, unsupported mounts and existing selection before migration (`engine_move.py`).
- Stage images while running via save/load or digest with identical layers. Copy matching sandbox and worker builds or rebuild applicable images (`tests/test_engine_move.py`).
- Locate guard from install root. Journal before every change. Hold with dedicated reason. Disable original restart and verify stopped before volume reads (`_MoveHold`).
- Transfer archives and compare paths, types, owners, modes, sizes and hashes. Treat hardlinks as files (`_manifest_of`).
- Recreate original settings, translated mounts and changed files. Summarize per container. Verify health and Windows ports before switching engine and guard record (`_create_args`).
- Resume through guard and verify readiness including provider setup state (`_MoveHold.ready`).
- On failure remove only preswitch copies. Stop and keep postswitch copies. Restore Desktop state, policies and originals. Roll back interrupts and adopt abandoned holds (`tests/test_engine_move.py`).

**Windows shutdown**

- Install protected LocalSystem service with network-denied pipes. Budget 75 seconds for servers then 120 for engine plus 30 seconds margin (`engine-shutdown.cs`).
- Start piped holder through WMI outside scheduled job. Fall back without service. Never start during shutdown (`keep-engine.ps1`).
- Stop Docker then containerd before runtime masking. Preserve restart policies. Bound per-mount native disk synchronization. Acknowledge ENGINE_STOPPED before separate poweroff (`engine-stop.sh`).
- Strip carriage returns. Support control 128 for engine-only drill. Verify service, holder and helper hashes without starting WSL. Install helpers during Docker setup (`tests/test_engine_clean_shutdown.py`).
- Connect only servers by daemon thread. Keep pipe until exit. Raise SIGBREAK on notice. Buffer early logs. Warn once under guard if unavailable (`shutdown_notice.start`).
- Notify up to 16 servers and wait before engine shutdown. Support control 129 and isolated notice drills. Prevent guard respawns during shutdown (`tests/test_windows_shutdown_notice.py`).
- Require running service, matching source and registered command across engines. Repair as administrator. Register only missing tasks. Remove service during uninstall (`container_engine_setup.shutdown_service_current`).
- Verify clean writer termination across VM reboot with an unclean control. Check server stop stamp, logs and shutdown event via `scripts/restart_drill.py` (`scripts/engine_shutdown_drill.py`).

