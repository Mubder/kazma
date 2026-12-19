"""SonarCloud decisions that live in the repo, not only in SonarCloud.

2026-12-17: the SonarCloud project was created again and every decision made
on 2026-12-14 was lost, so the issue count jumped from 0 to 1,107. The
decisions now live in ``scripts/sonar_decisions.jsonl`` (one line per
decision: rule, file, hash, decision, reason, decided - no SonarCloud issue
keys, which change whenever a project is recreated). This script is the
keeper:

``check``
    Reads the open issues from SonarCloud's public API (no token) and prints
    three numbers: open, already decided, not decided. A decision applies
    only when rule, file and the line's hash all match, so changed code is
    judged again. Exits 1 if any open issue is not decided, or if decided
    issues are open again (their marks were lost, or ``restore`` has not
    run). Exits 2 when SonarCloud cannot be read - it never reports zero
    counts for a read that did not happen.

``restore``
    Prints what it would mark and changes nothing. Only ``restore --apply``
    writes, and it writes through the ``sonar api`` command, so no token is
    ever read, printed or stored here. It skips issues already marked,
    stops after 5 consecutive failures, and is safe to run again: marked
    issues leave the open set, so a second run marks nothing.

The hash is md5 of the flagged line with all whitespace removed - the same
shape the 2026-12-14 decisions were recorded with (measured: 1,096 of the
1,099 restored hashes match their line in the tree the plan was built
against; the other 3 match an identical line elsewhere in the same file).

Usage::

    python scripts/sonar_decisions.py check
    python scripts/sonar_decisions.py restore          # dry run
    python scripts/sonar_decisions.py restore --apply  # via `sonar api`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

PROJECT = "KazmaAI_kazma"
API_URL = "https://sonarcloud.io/api/issues/search"
PAGE_SIZE = 500
MAX_CONSECUTIVE_FAILURES = 5
#: How a recorded decision is spelled to SonarCloud's transition endpoint.
TRANSITIONS = {"FALSE_POSITIVE": "falsepositive", "ACCEPTED": "wontfix"}
#: Resolutions that mean an issue already carries its mark.
MARKED_RESOLUTIONS = {"FALSE_POSITIVE", "WONTFIX"}

REPO = Path(__file__).resolve().parents[1]
DEFAULT_DECISIONS = Path(__file__).resolve().parent / "sonar_decisions.jsonl"


class SonarUnavailable(Exception):
    """The open issues could not be read; no count from this run is known."""


def line_hash(text: str) -> str:
    """md5 of *text* with every whitespace character removed.

    A fingerprint for matching a recorded decision, not a security digest.
    """
    return hashlib.md5("".join(text.split()).encode("utf-8"), usedforsecurity=False).hexdigest()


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


class LineReader:
    """Flagged lines from the working tree, one read per file."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._cache: dict[str, list[str]] = {}

    def line(self, file: str, number: int) -> str | None:
        lines = self._cache.get(file)
        if lines is None:
            try:
                lines = (self._root / file).read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                return None
            self._cache[file] = lines
        return lines[number - 1] if 1 <= number <= len(lines) else None


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed API host
        return json.loads(response.read().decode("utf-8"))


def fetch_open_issues(
    project: str = PROJECT,
    *,
    opener: Callable[[str], dict] | None = None,
    page_size: int = PAGE_SIZE,
) -> list[dict]:
    """Every open issue on *project*, page by page. Raises SonarUnavailable."""
    fetch = opener or _get_json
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
        issues.extend(data["issues"])
        total = data.get("total")
        if not isinstance(total, int):
            total = (data.get("paging") or {}).get("total")
        if not isinstance(total, int) or len(issues) >= total or not data["issues"]:
            return issues
        page += 1


def issue_location(issue: dict, project: str = PROJECT) -> tuple[str, str, int | None]:
    """(rule, file, line) for one API issue; the line may be None (file-level)."""
    component = str(issue.get("component") or "")
    prefix = f"{project}:"
    file = component[len(prefix):] if component.startswith(prefix) else component.split(":", 1)[-1]
    start = (issue.get("textRange") or {}).get("startLine")
    return str(issue.get("rule") or ""), file, start if isinstance(start, int) else None


def matching_decision(
    issue: dict, decisions: dict[tuple[str, str, str], dict], lines: LineReader
) -> dict | None:
    """The recorded decision for *issue*, only on a full rule+file+hash match."""
    rule, file, number = issue_location(issue)
    if number is None:
        return None
    text = lines.line(file, number)
    if text is None:
        return None
    return decisions.get((rule, file, line_hash(text)))


def _already_marked(issue: dict) -> bool:
    return str(issue.get("resolution") or "").upper() in MARKED_RESOLUTIONS


def _classify(issues, decisions, lines):
    matched, unmatched = [], []
    for issue in issues:
        decision = matching_decision(issue, decisions, lines)
        (matched if decision is not None else unmatched).append((issue, decision))
    return matched, unmatched


def run_check(*, fetch, decisions, lines, out) -> int:
    matched, unmatched = _classify(fetch(), decisions, lines)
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
# it, so this script never reads, prints or stores a token. The owner
# confirms the shape against their installed sonar before the first --apply.
def default_apply_runner(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, check=False).returncode == 0  # noqa: S603 - fixed argv, no shell
    except OSError:
        return False


def transition_argv(issue_key: str, decision: str) -> list[str]:
    return ["sonar", "api", "POST", "/api/issues/do_transition",
            f"issue={issue_key}", f"transition={TRANSITIONS[decision]}"]


def comment_argv(issue_key: str, reason: str) -> list[str]:
    return ["sonar", "api", "POST", "/api/issues/add_comment",
            f"issue={issue_key}", f"text={reason}"]


def run_restore(*, apply, fetch, decisions, lines, runner, out) -> int:
    matched, unmatched = _classify(fetch(), decisions, lines)
    marked = skipped = failures = consecutive = 0
    for issue, decision in matched:
        key = str(issue.get("key") or "")
        rule, file, number = issue_location(issue)
        if _already_marked(issue):
            skipped += 1
            print(f"already marked, skipping: {key} {rule} {file}:{number}", file=out)
            continue
        verb = "marking" if apply else "would mark"
        print(f"{verb}: {key} {rule} {file}:{number} -> {decision['decision']}", file=out)
        if not apply:
            marked += 1
            continue
        ok = runner(transition_argv(key, decision["decision"])) and runner(
            comment_argv(key, decision["reason"]))
        if ok:
            marked += 1
            consecutive = 0
            continue
        failures += 1
        consecutive += 1
        print(f"FAILED ({consecutive} in a row): {key}", file=out)
        if consecutive >= MAX_CONSECUTIVE_FAILURES:
            print(f"stopping after {MAX_CONSECUTIVE_FAILURES} consecutive failures", file=out)
            break
    print(f"matched: {len(matched)}, not decided: {len(unmatched)}, "
          f"already marked skipped: {skipped}, "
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
    lines = LineReader(REPO)
    fetch = fetch or (lambda: fetch_open_issues(args.project))
    try:
        if args.cmd == "check":
            return run_check(fetch=fetch, decisions=decisions, lines=lines, out=sys.stdout)
        return run_restore(apply=args.apply, fetch=fetch, decisions=decisions, lines=lines,
                           runner=runner or default_apply_runner, out=sys.stdout)
    except SonarUnavailable as exc:
        print(f"SonarCloud could not be read: {exc}", file=sys.stderr)
        print("no counts are reported for a read that did not happen", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
