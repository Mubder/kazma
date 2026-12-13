<!-- AGENTS.md, piece testing-2-full-suite. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Three-tier verification

- Run focused tests per edit. Install hooks once per clone via `python -m pre_commit install` (`scripts/wt_pytest.py`).

**Tier 1**

- Check staged Python with Ruff, parse JavaScript and run `python scripts/agents_md.py check` for guide changes. Keep commits under ten seconds (`.pre-commit-config.yaml`).

**Tier 2**

- Run `python scripts/prepush.py` before handoff or branch push against origin/main. Stage new files first. Never edit files under test (`scripts/prepush.py`).
- Target 60–90 seconds. Select affected tests by 1.5 CI minutes plus blocking Ruff. Inspect --list and .pytest-tmp/prepush logs. Report all failures including successful retries (`scripts/prepush.py`).
- After collection input changes run `python scripts/generate_metrics.py --write --require-collected` in development environment. Stage receipts for test paths, tests, conftests and pyproject.toml (`scripts/generate_metrics.py`).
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

- Integrator pushes branch and opens PR to main. Await required checks before merge. Never push directly to main. Push-disabled builders stop after Tier 2 (`.github/workflows/ci.yml`).
- Use --only linux for source and register checks, --gates-here locally and --whole for full Linux. CI runs full suite for conftest changes (`scripts/prepush.py`).
- Use --only browser for nearby files and --all-browsers for all. Reproduce bandit and readme separately via --only (`scripts/prepush.py`).
- Run `python scripts/fast_test.py` locally without --chunks or xdist. Bound parallelism, isolate workers, kill timed-out trees, retry crashes and report unmeasured files (`tests/test_fast_test_runner.py`).
- Partition Tests into six shards with four chunks each and Playwright smoke into four. Assign by committed durations or path hash. Append browser files (`tests/test_ci_shards.py`).
- Keep aggregate check names and fail on skipped, cancelled or failed shards. Upload timings. Rebalance via `python scripts/ci_shards.py update <green run id>` (`tests/test_ci_shards.py`).
