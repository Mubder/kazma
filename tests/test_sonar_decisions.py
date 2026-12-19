"""The decisions keeper: matching by rule+file+line hash, exit codes, paging.

Everything is stubbed: the SonarCloud read is an injected ``fetch``/``opener``
and the ``sonar api`` write is an injected runner, so no test touches the
network or a real token. The 2026-12-17 project recreation is the case this
guards: a decision recorded in the repo must re-mark its issue, changed code
must not match, and an unreadable SonarCloud must never read as zero.
"""

from __future__ import annotations

import io
import json
import urllib.parse

import pytest
from scripts import sonar_decisions as sd

_LINES = ["value = compute()", "ready = check_flag()", "report(value)"]


@pytest.fixture
def world(tmp_path):
    """One decided line in a scratch tree, with its decision recorded."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("\n".join(_LINES) + "\n", encoding="utf-8")
    row = {
        "rule": "python:S0000",
        "file": "pkg/mod.py",
        "hash": sd.line_hash(_LINES[1]),
        "decision": "FALSE_POSITIVE",
        "reason": "the guard on the line above makes it safe",
        "decided": "2026-12-19",
    }
    path = tmp_path / "decisions.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return tmp_path, path, row


def _issue(key="K1", line=2, rule="python:S0000", **extra):
    issue = {
        "key": key,
        "rule": rule,
        "component": "KazmaAI_kazma:pkg/mod.py",
        "textRange": {"startLine": line},
    }
    return {**issue, **extra}


def _check(world, issues):
    tmp_path, path, _row = world
    out = io.StringIO()
    code = sd.run_check(
        fetch=lambda: issues,
        decisions=sd.load_decisions(path),
        lines=sd.LineReader(tmp_path),
        out=out,
    )
    return code, out.getvalue()


# ── a match, a changed line, a lost mark ─────────────────────────────────────


def test_a_matching_decision_is_counted(world):
    code, out = _check(world, [_issue()])
    assert "open: 1" in out
    assert "already decided: 1" in out
    assert "not decided: 0" in out
    # Still open, so the gate is red until restore puts the mark back.
    assert code == 1


def test_no_open_issues_is_the_only_green(world):
    code, out = _check(world, [])
    assert (code, "open: 0" in out and "not decided: 0" in out) == (0, True)


def test_a_changed_line_is_judged_again(world):
    tmp_path, _path, _row = world
    (tmp_path / "pkg" / "mod.py").write_text(
        "\n".join([_LINES[0], "ready = check_flag()  # rewritten", _LINES[2]]) + "\n",
        encoding="utf-8",
    )
    code, out = _check(world, [_issue()])
    assert "already decided: 0" in out
    assert "not decided: 1" in out
    assert code == 1


def test_a_decided_issue_open_again_has_lost_its_mark(world):
    code, out = _check(world, [_issue()])
    assert code == 1
    assert "marks were lost" in out


def test_an_undecided_issue_is_named(world):
    code, out = _check(world, [_issue(key="K9", rule="python:S9999")])
    assert code == 1
    assert "not decided: K9 python:S9999 pkg/mod.py:2" in out


# ── API failure: never zero ──────────────────────────────────────────────────


def test_an_unreadable_sonarcloud_exits_2_and_reports_no_counts(world, capsys):
    _tmp_path, path, _row = world

    def _boom():
        raise sd.SonarUnavailable("dns gone")

    code = sd.main(["--decisions", str(path), "check"], fetch=_boom)
    captured = capsys.readouterr()
    assert code == 2
    assert "could not be read" in captured.err
    assert "open:" not in captured.out


def test_a_failed_page_is_unavailable_not_partial():
    def opener(url):
        raise OSError("connection reset")

    with pytest.raises(sd.SonarUnavailable):
        sd.fetch_open_issues(opener=opener)


# ── more than one page ───────────────────────────────────────────────────────


def test_open_issues_are_read_page_by_page():
    all_issues = [_issue(key=f"K{i}") for i in range(5)]

    def opener(url):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        page, size = int(query["p"][0]), int(query["ps"][0])
        chunk = all_issues[(page - 1) * size: page * size]
        assert query["componentKeys"] == [sd.PROJECT]
        assert query["resolved"] == ["false"]
        return {"total": len(all_issues), "issues": chunk}

    assert sd.fetch_open_issues(opener=opener, page_size=2) == all_issues


# ── restore: dry run, apply, second run, failure stop ────────────────────────


def _restore(world, issues, *, apply, runner):
    tmp_path, path, _row = world
    out = io.StringIO()
    code = sd.run_restore(
        apply=apply,
        fetch=lambda: list(issues),
        decisions=sd.load_decisions(path),
        lines=sd.LineReader(tmp_path),
        runner=runner,
        out=out,
    )
    return code, out.getvalue()


def test_restore_without_apply_changes_nothing(world):
    calls = []
    code, out = _restore(world, [_issue()], apply=False, runner=calls.append)
    assert code == 0
    assert calls == []
    assert "would mark: K1 python:S0000 pkg/mod.py:2 -> FALSE_POSITIVE" in out


def test_an_already_marked_issue_is_skipped(world):
    calls = []
    code, out = _restore(world, [_issue(resolution="FALSE_POSITIVE")], apply=True, runner=calls.append)
    assert code == 0
    assert calls == []
    assert "already marked, skipping" in out


def test_a_second_apply_run_does_nothing(world):
    store = [_issue()]
    calls = []

    def runner(argv):
        calls.append(argv)
        for token in argv:
            if token.startswith("issue=") and "/api/issues/do_transition" in argv:
                store[:] = [i for i in store if i["key"] != token[len("issue="):]]
        return True

    code, out = _restore(world, store, apply=True, runner=runner)
    assert code == 0
    assert "marking: K1" in out
    after_first = len(calls)
    assert after_first == 2  # the transition, then the comment carrying the reason

    code, out = _restore(world, store, apply=True, runner=runner)
    assert code == 0
    assert len(calls) == after_first
    assert "matched: 0" in out


def test_restore_stops_after_five_consecutive_failures(tmp_path):
    lines = [f"call_{i}()" for i in range(7)]
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = [
        {"rule": "python:S0000", "file": "pkg/mod.py", "hash": sd.line_hash(text),
         "decision": "FALSE_POSITIVE", "reason": "r", "decided": "2026-12-19"}
        for text in lines
    ]
    path = tmp_path / "decisions.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    issues = [_issue(key=f"K{i}", line=i + 1) for i in range(7)]
    calls = []

    def runner(argv):
        calls.append(argv)
        return False

    out = io.StringIO()
    code = sd.run_restore(
        apply=True, fetch=lambda: issues, decisions=sd.load_decisions(path),
        lines=sd.LineReader(tmp_path), runner=runner, out=out,
    )
    assert code == 1
    assert len(calls) == 5  # one failed transition each; the comment never runs
    assert "stopping after 5 consecutive failures" in out.getvalue()


# ── the shipped file ─────────────────────────────────────────────────────────


def test_the_shipped_decisions_file_is_well_formed():
    rows = [json.loads(line) for line in
            sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1110
    for row in rows:
        assert set(row) == {"rule", "file", "hash", "decision", "reason", "decided"}, row
        assert row["decision"] in sd.TRANSITIONS
    # No duplicate triple carries two different decisions (load would refuse).
    sd.load_decisions(sd.DEFAULT_DECISIONS)


def test_the_new_decisions_hash_the_lines_they_name():
    lines = sd.LineReader(sd.REPO)
    rows = [json.loads(line) for line in
            sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines() if '"2026-12-19"' in line]
    assert len(rows) == 11
    by_rule_file = {(r["rule"], r["file"]): r for r in rows}
    for (rule, file), row in by_rule_file.items():
        assert any(sd.line_hash(text) == row["hash"] for text in
                   (sd.REPO / file).read_text(encoding="utf-8").splitlines()), (rule, file)
        assert lines.line(file, 1) is not None
