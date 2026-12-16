#!/usr/bin/env python
"""Which CI shard runs which test file.

CI's ``Tests`` job ran the whole suite on one 4-core runner (52 to 82 minutes)
and ``Playwright smoke`` every browser file one after another (34 minutes);
every other job takes 8 minutes or less. Both are now matrix shards
(``.github/workflows/ci.yml``), with an aggregate job that keeps the name
branch protection requires.

A file's shard depends only on its own path, the number of shards and the
committed table of measured durations (``scripts/ci_test_durations.json``):

* a file in the table goes where the greedy balance of the whole table puts it
  (longest first, each to the least loaded shard);
* a file that is not (a new one) goes to the shard its path's SHA-256 names.

So a shard can be computed for any file on any machine, adding or removing a
file moves no other file, and no file can be in two shards or in none. The
gate is ``tests/test_ci_shards.py``.

The table is refreshed from a CI run, whose shards upload what they measured::

    python scripts/ci_shards.py update <run id>      # needs gh
    python scripts/ci_shards.py show 12              # the balance it gives
    python scripts/ci_shards.py show 8 --kind e2e

and the browser shards are run through this file (one pytest process)::

    python scripts/ci_shards.py e2e --shard 2/8 tests/e2e/test_a.py ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TABLE = Path(__file__).resolve().parent / "ci_test_durations.json"

#: The two kinds of shard, and what one browser test may take. The browser
#: steps had 180 to 900 s each; the longest browser test takes about 50 s.
KINDS = ("unit", "e2e")
E2E_TEST_TIMEOUT = 600

#: Most shards of each kind, for a full run and a pull request's. Where the
#: table stops giving: a unit shard runs four processes, and at 12 shards the
#: longest takes 358 s while the longest file alone takes 354 (717 s at six);
#: a browser shard takes 586 s at eight, its longest file 528 (1,169 at four).
#: A full run starts about 50 jobs; GitHub's Team plan runs 60 at once.
MOST_SHARDS = {"unit": 12, "e2e": 8}


def load_table(kind: str, path: Path = TABLE) -> dict[str, float]:
    """The measured seconds of each file of *kind* (``unit`` or ``e2e``)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(name): float(seconds) for name, seconds in (data.get(kind) or {}).items()}


def balance(weights: dict[str, float], count: int) -> dict[str, int]:
    """Greedy balance: longest first, each to the least loaded of *count*
    bins; ties by path and by the lower bin, so the answer is one answer."""
    loads = [0.0] * count
    bins: dict[str, int] = {}
    for name in sorted(weights, key=lambda n: (-weights[n], n)):
        target = min(range(count), key=lambda i: (loads[i], i))
        bins[name] = target
        loads[target] += weights[name]
    return bins


def fallback_bin(name: str, count: int) -> int:
    """The bin of a file nobody has measured: a stable hash of its path."""
    return int.from_bytes(hashlib.sha256(name.encode("utf-8")).digest()[:8], "big") % count


def assign(files: Iterable[str], count: int, kind: str, table: dict[str, float] | None = None) -> list[list[str]]:
    """*files* (repository paths with ``/``) dealt to *count* shards, each in
    the order given."""
    if count < 1:
        raise ValueError("at least one shard")
    table = load_table(kind) if table is None else table
    bins = balance(table, count)
    shards: list[list[str]] = [[] for _ in range(count)]
    for name in files:
        shards[bins[name] if name in bins else fallback_bin(name, count)].append(name)
    return shards


def parse_shard(text: str) -> tuple[int, int]:
    """``K/N``, shards counted from 1."""
    try:
        which, count = (int(part) for part in text.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"not K/N: {text!r}") from None
    if not 1 <= which <= count:
        raise argparse.ArgumentTypeError(f"no shard {which} of {count}")
    return which, count


def durations_of(junit: Path) -> dict[str, float]:
    """Seconds per test file in a pytest ``xunit1`` report."""
    from xml.etree import ElementTree

    seconds: dict[str, float] = {}
    # The report is the one this run's own pytest wrote.
    for case in ElementTree.parse(junit).getroot().iter("testcase"):  # nosec B314 - our own pytest's report
        name = (case.get("file") or "").replace("\\", "/")
        if name:
            seconds[name] = seconds.get(name, 0.0) + float(case.get("time") or 0.0)
    return seconds


JUNIT_OPTIONS = ("-o", "junit_family=xunit1", "-o", "junit_duration_report=total")


def contained(path: Path) -> Path:
    """*path*, inside the repository or a temporary folder: what these scripts
    read and write by a path on their command line is there, or refused."""
    roots = [REPO, Path(tempfile.gettempdir())]
    if os.environ.get("RUNNER_TEMP"):
        roots.append(Path(os.environ["RUNNER_TEMP"]))
    full = Path(path).resolve()
    if not any(full.is_relative_to(root.resolve()) for root in roots):
        raise SystemExit(f"[ci-shards] refused: {full} is not inside the repository or a temporary folder")
    return full


def write_durations(path: Path, kind: str, seconds: dict[str, float]) -> None:
    path = contained(path)
    text = json.dumps({kind: {k: round(v, 2) for k, v in sorted(seconds.items())}}, indent=1)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def plan_shards(plan: dict, kind: str) -> list[int]:
    """Never schedule a sparse selected matrix with an empty partition."""
    files = plan[kind]
    count = MOST_SHARDS[kind]
    if files is not None:
        count = min(count, max(1, len(files)))
        while count > 1 and not all(assign(files, count, kind)):
            count -= 1
    return list(range(1, count + 1))


def describe(plan: dict) -> str:
    counts = [f"{kind}: {'all' if plan[kind] is None else len(plan[kind])} "
              f"({len(plan_shards(plan, kind))} shards)" for kind in KINDS]
    return "; ".join([plan["reason"], *counts, "specialists: " + (
        ", ".join(job for job, run in plan["jobs"].items() if run) or "none")])


def event_plan(event: str, payload: dict) -> dict:
    import prepush

    if event != "pull_request":
        return prepush.full_plan(event)
    pr = payload.get("pull_request") or {}
    if any(label["name"].casefold() == "full-ci" for label in pr.get("labels", [])):
        return prepush.full_plan("full-ci label")
    base = pr.get("base", {}).get("sha")
    if not base:
        return prepush.full_plan("no base commit")
    try:
        changed = prepush.changed_files(base)
    except (OSError, RuntimeError):
        return prepush.full_plan("base diff unavailable")
    return prepush.pr_plan(changed)


def publish_plan() -> int:
    """One compact JSON output, passed as data via env, never as shell source."""
    event = os.environ["GITHUB_EVENT_NAME"]
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    plan = event_plan(event, payload)
    plan["sha"] = os.environ["GITHUB_SHA"]
    for kind in KINDS:
        plan[kind + "_shards"] = plan_shards(plan, kind)
        plan[kind + "_empty"] = plan[kind] == []
    summary = describe(plan)
    print(summary)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as stream:
        print(summary, file=stream)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        print("selection=" + json.dumps(plan, separators=(",", ":")), file=stream)
    return 0


def selected_files(kind: str, shard: tuple[int, int], inventory: list[str]) -> list[str] | None:
    plan = json.loads(os.environ["CI_SELECTION"])
    files = plan[kind]
    if plan["sha"] != os.environ["GITHUB_SHA"]:
        raise ValueError("selection for another commit")
    if files is not None and (not isinstance(files, list) or files != sorted(set(files))
                              or not set(files).issubset(inventory)):
        raise ValueError("invalid selection")
    if kind == "unit" and files is not None:
        import prepush

        if not prepush.MANDATORY.issubset(files):
            raise ValueError("mandatory gates missing")
    numbers = plan_shards(plan, kind)
    if numbers != plan[kind + "_shards"] or len(numbers) != shard[1]:
        raise ValueError("wrong shard count")
    return files


def prepare_unit(shard: tuple[int, int], path: Path) -> int:
    files = selected_files("unit", shard, unit_files())
    if files is None:
        print("full")
    else:
        mine = assign(files, shard[1], "unit")[shard[0] - 1]
        if not mine:
            raise ValueError("empty unit partition")
        contained(path).write_text("".join(n + "\n" for n in mine), encoding="utf-8")
        print("affected")
    return 0


def run_e2e(shard: tuple[int, int], files: list[str], durations: Path | None, *, planned: bool = False) -> int:
    """Run this shard's browser files as one pytest process; its exit code."""
    missing = [name for name in files if not (REPO / name).is_file()]
    repeated = sorted({name for name in files if files.count(name) > 1})
    if missing or repeated:
        print(f"[ci-shards] files that do not exist: {missing}; named twice: {repeated}")
        return 2
    if planned:
        selected = selected_files("e2e", shard, files)
        if selected == []:
            print("[ci-shards] no affected Playwright smoke files")
            return 0
        if selected is not None:
            files = [name for name in files if name in selected]
    which, count = shard
    mine = assign(files, count, "e2e")[which - 1]
    print(f"[ci-shards] shard {which} of {count}: {len(mine)} of {len(files)} browser files", flush=True)
    if not mine:
        print("[ci-shards] this shard has no file: too many shards for the list")
        return 2
    with tempfile.TemporaryDirectory(prefix="kazma-e2e-shard-") as folder:
        report = Path(folder) / "junit.xml"
        code = subprocess.call([sys.executable, "-P", "-m", "pytest", *mine, "-q", f"--timeout={E2E_TEST_TIMEOUT}",
                                f"--junitxml={report}", *JUNIT_OPTIONS], cwd=str(REPO))
        if durations is not None and report.is_file():
            write_durations(durations, "e2e", durations_of(report))
    return code


def unit_files() -> list[str]:
    """The files the Tests shards run: exactly what ``fast_test.py`` collects."""
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.append(str(Path(__file__).resolve().parent))
    import fast_test

    return [f.relative_to(REPO).as_posix() for f in fast_test.discover_test_files()]


def e2e_files() -> list[str]:
    return sorted(f.relative_to(REPO).as_posix() for f in (REPO / "tests" / "e2e").glob("test_*.py"))


def update(run_id: int) -> int:
    """Merge the durations a CI run's shards uploaded into the table."""
    with tempfile.TemporaryDirectory(prefix="kazma-durations-") as folder:
        done = subprocess.run(["gh", "run", "download", str(run_id), "--pattern", "test-durations-*", "--dir", folder],
                              cwd=str(REPO))
        if done.returncode:
            return done.returncode
        data = json.loads(TABLE.read_text(encoding="utf-8"))
        measured: dict[str, dict[str, float]] = {kind: {} for kind in KINDS}
        for path in sorted(Path(folder).rglob("*.json")):
            for kind, seconds in json.loads(path.read_text(encoding="utf-8")).items():
                if kind in measured:
                    measured[kind].update({str(k): float(v) for k, v in seconds.items()})
    current = {"unit": set(unit_files()), "e2e": set(e2e_files())}
    for kind in KINDS:
        merged = {**(data.get(kind) or {}), **{k: max(v, 0.1) for k, v in measured[kind].items()}}
        # A file that is gone leaves the table here, and only here.
        data[kind] = {k: round(float(v), 1) for k, v in sorted(merged.items()) if k in current[kind]}
        print(f"[ci-shards] {kind}: {len(measured[kind])} measured, {len(data[kind])} in the table")
    data["measured"] = f"CI run {run_id}"
    TABLE.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return 0


def show(count: int, kind: str) -> int:
    files = unit_files() if kind == "unit" else e2e_files()
    table = load_table(kind)
    for n, names in enumerate(assign(files, count, kind, table), 1):
        seconds = sum(table.get(name, 0.0) for name in names)
        fresh = sum(1 for name in names if name not in table)
        print(f"shard {n}/{count}: {len(names)} files, {seconds:.0f} s measured, {fresh} not measured yet")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="publish the CI plan for this event")
    unit = sub.add_parser("unit", help="prepare the selected partition for fast_test")
    unit.add_argument("--shard", type=parse_shard, required=True)
    unit.add_argument("--out", type=Path, required=True)
    run = sub.add_parser("e2e", help="run this shard of the browser files named")
    run.add_argument("--shard", type=parse_shard, required=True)
    run.add_argument("--durations-json", type=Path, default=None)
    run.add_argument("--planned", action="store_true")
    run.add_argument("files", nargs="+")
    up = sub.add_parser("update", help="refresh the durations table from a CI run")
    up.add_argument("run_id", type=int)
    listing = sub.add_parser("show", help="the balance the table gives")
    listing.add_argument("count", type=int)
    listing.add_argument("--kind", choices=KINDS, default="unit")
    args = ap.parse_args(argv)
    if args.command == "plan":
        return publish_plan()
    if args.command == "unit":
        return prepare_unit(args.shard, args.out)
    if args.command == "e2e":
        return run_e2e(args.shard, args.files, args.durations_json, planned=args.planned)
    if args.command == "update":
        return update(args.run_id)
    return show(args.count, args.kind)


if __name__ == "__main__":
    raise SystemExit(main())
