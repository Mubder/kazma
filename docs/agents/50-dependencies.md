<!-- AGENTS.md, piece 50-dependencies. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 50. Dependency floors and updates

- Set security floors at fixed releases including transitive runtime packages in base and applicable extras. Track updates with uv Dependabot (`pyproject.toml`).
- Use `uv export --locked` for CI, SBOM and all-extra checkout constraints. Warn and reject stale locks. Package exact pins before wheel signing (`tests/test_update_installs_tested_versions.py`).
- Read constraints from verified wheels. Reject nonpins. Disclose absent legacy pins. Fail releases missing `LOCKED_VERSIONS_MEMBER` (`_locked_versions_in_wheel`).
- Upgrade verified preceding wheels with both versions' pins in isolated empty directories. Scrub credentials and Kazma variables. Run before publishing and on Linux/Windows pushes (`scripts/upgrade_drill.py`).
- Verify version, liveness and readiness allowing needs_setup. Preserve setting and every database. Fail on logged errors or tracebacks (`tests/test_upgrade_drill.py`).
- Check base and installed optional dependencies in background using checkout declarations first. Warn and raise `install.requirements_unmet`. Match report checks without OSV (`report_unmet_requirements`).
- Wait for idle, pause guard with own reason and confirm hold before package work. Leave pulls outside hold. Restore checkout on refusal (`update._ServerHold`).
- Interrupt startup and backoff on pause. Resume only own pause after success and wait for readiness. Keep failed installs stopped until repair (`tests/test_package_update_on_a_guarded_install.py`).
- Refuse package replacement while serving even when callers bypass holds (`test_every_installer_checks_the_server_before_it_installs`).
- Try additive editable installation then at most two spaced reinstalls. Verify imports in children after each. Log complete output. Never fall back to sync (`update._environment_problem`).
- Install matching Playwright Chromium revision. Update pinned containers only when project, service and compose paths match. Never recreate without required secrets (`update._bring_along`).
- Remove only replaced unused image ID without force. Explain retained images and direct missing-secret repairs to setup (`container_services._remove_replaced_image`).
- Refuse locked launchers before pull or installation. Use install Python with `-m kazma_cli update` and `--reinstall -y` for repair (`update._launchers_in_use`).
- Disclose unfixed unreachable advisories with reason and `reachable_if`. Fail reachable or unreviewed cases. Exclude hub skills from exemptions (`dependency_scanner.REVIEWED_ADVISORIES`).

