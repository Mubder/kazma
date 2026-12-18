"""An advisory no release fixes yet says so, on every path that words one.

Live, 12 Dec 2026: four orjson advisories (PYSEC-2026-4403..4406, two of them
memory-safety) were on the Dashboard, each saying "Open Settings -> Packages
to see the version that fixes it, then update Kazma". OSV lists them with
``last_affected`` and no ``fixed`` event, so no orjson release fixes them,
and Settings -> Packages listed no advisory at all. Now every path that words
an advisory -- the daily check's alert, the stored list the digest reads,
open problems and the Dashboard, Settings -> Packages, the security report,
the problem report -- says "no fixed version released yet", the installed
version and what Kazma does meanwhile (the packages that bring it in, read
from the installed dependency graph), and the daily check names the release
the day a fix is out.

The gate enumerates every product file that reads an advisory's fixed
version or the stored list, and fails on one it does not check. Negative
controls: the planted OSV record with no ``fixed`` event against the old
words, and a planted reader the gate does not know.
"""

from __future__ import annotations

import re
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

from kazma_core.security import advisory_watch
from kazma_core.security.dependency_scanner import DependencyReport, Vulnerability, _fixed_version

ROOT = Path(__file__).resolve().parents[1]
DAY = 24 * 3600.0
T0 = 1_800_000_000.0
#: What the old words said to an advisory with no fix.
WRONG = re.compile(r"version that fixes it|fixed in None|الإصدار الذي يصلحها", re.I)
NO_FIX_EN = "no fixed version released yet"
NO_FIX_AR = "لم يصدر إصدار يصلحها بعد"

#: OSV's record for an advisory no release fixes: affected up to a version.
OSV_NO_FIX = {"id": "PYSEC-2026-0001", "affected": [{
    "package": {"name": "orjson", "ecosystem": "PyPI"},
    "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"last_affected": "3.13.0"}]}]}]}
OSV_FIXED = {"id": "PYSEC-2026-0002", "affected": [{
    "package": {"name": "orjson", "ecosystem": "PyPI"},
    "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.13.1"}]}]}]}

#: pytest is installed wherever the tests run: the planted advisory's package.
PKG = "pytest"
VERSION = metadata.version(PKG)


def _vuln(fixed: str | None) -> Vulnerability:
    return Vulnerability(PKG, VERSION, "PYSEC-2026-0001", "memory safety", fixed)


@pytest.fixture
def stored(monkeypatch):
    """The daily check's stored list holds one advisory with no fix."""
    from kazma_core import install_requirements
    from kazma_core.config_store import get_config_store
    from kazma_core.observability import ops_alerts

    sent: list[str] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, detail="", **_kw: sent.append(detail) or True)
    monkeypatch.setattr(install_requirements, "unmet_requirements", lambda *_a, **_k: [])
    monkeypatch.setattr(advisory_watch, "_brought_by", lambda package: (False, ("chromadb", "langsmith")))
    store = get_config_store()
    store.delete(advisory_watch.ADVISORIES_KEY)
    assert advisory_watch.advisory_sweep(now=T0, audit=lambda: DependencyReport(total=1, vulnerabilities=[_vuln(None)])) == "told"
    yield sent
    store.delete(advisory_watch.ADVISORIES_KEY)


# ── the planted OSV record: the negative control's input ─────────────────


def test_an_osv_record_with_no_fixed_event_has_no_fixed_version():
    assert _fixed_version(OSV_NO_FIX, "orjson") is None
    assert _fixed_version(OSV_FIXED, "orjson") == "3.13.1"


# ── each path that words an advisory ─────────────────────────────────────


def _says_no_fix(text: str, *, lang: str = "en") -> None:
    assert not WRONG.search(text), text
    if lang == "ar":
        assert NO_FIX_AR in text, text
    else:
        assert NO_FIX_EN in text.lower(), text


def test_the_alert_says_no_fix_the_version_and_what_brings_it_in(stored):
    detail = stored[0]
    _says_no_fix(detail)
    assert VERSION in detail and "chromadb, langsmith" in detail


def test_the_stored_list_the_digest_reads_says_so(stored):
    from kazma_core.observability import daily_digest

    lines = "\n".join(daily_digest._package_lines())
    _says_no_fix(lines)
    assert "chromadb, langsmith" in lines


def test_an_advisory_stored_with_the_old_words_is_reworded(monkeypatch):
    """Live holds the old "no fixed release yet" until the next check."""
    monkeypatch.setattr(advisory_watch, "_read_state", lambda: {"open": [
        {"package": PKG, "version": VERSION, "id": "PYSEC-2026-0001", "fixed": None, "fix": "no fixed release yet"}]})
    monkeypatch.setattr(advisory_watch, "_brought_by", lambda package: (False, ("chromadb",)))
    [adv] = advisory_watch.open_advisories()
    _says_no_fix(adv["fix"])
    assert adv["brought_by"] == ["chromadb"] and adv["direct"] is False


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_open_problems_and_the_dashboard_say_so(stored, lang):
    from kazma_core.observability import open_problems
    from kazma_ui.problems_api import _word_advisory

    [problem] = [p for p in open_problems._advisories(lang)]
    assert problem.fix == "" and problem.reason == "no_fix" and problem.version == VERSION
    shown = dict(problem.__dict__)
    _word_advisory(shown, lang)
    _says_no_fix(shown["todo"], lang=lang)
    assert VERSION in shown["todo"] and "chromadb, langsmith" in shown["todo"]
    assert not WRONG.search(shown["resolved"])


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_settings_packages_lists_it_and_says_so(stored, lang):
    from kazma_ui.advisory_words import advisory_rows

    [row] = advisory_rows(lang)
    assert row["package"] == PKG and row["fixed"] == "" and row["id"] == "PYSEC-2026-0001"
    _says_no_fix(row["state"], lang=lang)
    assert VERSION in row["state"] and "chromadb, langsmith" in row["meanwhile"]


def test_the_security_report_says_so():
    from kazma_core.security.hardening import _upgrade_note

    _says_no_fix(_upgrade_note(f"{PKG} {VERSION}", None, 1))
    assert "fixed in 3.13.1" in _upgrade_note(f"{PKG} {VERSION}", "3.13.1", 0)


def test_the_problem_report_lists_it_with_its_state(stored):
    from kazma_core.support import problem_report

    [line] = [ln for ln in problem_report._problems() if "PYSEC-2026-0001" in ln]
    _says_no_fix(line)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_guides_open_problems_check_says_so(stored, monkeypatch, lang):
    """The Kazma Guide's check lists open problems by title, worded as the
    Dashboard words them (``problems_api.word_problem``)."""
    from kazma_core.guide import answers, checks
    from kazma_core.guide.topics import topic
    from kazma_core.observability import open_problems

    monkeypatch.setattr(open_problems, "_SOURCES", (open_problems._advisories,))
    found = checks.run_check("open_problems", checks.CheckContext(language=lang))
    assert found.code == "OPEN_PROBLEMS", found
    whats_wrong = topic("problems.whats_wrong")
    line = answers.result_text(whats_wrong, found, lang)
    _says_no_fix(line, lang=lang)
    assert "PYSEC-2026-0001" in line and VERSION in line and "chromadb, langsmith" in line
    # Control: the title alone, as the Guide listed it before, says nothing of the fix.
    bare = checks.CheckResult("open_problems", "OPEN_PROBLEMS", "problem",
                              {"count": 1, "titles": [f"{PKG}: PYSEC-2026-0001"]})
    with pytest.raises(AssertionError):
        _says_no_fix(answers.result_text(whats_wrong, bare, lang), lang=lang)


def test_a_fixed_version_is_worded_as_one(monkeypatch):
    from kazma_ui.advisory_words import advisory_words

    words = advisory_words({"package": PKG, "version": VERSION, "fixed": "3.13.1"}, "en")
    assert "3.13.1" in words["state"] and words["meanwhile"] == ""


# ── watching: the day a fix is released ──────────────────────────────────


def test_the_day_a_fix_is_released_the_check_names_it(stored):
    sweep = advisory_watch.advisory_sweep(
        now=T0 + DAY + 1, audit=lambda: DependencyReport(total=1, vulnerabilities=[_vuln("999.0")]))
    assert sweep == "told" and len(stored) == 2
    assert "a fixed version is released" in stored[1] and "999.0" in stored[1]
    [adv] = advisory_watch.open_advisories()
    assert adv["fixed"] == "999.0" and adv["fix_released_at"] == T0 + DAY + 1
    # The next day: quiet, the release already named.
    assert advisory_watch.advisory_sweep(
        now=T0 + 2 * DAY + 2, audit=lambda: DependencyReport(total=1, vulnerabilities=[_vuln("999.0")])) == "quiet"


# ── what brings a package in, from the installed dependency graph ────────


class _Dist:
    def __init__(self, name: str, requires: list[str]) -> None:
        self.metadata = {"Name": name}
        self.requires = requires


def test_brought_by_reads_the_installed_graph(monkeypatch):
    dists = [_Dist("chromadb", ["orjson>=3.9"]), _Dist("langsmith", ["orjson; platform_python_implementation != 'PyPy'"]),
             _Dist("mypy", ['orjson; extra == "faster-cache"']), _Dist("kazma-core", ["httpx"])]
    monkeypatch.setattr(advisory_watch.metadata, "distributions", lambda: iter(dists))
    advisory_watch._brought_by.cache_clear()
    try:
        assert advisory_watch._brought_by("orjson") == (False, ("chromadb", "langsmith"))
        dists.append(_Dist("kazma-core", ["orjson"]))
        advisory_watch._brought_by.cache_clear()
        assert advisory_watch._brought_by("orjson") == (True, ("chromadb", "langsmith"))
    finally:
        advisory_watch._brought_by.cache_clear()


# ── the gate: every reader is one of the paths above ─────────────────────

#: Every product file that reads an advisory's fixed version or the stored
#: list, and the test above that checks what it says with no fix.
CHECKED = {
    "kazma-core/kazma_core/security/advisory_watch.py": "test_the_alert_says_no_fix_the_version_and_what_brings_it_in",
    "kazma-core/kazma_core/security/dependency_scanner.py": "test_an_osv_record_with_no_fixed_event_has_no_fixed_version",
    "kazma-core/kazma_core/security/hardening.py": "test_the_security_report_says_so",
    "kazma-core/kazma_core/observability/daily_digest.py": "test_the_stored_list_the_digest_reads_says_so",
    "kazma-core/kazma_core/observability/open_problems.py": "test_open_problems_and_the_dashboard_say_so",
    "kazma-ui/kazma_ui/advisory_words.py": "test_settings_packages_lists_it_and_says_so",
    "kazma-core/kazma_core/support/problem_report.py": "test_the_problem_report_lists_it_with_its_state",
    "kazma-core/kazma_core/guide/checks.py": "test_the_guides_open_problems_check_says_so",
}
#: What reads an advisory: the stored list, a fixed version, the report's
#: upgrade note, or the open problems (their importers; a definition is not
#: a reader, and documents.malware has an open_problems of its own).
_READS = re.compile(r"(?<!def )\bopen_advisories\(|\.fixed_version\b|(?<!def )\b_upgrade_note\("
                    r"|observability\.open_problems import\b[^\n]*\bopen_problems\b")
#: Files that read open problems for something other than their words.
_NOT_WORDING = {
    "kazma-core/kazma_core/observability/open_problems.py",  # defines it; checked above
    "kazma-ui/kazma_ui/problems_api.py",  # words them: word_problem's _word_advisory, checked above
}


def _readers(files: dict[str, str]) -> set[str]:
    return {path for path, text in files.items() if _READS.search(text)}


def _product_files() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "--", "*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    return {p: (ROOT / p).read_text(encoding="utf-8", errors="replace") for p in listed
            if p.startswith("kazma-") and "/tests/" not in p}


def test_every_reader_of_an_advisory_is_checked():
    unchecked = _readers(_product_files()) - set(CHECKED) - _NOT_WORDING
    assert not unchecked, (f"these read an advisory and nothing checks what they say when no release "
                           f"fixes it: {sorted(unchecked)}; add each to CHECKED with its test")
    for test in CHECKED.values():
        assert test in globals(), test


def test_negative_control_a_reader_the_gate_does_not_know_is_caught():
    planted = {"kazma-ui/kazma_ui/planted.py": "for adv in open_advisories():\n    say('fixed in', adv['fixed'])\n",
               "kazma-ui/kazma_ui/planted_too.py": "from kazma_core.observability.open_problems import open_problems\n",
               "kazma-core/kazma_core/own.py": "def open_problems() -> list:\n    return []\n"}
    assert _readers(planted) - set(CHECKED) - _NOT_WORDING == {"kazma-ui/kazma_ui/planted.py",
                                                                "kazma-ui/kazma_ui/planted_too.py"}


def test_negative_control_the_old_words_fail_the_check():
    old = "Open Settings → Packages to see the version that fixes it, then update Kazma."
    with pytest.raises(AssertionError):
        _says_no_fix(old)
