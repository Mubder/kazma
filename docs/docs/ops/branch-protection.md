---
id: branch-protection
title: Branch protection
sidebar_label: Branch protection
description: How main is protected, which checks it requires, and why no bot writes to it
---

# Protecting `main`

**State since 2026-09-27:** `main` is protected by the ruleset
`KazmaLatestRule` (section 2): every check in section 1 must pass (21
since 2026-10-15; the recovery drills check, added to CI on 2026-11-02,
joins the ruleset when the owner adds it), force pushes and deletion are blocked, and the repository
admin may bypass. Only the
owner (and the agent working with the owner's credentials) pushes to `main`;
no workflow writes to it (section 3). Before that day `main` had no protection
at all.

Protection is a repository setting, and only the owner changes it. This page
records what was set, and what has to stay in step with it.

## 1. The checks to require

Use these names exactly — they are the job names GitHub reports as status
checks for `.github/workflows/ci.yml`:

| Check | What it holds |
|---|---|
| `Tests` | the plan, all selected test shards and README metrics. Full runs use six shards with four chunks each and a 60-file process limit |
| `Tests (Postgres backend)` | every `@pytest.mark.postgres` test on a real Postgres |
| `Tests (pgvector)` | the Postgres-primary memory benchmark on a real pgvector, pgvector's own search beside the exact comparison; its floors report until they are locked from a named run, and a named test that skips fails it |
| `Tests (second lock on pgvector)` | Spaces' second lock's arming and rules tests on a Postgres that has pgvector, without and with the lock armed; its pgvector case may not skip |
| `Document worker container profile (real Docker)` | the worker and broker images build, the container policy attests from inside the image, the container-profile qualification suite passes with no skips, and the compose-shaped broker topology leaves no container behind |
| `Unified turn lifecycle (GATE)` | the chat turn in real browsers: approvals, reloads, watchers, chunked delivery |
| `Playwright smoke` | the plan and all selected browser shards. Full runs cover every browser file outside Unified turn lifecycle in four shards |
| `Windows selector-loop subset` | the Windows event-loop rules (§23) |
| `Compile Check` | `py_compile` over every `.py` |
| `Every module imports on its own` | each product module imported alone, in a fresh interpreter (`scripts/check_fresh_imports.py`) |
| `JS Syntax Check` | `node --check` over the static JS |
| `Lint (Ruff)` | advisory findings reported; the step itself must pass |
| `Security Scan` | bandit HIGH gate over product, `tests/`, `scripts/` |
| `Shipped wheel and locked dependencies` | the wheel builds and its pins resolve |
| `Fresh install (ubuntu-latest)` | `./setup.sh` installs Kazma from scratch on a clean runner, every part it chose is in place, and Kazma answers live and ready |
| `Fresh install (windows-latest)` | the same with `setup.cmd` on a clean Windows runner (no container parts: no virtualization there) |
| `Upgrade from the last release (ubuntu-latest)` | the previous release, installed with its own locked versions, is upgraded to this commit's wheel on the same data; it starts, answers and keeps its settings and stores (`scripts/upgrade_drill.py`) |
| `Upgrade from the last release (windows-latest)` | the same drill on Windows |
| `Recovery drills (real restic, a real Postgres stopped)` | a backup restored by real restic recalls its memory (a SQLite install's restore passes), a throwaway Postgres stopped and started under a real settings store, the memory restore drill on Postgres, and the real guard reloading the real server with a chat turn and an OCR job running (a hard kill as the control); a skip fails the job |
| `Temporal recovery drill` | real Temporal protocol and workflow sandbox, including acknowledgement loss |
| `Runtime hardening (ubuntu-latest, Python 3.11)` | recovery, workspace isolation, approvals and review |
| `Runtime hardening (ubuntu-latest, Python 3.12)` | the same acceptance set on Python 3.12 |
| `Runtime hardening (ubuntu-latest, Python 3.13)` | the same acceptance set on Python 3.13 |
| `Runtime hardening (ubuntu-latest, Python 3.14)` | the same acceptance set on Python 3.14 |
| `Runtime hardening (windows-latest, Python 3.11)` | Windows ownership and runtime acceptance |
| `Runtime hardening (windows-latest, Python 3.12)` | the same Windows acceptance set on Python 3.12 |
| `Runtime hardening (windows-latest, Python 3.13)` | the same Windows acceptance set on Python 3.13 |
| `Runtime hardening (windows-latest, Python 3.14)` | the same Windows acceptance set on Python 3.14 |

The ruleset requires the other 21. The recovery drills check was added to CI
on 2026-11-02 (roadmap theme 2) and joins the ruleset when the owner adds it
(section 2). The nine recovery and compatibility checks were
added to CI on 2026-10-05, then to the ruleset. The document worker check was
the last one added to the ruleset, on 2026-10-15, with the owner's approval
(`gh api -X PUT`, section 2). Only that approval changed the setting; this
page itself does not. Matrix templates are expanded here: a literal `${{ matrix.os }}`
is not a check name GitHub will report. The shards (`Tests, shard 1`,
`Playwright, shard 1`, ...) and `README metrics` are not required themselves:
their number may change, and the two aggregate checks above fail when any of
them failed, was cancelled or was skipped (`tests/test_ci_shards.py`).

### Pull requests and main

Preview the PR plan with `python scripts/prepush.py --list`. CI includes every
nearby test, even those beyond the local time budget, plus source and register
checks. Specialist jobs run when their paths or test inputs change. Their
literal check names remain visible when skipped. Shared UI changes expand
browser coverage independently of unit coverage.

Add the `full-ci` label for every job. Shared test helpers, dependencies, CI
configuration, Python package initializers, Python removals and broad or
unclassifiable changes also select the full suite.

Each push to main replaces the previous push run. A separate nightly run at
01:17 UTC also exercises the full suite. Fix a failing main immediately.
The reporting workflow maintains a single issue with the failing commit,
jobs and run link and closes it on recovery.

## 2. The ruleset

**Settings → Rules → Rulesets → New branch ruleset**

- **Enforcement:** Active. **Target:** the default branch (`main`).
- **Bypass list:** *Repository admin*. This keeps the owner's direct pushes —
  the way this repository works (AGENTS.md, and the agent pushes with the
  owner's credentials) — while everyone else must pass the checks.
- **Rules:** Restrict deletions; Block force pushes; Require status checks
  to pass, with the check NAMES in the table above, each added with
  the GitHub Actions source. Leave "require branches to be up to date" off:
  with direct pushes it would force a rebase-and-wait on every push for no
  extra safety (the checks run on the pushed commit itself).

The table is kept equal to CI's job names by a test
(`tests/test_branch_protection_runbook.py`). That file is not a check: a
required check must be a job name GitHub reports, or it never passes. On
2026-09-27 the ruleset was first saved with that file name as its only
required check, and targeting no branch.

**As enabled (2026-09-27):** ruleset `KazmaLatestRule`, Active, targets
`~DEFAULT_BRANCH` and `refs/heads/main`, bypass Repository admin (always),
rules: restrict deletions, block force pushes, the eleven checks. The same
settings as JSON, applied with
`gh api -X PUT repos/Mubder/kazma/rulesets/<id> --input ruleset.json`:
`name`, `target: branch`, `enforcement: active`, `conditions.ref_name.include`,
`bypass_actors: [{actor_id: 5, actor_type: RepositoryRole, bypass_mode:
always}]`, and `rules`: `deletion`, `non_fast_forward`,
`required_status_checks` with each check as
`{context: <name>, integration_id: 15368}` (15368 is the GitHub Actions app,
so only a real CI run can satisfy a check).

Verify afterwards: `gh api repos/Mubder/kazma/rulesets` lists the ruleset,
and a push from an account without the bypass is rejected with
"required status checks".

## 3. Repository refreshes go through a pull request

The daily metrics workflow reads main with `contents: read`. Its website
publication uses the existing website credential. A separate job checks
the collection receipt, README and pending changelog entries on main
([Website metrics](website-metrics.md)).

When the check reports stale files, run `python scripts/refresh_repository.py`
on a fresh branch from main. Open one PR with all the changes and wait for
the required checks. The README metrics job checks live collection and the
published snapshot on every PR. It accepts direct changelog changes only
when they reproduce the compiler output with its fragment deletions or the
release script's version entry. The workflow never pushes to main.

## 4. Kept in step with the ruleset

- The check table above is held equal to CI's job names by
  `tests/test_branch_protection_runbook.py`. A job added to CI must be added
  to the ruleset too, or protection does not require it.
- AGENTS.md §31 and `docs/KNOWN_GAPS.md` record the protection (updated
  2026-09-27).
