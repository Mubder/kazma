<!-- AGENTS.md, piece 21e-windows-installer. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 21e. Windows installer and release installs

- Build `scripts/windows_installer/` from signed release source archive using SHA-256-pinned Inno Setup 6.7.4 and `release_tree.shipped_files`. Include release marker (`tests/test_windows_installer.py`).
- Install under local Programs with one elevation. Invoke `setup.cmd -Mode express|full -Yes -NoElevate`. On restart exit 3 resume via RunOnce next sign-in (`tests/test_windows_installer.py`).
- Provide configured-port open, update and repair shortcuts. Uninstall via `kazma uninstall --yes` keeping data. Verify on clean VM via `scripts/windows_installer_drill.py` (`tests/test_windows_installer.py`).
- Recognize `.kazma-release.json` before editable checkout detection. Use `update._install_root` across install types (`tests/test_release_install.py`).
- Verify versioned source archive against SHA256SUMS, GitHub digest and Sigstore from SIGNED_FROM via `_source_archive` (`tests/test_release_supply_chain.py`).
- Back up before moving. Replace or remove shipped files only via `release_tree.apply_archive`. Protect `release_tree.KEPT` and owner files (`tests/test_release_install.py`).
- Reinstall held locked packages via `_reinstall_via_subprocess`. Restore tree and reinstall previous packages on refusal or failure (`tests/test_release_install.py`).
- Sign only via `.github/actions/sign-windows-installer`. Accept `KAZMA_WINDOWS_SIGNING` values signpath, ssl-com or artifact-signing. Refuse unknown services before sending. Report unset as unsigned (`tests/test_release_supply_chain.py`).
- Require valid timestamped signatures when enabled. Checksum, attest and Sigstore-sign installer. Restrict `windows-signing-test.yml` to test-built programs and sandbox signing without publication (`tests/test_release_supply_chain.py`).

