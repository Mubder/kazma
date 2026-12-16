<!-- AGENTS.md, piece testing-2-full-suite. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Three-tier verification

- Run focused tests per edit. Install hooks once per clone via `python -m pre_commit install` (`scripts/wt_pytest.py`).

**Tier 1**

- Keep pre-commit within 10 seconds after setup. Run Ruff, JavaScript parsing, actionlint and `python scripts/agents_md.py check` on applicable staged files (`.pre-commit-config.yaml`).

**Tier 2**

- Stage new files before handoff. Run `python scripts/prepush.py` against origin/main within 90 seconds. Never edit files under test.
- Budget 1.5 CI minutes for affected tests alongside blocking Ruff. Inspect --list and .pytest-tmp/prepush logs. Report all failures (testing-1, `scripts/prepush.py`).
- Add one `changelog.d/<slug>.md` fragment per change and never stage generated metrics. Refresh weekly, or when the owner asks, through one refresh PR (`scripts/refresh_repository.py`).
- Allow concurrent Tier 2 checkouts. Respect primary .kazma/fast_test.json CPU schedule. Never overlap full suites. --cores 0 selects all cores (`scripts/prepush.py`).
- Expect machine locking for Linux, --whole, --all-browsers and --near-minutes above five (`scripts/prepush.py`).

### Path-filter escalation checks

- Add every matching check regardless of selection budget. Run named tests explicitly (`scripts/wt_pytest.py`).
- Cover scripts, conftest and top-level edits (`tests/test_install_edits_refused.py`, `tests/test_script_stream_errors_gate.py`).
- Cover deleted or renamed Python files and any package initializer change (`tests/test_imports.py`).
- Cover async, tool, store, agent and safety changes (`tests/test_static_gates.py`).
- Run each affected register's own gate on root guide register changes (`tests/test_store_registry.py`, `tests/test_feature_grants.py`, `tests/test_shipped_config_defaults.py`).
- Cover Spaces routes and tools (`tests/test_space_matrix.py`).
- For kazma-ui or tests/e2e run `python scripts/prepush.py --only tests,browser --near` (`scripts/prepush.py`).
- Cover AGENTS.md and docs/agents changes (`tests/test_agents_md_names.py`, `tests/test_agents_md_split.py`).

**Tier 3**

- Optional before pushing: PR CI runs the same plan in parallel. Run `python scripts/prepush.py --only linux` outside the sandbox to reproduce a failed PR; for UI changes add `pr_plan`'s browser selection (--list).
- Linux uses only desktop-linux, never kazma-engine. Run `pr_plan` units, --whole for the full suite or --gates-here for additional local gates (`scripts/prepush.py`).
- Use --only browser for nearby files and --all-browsers for all. Reproduce bandit and readme separately via --only (`scripts/prepush.py`).
- Run `python scripts/fast_test.py` locally without --chunks or xdist. Bound parallelism, isolate workers, kill timed-out trees, retry crashes and report unmeasured files (`tests/test_fast_test_runner.py`).
- Partition Tests into twelve shards with four chunks each and Playwright smoke into eight. Assign by committed durations or path hash. Append browser files (`tests/test_ci_shards.py`).
- Keep aggregate check names and fail on skipped, cancelled or failed shards. Upload timings. Rebalance via `python scripts/ci_shards.py update <green run id>` (`tests/test_ci_shards.py`).
