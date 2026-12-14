"""The branch-protection runbook names every CI job, and nothing else.

``docs/docs/ops/branch-protection.md`` lists the status checks to require, by
the name GitHub reports for each job in ``.github/workflows/ci.yml``. A job
added to CI and left off the list is a check protection would not require; a
listed name that no job reports is a required check that never arrives, and
GitHub then blocks every push to ``main``.
"""

from __future__ import annotations

import re
from itertools import product
from pathlib import Path

import yaml

from scripts import prepush

REPO = Path(__file__).resolve().parents[1]
CI = REPO / ".github" / "workflows" / "ci.yml"
RUNBOOK = REPO / "docs" / "docs" / "ops" / "branch-protection.md"


def behind_an_aggregate(jobs: dict) -> set[str]:
    """Jobs another job reports for: it needs them, runs whatever they ended
    as, and reads every result (``tests/test_ci_shards.py`` runs that gate).
    Protection requires the aggregate; a shard's own name changes with the
    number of shards."""
    behind: set[str] = set()
    for job in jobs.values():
        always = str(job.get("if") or "").strip("${} ") == "always()"
        reads = any("needs.*.result" in str((step.get("env") or {}).get("RESULTS")) for step in job.get("steps") or [])
        if always and reads:
            behind |= set(job.get("needs") or [])
    return behind


def ci_check_names(ci_text: str) -> set[str]:
    jobs = (yaml.safe_load(ci_text) or {}).get("jobs") or {}
    names: set[str] = set()
    hidden = behind_an_aggregate(jobs)
    for key, job in jobs.items():
        if key in hidden:
            continue
        template = str(job.get("name") or key)
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        axes = {axis: values for axis, values in matrix.items() if axis not in ("include", "exclude")}
        for values in product(*axes.values()):
            variables = dict(zip(axes, values))
            names.add(re.sub(r"\$\{\{\s*matrix\.(\w+)\s*\}\}",
                             lambda match: str(variables[match.group(1)]), template))
    return names


def runbook_check_names(runbook_text: str) -> set[str]:
    section = runbook_text.split("## 1. The checks to require", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^\| `([^`]+)` \|", section, re.M))


def plan_selector(condition: str) -> str | None:
    match = re.fullmatch(r"fromJSON\(needs\.plan\.outputs\.selection\)\.jobs\['([\w-]+)'\]", condition)
    return match[1] if match else None


def skipped_in_merge_group(jobs: dict) -> set[str]:
    """Accept only unconditional jobs and selectors enabled by the full plan.

    Include dependencies too. A skipped plan or shard breaks its aggregate.
    """
    enabled = prepush.full_plan("merge_group")["jobs"]
    return {
        key for key, job in jobs.items()
        if "if" in job and job["if"] != "always()"
        and (job.get("needs") != ["plan"] or not enabled.get(plan_selector(str(job["if"]))))
    }


def test_merge_group_reports_every_required_check():
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    assert skipped_in_merge_group(jobs) == set()
    jobs["compile-check"]["if"] = "github.event_name != 'merge_group'"
    assert skipped_in_merge_group(jobs) == {"compile-check"}


def test_the_runbook_lists_exactly_the_ci_checks():
    ci = ci_check_names(CI.read_text(encoding="utf-8"))
    runbook = runbook_check_names(RUNBOOK.read_text(encoding="utf-8"))
    assert ci - runbook == set(), f"CI jobs the runbook would not require: {sorted(ci - runbook)}"
    assert runbook - ci == set(), f"required checks no CI job reports: {sorted(runbook - ci)}"


def test_the_comparison_sees_a_missing_job():
    """Negative control: a runbook one job short is caught."""
    ci_text = "jobs:\n  a:\n    name: Alpha\n  b:\n    name: Beta\n"
    runbook = "## 1. The checks to require\n\n| Check | What |\n|---|---|\n| `Alpha` | a |\n\n## 2. Next\n"
    assert ci_check_names(ci_text) - runbook_check_names(runbook) == {"Beta"}


def test_matrix_checks_use_actual_reported_names():
    ci = 'jobs:\n  a:\n    name: Check (${{ matrix.os }}, ${{ matrix.python }})\n    strategy:\n      matrix:\n        os: [linux, windows]\n        python: ["3.11", "3.12"]\n'
    assert ci_check_names(ci) == {f"Check ({os}, {python})" for os in ("linux", "windows") for python in ("3.11", "3.12")}


def test_only_a_job_whose_result_an_aggregate_reads_is_left_out():
    """Control: a job that is merely needed is still a check to require."""
    aggregate = (
        "  all:@    name: All@    needs: [a]@    if: always()@    steps:@"
        "      - run: x@        env:@          RESULTS: ${{ join(needs.*.result, ' ') }}@"
    ).replace("@", "\n")
    base = "jobs:\n  a:\n    name: Alpha\n"
    assert ci_check_names(base + aggregate) == {"All"}
    assert ci_check_names(base + aggregate.replace("    if: always()\n", "")) == {"All", "Alpha"}
    assert ci_check_names(base + aggregate.replace("needs.*.result", "needs.b.result")) == {"All", "Alpha"}


def test_required_names_survive_selected_and_full_runs():
    # Job if is evaluated before matrix expansion. Every conditional protected
    # job must have a literal name even when Actions skips it without a runner.
    source = CI.read_text(encoding="utf-8")
    jobs = yaml.safe_load(source)["jobs"]
    required = runbook_check_names(RUNBOOK.read_text(encoding="utf-8"))
    decisions = prepush.full_plan("push")["jobs"]
    for full in (False, True):
        flags = dict.fromkeys(decisions, full)
        reported = set()
        for key, job in jobs.items():
            if key in behind_an_aggregate(jobs):
                continue
            name = job["name"]
            condition = job.get("if", "")
            if condition and condition != "always()":
                group = plan_selector(condition)
                assert group and job["needs"] == ["plan"]
                assert key == group or key.startswith(group + "-")
                assert flags[group] is full
                assert job["steps"] == jobs[group]["steps"]
                assert "matrix" not in job.get("strategy", {})
            assert name not in reported
            reported.add(name)
        assert reported == required
    for os_name in ("ubuntu-latest", "windows-latest"):
        for version in ("3.11", "3.12", "3.13", "3.14"):
            check = f"Runtime hardening ({os_name}, Python {version})"
            job = next(j for j in jobs.values() if j.get("name") == check)
            assert job["runs-on"] == os_name and job["env"]["PYTHON_VERSION"] == version
    broken = source.replace("    name: Tests (pgvector)", "    name: Other")
    assert required - ci_check_names(broken) == {"Tests (pgvector)"}
