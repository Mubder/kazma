## Local Linux checks follow the pull request test plan (2026-12-14)

**Developer** · The Linux check runs the same unit tests as CI and stops if Docker Desktop is unavailable.

The handoff check still runs affected tests and Ruff. Before pushing a branch,
run `python scripts/prepush.py --only linux`. For UI changes, also run the
browser tests listed by the PR plan. Pre-commit checks staged workflows
with actionlint, and CI checks every workflow with the same version.
