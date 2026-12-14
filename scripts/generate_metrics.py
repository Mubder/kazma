#!/usr/bin/env python
"""Generate Kazma repository metrics.

Counts Python LOC, files, tests, classes/functions, non-Python assets, and git
history from **git-tracked** files only (so the numbers are stable and
reproducible regardless of local clutter like ``.pytest_tmp_*`` dirs).

Outputs a Markdown table to stdout that can be pasted into ``METRICS.md``, or
written directly with ``--write``. ``--out-dir`` writes the pair the website
reads (``METRICS.md`` for people, ``metrics.json`` for its build) somewhere
else, without touching the repository; the Sync Metrics workflow uses it.

Usage:
    python scripts/generate_metrics.py            # print to stdout
    python scripts/generate_metrics.py --check    # exit 1 if METRICS.md differs from a fresh run
    python scripts/generate_metrics.py --write    # update METRICS.md (and README's numbers)
    python scripts/generate_metrics.py --out-dir DIR --require-collected
                                                  # METRICS.md + metrics.json for the website

From the project root:
    .venv/Scripts/python.exe scripts/generate_metrics.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from datetime import UTC, date, datetime
from pathlib import Path

# ── Configuration ────────────────────────────────────────────────────────────

#: The product packages, each a top-level folder. ``kazma-memory`` was retired
#: (V2 memory lives in ``kazma_core.memory``); it stayed on this list with 0
#: files and made the metrics say "Source (7 packages)" of a six-package repo.
#: tests/test_generate_metrics.py fails when an entry names no folder.
PACKAGES = [
    "kazma-core",
    "kazma-gateway",
    "kazma-ui",
    "kazma-tui",
    "kazma-skills",
    "kazma-cli",
]

REPO_ROOT = Path(__file__).resolve().parent.parent
METRICS_FILE = REPO_ROOT / "METRICS.md"
METRICS_JSON_NAME = "metrics.json"
COLLECTION_RECEIPT = "tests/fixtures/repository_metrics_collection.json"


def collection_fingerprint() -> str:
    """Hash tracked collection inputs; independent of merge-only HEAD changes."""
    digest = hashlib.sha256()
    config = REPO_ROOT / "pyproject.toml"
    settings = tomllib.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    options = settings.get("tool", {}).get("pytest", {}).get("ini_options", {})
    roots = tuple(f"{path.rstrip('/')}/" for path in ("tests", *options.get("testpaths", [])))
    for name in sorted(git_files("*")):
        if name == COLLECTION_RECEIPT:
            continue
        if not (name.startswith(roots) or Path(name).name == "conftest.py" or name == "pyproject.toml"):
            continue
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256((REPO_ROOT / name).read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def collection_receipt(metrics: dict, fingerprint: str) -> dict:
    """Provenance for a successful collection, never a test-pass certificate."""
    return {"schema_version": 1, "input_sha256": fingerprint,
            "collected_tests": metrics["tests"]["collected"],
            "source_commit": metrics["commit"]["sha"],
            "measured_at": datetime.now(UTC).isoformat(),
            "python": platform.python_version(), "platform": platform.system(),
            "command": "pytest --collect-only -q -p no:cacheprovider --ignore=tests/e2e",
            "meaning": "Collected cases, including parameterization; not passing tests."}

#: Layout version of ``metrics.json``, the file the website's build reads.
#: Adding a key is compatible; renaming, removing or changing what a key
#: means is not -- bump this, and the website refuses the file until it is
#: taught the new layout (docs/docs/ops/website-metrics.md). The layout is
#: frozen in tests/test_generate_metrics.py.
SCHEMA_VERSION = 1

#: Ceiling for ``pytest --collect-only``: it takes seconds (6 s locally; the
#: whole generator ran in 8 s in CI on 2026-09-27); the ceiling only stops a
#: hung import.
COLLECT_TIMEOUT_S = 600

#: Browser tests, not counted as "collected" (see count_collected_tests).
E2E_DIR = "tests/e2e"

# Regex patterns counted per-file
RE_DEF = re.compile(r"^\s*def\s+\w+", re.M)
RE_ASYNC_DEF = re.compile(r"^\s*async\s+def\s+\w+", re.M)
RE_CLASS = re.compile(r"^\s*class\s+\w+", re.M)
RE_TEST_DEF = re.compile(r"^\s*def\s+test_", re.M)
RE_TEST_ASYNC = re.compile(r"^\s*async\s+def\s+test_", re.M)
RE_TEST_CLASS = re.compile(r"^\s*class\s+Test\w+", re.M)


# ── Git helpers ──────────────────────────────────────────────────────────────


def git(*args: str) -> str:
    """Run a git command in REPO_ROOT and return stdout as text."""
    return subprocess.check_output(
        ["git", *args], cwd=str(REPO_ROOT), text=True, errors="replace"
    ).strip()


def git_files(pattern: str = "*.py") -> list[str]:
    """List git-tracked files matching a pattern."""
    out = git("ls-files", "-z", pattern)
    return [f for f in out.split("\0") if f.strip()]


# Account names / email fragments that signal automation, not a human. A commit
# is dropped when its author name OR email matches any of these (case-blind).
_BOT_AUTHORS: frozenset[str] = frozenset(
    {
        "copilot-swe-agent[bot]",
        "github-actions[bot]",
        "kazma-agent[bot]",
        "kazma-agent",
        "qwen.ai[bot]",
        "openresearch",
        "semantic-release",
        "dependabot[bot]",
        "dependabot-preview[bot]",
    }
)
# Email substrings that mark a bot/app account (GitHub apps all use "[bot]" in
# their no-reply address; semantic-release uses a bare local-part).
_BOT_EMAIL_FRAGMENTS: tuple[str, ...] = ("[bot]", "copilot@", "qwenlm-intl@", "bot@openresearch.sh")


def _is_bot(name: str, email: str) -> bool:
    """True if this commit author is automation rather than a human."""
    nl, el = name.lower(), email.lower()
    if nl.endswith("[bot]") or nl in _BOT_AUTHORS:
        return True
    if any(bot in el for bot in _BOT_EMAIL_FRAGMENTS):
        return True
    # GitHub-app no-reply addresses: the local part carries "+<name>[bot]".
    if "@users.noreply.github.com" in el and "+kazma-agent" in el:
        return True
    return False


# Some authors commit under several emails that git (unlike GitHub) cannot know
# belong to one account — e.g. a personal address, a custom domain, and a
# placeholder like "your-email@example.com", all from the same maintainer.
# Map every known address for such a person to a single canonical login so they
# count once, mirroring GitHub's account-merge behaviour. Edit this when you
# adopt a new commit identity.
#
# Only PUBLIC addresses belong here (GitHub no-reply addresses, the project's
# own domain, placeholders): this file is in a public repository. A personal
# address is given on the maintainer's own machine instead, in
# ``ALIASES_ENV`` (see ``_email_aliases``); tests/test_no_personal_addresses.py
# fails on a personal commit address in any tracked file.
_EMAIL_ALIASES: dict[str, str] = {
    # Mubder / Alfaris — one maintainer across many local git configs.
    "mubder@users.noreply.github.com": "mubder",
    "46130504+mubder@users.noreply.github.com": "mubder",
    "admin@kazma.ai": "mubder",
    "your-email@example.com": "mubder",
    "balfaris@users.noreply.github.com": "mubder",
}

#: Personal commit addresses, set on the maintainer's machine (never in this
#: file): comma-separated ``address=login`` pairs, e.g.
#: ``someone@example.org=mubder``. Read only by the offline fallback of
#: ``count_human_contributors``; without it that fallback counts each such
#: address as its own contributor (the GitHub API path, used whenever GitHub
#: answers, does not read it).
ALIASES_ENV = "KAZMA_METRICS_AUTHOR_ALIASES"


def _email_aliases() -> dict[str, str]:
    """The public alias map plus the pairs in ``ALIASES_ENV``, lower-cased.

    A pair without ``=``, or with an empty side, is ignored: a mistyped
    setting can cost an offline count one merge, never fail the generator.
    """
    aliases = dict(_EMAIL_ALIASES)
    for pair in os.environ.get(ALIASES_ENV, "").split(","):
        address, sep, login = pair.partition("=")
        address, login = address.strip().lower(), login.strip()
        if sep and address and login:
            aliases[address] = login
    return aliases


def count_human_contributors() -> int:
    """Count contributors, matching what GitHub's Contributors page shows.

    The naive ``git shortlog -sne HEAD`` line count over-reports badly: it
    groups by raw email, so a single author spread across several addresses
    (personal gmail, ``+ID@users.noreply.github.com``, custom domains, a local
    placeholder) counts many times — the website was showing ~19 while GitHub's
    Contributors tab shows far fewer for exactly this reason.

    Git history alone *cannot* reproduce GitHub's number reliably — GitHub also
    attributes contributors from merged PRs and squash-merges that aren't all
    reachable as authors in ``HEAD``. So we prefer GitHub's own Contributors
    API (the source of truth) when reachable, and fall back to a best-effort
    git-based dedup when offline or unauthenticated.

    The count includes bot/app contributors (Copilot, kazma-agent, …) the way
    GitHub's Contributors page does — it does NOT exactly equal the page's
    number (GitHub's page count isn't exposed via any API), but it tracks the
    same definition of "who appears on the contributors list".

    Priority:
      1. GitHub ``/repos/{owner}/{repo}/contributors`` API — count all entries
         (Users + bots). Needs network; honours the ``GH_TOKEN``/
         ``GITHUB_TOKEN`` env var if set for higher rate limits.
      2. Offline fallback: dedupe by canonical identity (alias map → GitHub
         login from no-reply address → raw email) after excluding bots.
    """
    api_count = _count_contributors_via_api()
    if api_count is not None:
        return api_count

    # Offline fallback: %ae=author email, %an=author name; one line per commit.
    raw = git("log", "--format=%ae%x09%an", "HEAD")
    aliases = _email_aliases()
    identities: set[str] = set()
    for line in raw.splitlines():
        if "\t" not in line:
            continue
        email, name = line.split("\t", 1)
        email_l = email.strip().lower()
        if _is_bot(name.strip(), email_l):
            continue
        if email_l in aliases:
            identities.add(aliases[email_l])
            continue
        # Canonical GitHub no-reply addresses encode the login.
        login = None
        if "@users.noreply.github.com" in email_l:
            local = email_l.split("@", 1)[0]
            if "+" in local:
                login = local.split("+", 1)[1]  # "46130504+mubder" → "mubder"
            elif local and not local.isdigit():
                login = local  # "mubder" (no id prefix)
        identities.add(login if login else email_l)
    return len(identities)


# GitHub repo the metrics describe. Used for the Contributors API lookup.
_GITHUB_REPO = "KazmaAI/kazma"


def _count_contributors_via_api() -> int | None:
    """Return the contributor count from GitHub's Contributors API, or ``None``
    if unreachable (offline, rate-limited, non-200). Counts all entries — Users
    AND bots — matching what GitHub's Contributors page lists (the page shows
    Copilot / kazma-agent / etc. too)."""
    url = f"https://api.github.com/repos/{_GITHUB_REPO}/contributors?per_page=100&anon=false"
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "kazma-generate-metrics",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    # The contributors list may span multiple pages; follow Link rel="next".
    users = 0
    visited = set()
    try:
        while url and url not in visited:
            visited.add(url)
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 — fixed GitHub host
                if resp.status != 200:
                    return None
                page = json.loads(resp.read().decode("utf-8", "replace"))
                # Count every entry on the contributors list (Users + bots),
                # matching GitHub's Contributors page (which lists Copilot,
                # kazma-agent, etc. too).
                users += len(page)
                link = resp.headers.get("Link", "")
                next_url = _next_link(link)
                url = next_url
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
    return users


def _next_link(link_header: str) -> str | None:
    """Extract the rel="next" URL from a GitHub Link header, if present."""
    if not link_header:
        return None
    for part in link_header.split(","):
        if 'rel="next"' in part:
            start = part.find("<")
            end = part.find(">")
            if start != -1 and end != -1:
                return part[start + 1 : end]
    return None


# ── Counting ─────────────────────────────────────────────────────────────────


def count_lines(paths: list[str]) -> tuple[int, int, int]:
    """Return (total, blank, comment) line counts for the given file paths.

    comment = lines whose first non-whitespace char is ``#``.
    code = total - blank (includes comments, per the cloc convention; callers
    that want pure code subtract comments themselves).
    """
    total = blank = comment = 0
    for rel in paths:
        path = REPO_ROOT / rel
        try:
            with open(path, "rb") as fh:
                for raw in fh:
                    total += 1
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        blank += 1
                    elif line.startswith("#"):
                        comment += 1
        except OSError:
            # File may have been removed between ls-files and read; skip it.
            pass
    return total, blank, comment


def count_patterns(paths: list[str], *patterns: re.Pattern) -> list[int]:
    """Count regex matches across the given files. Returns one count per pattern."""
    counts = [0] * len(patterns)
    for rel in paths:
        try:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, pat in enumerate(patterns):
            counts[i] += len(pat.findall(text))
    return counts


def count_collected_tests() -> tuple[int, str]:
    """Return ``(count, problem)``: how many tests pytest collects at runtime
    (the real count, including ``@pytest.mark.parametrize`` expansion), or 0
    and the reason it could not tell. The static ``def test_*`` count
    under-reports for exactly that reason — one parametrized function can
    produce dozens of collected cases.

    Runs ``pytest --collect-only -q`` and parses the trailing
    ``"N tests collected"`` summary. The reason matters: the Sync Metrics
    workflow ran this for two months in a job that had not installed the
    project, got 0 every time, and published "Collected at runtime: n/a" with
    nothing saying why (``--require-collected`` now fails such a run with it).

    Prefers the repo's own ``.venv`` interpreter (where the project's pytest is
    installed) so the result reflects the project's real test suite rather than
    whatever ``python`` happens to be on PATH in the build environment.
    """
    venv_python = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    py = venv_python if (REPO_ROOT / ".venv" / "Scripts" / "python.exe").exists() else sys.executable
    try:
        # The suite scripts/fast_test.py runs: tests/e2e (Playwright, their
        # own CI job) are left out. An environment without Playwright cannot
        # collect them, so counting them made the figure depend on where it
        # was measured -- 59 of 11,530 on 2026-09-28, most of the README
        # gate's slack between a development machine and CI.
        out = subprocess.run(
            [py, "-P", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
             f"--ignore={E2E_DIR}"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=COLLECT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return 0, f"pytest --collect-only did not finish in {COLLECT_TIMEOUT_S}s"
    except (OSError, subprocess.SubprocessError) as exc:
        return 0, f"pytest --collect-only could not start: {exc}"
    if out.returncode != 0:
        tail = "\n".join((out.stdout + out.stderr).strip().splitlines()[-15:])
        return 0, f"pytest --collect-only exited {out.returncode}; partial counts are not accepted:\n{tail}"
    # pytest prints the summary to stderr; check both streams. The line can read
    # Only successful collections reach this parser; partial error counts fail above.
    for stream in (out.stderr, out.stdout):
        m = re.search(r"(\d+)\s+tests?\s+collected", stream)
        if m:
            return int(m.group(1)), ""
    tail = "\n".join((out.stdout + out.stderr).strip().splitlines()[-15:])
    return 0, f"pytest --collect-only exited {out.returncode} with no count:\n{tail}"


def bucket(files: list[str], prefixes: list[str]) -> list[str]:
    return [f for f in files if any(f.startswith(p + "/") for p in prefixes)]


# ── Metric collection ────────────────────────────────────────────────────────


def collect(runtime_tests: bool = True) -> dict:
    """Measure the repository. ``runtime_tests=False`` skips the pytest
    collection (tests that only need the static counts)."""
    py = git_files("*.py")
    src = bucket(py, PACKAGES)
    # Tests live both in the root suite AND in per-package _tests directories
    # (kazma_core_tests/, kazma_gateway_tests/, kazma_ui_tests/, kazma_tui_tests/).
    test_files = [
        f for f in py
        if f.startswith("tests/")
        or f.startswith("loadtests/")
        or any(part.endswith("_tests") for part in Path(f).parts[:-1])
    ]
    examples = [f for f in py if f.startswith("examples/")]
    archive = [f for f in py if f.startswith("archive/")]
    scripts = [f for f in py if f.startswith("scripts/")]
    root_py = [f for f in py if "/" not in f]

    m: dict = {}

    # ── Python totals ──
    t, b, c = count_lines(py)
    m["python"] = {
        "files": len(py),
        "total": t,
        "blank": b,
        "comment": c,
        "code": t - b,           # non-blank (includes comments)
        "pure_code": t - b - c,  # non-blank, non-comment
    }

    # ── Per-area LOC ──
    m["areas"] = {}
    for name, files in [
        ("source", src),
        ("tests", test_files),
        ("examples", examples),
        ("archive", archive),
        ("scripts", scripts),
        ("root", root_py),
    ]:
        at, ab, ac = count_lines(files)
        m["areas"][name] = {"files": len(files), "total": at, "code": at - ab - ac}

    # ── Per-package LOC ──
    m["packages"] = {}
    for pkg in PACKAGES:
        pf = [f for f in py if f.startswith(pkg + "/")]
        pt, pb, pc = count_lines(pf)
        m["packages"][pkg] = {"files": len(pf), "total": pt, "code": pt - pb - pc}

    # ── Tests ──
    tdefs = count_patterns(test_files, RE_TEST_DEF, RE_TEST_ASYNC, RE_TEST_CLASS)
    # Runtime-collected count (the real number pytest would run, including
    # @pytest.mark.parametrize expansion). The static def count above is a
    # source-level count and under-reports; this is the figure that should face
    # users. 0 when pytest isn't installed or collection fails (the reason is
    # kept), so the static count remains available as a fallback
    # (test_functions_total).
    if runtime_tests:
        collected, collect_problem = count_collected_tests()
    else:
        collected, collect_problem = 0, "runtime collection not requested"
    m["tests"] = {
        "files": len(test_files),
        "test_def": tdefs[0],
        "test_async_def": tdefs[1],
        "test_class": tdefs[2],
        "test_functions_total": tdefs[0] + tdefs[1],
        "collected": collected,
        "collect_problem": collect_problem,
    }

    # ── Source structure ──
    sdefs = count_patterns(src, RE_DEF, RE_ASYNC_DEF, RE_CLASS)
    m["source_structure"] = {
        "def": sdefs[0],
        "async_def": sdefs[1],
        "class": sdefs[2],
    }

    # ── Non-Python assets ──
    m["assets"] = {
        "js": len(git_files("kazma-ui/**/*.js")),
        "tsx": len(git_files("*.tsx")),
        "css": len(git_files("*.css")),
        "html": len([f for f in git_files("**/*.html") if "node_modules" not in f]),
        "yaml": len(
            [
                f
                for f in (git_files("*.yaml") + git_files("*.yml"))
                if "node_modules" not in f
            ]
        ),
        "json": len(
            [
                f
                for f in (git_files("*.json") + git_files("**/*.json"))
                if "node_modules" not in f and "package-lock" not in f
            ]
        ),
        "md": len(git_files("*.md") + git_files("**/*.md")),
        "svg": len(git_files("**/*.svg")),
    }

    # JS LOC
    js_files = git_files("kazma-ui/**/*.js")
    js_t, _, _ = count_lines(js_files)
    m["assets"]["js_loc"] = js_t

    # ── Git history ──
    m["git"] = {
        "commits": int(git("rev-list", "--count", "HEAD") or 0),
        "branches": len(git("branch").splitlines()),
        "tags": len(git("tag").splitlines()) if git("tag") else 0,
        # Bots excluded + one person's many email aliases merged → matches
        # GitHub's Contributors tab (was inflating to ~19 from shortlog -sne).
        "contributors": count_human_contributors(),
    }

    # ── Largest Python files ──
    sizes: list[tuple[str, int]] = []
    for rel in py:
        try:
            n = sum(1 for _ in open(REPO_ROOT / rel, "rb"))
            sizes.append((rel, n))
        except OSError:
            pass
    sizes.sort(key=lambda x: x[1], reverse=True)
    m["largest_files"] = sizes[:15]

    # ── Versions (for the drift note) ──
    m["versions"] = read_versions()

    sha, short, subject, day = git(
        "log", "-1", "--format=%H%x00%h%x00%s%x00%ad", "--date=short"
    ).split("\0")
    m["commit"] = {"sha": sha, "short": short, "subject": subject, "date": day}
    m["head"] = f"{short} {subject} ({day})"
    m["generated"] = date.today().isoformat()
    return m


def read_versions() -> dict[str, str]:
    """Read version strings from the known sources to flag drift."""
    v = {"pyproject": "?", "kazma_yaml": "?", "cli": "?"}
    try:
        txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', txt, re.M)
        if match:
            v["pyproject"] = match.group(1)
    except OSError:
        pass
    try:
        txt = (REPO_ROOT / "kazma.yaml").read_text(encoding="utf-8")
        match = re.search(r"^\s*version:\s*(\S+)", txt, re.M)
        if match:
            v["kazma_yaml"] = match.group(1)
    except OSError:
        pass
    # cli --help string: read the source directly and find a version literal
    # (best-effort, non-fatal)
    v["cli"] = _read_cli_version()
    return v


def _read_cli_version() -> str:
    """Scan kazma_cli/main.py for a version string shown in --help text."""
    candidates = [
        REPO_ROOT / "kazma-cli" / "kazma_cli" / "main.py",
        REPO_ROOT / "kazma_cli" / "main.py",
    ]
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Look for "Kazma CLI vX.Y.Z" style strings or version = "X.Y.Z"
        match = re.search(r"[Vv]ersion[:\s]*v?(\d+\.\d+\.\d+)", text)
        if not match:
            match = re.search(r'CLI\s+v?(\d+\.\d+\.\d+)', text)
        if match:
            return match.group(1)
        break
    return "n/a"


# ── Markdown rendering ───────────────────────────────────────────────────────


def render(m: dict) -> str:
    py = m["python"]
    lines = [
        "# Repository Metrics",
        "",
        "> Auto-generated by `scripts/generate_metrics.py` — run `python scripts/generate_metrics.py --write` to refresh.",
        f"> **Last updated:** {m['generated']} · HEAD: `{m['head']}`",
        "",
        "All figures are derived from **git-tracked** files, so they are stable and reproducible regardless of local build artifacts (`.venv/`, `.pytest_tmp_*`, caches).",
        "",
        "## Python — headline",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Total `.py` files | **{py['files']:,}** |",
        f"| Total lines | **{py['total']:,}** |",
        f"| Pure code lines | {py['pure_code']:,} ({pct(py['pure_code'], py['total'])}) |",
        f"| Blank lines | {py['blank']:,} ({pct(py['blank'], py['total'])}) |",
        f"| Comment/doc lines | {py['comment']:,} ({pct(py['comment'], py['total'])}) |",
        "",
        "## By area",
        "",
        "| Area | Files | Total LOC |",
        "|---|---:|---:|",
    ]
    for name in ["source", "tests", "examples", "archive", "scripts", "root"]:
        a = m["areas"][name]
        label = {
            "source": f"Source ({len(m['packages'])} packages)",
            "tests": "tests/ + loadtests/",
            "root": "root *.py",
        }.get(name, name + "/")
        lines.append(f"| {label} | {a['files']:,} | {a['total']:,} |")

    lines += [
        "",
        "## LOC per package",
        "",
        "| Package | Files | Total LOC | Code LOC |",
        "|---|---:|---:|---:|",
    ]
    for pkg, p in m["packages"].items():
        lines.append(f"| `{pkg}` | {p['files']:,} | {p['total']:,} | {p['code']:,} |")

    src = m["areas"]["source"]
    tests = m["areas"]["tests"]
    ratio = (tests["total"] / src["total"]) if src["total"] else 0
    t = m["tests"]
    lines += [
        "",
        "## Tests",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Test files | **{t['files']:,}** |",
        f"| Collected at runtime | **{t['collected']:,}** |" if t["collected"] else "| Collected at runtime | n/a |",
        f"| `def test_*` functions | {t['test_def']:,} |",
        f"| `async def test_*` functions | {t['test_async_def']:,} |",
        f"| `Test*` classes | {t['test_class']:,} |",
        f"| Total test functions | {t['test_functions_total']:,} |",
        f"| Test LOC | {tests['total']:,} |",
        f"| Test-to-source LOC ratio | ~{ratio:.2f}:1 |",
        "",
        "> **Collected at runtime** is the real test count the main suite runs",
        "> (`pytest --collect-only`, `tests/e2e` browser tests excluded as",
        "> `scripts/fast_test.py` excludes them), including `@pytest.mark.parametrize`",
        "> expansion.",
        "> The `def test_*` / Total test functions counts are static source greps,",
        "> so they under-report — one parametrized function produces many cases.",
        "",
        "## Source structure",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| `def` functions | {m['source_structure']['def']:,} |",
        f"| `async def` functions | {m['source_structure']['async_def']:,} |",
        f"| Classes | {m['source_structure']['class']:,} |",
        "",
        "## Non-Python assets",
        "",
        "| Type | Files |",
        "|---|---:|",
    ]
    a = m["assets"]
    asset_rows = [
        ("JavaScript (UI static)", a["js"], True),
        ("HTML templates", a["html"], False),
        ("YAML/YML config", a["yaml"], False),
        ("Markdown", a["md"], False),
        ("TSX (docs site)", a["tsx"], False),
        ("CSS", a["css"], False),
        ("JSON", a["json"], False),
        ("SVG", a["svg"], False),
    ]
    for label, count, _ in asset_rows:
        lines.append(f"| {label} | {count:,} |")
    lines += [
        "",
        f"| JS LOC (UI static) | **{a['js_loc']:,}** |",
        "",
        "## Git history",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Commits | **{m['git']['commits']:,}** |",
        f"| Contributors | {m['git']['contributors']:,} |",
        f"| Branches | {m['git']['branches']:,} |",
        f"| Tags | {m['git']['tags']:,} |",
        "",
        "## Largest Python files (top 15)",
        "",
        "| File | Lines |",
        "|---|---:|",
    ]
    for rel, n in m["largest_files"]:
        lines.append(f"| `{rel}` | {n:,} |")

    # Version drift note
    v = m["versions"]
    drift = len({v["pyproject"], v["kazma_yaml"], v["cli"]} - {"?", "n/a"}) > 1
    lines += [
        "",
        "## Version status",
        "",
        f"- `pyproject.toml`: **{v['pyproject']}**",
        f"- `kazma.yaml` `agent.version`: **{v['kazma_yaml']}**",
        f"- CLI help string: **{v['cli']}**",
    ]
    if drift:
        lines.append("")
        lines.append(
            "> ⚠ **Version drift detected** — these strings are independent and "
            "should be reconciled."
        )

    lines += [
        "",
        "---",
        "",
        "## How to update this file",
        "",
        "```bash",
        "# from the repo root, using the project venv:",
        ".venv/Scripts/python.exe scripts/generate_metrics.py          # print to stdout",
        ".venv/Scripts/python.exe scripts/generate_metrics.py --write   # update METRICS.md in place",
        ".venv/Scripts/python.exe scripts/generate_metrics.py --check   # exit 1 if it differs from a fresh run",
        "```",
        "",
        "The generator counts **git-tracked** files only via `git ls-files`, so deleting or "
        "adding source is reflected immediately after a commit. Regenerate after any structural "
        "change (new package, large refactor, test additions).",
        "",
        "The website reads `metrics.json`, which the Sync Metrics workflow writes beside a copy "
        "of this file every day (docs/docs/ops/website-metrics.md).",
        "",
    ]
    return "\n".join(lines)


def _known(value: str) -> str | None:
    """A version string, or None where the generator could not read one."""
    return None if value in ("?", "n/a", "") else value


def to_json(m: dict) -> dict:
    """The website's copy of the metrics: the same figures as :func:`render`,
    as numbers under stable keys (layout ``SCHEMA_VERSION``).

    The site parsed METRICS.md's tables by their row labels, so a label edit
    here (a package count in "Source (7 packages)", a bold marker, a thousands
    separator) was a silent change to the site. Keys here only change with a
    new ``SCHEMA_VERSION``. ``tests.collected`` is None when pytest could not
    collect; every other count is an integer.
    """
    py, t, a, g, s = m["python"], m["tests"], m["assets"], m["git"], m["source_structure"]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_on": m["generated"],
        "repository": _GITHUB_REPO,
        "commit": dict(m["commit"]),
        "python": {
            "files": py["files"],
            "lines": py["total"],
            "code_lines": py["pure_code"],
            "blank_lines": py["blank"],
            "comment_lines": py["comment"],
        },
        "areas": {
            name: {"files": area["files"], "lines": area["total"], "code_lines": area["code"]}
            for name, area in m["areas"].items()
        },
        "packages": [
            {"name": name, "files": p["files"], "lines": p["total"], "code_lines": p["code"]}
            for name, p in m["packages"].items()
        ],
        "tests": {
            "files": t["files"],
            "collected": t["collected"] or None,
            "static_functions": t["test_functions_total"],
            "def_functions": t["test_def"],
            "async_def_functions": t["test_async_def"],
            "classes": t["test_class"],
            "lines": m["areas"]["tests"]["total"],
        },
        "source_structure": {
            "functions": s["def"],
            "async_functions": s["async_def"],
            "classes": s["class"],
        },
        "assets": {
            "javascript_files": a["js"],
            "javascript_lines": a["js_loc"],
            "html_files": a["html"],
            "yaml_files": a["yaml"],
            "markdown_files": a["md"],
            "tsx_files": a["tsx"],
            "css_files": a["css"],
            "json_files": a["json"],
            "svg_files": a["svg"],
        },
        "git": {
            "commits": g["commits"],
            "contributors": g["contributors"],
            "branches": g["branches"],
            "tags": g["tags"],
        },
        "largest_python_files": [
            {"path": rel, "lines": n} for rel, n in m["largest_files"]
        ],
        "versions": {
            "pyproject": _known(m["versions"]["pyproject"]),
            "kazma_yaml": _known(m["versions"]["kazma_yaml"]),
            "cli": _known(m["versions"]["cli"]),
        },
    }


def render_json(m: dict) -> str:
    return json.dumps(to_json(m), indent=2, ensure_ascii=False) + "\n"


def pct(part: int, whole: int) -> str:
    return f"{100 * part // whole}%" if whole else "0%"


# ── Main ─────────────────────────────────────────────────────────────────────


README_FILE = REPO_ROOT / "README.md"


def readme_values(m: dict) -> dict[str, str]:
    """The handful of numbers README.md restates from METRICS.md.

    ``tests`` is the count pytest collects (parametrized cases included),
    the figure the website shows. README showed the static ``def test_*``
    count until 2026-09-28: 9,475 beside the website's 11,360 and a suite
    that ran 11,279, so it read as out of date. ``""`` when pytest could not
    collect -- README's test figures are then left as they are.
    """
    py, t, a, g = m["python"], m["tests"], m["assets"], m["git"]
    return {
        "loc_k": f"{round(py['total'] / 1000)}K",
        "code_k": f"{round(py['pure_code'] / 1000)}K",
        "js_k": f"{round(a['js_loc'] / 1000)}K",
        "tests": f"{t['collected']:,}" if t["collected"] else "",
        "test_files": f"{t['files']:,}",
        "commits": f"{g['commits']:,}",
        "packages": str(len(m["packages"])),
    }


def sync_readme(m: dict, text: str) -> str:
    """Rewrite README's headline numbers from *m*.

    README carries `<!-- Metrics auto-verified from METRICS.md -->` above a
    table that nothing actually verified: on 2026-09-16 it advertised 7,346
    tests / 585 files / ~409K LOC / 3,266 commits while METRICS.md said
    7,658 / 606 / 430K / 3,403. For a project whose pitch is "measured, not
    asserted", the badge being the one unmeasured number is the worst
    possible place for drift (audit 2026-09-16 F-7).
    """
    v = readme_values(m)
    subs = [
        (r"(Commits-)[\d%A-Za-z,\.]+?(-6366F1)",
         lambda mm: mm.group(1) + v["commits"].replace(",", "%2C") + "%2B" + mm.group(2)),
        # Headline table row
        (r"\*\*~[\d.]+K LOC\*\* \([\d.]+K Python code \+ [\d.]+K JS\)",
         lambda mm: f"**~{v['loc_k']} LOC** ({v['code_k']} Python code + {v['js_k']} JS)"),
        (r"\*\*[\d,]+\+ commits\*\* across",
         lambda mm: f"**{v['commits']}+ commits** across"),
        # Typed by hand until 2026-09-28, and it said 7 for a year after
        # kazma-memory was retired.
        (r"across \d+ packages", lambda mm: f"across {v['packages']} packages"),
    ]
    if v["tests"]:
        subs += [
            (r"(Tests-)[\d%A-Za-z,\.]+?(-10B981)",
             lambda mm: mm.group(1) + v["tests"].replace(",", "%2C") + mm.group(2)),
            # "test functions" is the static count README showed before.
            (r"\*\*[\d,]+ test(?:s| functions)\*\* \([\d,]+ test files\)",
             lambda mm: f"**{v['tests']} tests** ({v['test_files']} test files)"),
        ]
    for pattern, repl in subs:
        text = re.sub(pattern, repl, text)
    return text


#: How far behind README's commit count may fall before it counts as rot.
#: It is written with a "+" (a LOWER bound), and it increments on every
#: commit, so exact equality is unachievable — see check_readme.
README_COMMIT_SLACK = 250

#: Drift tolerated before README's headline counts count as misleading.
#: Sized to catch the real incident (README said 7,346 tests / ~409K LOC
#: against 7,659 / 430K) while surviving the ordinary case of a commit that
#: adds a few tests before README is regenerated -- and, for the collected
#: count, the environment: CI's Tests job lacks a few optional packages the
#: development venv has, so it collected 16 fewer on 2026-09-27.
README_TEST_SLACK = 75
README_TEST_FILE_SLACK = 10
README_LOC_K_SLACK = 5


def check_readme(m: dict, text: str) -> list[str]:
    """Problems with README's headline metrics, or [] if it is honest.

    Not a plain equality check against :func:`sync_readme`. The first version
    of this gate was, and it failed on essentially every push: the commit
    count increments with each commit, so README goes stale the instant it is
    committed and no amount of regenerating can win that race. A gate that
    cannot be satisfied is a gate people disable — the exact failure this
    audit was about, reintroduced by the fix for it (2026-09-16).

    So each figure is checked against the relation README actually claims:

    * LOC / test counts are stated as facts -> within a small slack (they
      move only on real changes, and `--write` keeps them current). The test
      count is the one pytest collects, so ``m`` must carry a collection;
      without one the check fails with pytest's reason;
    * commits is stated as ``N+`` -> a LOWER BOUND. It may lag, but it may
      never overstate, and it may not rot indefinitely.
    """
    problems: list[str] = []

    # The thing worth catching is README being stale enough to MISLEAD: it
    # advertised 7,346 tests against a real 7,659, and ~409K LOC against 430K.
    # A five-test lag is not that. So: bounded drift, and always fail when
    # README contradicts ITSELF, which no amount of lag can excuse.
    tests_now = m["tests"]["collected"]
    stated_tests = re.search(r"\*\*([\d,]+) tests\*\* \(([\d,]+) test files\)", text)
    if not stated_tests:
        problems.append("could not find the '**N tests** (M test files)' claim")
    elif not tests_now:
        # README states the collected count; a gate that cannot collect
        # cannot check it, and says why rather than passing.
        problems.append(
            "cannot check README's test count: pytest could not collect here:\n"
            + m["tests"]["collect_problem"]
        )
    else:
        claimed = int(stated_tests.group(1).replace(",", ""))
        if abs(claimed - tests_now) > README_TEST_SLACK:
            problems.append(
                f"claims {claimed:,} tests, pytest collects {tests_now:,} here "
                f"({abs(claimed - tests_now):,} out, slack is "
                f"{README_TEST_SLACK}) — regenerate"
            )
    if stated_tests:
        files_claimed = int(stated_tests.group(2).replace(",", ""))
        files_now = m["tests"]["files"]
        if abs(files_claimed - files_now) > README_TEST_FILE_SLACK:
            problems.append(
                f"claims {files_claimed:,} test files, repository has "
                f"{files_now:,} (slack is {README_TEST_FILE_SLACK}) — regenerate"
            )

    loc_k_now = round(m["python"]["total"] / 1000)
    stated_loc = re.search(r"\*\*~([\d.]+)K LOC\*\*", text)
    if not stated_loc:
        problems.append("could not find the '**~NK LOC**' claim")
    elif abs(float(stated_loc.group(1)) - loc_k_now) > README_LOC_K_SLACK:
        problems.append(
            f"claims ~{stated_loc.group(1)}K LOC, repository has ~{loc_k_now}K "
            f"(slack is {README_LOC_K_SLACK}K) — regenerate"
        )

    # The package count moves only when a package is added or retired, so it
    # must be exact (README said 7 packages of a six-package repository).
    stated_packages = re.search(r"across (\d+) packages", text)
    packages_now = len(m["packages"])
    if not stated_packages:
        problems.append("could not find the 'across N packages' claim")
    elif int(stated_packages.group(1)) != packages_now:
        problems.append(
            f"claims {stated_packages.group(1)} packages, the repository has "
            f"{packages_now} — regenerate"
        )

    # Self-consistency is free and no lag excuses it: the badge and the table
    # state the SAME fact, so they must agree with each other exactly.
    badge = re.search(r"Tests-([\d%A-Za-z,\.]+?)-10B981", text)
    if badge and stated_tests:
        badge_n = badge.group(1).replace("%2C", ",")
        if badge_n != stated_tests.group(1):
            problems.append(
                f"the Tests badge says {badge_n!r} but the table says "
                f"{stated_tests.group(1)!r} — README contradicts itself"
            )

    # Commits: a lower bound, so lagging is fine and overstating is not.
    #
    # Skipped entirely on a shallow clone. actions/checkout defaults to
    # fetch-depth 1, where `git rev-list --count HEAD` returns 1 -- so this
    # check called a correct README a liar ("claims 3,415+ commits but the
    # repository has 1") and failed CI on a green suite. Everything else here
    # reads `git ls-files`, which is the index and works shallow; only the
    # commit count needs history. A gate must verify what its environment can
    # actually answer and stay quiet about the rest, rather than fail loudly
    # on a question it had no way to ask (2026-09-16).
    if git("rev-parse", "--is-shallow-repository").strip() == "true":
        print(
            "note: shallow clone — skipping the commit-count check "
            "(set fetch-depth: 0 to include it)",
            file=sys.stderr,
        )
        return problems

    actual_commits = m["git"]["commits"]
    stated = re.search(r"\*\*([\d,]+)\+ commits\*\*", text)
    if not stated:
        problems.append("could not find the '**N+ commits**' claim")
    else:
        claimed = int(stated.group(1).replace(",", ""))
        if claimed > actual_commits:
            problems.append(
                f"claims {claimed:,}+ commits but the repository has "
                f"{actual_commits:,} — a lower bound must not overstate"
            )
        elif actual_commits - claimed > README_COMMIT_SLACK:
            problems.append(
                f"claims {claimed:,}+ commits and the repository has "
                f"{actual_commits:,} ({actual_commits - claimed:,} behind, "
                f"slack is {README_COMMIT_SLACK}) — regenerate"
            )
    return problems


def snapshot_metrics(text: str) -> dict:
    """Read only the published figures that the README repeats."""
    def number(label: str) -> int:
        prefix = f"| {label} | "
        cells = [line[len(prefix):].partition(" ")[0] for line in text.splitlines() if line.startswith(prefix)]
        if len(cells) != 1:
            raise ValueError(f"expected one {label} row in METRICS.md")
        return int(cells[0].strip("*").replace(",", ""))

    packages = re.search(r"^\| Source \((\d+) packages\) \|", text, re.M)
    if not packages:
        raise ValueError("missing package count in METRICS.md")
    return {
        "python": {"total": number("Total lines"), "pure_code": number("Pure code lines")},
        "assets": {"js_loc": number("JS LOC (UI static)")},
        "tests": {"files": number("Test files"), "collected": number("Collected at runtime")},
        "git": {"commits": number("Commits")},
        "packages": range(int(packages[1])),  # readme_values only needs the count
    }


def published_problems(snapshot: dict, text: str) -> list[str]:
    """All published figures must agree exactly, even between refreshes."""
    values = readme_values(snapshot)
    row = (
        f"**~{values['loc_k']} LOC** ({values['code_k']} Python code + {values['js_k']} JS) | "
        f"**{values['tests']} tests** ({values['test_files']} test files) | "
        f"**{values['commits']}+ commits** across {values['packages']} packages"
    )
    badge = "Tests-" + values["tests"].replace(",", "%2C") + "-10B981"
    if not values["tests"] or row not in text or badge not in text or sync_readme(snapshot, text) != text:
        return ["README metrics row or Tests badge disagrees with METRICS.md"]
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Kazma repository metrics.")
    parser.add_argument(
        "--write",
        action="store_true",
        help="write the output to METRICS.md and sync README.md (default: stdout)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare against METRICS.md and exit 1 if stale (for CI)",
    )
    parser.add_argument(
        "--check-readme",
        action="store_true",
        help="require working collection, a consistent published snapshot and a valid regenerated README",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        help=(
            "write METRICS.md and metrics.json into this directory (created if "
            "missing) for the website; the repository's files are not touched"
        ),
    )
    parser.add_argument(
        "--require-collected",
        action="store_true",
        help=(
            "exit 1, with pytest's reason, when the runtime test count cannot "
            "be collected, instead of writing 'n/a'"
        ),
    )
    args = parser.parse_args(argv)

    if not (REPO_ROOT / ".git").exists():
        print("error: not a git repository (or not run from repo root)", file=sys.stderr)
        return 2

    # Every mode collects: README states the collected count, so its gate
    # needs it too (8 s locally; check_readme reports a failed collection).
    fingerprint = collection_fingerprint()
    metrics = collect(runtime_tests=True)
    if fingerprint != collection_fingerprint():
        print("error: source changed during collection; rerun the generator", file=sys.stderr)
        return 1
    if not args.check_readme and not metrics["tests"]["collected"]:
        problem = metrics["tests"]["collect_problem"]
        if args.require_collected:
            print(
                "error: the runtime test count could not be collected, and "
                "--require-collected refuses to publish 'n/a':\n" + problem,
                file=sys.stderr,
            )
            return 1
        print(
            f"warning: 'Collected at runtime' will read n/a, and README's test "
            f"count is left as it is:\n{problem}",
            file=sys.stderr,
        )
    rendered = render(metrics)

    if args.check_readme:
        try:
            existing = README_FILE.read_text(encoding="utf-8")
        except OSError:
            print("error: README.md not found", file=sys.stderr)
            return 1

        # A PR must still be able to regenerate every claim. Compare the published
        # row with its own snapshot, even when the PR changes thousands of tests.
        regenerated = sync_readme(metrics, existing)
        problems = check_readme(metrics, regenerated)
        if metrics["tests"]["collected"]:
            problems.extend(published_problems(metrics, regenerated))
            try:
                snapshot = snapshot_metrics(METRICS_FILE.read_text(encoding="utf-8"))
                problems.extend(published_problems(snapshot, existing))
            except (OSError, ValueError) as exc:
                problems.append(f"cannot read published metrics: {exc}")
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        print("Published README metrics agree and live collection succeeded.")
        return 0

    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / METRICS_FILE.name).write_text(rendered, encoding="utf-8", newline="\n")
        (args.out_dir / METRICS_JSON_NAME).write_text(
            render_json(metrics), encoding="utf-8", newline="\n"
        )
        print(f"wrote {METRICS_FILE.name} and {METRICS_JSON_NAME} to {args.out_dir}")
        return 0

    if args.check:
        try:
            existing = METRICS_FILE.read_text(encoding="utf-8")
        except OSError:
            print("error: METRICS.md not found", file=sys.stderr)
            return 1
        if existing.strip() != rendered.strip():
            print("METRICS.md is stale. Run: python scripts/generate_metrics.py --write", file=sys.stderr)
            return 1
        print("METRICS.md is up to date.")
        return 0

    if args.write:
        existing = README_FILE.read_text(encoding="utf-8")
        synced = sync_readme(metrics, existing)
        if args.require_collected:
            problems = published_problems(metrics, synced) + check_readme(metrics, synced)
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 1
        METRICS_FILE.write_text(rendered, encoding="utf-8")
        print(f"updated {METRICS_FILE.relative_to(REPO_ROOT)}")
        if synced != existing:
            README_FILE.write_text(synced, encoding="utf-8")
            print(f"updated {README_FILE.relative_to(REPO_ROOT)} (headline metrics)")
        if metrics["tests"]["collected"]:
            receipt_path = REPO_ROOT / COLLECTION_RECEIPT
            receipt_path.parent.mkdir(parents=True, exist_ok=True)
            receipt_path.write_text(json.dumps(collection_receipt(metrics, fingerprint), indent=2) + "\n", encoding="utf-8", newline="\n")
            print(f"updated {COLLECTION_RECEIPT}")
        return 0

    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
