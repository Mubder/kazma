<!-- AGENTS.md, piece 68-scorecard. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 68. Scorecard and coverage

- Default workflows to read-only. Limit writes to declared jobs (`tests/test_workflow_permissions.py`).
- Use `.github/actions/install-locked` in CI and digest-pinned uv exports in images. Require hashes. Install Kazma editable without dependencies or build isolation (`tests/test_installs_pinned_by_hash.py`).
- Lock extra job tools in unpublished dependency groups. Respect major caps. Install shipped wheels with --no-deps after locked dependencies (`tests/test_major_versions_held.py`).
- Keep workflow scanning exclusive of default setup. Preserve language categories (`.github/workflows/codeql.yml`).
- Add Atheris targets for outside-text parsers on Linux Python 3.12+. Run each 45 seconds per push and 300 weekly. Save failures (`.github/workflows/fuzz.yml`).
- Declare invariants in check(data). Exercise seeds and generated inputs across platforms. Fold Arabic search to fixed point and balance Telegram markup (`tests/test_fuzz_targets.py`).
- Match application ignores exactly to reviewed unreachable advisories. Separate docs build-only ignores. Pin locked versions and remove stale exemptions (`tests/test_osv_scanner_ignores.py`).
- Measure unit, PostgreSQL, browser, recovery, document container and Temporal suites daily or manually. Keep CI gates independent (`.github/workflows/coverage.yml`).
- Include subprocesses with absolute sources. Combine per-job flags via `.github/actions/coverage-upload` using OIDC only (`.github/actions/coverage-setup`).

