<!-- AGENTS.md, piece testing-2-full-suite. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Three-tier verification

Use `python scripts/wt_pytest.py <test_file>` during edits in any checkout.
In each clone install the hooks once with `python -m pre_commit install`
from the development environment.

**Tier 1 (every commit, under 10 seconds)** checks staged Python with Ruff,
parses staged JavaScript and runs `agents_md.py check` for guide changes.

**Tier 2 (before handoff or branch push, target 60–90 seconds)** runs with
`python scripts/prepush.py` against `origin/main`. It selects affected tests
up to 1.5 CI minutes and the blocking Ruff command. The budget ranks files.
Elapsed time varies. Stage new files first. Use `--list` for the plan.
Logs are in `.pytest-tmp/prepush/`. Report failures including retries that
passed alone. Never edit files under test during a run.

### Path-filter escalation table

Apply every matching row in addition to the default. Run named files with
`python scripts/wt_pytest.py` even if they exceeded the selection budget.

| Change | Additional check |
|---|---|
| `scripts/**`, `conftest.py`, or top-level repo files | `tests/test_install_edits_refused.py` and `tests/test_script_stream_errors_gate.py` |
| Delete or rename a `.py` file, or change any `__init__.py` | `tests/test_imports.py` |
| Async code, tools, stores, agent or safety code | `tests/test_static_gates.py` |
| A register in the root guide | Each corresponding gate, e.g. `tests/test_store_registry.py`, `tests/test_feature_grants.py` or `tests/test_shipped_config_defaults.py` |
| Spaces route or tool | `tests/test_space_matrix.py` |
| `kazma-ui/**` or `tests/e2e/**` | `python scripts/prepush.py --only tests,browser --near` |
| `AGENTS.md` or `docs/agents/**` | `tests/test_agents_md_names.py` and `tests/test_agents_md_split.py` |

For changed collection inputs, run `python scripts/generate_metrics.py --write --require-collected`
in the checkout's development environment and stage its outputs. The receipt
covers configured test paths, tests, conftests and pyproject.toml.

Separate checkouts can run Tier 2 concurrently. Only Linux, `--whole`,
`--all-browsers` or `--near-minutes` above 5 take the machine lock and check
for other heavy jobs. Respect the CPU schedule in the primary checkout's
`.kazma/fast_test.json`. `--cores 0` uses all cores. Never overlap full suites.

**Tier 3 (merge gate)** starts with the integrator pushing a branch and opening
a PR to `main`. A builder in a push-disabled lab hands off after Tier 2.
Agents never push directly to `main`. Wait for required GitHub checks before
merging. CI covers the full suite for conftest changes.

Use `--only linux` to include source and register gates, `--gates-here` to
also run them locally, or `--whole` for the full Linux suite. `--only browser`
runs nearby browser files. Only `--all-browsers` expands to every file.
`--only bandit` and `--only readme` reproduce those checks separately.

For a local full suite use `python scripts/fast_test.py` without `--chunks`.
Never use pytest-xdist here. Native crashes can lose tests. The runner limits
processes by memory and CPU, isolates each worker, kills a timed-out process
tree, retries crashed chunks and reports unmeasured files. A clean retry
cannot erase an observed failure. See `tests/test_fast_test_runner.py` and
`tests/test_prepush.py`.

- **CI's shards** (`scripts/ci_shards.py`, gate `tests/test_ci_shards.py`).
  `Tests` is six shards of `fast_test.py --shard K/6 --chunks 4`, `Playwright
  smoke` four of `ci_shards.py e2e`; on one runner they took 52-82 and 34
  minutes. A file's shard is a function of its path and the committed table
  (`scripts/ci_test_durations.json`; a hash of the path when it is not there),
  so every file is in exactly one, and a new file moves no other. A new browser
  file goes at the end of the list in `ci.yml`. The aggregate jobs keep the two
  names branch protection requires and fail when a shard failed, was cancelled
  or skipped. Each shard uploads what its files took: when the balance gate
  fails, `python scripts/ci_shards.py update <green run id>`.
