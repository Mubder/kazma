#!/usr/bin/env python
"""Tier 2 runs affected tests and CI's blocking Ruff check before handoff.

Use --only to select tests, linux, browser, ruff, bandit or readme.
Linux runs the PR unit plan on Docker Desktop. --whole runs the entire Linux suite.
Browser runs nearby files unless --all-browsers is explicit.
Each part logs under .pytest-tmp/prepush/.
Quiet (2026-12-02, the owner: "any pre-push and tests should be performed
with less pc resources"). The machine's one setting -- the MAIN checkout's
``.kazma/fast_test.json``, read through ``fast_test``'s own functions, so a
worktree obeys it too -- or ``--cores N`` holds the whole run to C cores
(``--cores 0``: every core, whatever the setting says). This process, and so
every pytest, server and browser it starts, is held to ``max(2, C // 2)``
of them (its CPU affinity); the Linux container gets the rest as its
``--cpus`` (at least one). A part runs no more processes than its cores, and
the budgets that assume the whole machine grow as ``fast_test``'s do
(``fast_test.budget_factor``). With no setting, or outside its hours,
nothing changes. See :class:`Quiet`.

Examples::

    python scripts/prepush.py
    python scripts/prepush.py --only tests,browser --near
    python scripts/prepush.py --only linux --list
    python scripts/prepush.py --whole
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parent.parent
if str(REPO / "scripts") not in sys.path:
    sys.path.append(str(REPO / "scripts"))

import wt_pytest  # noqa: E402

PACKAGES = wt_pytest.PACKAGES
PARTS = ("tests", "linux", "browser", "ruff", "bandit", "readme")
LOG_DIR = REPO / ".pytest-tmp" / "prepush"

#: A test file holding one of these reads the repository's own source.
#: ``"git", "grep"`` is a test that runs git grep over the checkout:
#: tests/test_source_segment.py does, was never in the plan, and main went
#: red on 2026-12-09 after two branches added a gate that read source the
#: way it forbids.
GATE_PATTERN = re.compile(
    r'ls-files|_test_sources|"git",\s*"grep"|(?<!\w)glob\("test_'
    r'|\b(?:REPO|ROOT|PACKAGE_ROOT)\b(?:\s*/\s*(?:\w+|"[^"\n]+"|\'[^\'\n]+\'))*\s*\)?\.rglob\('
)

#: A test that names a script by its path (``scripts/x.py`` or
#: ``"scripts" / "x.py"``). When that script reads the source, the test is a
#: gate as well: tests/test_env_reference.py hands the scan to
#: scripts/generate_env_reference.py, was never in the plan, and main went
#: red on 2026-12-05 after a merge that added one reader of a variable.
_SCRIPT_REF = re.compile(r'scripts/([A-Za-z0-9_]+\.py)|"scripts"\s*/\s*"([A-Za-z0-9_]+\.py)"')


def source_gates(tests: dict[str, str], scripts: dict[str, str]) -> list[str]:
    """The tests that read the repository's own source, themselves or through a script they name.

    ``tests`` and ``scripts`` map a file name to its text; ``scripts`` holds
    the files under ``scripts/``, keyed by their path from the repository.
    """
    scanning = {Path(n).name for n, t in scripts.items() if GATE_PATTERN.search(t)}
    gates = []
    for name, text in tests.items():
        if GATE_PATTERN.search(text) or any((a or b) in scanning for a, b in _SCRIPT_REF.findall(text)):
            gates.append(name)
    return sorted(gates)


#: A test holding one of these reads a register of AGENTS.md's "Declare what
#: you add" table (tools, stores, routes, settings, alerts, sweeps, kinds of
#: run, turn notes, shipped defaults, the Spaces cases). Such a test fails when
#: something new is added and not declared, wherever the new thing lives, so
#: it is near no changed file: a register named by hundreds of tests also
#: scores too low to fit the near budget. Main's CI went red four times in
#: the week of 2026-12-07 on the Spaces matrix, the feature grants, the shipped
#: defaults and the Spaces part inventories after branches that passed prepush.
REGISTER_PATTERN = re.compile(
    r"\bTOOL_TIERS\b|\bTOOL_WRITES\b|\bspaces\.(?:features|tools)\b|\bspaces\s+import\s+(?:features|tools)\b"
    r"|\bstore_registry\b|\bmemory_stores\b|\bKAZMA_PG_TABLES\b|\brow_security\b|\broute_scopes\b"
    r"|\bsettings_restore\b|\bsettings_scope\b|\balert_catalog\b|\b_MAINTENANCE_SWEEPS\b"
    r"|\bruns\.kinds\b|\bruns\s+import\s+kinds\b|\bturn_notes\b|\bconfig_defaults\b|\bshipped_defaults\b"
    r"|\b_\w*space_cases\b|website-pages\.json")


def register_gates(tests: dict[str, str]) -> list[str]:
    """The tests that read a register a new tool, store, route or setting is declared in."""
    return sorted(name for name, text in tests.items() if REGISTER_PATTERN.search(text))


DEFAULT_PARTS = ("tests", "ruff")

#: How many at a time, measured on this machine (32 logical cores, 31 GB):
#: docs/agents/testing-2-full-suite.md has the numbers. ``sized`` takes them
#: down when less memory is free: a run must not push the live install, or
#: whatever else is open, into the page file.
TEST_PROCESSES = 8
BROWSER_PROCESSES = 8
LINUX_PROCESSES = 8
LINUX_WHOLE_PROCESSES = 14
#: The Linux container's ``--cpus`` when nothing holds the run (:class:`Quiet`).
LINUX_CPUS = 18

#: Budgets, in seconds, that assume the whole machine: one browser test, one
#: browser process, the tests part, preparing the container, the Linux run
#: and the container's own life (a little longer), one of CI's quick
#: commands. A run held to fewer cores grows each by ``fast_test.budget_factor``.
E2E_TEST_TIMEOUT = 600
E2E_PROCESS_TIMEOUT = 1800
TESTS_TIMEOUT = 3600
LINUX_PREPARE_TIMEOUT = 600
LINUX_RUN_TIMEOUT = 5000
LINUX_LIFETIME = 5400
COMMAND_TIMEOUT = 1200

#: A browser file longer than this (measured seconds) runs as several pytest
#: processes, its tests dealt among them: one file of nine minutes decided how
#: long the whole part took.
SPLIT_BROWSER_SECONDS, SPLIT_BROWSER_WAYS = 200.0, 4

#: Memory, in GB: what one pytest process takes here, one browser file (its
#: server and its Chromium), one pytest process in the container (and the
#: container's files, which are in memory too), and what is left free.
TEST_GB, BROWSER_GB, LINUX_GB, LINUX_FILES_GB, LEFT_FREE_GB = 0.9, 0.8, 0.8, 2.0, 2.0

#: Near tests are cut at this many measured minutes of one process (the
#: nearest first). Linux and CI keep every match. A choice of files, not a
#: time limit: the minutes are CI's, so a held run tests the same files, and
#: its budgets, not this, grow.
NEAR_MINUTES = 1.5

IMAGE = "kazma-prepush"
DESKTOP_CONTEXT = "desktop-linux"

#: The run's source and temporary files are in memory: every SQLite commit
#: waits for the disk, and on Docker's overlay that held a container to one
#: of its twelve CPUs (27 files took 423-583 s; with these, 35-275 s).
LINUX_TMPFS = ("/tmp:exec,size=4g,mode=1777", "/work:exec,size=1g,mode=1777")
#: The open-file limit of GitHub's Linux runners (soft 65,536), so a test process meets the limit CI gives it, not
#: the engine's default: Kazma's own engine hands a container a soft limit of 1,024, and on 29 Nov whole Linux chunks
#: died with "Too many open files" while CI's shards passed.
LINUX_NOFILE = "nofile=65536:1048576"


class Quiet(NamedTuple):
    """The cores a run may use, and where they go.

    ``cap`` is what the machine's setting or ``--cores`` allows (``cpus``
    when nothing holds the run). ``host`` is this process and everything it
    starts, held by its CPU affinity; ``container`` is the Linux container's
    ``--cpus`` (``LINUX_CPUS`` when nothing holds the run, 0 when a held run
    has no Linux part). ``source`` is where the cap comes from; ``note`` what
    to say when the setting could not be read.

    A NamedTuple, not a dataclass: the tests load this script by path without
    registering it, and a dataclass looks its module up in ``sys.modules``."""

    cpus: int
    cap: int
    host: int
    container: int
    source: str = ""
    note: str = ""

    @classmethod
    def unheld(cls, cpus: int, note: str = "") -> Quiet:
        return cls(cpus, cpus, cpus, LINUX_CPUS, "", note)

    @property
    def held(self) -> bool:
        return self.cap < self.cpus

    def host_factor(self) -> float:
        """How much longer than at full speed work here may take."""
        import fast_test

        return fast_test.budget_factor(self.host, self.cpus) if self.held else 1.0

    def container_factor(self) -> float:
        """How much longer than at ``LINUX_CPUS`` the Linux run may take."""
        import fast_test

        return fast_test.budget_factor(self.container, LINUX_CPUS) if self.held else 1.0

    def line(self) -> str:
        split = f"host {self.host}, container {self.container}" if self.container else f"host {self.host}"
        return f"[prepush] quiet: {self.cap} of {self.cpus} cores ({split}) -- {self.source}; --cores 0 for every core"


def quiet_cores(cores: int | None, cpus: int, with_linux: bool, now: datetime | None = None) -> Quiet:
    """How many of *cpus* cores the run may use, and where: ``--cores``
    (*cores*; 0 is every core), else the machine's one setting, read by
    ``fast_test`` (one reader, §35). Under a cap C this process takes
    ``max(2, C // 2)`` and the Linux container the rest, at least one; a run
    with no Linux part keeps all C here."""
    import fast_test

    if cores is not None:
        cap, source, note = (cores if 0 < cores < cpus else cpus), f"--cores {cores}", ""
    else:
        cap, note = fast_test.scheduled_cores(fast_test.read_schedule(), cpus, now=now)
        source = fast_test.schedule_label()
    if cap >= cpus:
        return Quiet.unheld(cpus, note)
    host = max(2, cap // 2) if with_linux else cap
    container = max(1, cap - host) if with_linux else 0
    return Quiet(cpus, cap, host, container, source)


def whole_machine() -> Quiet:
    return Quiet.unheld(os.cpu_count() or 1)


def hold(quiet: Quiet) -> Quiet:
    """Hold this process -- and so every process it starts -- to *quiet*'s
    host cores; every core, said, when the system refuses."""
    import fast_test

    if not quiet.held or fast_test.limit_to_cores(quiet.host):
        return quiet
    print(f"[prepush] could not hold the run to {quiet.host} cores; using all {quiet.cpus}", flush=True)
    return Quiet.unheld(quiet.cpus)


def sized(parts: list[str], whole: bool, available_gb: float, quiet: Quiet | None = None) -> dict[str, int]:
    """How many at a time each part runs on the cores *quiet* leaves it and
    in the memory that is free: under a cap the tests and the browser files
    at most this process's cores, the Linux part at most the container's
    CPUs, never below one."""
    full = {"tests": TEST_PROCESSES, "browser": BROWSER_PROCESSES,
            "linux": LINUX_WHOLE_PROCESSES if whole else LINUX_PROCESSES}
    if quiet is not None and quiet.held:
        cores = {"tests": quiet.host, "browser": quiet.host, "linux": quiet.container}
        full = {p: max(1, min(n, cores[p])) for p, n in full.items()}
    each = {"tests": TEST_GB, "browser": BROWSER_GB, "linux": LINUX_GB}
    files = LINUX_FILES_GB if "linux" in parts else 0.0
    need = sum(full[p] * each[p] for p in full if p in parts)
    room = available_gb - LEFT_FREE_GB - files
    share = min(1.0, max(0.0, room / need)) if need else 1.0
    return {p: min(full[p], max(2, int(full[p] * share))) for p in full}


def available_gb() -> float:
    import psutil

    return psutil.virtual_memory().available / 1024**3


# ── the checkout, its interpreter and its environment ────────────────────

def git(*args: str, env: dict[str, str] | None = None, data: bytes | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=REPO, capture_output=True, input=data, env=env)
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout.decode("utf-8", "replace")


def git_common_dir() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())


find_python = wt_pytest.find_python


def prepare_environment(python: Path) -> None:
    os.environ["KAZMA_GATE_PYTHON"] = str(python)
    os.environ["PYTHONPATH"] = wt_pytest.checkout_path(REPO)
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUNBUFFERED"] = "1"
    os.environ["KAZMA_DB_BACKEND"] = "sqlite"
    os.environ["KAZMA_PROCESS_PRIORITY"] = "keep"


def imports_this_checkout(python: Path) -> str:
    """Why *python* would test other code than this checkout's, or ``""``.
    The main checkout's virtualenv has it installed editable: without the
    PYTHONPATH a worktree's tests ran the main checkout's code."""
    out = subprocess.run([str(python), "-P", "-c", "import kazma_core, kazma_ui; print(kazma_core.__file__); print(kazma_ui.__file__)"],
                         cwd=REPO, capture_output=True, text=True)
    if out.returncode:
        return f"{python} cannot import Kazma: {out.stderr.strip().splitlines()[-1:]}"
    lines = out.stdout.splitlines()
    if len(lines) != 2:
        return f"{python} did not report both package paths"
    for line, package in zip(lines, ("kazma-core", "kazma-ui"), strict=True):
        expected = REPO / package / package.replace("-", "_") / "__init__.py"
        if Path(line).resolve() != expected.resolve():
            return f"{python} imports {line}, not this checkout"
    return ""


def lower_priority() -> None:
    """Below a normal program; every process started from here inherits it.
    The CPU class only, never the disk's: low I/O priority made SQLite-heavy
    tests two times slower and timed a full run out (``fast_test.py``'s
    ``_BACKGROUND_BOOTSTRAP`` has the measurements). Fewer cores is
    :func:`hold`'s."""
    with contextlib.suppress(Exception):
        import psutil

        me = psutil.Process()
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)


# ── only one of these at a time ──────────────────────────────────────────

def is_whole_run(cmdline: list[str]) -> str:
    """What *cmdline* is, when it is a run nothing else may start over."""
    names = [part.replace(chr(92), "/").rsplit("/", 1)[-1].lower() for part in cmdline]
    if not names or not names[0].startswith(("python", "coverage", "py.")):
        return ""  # an editor, a shell or a grep that merely names one
    options = [part.split("=", 1)[0] for part in cmdline]
    if "prepush.py" in names:
        try:
            args = parser().parse_args(cmdline[names.index("prepush.py") + 1:])
            if not args.list and heavy(args, selected_parts(args)):
                return "another heavy prepush"
        except SystemExit:
            pass
        return ""
    if "fast_test.py" in names and not {"--files-from", "--list", "-h", "--help"} & set(options):
        return "a full suite (fast_test.py)"
    return ""


def other_runs(*, required: bool) -> list[str]:
    """Only heavy runs inspect other processes."""
    if not required:
        return []
    import psutil

    me = psutil.Process()
    family = {me.pid, *(p.pid for p in me.parents()), *(p.pid for p in me.children(recursive=True))}
    found = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        what = is_whole_run(proc.info.get("cmdline") or [])
        if what and proc.info["pid"] not in family:
            found.append(f"{what}, process {proc.info['pid']}")
    return found


def lock_path() -> Path:
    return wt_pytest.temp_root() / "kazma-prepush" / "kazma-prepush.lock"


@contextlib.contextmanager
def only_one(*, required: bool) -> Iterator[bool]:
    """Coordinate heavy jobs even in independent clones. Fast checks never wait."""
    if not required:
        yield True
        return
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")  # noqa: SIM115 - held for the whole run
    try:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        handle.close()


# ── what changed, and the tests near it ──────────────────────────────────

def changed_files(base: str) -> list[str]:
    """Files that differ from the merge base of *base*: commits, the working
    tree, files git does not track yet, and files that are gone."""
    start = git("merge-base", base, "HEAD").strip()
    names = git("diff", "--name-only", "-z", "--no-renames", start).split("\0")
    names += git("ls-files", "-z", "--others", "--exclude-standard").split("\0")
    return sorted({name for name in names if name})


def untracked_files() -> list[str]:
    return [n for n in git("ls-files", "-z", "--others", "--exclude-standard").split("\0") if n]


def is_test_file(name: str, roots: Iterable[str]) -> bool:
    path = Path(name)
    return (name.startswith(tuple(f"{r.rstrip('/')}/" for r in roots)) and path.suffix == ".py"
            and (path.name.startswith("test_") or path.name.endswith("_test.py")))


def patterns_for(name: str) -> list[re.Pattern[str]]:
    """What a test that imports, names or reads *name* has in its text."""
    path = Path(name)
    stem, base = path.stem, path.name
    found: list[str] = []
    if path.suffix == ".py":
        parts = list(path.with_suffix("").parts)
        if parts[0] in PACKAGES:
            parts = parts[1:]
        if parts[-1] == "__init__":
            package = r"\.".join(map(re.escape, parts[:-1]))
            return [re.compile(rf"(?:from\s+{package}\s+import|import\s+{package})\b(?!\.)"),
                    re.compile(rf"\b{re.escape('/'.join(parts))}\.py\b")]
        dotted = r"\.".join(map(re.escape, parts))
        parent = r"\.".join(map(re.escape, parts[:-1]))
        found.append(rf"\b{dotted}\b")
        if parent:
            found.append(rf"from\s+{parent}\s+import\s+(?:\([^)]*|[^\n(]*)\b{re.escape(stem)}\b")
        if parts[0] in ("scripts", "tests", "fuzz") or stem.startswith("_"):
            found.append(rf"""["']{re.escape(stem)}["']|\bimport\s+{re.escape(stem)}\b|\bfrom\s+\S*\b{re.escape(stem)}\s+import\b""")
    found.append(rf"(?<![\w.-]){re.escape(base)}(?![\w-])")
    return [re.compile(pattern) for pattern in found]


def near_tests(changed: list[str], texts: dict[str, str], *, unmatched: list[str] | None = None) -> list[str]:
    """The test files of *texts* near *changed*, nearest first.

    A changed test file comes first. Another is as near as the changed files
    it refers to are rarely referred to: a module one test imports says more
    than a file two hundred tests name."""
    score: dict[str, float] = {name: float("inf") for name in changed if name in texts}
    for name in changed:
        if name in texts:
            continue
        patterns = patterns_for(name)
        stem = Path(name).parent.name if Path(name).stem == "__init__" else Path(name).stem
        hits = [test for test, text in texts.items()
                if stem in text and any(pattern.search(text) for pattern in patterns)]
        if not hits and unmatched is not None:
            unmatched.append(name)
        for test in hits:
            score[test] = score.get(test, 0.0) + 1.0 / len(hits)
    return sorted(score, key=lambda test: (-score[test], test))


def cut_to_budget(files: list[str], seconds: dict[str, float], budget_s: float) -> tuple[list[str], list[str]]:
    """*files*, nearest first, while their measured seconds fit; and the rest."""
    known = sorted(seconds.values())
    median = known[len(known) // 2] if known else 1.0
    kept: list[str] = []
    left: list[str] = []
    total = 0.0
    for name in files:
        total += seconds.get(name, median)
        (kept if total <= budget_s or not kept else left).append(name)
    return kept, left


def read_texts(names: Iterable[str]) -> dict[str, str]:
    return {name: (REPO / name).read_text(encoding="utf-8", errors="replace") for name in names}


# ── the parts ────────────────────────────────────────────────────────────

class Part:
    """One part of the run: what it found, and how long it took."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.ok = False
        self.seconds = 0.0
        self.note = ""
        self.failures = ""
        self.log = LOG_DIR / f"{name}.log"


_processes: set[subprocess.Popen] = set()
_processes_lock = threading.Lock()
_stopping = threading.Event()


def run_logged(cmd: list[str], log: Path, *, stdin: bytes | None = None, timeout: float = 3600) -> tuple[int, str]:
    """Run *cmd* from the checkout, its output to *log*; the code and output."""
    if _stopping.is_set():
        return 130, ""
    # The README check spawns collection in a separate pytest process.
    collect = "scripts/generate_metrics.py" in cmd
    with open(log, "ab") as out, (wt_pytest.isolated_env() if collect else contextlib.nullcontext()) as env:
        proc = subprocess.Popen(cmd, cwd=REPO, stdout=out, stderr=subprocess.STDOUT, env=env,
                                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL)
        with _processes_lock:
            _processes.add(proc)
        try:
            proc.communicate(stdin, timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(30)
            code = 124
        finally:
            with _processes_lock:
                _processes.discard(proc)
    return code, log.read_text(encoding="utf-8", errors="replace")


def stop_everything() -> None:
    _stopping.set()
    with _processes_lock:
        for proc in list(_processes):
            with contextlib.suppress(OSError):
                proc.kill()


#: How failing tests are run once more.
ALONE = ("-q", "-rfE", "-p", "no:cacheprovider", "--timeout=300")


def suite_failures(output: str) -> str:
    """What ``fast_test.py`` says about what failed: its own closing words."""
    for marker in (" failing tests:", "POISON files", "suite ran no tests", "no such test file", "no test files"):
        at = output.find(marker)
        if at >= 0:
            return output[output.rfind("\n", 0, at) + 1:]
    return "\n".join(output.splitlines()[-40:])


def suite_totals(output: str) -> str:
    found = re.findall(r"TOTALS in \d+s: (.*)", output)
    return found[-1] if found else "no totals"


def failed_tests(output: str) -> list[str]:
    """The failing tests ``fast_test.py`` names, without their parameters."""
    return sorted({t.split("[", 1)[0] for t in re.findall(r"^  FAILED (\S+::\S+)", output, re.M)})


def judge(part: Part, code: int, output: str, near: Iterable[str], alone: Callable[[list[str]], tuple[int, str]]) -> None:
    """Whether a run of ``fast_test.py`` passed.

    Failing tests run once more, alone. One that fails again failed. One that
    passes alone lost a race with the others: in a file near the change that
    is a failure (a Linux-only race in a changed test cost a second CI round
    on 2026-11-25); elsewhere it is named, and is not this change's."""
    part.ok = code == 0
    part.note = suite_totals(output)
    if part.ok:
        return
    part.failures = suite_failures(output)
    failed = failed_tests(output)
    # Output is data. Never let a reported node id become an option or argument file.
    if not failed or "POISON" in output or len(failed) > 40 or any(t.startswith(("-", "@")) for t in failed):
        return
    again_code, again = alone(failed)
    again_failed = {t.split("[", 1)[0] for t in re.findall(r"^(?:FAILED|ERROR) (\S+::\S+)", again, re.M)}
    if again_code not in (0, 1) or (again_code == 1 and not again_failed):
        return
    raced = [t for t in failed if t not in again_failed]
    near_files = set(near)
    part.ok = not again_failed and not any(t.split("::")[0] in near_files for t in raced)
    if raced:
        part.note += f"; failed beside the others and passed alone: {', '.join(raced)}"
        part.failures = f"passed when run alone (a race): {', '.join(raced)}\n{part.failures}"


def write_list(name: str, files: Iterable[str]) -> Path:
    path = LOG_DIR / name
    path.write_text("".join(f"{f}\n" for f in files), encoding="utf-8", newline="\n")
    return path


def run_tests(part: Part, files: list[str], processes: int, near: Iterable[str] = (), quiet: Quiet | None = None) -> None:
    """The near tests here, in ``fast_test.py``. It is told the cores this
    run decided on (``--cores 0`` when nothing holds it): reading the
    schedule again, it would widen a ``--cores`` the operator gave, or this
    process's own hold, to the schedule's."""
    quiet = quiet or whole_machine()
    listing = write_list("tests.txt", files)
    code, output = run_logged([sys.executable, "-P", str(REPO / "scripts" / "fast_test.py"), "--files-from", str(listing),
                               "--chunks", str(processes), "--files-per-process", "40",
                               "--cores", str(quiet.host if quiet.held else 0),
                               "--durations-json", str(LOG_DIR / "tests-durations.json")], part.log,
                              timeout=TESTS_TIMEOUT * quiet.host_factor())
    judge(part, code, output, near, lambda ids: run_logged(
        [sys.executable, "-P", str(REPO / "scripts/wt_pytest.py"), *ids, *ALONE], part.log.with_name("tests-alone.log")))

def browser_units(name: str, seconds: float, python: str) -> list[list[str]]:
    """The pytest processes one browser file runs as."""
    if seconds <= SPLIT_BROWSER_SECONDS:
        return [[name]]
    with wt_pytest.isolated_env() as env:
        done = subprocess.run([python, "-P", "-m", "pytest", name, "--collect-only", "-q", "-p", "no:cacheprovider",
                               "-o", "addopts="], cwd=REPO, capture_output=True, text=True, timeout=300, env=env)
    ids = [line.strip().replace("\\", "/") for line in done.stdout.splitlines() if "::" in line]
    if done.returncode or len(ids) < 2:
        return [[name]]  # whole: its own run says what is wrong with it
    ways = min(SPLIT_BROWSER_WAYS, len(ids))
    return [ids[n::ways] for n in range(ways)]


def run_browser(part: Part, files: list[str], processes: int, quiet: Quiet | None = None) -> None:
    """Each browser file in a pytest process of its own, several at a time.

    One that fails beside the others is run again alone, and both answers are
    said: CI runs a shard's files one after another, so what it does alone is
    what CI will see. On a held run a test and a process get longer."""
    import ci_shards
    import fast_test

    quiet = quiet or whole_machine()
    factor = quiet.host_factor()
    test_timeout, process_timeout = round(E2E_TEST_TIMEOUT * factor), E2E_PROCESS_TIMEOUT * factor
    seconds = ci_shards.load_table("e2e")
    units: list[tuple[str, list[str], float]] = []
    for name in files:
        each = browser_units(name, seconds.get(name, 30.0), sys.executable)
        units += [(name if len(each) == 1 else f"{name} ({n} of {len(each)})", ids, seconds.get(name, 30.0) / len(each))
                  for n, ids in enumerate(each, 1)]
    units.sort(key=lambda unit: (-unit[2], unit[0]))
    fast_test.THREADS_PER_PROCESS = max(1, min(2, quiet.host // max(1, processes))) if quiet.held else 2
    took: dict[str, float] = {}
    logs: dict[str, str] = {}

    def one(unit: tuple[str, list[str], float]) -> int:
        name, ids, _ = unit
        if _stopping.is_set():
            return 130
        started = time.monotonic()
        code, log = fast_test.run_pytest([*ids, f"--timeout={test_timeout}"], process_timeout)
        took[name], logs[name] = time.monotonic() - started, log
        with _processes_lock, open(part.log, "a", encoding="utf-8", newline="\n") as out:
            out.write(f"\n===== {name}: exit {code}, {took[name]:.0f} s =====\n{log}\n")
        return code

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, processes)) as pool:
        codes = list(pool.map(one, units))
    failed = [unit for unit, code in zip(units, codes) if code != 0]
    first = {unit[0]: logs.get(unit[0], "") for unit in failed}
    still = [unit[0] for unit in failed if one(unit) != 0]
    alone = [unit[0] for unit in failed if unit[0] not in still]
    order = [unit[0] for unit in units]
    passed = sum(fast_test._parse_summary(logs.get(n, "")).get("passed", 0) for n in order)
    skipped = sum(fast_test._parse_summary(logs.get(n, "")).get("skipped", 0) for n in order)
    part.ok = not still and passed > 0
    part.note = f"{len(files)} files, {passed} passed, {skipped} skipped"
    if alone:
        part.note += f"; failed beside the others and passed alone: {', '.join(alone)}"
    if still or not passed:
        part.failures = "\n".join(f"--- {n}\n{fast_test._failure_digest(logs[n] or first[n], limit=4000) or logs[n][-2000:]}"
                                  for n in still) or "no browser test ran"
    (LOG_DIR / "browser-durations.json").write_text(json.dumps(took, indent=1, sort_keys=True), encoding="utf-8")


# ── Linux, Python 3.11, no psycopg ───────────────────────────────────────

_DOCKER: list[str] = []
_DOCKER_CLI = None


def _docker_cli_module():
    """``kazma_core/docker_cli.py``, loaded by path as the guard loads it:
    this script never imports Kazma, and keeps no copy of its own of how a
    docker CLI is found or what Windows' refusal looks like (the audit's
    F6/F7, 2026-11-26)."""
    global _DOCKER_CLI
    if _DOCKER_CLI is None:
        import importlib.util

        path = REPO / "kazma-core" / "kazma_core" / "docker_cli.py"
        spec = importlib.util.spec_from_file_location("prepush_docker_cli", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _DOCKER_CLI = module
    return _DOCKER_CLI


def docker_exe() -> str:
    """The docker CLI Kazma would pick (``KAZMA_DOCKER_BIN``, Kazma's engine,
    PATH, Docker's install folders; one Windows refuses is passed over,
    2026-11-26), else ``docker``."""
    if not _DOCKER:
        try:
            _DOCKER.append(_docker_cli_module().find_docker_cli() or "docker")
        except (OSError, ImportError, SyntaxError, AttributeError):
            _DOCKER.append("docker")
    return _DOCKER[0]


def docker_route(context: str):
    """Pin every Docker command, including builds and cleanup, to Desktop."""
    if context != DESKTOP_CONTEXT:
        raise ValueError("prepush requires Docker Desktop")

    def argv(args: list[str]) -> list[str]:
        try:
            cmd = _docker_cli_module().docker_command(args, context=context)
        except (OSError, ImportError, SyntaxError, AttributeError):
            cmd = None
        if cmd is None:
            return [docker_exe(), "--context", context, *args]
        # Every docker call here inherits this process's environment: what
        # the route adds (WSL_UTF8) goes there (review L-b, 2026-11-27).
        os.environ.update(cmd.route_entries())
        return cmd.argv

    return argv


def docker_context() -> str:
    """Only a responding Docker Desktop Linux engine can run the suite."""
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        done = subprocess.run(docker_route(DESKTOP_CONTEXT)(["info", "--format", "{{.OSType}}"]),
                              capture_output=True, text=True, timeout=15)
        if done.returncode == 0 and done.stdout.strip() == "linux":
            return DESKTOP_CONTEXT
    return ""


def locked_requirements() -> str:
    """The Tests job's locked set (ci.yml's install step), with hashes.

    ``--color never``: a shell that forces colour (FORCE_COLOR, an agent's
    terminal) put an ANSI code into the exported file, and the image build
    refused its line 4 (2026-11-27)."""
    done = subprocess.run(["uv", "export", "--color", "never", "--locked", "--no-emit-project", "--no-header",
                           "--format", "requirements-txt", "--extra", "test", "--group", "build",
                           "--group", "ci-light", "--python", sys.executable, "-q"], cwd=REPO, capture_output=True)
    if done.returncode:
        raise RuntimeError(f"uv export: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout.decode("utf-8").replace("\r\n", "\n")


def image_tag(dockerfile: str, requirements: str) -> str:
    return f"{IMAGE}:{hashlib.sha256((dockerfile + requirements).encode()).hexdigest()[:12]}"


def ensure_image(context: str, log: Path) -> str:
    """The image for this ``uv.lock``, built once; its tag."""
    dockerfile = (REPO / "deploy" / "prepush" / "Dockerfile").read_text(encoding="utf-8").replace("\r\n", "\n")
    requirements = locked_requirements()
    tag = image_tag(dockerfile, requirements)
    docker = docker_route(context)
    if subprocess.run(docker(["image", "inspect", tag]), capture_output=True).returncode == 0:
        return tag
    print(f"[prepush] linux: building {tag} (once per uv.lock)", flush=True)
    with tempfile.TemporaryDirectory(prefix="kazma-prepush-image-") as folder:
        (Path(folder) / "Dockerfile").write_text(dockerfile, encoding="utf-8", newline="\n")
        (Path(folder) / "requirements.txt").write_text(requirements, encoding="utf-8", newline="\n")
        code, output = run_logged(docker(["build", "-t", tag, "--label", "io.kazma.prepush=image", folder]), log,
                                  timeout=3600)
    if code:
        raise RuntimeError("the image did not build:\n" + "\n".join(output.splitlines()[-25:]))
    return tag


def snapshot_bundle(folder: Path) -> tuple[Path, str]:
    """A git bundle of this checkout as it is now -- the working tree and the
    files git does not track yet -- with its whole history (some tests read
    old commits out of git). Nothing of the checkout changes: the tree is
    written through an index of its own and named by a temporary ref. The
    bundle, and the ref it holds."""
    index = folder / "index"
    shutil.copyfile(git("rev-parse", "--path-format=absolute", "--git-path", "index").strip(), index)
    env = {**os.environ, "GIT_INDEX_FILE": str(index), "GIT_AUTHOR_NAME": "prepush", "GIT_AUTHOR_EMAIL": "prepush@localhost",
           "GIT_COMMITTER_NAME": "prepush", "GIT_COMMITTER_EMAIL": "prepush@localhost"}
    git("add", "-A", env=env)
    commit = git("commit-tree", git("write-tree", env=env).strip(), "-p", "HEAD", "-m", "prepush", env=env).strip()
    ref = f"refs/prepush/{os.getpid()}"
    bundle = folder / "repo.bundle"
    git("update-ref", ref, commit)
    try:
        git("bundle", "create", str(bundle), ref)
    finally:
        git("update-ref", "-d", ref)
    return bundle, ref


def send_file(docker: list[str], name: str, source: Path, target: str) -> str:
    """Copy *source* into the container as *target* (``docker cp`` reaches no
    tmpfs); what went wrong, or nothing."""
    with open(source, "rb") as data:
        sent = subprocess.run(docker(["exec", "-i", name, "sh", "-c", f"cat > {target}"]), stdin=data, capture_output=True)
    return sent.stderr.decode(errors="replace") or "the copy failed" if sent.returncode else ""


def run_linux(part: Part, files: list[str], processes: int, whole: bool = False, near: Iterable[str] = (),
              quiet: Quiet | None = None) -> None:
    """The PR unit plan or full suite in a Linux container. On a held run the
    container gets the cores the run leaves it (``--cpus``), its
    ``fast_test.py`` is held to them as well (its threads and its budgets
    follow), and the container lives, and the run may take, longer."""
    quiet = quiet or whole_machine()
    factor = quiet.container_factor()
    context = docker_context()
    if not context:
        part.failures = "desktop-linux unavailable: start Docker Desktop, or --skip linux"
        return
    try:
        tag = ensure_image(context, part.log)
    except (RuntimeError, OSError) as exc:
        part.failures = str(exc)
        return
    docker = docker_route(context)
    name = f"kazma-prepush-{os.getpid()}"
    memory = f"{int(processes * LINUX_GB + LINUX_FILES_GB + 1)}g"
    part.failures = "the container could not be prepared"
    try:
        # --rm and a bounded sleep: whatever happens here, it goes away.
        code, output = run_logged(docker(["run", "-d", "--rm", "--init", "--name", name, "--label", "io.kazma.prepush=run",
                                   "--memory", memory, "--memory-swap", memory, "--cpus", str(quiet.container),
                                   "--cpu-shares", "256", "--pids-limit", "4096", "--ulimit", LINUX_NOFILE,
                                   *(word for mount in LINUX_TMPFS for word in ("--tmpfs", mount)),
                                   tag, "sleep", str(round(LINUX_LIFETIME * factor))]), part.log)
        if code:
            part.failures = "\n".join(output.splitlines()[-10:])
            return
        with tempfile.TemporaryDirectory(prefix="kazma-prepush-") as folder:
            bundle, ref = snapshot_bundle(Path(folder))
            problem = send_file(docker, name, bundle, "/work/repo.bundle")
        if problem:
            part.failures = problem
            return
        prepare = ("set -e; cd /work; git config --global init.defaultBranch main; git init -q kazma; cd kazma; "
                   f"git fetch -q /work/repo.bundle {ref}; "
                   "git reset -q --hard FETCH_HEAD; rm /work/repo.bundle; mkdir -p .pytest-tmp; "
                   "pip install -q --no-deps --no-build-isolation --root-user-action=ignore -e .; "
                   "! python -c 'import psycopg' 2>/dev/null")
        code, output = run_logged(docker(["exec", name, "sh", "-c", prepare]), part.log,
                                  timeout=LINUX_PREPARE_TIMEOUT * factor)
        if code:
            part.failures = "the container could not be prepared:\n" + "\n".join(output.splitlines()[-15:])
            return
        problem = send_file(docker, name, write_list("linux.txt", files), "/work/kazma/.pytest-tmp/files.txt")
        if problem:
            part.failures = problem
            return
        code, output = run_logged(docker(["exec", "-w", "/work/kazma", name, "python", "scripts/fast_test.py",
                                   *([] if whole else ["--files-from", ".pytest-tmp/files.txt"]), "--chunks", str(processes),
                                   "--files-per-process", "40", *(["--cores", str(quiet.container)] if quiet.held else [])]),
                                  part.log, timeout=LINUX_RUN_TIMEOUT * factor)
        part.failures = ""
        judge(part, code, output, near, lambda ids: run_logged(
            docker(["exec", "-w", "/work/kazma", name, "python", "-P", "scripts/wt_pytest.py", *ids, *ALONE]),
            part.log.with_name("linux-alone.log")))
    finally:
        subprocess.run(docker(["rm", "-f", name]), capture_output=True)


# ── the rest of CI's quick jobs ──────────────────────────────────────────

def ci_commands(job: str, program: str, ci_text: str | None = None) -> list[list[str]]:
    """The gating *program* commands of a ci.yml job, as CI runs them."""
    import shlex

    import yaml

    text = ci_text if ci_text is not None else (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    found = []
    for step in yaml.safe_load(text)["jobs"][job]["steps"]:
        script = str(step.get("run") or "").replace("\\\n", " ")
        for line in script.splitlines():
            words = shlex.split(line, comments=True)
            if words[:1] == [program] and "||" not in words and "--exit-zero" not in words:
                found.append(words)
    return found


#: Tools run as ``python -m <tool>`` instead of the console script uv makes:
#: Windows' Application Control refuses a freshly made ``bandit.exe`` now and
#: then ("os error 4551", 2026-11-26), while the interpreter it runs under starts.
_AS_MODULE = frozenset({"bandit"})


def locked_tool(group: str, words: list[str]) -> list[str]:
    """*words* run from a locked dependency group, in an environment of its
    own: the checkout's virtualenv is not touched."""
    if words and words[0] in _AS_MODULE:
        words = ["python", "-P", "-m", *words]
    return ["uv", "run", "--isolated", "--frozen", "--only-group", group, "--python", sys.executable, *words]


def run_commands(part: Part, commands: list[list[str]], factor: float = 1.0) -> None:
    """*commands* at once; *factor* grows their budget on a held run."""
    problems = []

    def one(numbered: tuple[int, list[str]]) -> str:
        n, cmd = numbered
        log = part.log.with_name(f"{part.name}-{n}.log")
        log.unlink(missing_ok=True)
        code, output = run_logged(cmd, log, timeout=COMMAND_TIMEOUT * factor)
        return "" if code == 0 else f"$ {' '.join(cmd)}\n{output[-6000:]}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(commands))) as pool:
        problems = [p for p in pool.map(one, enumerate(commands)) if p]
    part.ok = bool(commands) and not problems
    part.note = f"{len(commands)} commands"
    part.failures = "\n".join(problems) if commands else "ci.yml has no such command any more"


# ── the run ──────────────────────────────────────────────────────────────

def _plan_key(roots: list[str], changed: list[str], gates: bool) -> str:
    """Index blob IDs cover commits and staging. Include unstaged and new inputs too."""
    paths = [*roots, *(["scripts"] if gates else [])]
    staged = git("ls-files", "-sz", "--", *paths)
    local = git("ls-files", "-z", "-mo", "--exclude-standard", "--", *paths)
    edits = []
    for name in sorted(set(local.split("\0")) - {""}):
        path = REPO / name
        if path.is_file():
            stat = path.stat()
            edits.append((name, stat.st_mtime_ns, stat.st_size, hashlib.sha256(path.read_bytes()).hexdigest()))
        else:
            edits.append((name, None))
    key = [str(REPO), roots, staged, edits, changed, gates, hashlib.sha256(Path(__file__).read_bytes()).hexdigest()]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def _scan(roots: list[str], changed: list[str], gates: bool) -> dict[str, list[str]]:
    names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *roots).split("\0")
    texts = read_texts(n for n in names if n and is_test_file(n, roots) and (REPO / n).is_file())
    unit = {n: t for n, t in texts.items() if "e2e" not in Path(n).parts}
    e2e = {n: t for n, t in texts.items() if n.startswith("tests/e2e/")}
    no_unit: list[str] = []
    no_browser: list[str] = []
    near = near_tests(changed, unit, unmatched=no_unit)
    browsers = near_tests(changed, e2e, unmatched=no_browser)
    js_suite = "tests/test_js_suites.py"
    if any(n.endswith((".js", ".mjs", ".cjs")) for n in changed) and js_suite in unit and js_suite not in near:
        near.append(js_suite)
    selected = []
    if gates:
        scripts = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "scripts").split("\0")
        sources = read_texts(n for n in scripts if n.endswith(".py") and (REPO / n).is_file())
        selected = sorted(set(source_gates(unit, sources)) | set(register_gates(unit)))
    unmatched = [n for n in no_unit if n.startswith(tuple(pkg + "/" for pkg in PACKAGES))
                 and n.endswith(".py") and not is_test_file(n, roots)]
    unmatched.extend(n for n in no_browser if n.startswith(("kazma-ui/kazma_ui/static/", "kazma-ui/kazma_ui/templates/"))
                     and n.endswith((".css", ".html", ".js", ".mjs", ".cjs")))
    return {"near": near, "gates": selected, "browser": sorted(e2e), "browser near": browsers,
            "unmatched": unmatched}


# These contracts must run even when their source reads go through helpers
# that the automatic source/register scan cannot see.
MANDATORY = {
    f"tests/test_{name}.py" for name in (
        "static_gates", "debt_ratchet", "imports", "fresh_imports", "branch_protection_runbook",
        "ci_shards", "prepush", "fast_test_runner", "workflow_permissions", "actions_pinned_by_sha",
        "installs_pinned_by_hash", "audit_2026_09_16_regressions", "js_suites", "changelog_sections_once",
        "metrics_receipt_current", "metrics_say_what_they_name", "generate_metrics", "repository_metrics",
        "site_metrics_sync", "agents_md_names", "agents_md_split", "script_stream_errors_gate",
        "install_edits_refused", "space_matrix", "source_segment", "store_registry", "feature_grants",
        "shipped_config_defaults", "postgres_suite",
    )
}
_GLOBAL = {"scripts/" + name for name in (
    "prepush.py", "ci_shards.py", "fast_test.py", "wt_pytest.py", "ci_test_durations.json",
)}
_UI = "kazma-ui/kazma_ui/"
_SHELL = tuple(_UI + p for p in (
    "templates/base", "templates/chat.html", "templates/components/sidebar",
    "templates/components/settings_nav", "static/css/", "static/js/modules/nav",
    "static/js/modules/components.js", "static/js/chat.js", "static/js/settings_core.js",
))
_CORE = "kazma-core/kazma_core/"
_INSTALL = ("setup", "scripts/service/", "scripts/windows_installer/", "kazma-cli/kazma_cli/",
            "deploy/", "Dockerfile", "docker-compose", "kazma.yaml", _UI + "health", _UI + "app",
            *(_CORE + n for n in ("install", "system_deps", "host_programs", "container_", "engine_",
                                  "paths", "data_folder", "windows_", "config_defaults", "startup")))
_DB = ("scripts/postgres_suite.py", _CORE + "db/", _CORE + "postgres", _CORE + "spaces/",
       _CORE + "store_registry", _CORE + "memory/vector", _CORE + "memory/state_backend")
# Broad shared dependencies supplement the actual pytest inputs in ci.yml.
# A job also runs when any of its tests is near the change, before budgeting.
SPECIALISTS = {
    "fresh-install": (*_INSTALL, "scripts/fresh_install_ready.py", "tests/test_fresh_install", "tests/test_setup"),
    "upgrade-drill": (*_INSTALL, "scripts/upgrade_drill.py", "tests/test_upgrade", _CORE + "migration/",
                      _CORE + "db/", _CORE + "config_store", _CORE + "settings"),
    "document-worker-container": (_CORE + "documents/", _CORE + "sandbox/", _CORE + "docker_cli",
                                  "deploy/document-", "scripts/document_broker_topology.py", ".dockerignore",
                                  "tests/fixtures/documents/"),
    "postgres": (*_DB, _CORE + "memory/", _CORE + "stores/", _CORE + "documents/repository",
                 _CORE + "swarm/task_store", _CORE + "config_store", "tests/fixtures/memory_bench/"),
    "pgvector": (*_DB, _CORE + "memory/", _CORE + "stores/knowledge", "tests/fixtures/memory_bench/"),
    "second-lock-pgvector": _DB,
    "recovery-drills": (_CORE + "backup/", _CORE + "db/", _CORE + "postgres", _CORE + "memory/",
                        _CORE + "shutdown", _CORE + "config_store", _CORE + "documents/", _UI + "health",
                        "scripts/service/", "scripts/deploy_live.py", "scripts/postgres_suite.py"),
    "temporal-recovery-drill": (_CORE + "swarm/", _CORE + "runtime/", _CORE + "sandbox/",
                                _CORE + "runs/", _CORE + "tools/e2b", _CORE + "agent/effect"),
    "windows-selector-loop": (_CORE + "swarm/", _CORE + "safety/", _CORE + "mcp/", _CORE + "agent/graph_",
                              _CORE + "process", _CORE + "windows", _CORE + "web_acquire/",
                              "kazma-gateway/kazma_gateway/", "kazma-tui/kazma_tui/", "deploy/nginx"),
    "runtime-compatibility": (_CORE + "runtime", _CORE + "swarm/", _CORE + "mcp/", _CORE + "safety/",
                              _CORE + "agent/effect", _CORE + "agent/approval", _CORE + "config_store",
                              _CORE + "sandbox/", _CORE + "shutdown", _CORE + "process", _CORE + "runs/",
                              _CORE + "evaluation", _UI + "hitl", _UI + "approval", "deploy/k8s/",
                              "deploy/kubernetes/", "kazma-gateway/kazma_gateway/agent_handler/hitl",
                              "kazma-cli/kazma_cli/legacy"),
}


def full_plan(reason: str) -> dict:
    """None means the original unrestricted runner. An empty list means zero files."""
    return {"reason": reason, "unit": None, "e2e": None, "jobs": dict.fromkeys(SPECIALISTS, True)}


def workflow_tests() -> dict[str, set[str]]:
    """Read the literal job inventories before installing dependencies.

    test_ci_shards compares this small reader to the parsed YAML run steps.
    """
    jobs: dict[str, set[str]] = {}
    job = ""
    for line in (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8").splitlines():
        header = re.fullmatch(r"  ([\w-]+):", line)
        if header:
            job = header[1]
            jobs[job] = set()
        elif job:
            jobs[job].update(re.findall(r"\btests/(?:e2e/)?test_\w+\.py\b", line.partition("#")[0]))
    return jobs


def specialists(changed: list[str], near: list[str], inputs: dict[str, set[str]]) -> dict[str, bool]:
    import postgres_suite

    inputs = {job: set(files) for job, files in inputs.items()}
    inputs["second-lock-pgvector"] = set(postgres_suite.SETS["second_lock"])
    # Use the same marker reader as the database jobs. Check only the nearby
    # files, including every changed test, instead of parsing the entire tree.
    for name in near:
        source = (REPO / name).read_text(encoding="utf-8")
        for marker in postgres_suite.MARKERS:
            if marker in source and postgres_suite.carries_marker(source, marker):
                inputs[marker].add(name)
    return {job: bool(inputs[job].intersection(near)) or any(n.startswith(paths) for n in changed)
            for job, paths in SPECIALISTS.items()}


def pr_plan(changed: list[str], *, scan: dict[str, list[str]] | None = None) -> dict:
    """One PR policy for Linux, the local preview and Actions. Never trim to Tier 2 time."""
    import fast_test

    roots = fast_test.TEST_DIRS
    if any("\ufffd" in name or name.splitlines() != [name] for name in changed):
        return full_plan("ambiguous diff")
    if len(changed) > 50:
        return full_plan("over 50 changed paths")
    for name in changed:
        if (name in _GLOBAL or Path(name).name in {"conftest.py", "__init__.py", "pyproject.toml", "uv.lock"}
                or name.startswith((".github/workflows/", ".github/actions/"))):
            return full_plan("shared configuration or CI runner")
        if name.endswith(".py"):
            if not (REPO / name).is_file():
                return full_plan("deleted or renamed Python file")
            if name.startswith(tuple(d.rstrip("/") + "/" for d in roots)) and not is_test_file(name, roots):
                return full_plan("shared test helper")
    if scan is None:
        scan = _scan(roots, changed, gates=True)
    if any(n.endswith(".py") for n in scan["unmatched"]):
        return full_plan("no matching unit test for product code")
    all_browsers = bool(scan["unmatched"]) or any(n.startswith(_SHELL) for n in changed)
    inputs = workflow_tests()
    smoke = inputs["playwright-smoke"]
    lifecycle = {n for n in inputs["unified-turn-lifecycle"] if n.startswith("tests/e2e/")}
    if smoke & lifecycle or (smoke | lifecycle) != set(scan["browser"]):
        raise ValueError("browser inventory differs from ci.yml")
    changelog = {p.relative_to(REPO).as_posix() for p in (REPO / "tests").glob("test_changelog*.py")}
    units = sorted(MANDATORY.union(changelog, scan["near"], scan["gates"]))
    missing = [n for n in units if not (REPO / n).is_file()]
    if missing:
        raise ValueError(f"Missing selected tests: {missing}")
    plan = {"reason": "affected units, all browsers" if all_browsers else "affected",
            "unit": units, "e2e": None if all_browsers else sorted(smoke.intersection(scan["browser near"])),
            "jobs": specialists(changed, scan["near"], inputs)}
    # Keep the single environment value below the Linux argument limit.
    return full_plan("selection too large to transmit") if len(json.dumps(plan)) > 90000 else plan


def plan_files(base: str, near_minutes: float, *, gates: bool = False) -> dict[str, list[str]]:
    """Cache the expensive dependency scan only. Always budget against the current timings."""
    import ci_shards
    import fast_test

    changed = changed_files(base)
    roots = fast_test.TEST_DIRS
    key = _plan_key(roots, changed, gates)
    cache = wt_pytest.temp_root() / "kazma-prepush" / "plan-cache.json"
    try:
        entries = json.loads(cache.read_text(encoding="utf-8"))
        if not isinstance(entries, dict):
            entries = {}
    except (OSError, ValueError):
        entries = {}
    plan = entries.get(key)
    if not isinstance(plan, dict) or not all(
        isinstance(plan.get(k), list) and all(isinstance(n, str) for n in plan[k])
        for k in ("near", "gates", "browser", "browser near", "unmatched")
    ):
        plan = _scan(roots, changed, gates)
        entries[key] = plan
        # Concurrent clones may evict an entry, but never see a partial write.
        temp = cache.with_suffix(f".{os.getpid()}.tmp")
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(dict(list(entries.items())[-12:])), encoding="utf-8")
            temp.replace(cache)
        except OSError as exc:
            print(f"[prepush] could not cache plan: {exc}", file=sys.stderr)
            temp.unlink(missing_ok=True)
    near, left = cut_to_budget(plan["near"], ci_shards.load_table("unit"), near_minutes * 60)
    return {**plan, "changed": changed, "near": near, "left": left}


def choose_parts(only: str | None, skip: str | None) -> list[str]:
    def parse(text: str) -> list[str]:
        names = [n.strip() for n in text.split(",") if n.strip()]
        unknown = sorted(set(names) - set(PARTS))
        if unknown:
            raise SystemExit(f"[prepush] no such part: {', '.join(unknown)} (parts: {', '.join(PARTS)})")
        return names

    chosen = parse(only) if only else list(DEFAULT_PARTS)
    left_out = parse(skip) if skip else []
    return [p for p in PARTS if p in chosen and p not in left_out]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--base", default="origin/main", help="what the change is measured against")
    ap.add_argument("--commit", action="store_true", help="compatibility alias for the Tier 2 defaults")
    ap.add_argument("--near", action="store_true", help="only the browser files near the change")
    ap.add_argument("--all-browsers", action="store_true",
                    help="explicitly run every browser file")
    ap.add_argument("--only", default=None, metavar="PARTS", help=f"only these parts: {','.join(PARTS)}")
    ap.add_argument("--skip", default=None, metavar="PARTS", help="every part but these")
    ap.add_argument("--whole", action="store_true", help="the whole suite in the Linux container")
    ap.add_argument("--gates-here", action="store_true", help="the source-reading gates here as well as on Linux")
    ap.add_argument("--near-minutes", type=float, default=NEAR_MINUTES,
                    help="affected test budget in CI minutes (default %(default)s)")
    ap.add_argument("--processes", type=int, default=None, help="pytest processes of the tests part")
    ap.add_argument("--browsers", type=int, default=None, help="browser files at a time")
    ap.add_argument("--cores", type=int, default=None,
                    help="use at most this many CPU cores, 0 for all (default: the machine's setting in the main "
                         "checkout's .kazma/fast_test.json, else all); split between here and the Linux container")
    ap.add_argument("--list", action="store_true", help="say what would run, and run nothing")
    return ap


def selected_parts(args: argparse.Namespace) -> list[str]:
    parts = choose_parts(args.only, args.skip)
    for required, active in (("linux", args.whole or args.gates_here),
                             ("tests", args.gates_here), ("browser", args.all_browsers or args.near)):
        if active and required not in parts:
            if args.only or required in (args.skip or "").split(","):
                raise SystemExit(f"[prepush] conflicting options exclude {required}")
            parts.append(required)
    if not parts:
        raise SystemExit("[prepush] no parts selected")
    return parts


def heavy(args: argparse.Namespace, parts: list[str]) -> bool:
    return "linux" in parts or args.whole or args.all_browsers or args.near_minutes > 5


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    parts = selected_parts(args)

    python = find_python()
    prepare_environment(python)
    if argv is None and Path(sys.executable).resolve() != python.resolve():
        return subprocess.call([str(python), "-P", str(Path(__file__).resolve()), *sys.argv[1:]], cwd=REPO)
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(errors="replace")

    needs_lock = not args.list and heavy(args, parts)
    with only_one(required=needs_lock) as alone:
        if not args.list:
            running = other_runs(required=True) if needs_lock and alone else []
            if not alone:
                running.append("another heavy prepush")
            if running:
                print(f"[prepush] refused: {'; '.join(running)} is running. One at a time.")
                return 2
            wrong = imports_this_checkout(python)
            if wrong:
                print(f"[prepush] refused: {wrong}")
                return 2
        return run_parts(args, parts)


def run_parts(args: argparse.Namespace, parts: list[str]) -> int:
    started = time.monotonic()
    lower_priority()
    quiet = quiet_cores(args.cores, os.cpu_count() or 1, "linux" in parts)
    if not args.list:
        quiet = hold(quiet)
    plan = plan_files(args.base, args.near_minutes, gates=args.list or "linux" in parts or args.whole)
    every_browser = args.all_browsers
    browser = plan["browser"] if every_browser else plan["browser near"]
    tests = sorted({*plan["near"], *(plan["gates"] if args.gates_here else [])})
    all_near = plan["near"] + plan["left"]
    selection = None
    if args.list or ("linux" in parts and not args.whole):
        selection = pr_plan(plan["changed"], scan={**plan, "near": all_near})
    linux = None if args.whole or selection is None else selection["unit"]
    count = sized(parts, linux is None and "linux" in parts, available_gb(), quiet)
    count = {**count, "tests": args.processes or count["tests"], "browser": args.browsers or count["browser"]}
    print(f"[prepush] {len(plan['changed'])} files changed against {args.base}: {len(plan['near'])} test files near them, "
          f"{len(plan['gates'])} source and register gates, {len(browser)} browser files; parts: {', '.join(parts)}", flush=True)
    if quiet.held or quiet.note:
        print(quiet.line() if quiet.held else f"[prepush] {quiet.note}", flush=True)
    print("[prepush] at a time: " + ", ".join(f"{p} {n}" for p, n in count.items() if p in parts), flush=True)
    if "browser" in parts and not every_browser:
        print(f"[prepush] browser: {len(browser)} near the change (--all-browsers for every file)", flush=True)
    if "linux" in parts:
        scope = "full suite" if linux is None else f"{len(linux)} PR unit files"
        print(f"[prepush] linux: {scope} on Docker Desktop")
    if plan["left"] and "tests" in parts:
        print(f"[prepush] tests: {len(plan['left'])} more files outside the handoff budget "
              f"(--near-minutes {args.near_minutes:g}): {', '.join(plan['left'][:5])}...")
    for name in untracked_files():
        print(f"[prepush] git does not track {name}: the gates that read git do not see it (git add it)")
    if any(Path(n).name == "conftest.py" for n in plan["changed"]):
        print("[prepush] a conftest.py changed. CI runs the full suite on the pull request.")
    if args.list:
        import ci_shards

        print("[prepush] PR plan: " + ci_shards.describe(selection))
        for kind in ("unit", "e2e"):
            if selection[kind] is not None:
                print(f"PR {kind}: " + ", ".join(selection[kind]))
        for title in ("near", "gates", "left"):
            print(f"\n{title}:\n  " + "\n  ".join(plan[title] or ["none"]))
        print("\nbrowser:\n  " + "\n  ".join(browser or ["none"]))
        return 0

    shutil.rmtree(LOG_DIR, ignore_errors=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    slower = quiet.host_factor()
    work = {
        "tests": lambda p: run_tests(p, tests, count["tests"], plan["near"], quiet),
        "linux": lambda p: run_linux(p, linux or [], count["linux"], linux is None, all_near, quiet),
        "browser": lambda p: run_browser(p, browser, count["browser"], quiet),
        "ruff": lambda p: run_commands(p, [locked_tool("lint", c) for c in ci_commands("lint", "ruff")], slower),
        "bandit": lambda p: run_commands(p, [locked_tool("scan", c) for c in ci_commands("security", "bandit")], slower),
        "readme": lambda p: run_commands(p, [[py, "-P", "scripts/generate_metrics.py", "--check-readme"],
                                             [py, "-P", "scripts/check_js_syntax.py"], [py, "-P", "scripts/agents_md.py", "check"]],
                                         slower),
    }
    empty = {"tests": not tests, "linux": linux == [], "browser": not browser}

    def one(name: str) -> Part:
        part = Part(name)
        begun = time.monotonic()
        try:
            if empty.get(name):
                part.ok, part.note = True, "nothing near the change"
            else:
                work[name](part)
        except Exception as exc:  # noqa: BLE001 - a part that breaks is a part that failed, said
            part.ok, part.failures = False, f"{type(exc).__name__}: {exc}"
        part.seconds = time.monotonic() - begun
        print(f"[prepush] {name}: {'ok' if part.ok else 'FAILED'} in {part.seconds:.0f} s ({part.note or 'see below'})",
              flush=True)
        return part

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(parts) or 1) as pool:
            done = list(pool.map(one, parts))
    except KeyboardInterrupt:
        stop_everything()
        raise
    failed = [p for p in done if not p.ok]
    for part in failed:
        print(f"\n[prepush] ===== {part.name} FAILED (all of it: {part.log}) =====\n{part.failures[:12000]}")
    print(f"\n[prepush] {'FAILED: ' + ', '.join(p.name for p in failed) if failed else 'all ok'} "
          f"in {(time.monotonic() - started) / 60:.1f} minutes")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
