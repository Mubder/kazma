"""SonarCloud decisions that live in the repo, not only in SonarCloud.

2026-12-17: the SonarCloud project was created again and every decision made
on 2026-12-14 was lost, so the issue count jumped from 0 to 1,107. The
decisions now live in ``scripts/sonar_decisions.jsonl`` (one line per
decision: rule, file, hash, decision, reason, decided - no SonarCloud issue
keys, which change whenever a project is recreated). This script is the
keeper:

``check``
    First reads the project itself (``components/show``): a missing or
    never-analysed project is an unreadable SonarCloud, not zero issues.
    Then it reads the open issues from SonarCloud's public API (no token)
    and prints three numbers: open, already decided, not decided. A
    decision applies only when rule, file and the issue's hash all match,
    so changed code is judged again. Exits 1 if any open issue is not
    decided, or if decided issues are open again (their marks were lost,
    or ``restore`` has not run). Exits 2 when SonarCloud cannot be read
    completely - it never reports counts for a read that did not happen,
    and a page with no total or an empty page before the total is reached
    is a failed read, not a complete one.

``restore``
    Prints what it would mark and changes nothing. Only ``restore --apply``
    writes, and it writes through the ``sonar api`` command (found with
    ``shutil.which``, each call timed out), so no token is ever read,
    printed or stored here. One ``bulk_change`` call per issue sets the
    mark and adds the reason as its comment, so a mark is never left
    without its reason; a call counts as success only on exit code 0 and a
    JSON reply with ``"success": 1`` and no failures. A reason holding an
    email address or a ``C:\\Users\\...`` path is refused unsent (the
    vendor proxy example ``user:pass@`` is allowed). It stops after 5
    consecutive failures, and is safe to run again: marked issues leave
    the open set, so a second run marks nothing.

The hash matched on is the ``hash`` field SonarCloud sends with every
issue, never a hash recomputed from the local file: the working tree's
line breaks are not SonarCloud's (``splitlines()`` also splits on other
separators, which read the wrong line in app.py and reported two live
decisions as drifted when SonarCloud's own hash matched the saved one).

Usage::

    python scripts/sonar_decisions.py check
    python scripts/sonar_decisions.py restore          # dry run
    python scripts/sonar_decisions.py restore --apply  # via `sonar api`
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

PROJECT = "KazmaAI_kazma"
API_URL = "https://sonarcloud.io/api/issues/search"
COMPONENTS_URL = "https://sonarcloud.io/api/components/show"
PAGE_SIZE = 500
MAX_CONSECUTIVE_FAILURES = 5
#: How a recorded decision is spelled to SonarCloud's bulk_change endpoint.
TRANSITIONS = {"FALSE_POSITIVE": "falsepositive", "ACCEPTED": "accept"}
#: An email address in a reason (comments are public). The vendor proxy
#: example ``user:pass@`` is scrubbed before this runs, so it never matches.
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_LOCAL_USER_PATH = re.compile(r"[A-Za-z]:[\\/]Users[\\/]", re.IGNORECASE)

DEFAULT_DECISIONS = Path(__file__).resolve().parent / "sonar_decisions.jsonl"


class SonarUnavailable(Exception):
    """The open issues could not be read; no count from this run is known."""


def load_decisions(path: Path) -> dict[tuple[str, str, str], dict]:
    """Decisions by (rule, file, hash).

    The same line text can repeat in a file, so duplicate triples exist in
    the restored set; the first decision wins. Two different decisions for
    one triple is a corrupt file and is refused rather than guessed at.
    """
    decisions: dict[tuple[str, str, str], dict] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        row = json.loads(raw)
        key = (row["rule"], row["file"], row["hash"])
        held = decisions.get(key)
        if held is not None and held["decision"] != row["decision"]:
            raise ValueError(f"{path}:{number}: conflicting decisions for {key}")
        decisions.setdefault(key, row)
    return decisions


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed API host
        return json.loads(response.read().decode("utf-8"))


def _verify_project(project: str, fetch_json: Callable[[str], dict]) -> None:
    """The project exists and has been analysed. Raises SonarUnavailable.

    A search for an unknown project answers an empty list, indistinguishable
    from a project with no open issues - which is why the count must never
    be read before the project itself has answered.
    """
    url = f"{COMPONENTS_URL}?{urllib.parse.urlencode({'component': project})}"
    try:
        data = fetch_json(url)
    except Exception as exc:
        raise SonarUnavailable(f"project {project} could not be read: {exc}") from exc
    component = data.get("component") if isinstance(data, dict) else None
    if not isinstance(component, dict) or not component.get("analysisDate"):
        raise SonarUnavailable(f"project {project} is missing or has no analysisDate")


def fetch_open_issues(
    project: str = PROJECT,
    *,
    opener: Callable[[str], dict] | None = None,
    page_size: int = PAGE_SIZE,
) -> list[dict]:
    """Every open issue on *project*, page by page. Raises SonarUnavailable."""
    fetch = opener or _get_json
    _verify_project(project, fetch)
    issues: list[dict] = []
    page = 1
    while True:
        query = urllib.parse.urlencode(
            {"componentKeys": project, "resolved": "false", "p": page, "ps": page_size}
        )
        try:
            data = fetch(f"{API_URL}?{query}")
        except Exception as exc:  # the network, DNS, HTTP, a bad body: all unread
            raise SonarUnavailable(f"page {page}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
            raise SonarUnavailable(f"page {page}: the reply held no issues list")
        total = data.get("total")
        if not isinstance(total, int):
            total = (data.get("paging") or {}).get("total")
        if not isinstance(total, int):
            raise SonarUnavailable(f"page {page}: the reply held no total; a partial read is not a count")
        issues.extend(data["issues"])
        if len(issues) >= total:
            return issues
        if not data["issues"]:
            raise SonarUnavailable(
                f"page {page}: empty page with {len(issues)} of {total} issues read")
        page += 1


def issue_location(issue: dict, project: str = PROJECT) -> tuple[str, str, int | None]:
    """(rule, file, line) for one API issue; the line may be None (file-level)."""
    component = str(issue.get("component") or "")
    prefix = f"{project}:"
    file = component[len(prefix):] if component.startswith(prefix) else component.split(":", 1)[-1]
    start = (issue.get("textRange") or {}).get("startLine")
    return str(issue.get("rule") or ""), file, start if isinstance(start, int) else None


def matching_decision(
    issue: dict, decisions: dict[tuple[str, str, str], dict]
) -> dict | None:
    """The recorded decision for *issue*, only on a full rule+file+hash match.

    The hash is SonarCloud's own, sent with the issue - never recomputed
    from the local file, whose line breaks are not SonarCloud's.
    """
    rule, file, _number = issue_location(issue)
    issue_hash = issue.get("hash")
    if not isinstance(issue_hash, str) or not issue_hash:
        return None
    return decisions.get((rule, file, issue_hash))


def _classify(issues, decisions):
    matched, unmatched = [], []
    for issue in issues:
        decision = matching_decision(issue, decisions)
        (matched if decision is not None else unmatched).append((issue, decision))
    return matched, unmatched


def run_check(*, fetch, decisions, out) -> int:
    matched, unmatched = _classify(fetch(), decisions)
    print(f"open: {len(matched) + len(unmatched)}", file=out)
    print(f"already decided: {len(matched)}", file=out)
    print(f"not decided: {len(unmatched)}", file=out)
    for issue, _ in unmatched:
        rule, file, number = issue_location(issue)
        print(f"  not decided: {issue.get('key')} {rule} {file}:{number}", file=out)
    if matched:
        print("decided issues are open again: their SonarCloud marks were lost "
              "or restore has not run", file=out)
    return 1 if matched or unmatched else 0


# The one place that knows the `sonar api` argv shape. --apply shells out to
# it, so this script never reads, prints or stores a token. One bulk_change
# call sets the mark and adds the reason as its comment together, so a mark
# is never left without its reason (the form in use successfully on
# 2026-12-19).
def bulk_change_argv(issue_key: str, decision: str, reason: str) -> list[str]:
    body = json.dumps({
        "issues": issue_key,
        "do_transition": TRANSITIONS[decision],
        "comment": reason,
        "sendNotifications": "false",
    })
    return ["sonar", "api", "post", "/api/issues/bulk_change", "--data", body]


def private_detail(reason: str) -> bool:
    """An email address or a local user path in *reason* (comments are public).

    The vendor proxy example ``user:pass@`` is allowed: it is scrubbed
    before the email scan, so the two proxy reasons that carry it can send.
    """
    scrubbed = reason.replace("user:pass@", "")
    return bool(_EMAIL.search(scrubbed) or _LOCAL_USER_PATH.search(reason))


def _apply_succeeded(returncode: int, stdout: str) -> bool:
    """Exit 0 alone is not success: the reply must say ``"success": 1``
    and carry no failures."""
    if returncode != 0:
        return False
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(data, dict) and data.get("success") == 1 and not data.get("failures")


def default_apply_runner(argv: list[str]) -> tuple[int, str]:
    """(returncode, stdout) for one ``sonar api`` call, timed out. Its output
    is UTF-8 on every system; read in Windows' own code page, one character
    it lacks loses the whole reply, and a mark that worked counts as failed."""
    command = [shutil.which(argv[0]) or argv[0], *argv[1:]]
    try:
        done = subprocess.run(command, check=False, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=60)  # noqa: S603 - fixed argv, no shell
        return done.returncode, done.stdout or ""
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""


def run_restore(*, apply, fetch, decisions, runner, out, sonar_available=None) -> int:
    if apply and sonar_available is None:
        sonar_available = shutil.which("sonar") is not None
    if apply and not sonar_available:
        print("the sonar command is not installed (shutil.which found nothing); "
              "nothing was marked", file=out)
        return 2
    matched, unmatched = _classify(fetch(), decisions)
    marked = failures = consecutive = 0

    def _failed(key: str, what: str) -> bool:
        """Count one failure; True when the run must stop."""
        nonlocal failures, consecutive
        failures += 1
        consecutive += 1
        print(f"{what} ({consecutive} in a row): {key}", file=out)
        if consecutive >= MAX_CONSECUTIVE_FAILURES:
            print(f"stopping after {MAX_CONSECUTIVE_FAILURES} consecutive failures", file=out)
            return True
        return False

    for issue, decision in matched:
        key = str(issue.get("key") or "")
        rule, file, number = issue_location(issue)
        if apply and private_detail(decision["reason"]):
            if _failed(key, "refusing to send: the reason holds a private detail"):
                break
            continue
        verb = "marking" if apply else "would mark"
        print(f"{verb}: {key} {rule} {file}:{number} -> {decision['decision']}", file=out)
        if not apply:
            marked += 1
            continue
        returncode, stdout = runner(
            bulk_change_argv(key, decision["decision"], decision["reason"]))
        if _apply_succeeded(returncode, stdout):
            marked += 1
            consecutive = 0
            continue
        if _failed(key, "FAILED"):
            break
    print(f"matched: {len(matched)}, not decided: {len(unmatched)}, "
          f"{'marked' if apply else 'would mark'}: {marked}, failures: {failures}", file=out)
    return 1 if failures else 0


def main(argv: list[str] | None = None, *, fetch=None, runner=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--decisions", type=Path, default=DEFAULT_DECISIONS)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="count open, decided and undecided issues; exit 1 unless all decided marks are in place")
    restore = sub.add_parser("restore", help="print what --apply would mark (dry run unless --apply)")
    restore.add_argument("--apply", action="store_true", help="write through the sonar api command")
    args = parser.parse_args(argv)

    try:
        decisions = load_decisions(args.decisions)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"the decisions file cannot be read: {exc}", file=sys.stderr)
        return 2
    fetch = fetch or (lambda: fetch_open_issues(args.project))
    try:
        if args.cmd == "check":
            return run_check(fetch=fetch, decisions=decisions, out=sys.stdout)
        return run_restore(apply=args.apply, fetch=fetch, decisions=decisions,
                           runner=runner or default_apply_runner, out=sys.stdout)
    except SonarUnavailable as exc:
        print(f"SonarCloud could not be read: {exc}", file=sys.stderr)
        print("no counts are reported for a read that did not happen", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
