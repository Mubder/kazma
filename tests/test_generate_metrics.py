"""The metrics generator: what the website reads keeps its shape and its facts.

``scripts/generate_metrics.py`` writes METRICS.md (for people) and, since
2026-09-27, ``metrics.json`` -- the file the kazma.ai build reads. The site
used to parse METRICS.md's tables by row label, so any label edit here
("Source (7 packages)" of a six-package repository, a bold marker, a thousands
separator) silently changed the site. The JSON layout is frozen below; a
change to it is a change to the website's input and must come with a new
``SCHEMA_VERSION`` (docs/docs/ops/website-metrics.md).

Every gate here has a negative control.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "generate_metrics_mod", REPO / "scripts" / "generate_metrics.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


gm = _load()

AREAS = ("source", "tests", "examples", "archive", "scripts", "root")

#: metrics.json schema_version 1, as the website reads it. Changing this is
#: changing the website's input: bump SCHEMA_VERSION, freeze the new layout
#: beside this one, and update docs/docs/ops/website-metrics.md.
LAYOUT_V1 = {
    "schema_version": "int",
    "generated_on": "str",
    "repository": "str",
    "commit": {"sha": "str", "short": "str", "subject": "str", "date": "str"},
    "python": {
        "files": "int",
        "lines": "int",
        "code_lines": "int",
        "blank_lines": "int",
        "comment_lines": "int",
    },
    "areas": {name: {"files": "int", "lines": "int", "code_lines": "int"} for name in AREAS},
    "packages": [{"name": "str", "files": "int", "lines": "int", "code_lines": "int"}],
    "tests": {
        "files": "int",
        "collected": "int|null",
        "static_functions": "int",
        "def_functions": "int",
        "async_def_functions": "int",
        "classes": "int",
        "lines": "int",
    },
    "source_structure": {"functions": "int", "async_functions": "int", "classes": "int"},
    "assets": {
        name: "int"
        for name in (
            "javascript_files",
            "javascript_lines",
            "html_files",
            "yaml_files",
            "markdown_files",
            "tsx_files",
            "css_files",
            "json_files",
            "svg_files",
        )
    },
    "git": {"commits": "int", "contributors": "int", "branches": "int", "tags": "int"},
    "largest_python_files": [{"path": "str", "lines": "int"}],
    "versions": {"pyproject": "str|null", "kazma_yaml": "str|null", "cli": "str|null"},
}


def _type_name(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    return type(value).__name__


def layout_problems(layout, value, where: str = "$") -> list[str]:
    """Where *value* departs from *layout*: keys added or missing, wrong types."""
    if isinstance(layout, dict):
        if not isinstance(value, dict):
            return [f"{where}: expected an object, got {_type_name(value)}"]
        problems = [f"{where}.{key}: missing" for key in layout if key not in value]
        problems += [f"{where}.{key}: not in the layout" for key in value if key not in layout]
        for key in layout:
            if key in value:
                problems += layout_problems(layout[key], value[key], f"{where}.{key}")
        return problems
    if isinstance(layout, list):
        if not isinstance(value, list) or not value:
            return [f"{where}: expected a non-empty list"]
        problems: list[str] = []
        for i, item in enumerate(value):
            problems += layout_problems(layout[0], item, f"{where}[{i}]")
        return problems
    if _type_name(value) not in layout.split("|"):
        return [f"{where}: expected {layout}, got {_type_name(value)}"]
    return []


def _sample(collected: int = 11_376) -> dict:
    """What collect() returns, with made-up figures."""
    return {
        "python": {
            "files": 1683,
            "total": 510_972,
            "blank": 79_696,
            "comment": 26_307,
            "code": 431_276,
            "pure_code": 404_969,
        },
        "areas": {
            name: {"files": files, "total": total, "code": code}
            for name, files, total, code in (
                ("source", 853, 301_404, 244_787),
                ("tests", 794, 192_530, 145_967),
                ("examples", 32, 7_597, 6_258),
                ("archive", 0, 0, 0),
                ("scripts", 41, 14_033, 11_316),
                ("root", 2, 757, 435),
            )
        },
        "packages": {
            name: {"files": 40 + i, "total": 10_000 * (i + 1), "code": 8_000 * (i + 1)}
            for i, name in enumerate(gm.PACKAGES)
        },
        "tests": {
            "files": 794,
            "test_def": 7_525,
            "test_async_def": 1_896,
            "test_class": 1_226,
            "test_functions_total": 9_421,
            "collected": collected,
            "collect_problem": "" if collected else "pytest --collect-only exited 4 with no count",
        },
        "source_structure": {"def": 7_489, "async_def": 2_099, "class": 996},
        "assets": {
            "js": 52,
            "tsx": 5,
            "css": 5,
            "html": 25,
            "yaml": 41,
            "json": 53,
            "md": 359,
            "svg": 4,
            "js_loc": 40_299,
        },
        "git": {"commits": 4_035, "branches": 2, "tags": 18, "contributors": 9},
        "largest_files": [
            ("kazma-ui/kazma_ui/routes/ws_chat.py", 2_910),
            ("kazma-ui/kazma_ui/app.py", 2_781),
        ],
        "versions": {"pyproject": "0.11.0", "kazma_yaml": "0.11.0", "cli": "n/a"},
        "commit": {
            "sha": "92b0b15a" + "0" * 32,
            "short": "92b0b15a",
            "subject": "chore(ci): main is protected",
            "date": "2026-09-27",
        },
        "head": "92b0b15a chore(ci): main is protected (2026-09-27)",
        "generated": "2026-09-27",
    }


# ── The layout the website reads ────────────────────────────────────────────


def test_metrics_json_keeps_layout_v1():
    assert gm.SCHEMA_VERSION == 1, (
        "SCHEMA_VERSION moved: freeze the new layout here beside LAYOUT_V1 and "
        "update docs/docs/ops/website-metrics.md -- the website refuses an "
        "unknown version"
    )
    for collected in (11_376, 0):
        data = gm.to_json(_sample(collected))
        assert layout_problems(LAYOUT_V1, data) == []
        assert data["schema_version"] == gm.SCHEMA_VERSION
    assert gm.to_json(_sample(0))["tests"]["collected"] is None


def test_the_real_repository_fills_every_key(monkeypatch):
    """The layout holds for what collect() actually returns, not only for the
    sample (a key the sample has and collect() lacks would pass above)."""
    monkeypatch.setattr(gm, "_count_contributors_via_api", lambda: 7)
    measured = gm.collect(runtime_tests=False)
    assert layout_problems(LAYOUT_V1, gm.to_json(measured)) == []
    assert "Collected at runtime | n/a" in gm.render(measured)


def test_the_layout_check_sees_a_renamed_key_and_a_wrong_type():
    """Negative control: the comparison above is not vacuous."""
    data = gm.to_json(_sample())
    data["tests"]["collected_count"] = data["tests"].pop("collected")
    data["git"]["commits"] = "4,035"
    problems = layout_problems(LAYOUT_V1, data)
    assert "$.tests.collected: missing" in problems
    assert "$.tests.collected_count: not in the layout" in problems
    assert "$.git.commits: expected int, got str" in problems


# ── The two files state the same facts ─────────────────────────────────────


def _table(md: str, heading: str) -> dict[str, list[str]]:
    """Rows of the table under ``## heading``: label -> the other cells."""
    section = md.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, list[str]] = {}
    for line in section.splitlines():
        if not line.startswith("|") or re.fullmatch(r"\|[\s:|-]+", line):
            continue
        cells = [c.strip().replace("**", "").replace("`", "") for c in line.strip("|").split("|")]
        rows[cells[0]] = cells[1:]
    return rows


def _number(cell: str) -> int:
    return int(re.match(r"[\d,]+", cell).group(0).replace(",", ""))


def disagreements(md: str, data: dict) -> list[str]:
    """The figures METRICS.md states differently from metrics.json."""
    stated = {
        ("Python — headline", "Total .py files"): data["python"]["files"],
        ("Python — headline", "Total lines"): data["python"]["lines"],
        ("Python — headline", "Pure code lines"): data["python"]["code_lines"],
        ("Tests", "Test files"): data["tests"]["files"],
        ("Tests", "Total test functions"): data["tests"]["static_functions"],
        ("Tests", "Test LOC"): data["tests"]["lines"],
        ("Git history", "Commits"): data["git"]["commits"],
        ("Git history", "Contributors"): data["git"]["contributors"],
        ("By area", f"Source ({len(data['packages'])} packages)"): data["areas"]["source"]["files"],
    }
    if data["tests"]["collected"] is not None:
        stated[("Tests", "Collected at runtime")] = data["tests"]["collected"]
    for pkg in data["packages"]:
        stated[("LOC per package", pkg["name"])] = pkg["lines"]
    out = []
    for (heading, label), want in stated.items():
        row = _table(md, heading).get(label)
        cell = row[1] if row and heading in ("LOC per package",) else (row[0] if row else None)
        if cell is None:
            out.append(f"{heading} / {label}: no such row")
        elif _number(cell) != want:
            out.append(f"{heading} / {label}: METRICS.md says {cell}, metrics.json {want:,}")
    return out


def test_json_and_markdown_state_the_same_figures():
    m = _sample()
    assert disagreements(gm.render(m), gm.to_json(m)) == []


def test_the_agreement_check_sees_a_different_figure():
    """Negative control: a table that says something else is caught."""
    m = _sample()
    md = gm.render(m).replace("| Commits | **4,035** |", "| Commits | **4,036** |")
    assert disagreements(md, gm.to_json(m)) == [
        "Git history / Commits: METRICS.md says 4,036, metrics.json 4,035"
    ]


# ── The package list names real packages ───────────────────────────────────


def untracked_packages(names: list[str]) -> list[str]:
    """The names with no git-tracked file under a folder of that name."""
    return [
        name
        for name in names
        if not subprocess.run(
            ["git", "ls-files", "--", f"{name}/"],
            cwd=REPO, capture_output=True, text=True, check=True,
        ).stdout.strip()
    ]


def test_every_listed_package_is_a_folder_in_the_repository():
    assert untracked_packages(gm.PACKAGES) == [], (
        "a package in generate_metrics.PACKAGES has no files: the metrics "
        "would count it in 'Source (N packages)'"
    )


def test_the_package_check_sees_a_retired_package():
    """Negative control: kazma-memory, retired, stayed on the list until
    2026-09-27 and made the site say 7 packages."""
    assert untracked_packages(["kazma-core", "kazma-memory"]) == ["kazma-memory"]


# ── A run without the test count says why, and can refuse ──────────────────


def _fake_subprocess(run):
    return types.SimpleNamespace(
        run=run,
        TimeoutExpired=subprocess.TimeoutExpired,
        SubprocessError=subprocess.SubprocessError,
    )


def test_a_collection_reports_its_count(monkeypatch):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "tests/test_x.py::t\n\n11376 tests collected in 3.22s\n", "")

    monkeypatch.setattr(gm, "subprocess", _fake_subprocess(run))
    assert gm.count_collected_tests() == (11_376, "")


def test_partial_collection_is_not_a_verified_count(monkeypatch):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 2, "13000 tests collected, 1 error in 4s", "")

    monkeypatch.setattr(gm, "subprocess", _fake_subprocess(run))
    count, problem = gm.count_collected_tests()
    assert count == 0 and "partial counts are not accepted" in problem


def test_a_failed_collection_says_why(monkeypatch):
    """The workflow's job without the project installed got 0 for two months
    and nothing said why."""

    def run(cmd, **kw):
        return subprocess.CompletedProcess(
            cmd, 4, "", "ImportError while loading conftest\nE   ModuleNotFoundError: No module named 'langgraph'\n"
        )

    monkeypatch.setattr(gm, "subprocess", _fake_subprocess(run))
    count, problem = gm.count_collected_tests()
    assert count == 0
    assert "exited 4" in problem and "No module named 'langgraph'" in problem

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(gm, "subprocess", _fake_subprocess(hang))
    assert "did not finish" in gm.count_collected_tests()[1]


def test_require_collected_refuses_to_publish_na(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gm, "collect", lambda runtime_tests=True: _sample(collected=0))
    out = tmp_path / "out"
    assert gm.main(["--out-dir", str(out), "--require-collected"]) == 1
    assert "exited 4" in capsys.readouterr().err
    assert not out.exists()

    # Without the flag the files are written, with n/a and a warning.
    assert gm.main(["--out-dir", str(out)]) == 0
    assert "will read n/a" in capsys.readouterr().err
    assert "| Collected at runtime | n/a |" in (out / "METRICS.md").read_text(encoding="utf-8")
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["tests"]["collected"] is None


def test_out_dir_leaves_the_repository_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(gm, "collect", lambda runtime_tests=True: _sample())
    monkeypatch.setattr(gm, "METRICS_FILE", tmp_path / "repo" / "METRICS.md")
    monkeypatch.setattr(gm, "README_FILE", tmp_path / "repo" / "README.md")
    out = tmp_path / "out"
    assert gm.main(["--out-dir", str(out)]) == 0
    assert not (tmp_path / "repo").exists()
    for name in ("METRICS.md", "metrics.json"):
        raw = (out / name).read_bytes()
        assert raw and b"\r\n" not in raw, f"{name}: the website's copy is LF on every OS"
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["commit"]["short"] == "92b0b15a"


#: README's headline row as the sample repository would have it.
_ROW = (
    "| **~511K LOC** (405K Python code + 40K JS) | **{tests} tests** "
    "({files} test files) | **4,035+ commits** across {n} packages |"
)
_BADGE = "<img src=\"https://img.shields.io/badge/Tests-{badge}-10B981.svg\">"


def _readme(tests: str = "11,376", files: str = "794", n: int = 6, badge: str | None = None) -> str:
    badge_line = _BADGE.format(badge=(badge or tests).replace(",", "%2C"))
    return badge_line + "\n" + _ROW.format(tests=tests, files=files, n=n)


def test_the_readme_package_count_is_written_and_checked():
    """README said "across 7 packages" of a six-package repository: typed by
    hand, so nothing updated it when kazma-memory was retired."""
    m = _sample()  # six packages
    assert "across 6 packages" in gm.sync_readme(m, _readme(n=7))
    assert gm.check_readme(m, _readme(n=6)) == []
    # Negative control: the stale count is caught.
    assert gm.check_readme(m, _readme(n=7)) == [
        "claims 7 packages, the repository has 6 — regenerate"
    ]


def test_the_readme_states_the_collected_test_count():
    """README showed the static ``def test_*`` count (9,475) beside a website
    showing the collected 11,360 and a suite that ran 11,279: it read as out
    of date (2026-09-28). --write turns the old wording into the collected
    count, badge and table alike."""
    m = _sample(collected=11_446)
    old_row = _ROW.format(tests="9,421", files="794", n=6).replace("tests**", "test functions**")
    old = _BADGE.format(badge="9%2C421") + "\n" + old_row
    synced = gm.sync_readme(m, old)
    assert "**11,446 tests** (794 test files)" in synced
    assert "Tests-11%2C446-10B981" in synced
    assert "test functions" not in synced
    assert gm.check_readme(m, synced) == []


def test_a_stale_test_count_fails_the_readme_gate():
    m = _sample(collected=11_446)
    assert gm.check_readme(m, _readme(tests="11,400")) == []  # inside the slack
    # Negative control: the static count README used to show is caught.
    assert gm.check_readme(m, _readme(tests="9,475")) == [
        "claims 9,475 tests, pytest collects 11,446 here (1,971 out, slack is "
        "75) — regenerate"
    ]


def test_a_stale_test_file_count_fails_the_readme_gate():
    m = _sample()  # 794 test files
    assert gm.check_readme(m, _readme(files="790")) == []
    assert gm.check_readme(m, _readme(files="760")) == [
        "claims 760 test files, repository has 794 (slack is 10) — regenerate"
    ]


def test_the_badge_and_the_table_must_agree():
    m = _sample()
    assert gm.check_readme(m, _readme(tests="11,376", badge="11,380")) == [
        "the Tests badge says '11,380' but the table says '11,376' — README "
        "contradicts itself"
    ]


def test_a_failed_collection_leaves_readmes_test_count_alone():
    """--write with no collection must not write "0 tests"."""
    readme = _readme(tests="11,376")
    synced = gm.sync_readme(_sample(collected=0), readme)
    assert "**11,376 tests** (794 test files)" in synced
    assert "Tests-11%2C376-10B981" in synced


def test_the_readme_gate_collects_and_fails_when_it_cannot(monkeypatch, tmp_path, capsys):
    """README states the collected count, so --check-readme collects. A gate
    that cannot collect says why and fails; it does not pass unchecked."""
    asked: list[bool] = []

    def collect(runtime_tests=True):
        asked.append(runtime_tests)
        return _sample(collected=0)

    readme = tmp_path / "README.md"
    readme.write_text(_readme(), encoding="utf-8")
    monkeypatch.setattr(gm, "collect", collect)
    monkeypatch.setattr(gm, "README_FILE", readme)
    assert gm.main(["--check-readme"]) == 1
    assert asked == [True]
    err = capsys.readouterr().err
    assert "cannot check README's test count" in err and "exited 4" in err


def test_pr_collects_but_checks_the_published_numbers_together(monkeypatch, tmp_path):
    published = _sample()
    current = _sample(collected=15_000)
    current["tests"]["files"] += 100
    current["python"]["total"] += 30_000
    current["git"]["commits"] += 300
    monkeypatch.setattr(gm, "collect", lambda runtime_tests: current)
    monkeypatch.setattr(gm, "METRICS_FILE", tmp_path / "METRICS.md")
    monkeypatch.setattr(gm, "README_FILE", tmp_path / "README.md")
    gm.METRICS_FILE.write_text(gm.render(published), encoding="utf-8")
    gm.README_FILE.write_text(_readme(), encoding="utf-8")
    assert gm.main(["--check-readme"]) == 0
    for broken in (_readme(tests="11,377"), _readme(badge="2"), _readme().splitlines()[1],
                   _readme().replace("405K", "123K"), _readme().replace("40K JS", "wrong")):
        gm.README_FILE.write_text(broken, encoding="utf-8")
        assert gm.main(["--check-readme"]) == 1


def test_the_collection_leaves_the_browser_tests_out(monkeypatch):
    """The count is what the main suite runs, measured the same everywhere:
    CI's test job has no Playwright and cannot collect tests/e2e, so counting
    them made a development machine's figure 59 higher than CI's."""
    seen: list[list[str]] = []

    def fake_run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "11471 tests collected in 4.2s\n", "")

    monkeypatch.setattr(gm, "subprocess", _fake_subprocess(fake_run))
    assert gm.count_collected_tests() == (11_471, "")
    assert f"--ignore={gm.E2E_DIR}" in seen[0]
    assert (REPO / gm.E2E_DIR).is_dir(), "the excluded folder must exist"


def test_refresh_and_daily_verification_use_one_snapshot(tmp_path, monkeypatch, capsys):
    from scripts import refresh_repository as refresh

    generator = refresh.metrics
    monkeypatch.setattr(refresh, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(generator, "README_FILE", tmp_path / "README.md")
    monkeypatch.setattr(generator, "METRICS_FILE", tmp_path / "METRICS.md")
    monkeypatch.setattr(generator, "collect", lambda runtime_tests: _sample())
    refresh.git("init", "-q")
    fragment = tmp_path / "changelog.d" / "entry.md"
    fragment.parent.mkdir()
    fragment.write_text("## Title (2026-12-13)\n\n**Chat** · Summary.\n\nDetails.\n", encoding="utf-8")
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# CHANGELOG\n\n", encoding="utf-8")
    generator.README_FILE.write_text(_readme(tests="1"), encoding="utf-8")
    source = tmp_path / "conftest.py"
    source.write_text("", encoding="utf-8")

    def commit():
        refresh.git("add", "-A")
        refresh.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                    "commit", "-qm", "fixture")

    commit()
    assert refresh.refreshed_days_ago() is None  # no commit has refreshed the figures yet
    untracked = fragment.with_name("untouched.md")
    untracked.write_text("draft", encoding="utf-8")
    fresh = tmp_path / "fresh.md"
    fresh.write_text(generator.render(_sample()), encoding="utf-8")
    verify = ["--verify", str(fresh)]
    assert refresh.main(verify) == 1
    assert "fragments" in capsys.readouterr().err
    assert refresh.main([]) == 0
    assert not fragment.exists() and untracked.read_text(encoding="utf-8") == "draft"
    assert log.read_text(encoding="utf-8").count("## Title") == 1
    assert "11,376 tests" in generator.README_FILE.read_text(encoding="utf-8")
    assert generator.METRICS_FILE.read_text(encoding="utf-8") == fresh.read_text(encoding="utf-8")
    untracked.unlink()
    commit()
    assert 0 <= refresh.refreshed_days_ago() < 1
    assert refresh.main(verify) == 0
    source.write_text("# new inputs\n", encoding="utf-8")
    assert refresh.main(verify) == 1
    assert "python scripts/refresh_repository.py" in capsys.readouterr().err
    source.write_text("", encoding="utf-8")
    fresh.write_text(generator.render(_sample(collected=15_000)), encoding="utf-8")
    assert refresh.main(verify) == 1
    assert "pytest collects" in capsys.readouterr().err
    generator.README_FILE.write_text(_readme(tests="1"), encoding="utf-8")
    assert refresh.main(verify) == 1
    assert "disagrees" in capsys.readouterr().err


def test_daily_verification_is_a_note_until_the_refresh_is_due(tmp_path, monkeypatch, capsys):
    from scripts import refresh_repository as refresh

    def waiting(fresh):
        raise ValueError("Changelog fragments are waiting\nREADME tests is out of date")

    monkeypatch.setattr(refresh, "verify", waiting)
    check = ["--verify", str(tmp_path / "fresh.md"), "--grace-days", "4"]
    monkeypatch.setattr(refresh, "refreshed_days_ago", lambda: 1.5)
    assert refresh.main(check) == 0
    out = capsys.readouterr().out
    assert out.startswith("::notice title=Repository refresh due::Changelog fragments are waiting%0AREADME")
    assert "1.5 days ago" in out and "within 4 days" in out
    # Controls: past the window, no refresh on record, and no window at all each fail.
    for age, argv in ((4.5, check), (None, check), (0.1, check[:2])):
        monkeypatch.setattr(refresh, "refreshed_days_ago", lambda age=age: age)
        assert refresh.main(argv) == 1, (age, argv)
        assert "python scripts/refresh_repository.py" in capsys.readouterr().err


def test_refresh_reads_only_a_ref_and_a_metrics_file_it_can_trust(tmp_path, monkeypatch, capsys):
    """A command-line ref is never read as a git option, and --verify reads a
    file only in the checkout or a temporary folder (RUNNER_TEMP in CI)."""
    import tempfile

    from scripts import refresh_repository as refresh

    repo, temp, runner, elsewhere = (tmp_path / name for name in ("repo", "tmp", "runner", "elsewhere"))
    for folder in (repo, temp, runner, elsewhere):
        folder.mkdir()
    monkeypatch.setattr(refresh, "ROOT", repo)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    refresh.git("init", "-q")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    refresh.git("add", "-A")
    refresh.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                "commit", "-qm", "fixture")
    assert len(refresh.commit("HEAD")) == 40
    for ref in ("--output=x", "-c", "HEAD;x", ""):
        with pytest.raises(ValueError, match="not a git ref"):
            refresh.commit(ref)
    # On the command line too (argparse itself refuses an option-shaped value).
    assert refresh.main(["--check-pr", "HEAD;x", "HEAD"]) == 1
    assert "not a git ref" in capsys.readouterr().err
    files = {}
    for name, folder in (("repo", repo), ("temp", temp), ("runner", runner), ("elsewhere", elsewhere)):
        files[name] = folder / "METRICS.md"
        files[name].write_text("x", encoding="utf-8")
    assert refresh.metrics_file(files["repo"]) == files["repo"].resolve()
    assert refresh.metrics_file(files["temp"]) == files["temp"].resolve()
    # Controls: outside every allowed folder, and the runner's folder until CI names it.
    for name in ("elsewhere", "runner"):
        with pytest.raises(ValueError, match="checkout or a temporary folder"):
            refresh.metrics_file(files[name])
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    assert refresh.metrics_file(files["runner"]) == files["runner"].resolve()
