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
import sys
import urllib.parse

import pytest
from scripts import sonar_decisions as sd

_HASH = "0" * 32


@pytest.fixture
def world(tmp_path):
    """One recorded decision, keyed by the hash SonarCloud sends."""
    row = {
        "rule": "python:S0000",
        "file": "pkg/mod.py",
        "hash": _HASH,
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
        "hash": _HASH,
    }
    return {**issue, **extra}


def _check(world, issues):
    _tmp_path, path, _row = world
    out = io.StringIO()
    code = sd.run_check(
        fetch=lambda: issues,
        decisions=sd.load_decisions(path),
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
    # The code changed, so SonarCloud sends a different hash for the issue.
    code, out = _check(world, [_issue(hash="f" * 32)])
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

    code = sd.main(["check"], fetch=_boom, decisions_path=path)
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
        if "/api/components/show" in url:
            return {"component": {"key": sd.PROJECT, "analysisDate": "2026-12-19T00:00:00+0000"}}
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        page, size = int(query["p"][0]), int(query["ps"][0])
        chunk = all_issues[(page - 1) * size: page * size]
        assert query["componentKeys"] == [sd.PROJECT]
        assert query["resolved"] == ["false"]
        return {"total": len(all_issues), "issues": chunk}

    assert sd.fetch_open_issues(opener=opener, page_size=2) == all_issues


# ── restore: dry run, apply, second run, failure stop ────────────────────────


def _restore(world, issues, *, apply, runner, sonar_available=True):
    _tmp_path, path, _row = world
    out = io.StringIO()
    code = sd.run_restore(
        apply=apply,
        fetch=lambda: list(issues),
        decisions=sd.load_decisions(path),
        runner=runner,
        out=out,
        sonar_available=sonar_available,
    )
    return code, out.getvalue()


def test_restore_without_apply_changes_nothing(world):
    calls = []
    code, out = _restore(world, [_issue()], apply=False, runner=calls.append)
    assert code == 0
    assert calls == []
    assert "would mark: K1 python:S0000 pkg/mod.py:2 -> FALSE_POSITIVE" in out


def test_a_second_apply_run_does_nothing(world):
    store = [_issue()]
    calls = []

    def runner(argv):
        calls.append(argv)
        marked_key = json.loads(argv[argv.index("--data") + 1])["issues"]
        store[:] = [i for i in store if i["key"] != marked_key]
        return 0, '{"success": 1, "failures": []}'

    code, out = _restore(world, store, apply=True, runner=runner)
    assert code == 0
    assert "marking: K1" in out
    after_first = len(calls)
    assert after_first == 1  # one bulk_change call: the mark and its reason together

    code, out = _restore(world, store, apply=True, runner=runner)
    assert code == 0
    assert len(calls) == after_first
    assert "matched: 0" in out


def test_restore_stops_after_five_consecutive_failures(tmp_path):
    rows = [
        {"rule": "python:S0000", "file": "pkg/mod.py", "hash": f"{i:032d}",
         "decision": "FALSE_POSITIVE", "reason": "r", "decided": "2026-12-19"}
        for i in range(7)
    ]
    path = tmp_path / "decisions.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    issues = [_issue(key=f"K{i}", line=i + 1, hash=f"{i:032d}") for i in range(7)]
    calls = []

    def runner(argv):
        calls.append(argv)
        return 1, ""

    out = io.StringIO()
    code = sd.run_restore(
        apply=True, fetch=lambda: issues, decisions=sd.load_decisions(path),
        runner=runner, out=out, sonar_available=True,
    )
    assert code == 1
    assert len(calls) == 5  # one failed bulk_change each
    assert "stopping after 5 consecutive failures" in out.getvalue()


# ── a missing or never-analysed project is not zero ──────────────────────────


def _dispatching_opener(*, component, pages):
    """An opener answering components/show, then the search pages in order."""

    def opener(url):
        if "/api/components/show" in url:
            return component
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        return pages[int(query["p"][0]) - 1]

    return opener


def test_a_missing_project_is_unavailable_not_zero():
    opener = _dispatching_opener(
        component={"errors": [{"msg": "Component key 'KazmaAI_kazma_deleted' not found"}]},
        pages=[{"total": 0, "issues": []}],
    )
    with pytest.raises(sd.SonarUnavailable):
        sd.fetch_open_issues(project="KazmaAI_kazma_deleted", opener=opener)


def test_a_project_with_no_analysis_is_unavailable_not_zero():
    opener = _dispatching_opener(
        component={"component": {"key": sd.PROJECT}},
        pages=[{"total": 0, "issues": []}],
    )
    with pytest.raises(sd.SonarUnavailable):
        sd.fetch_open_issues(opener=opener)


def test_a_reply_with_no_total_is_unavailable_not_partial():
    opener = _dispatching_opener(
        component={"component": {"key": sd.PROJECT, "analysisDate": "2026-12-19T00:00:00+0000"}},
        pages=[{"issues": [_issue()]}],
    )
    with pytest.raises(sd.SonarUnavailable):
        sd.fetch_open_issues(opener=opener)


def test_an_empty_page_before_the_total_is_unavailable_not_complete():
    opener = _dispatching_opener(
        component={"component": {"key": sd.PROJECT, "analysisDate": "2026-12-19T00:00:00+0000"}},
        pages=[{"total": 5, "issues": [_issue(key="K1"), _issue(key="K2")]}, {"total": 5, "issues": []}],
    )
    with pytest.raises(sd.SonarUnavailable):
        sd.fetch_open_issues(opener=opener, page_size=2)


def test_the_two_app_py_decisions_match_on_sonarclouds_own_hash():
    """Sonar's hash for both app.py issues equals the saved decision.

    The old matcher recomputed a hash from the local file, where
    ``splitlines()`` also splits on other separators and read the wrong
    line; matching must use the hash SonarCloud sends with the issue.
    """
    wanted = {}
    for line in sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["file"] == "kazma-ui/kazma_ui/app.py" and row["rule"] in ("python:S7497", "pythonbugs:S2259"):
            wanted[row["rule"]] = row
    assert len(wanted) == 2
    issues = [
        _issue(key="A1", rule="python:S7497", line=3329),
        _issue(key="A2", rule="pythonbugs:S2259", line=1447),
    ]
    for issue in issues:
        issue["component"] = "KazmaAI_kazma:kazma-ui/kazma_ui/app.py"
        issue["hash"] = wanted[issue["rule"]]["hash"]
    out = io.StringIO()
    code = sd.run_check(
        fetch=lambda: issues, decisions=sd.load_decisions(sd.DEFAULT_DECISIONS), out=out)
    assert "already decided: 2" in out.getvalue()
    assert "not decided: 0" in out.getvalue()
    assert code == 1  # both decided but still open: their marks are lost


# ── restore --apply: one bulk_change call, checked success ───────────────────


def _ok_runner(calls):
    def runner(argv):
        calls.append(argv)
        return 0, '{"success": 1, "failures": []}'

    return runner


def test_the_apply_arguments_are_one_bulk_change_call():
    expected_body = json.dumps({
        "issues": "KEY1",
        "do_transition": "falsepositive",
        "comment": "the guard makes it safe",
        "sendNotifications": "false",
    })
    assert sd.bulk_change_argv("KEY1", "FALSE_POSITIVE", "the guard makes it safe") == [
        "sonar", "api", "post", "/api/issues/bulk_change", "--data", expected_body]
    accepted = sd.bulk_change_argv("KEY1", "ACCEPTED", "r")
    assert json.loads(accepted[-1])["do_transition"] == "accept"


def test_exit_zero_with_success_zero_is_a_failure(world):
    def runner(argv):
        return 0, '{"success": 0, "failures": ["KEY1"]}'

    code, out = _restore(world, [_issue()], apply=True, runner=runner)
    assert code == 1
    assert "FAILED" in out
    assert "marked: 0" in out


def test_a_missing_sonar_command_is_said_plainly(world):
    calls = []
    code, out = _restore(world, [_issue()], apply=True, runner=calls.append,
                         sonar_available=False)
    assert code == 2
    assert calls == []
    assert "sonar" in out and "not installed" in out


def test_a_reason_with_a_private_detail_is_refused(world):
    _tmp_path, path, row = world
    for reason in ("write to bob@example.com instead", r"see C:\Users\bob\notes.txt"):
        path.write_text(json.dumps({**row, "reason": reason}) + "\n", encoding="utf-8")
        calls = []
        code, out = _restore(world, [_issue()], apply=True, runner=_ok_runner(calls))
        assert calls == [], reason
        assert "refusing" in out
        assert code == 1


def test_the_vendor_proxy_example_is_not_a_private_detail():
    assert not sd.private_detail("http://user:pass@pr.oxylabs.io:7777 is the documented endpoint")
    assert sd.private_detail("mail someone@example.com")
    assert sd.private_detail(r"under C:\Users\someone\file.txt")


def test_no_saved_reason_holds_a_local_web_address():
    # SonarCloud's firewall answers an HTML error page to a comment
    # containing a local web address, so no reason may carry one.
    for line in sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines():
        reason = json.loads(line)["reason"]
        assert "http://127.0.0.1" not in reason
        assert "http://localhost" not in reason


# ── the shipped file ─────────────────────────────────────────────────────────


def test_the_shipped_decisions_file_is_well_formed():
    rows = [json.loads(line) for line in
            sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) >= 1111  # decisions are added; a lost one is what this file is for
    for row in rows:
        assert set(row) == {"rule", "file", "hash", "decision", "reason", "decided"}, row
        assert row["decision"] in sd.TRANSITIONS
        assert len(row["hash"]) == 32, row
    # No duplicate triple carries two different decisions (load would refuse).
    sd.load_decisions(sd.DEFAULT_DECISIONS)


def test_the_eleven_decisions_of_19_december_are_kept():
    rows = [json.loads(line) for line in
            sd.DEFAULT_DECISIONS.read_text(encoding="utf-8").splitlines() if '"2026-12-19"' in line]
    assert len(rows) >= 11  # later decisions of that day are welcome, a lost one is not
    assert {(r["rule"], r["file"]) for r in rows} >= {
        ("pythonsecurity:S8707", "kazma-core/kazma_core/security/file_access.py"),
        ("python:S7484", "kazma-ui/kazma_ui/routes_direct/auth.py"),
        ("python:S3516", "scripts/guide_bench.py"),
        ("Web:S6853", "kazma-ui/kazma_ui/templates/settings.html"),
        ("Web:S6853", "kazma-ui/kazma_ui/templates/x_studio.html"),
        ("Web:S6845", "kazma-ui/kazma_ui/templates/x_studio.html"),
        ("Web:S6845", "kazma-ui/kazma_ui/templates/components/memory_console.html"),
        ("Web:S6850", "kazma-ui/kazma_ui/templates/components/guide_panel.html"),
    }


def test_a_reply_windows_own_code_page_cannot_read_is_read_whole():
    """``sonar`` marks an error with U+274C, whose bytes Windows' cp1252 cannot read."""
    script = "import sys; sys.stdout.buffer.write(b'\\xe2\\x9d\\x8c refused'); sys.exit(1)"
    code, out = sd.default_apply_runner([sys.executable, "-c", script])
    assert code == 1
    assert "refused" in out
    assert not sd._apply_succeeded(code, out)
