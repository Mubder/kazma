"""Compile pending entries and refresh the repository snapshot on a branch from main."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from datetime import date
from pathlib import Path
import tempfile
from tempfile import TemporaryDirectory

if __package__:
    from . import generate_metrics as metrics
    from . import light_version_bump as release
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import generate_metrics as metrics
    import light_version_bump as release

ROOT = Path(__file__).resolve().parents[1]
LOG = "CHANGELOG.md"
PENDING = "changelog.d"
COMMAND = "python scripts/refresh_repository.py"
GUIDANCE = "Do not edit CHANGELOG.md directly. Add changelog.d/<short-slug>.md as described in CONTRIBUTING.md."
AREAS = {"Memory", "Chat", "Chat apps", "Spaces", "Documents", "Research", "Swarm",
         "Security", "Install", "Web UI", "Developer"}
MONTHS = "January February March April May June July August September October November December".split()
HEADING = re.compile(r"## \S.* \((\d{4}-\d{2}-\d{2})\)")


def parse_entry(name: str, text: str) -> tuple[date, str]:
    lines = text.strip("\n").splitlines()
    if not re.fullmatch(r"changelog\.d/[a-z0-9]+(?:-[a-z0-9]+)*\.md", name):
        raise ValueError(f"Invalid fragment path {name!r}. {GUIDANCE}")
    heading = HEADING.fullmatch(lines[0]) if lines else None
    if not heading or len(lines) < 3 or any(
        re.match(r"^ {0,3}#{1,2}(?:\s|$)", line) or month_key(line) for line in lines[1:]
    ):
        raise ValueError(f"{name}: expected one '## What changed (YYYY-MM-DD)' heading and details")
    summary, *details = [line for line in lines[1:] if line.strip()] or [""]
    area, _, sentence = summary.partition("** · ")
    if not area.startswith("**") or area[2:] not in AREAS or not sentence.strip() or not details:
        raise ValueError(f"{name}: expected '**Area** · One sentence.' then details (see CONTRIBUTING.md)")
    try:
        return date.fromisoformat(heading[1]), lines[0]
    except ValueError as exc:
        raise ValueError(f"{name}: invalid date {heading[1]}") from exc


def month_key(line: str) -> tuple[int, int] | None:
    divider = re.fullmatch(r"\*\*([A-Za-z]+) (\d{4})\*\*", line)
    if divider and divider[1] in MONTHS:
        return int(divider[2]), MONTHS.index(divider[1]) + 1
    return None


def compile_entries(body: str, fragments: dict[str, str]) -> str:
    """Insert entries without reformatting any old section or release preamble."""
    if not body.startswith("# CHANGELOG\n"):
        raise ValueError("Missing CHANGELOG.md title")
    seen = set()
    for line in body.splitlines():
        if line.startswith("## "):
            if line in seen:
                raise ValueError(f"Repeated changelog heading: {line}")
            seen.add(line)
    groups: dict[tuple[int, int], list[tuple[date, str]]] = {}
    for name, text in sorted(fragments.items()):
        day, heading = parse_entry(name, text)
        if heading in seen:
            raise ValueError(f"{name}: repeated changelog heading: {heading}")
        seen.add(heading)
        groups.setdefault((day.year, day.month), []).append((day, text.strip() + "\n\n"))

    lines = body.splitlines(keepends=True)
    for key, entries in sorted(groups.items(), reverse=True):
        year, month = key
        pos = next((i for i, line in enumerate(lines)
                    if (other := month_key(line.rstrip("\n"))) and other <= key), len(lines))
        divider = f"**{MONTHS[month - 1]} {year}**"
        if pos == len(lines) or lines[pos].rstrip("\n") != divider:
            if pos and lines[pos - 1].strip():
                lines.insert(pos, "\n" if lines[pos - 1].endswith("\n") else "\n\n")
                pos += 1
            lines.insert(pos, divider + "\n\n")
        pos += 1
        for day, text in sorted(entries, key=lambda item: item[0], reverse=True):
            while pos < len(lines):
                line = lines[pos].rstrip("\n")
                heading = HEADING.fullmatch(line)
                if month_key(line) or (heading and heading[1] <= day.isoformat()):
                    break
                pos += 1
            lines.insert(pos, text)
            pos += 1
    return "".join(lines)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8")


#: A ref given on the command line: never one that git could read as an option.
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/~^-]{0,199}")
_SHA = re.compile(r"[0-9a-f]{40}")


def commit(ref: str) -> str:
    """The full SHA of commit *ref*; refused unless it has a ref's shape."""
    if not _REF.fullmatch(ref):
        raise ValueError(f"not a git ref: {ref[:80]!r}")
    sha = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()
    if not _SHA.fullmatch(sha):
        raise ValueError(f"not a commit: {ref[:80]!r}")
    return sha


def metrics_file(path: Path) -> Path:
    """The fresh METRICS.md to compare with: an existing file in this checkout
    or a temporary folder (RUNNER_TEMP in CI); any other path is refused."""
    resolved = path.resolve(strict=True)
    bases = [ROOT.resolve(), Path(tempfile.gettempdir()).resolve()]
    if os.environ.get("RUNNER_TEMP"):
        bases.append(Path(os.environ["RUNNER_TEMP"]).resolve())
    if not resolved.is_file() or not any(resolved.is_relative_to(base) for base in bases):
        raise ValueError(f"not a metrics file in the checkout or a temporary folder: {path}")
    return resolved


def fragments_at(ref: str) -> dict[str, str]:
    result = {}
    for item in git("ls-tree", "-rz", ref, "--", PENDING).split("\0"):
        if item:
            meta, name = item.split("\t", 1)
            if not meta.startswith("100644 "):
                raise ValueError(f"{name!r} must be a regular Markdown file. {GUIDANCE}")
            result[name] = git("show", f"{ref}:{name}")
    return result


def is_release(base: str, head: str, before: str, after: str) -> bool:
    match = re.search(r"^## v(\d+\.\d+\.\d+) \((\d{4}-\d{2}-\d{2})\)$", after, re.M)
    if not match:
        return False
    public, stamp = match.groups()
    old = tomllib.loads(git("show", f"{base}:pyproject.toml"))["project"]["version"]
    new = tomllib.loads(git("show", f"{head}:pyproject.toml"))["project"]["version"]
    if public != new or f"  version: {public}" not in git("show", f"{head}:kazma.yaml").splitlines():
        return False
    for level in ("patch", "minor", "major"):
        if release.format_public(*release.bump_triplet(*release.parse_base(old), level)) == public:
            for full in (public, f"{public}+g{git('rev-parse', '--short=7', base).strip()}"):
                if after == release.release_text(before, public, full, level, date.fromisoformat(stamp)):
                    return True
    return False


def check_pr(target: str, head: str) -> None:
    """Check the contributor's diff, independent of branch names or merge commits."""
    target, head = commit(target), commit(head)
    base = git("merge-base", target, head).strip()
    old, new = fragments_at(base), fragments_at(head)
    before = git("show", f"{base}:{LOG}")
    if not git("ls-tree", head, "--", LOG).startswith("100644 "):
        raise ValueError(GUIDANCE)
    after = git("show", f"{head}:{LOG}")
    if before == after:
        if not old.items() <= new.items():
            raise ValueError(f"Pending entries can only be removed by {COMMAND}. {GUIDANCE}")
        compile_entries(after, new)
        return
    if old and not new and after == compile_entries(before, old):
        return
    if old == new and is_release(base, head, before, after):
        return
    raise ValueError(GUIDANCE)


def published() -> tuple[dict, str]:
    receipt = json.loads((ROOT / metrics.COLLECTION_RECEIPT).read_text(encoding="utf-8"))
    if (receipt["schema_version"] != 1 or type(receipt["collected_tests"]) is not int
            or receipt["collected_tests"] <= 0 or receipt["input_sha256"] != metrics.collection_fingerprint()):
        raise ValueError("Collection receipt does not match current inputs")
    snapshot = metrics.snapshot_metrics(metrics.METRICS_FILE.read_text(encoding="utf-8"))
    if snapshot["tests"]["collected"] != receipt["collected_tests"]:
        raise ValueError("METRICS.md and the collection receipt disagree")
    readme = metrics.README_FILE.read_text(encoding="utf-8")
    problems = metrics.published_problems(snapshot, readme)
    if problems:
        raise ValueError("\n".join(problems))
    return snapshot, readme


def verify(fresh: Path) -> None:
    """Use the successful website collection for this exact main checkout."""
    if fragments_at("HEAD"):
        raise ValueError("Changelog fragments are waiting")
    snapshot, readme = published()
    live = metrics.snapshot_metrics(metrics_file(fresh).read_text(encoding="utf-8"))
    problems = metrics.check_readme(live, readme)
    # Commits are a lower bound. Collection varies across OS/dependency sets.
    # All other published figures must be exactly reproducible.
    expected, actual = metrics.readme_values(live), metrics.readme_values(snapshot)
    problems.extend(f"README {key} is out of date" for key in expected
                    if key not in ("commits", "tests") and expected[key] != actual[key])
    if problems:
        raise ValueError("\n".join(problems))


def refreshed_days_ago() -> float | None:
    """Days since a commit last refreshed the published figures; None if none did."""
    stamp = git("log", "-1", "--format=%ct", "--", metrics.COLLECTION_RECEIPT).strip()
    return (time.time() - int(stamp)) / 86400 if stamp else None


def verify_with_grace(fresh: Path, grace_days: float) -> None:
    """A refresh is due, not urgent, until the last one is *grace_days* old."""
    try:
        verify(fresh)
    except ValueError as exc:
        age = refreshed_days_ago() if grace_days > 0 else None
        if age is None or age > grace_days:
            raise
        note = str(exc).replace("\n", "%0A")
        print(f"::notice title=Repository refresh due::{note}%0ALast refresh {age:.1f} days ago. "
              f"Run {COMMAND} on a branch from main within {grace_days:g} days.")


def refresh() -> None:
    pending = fragments_at("HEAD")
    log = ROOT / LOG
    before = log.read_text(encoding="utf-8")
    compiled = compile_entries(before, pending)
    if git("diff", "--name-only", "HEAD", "--", LOG, PENDING):
        raise ValueError("Commit pending changelog edits before refreshing")
    if metrics.main(["--write", "--require-collected"]):
        raise ValueError("Metrics generation failed")
    published()
    if pending:
        if pending != fragments_at("HEAD") or git("diff", "--name-only", "HEAD", "--", LOG, PENDING):
            raise ValueError("Changelog changed during collection")
        # Publish the full changelog before deleting any of its inputs.
        with TemporaryDirectory(dir=ROOT) as directory:
            replacement = Path(directory) / LOG
            replacement.write_text(compiled, encoding="utf-8")
            replacement.replace(log)
        for name in pending:
            (ROOT / name).unlink()
            print(f"compiled {name} into {LOG}")
    print(git("diff", "--stat", "HEAD", "--", LOG, PENDING, "README.md", "METRICS.md",
              metrics.COLLECTION_RECEIPT).strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-pr", nargs=2, metavar=("BASE", "HEAD"))
    mode.add_argument("--verify", type=Path, metavar="FRESH_METRICS_MD")
    parser.add_argument("--grace-days", type=float, default=0,
                        help="with --verify: only a note until the last refresh is this many days old")
    args = parser.parse_args(argv)
    try:
        if args.check_pr:
            check_pr(*args.check_pr)
        elif args.verify:
            verify_with_grace(args.verify, args.grace_days)
        else:
            refresh()
    except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        message = str(exc)
        if args.check_pr and GUIDANCE not in message:
            message += f"\n{GUIDANCE}"
        if args.verify:
            message += f"\nRun {COMMAND} on a branch from main and open a refresh PR."
        print(f"error: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
