"""Every test file runs in exactly one CI shard, and one check says so.

The Tests and Playwright jobs are matrix shards since 2026-11-25
(``scripts/ci_shards.py``). Held here: the shards partition what git lists (no
file lost, none twice, the browser files included), a new file lands in one
shard and moves no other, and the aggregate jobs keep the names branch
protection requires and pass only when every shard did. Each rule has its
negative control.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
CI = REPO / ".github" / "workflows" / "ci.yml"

#: The aggregate job of each shard matrix, and the check name it reports.
AGGREGATES = {"tests": "Tests", "playwright-smoke": "Playwright smoke"}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


prepush = _load("prepush")
ci_shards = _load("ci_shards")


def _full_count(kind: str) -> int:
    numbers = ci_shards.plan_shards(prepush.full_plan("push"), kind)
    assert numbers == list(range(1, 13 if kind == "unit" else 9))
    return len(numbers)


def _jobs(text: str | None = None) -> dict:
    return yaml.safe_load(text if text is not None else CI.read_text(encoding="utf-8"))["jobs"]


def _git_listed(*patterns: str) -> set[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", *patterns],
                         cwd=REPO, capture_output=True, check=True).stdout.decode()
    return {name for name in out.split("\0") if name and (REPO / name).is_file()}


def partition_problems(shards: list[list[str]], expected: set[str]) -> list[str]:
    """Why *shards* is not a partition of *expected*."""
    dealt = [name for shard in shards for name in shard]
    problems = [f"in no shard: {name}" for name in sorted(expected - set(dealt))]
    problems += [f"in two shards: {name}" for name in sorted({n for n in dealt if dealt.count(n) > 1})]
    problems += [f"not a test file: {name}" for name in sorted(set(dealt) - expected)]
    return problems


# ── the partition ────────────────────────────────────────────────────────

def _unit_shards_as_ci_runs_them() -> list[list[str]]:
    """What each Tests shard's own command would run, asked of that command."""
    count = _full_count("unit")
    shards = []
    for n in range(1, count + 1):
        out = subprocess.run([sys.executable, str(REPO / "scripts" / "fast_test.py"), "--shard", f"{n}/{count}",
                              "--list"], cwd=REPO, capture_output=True, text=True, timeout=120)
        assert out.returncode == 0, out.stderr
        shards.append([line for line in out.stdout.splitlines() if line.endswith(".py")])
    return shards


def test_every_unit_test_file_runs_in_exactly_one_shard():
    fast_test = _load("fast_test")
    roots = tuple(f"{d.rstrip('/')}/" for d in fast_test.TEST_DIRS)
    listed = {name for name in _git_listed("*.py")
              if name.startswith(roots) and "e2e" not in Path(name).parts
              and (Path(name).name.startswith("test_") or name.endswith("_test.py"))}
    assert len(listed) > 1500, len(listed)  # the enumeration itself is not blind
    shards = _unit_shards_as_ci_runs_them()
    ignored = set(ci_shards.unit_files()) - listed  # a file git does not list runs here and nowhere else
    assert partition_problems([[n for n in s if n not in ignored] for s in shards], listed) == []
    assert all(shards), "a shard with no file"


def _bash_words(script: str) -> str:
    return "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in script.splitlines())


def browser_files_by_job(jobs: dict) -> dict[str, list[str]]:
    """The tests/e2e files each job's ``run:`` scripts name, comments dropped."""
    found: dict[str, list[str]] = {}
    for key, job in jobs.items():
        for step in job.get("steps") or []:
            names = re.findall(r"tests/e2e/test_\w+\.py", _bash_words(str(step.get("run") or "")))
            if names:
                found.setdefault(key, []).extend(names)
    return found


def test_every_browser_file_runs_in_exactly_one_shard():
    named = browser_files_by_job(_jobs())
    expected = _git_listed("tests/e2e/test_*.py")
    assert len(expected) > 80, len(expected)
    assert set(named) == {"playwright-smoke", "unified-turn-lifecycle"}, sorted(named)
    assert partition_problems([named["playwright-smoke"], named["unified-turn-lifecycle"]], expected) == []
    count = _full_count("e2e")
    shards = ci_shards.assign(named["playwright-smoke"], count, "e2e")
    assert partition_problems(shards, set(named["playwright-smoke"])) == []
    assert all(shards), "a shard with no file"


def test_control_a_lost_a_repeated_and_an_unknown_file_are_found():
    assert partition_problems([["a", "b"], ["c"]], {"a", "b", "c"}) == []
    assert partition_problems([["a"], ["c"]], {"a", "b", "c"}) == ["in no shard: b"]
    assert partition_problems([["a", "b"], ["b", "c"]], {"a", "b", "c"}) == ["in two shards: b"]
    assert partition_problems([["a", "x"]], {"a"}) == ["not a test file: x"]
    only_explained = {"p": {"steps": [{"run": "files=(\n  # tests/e2e/test_a.py\n  tests/e2e/test_b.py\n)"}]}}
    assert browser_files_by_job(only_explained) == {"p": ["tests/e2e/test_b.py"]}


@pytest.mark.parametrize("kind", ["unit", "e2e"])
def test_a_new_file_lands_in_one_shard_and_moves_no_other(kind):
    table = ci_shards.load_table(kind)
    files = sorted(table)
    before = ci_shards.assign(files, 6, kind)
    new = "tests/test_written_tomorrow.py"
    after = ci_shards.assign([*files, new], 6, kind)
    assert sum(new in shard for shard in after) == 1
    assert [[n for n in s if n != new] for s in after] == before
    assert ci_shards.assign([*files, new], 6, kind) == after  # one answer, every time
    gone = files[0]
    assert [[n for n in s if n != gone] for s in before] == ci_shards.assign(files[1:], 6, kind)


def test_the_browser_runner_runs_its_shard_and_refuses_a_wrong_list(monkeypatch, capsys):
    ran: list[list[str]] = []
    monkeypatch.setattr(ci_shards.subprocess, "call", lambda cmd, cwd: ran.append(cmd) or 0)
    files = sorted(_git_listed("tests/e2e/test_*.py"))
    for n in (1, 2, 3):
        assert ci_shards.main(["e2e", "--shard", f"{n}/3", *files]) == 0
    dealt = [[word for word in cmd if word.startswith("tests/e2e/")] for cmd in ran]
    assert partition_problems(dealt, set(files)) == []
    ran.clear()
    assert ci_shards.main(["e2e", "--shard", "1/3", *files, files[0]]) == 2
    assert ci_shards.main(["e2e", "--shard", "1/3", *files, "tests/e2e/test_gone.py"]) == 2
    assert ran == []
    with pytest.raises(SystemExit):
        ci_shards.main(["e2e", "--shard", "4/3", *files])


def test_a_failing_browser_shard_fails(tmp_path, monkeypatch):
    """A real pytest: its exit code is the shard's, and what it took is written."""
    suite = tmp_path / "tests" / "e2e"
    suite.mkdir(parents=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (suite / "test_fails.py").write_text("def test_fails():\n    assert False\n", encoding="utf-8")
    (suite / "test_passes.py").write_text("def test_passes():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(ci_shards, "REPO", tmp_path)
    took = tmp_path / "took.json"
    assert ci_shards.run_e2e((1, 1), ["tests/e2e/test_passes.py", "tests/e2e/test_fails.py"], took) == 1
    assert set(json.loads(took.read_text())["e2e"]) == {"tests/e2e/test_passes.py", "tests/e2e/test_fails.py"}
    assert ci_shards.run_e2e((1, 1), ["tests/e2e/test_passes.py"], None) == 0


# ── the shards' balance ──────────────────────────────────────────────────

@pytest.mark.parametrize("kind,job", [("unit", "tests"), ("e2e", "playwright-smoke")])
def test_no_shard_is_much_longer_than_the_others(kind, job):
    """The slowest shard is the wait. Refresh the table when this fails:
    ``python scripts/ci_shards.py update <a green CI run's id>``."""
    table = ci_shards.load_table(kind)
    files = ci_shards.unit_files() if kind == "unit" else browser_files_by_job(_jobs())[job]
    median = sorted(table.values())[len(table) // 2]
    count = _full_count(kind)
    loads = [sum(table.get(n, median) for n in shard) for shard in ci_shards.assign(files, count, kind)]
    assert max(loads) <= max(1.35 * sum(loads) / count, max(table.values())), [round(x) for x in loads]


# ── the aggregate jobs ───────────────────────────────────────────────────

def aggregate_problems(jobs: dict) -> list[str]:
    problems: list[str] = []
    for shards, name in AGGREGATES.items():
        holders = [key for key, job in jobs.items() if job.get("name") == name]
        if len(holders) != 1 or holders[0] == shards:
            problems.append(f"{name!r} is reported by {holders}")
            continue
        job = jobs[holders[0]]
        if shards not in (job.get("needs") or []):
            problems.append(f"{name!r} does not need {shards!r}")
        if str(job.get("if") or "").strip("${} ") != "always()":
            problems.append(f"{name!r} is skipped when a shard fails: a skipped check can count as passed")
        steps = job.get("steps") or []
        if len(steps) != 1 or steps[0].get("env", {}).get("RESULTS") != "${{ join(needs.*.result, ' ') }}":
            problems.append(f"{name!r} does not read every result")
        if any(step.get("continue-on-error") or step.get("if") for step in steps) or job.get("continue-on-error"):
            problems.append(f"{name!r} can pass without its gate")
        matrix = (jobs[shards].get("strategy") or {}).get("matrix") or {}
        kind = "unit" if shards == "tests" else "e2e"
        expected = "${{ fromJSON(needs.plan.outputs.selection)." + kind + "_shards }}"
        if matrix != {"shard": expected}:
            problems.append(f"{shards!r} ignores its planned shards")
        if ("plan" not in job["needs"] or jobs[shards].get("needs") != ["plan"]
                or jobs[shards].get("env", {}).get("CI_SELECTION") != "${{ needs.plan.outputs.selection }}"):
            problems.append(f"{shards!r} disconnected from the plan")
        if jobs[shards].get("continue-on-error") or (jobs[shards].get("strategy") or {}).get("fail-fast") is not False:
            problems.append(f"{shards!r} must run every shard to its end, and let none fail quietly")
        runs = [str(s.get("run") or "") for s in jobs[shards].get("steps") or []]
        command = [r for r in runs if "--shard" in r]
        own = "--shard ${{ matrix.shard }}/${{ strategy.job-total }}"
        required = (["ci_shards.py unit " + own, "selection=(" + own, '--files-from "$files"',
                     'fast_test.py "${selection[@]}"'] if kind == "unit"
                    else ["ci_shards.py e2e --planned " + own, '"${files[@]}"'])
        if len(command) != 1 or not all(word in command[0] for word in required):
            problems.append(f"{shards!r} does not run its own shard of all of them")
    return problems


def test_the_aggregates_keep_the_required_names_and_need_every_shard():
    jobs = _jobs()
    assert aggregate_problems(jobs) == []
    assert "readme-metrics" in jobs["tests-passed"]["needs"]
    assert jobs["plan"]["outputs"]["selection"] == "${{ steps.select.outputs.selection }}"
    assert any(step.get("id") == "select" and step.get("run") == "python scripts/ci_shards.py plan"
               for step in jobs["plan"]["steps"])


@pytest.mark.parametrize("old,new", [
    ("    needs: [plan, tests, readme-metrics]\n", "    needs: [readme-metrics]\n"),
    ("\n    if: always()\n", "\n"),
    ("\n    if: always()\n", "\n    if: success()\n"),
    ("\n    if: always()\n", "\n    if: github.event_name != 'merge_group'\n"),
    ("RESULTS: ${{ join(needs.*.result, ' ') }}", "RESULTS: success"),
    (".unit_shards }}", ".e2e_shards }}"),
    ("e2e --planned", "e2e"),
    ('--files-from "$files"', '--files-from wrong'),
    ("--shard ${{ matrix.shard }}/${{ strategy.job-total }}", "--shard ${{ matrix.shard }}/5"),
    ("    name: Tests, shard ${{ matrix.shard }}\n", "    name: Tests\n"),
])
def test_control_an_aggregate_that_would_pass_anyway_is_found(old, new):
    text = CI.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert old in text
    assert aggregate_problems(_jobs(text.replace(old, new))) != []


def _bash() -> str | None:
    for name in ("bash", r"C:\Program Files\Git\bin\bash.exe"):
        found = shutil.which(name)
        if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
            return found
    return None


@pytest.mark.parametrize("results,passes", [
    ("success", True), ("success success", True), ("success failure", False), ("cancelled success", False),
    ("skipped", False), ("", False),
])
def test_the_aggregates_gate_itself(results, passes):
    bash = _bash()
    if bash is None:
        pytest.skip("no bash on this machine (CI has one)")
    for key in ("tests-passed", "playwright-smoke-passed"):
        script = _jobs()[key]["steps"][0]["run"]
        out = subprocess.run([bash, "-e", "-c", script], env={"RESULTS": results, "PATH": "/usr/bin:/bin"},
                             capture_output=True, timeout=60)
        assert (out.returncode == 0) is passes, (key, results, out.stdout)


# ── the packages each Tests shard downloads ──────────────────────────────

_STUBS = r'''
sudo() { "$@"; }
timeout() { shift; "$@"; }
tee() { cat > /dev/null; echo "mirror" >> "$LOG"; }
fc-list() { echo "Noto Naskh Arabic"; }
apt-get() {
  case "$*" in
    update) echo update >> "$LOG" ;;
    *--download-only*) echo download >> "$LOG"; [ "$(grep -c download "$LOG")" -gt "$SLOW" ] ;;
    *) echo install >> "$LOG"; [ "$INSTALLS" = yes ] ;;
  esac
}
'''


def _package_step(bash: str, script: str, log: Path, slow: int, installs: str = "yes") -> tuple[bool, list[str]]:
    """The step with the first *slow* downloads cut off: whether it passed, and what it asked for."""
    log.write_text("", encoding="utf-8")
    out = subprocess.run([bash, "-e", "-c", _STUBS + script], capture_output=True, timeout=60,
                         env={"LOG": log.as_posix(), "SLOW": str(slow), "INSTALLS": installs, "PATH": "/usr/bin:/bin"})
    return out.returncode == 0, log.read_text(encoding="utf-8").split()


def _unscoped_downloads(jobs):
    missing = []
    for job, spec in jobs.items():
        scoped = False
        for step in spec.get("steps", []):
            script = step.get("run", "")
            if "ubuntu.sources" in script and "Dir::Etc::sourceparts" in script:
                scoped = True
            if not scoped and ("apt-get update" in script or "--with-deps" in script):
                missing.append(job)
    return missing


def test_package_downloads_do_not_depend_on_unrelated_runner_feeds():
    assert not _unscoped_downloads(_jobs())
    for command in ("sudo apt-get update", "python -m playwright install chromium --with-deps"):
        assert _unscoped_downloads({"unscoped": {"steps": [{"run": command}]}}) == ["unscoped"]


def test_a_slow_package_mirror_is_left_and_a_missing_package_still_fails(tmp_path):
    bash = _bash()
    if bash is None:
        pytest.skip("no bash on this machine (CI has one)")
    script = next(s["run"] for s in _jobs()["tests"]["steps"] if s.get("name") == "Install Arabic rendering system deps")
    log = tmp_path / "asked.txt"
    other = ["update", "download", "download", "mirror", "update", "download"]
    assert _package_step(bash, script, log, 0) == (True, ["update", "download", "install"])
    assert _package_step(bash, script, log, 1) == (True, ["update", "download", "download", "install"])
    assert _package_step(bash, script, log, 2) == (True, [*other, "install"])
    assert _package_step(bash, script, log, 3) == (False, other)  # no mirror has them
    assert _package_step(bash, script, log, 0, installs="no") == (False, ["update", "download", "install"])
    # Every download is bounded, and what is installed is what was downloaded.
    asked = re.findall(r"apt-get install .*", script)
    assert len(asked) == 2 and all('"${packages[@]}"' in line for line in asked)
    assert 'sudo timeout "$1" apt-get install' in script and re.findall(r"\bdownload (\d+)", script) == ["90", "90", "900"]
    assert "https://archive.ubuntu.com/ubuntu/" in script and "http://" not in script
    # Control: a step that forgives its install is found by the same run.
    forgiving = script.replace('--no-install-recommends "${packages[@]}"\nfonts', '--no-install-recommends "${packages[@]}" || true\nfonts')
    assert forgiving != script
    assert _package_step(bash, forgiving, log, 0, installs="no")[0]


# ── the table ────────────────────────────────────────────────────────────

def test_update_merges_a_runs_measurements(tmp_path, monkeypatch):
    table = tmp_path / "table.json"
    table.write_text(json.dumps({"unit": {"tests/test_a.py": 1.0, "tests/test_gone.py": 9.0}, "e2e": {}}))
    monkeypatch.setattr(ci_shards, "TABLE", table)
    monkeypatch.setattr(ci_shards, "unit_files", lambda: ["tests/test_a.py", "tests/test_b.py"])
    monkeypatch.setattr(ci_shards, "e2e_files", lambda: ["tests/e2e/test_c.py"])

    def download(cmd, cwd):
        folder = Path(cmd[cmd.index("--dir") + 1])
        for n, body in enumerate(({"unit": {"tests/test_b.py": 2.5}}, {"e2e": {"tests/e2e/test_c.py": 30}})):
            (folder / f"test-durations-{n}").mkdir()
            (folder / f"test-durations-{n}" / "test-durations.json").write_text(json.dumps(body))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(ci_shards.subprocess, "run", download)
    assert ci_shards.update(123) == 0
    data = json.loads(table.read_text(encoding="utf-8"))
    assert data == {"unit": {"tests/test_a.py": 1.0, "tests/test_b.py": 2.5}, "e2e": {"tests/e2e/test_c.py": 30.0},
                    "measured": "CI run 123"}


def test_durations_are_read_from_a_real_report(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (suite / "test_slow.py").write_text(
        "import time\ndef test_a():\n    time.sleep(0.3)\ndef test_b():\n    time.sleep(0.3)\n", encoding="utf-8")
    report = tmp_path / "junit.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
                    *ci_shards.JUNIT_OPTIONS], cwd=suite, check=True, capture_output=True, timeout=120)
    seconds = ci_shards.durations_of(report)
    assert list(seconds) == ["test_slow.py"] and 0.5 < seconds["test_slow.py"] < 20


def test_only_a_run_number_is_passed_to_gh(monkeypatch):
    asked: list[int] = []
    monkeypatch.setattr(ci_shards, "update", lambda run_id: asked.append(run_id) or 0)
    assert ci_shards.main(["update", "45712858239"]) == 0
    for wrong in ("--repo=other/one", "latest", "1; rm"):
        with pytest.raises(SystemExit):
            ci_shards.main(["update", wrong])
    assert asked == [45712858239]


def test_a_path_outside_the_repository_and_the_temp_folders_is_refused(tmp_path, monkeypatch):
    assert ci_shards.contained(tmp_path / "x.json") == (tmp_path / "x.json").resolve()
    assert ci_shards.contained(REPO / ".pytest-tmp" / "x.json")
    outside = Path(REPO.anchor) / "elsewhere" / "x.json"
    for wrong in (outside, REPO / ".." / ".." / ".." / ".." / ".." / ".." / "x.json"):
        with pytest.raises(SystemExit):
            ci_shards.contained(wrong)
    with pytest.raises(SystemExit):
        ci_shards.write_durations(outside, "unit", {})
    assert not outside.exists()
    monkeypatch.setenv("RUNNER_TEMP", str(outside.parent))  # GitHub's own temp folder
    assert ci_shards.contained(outside) == outside.resolve()


# ── what may hold the runners the required checks wait for ───────────────
# Run 45723281289 (2026-11-25): the shards of main's run ended at 12 minutes
# and `Tests` and `Playwright smoke` started 19 minutes later. A job that needs
# others is queued only when they end, behind every job queued meanwhile: ten
# Dependabot pull requests' runs of 36 jobs each, and Coverage's six.

def queue_problems(ci: dict, coverage: dict, dependabot: dict) -> list[str]:
    problems = []
    group = str((ci.get("concurrency") or {}).get("group") or "")
    cancel = str((ci.get("concurrency") or {}).get("cancel-in-progress"))
    if group != "ci-${{ github.event_name }}-${{ github.event.pull_request.number || github.ref }}":
        problems.append("group by PR, coalesce main and isolate the schedule")
    if cancel != "${{ github.event_name != 'schedule' }}":
        problems.append("cancel superseded pushes and PRs only")
    events = ci.get(True) or ci.get("on") or {}
    if (events.get("push") != {"branches": ["main"]} or not events.get("schedule")
            or events.get("merge_group") != {"types": ["checks_requested"]}
            or events.get("pull_request") != {"branches": ["main"],
                                              "types": ["opened", "synchronize", "reopened", "labeled", "unlabeled"]}):
        problems.append("missing or filtered full/PR trigger")
    triggers = coverage.get(True) or coverage.get("on") or {}
    if "push" in triggers or "pull_request" in triggers:
        problems.append("Coverage runs on a push: its six jobs hold the runners CI's required checks wait for")
    for update in dependabot["updates"]:
        if update["package-ecosystem"] != "npm" and not update.get("groups"):
            problems.append(f"Dependabot opens one pull request per {update['package-ecosystem']} update")
    return problems


def _workflow(name: str) -> dict:
    return yaml.safe_load((REPO / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def test_nothing_queues_ahead_of_the_required_checks_that_need_not():
    dependabot = yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert queue_problems(_workflow("ci.yml"), _workflow("coverage.yml"), dependabot) == []


def test_control_each_rule_finds_what_it_is_for():
    dependabot = yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    ci, coverage = _workflow("ci.yml"), _workflow("coverage.yml")
    assert len(queue_problems({**ci, "concurrency": None}, coverage, dependabot)) == 2
    every_push = {**ci, "concurrency": {**ci["concurrency"], "cancel-in-progress": True}}
    assert queue_problems(every_push, coverage, dependabot) == [
        "cancel superseded pushes and PRs only"]
    assert queue_problems(ci, {True: {"push": {"branches": ["main"]}}}, dependabot) != []
    one_each = {"updates": [{**u, "groups": None} for u in dependabot["updates"]]}
    assert any("github-actions" in p for p in queue_problems(ci, coverage, one_each))


def test_event_policy_and_local_preview_share_one_selector(monkeypatch):
    import prepush as shared

    pr = {"pull_request": {"base": {"sha": "base"}, "labels": []}}
    calls = []
    monkeypatch.setattr(shared, "changed_files", lambda base: ["docs/a.md"] if base == "base" else [])
    monkeypatch.setattr(shared, "pr_plan", lambda names: calls.append(names) or shared.full_plan("preview"))
    assert ci_shards.event_plan("pull_request", pr)["reason"] == "preview"
    pr["pull_request"]["labels"] = [{"name": "full-ci"}]
    for event in ("pull_request", "push", "schedule"):
        plan = ci_shards.event_plan(event, pr)
        assert all(plan["jobs"].values()) and plan["unit"] is plan["e2e"] is None
    assert calls == [["docs/a.md"]]
    assert ci_shards.event_plan("pull_request", {})["unit"] is None
    monkeypatch.setattr(shared, "changed_files", lambda base: (_ for _ in ()).throw(RuntimeError("no base")))
    pr["pull_request"]["labels"] = []
    assert ci_shards.event_plan("pull_request", pr)["unit"] is None


def test_published_plan_runs_exact_partitions_and_empty_browser(monkeypatch, tmp_path):
    chosen = sorted(prepush.MANDATORY)
    smoke = browser_files_by_job(_jobs())["playwright-smoke"]
    plan = {"unit": chosen, "e2e": sorted(smoke[:8]), "sha": "commit"}
    monkeypatch.setenv("GITHUB_SHA", "commit")

    def publish():
        for kind in ci_shards.KINDS:
            plan[kind + "_shards"] = ci_shards.plan_shards(plan, kind)
        monkeypatch.setenv("CI_SELECTION", json.dumps(plan))

    publish()
    out = tmp_path / "selected.txt"
    partitions = []
    for n in plan["unit_shards"]:
        assert ci_shards.main(["unit", "--shard", f"{n}/{len(plan['unit_shards'])}", "--out", str(out)]) == 0
        partitions.append(out.read_text().splitlines())
    assert partition_problems(partitions, set(chosen)) == []
    ran = []
    monkeypatch.setattr(ci_shards.subprocess, "call", lambda cmd, cwd: ran.append(cmd) or 1)
    for n in plan["e2e_shards"]:
        assert ci_shards.main(["e2e", "--planned", "--shard", f"{n}/{len(plan['e2e_shards'])}", *smoke]) == 1
    assert partition_problems([[n for n in cmd if n in smoke] for cmd in ran], set(smoke[:8])) == []
    ran.clear()
    plan["e2e"] = []
    publish()
    assert ci_shards.main(["e2e", "--planned", "--shard", "1/1", *smoke]) == 0
    assert not ran
    for wrong in ([smoke[0], smoke[0]], ["tests/e2e/test_gone.py"]):
        plan["e2e"] = wrong
        publish()
        with pytest.raises(ValueError):
            ci_shards.selected_files("e2e", (1, 1), smoke)
    plan["unit"] = chosen[1:]
    publish()
    with pytest.raises(ValueError, match="mandatory"):
        ci_shards.prepare_unit((1, 3), out)
    monkeypatch.setenv("GITHUB_SHA", "stale")
    with pytest.raises(ValueError, match="commit"):
        ci_shards.selected_files("e2e", (1, 1), smoke)


def test_every_specialist_tracks_its_inputs_and_rejects_unrelated_changes():
    inputs = prepush.workflow_tests()
    jobs = _jobs()
    paths = {
        "fresh-install": "setup.ps1", "upgrade-drill": "scripts/upgrade_drill.py",
        "document-worker-container": "deploy/document-worker/Dockerfile",
        "postgres": "kazma-core/kazma_core/stores/knowledge.py",
        "pgvector": "kazma-core/kazma_core/memory/vector_engine.py",
        "second-lock-pgvector": "kazma-core/kazma_core/db/row_security.py",
        "recovery-drills": "kazma-core/kazma_core/backup/restic_repo.py",
        "temporal-recovery-drill": "kazma-core/kazma_core/swarm/durable_temporal.py",
        "windows-selector-loop": "kazma-core/kazma_core/process_start.py",
        "runtime-compatibility": "kazma-core/kazma_core/runtime/ownership.py",
    }
    assert paths.keys() == prepush.SPECIALISTS.keys()
    assert not any(prepush.specialists(["docs/readme.md"], [], inputs).values())
    for job, path in paths.items():
        assert prepush.specialists([path], [], inputs)[job]
        steps = jobs[job]["steps"]
        named = set(re.findall(r"tests/test_\w+\.py", " ".join(str(s.get("run", "")) for s in steps)))
        for name in named:
            assert prepush.specialists([name], [name], inputs)[job], name
    for job, name in (("postgres", "tests/test_memory_pg_primary.py"),
                      ("pgvector", "tests/test_memory_benchmark_pg.py"),
                      ("second-lock-pgvector", "tests/test_pg_row_security.py")):
        assert prepush.specialists([name], [name], inputs)[job]
    assert inputs["playwright-smoke"] == set(browser_files_by_job(jobs)["playwright-smoke"])


def test_merge_group_runs_every_shard_and_specialist():
    plan = ci_shards.event_plan("merge_group", {"merge_group": {"base_sha": "base", "head_sha": "queued"}})
    assert plan == prepush.full_plan("merge_group")
    for kind in ("unit", "e2e"):
        assert len(ci_shards.plan_shards(plan, kind)) == _full_count(kind)


def test_control_triggers_cannot_filter_the_workflow_or_drop_nightly():
    ci = _workflow("ci.yml")
    triggers = ci[True]
    for broken in ({k: v for k, v in triggers.items() if k != "merge_group"},
                   {**triggers, "schedule": []}, {**triggers, "pull_request": {"paths": ["tests/**"]}},
                   {**triggers, "push": {"branches": ["other"]}}):
        assert queue_problems({**ci, True: broken}, _workflow("coverage.yml"), {"updates": []})


def test_actions_output_round_trip_and_commit_binding(monkeypatch, tmp_path):
    plan = prepush.full_plan("push")
    event = tmp_path / "event.json"
    event.write_text("{}", encoding="utf-8")
    output = tmp_path / "output"
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_SHA", "tested")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ci_shards.main(["plan"]) == 0
    line = output.read_text(encoding="utf-8")
    assert line.startswith("selection=")
    payload = line.removeprefix("selection=")
    value = json.loads(payload)
    assert value["jobs"] == plan["jobs"] and value["sha"] == "tested"
    assert "12 shards" in summary.read_text(encoding="utf-8")
    monkeypatch.setenv("CI_SELECTION", payload)
    assert ci_shards.selected_files("unit", (1, 12), []) is None
    with pytest.raises(ValueError, match="count"):
        ci_shards.selected_files("unit", (1, 3), [])
    monkeypatch.setenv("CI_SELECTION", "")
    with pytest.raises(ValueError):
        ci_shards.selected_files("unit", (1, 12), [])
