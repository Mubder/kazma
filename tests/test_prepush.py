"""scripts/prepush.py runs what CI would, and refuses to start when it may not.

The parts that decide what runs: the tests near a change, the gates that read
the source, the commands ci.yml gates on, the snapshot a container gets, and
the refusals. Each has the case it must not get wrong beside the case it must.
"""
from __future__ import annotations

import contextlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("prepush_under_test", REPO / "scripts" / "prepush.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


prepush = _load()


# ── the tests near a change ──────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "from kazma_core.memory.recall import recall",
    "import kazma_core.memory.recall as r",
    "from kazma_core.memory import forget, recall",
    "from kazma_core.memory import (\n    forget,\n    recall,\n)",
    'monkeypatch.setattr("kazma_core.memory.recall.x", 1)',
    'SRC = ROOT / "kazma-core" / "kazma_core" / "memory" / "recall.py"',
    'SRC = "kazma-core/kazma_core/memory/recall.py"',
])
def test_a_test_that_imports_names_or_reads_a_changed_module_is_near_it(text):
    assert prepush.near_tests(["kazma-core/kazma_core/memory/recall.py"], {"tests/test_a.py": text}) == ["tests/test_a.py"]


@pytest.mark.parametrize("text", [
    "from kazma_core.memory.recall_records import x",
    "from kazma_core.memory import forget\nrecall = 1",
    "from kazma_core.swarm.recall_x import y",
    "# what a user may recall",
    'SRC = "kazma_core/memory/query_recall.py"',
])
def test_control_a_test_that_does_not_is_not_near_it(text):
    assert prepush.near_tests(["kazma-core/kazma_core/memory/recall.py"], {"tests/test_a.py": text}) == []


@pytest.mark.parametrize("changed,text", [
    ("kazma-core/kazma_core/memory/__init__.py", "from kazma_core.memory import recall"),
    ("kazma-ui/kazma_ui/static/js/chat.js", 'JS = STATIC / "js" / "chat.js"'),
    (".github/workflows/ci.yml", 'CI = REPO / ".github" / "workflows" / "ci.yml"'),
    ("scripts/fast_test.py", "import fast_test"),
    ("scripts/ci_shards.py", 'ci_shards = _load("ci_shards")'),
    ("tests/_no_models.py", "from tests._no_models import keep_models_out"),
    ("tests/e2e/_unified_turn_harness.py", "from tests.e2e._unified_turn_harness import boot"),
    ("uv.lock", 'LOCK = REPO / "uv.lock"'),
    ("kazma-ui/kazma_ui/gone.py", "from kazma_ui.gone import x"),  # a deleted module's tests too
])
def test_a_package_a_script_a_helper_and_a_file_that_is_not_python(changed, text):
    assert prepush.near_tests([changed], {"tests/test_a.py": text}) == ["tests/test_a.py"]


def test_control_names_that_only_look_alike():
    texts = {"tests/test_a.py": 'x = "unified_chat.js"', "tests/test_b.py": "from kazma_core.memory.recall import x"}
    assert prepush.near_tests(["kazma-ui/kazma_ui/static/js/chat.js"], texts) == []
    assert prepush.near_tests(["kazma-core/kazma_core/memory/__init__.py"], texts) == []


def test_the_nearest_come_first_and_the_budget_says_what_it_left():
    texts = {"tests/test_own.py": "", "tests/test_few.py": "kazma_core.rare",
             **{f"tests/test_many_{i}.py": "kazma_core.common" for i in range(5)}}
    near = prepush.near_tests(["tests/test_own.py", "kazma-core/kazma_core/rare.py", "kazma-core/kazma_core/common.py"], texts)
    assert near[:2] == ["tests/test_own.py", "tests/test_few.py"] and len(near) == 7
    kept, left = prepush.cut_to_budget(near, dict.fromkeys(near, 10.0), 35)
    assert (len(kept), len(left)) == (3, 4) and kept + left == near
    assert prepush.cut_to_budget(near[:1], {near[0]: 999.0}, 35) == (near[:1], [])  # never nothing


@pytest.mark.parametrize("text", [
    'spec_from_file_location("g", REPO / "scripts" / "generate_x.py")',
    'GEN = "scripts/generate_x.py"',
    'runpy.run_path(str(ROOT / "scripts"  /  "generate_x.py"))',
])
def test_a_test_whose_named_script_reads_the_source_is_a_gate(text):
    scripts = {"scripts/generate_x.py": 'names = subprocess.run(["git", "ls-files"])', "scripts/quiet.py": "x = 1"}
    assert prepush.source_gates({"tests/test_a.py": text}, scripts) == ["tests/test_a.py"]


@pytest.mark.parametrize("text", [
    'spec_from_file_location("q", REPO / "scripts" / "quiet.py")',  # a script that reads no source
    '"generate_x.py"',  # a name alone, not a path to the script
    'GEN = "tools/generate_x.py"',
])
def test_control_a_test_whose_script_reads_nothing_is_not(text):
    scripts = {"scripts/generate_x.py": 'names = subprocess.run(["git", "ls-files"])', "scripts/quiet.py": "x = 1"}
    assert prepush.source_gates({"tests/test_a.py": text}, scripts) == []


def test_a_test_that_runs_git_grep_is_a_gate_and_a_command_in_prose_is_not():
    """tests/test_source_segment.py reads the checkout with git grep and was
    never in the plan: main went red on 2026-12-09. A test that only names
    the command as data (the shell_exec cases) reads nothing."""
    grep_run = 'named = subprocess.run(["git", "grep", "-l", "-w", "x", "--", "*.py"], cwd=ROOT)'
    assert prepush.source_gates({"tests/test_a.py": grep_run}, {}) == ["tests/test_a.py"]
    assert prepush.source_gates({"tests/test_a.py": '("git grep --no-index KEY", "--no-index")'}, {}) == []


def test_every_gate_that_lists_the_source_is_found_and_the_plan_holds_them():
    plan = prepush.plan_files("HEAD", 40, gates=True)
    assert {"tests/test_ci_shards.py", "tests/test_static_gates.py", "tests/test_debt_ratchet.py"} <= set(plan["gates"])
    # It hands the scan to scripts/generate_env_reference.py (main red, 2026-12-05).
    assert "tests/test_env_reference.py" in plan["gates"]
    # It reads the checkout with git grep (main red, 2026-12-09).
    assert "tests/test_source_segment.py" in plan["gates"]
    assert len(plan["gates"]) > 100
    assert set(plan["browser"]) == {p.relative_to(REPO).as_posix() for p in (REPO / "tests" / "e2e").glob("test_*.py")}
    assert not any("e2e" in n for n in plan["gates"] + plan["near"])


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args], cwd=repo, check=True,
                       capture_output=True)

    git("init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("secret.env\n")
    for name in ("kept.py", "edited.py", "removed.py"):
        (repo / name).write_text("x = 1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    (repo / "committed.py").write_text("y = 1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "two")
    (repo / "edited.py").write_text("x = 2\n")
    (repo / "removed.py").unlink()
    (repo / "new.py").write_text("z = 1\n")
    (repo / "secret.env").write_text("KEY=demo\n")
    return repo


def test_the_change_is_the_commits_the_working_tree_and_what_git_does_not_track(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(prepush, "REPO", repo)
    assert prepush.changed_files("HEAD~1") == ["committed.py", "edited.py", "new.py", "removed.py"]
    assert prepush.untracked_files() == ["new.py"]
    assert prepush.pr_plan(prepush.changed_files("HEAD~1"))["reason"] == "deleted or renamed Python file"
    (repo / "removed.py").write_text("x = 1\n")
    (repo / "kept.py").rename(repo / "renamed.py")
    assert prepush.pr_plan(prepush.changed_files("HEAD"))["reason"] == "deleted or renamed Python file"


def test_the_container_gets_the_tree_as_it_is_with_its_history_and_nothing_ignored(tmp_path, monkeypatch):
    # A bundle fetch writes .git/objects/pack/pack-<40 hex>.pack. Exercise
    # the long checkout used by Windows workers, including its index-pack
    # child, without changing the user's or the checkout's git config.
    if sys.platform == "win32":
        count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
        monkeypatch.setenv("GIT_CONFIG_COUNT", str(count + 1))
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{count}", "core.longpaths")
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{count}", "true")
        if len(str(tmp_path)) < 194:
            tmp_path = tmp_path / ("x" * (194 - len(str(tmp_path))))
            tmp_path.mkdir()
    repo = _repo(tmp_path)
    monkeypatch.setattr(prepush, "REPO", repo)
    before = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, check=True).stdout
    bundle, ref = prepush.snapshot_bundle(tmp_path)
    clone = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    for args in (["fetch", "-q", str(bundle), ref], ["reset", "-q", "--hard", "FETCH_HEAD"]):
        subprocess.run(["git", *args], cwd=clone, check=True, capture_output=True)
    files = {p.name for p in clone.iterdir() if p.is_file()}
    assert files == {".gitignore", "kept.py", "edited.py", "committed.py", "new.py"}
    assert (clone / "edited.py").read_text().strip() == "x = 2"
    log = subprocess.run(["git", "log", "--format=%s"], cwd=clone, capture_output=True, text=True, check=True).stdout
    assert log.split() == ["prepush", "two", "one"]
    after = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, check=True).stdout
    refs = subprocess.run(["git", "for-each-ref"], cwd=repo, capture_output=True, text=True, check=True).stdout
    assert after == before and "prepush" not in refs


# ── what CI gates on ─────────────────────────────────────────────────────

def test_ruff_and_bandit_run_as_ci_gates_them():
    ruff = prepush.ci_commands("lint", "ruff")
    assert len(ruff) == 1 and "--select" in ruff[0] and "--exit-zero" not in ruff[0]
    bandit = prepush.ci_commands("security", "bandit")
    assert len(bandit) == 1 and {"-lll", "-ii"} <= set(bandit[0])
    assert all({"tests", "scripts"} <= set(c) and "json" not in c for c in bandit)
    # Control: a command that cannot fail is not a gate, and a job without one is said.
    text = "jobs:\n  lint:\n    steps:\n      - run: ruff check a --exit-zero\n      - run: ruff check b || true\n"
    assert prepush.ci_commands("lint", "ruff", text) == []
    part = prepush.Part("ruff")
    prepush.run_commands(part, [])
    assert not part.ok and part.failures


def test_the_container_has_the_tests_jobs_set():
    """The same extras and groups as ci.yml's Tests shards, and no psycopg."""
    import yaml

    steps = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]["tests"]["steps"]
    install = next(s["with"] for s in steps if s.get("uses") == "./.github/actions/install-locked")
    source = (REPO / "scripts" / "prepush.py").read_text(encoding="utf-8")
    for extra in str(install["extras"]).split():
        assert f'"--extra", "{extra}"' in source
    for group in str(install["groups"]).split():
        assert f'"--group", "{group}"' in source
    assert "postgres" not in str(install["extras"]).split()
    dockerfile = (REPO / "deploy" / "prepush" / "Dockerfile").read_text(encoding="utf-8")
    apt = next(s["run"] for s in steps if "apt-get install" in str(s.get("run")))
    for package in ("fonts-noto-core", "tesseract-ocr-ara", "tesseract-ocr-eng", "ripgrep", "libreoffice-writer"):
        assert package in apt and package in dockerfile, package
    assert "FROM python:3.11" in dockerfile and "USER runner" in dockerfile


def test_one_image_per_lock_and_dockerfile():
    a = prepush.image_tag("FROM x", "one==1")
    assert a == prepush.image_tag("FROM x", "one==1") and a.startswith("kazma-prepush:")
    assert len({a, prepush.image_tag("FROM x", "one==2"), prepush.image_tag("FROM y", "one==1")}) == 3


def test_linux_probes_only_desktop_even_when_the_live_engine_answers(monkeypatch):
    asked: list[str] = []
    with pytest.raises(ValueError, match="Docker Desktop"):
        prepush.docker_route("kazma-engine")

    def docker(answers):
        def run(cmd, **kw):
            asked.append(cmd[2])
            ok = cmd[2] in answers
            return subprocess.CompletedProcess(cmd, 0 if ok else 1, "linux\n" if ok else "", "")
        return run

    monkeypatch.setattr(prepush, "docker_exe", lambda: "docker")
    monkeypatch.setattr(prepush._docker_cli_module(), "docker_command", lambda *args, **kwargs: None)
    monkeypatch.setattr(prepush.subprocess, "run", docker({"desktop-linux", "kazma-engine"}))
    assert prepush.docker_context() == "desktop-linux" and asked == ["desktop-linux"]
    monkeypatch.setattr(prepush, "ensure_image", lambda *_: pytest.fail("attempted a build without Desktop"))
    for answers in ({"kazma-engine"}, set()):
        asked.clear()
        monkeypatch.setattr(prepush.subprocess, "run", docker(answers))
        part = prepush.Part("linux")
        prepush.run_linux(part, ["tests/test_a.py"], 2)
        assert asked == ["desktop-linux"]
        assert not part.ok and "start Docker Desktop, or --skip linux" in part.failures


# ── the refusals ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("cmdline,whole", [
    (["python.exe", "scripts/fast_test.py"], True),
    (["C:/x/.venv/Scripts/python.exe", r"G:\repo\scripts\fast_test.py", "--chunks", "8"], True),
    (["python", "scripts/fast_test.py", "--shard", "1/6"], True),
    (["python", "scripts/prepush.py"], False),
    (["python", "scripts/fast_test.py", "--files-from", "near.txt"], False),
    (["python", "scripts/prepush.py", "--list"], False),
    (["python", "-m", "pytest", "tests/test_fast_test_runner.py"], False),
    (["notepad.exe", "scripts/fast_test.py"], False),
    (["bash", "-c", "python scripts/fast_test.py"], False),  # the shell; its python is found itself
    ([], False),
])
def test_what_counts_as_a_run_nothing_may_start_over(cmdline, whole):
    assert bool(prepush.is_whole_run(cmdline)) is whole


def test_a_running_suite_is_found_and_this_runs_own_is_not(tmp_path):
    stand_in = tmp_path / "fast_test.py"
    stand_in.write_text("import time\nprint('up', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    mine = subprocess.Popen([sys.executable, str(stand_in)], stdout=subprocess.PIPE)
    try:
        mine.stdout.readline()
        assert not any(str(mine.pid) in line for line in prepush.other_runs(required=True))  # this process's own child
        probe = subprocess.run([sys.executable, "-c", (
            "import importlib.util,sys;"
            f"s=importlib.util.spec_from_file_location('p',{str(REPO / 'scripts' / 'prepush.py')!r});"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);print(m.other_runs(required=True))")],
            capture_output=True, text=True, timeout=120, cwd=REPO)
        assert str(mine.pid) in probe.stdout, probe.stdout + probe.stderr
    finally:
        mine.kill()
        mine.wait(30)


def test_the_lock_is_held_once(tmp_path, monkeypatch):
    monkeypatch.setattr(prepush, "lock_path", lambda: tmp_path / "test.lock")
    with prepush.only_one(required=True) as first:
        assert first is True
        out = subprocess.run([sys.executable, "-c", (
            "import importlib.util,pathlib;"
            f"s=importlib.util.spec_from_file_location('p',{str(REPO / 'scripts' / 'prepush.py')!r});"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
            f"m.lock_path=lambda: pathlib.Path({str(tmp_path / 'test.lock')!r})\n"
            "with m.only_one(required=True) as got: print(got)")], capture_output=True, text=True, timeout=120, cwd=REPO)
        assert out.stdout.strip() == "False", out.stderr
    with prepush.only_one(required=True) as again:
        assert again is True


def test_another_checkouts_code_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(str(REPO / name) for name in prepush.PACKAGES))
    assert prepush.imports_this_checkout(Path(sys.executable)) == ""
    for name in ("kazma_core", "kazma_ui"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert "not this checkout" in prepush.imports_this_checkout(Path(sys.executable))


def test_less_free_memory_is_fewer_at_a_time():
    every = list(prepush.PARTS)
    full = prepush.sized(every, False, 64)
    assert full == {"tests": prepush.TEST_PROCESSES, "browser": prepush.BROWSER_PROCESSES, "linux": prepush.LINUX_PROCESSES}
    half = prepush.sized(every, False, 14)
    assert all(2 <= half[p] < full[p] for p in full)
    assert prepush.sized(every, False, 1) == {"tests": 2, "browser": 2, "linux": 2}
    assert prepush.sized(["tests"], False, 14)["tests"] == prepush.TEST_PROCESSES  # the others' share is its own
    assert prepush.sized(["linux"], True, 64)["linux"] == prepush.LINUX_WHOLE_PROCESSES


def test_linux_runs_the_exact_pr_units_even_beyond_the_handoff_budget(monkeypatch, tmp_path):
    import ci_shards
    import fast_test

    changed = ["docs/example.md"]
    near = ["tests/test_upgrade_drill.py", "tests/test_fresh_install_ready.py"]
    gates = ["tests/test_setup_downloads_verified.py"]
    scan = {"near": near, "gates": gates, "browser": ci_shards.e2e_files(), "browser near": [], "unmatched": []}
    monkeypatch.setattr(prepush, "_scan", lambda *args, **kwargs: scan)
    monkeypatch.setattr(prepush, "changed_files", lambda base: changed)
    monkeypatch.setattr(prepush, "untracked_files", list)
    monkeypatch.setattr(prepush, "lower_priority", lambda: None)
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(prepush.wt_pytest, "temp_root", lambda: tmp_path)
    monkeypatch.setattr(fast_test, "read_schedule", lambda: None)
    monkeypatch.setattr(ci_shards, "load_table", lambda kind: dict.fromkeys(near, 90))
    seen = {}

    def linux(part, files, processes, whole, nearby, quiet):
        seen["linux"] = (files, whole)
        assert nearby == near
        part.ok = True

    def host(part, files, *_):
        seen["tests"] = files
        part.ok = True

    monkeypatch.setattr(prepush, "run_tests", host)
    monkeypatch.setattr(prepush, "run_linux", linux)

    def check(*flags):
        seen.clear()
        args = prepush.parser().parse_args(list(flags))
        assert prepush.run_parts(args, prepush.selected_parts(args)) == 0

    expected = prepush.pr_plan(changed)["unit"]
    assert set(near + gates) < set(expected)  # even all nearby files and gates miss mandatory tests
    check("--only", "linux")
    assert seen["linux"] == (expected, False)
    check("--only", "tests,linux", "--gates-here")
    assert seen["tests"] == sorted(near[:1] + gates)
    assert seen["linux"] == (expected, False)
    check("--only", "linux", "--whole")
    assert seen["linux"][1] is True
    changed[:] = ["scripts/prepush.py"]
    assert prepush.pr_plan(changed)["unit"] is None
    check("--only", "linux")
    assert seen["linux"][1] is True


@pytest.mark.parametrize(("changed", "near", "every", "expected"), [
    (("kazma-core/kazma_core/x_api/client.py",), False, False, ["tests/e2e/test_d.py"]),
    (("kazma-ui/kazma_ui/static/js/chat.js",), False, False, ["tests/e2e/test_d.py"]),
    (("tests/e2e/conftest.py",), False, False, ["tests/e2e/test_d.py"]),
    (("kazma-core/kazma_core/x_api/client.py",), False, True, ["tests/e2e/test_c.py", "tests/e2e/test_d.py"]),
    (("kazma-ui/kazma_ui/static/js/chat.js",), True, False, ["tests/e2e/test_d.py"]),
])
def test_every_browser_only_on_explicit_request(
        monkeypatch, tmp_path, capsys, changed, near, every, expected):
    seen: dict[str, list[str]] = {}

    def run(part, files, *_):
        seen["browser"] = files
        part.ok = True

    assert _run_main(monkeypatch, tmp_path, changed=changed, near=near, all_browsers=every, browser=run) == 0
    assert seen["browser"] == expected
    said = "--all-browsers for every file" in capsys.readouterr().out
    assert said == (len(expected) == 1)


@pytest.mark.parametrize("text", [
    "from kazma_core.agent.tool_registry import TOOL_TIERS",
    "from kazma_core.spaces import features",
    "import kazma_core.spaces.tools as tools",
    "from kazma_core import store_registry",
    "from kazma_ui.route_scopes import ROUTE_SCOPES",
    "from kazma_core.config_defaults import RETIRED",
    "from tests import _x_space_cases",
    "import _chat_space_cases",
    'PAGES = REPO / "docs" / "website-pages.json"',
])
def test_a_test_that_reads_a_register_is_a_gate(text):
    assert prepush.register_gates({"tests/test_a.py": text}) == ["tests/test_a.py"]


@pytest.mark.parametrize("text", [
    "MY_TOOL_TIERS_COPY = {}",  # a name that only contains one
    "from kazma_core.spaces.featureset import x",
    "space_cases_count = 3",
    "from kazma_core.x_api import client",
])
def test_control_a_test_that_reads_no_register_is_not(text):
    assert prepush.register_gates({"tests/test_a.py": text}) == []


def test_the_register_gates_that_turned_main_red_are_in_the_plan():
    """Each turned main's CI red in the week of 2026-12-07 after a branch passed prepush."""
    gates = set(prepush.plan_files("HEAD", 40, gates=True)["gates"])
    assert {"tests/test_space_matrix.py", "tests/test_feature_grants.py", "tests/test_shipped_config_defaults.py",
            "tests/test_chat_state_spaces.py", "tests/test_x_account_spaces.py", "tests/test_store_registry.py",
            "tests/test_static_gates.py"} <= gates


@pytest.mark.parametrize("source", [
    'ROOT.rglob("*.py")', 'REPO.rglob("test_*.py")', '(PACKAGE_ROOT / "src").rglob("*.py")',
])
def test_source_gate_requires_a_repo_receiver(source):
    assert prepush.source_gates({"test.py": source}, {}) == ["test.py"]
    for other in ('tmp_path.rglob("test_*.py")', 'NOT_ROOT.rglob("x")', 'ROOT / "x"; tmp.rglob("x")'):
        assert not prepush.source_gates({"test.py": other}, {})


def test_plan_reuses_only_the_same_inputs_and_defers_heavy_scans(monkeypatch, tmp_path):
    repo = _repo(tmp_path)
    monkeypatch.setattr(prepush, "REPO", repo)
    monkeypatch.setattr(prepush.wt_pytest, "temp_root", lambda: tmp_path)
    calls = []
    for name in ("source_gates", "register_gates"):
        monkeypatch.setattr(prepush, name, lambda *args, name=name: calls.append(name) or [])
    test = repo / "tests/test_x.py"
    test.parent.mkdir()
    test.write_text("import kept\n")
    scans = []
    scan = prepush._scan
    monkeypatch.setattr(prepush, "_scan", lambda *args: scans.append(1) or scan(*args))
    assert "tests/test_x.py" in prepush.plan_files("HEAD", 1)["near"]
    prepush.plan_files("HEAD", 2)
    assert len(scans) == 1 and not calls
    test.write_text("import edited\n")
    prepush.plan_files("HEAD", 1)
    subprocess.run(["git", "add", "tests"], cwd=repo, check=True)
    prepush.plan_files("HEAD", 1)
    test.write_text("import new\n")
    prepush.plan_files("HEAD", 1)
    assert len(scans) == 4 and not calls
    prepush.plan_files("HEAD", 1, gates=True)
    assert calls == ["source_gates", "register_gates"]


def test_fast_defaults_never_touch_the_heavy_lock_or_process_table(monkeypatch):
    seen = []
    monkeypatch.setattr(prepush, "find_python", lambda: Path(sys.executable))
    monkeypatch.setattr(prepush, "prepare_environment", lambda python: None)
    monkeypatch.setattr(prepush, "imports_this_checkout", lambda python: "")
    monkeypatch.setattr(prepush, "run_parts", lambda args, parts: seen.append((parts, args.near_minutes)) or 0)
    monkeypatch.setattr(prepush, "lock_path", lambda: pytest.fail("fast run touched the lock"))
    monkeypatch.setattr(prepush, "other_runs", lambda **kw: pytest.fail("fast run inspected processes"))
    assert prepush.main(["--commit"]) == prepush.main([]) == 0
    assert prepush.main(["--near-minutes", "5"]) == 0
    assert seen == [(["tests", "ruff"], 1.5)] * 2 + [(["tests", "ruff"], 5)]
    locks = []
    monkeypatch.setattr(prepush, "only_one", lambda required: contextlib.nullcontext(locks.append(required) or True))
    monkeypatch.setattr(prepush, "other_runs", lambda required: ["occupied"] if required else [])
    for args in (["--whole"], ["--only", "linux"], ["--all-browsers"], ["--near-minutes=5.01"]):
        assert prepush.main(args) == 2
        assert prepush.is_whole_run(["python", "prepush.py", *args])
    assert locks == [True] * 4


def test_each_worker_owns_the_temp_paths_and_imports_this_tree(tmp_path, monkeypatch):
    wt = prepush.wt_pytest
    # Model the checkout and its scratch directory as siblings even when
    # pytest itself was launched with a checkout-local TMP.
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(wt, "REPO_ROOT", checkout)
    monkeypatch.setattr(wt, "temp_root", lambda: tmp_path)
    with wt.isolated_env() as env:
        folder = Path(env["TEMP"])
        assert folder.is_dir() and not folder.is_relative_to(checkout)
        with wt.isolated_env() as other:
            assert Path(other["TEMP"]) != folder
        args = ["tests/test_a.py::test_x", "-k", "one or two"]
        response = wt.argument_file(env, args)
        assert response.startswith("@") and Path(response[1:]).read_text(encoding="utf-8").splitlines() == args
        for bad in ("@another", "test.py\n-p", "test.py\r--collect-only"):
            with pytest.raises(ValueError):
                wt.argument_file(env, [bad])
        assert all(env[k] == str(folder) for k in ("TMP", "TMPDIR", "PYTEST_DEBUG_TEMPROOT"))
        assert env["PYTHONPATH"].split(os.pathsep) == [str(checkout), *(str(checkout / p) for p in prepush.PACKAGES)]
    assert not folder.exists()


# ── a part that fails is said ────────────────────────────────────────────

def test_parts_are_chosen_by_name():
    assert prepush.choose_parts(None, None) == ["tests", "ruff"]
    assert prepush.choose_parts("linux,tests", None) == ["tests", "linux"]
    assert "browser" not in prepush.choose_parts(None, "browser")
    with pytest.raises(SystemExit):
        prepush.choose_parts("browsers", None)


def test_the_failing_tests_and_their_tracebacks_are_what_is_said():
    output = ("[fast-test] chunk 00: OK 3p/1f\n" * 50 + "\n[fast-test] TOTALS in 9s: 1 failed, 3 passed\n\n"
              "[fast-test] 1 failing tests:\n  FAILED tests/test_a.py::test_x\n\n[fast-test] failure tracebacks\nassert 1 == 2\n")
    said = prepush.suite_failures(output)
    assert said.startswith("[fast-test] 1 failing tests:") and "assert 1 == 2" in said and "chunk 00" not in said
    assert prepush.suite_totals(output) == "1 failed, 3 passed"
    assert "suite ran no tests" in prepush.suite_failures("x\n[fast-test] suite ran no tests (passed=0)\n")


def _run_main(monkeypatch, tmp_path, *, cores: int | None = None, schedule: dict | None = None,
              held: list[int] | None = None, changed: tuple[str, ...] = ("kazma-ui/kazma_ui/a.py",),
              near: bool = False, all_browsers: bool = False, **parts) -> int:
    """run_parts with the plan and the parts stubbed. The machine's setting
    is *schedule* (never the real ``.kazma``), and a hold is noted in *held*,
    never made: the test process keeps its cores. The change is *changed*:
    by default one under the web UI."""
    import fast_test

    monkeypatch.setattr(fast_test, "read_schedule", lambda: schedule)
    monkeypatch.setattr(fast_test, "limit_to_cores", lambda n: (held if held is not None else []).append(n) or True)
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(prepush, "lower_priority", lambda: None)
    monkeypatch.setattr(prepush, "plan_files", lambda base, minutes, *, gates: {
        "changed": list(changed), "near": ["tests/test_a.py"], "left": [], "gates": ["tests/test_b.py"],
        "browser": ["tests/e2e/test_c.py", "tests/e2e/test_d.py"], "browser near": ["tests/e2e/test_d.py"]})
    # These invented paths model a small run. The real planner treats a missing module as a deletion.
    monkeypatch.setattr(prepush, "pr_plan", lambda changed, *, scan: {"unit": ["tests/test_a.py", "tests/test_b.py"]})
    monkeypatch.setattr(prepush, "untracked_files", list)
    for name, run in parts.items():
        monkeypatch.setattr(prepush, f"run_{name}", run)
    import argparse

    args = argparse.Namespace(base="x", near=near, all_browsers=all_browsers, commit=False, near_minutes=1.0,
                              whole=False, gates_here=False, list=False, processes=None, browsers=None, cores=cores)
    return prepush.run_parts(args, [p for p in prepush.PARTS if p in parts])


def test_one_failed_part_fails_the_run_and_only_it_is_told(monkeypatch, tmp_path, capsys):
    def passes(part, *_):
        part.ok, part.note = True, "3 passed"

    def fails(part, *_):
        part.failures = "FAILED tests/test_a.py::test_x"

    def breaks(part, *_):
        raise RuntimeError("the runner broke")

    assert _run_main(monkeypatch, tmp_path, tests=passes, linux=passes, browser=passes) == 0
    assert "all ok" in capsys.readouterr().out
    assert _run_main(monkeypatch, tmp_path, tests=passes, linux=fails, browser=passes) == 1
    out = capsys.readouterr().out
    assert "linux FAILED" in out and "test_a.py::test_x" in out and "===== tests" not in out
    assert _run_main(monkeypatch, tmp_path, tests=passes, linux=passes, browser=breaks) == 1
    assert "the runner broke" in capsys.readouterr().out


def test_a_browser_file_that_fails_alone_fails_and_one_that_does_not_is_named(monkeypatch, tmp_path):
    """Real pytest processes, in a checkout of their own."""
    import fast_test

    suite = tmp_path / "tests" / "e2e"
    suite.mkdir(parents=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (suite / "test_passes.py").write_text("def test_p():\n    pass\n", encoding="utf-8")
    (suite / "test_once.py").write_text(
        "import pathlib\ndef test_o():\n    m = pathlib.Path(__file__).with_name('seen')\n"
        "    first = not m.exists()\n    m.touch()\n    assert not first\n", encoding="utf-8")
    (suite / "test_fails.py").write_text("def test_f():\n    assert 'planted' == 'x'\n", encoding="utf-8")
    monkeypatch.setattr(fast_test, "REPO", tmp_path)
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path)
    part = prepush.Part("browser")
    part.log = tmp_path / "browser.log"
    prepush.run_browser(part, ["tests/e2e/test_passes.py", "tests/e2e/test_once.py"], 2)
    assert part.ok and "passed alone: tests/e2e/test_once.py" in part.note
    part = prepush.Part("browser")
    part.log = tmp_path / "browser.log"
    prepush.run_browser(part, ["tests/e2e/test_passes.py", "tests/e2e/test_fails.py"], 2)
    assert not part.ok and "planted" in part.failures and "test_passes" not in part.failures


def test_a_long_browser_file_runs_as_several_processes_every_test_once(monkeypatch, tmp_path):
    import fast_test

    suite = tmp_path / "tests" / "e2e"
    suite.mkdir(parents=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (suite / "test_long.py").write_text("".join(f"def test_{i}():\n    assert {i} != 5\n" for i in range(10)), encoding="utf-8")
    monkeypatch.setattr(fast_test, "REPO", tmp_path)
    monkeypatch.setattr(prepush, "REPO", tmp_path)
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path)
    long = "tests/e2e/test_long.py"
    assert prepush.browser_units(long, 10.0, sys.executable) == [[long]]
    units = prepush.browser_units(long, 900.0, sys.executable)
    assert len(units) == prepush.SPLIT_BROWSER_WAYS
    assert sorted(test for unit in units for test in unit) == [f"{long}::test_{i}" for i in range(10)]
    ci_shards = sys.modules["ci_shards"]
    monkeypatch.setattr(ci_shards, "load_table", lambda kind: {long: 900.0})
    part = prepush.Part("browser")
    part.log = tmp_path / "browser.log"
    prepush.run_browser(part, [long], 4)
    assert not part.ok and "test_5" in part.failures and "1 files, 9 passed" in part.note
    # Control: a file that cannot be collected runs whole, and fails there.
    (suite / "test_long.py").write_text("import nothing_like_it\n", encoding="utf-8")
    assert prepush.browser_units(long, 900.0, sys.executable) == [[long]]


# ── a race is named, and near the change it fails ────────────────────────

_RED = "x\n[fast-test] TOTALS in 9s: 2 failed, 3 passed\n\n[fast-test] 2 failing tests:\n  FAILED tests/test_a.py::test_x[one two]\n  FAILED tests/test_b.py::test_y\n"


def _judged(near, alone_code, alone_output):
    part = prepush.Part("linux")
    asked: list[list[str]] = []

    def alone(ids):
        asked.append(ids)
        return alone_code, alone_output

    prepush.judge(part, 1, _RED, near, alone)
    assert asked == [["tests/test_a.py::test_x", "tests/test_b.py::test_y"]]
    return part


def test_a_test_that_fails_alone_too_failed():
    part = _judged([], 1, "FAILED tests/test_b.py::test_y - assert\n1 failed, 1 passed in 1s\n")
    assert not part.ok and "failing tests" in part.failures and "passed alone: tests/test_a.py::test_x" in part.note


def test_a_race_far_from_the_change_is_named_and_near_it_fails():
    far = _judged(["tests/test_other.py"], 0, "2 passed in 1s\n")
    assert far.ok and "passed alone: tests/test_a.py::test_x, tests/test_b.py::test_y" in far.note
    near = _judged(["tests/test_a.py"], 0, "2 passed in 1s\n")
    assert not near.ok and "a race" in near.failures


def test_control_a_rerun_that_says_nothing_changes_nothing():
    for bad in ("--override-ini=x::test_x", "@args::test_y"):
        part = prepush.Part("tests")
        prepush.judge(part, 1, _RED + f"  FAILED {bad}\n", [], lambda ids: pytest.fail("unsafe retry"))
        assert not part.ok
    for code, output in ((2, ""), (124, ""), (1, "no summary"), (4, "ERROR: not found")):
        part = _judged([], code, output)
        assert not part.ok and "passed alone" not in part.note
    part = prepush.Part("linux")
    prepush.judge(part, 1, _RED + "[fast-test] POISON files\n  POISON tests/test_c.py\n", [], lambda ids: (0, ""))
    assert not part.ok  # a file that crashed has no test to run again
    part = prepush.Part("linux")
    prepush.judge(part, 0, "[fast-test] TOTALS in 1s: 3 passed\n", [], None)
    assert part.ok and part.failures == ""


# ── a program Windows refuses (2026-11-26) ───────────────────────────────


def _cli_module_with(monkeypatch, tmp_path, refused: set[str]) -> list[Path]:
    """prepush's docker_cli (``kazma_core/docker_cli.py`` loaded by path),
    with two CLIs on disk and a stand-in start that Windows refuses for *refused*."""
    module = prepush._docker_cli_module()
    clis = []
    for name in ("first", "second"):
        exe = tmp_path / name / "docker.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"")
        clis.append(exe)
    started: list[str] = []

    def start(candidate):
        started.append(Path(candidate).parent.name)
        if Path(candidate).parent.name in refused:
            exc = OSError(22, "An Application Control policy has blocked this file")
            exc.winerror = 4551
            raise exc

    monkeypatch.delenv("KAZMA_DOCKER_BIN", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(module, "_candidates", lambda: clis)
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    monkeypatch.setattr(module, "_on_windows", lambda: True)
    monkeypatch.setattr(module, "_checks_files", lambda: False)
    monkeypatch.setattr(module, "_start", start)
    monkeypatch.setattr(module, "_started", {})
    monkeypatch.setattr(module, "_reported", set())
    monkeypatch.setattr(prepush, "_DOCKER", [])
    clis.append(started)  # the starts, for the assertions
    return clis


def test_a_docker_cli_the_system_refuses_is_passed_over(monkeypatch, tmp_path):
    """prepush takes Kazma's own lookup (the audit's F6/F7, 2026-11-26): its
    copy passed over any OSError and never read ``winerror``."""
    first, second, started = _cli_module_with(monkeypatch, tmp_path, {"first"})
    assert prepush.docker_exe() == str(second)
    assert prepush.docker_exe() == str(second) and started == ["first", "second"]


def test_control_the_first_docker_that_starts_is_kept(monkeypatch, tmp_path):
    first, _second, _started = _cli_module_with(monkeypatch, tmp_path, set())
    assert prepush.docker_exe() == str(first)


def test_bandit_runs_as_a_module_and_other_tools_as_named():
    assert prepush.locked_tool("scan", ["bandit", "-r", "x"])[-6:] == ["python", "-P", "-m", "bandit", "-r",
                                                                  "x"]
    assert prepush.locked_tool("lint", ["ruff", "check"])[-2:] == ["ruff", "check"]


def test_the_locked_export_never_carries_colour(monkeypatch):
    """A shell that forces colour put an ANSI code into the exported
    requirements, and the Linux image refused it (2026-11-27)."""
    seen = {}

    def run(argv, **kwargs):
        seen["argv"] = list(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"pytest==8.3.5 \\n    --hash=sha256:00\n", stderr=b"")

    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setattr(prepush.subprocess, "run", run)
    out = prepush.locked_requirements()
    argv = seen["argv"]
    assert argv[:2] == ["uv", "export"]
    # The call before named no colour setting: index() raised there (the control).
    assert argv[argv.index("--color") + 1] == "never"
    assert "\x1b[" not in out

def test_the_linux_container_gets_ci_s_open_file_limit():
    """29 Nov: Kazma's engine gives a container a soft limit of 1,024 open files and whole Linux chunks died
    with "Too many open files"; GitHub's runners give 65,536. The container is started with CI's limit."""
    import inspect

    soft, hard = (int(n) for n in prepush.LINUX_NOFILE.removeprefix("nofile=").split(":"))
    assert soft >= 65536 and hard >= soft
    source = inspect.getsource(prepush)
    run_call = source[source.index('docker(["run", "-d"'):]
    run_call = run_call[:run_call.index('"sleep"')]
    assert '"--ulimit", LINUX_NOFILE' in run_call


def test_control_a_run_without_the_limit_is_seen():
    run_call = 'docker(["run", "-d", "--rm", "--pids-limit", "4096", tag, "sleep"'
    assert '"--ulimit", LINUX_NOFILE' not in run_call


# ── quiet: the machine's one setting (2026-12-02) ────────────────────────
# The owner: "any pre-push and tests should be performed with less pc
# resources". prepush ran 8 + 8 + 8 processes and an 18-CPU container
# whatever .kazma/fast_test.json said; fast_test.py alone obeyed it.

_ALL_DAY = {"time_zone": "Asia/Kuwait", "quiet": {"from": "00:00", "to": "00:00", "cores": 8}}


@pytest.fixture
def owners_setting(monkeypatch):
    """The owner's setting, 8 cores all day, read through fast_test's own
    reader (never the real ``.kazma``) and named as the main checkout names it."""
    import fast_test

    monkeypatch.setattr(fast_test, "read_schedule", lambda: dict(_ALL_DAY))
    monkeypatch.setattr(fast_test, "LOCAL_SCHEDULE", fast_test.REPO / ".kazma" / "fast_test.json")


def test_the_machines_setting_splits_its_cores_between_here_and_the_container(owners_setting):
    quiet = prepush.quiet_cores(None, 32, True)
    assert quiet.held and (quiet.cap, quiet.host, quiet.container) == (8, 4, 4)
    assert quiet.line() == ("[prepush] quiet: 8 of 32 cores (host 4, container 4) -- .kazma/fast_test.json; "
                            "--cores 0 for every core")
    assert [(q.host, q.container) for q in (prepush.quiet_cores(c, 32, True) for c in (2, 3, 5, 16))] == [
        (2, 1), (2, 1), (2, 3), (8, 8)]
    alone = prepush.quiet_cores(None, 32, False)  # no Linux part: every core of the cap here
    assert (alone.host, alone.container) == (8, 0) and "(host 8)" in alone.line()


def test_cores_0_is_every_core_whatever_the_setting_says(owners_setting):
    every = prepush.quiet_cores(0, 32, True)
    assert every == prepush.Quiet.unheld(32) and every.container == prepush.LINUX_CPUS
    given = prepush.quiet_cores(6, 32, True)
    assert (given.cap, given.host, given.container, given.source) == (6, 3, 3, "--cores 6")


def test_control_no_setting_or_outside_its_hours_changes_nothing(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import fast_test

    monkeypatch.setattr(fast_test, "read_schedule", lambda: None)
    assert prepush.quiet_cores(None, 32, True) == prepush.Quiet.unheld(32)
    night = {"time_zone": "Asia/Kuwait", "quiet": {"from": "01:00", "to": "06:00", "cores": 8}}
    monkeypatch.setattr(fast_test, "read_schedule", lambda: night)
    noon = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Asia/Kuwait"))
    assert prepush.quiet_cores(None, 32, True, now=noon) == prepush.Quiet.unheld(32)
    assert prepush.quiet_cores(None, 32, True, now=noon.replace(hour=3)).held
    every = list(prepush.PARTS)
    assert prepush.sized(every, False, 64, prepush.Quiet.unheld(32)) == prepush.sized(every, False, 64)


def test_under_a_cap_each_part_runs_no_more_processes_than_its_cores(owners_setting):
    every = list(prepush.PARTS)
    quiet = prepush.quiet_cores(None, 32, True)
    assert prepush.sized(every, False, 64, quiet) == {"tests": 4, "browser": 4, "linux": 4}
    assert prepush.sized(every, True, 64, quiet)["linux"] == 4
    assert prepush.sized(every, False, 64, prepush.quiet_cores(3, 32, True)) == {"tests": 2, "browser": 2, "linux": 1}
    # The memory rule still applies on top.
    assert prepush.sized(every, False, 6, quiet) == {"tests": 2, "browser": 2, "linux": 2}
    # Control: with nothing holding the run, the counts measured on the whole machine.
    assert prepush.sized(every, False, 64) == {"tests": 8, "browser": 8, "linux": 8}


def test_a_hold_the_system_refuses_is_said_and_uses_every_core(owners_setting, monkeypatch, capsys):
    import fast_test

    asked: list[int] = []
    monkeypatch.setattr(fast_test, "limit_to_cores", lambda n: asked.append(n) or False)
    assert prepush.hold(prepush.quiet_cores(None, 32, True)) == prepush.Quiet.unheld(32)
    assert asked == [4] and "could not hold the run to 4 cores" in capsys.readouterr().out
    assert prepush.hold(prepush.Quiet.unheld(32)) == prepush.Quiet.unheld(32) and asked == [4]  # nothing to hold


def _logged(seen: list[tuple[list[str], float]]):
    def run(cmd, log, *, stdin=None, timeout=3600):
        seen.append((list(cmd), timeout))
        return 0, "[fast-test] TOTALS in 1s: 3 passed\n"
    return run


def _linux_run(monkeypatch, tmp_path, quiet) -> tuple[list[str], list[str], float]:
    """run_linux's ``docker run``, its suite command and the suite's budget;
    Docker, the snapshot and every process stubbed."""
    seen: list[tuple[list[str], float]] = []
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path)
    monkeypatch.setattr(prepush, "docker_context", lambda: "desktop-linux")
    monkeypatch.setattr(prepush, "ensure_image", lambda context, log: "kazma-prepush:test")
    monkeypatch.setattr(prepush, "docker_route", lambda context: (lambda args: ["docker", *args]))
    monkeypatch.setattr(prepush, "snapshot_bundle", lambda folder: (folder / "repo.bundle", "refs/prepush/1"))
    monkeypatch.setattr(prepush, "send_file", lambda *args: "")
    monkeypatch.setattr(prepush, "run_logged", _logged(seen))
    monkeypatch.setattr(prepush.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b"", b""))
    part = prepush.Part("linux")
    part.log = tmp_path / "linux.log"
    prepush.run_linux(part, ["tests/test_a.py"], 4, quiet=quiet)
    assert part.ok, part.failures
    run = next(cmd for cmd, _ in seen if cmd[1] == "run")
    suite, budget = next((cmd, t) for cmd, t in seen if "scripts/fast_test.py" in cmd)
    return run, suite, budget


def _flag(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1]


def test_a_held_run_gives_the_container_the_rest_and_more_time(monkeypatch, tmp_path):
    import fast_test

    assert fast_test.budget_factor(4, prepush.LINUX_CPUS) == 2.0
    run, suite, budget = _linux_run(monkeypatch, tmp_path, prepush.quiet_cores(8, 32, True))
    assert _flag(run, "--cpus") == "4" and run[-2:] == ["sleep", str(prepush.LINUX_LIFETIME * 2)]
    assert _flag(suite, "--cores") == "4" and budget == prepush.LINUX_RUN_TIMEOUT * 2
    # Control: nothing holds the run -- the container as it was measured.
    run, suite, budget = _linux_run(monkeypatch, tmp_path, prepush.Quiet.unheld(32))
    assert _flag(run, "--cpus") == str(prepush.LINUX_CPUS) == "18" and run[-1] == str(prepush.LINUX_LIFETIME)
    assert "--cores" not in suite and budget == prepush.LINUX_RUN_TIMEOUT


def test_the_tests_part_tells_fast_test_the_cores_this_run_chose(monkeypatch, tmp_path):
    """fast_test.py reads the schedule itself: told nothing, it would widen
    this process's hold to the schedule's 8, or cap a ``--cores 0`` run."""
    for quiet, cores, budget in ((prepush.quiet_cores(8, 32, True), "4", prepush.TESTS_TIMEOUT * 2),
                                 (prepush.Quiet.unheld(32), "0", prepush.TESTS_TIMEOUT)):
        seen: list[tuple[list[str], float]] = []
        monkeypatch.setattr(prepush, "LOG_DIR", tmp_path)
        monkeypatch.setattr(prepush, "run_logged", _logged(seen))
        part = prepush.Part("tests")
        prepush.run_tests(part, ["tests/test_a.py"], 4, (), quiet)
        (cmd, timeout), = seen
        assert part.ok and _flag(cmd, "--cores") == cores and timeout == budget


def test_a_held_browser_run_gives_each_test_and_process_more_time(monkeypatch, tmp_path):
    import fast_test

    ci_shards = sys.modules["ci_shards"]
    monkeypatch.setattr(ci_shards, "load_table", lambda kind: {})
    monkeypatch.setattr(prepush, "LOG_DIR", tmp_path)
    monkeypatch.setattr(fast_test, "THREADS_PER_PROCESS", None)
    for quiet, per_test, per_process, threads in ((prepush.quiet_cores(8, 32, True), 1200, 3600.0, 1),
                                                  (prepush.Quiet.unheld(32), 600, 1800.0, 2)):
        asked: list[tuple[list[str], float]] = []
        monkeypatch.setattr(fast_test, "run_pytest", lambda args, timeout: asked.append((args, timeout)) or (0, "1 passed in 1s"))
        part = prepush.Part("browser")
        part.log = tmp_path / "browser.log"
        prepush.run_browser(part, ["tests/e2e/test_c.py"], 4, quiet)
        assert part.ok and asked == [(["tests/e2e/test_c.py", f"--timeout={per_test}"], per_process)]
        assert fast_test.THREADS_PER_PROCESS == threads


def test_a_held_run_holds_itself_says_so_and_hands_every_part_the_split(monkeypatch, tmp_path, capsys):
    import fast_test

    handed: dict[str, object] = {}

    def note(name):
        def run(part, files, *rest):
            handed[name] = rest[-1]
            part.ok = True
        return run

    monkeypatch.setattr(prepush.os, "cpu_count", lambda: 32)
    monkeypatch.setattr(prepush, "available_gb", lambda: 64.0)
    monkeypatch.setattr(fast_test, "LOCAL_SCHEDULE", fast_test.REPO / ".kazma" / "fast_test.json")
    parts = {name: note(name) for name in ("tests", "linux", "browser")}
    held: list[int] = []
    assert _run_main(monkeypatch, tmp_path, schedule=_ALL_DAY, held=held, **parts) == 0
    out = capsys.readouterr().out
    assert "[prepush] quiet: 8 of 32 cores (host 4, container 4) -- .kazma/fast_test.json; --cores 0 for every core" in out
    assert "at a time: tests 4, browser 4, linux 4" in out
    assert held == [4] and {q.host for q in handed.values()} == {4} and handed["linux"].container == 4
    # --cores 0: every core, whatever the setting says; nothing held, nothing said.
    held.clear()
    assert _run_main(monkeypatch, tmp_path, cores=0, schedule=_ALL_DAY, held=held, **parts) == 0
    out = capsys.readouterr().out
    assert "quiet:" not in out and held == [] and "at a time: tests 8, browser 8, linux 8" in out
    assert all(not q.held for q in handed.values())


def test_git_config_is_still_complete_without_host_credentials(request):
    root = next(plugin for plugin in request.config.pluginmanager.get_plugins()
                if hasattr(plugin, "_isolate_git_credentials"))
    env = {"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
           "GIT_CONFIG_KEY_1": "credential.https://example.test.helper", "GIT_CONFIG_VALUE_1": "demo",
           "GIT_CONFIG_KEY_2": "safe.directory", "GIT_CONFIG_VALUE_2": "checkout"}
    root._isolate_git_credentials(env)
    assert env == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "checkout"}


def test_pr_keeps_the_matches_outside_the_local_budget_and_mandatory_gates(monkeypatch):
    import ci_shards

    near = ["tests/test_upgrade_drill.py", "tests/test_fresh_install_ready.py"]
    assert prepush.cut_to_budget(near, dict.fromkeys(near, 90), 90)[1] == near[1:]
    scan = {"near": near, "gates": ["tests/test_js_suites.py"], "browser": ci_shards.e2e_files(),
            "browser near": [], "unmatched": []}
    monkeypatch.setattr(prepush, "_scan", lambda *args, **kwargs: scan)
    plan = prepush.pr_plan(["docs/example.md"])
    assert set(near + scan["gates"]) <= set(plan["unit"])
    assert {"tests/test_imports.py", "tests/test_changelog_sections_once.py",
            "tests/test_metrics_receipt_current.py", "tests/test_static_gates.py",
            "tests/test_debt_ratchet.py", "tests/test_ci_shards.py"} <= set(plan["unit"])
    assert not any(plan["jobs"].values())
    assert plan["e2e"] == []
    shards = len(ci_shards.plan_shards(plan, "unit"))
    assert 3 < shards <= ci_shards.MOST_SHARDS["unit"]
    assert all(ci_shards.assign(plan["unit"], shards, "unit")), "a shard with no file"
    assert "tests/test_unrelated.py" not in plan["unit"]


def test_pr_full_fallbacks_and_browser_only_shell(monkeypatch):
    import ci_shards

    for name in ("a/conftest.py", "pyproject.toml", "uv.lock", "a/__init__.py",
                 ".github/workflows/ci.yml", ".github/actions/a/action.yml", "scripts/ci_shards.py",
                 "scripts/fast_test.py", "scripts/prepush.py", "scripts/wt_pytest.py",
                 "tests/e2e/_unified_turn_harness.py", "tests/e2e/_shell_navigation.py"):
        plan = prepush.pr_plan([name])
        assert plan["unit"] is None and plan["e2e"] is None and all(plan["jobs"].values()), name
    monkeypatch.setattr(prepush, "_scan", lambda *args, **kwargs: {
        "near": [], "gates": [], "browser": ci_shards.e2e_files(), "browser near": [], "unmatched": []})
    for file in ("templates/base.html", "static/css/kazma.css", "static/js/modules/nav.js", "templates/chat.html"):
        plan = prepush.pr_plan(["kazma-ui/kazma_ui/" + file])
        assert plan["unit"] and plan["e2e"] is None and not all(plan["jobs"].values())
    assert prepush.pr_plan(["docs/a.md"])["e2e"] == []


def test_local_preview_passes_every_match_to_the_ci_planner(monkeypatch, capsys):
    import fast_test

    monkeypatch.setattr(fast_test, "read_schedule", lambda: None)
    monkeypatch.setattr(prepush, "lower_priority", lambda: None)
    monkeypatch.setattr(prepush, "untracked_files", list)
    seen = []

    def near(base, minutes, *, gates):
        assert gates
        return {"changed": ["docs/change.md"], "near": ["first"], "left": ["second"],
                "gates": ["guard"], "browser near": [], "browser": []}

    def preview(changed, *, scan):
        seen.append((changed, scan["near"], scan["gates"]))
        return prepush.full_plan("preview")

    monkeypatch.setattr(prepush, "plan_files", near)
    monkeypatch.setattr(prepush, "pr_plan", preview)
    args = prepush.parser().parse_args(["--list"])
    assert prepush.run_parts(args, list(prepush.DEFAULT_PARTS)) == 0
    assert seen == [(["docs/change.md"], ["first", "second"], ["guard"])]
    assert "PR plan: preview" in capsys.readouterr().out


def test_pr_unmatched_paths_and_missing_gates(monkeypatch):
    import ci_shards

    scan = {"near": [], "gates": [], "browser": ci_shards.e2e_files(), "browser near": [],
            "unmatched": ["kazma-core/kazma_core/added.py"]}
    assert prepush.pr_plan([], scan=scan)["unit"] is None
    scan["unmatched"] = ["kazma-ui/kazma_ui/templates/added.html"]
    assert prepush.pr_plan([], scan=scan)["e2e"] is None
    assert prepush.pr_plan([], scan=scan)["unit"]
    assert prepush.pr_plan([f"file{i}" for i in range(51)], scan=scan)["unit"] is None
    assert prepush.pr_plan([f"file{i}" for i in range(50)], scan=scan)["unit"]
    monkeypatch.setattr(prepush, "MANDATORY", {"tests/test_mandatory_missing.py"})
    with pytest.raises(ValueError, match="Missing selected"):
        prepush.pr_plan([], scan=scan)
