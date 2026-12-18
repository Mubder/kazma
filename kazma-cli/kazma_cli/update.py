"""Update CLI command — primary operator upgrade path for Kazma.

Detects whether the package was installed via pip or as an editable
git install, then checks for updates accordingly:

* **pip install** (a release wheel): reads the latest GitHub release of the
  canonical repo and installs its wheel once it matches the release's
  published SHA-256 and its Sigstore signature names Kazma's release workflow
  (kazma_cli.release_signature) -- never the name ``kazma`` from PyPI, where
  no Kazma package is published and the name is anyone's to register.
* **git / editable install** (preferred monorepo path): ``git fetch``, then
  hard-reset **main** to ``origin/main`` (after named stash of local edits),
  reinstall extras in a fresh process, and postflight-verify HEAD + CLI.

Flags:
    --check / -c   Only check for updates, don't install (dry run)
    --force / -f   Force update even if already latest
    --yes   / -y   Skip confirmation prompt
    --reinstall / -r   Packages only
    --sync-main    Checkout main before updating (feature-branch safety)
    --accept-discard-local-commits   Allow reset when local commits are ahead
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import re
import subprocess
import sys
import os
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

from rich.console import Console
from rich.table import Table

from kazma_cli.banner import _get_version
from kazma_cli.release_signature import (
    MAX_BUNDLE_BYTES,
    SignatureRefused,
    check_bundle,
    must_be_signed,
    release_version,
)
from kazma_core.language_lock import operator_message

logger = logging.getLogger(__name__)

console = Console()

__all__ = [
    "PACKAGE_NAME",
    "ReleaseInfo",
    "check_git_behind",
    "detect_active_extras",
    "detect_install_type",
    "do_git_update",
    "do_pip_update",
    "get_current_version",
    "get_git_commit",
    "get_latest_release",
    "is_newer",
    "load_persisted_extras",
    "parse_update_flags",
    "parse_version",
    "persist_extras",
    "print_help",
    "run",
]

PACKAGE_NAME = "kazma"

# Timeouts (seconds) for various subprocess operations.
_CHECK_TIMEOUT = 15.0
_INSTALL_TIMEOUT = 120.0
# RAG pulls sentence-transformers + torch — allow a long first install.
_INSTALL_TIMEOUT_HEAVY = 900.0
#: The wait between two attempts to rewrite the packages (a Windows file lock passes).
_REPAIR_PAUSE_S = 15.0
_GIT_TIMEOUT = 60.0

# pyproject optional-dependencies → importable marker modules.
# Used so ``kazma update`` reinstalls the same extras the user already had
# (bare ``uv sync`` would prune them and wipe VectorMemory deps).
_EXTRA_MARKERS: dict[str, tuple[str, ...]] = {
    "rag": ("chromadb", "sentence_transformers"),
    "tui": ("textual", "bidi"),
    "observability": ("prometheus_client",),
    "web": ("playwright",),
    # mypy only: pytest is the test extra's (Express's tests part), and an
    # install with it alone must not gain dev's tools at its next update.
    "dev": ("mypy",),
    "test": ("pytest_timeout",),
    "push": ("pywebpush",),
    "postgres": ("psycopg",),
    "document": ("reportlab",),
    "ocr": ("cv2",),
    "convert": ("weasyprint",),
    "document-platform": ("fitz",),
    "docling": ("docling",),
    "index": ("tree_sitter",),
    "sandbox": ("e2b_code_interpreter",),
    "durable": ("temporalio",),
    "database": ("pymysql", "pymongo"),
    "neo4j": ("neo4j",),
}
_KNOWN_EXTRAS: tuple[str, ...] = (
    "rag", "postgres", "index", "sandbox", "durable", "docling", "neo4j",
    "document", "ocr", "convert", "document-platform", "database",
    "tui", "observability", "web", "push", "dev", "test",
)

# Flags that are boolean toggles (no value follows them).
_UPDATE_BOOL_FLAGS = {
    "--check", "-c",
    "--force", "-f",
    "--yes", "-y",
    "--help", "-h",
    "--reinstall", "-r",
    "--sync-main",
    "--accept-discard-local-commits",
}

# Operator tracking branches that may hard-reset to origin/main.
_TRACKING_BRANCHES = frozenset({"main", "master"})
_UPDATE_REMOTE_REF = "origin/main"
_GITHUB_REPO = "KazmaAI/kazma"
# Where a pip-installed Kazma learns of, and fetches, a newer version: the
# canonical repo's newest release (get_latest_release). Never PyPI.
_RELEASE_API = f"https://api.github.com/repos/{_GITHUB_REPO}/releases/latest"
_RELEASE_DOWNLOAD_PREFIX = f"https://github.com/{_GITHUB_REPO}/releases/download/"
#: Current repository first, followed by the address used through v0.22.1.
#: GitHub redirects the old API and git addresses after a transfer, but the
#: release files are then served from the new address, so an install
#: accepts both (release_signature.RELEASE_REPOSITORIES is the signing twin). After
#: the move GitHub retires the old name, so no one else can publish there.
_RELEASE_REPOSITORIES = ("KazmaAI/kazma", "Mubder/kazma")
_RELEASE_DOWNLOAD_PREFIXES = tuple(
    f"https://github.com/{repository}/releases/download/" for repository in _RELEASE_REPOSITORIES
)
_SERVED_FROM = " or ".join(_RELEASE_DOWNLOAD_PREFIXES)
# A release wheel is a few MB; anything this large is not one.
_MAX_WHEEL_BYTES = 256 * 1024 * 1024

#: The versions a release was tested with: uv.lock as a constraints file,
#: written into the wheel by the release workflow before it builds (so the
#: wheel's signature covers it). Older wheels carry none.
LOCKED_VERSIONS_MEMBER = "kazma_cli/locked_versions.txt"
_MAX_LOCKED_BYTES = 1024 * 1024
#: One line of a constraints file uv export writes: a name pinned to one
#: version, with an optional environment marker. Nothing else is accepted (an
#: option line could name another index).
_LOCKED_LINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9.+!_-]+( ; .+)?")
_STASH_MSG_PREFIX = "kazma-update-"

#: ``do_git_update``'s answer when the code was updated but the operator's
#: local edits could not be put back on it (a conflict): they are in the
#: stash, and the command says so with an exit status of its own (FA-101).
EDITS_NOT_RESTORED = "edits_not_restored"

# ── Supply-chain safety for the operator upgrade path ────────────────────
# ``kazma update`` hard-resets to ``origin/main`` and then executes the
# freshly-pulled installer (``_reinstall_via_subprocess``). To prevent an
# attacker who can push to / redirect ``origin`` from achieving arbitrary code
# execution on every operator who upgrades, refuse to update unless ``origin``
# points at the canonical Kazma repo. Legitimate forks opt in via the
# ``KAZMA_UPDATE_REMOTE_ALLOWLIST`` env var (comma-separated substrings).
_CANONICAL_REMOTE_MARKERS = ("github.com/kazmaai/kazma", "github.com/mubder/kazma")


def _resolve_server_port() -> int:
    """The port Kazma listens on (``kazma_core.server_port``)."""
    from kazma_core.server_port import server_port

    return server_port()


def _origin_remote_url(cwd: str) -> str:
    """Return the lowercased ``origin`` remote URL, or '' if unreadable."""
    try:
        r = _run_cmd(["git", "remote", "get-url", "origin"], cwd=cwd)
        if r.returncode == 0:
            return (r.stdout or "").strip().lower()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _shown_remote(url: str) -> str:
    """*url* as the refusal prints it: a password or a token in the remote's
    address hidden (2026-12; ``url_credentials.mask_url_userinfo``)."""
    from kazma_core.security.url_credentials import mask_url_userinfo

    return mask_url_userinfo(url)


def _origin_is_trusted(cwd: str) -> tuple[bool, str]:
    """True when ``origin`` points at a canonical/trusted Kazma repo."""
    url = _origin_remote_url(cwd)
    if not url:
        return False, ""
    allow = os.environ.get("KAZMA_UPDATE_REMOTE_ALLOWLIST", "")
    markers = (
        tuple(m.strip().lower() for m in allow.split(",") if m.strip())
        or _CANONICAL_REMOTE_MARKERS
    )
    if any(m in url for m in markers):
        return True, url
    return False, url


def _target_commit_signed(cwd: str, ref: str) -> bool:
    """Best-effort GPG signature verification of the target commit (opt-in)."""
    try:
        r = _run_cmd(["git", "verify-commit", "--raw", ref], cwd=cwd)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Flag parsing
# ---------------------------------------------------------------------------

def parse_update_flags(args: list[str]) -> tuple[set[str], list[str]]:
    """Split *args* into (bool_flags, positionals).

    All update flags are boolean toggles, so any token starting with ``-``
    or matching a known flag is collected into the flags set.
    """
    flags: set[str] = set()
    positionals: list[str] = []
    for token in args:
        if token.startswith("-"):
            flags.add(token)
        else:
            positionals.append(token)
    return flags, positionals


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------

def _run_pip(
    pip_args: list[str], timeout: float = _CHECK_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    """Run ``python -m pip <pip_args>`` and capture output."""
    return subprocess.run(
        [sys.executable, "-P", "-m", "pip", *pip_args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _run_cmd(
    cmd: list[str], cwd: str | None = None, timeout: float = _GIT_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    """Run an arbitrary command and capture output."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=cwd,
    )


# ---------------------------------------------------------------------------
# Install-type detection
# ---------------------------------------------------------------------------

def detect_install_type() -> str:
    """Detect whether kazma is pip-installed or git/editable-installed.

    Returns ``"git"`` for editable installs or when a monorepo ``.git``
    root is found (typical developer install), ``"pip"`` for wheel installs
    without a local git tree.  Uses ``pip show`` for the editable marker.
    """
    # A release install (the Windows installer's): its marker says so. It is
    # installed editable like a checkout, but has no .git to pull.
    if _find_release_root() is not None:
        return "release"
    # Prefer git when the monorepo is present (Kazma is not on PyPI at all).
    if _find_git_root() is not None:
        try:
            result = _run_pip(["show", PACKAGE_NAME])
            if result.returncode == 0 and "Editable project location:" in result.stdout:
                return "git"
            # Non-editable but repo present (uv/pip path into monorepo)
            if result.returncode == 0 and "Location:" in result.stdout:
                git_root = _find_git_root()
                if git_root and str(git_root) in result.stdout.replace("\\", "/"):
                    return "git"
        except Exception as exc:
            logger.debug("pip show failed during install-type detection: %s", exc)
        # Developer checkout: always use git update path
        return "git"
    try:
        result = _run_pip(["show", PACKAGE_NAME])
        if result.returncode == 0 and "Editable project location:" in result.stdout:
            return "git"
    except Exception as exc:
        logger.debug("pip show failed during install-type detection: %s", exc)
    return "pip"


# ---------------------------------------------------------------------------
# Version helpers
# ---------------------------------------------------------------------------

def get_current_version() -> str:
    """Return the currently installed kazma version.

    For git/monorepo installs prefer ``pyproject.toml`` (source of truth
    after ``git pull``). Otherwise use importlib / pip metadata.
    """
    # A checkout or a release install: its pyproject is the version on disk
    if _install_root() is not None:
        ver = _get_version()
        if ver and ver != "0.0.0":
            return ver
    try:
        from importlib.metadata import version as pkg_version

        return pkg_version(PACKAGE_NAME)
    except Exception as exc:
        logger.debug("importlib.metadata version failed: %s", exc)
    try:
        result = _run_pip(["show", PACKAGE_NAME])
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if line.strip().startswith("Version:"):
                    return line.split(":", 1)[1].strip()
    except Exception as exc:
        logger.debug("pip show version fallback failed: %s", exc)

    return _get_version()


@dataclass(frozen=True)
class ReleaseInfo:
    """The newest Kazma release, and the wheel ``kazma update`` may install.

    ``problem`` says why the wheel may not be installed automatically (no
    wheel, no published hash, hashes that disagree); empty when it may.
    """

    version: str
    wheel_name: str = ""
    wheel_url: str = ""
    wheel_sha256: str = ""
    page: str = ""
    problem: str = ""
    #: The wheel's Sigstore bundle (``<wheel>.sigstore.json``), when the
    #: release carries one. Required from ``release_signature.SIGNED_FROM`` on.
    bundle_url: str = ""
    #: The source archive (``kazma-<version>.tar.gz``) a release install
    #: (``kazma_cli.release_tree``) is updated from, under the wheel's rules:
    #: named for the version, listed in SHA256SUMS (equal to GitHub's digest),
    #: signed from SIGNED_FROM on. ``source_problem`` says why it may not be
    #: used; the wheel's own fields are unaffected by it.
    source_name: str = ""
    source_url: str = ""
    source_sha256: str = ""
    source_bundle_url: str = ""
    source_problem: str = ""


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _parse_sha256sums(text: str) -> dict[str, str]:
    """``SHA256SUMS`` lines (``<hex>  <name>``; ``*name`` = binary) -> {name: hex}."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and _is_sha256(parts[0].lower()):
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


# ---------------------------------------------------------------------------
# The versions CI tested (uv.lock)
# ---------------------------------------------------------------------------


def _locked_text_problem(text: str) -> str:
    """Why *text* is not a constraints file of exact pins, or ""."""
    pins = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not _LOCKED_LINE.fullmatch(line):
            return f"an unexpected line: {line[:80]}"
        pins += 1
    return "" if pins else "no pinned versions"


def _locked_versions(cwd: str, folder: Path) -> tuple[Path | None, str]:
    """A checkout's uv.lock as a constraints file in *folder*, every extra
    included: the versions CI tested. ``(None, why)`` when the lock cannot be
    read or no longer matches pyproject.toml (``--locked`` refuses it)."""
    out = folder / "locked-versions.txt"
    cmd = ["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--no-hashes", "--no-header",
           "--all-extras", "--format", "requirements-txt", "-o", str(out)]
    try:
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=_INSTALL_TIMEOUT)
    except FileNotFoundError:
        return None, "uv is not installed"
    except subprocess.TimeoutExpired:
        return None, "uv export took too long"
    if result.returncode != 0 or not out.is_file():
        said = (result.stderr or result.stdout or "").strip().splitlines()
        return None, (said[-1] if said else f"uv export exited {result.returncode}")[:200]
    problem = _locked_text_problem(out.read_text(encoding="utf-8", errors="replace"))
    return (None, problem) if problem else (out, "")


def _locked_versions_in_wheel(wheel: Path, folder: Path) -> tuple[Path | None, str]:
    """The locked versions a release wheel carries, written to *folder*.

    ``(None, "")`` for a wheel that carries none (built before the release
    workflow wrote them); ``(None, why)`` for one whose file cannot be used."""
    try:
        with zipfile.ZipFile(wheel) as zf:
            try:
                info = zf.getinfo(LOCKED_VERSIONS_MEMBER)
            except KeyError:
                return None, ""
            if info.file_size > _MAX_LOCKED_BYTES:
                return None, "its locked versions are larger than any lock Kazma makes"
            text = zf.read(info).decode("utf-8")
    except (zipfile.BadZipFile, OSError):
        return None, ""
    except UnicodeDecodeError:
        return None, "its locked versions are not text"
    problem = _locked_text_problem(text)
    if problem:
        return None, f"its locked versions cannot be used ({problem})"
    out = folder / "locked-versions.txt"
    out.write_text(text, encoding="utf-8")
    return out, ""


def _wheel_version(wheel: Path) -> str:
    """The version Kazma's wheel says it is (its ``.dist-info/METADATA``), or
    "" when it says none: kept to the characters a version has."""
    try:
        with zipfile.ZipFile(wheel) as zf:
            names = [n for n in zf.namelist() if re.fullmatch(rf"{PACKAGE_NAME}-[^/]+\.dist-info/METADATA", n)]
            if len(names) != 1 or zf.getinfo(names[0]).file_size > 2_000_000:
                return ""
            text = zf.read(names[0]).decode("utf-8", "replace")
    except (zipfile.BadZipFile, OSError, KeyError):
        return ""
    for line in text.splitlines():
        if not line.strip():
            break  # the headers end at the first blank line
        if line.startswith("Version:"):
            version = line.split(":", 1)[1].strip()
            return version if re.fullmatch(r"[0-9A-Za-z.+!_-]{1,64}", version) else ""
    return ""


def get_latest_release(*, token: str | None = None) -> ReleaseInfo | None:
    """The newest Kazma release on GitHub -- the one channel Kazma ships through.

    Each release carries its wheel, a ``SHA256SUMS`` file and Sigstore
    signatures (docs/SUPPLY_CHAIN.md), and GitHub reports each asset's own
    SHA-256 (``digest``). The wheel's hash is taken from ``SHA256SUMS`` and,
    where GitHub reports one, must equal GitHub's.

    PyPI is never asked. No Kazma package is published there, so ``kazma`` is
    anyone's name to register: this used to ask PyPI for the newest version
    and then have pip upgrade ``kazma`` by name, which would have installed
    whoever registered it first (found 2026-09-30).

    Returns ``None`` when GitHub cannot be read; a release whose wheel may not
    be installed automatically comes back with ``problem`` set.

    *token* is for CI's upgrade drill (the job's own token, so a shared
    runner's anonymous rate limit cannot fail the gate); ``kazma update``
    sends none.
    """
    return _read_release(_RELEASE_API, token=token)


def _get_release(version: str, *, token: str | None = None) -> ReleaseInfo | None:
    """Release ``v<version>``: a wheel install's own release, for ``--reinstall``."""
    base = version.split("+", 1)[0].strip().removeprefix("v")
    return _read_release(f"https://api.github.com/repos/{_GITHUB_REPO}/releases/tags/v{base}", token=token)


def _read_release(api_url: str, *, token: str | None = None) -> ReleaseInfo | None:
    """The release *api_url* answers with (see :func:`get_latest_release`)."""
    try:
        import httpx

        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        with httpx.Client(timeout=_CHECK_TIMEOUT, follow_redirects=True) as client:
            resp = client.get(api_url, headers=headers)
            if resp.status_code != 200:
                logger.warning("GitHub answered %s for %s", resp.status_code, api_url)
                return None
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            version = tag[1:] if tag.startswith("v") else tag
            if not version:
                return None
            # The tag is vMAJOR.MINOR.PATCH or the release is not installed:
            # one reading for "newer" and for the signature rule
            # (release_signature.release_version). The tag is never printed.
            try:
                if not tag.startswith("v"):
                    raise ValueError(tag)
                release_version(version)
            except ValueError:
                return ReleaseInfo(
                    version="", page=f"https://github.com/{_GITHUB_REPO}/releases",
                    problem="the release's tag is not a version (vMAJOR.MINOR.PATCH)",
                )
            page = f"https://github.com/{_GITHUB_REPO}/releases/tag/{tag}"
            assets = [a for a in (data.get("assets") or []) if isinstance(a, dict)]
            wheel = next(
                (
                    a for a in assets
                    if str(a.get("name") or "").startswith(f"{PACKAGE_NAME}-")
                    and str(a.get("name") or "").endswith(".whl")
                ),
                None,
            )
            if wheel is None:
                return ReleaseInfo(version=version, page=page, problem="the release has no wheel")
            # The name becomes a file name below: never a directory.
            name = Path(str(wheel.get("name") or "")).name
            url = str(wheel.get("browser_download_url") or "")
            if not url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
                return ReleaseInfo(
                    version=version, page=page,
                    problem=f"the wheel is not served from {_SERVED_FROM}",
                )
            listed = ""
            all_listed: dict[str, str] = {}
            sums = next((a for a in assets if a.get("name") == "SHA256SUMS"), None)
            sums_url = str((sums or {}).get("browser_download_url") or "")
            if sums_url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
                sums_resp = client.get(sums_url)
                if sums_resp.status_code == 200:
                    all_listed = _parse_sha256sums(sums_resp.text)
                    listed = all_listed.get(name, "")
            source = _source_archive(assets, version, all_listed)
            digest = str(wheel.get("digest") or "").lower()
            github = digest[len("sha256:"):] if digest.startswith("sha256:") else ""
            if not _is_sha256(github):
                github = ""
            # The wheel's Sigstore bundle (kazma_cli.release_signature): a
            # release from SIGNED_FROM on without one is not installed.
            bundle = next((a for a in assets if a.get("name") == f"{name}.sigstore.json"), None)
            bundle_url = str((bundle or {}).get("browser_download_url") or "")
            if name != f"{PACKAGE_NAME}-{version}-py3-none-any.whl":
                problem = f"the wheel is not named for v{version}"
            elif not listed:
                problem = "SHA256SUMS does not list the wheel"
            elif github and github != listed:
                problem = "SHA256SUMS and GitHub disagree about the wheel's SHA-256"
            elif bundle_url and not bundle_url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
                problem = f"the wheel's signature is not served from {_SERVED_FROM}"
            elif not bundle_url and must_be_signed(version):
                problem = "the release carries no Sigstore signature for its wheel"
            else:
                problem = ""
            return ReleaseInfo(
                version=version,
                wheel_name=name,
                wheel_url=url,
                wheel_sha256=listed if not problem else "",
                page=page,
                problem=problem,
                bundle_url=bundle_url if not problem else "",
                **source,
            )
    except Exception as exc:
        logger.warning("Failed to fetch the latest Kazma release: %s", exc)
        return None


def _source_archive(assets: list[dict], version: str, listed: dict[str, str]) -> dict[str, str]:
    """The release's source archive, judged as the wheel is (see :class:`ReleaseInfo`)."""
    name = f"{PACKAGE_NAME}-{version}.tar.gz"
    asset = next((a for a in assets if a.get("name") == name), None)
    if asset is None:
        return {"source_problem": "the release has no source archive"}
    url = str(asset.get("browser_download_url") or "")
    digest = str(asset.get("digest") or "").lower()
    github = digest[len("sha256:"):] if digest.startswith("sha256:") else ""
    sha = listed.get(name, "")
    bundle = next((a for a in assets if a.get("name") == f"{name}.sigstore.json"), None)
    bundle_url = str((bundle or {}).get("browser_download_url") or "")
    if not url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
        problem = f"the source archive is not served from {_SERVED_FROM}"
    elif not _is_sha256(sha):
        problem = "SHA256SUMS does not list the source archive"
    elif _is_sha256(github) and github != sha:
        problem = "SHA256SUMS and GitHub disagree about the source archive's SHA-256"
    elif bundle_url and not bundle_url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
        problem = f"the source archive's signature is not served from {_SERVED_FROM}"
    elif not bundle_url and must_be_signed(version):
        problem = "the release carries no Sigstore signature for its source archive"
    else:
        return {"source_name": name, "source_url": url, "source_sha256": sha, "source_bundle_url": bundle_url}
    return {"source_problem": problem}


def parse_version(version: str) -> tuple[int, int, int]:
    """``(major, minor, patch)`` of a release version ``MAJOR.MINOR.PATCH``
    (a tag's ``v`` taken off); anything else raises ``ValueError``.

    ``release_signature.release_version``, the one reading the signature rule
    uses too (2026-11-15): this read the leading digits of each dot-separated
    piece, so ``0.21+9.9`` was ``(0, 21, 9)``, newer than 0.21.2, while the
    signature rule read it as 0.21.0 and asked no signature.
    """
    return release_version(version)


def is_newer(current: str, latest: str) -> bool:
    """Whether release *latest* is newer than the installed *current*. A
    *latest* that is not ``MAJOR.MINOR.PATCH`` is never newer; *current* may
    carry a local build mark (``0.21.2+g4d37b2c``), and one that is not a
    version cannot be judged, so nothing is newer than it (``--force`` still
    installs)."""
    try:
        new = parse_version(latest)
        have = parse_version(str(current).split("+", 1)[0])
    except ValueError:
        return False
    return new > have


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def _find_git_root() -> Path | None:
    """Walk up from this file to find a directory containing ``.git``."""
    current = Path(__file__).resolve().parent
    for _ in range(8):
        if (current / ".git").exists():
            return current
        current = current.parent
    return None


def _find_release_root() -> Path | None:
    """The release install this file is in (``kazma_cli.release_tree``): a
    source tree the Windows installer laid down, with no ``.git``. None in a
    checkout (a git checkout is updated by git) and in a wheel install."""
    if _find_git_root() is not None:
        return None
    from kazma_cli.release_tree import find_release_root

    return find_release_root(Path(__file__).resolve().parent)


def _install_root() -> Path | None:
    """This install's folder: a git checkout's or a release install's; None
    for a wheel install (it has no folder of its own)."""
    return _find_git_root() or _find_release_root()


def check_git_behind() -> tuple[int, list[str]]:
    """Check if the git repo is behind ``origin/main``.

    Runs ``git fetch`` first, then ``git log HEAD..origin/main --oneline``.
    Returns ``(commits_behind, log_lines)``.
    """
    git_root = _find_git_root()
    if git_root is None:
        return 0, []

    cwd = str(git_root)

    # A failed fetch makes even a successful log comparison stale.
    for command in (["git", "fetch", "origin"], ["git", "log", f"HEAD..{_UPDATE_REMOTE_REF}", "--oneline"]):
        result = _run_cmd(command, cwd=cwd)
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, command)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return len(lines), lines


def get_git_commit(ref: str = "HEAD") -> str:
    """Return the short commit hash for *ref*, or ``"unknown"``."""
    git_root = _find_git_root()
    if git_root is None:
        return "unknown"
    try:
        result = _run_cmd(
            ["git", "rev-parse", "--short", ref],
            cwd=str(git_root),
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception as exc:
        logger.debug("git remote detection failed: %s", exc)
    return "unknown"


# ---------------------------------------------------------------------------
# Update operations
# ---------------------------------------------------------------------------

def do_pip_update(
    release: ReleaseInfo,
    extras: list[str] | tuple[str, ...] = (),
    *,
    reinstall: bool = False,
) -> bool:
    """Install *release*'s wheel once its SHA-256 matches the release's and its
    Sigstore bundle proves Kazma's release workflow made it (required from
    ``release_signature.SIGNED_FROM`` on; an older release is checked by its
    SHA-256 alone, and says so).

    Never installs ``kazma`` by name (see :func:`get_latest_release`). The
    wheel is downloaded from the canonical repo's release, hashed as it
    arrives, and installed from that file with the extras already installed.
    With *reinstall* the installed version is put back even when it is the
    same one (``--force``, ``--reinstall``): pip otherwise calls it satisfied
    and does nothing. A release whose wheel may not be installed
    automatically is refused, with the page to verify and install it by hand
    (``gh attestation verify``). Returns ``True`` on success.
    """
    page = release.page or f"https://github.com/{_GITHUB_REPO}/releases"
    problem = release.problem
    if not problem:
        try:
            release_version(release.version)
        except ValueError:
            problem = "the release's version is not MAJOR.MINOR.PATCH"
    if not problem and not (
        release.wheel_url.startswith(_RELEASE_DOWNLOAD_PREFIXES)
        and _is_sha256(release.wheel_sha256)
        and release.wheel_name.startswith(f"{PACKAGE_NAME}-")
        and release.wheel_name.endswith(".whl")
        and release.wheel_name == Path(release.wheel_name).name
    ):
        problem = "the release gives no wheel with a published SHA-256"
    if not problem and release.bundle_url and not release.bundle_url.startswith(_RELEASE_DOWNLOAD_PREFIXES):
        problem = f"the wheel's signature is not served from {_SERVED_FROM}"
    if not problem and not release.bundle_url and must_be_signed(release.version):
        problem = "the release carries no Sigstore signature for its wheel"
    if problem:
        console.print(f"[red]Not installing v{release.version} automatically: {problem}.[/red]")
        console.print(f"Verify and install it by hand: {page}")
        return False
    if _packages_in_use():  # every flow stops the server first; this covers any caller that did not
        console.print(_IN_USE)
        return False
    try:
        import httpx

        with tempfile.TemporaryDirectory(prefix="kazma-update-") as tmp:
            wheel = Path(tmp) / release.wheel_name
            sha = hashlib.sha256()
            size = 0
            bundle = b""
            with httpx.Client(timeout=_INSTALL_TIMEOUT, follow_redirects=True) as client:
                with client.stream("GET", release.wheel_url) as resp:
                    resp.raise_for_status()
                    with wheel.open("wb") as fh:
                        for chunk in resp.iter_bytes():
                            size += len(chunk)
                            if size > _MAX_WHEEL_BYTES:
                                console.print("[red]The download is larger than any Kazma wheel; not installing.[/red]")
                                return False
                            sha.update(chunk)
                            fh.write(chunk)
                if release.bundle_url:
                    with client.stream("GET", release.bundle_url) as resp:
                        resp.raise_for_status()
                        for chunk in resp.iter_bytes():
                            bundle += chunk
                            if len(bundle) > MAX_BUNDLE_BYTES:
                                console.print("[red]The signature download is larger than any Sigstore "
                                              "bundle; not installing.[/red]")
                                return False
            if sha.hexdigest() != release.wheel_sha256:
                console.print(
                    "[red]The downloaded wheel does not match the release's "
                    "SHA-256; not installing.[/red]"
                )
                console.print(f"Release: {page}")
                return False
            # The signature (kazma_cli.release_signature): the wheel was made
            # by Kazma's release workflow, not only listed in the release.
            if release.bundle_url:
                try:
                    signer = check_bundle(sha.digest(), bundle)
                except SignatureRefused as exc:
                    console.print(f"[red]The wheel's Sigstore signature does not hold ({exc}); "
                                  "not installing.[/red]")
                    console.print(f"Release: {page}")
                    return False
                console.print(f"[cyan]Signature verified: made by {signer}[/cyan]")
                checked = "SHA-256 and Sigstore signature verified"
            else:
                console.print(f"[yellow]v{release.version} is older than Kazma's signed releases: it is "
                              "checked by its SHA-256 only.[/yellow]")
                checked = "SHA-256 verified"
            # The wheel's own version is the tag's: an older wheel (signed or
            # not) never installs under a newer release's tag.
            own = _wheel_version(wheel)
            if own != release.version:
                console.print(f"[red]The wheel is version {own or 'unknown'}, not v{release.version} as its "
                              "release says; not installing.[/red]")
                console.print(f"Release: {page}")
                return False
            # The versions the release was tested with, from inside the
            # verified wheel: installed exactly, as CI ran them.
            locked, locked_problem = _locked_versions_in_wheel(wheel, Path(tmp))
            if locked_problem:
                console.print(f"[red]Not installing v{release.version}: {locked_problem}.[/red]")
                console.print(f"Release: {page}")
                return False
            pins = ["-c", str(locked)] if locked is not None else []
            if locked is not None:
                console.print("[cyan]Installing the versions this release was tested with (its uv.lock).[/cyan]")
            else:
                console.print(f"[yellow]Release v{release.version}: no locked versions inside it, so the newest "
                              "versions its requirements allow are installed.[/yellow]")
            spec = str(wheel)
            if extras:
                spec += f"[{','.join(extras)}]"
                console.print(f"[cyan]Preserving optional extras:[/cyan] {', '.join(extras)}")
            console.print(f"[cyan]Installing {release.wheel_name} ({checked})...[/cyan]")
            # Extras (rag: torch) can take far longer than Kazma itself.
            timeout = _INSTALL_TIMEOUT_HEAVY if extras else _INSTALL_TIMEOUT
            if reinstall:
                # --no-deps keeps the forced reinstall to Kazma itself; the
                # second install then brings back any missing dependency.
                result = _run_pip(
                    ["install", "--force-reinstall", "--no-deps", str(wheel)], timeout=_INSTALL_TIMEOUT,
                )
                if result.returncode == 0:
                    result = _run_pip(["install", spec, *pins], timeout=timeout)
            else:
                result = _run_pip(["install", "--upgrade", spec, *pins], timeout=timeout)
        if result.returncode == 0:
            console.print("[green]pip upgrade completed.[/green]")
            return True
        console.print(f"[red]pip upgrade failed:[/red]\n{result.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        console.print("[red]pip upgrade timed out.[/red]")
        return False
    except FileNotFoundError:
        console.print("[red]pip not found. Is Python installed correctly?[/red]")
        return False
    except PermissionError:
        console.print("[red]Permission denied. Try running with --user or as admin.[/red]")
        return False
    except Exception as exc:
        console.print(f"[red]pip upgrade error:[/red] {exc}")
        return False


def _extras_file() -> Path:
    """User-level file that survives git pull / stash (project-local home)."""
    try:
        from kazma_core.paths import installed_extras_path

        return installed_extras_path()
    except Exception:
        return Path.cwd() / ".kazma" / "installed_extras.json"


def load_persisted_extras() -> list[str]:
    """Load previously recorded optional extras (ConfigStore + project home)."""
    found: list[str] = []
    try:
        from kazma_core.config_store import get_config_store

        raw = get_config_store().get("system.installed_extras")
        if isinstance(raw, list):
            found.extend(str(x) for x in raw)
        elif isinstance(raw, str) and raw.strip():
            found.extend(p.strip() for p in raw.split(",") if p.strip())
    except Exception:
        pass
    found.extend(_recorded_extras_file())
    return _normalize_extras(found)


def _recorded_extras_file() -> list[str]:
    try:
        path = _extras_file()
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("extras") or data.get("installed") or []
            if isinstance(data, list):
                return [str(x) for x in data]
    except Exception:
        pass
    return []


def extras_in_this_environment() -> list[str]:
    """The extras this environment holds, read without the settings store
    (it may be a Postgres that is not up while setup runs): each extra's
    import markers and the recorded file. ``setup.ps1`` and ``setup.sh`` sync
    them again with ``--inexact``, so a re-run keeps -- and upgrades -- what
    was installed after the first run; an exact ``uv sync`` of its default
    extras removed the rest (the drill VM, 2026-11-06: the Postgres driver)."""
    found = [extra for extra, markers in _EXTRA_MARKERS.items()
             if any(_module_available(m) for m in markers)]
    return _normalize_extras(found + _recorded_extras_file())


def persist_extras(extras: list[str]) -> None:
    """Remember which optional extras the user has installed."""
    clean = _normalize_extras(extras)
    try:
        path = _extras_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"extras": clean}, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception as exc:
        logger.debug("Could not write installed_extras.json: %s", exc)
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(
            "system.installed_extras", clean, category="system"
        )
    except Exception as exc:
        logger.debug("Could not persist extras to ConfigStore: %s", exc)


def _normalize_extras(extras: list[str] | set[str] | tuple[str, ...]) -> list[str]:
    order = {name: i for i, name in enumerate(_KNOWN_EXTRAS)}
    out: list[str] = []
    for e in extras:
        name = str(e).strip().lower()
        if name == "all":
            return list(_KNOWN_EXTRAS)
        if name in order and name not in out:
            out.append(name)
    out.sort(key=lambda n: order.get(n, 99))
    return out


def _module_available(mod: str) -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def _memory_was_expected() -> bool:
    """ConfigStore / alerts imply the user previously had VectorMemory."""
    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        st = str(cs.get("system.memory.status") or "").upper()
        # DEGRADED is exactly the post-uv-sync wipe state
        if st in ("ACTIVE", "INSTALLING", "READY", "DEGRADED"):
            return True
        extras = cs.get("system.installed_extras") or []
        if isinstance(extras, list) and "rag" in extras:
            return True
        if isinstance(extras, str) and "rag" in extras:
            return True
    except Exception:
        pass
    return False


def _vector_memory_data_present(cwd: str) -> bool:
    """True if on-disk vector memory exists (implies user had ``rag``)."""
    candidates: list[Path] = []
    try:
        from kazma_core.paths import vector_memory_path

        candidates.append(Path(vector_memory_path()))
    except Exception:
        pass
    home = Path.home()
    candidates.extend(
        [
            home / ".kazma" / "vector_memory",
            home / ".kazma" / "chroma",
            home / ".kazma" / "memory",
            Path(cwd) / "kazma-data" / "vector_memory",
            Path(cwd) / "kazma-data" / "chroma",
            Path(cwd) / "kazma-data" / "memory",
        ]
    )
    for p in candidates:
        try:
            if p.is_dir() and any(p.iterdir()):
                return True
            # chromadb often creates a sqlite file at the path root
            if p.is_file() and p.suffix in (".sqlite3", ".db"):
                return True
        except Exception:
            continue
    if _memory_was_expected():
        return True
    return False


def detect_active_extras(cwd: str | None = None) -> list[str]:
    """Detect optional extras currently installed (or previously recorded).

    Combines:
    1. Persisted list (``~/.kazma/installed_extras.json`` + ConfigStore)
    2. Live import markers in the active venv
    3. Heuristic: vector memory data on disk → include ``rag``
    """
    extras: set[str] = set(load_persisted_extras())
    for extra, markers in _EXTRA_MARKERS.items():
        # Any marker present counts (partial install still means user wanted it)
        if any(_module_available(m) for m in markers):
            extras.add(extra)
    root = cwd or str(_install_root() or Path.cwd())
    if _vector_memory_data_present(root):
        extras.add("rag")
    return _normalize_extras(extras)


def _editable_spec(extras: list[str]) -> str:
    if extras:
        return f".[{','.join(extras)}]"
    return "."


def _site_packages_dir() -> Path | None:
    """site-packages for the active interpreter (venv-aware)."""
    try:
        import site

        paths = list(site.getsitepackages())
        if hasattr(site, "getusersitepackages"):
            paths.append(site.getusersitepackages())
        for raw in paths:
            path = Path(raw)
            if path.is_dir():
                return path
    except Exception:
        pass
    # Fallback: typical venv layout next to the executable
    candidate = Path(sys.prefix) / "Lib" / "site-packages"
    return candidate if candidate.is_dir() else None


#: The launchers this distribution installs, when its metadata cannot say
#: (a reinstall that failed half way removes the metadata first).
_DEFAULT_LAUNCHERS = ("kazma", "kazma-tui", "kazma-web")


def _launcher_names() -> tuple[str, ...]:
    """The console scripts of this install's ``kazma`` distribution."""
    try:
        from importlib.metadata import distribution

        names = tuple(sorted(
            ep.name for ep in distribution(PACKAGE_NAME).entry_points
            if ep.group == "console_scripts"
        ))
    except ImportError:  # PackageNotFoundError: the metadata is gone
        names = ()
    return names or _DEFAULT_LAUNCHERS


def _current_launcher(argv0: str | None = None) -> Path | None:
    """The launcher this command runs from (``kazma.exe``); None when it runs
    as ``python -m kazma_cli`` or anywhere launchers are scripts (POSIX)."""
    path = Path(sys.argv[0] if argv0 is None else argv0)
    if path.suffix.lower() != ".exe" or not path.is_file():
        return None
    return path


def _launchers_in_use(scripts: Path | None = None, *, windows: bool | None = None) -> list[Path]:
    """This install's launchers a running program holds (Windows; none elsewhere).

    A reinstall must replace every launcher, and Windows lets nothing replace
    -- or even rename -- a running one: Python keeps the zip appended to the
    launcher open while it runs. Measured 2026-10-02 on a copy of a uv
    launcher: no rename while the launcher ran it, nor while ``python`` ran
    the copy directly. Renaming the launchers aside (the fix tried that
    morning) therefore failed on the live install's ``kazma.exe``. Opening
    one for writing tells: it fails while any program runs it, and writes
    nothing.
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return []
    scripts = scripts or Path(sys.executable).parent
    busy: list[Path] = []
    for name in _launcher_names():
        exe = scripts / f"{name}.exe"
        if not exe.is_file():
            continue
        try:
            with open(exe, "r+b"):
                pass
        except PermissionError:
            busy.append(exe)
    return busy


def _update_command(*flags: str) -> str:
    """``kazma update <flags>`` as this install's Python runs it.

    Never from the launcher on Windows (:func:`_launchers_in_use`), and the
    same form everywhere, so one instruction fits every install.
    """
    tail = " ".join(f for f in flags if f)
    return f"{_install_python(_install_root())} -m kazma_cli update {tail}".rstrip()


def _launcher_refusal(command: str) -> str | None:
    """Why the update cannot replace this install's launchers now, and what to
    run instead; None when nothing holds them.

    Checked before anything is installed or pulled: an installer that meets a
    held launcher stops half way, and on 2026-10-02 that left Kazma's own
    package half removed. pip refuses the same way when run from ``pip.exe``.
    Print it with ``soft_wrap=True`` (see :meth:`_ServerHold.preview`).
    """
    busy = _launchers_in_use()
    if not busy:
        return None

    def key(path: Path) -> str:
        return os.path.normcase(str(path.resolve()))

    current = _current_launcher()
    mine = key(current) if current is not None else None
    lines = [
        "[red]Windows does not let the reinstall replace a program while it "
        f"runs: {', '.join(p.name for p in busy)}.[/red]"
    ]
    if current is not None and mine in {key(p) for p in busy}:
        lines.append(
            f"This command runs from {current.name}. Run it with the install's "
            "Python instead, from the install folder:"
        )
        lines.append(f"  [cyan]{command}[/cyan]")
    others = [p.name for p in busy if key(p) != mine]
    if others:
        lines.append(
            f"Close what is running {', '.join(others)} (the TUI, another kazma "
            "command), then run the update again."
        )
    return "\n".join(lines)


def _cleanup_broken_distributions() -> None:
    """Remove pip/uv partial-uninstall leftovers (``~azma*`` dist-info).

    A failed mid-install can leave ``~azma-*.dist-info`` and no importable
    ``kazma_cli``, which surfaces as ``ModuleNotFoundError`` on ``kazma serve``.
    """
    site_packages = _site_packages_dir()
    if site_packages is None:
        return
    removed = 0
    for entry in site_packages.iterdir():
        name = entry.name
        # pip renames in-progress uninstalls with a leading ~
        if entry.is_dir() and name.startswith("~") and "azma" in name.lower():
            try:
                import shutil

                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
                logger.info("Removed broken distribution leftover: %s", entry)
            except Exception:
                logger.debug("Could not remove %s", entry, exc_info=True)
    if removed:
        console.print(
            f"[yellow]Cleaned {removed} broken package leftover(s) "
            f"in site-packages (~azma*).[/yellow]"
        )


#: Imported in a clean child: what a broken environment loses first -- Kazma
#: itself, its server and gateway, its settings loader. Finding the modules
#: (``find_spec``) is not enough: a failed install can leave a package's
#: record with its files gone (2026-11-13: ``dotenv``).
_WHOLE_PROBE = "import kazma_core, kazma_cli, kazma_gateway, kazma_ui.app, dotenv"


def _environment_problem() -> str:
    """Why this environment cannot run Kazma (the import's last line), or ""."""
    try:
        result = _run_cmd([sys.executable, "-P", "-c", _WHOLE_PROBE], cwd=str(Path.cwd()), timeout=600.0)
    except Exception as exc:
        return str(exc)
    _log_update_step("import check", [sys.executable, "-P", "-c", _WHOLE_PROBE], result)
    if result.returncode == 0:
        return ""
    lines = [ln for ln in (result.stderr or result.stdout or "").splitlines() if ln.strip()]
    return lines[-1].strip() if lines else f"exit {result.returncode}"


def _verify_cli_importable() -> bool:
    """True when Kazma imports in a clean subprocess (:func:`_environment_problem`)."""
    return not _environment_problem()


def _update_log() -> Path:
    """``.kazma/update.log`` of this install: every package step's whole output."""
    root = _install_root() or Path.cwd()
    return root / ".kazma" / "update.log"


#: ``user:password@`` after a scheme. uv names a package index by its address,
#: and an index the owner configured can carry a password; the update log kept
#: it (2026-11-14). A local copy of ``url_credentials.mask_urls_in_text``: the
#: updater runs while Kazma's own package may not import.
_URL_PASSWORD = re.compile(r"(://[^/\s:@]{1,256}):[^/\s@]{1,256}@")


def _without_url_passwords(text: str) -> str:
    return _URL_PASSWORD.sub(r"\1:****@", text)


def _log_update_step(label: str, argv: list[str], result: subprocess.CompletedProcess[str]) -> None:
    try:
        path = _update_log()
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = (f"\n== {time.strftime('%Y-%m-%d %H:%M:%S')} {label}\n$ {' '.join(argv)}\n"
                 f"[exit {result.returncode}]\n{result.stdout or ''}{result.stderr or ''}\n")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(_without_url_passwords(entry))
    except OSError:
        logger.debug("update log not written", exc_info=True)


def _problem_lines(result: subprocess.CompletedProcess[str], limit: int = 6) -> str:
    """The lines of a failed step that say what went wrong, else its tail."""
    words = ("error", "failed", "denied", "cannot", "could not", "not found", "no module", "traceback")
    lines = [ln.strip() for ln in f"{result.stdout or ''}\n{result.stderr or ''}".splitlines() if ln.strip()]
    picked = [ln for ln in lines if any(w in ln.lower() for w in words) and not ln.startswith("[ConfigStore]")]
    return " | ".join(picked[-limit:]) if picked else (lines[-1] if lines else f"exit {result.returncode}")


def _print_reinstall_recovery(spec: str) -> None:
    console.print(
        "[red]Package reinstall did not leave a working CLI "
        "(kazma_cli missing).[/red]\n"
        "Git code may already be updated; repair the venv with:\n"
        f"  [cyan]uv pip install --python .venv\\Scripts\\python.exe -e \"{spec}\"[/cyan]\n"
        "  or: [cyan]python -m pip install -e \"" + spec + "\"[/cyan]\n"
        "  Avoid bare [red]uv sync[/red] — it can remove the editable install.\n"
        "Then verify: [cyan]python -c \"import kazma_cli; print('ok')\"[/cyan]"
    )


def _reinstall_local(cwd: str) -> bool:
    """Reinstall editable package without wiping optional extras.

    Bare ``uv sync`` is exact-by-default and **removes** packages not in the
    default lock set (e.g. chromadb / sentence-transformers from ``[rag]``).
    That made ``kazma update`` destroy VectorMemory. We now:

    1. Detect + persist active extras
    2. Clean broken ``~azma*`` dist leftovers
    3. Prefer **additive** ``uv pip install -e ".[extras]"``
    4. Fall back to ``uv sync --inexact --extra …`` (never bare ``uv sync``)
    5. Fall back to ``python -m pip install -e ".[extras]"``
    6. **Verify** ``kazma_cli`` imports — never report success if the CLI is broken

    Refuses while the server answers: every flow stops it first
    (:class:`_ServerHold`), and this covers any caller that did not.
    """
    if _packages_in_use():
        console.print(_IN_USE)
        return False
    extras = detect_active_extras(cwd)
    # Repair path: packages were wiped but memory status/data still exists
    if "rag" not in extras and (
        _vector_memory_data_present(cwd)
        or not _module_available("chromadb")
        and _memory_was_expected()
    ):
        extras = _normalize_extras([*extras, "rag"])
    if extras:
        persist_extras(extras)
        console.print(
            f"[cyan]Preserving optional extras:[/cyan] {', '.join(extras)}"
        )
    else:
        console.print(
            "[dim]No optional extras detected "
            "(install later via Settings → Packages or "
            "uv pip install -e \".[rag]\").[/dim]"
        )

    spec = _editable_spec(extras)
    timeout = (
        _INSTALL_TIMEOUT_HEAVY
        if any(e in extras for e in ("rag", "all", "dev", "web"))
        else _INSTALL_TIMEOUT
    )

    _cleanup_broken_distributions()

    # The versions CI tested: the checkout's uv.lock, as constraints (every
    # extra's pins; an install takes only what it needs). Without them uv
    # keeps any installed version within pyproject's floors, so an install
    # ran versions no test had (2026-11-14, REMAINING 2.1).
    with tempfile.TemporaryDirectory(prefix="kazma-locked-") as tmp:
        locked, why = _locked_versions(cwd, Path(tmp))
        if locked is not None:
            console.print("[cyan]Installing the versions uv.lock names: the ones CI tested.[/cyan]")
            pins = ["-c", str(locked)]
        else:
            console.print(f"[yellow]uv.lock could not be used ({why}): installing the newest versions "
                          "pyproject.toml allows.[/yellow]", soft_wrap=True)
            pins = []
        return _install_editable(cwd, spec, extras, timeout, pins)


def _install_editable(cwd: str, spec: str, extras: list[str], timeout: float, pins: list[str]) -> bool:
    """The editable install of :func:`_reinstall_local`, with *pins* (``-c
    <locked versions>``, or nothing) on every attempt."""
    if _packages_in_use():  # _reinstall_local asked already; any other caller too
        console.print(_IN_USE)
        return False
    # 1) Additive uv pip install (does NOT prune other packages). Then, when
    # it failed or left Kazma unable to import, every package rewritten
    # (--reinstall), at most twice with a pause: a Windows file lock passes,
    # and a failed install can leave records whose files are gone, which a
    # plain install takes as installed. There is no `uv sync` fallback: it
    # moves every package to uv.lock's exact version -- hundreds where the
    # install runs newer ones within the floors -- and a failure partway
    # through removed about 200 packages, Kazma among them (2026-11-13).
    uv_pip_cmd = ["uv", "pip", "install", "--python", sys.executable, "-e", spec, *pins]
    repair_cmd = ["uv", "pip", "install", "--reinstall", "--python", sys.executable, "-e", spec, *pins]
    plan = [(uv_pip_cmd, f"uv pip install -e {spec}"),
            (repair_cmd, "uv pip install --reinstall (every package rewritten)"),
            (repair_cmd, "uv pip install --reinstall, once more")]
    uv_missing = False
    for index, (cmd, label) in enumerate(plan):
        if index:
            time.sleep(_REPAIR_PAUSE_S)
        console.print(f"[cyan]Installing via {label}...[/cyan]")
        try:
            result = _run_cmd(cmd, cwd=cwd, timeout=timeout)
        except FileNotFoundError:
            console.print(f"[dim]{cmd[0]} not on PATH — trying pip.[/dim]")
            uv_missing = True
            break
        except subprocess.TimeoutExpired:
            console.print(f"[yellow]{label} timed out.[/yellow]")
            continue
        _log_update_step(label, cmd, result)
        problem = _problem_lines(result) if result.returncode != 0 else _environment_problem()
        if not problem:
            if extras:
                persist_extras(extras)
            console.print(f"[green]{label} completed; Kazma imports.[/green]")
            return True
        console.print(f"[yellow]{label}: {problem}[/yellow]  (whole output: {_update_log()})", soft_wrap=True)
        _cleanup_broken_distributions()

    if not uv_missing:
        _print_reinstall_recovery(spec)
        return False

    # 2) python -m pip, only where uv is not installed (a pure pip venv)
    console.print(f"[cyan]Reinstalling via python -m pip install -e {spec}...[/cyan]")
    try:
        result = _run_cmd(
            [sys.executable, "-P", "-m", "pip", "install", "-e", spec, *pins],
            cwd=cwd,
            timeout=timeout,
        )
        if result.returncode == 0 and _verify_cli_importable():
            console.print("[green]pip install -e completed.[/green]")
            if extras:
                persist_extras(extras)
            return True
        err = (result.stderr or result.stdout or "").strip()
        console.print(f"[yellow]pip install -e failed or CLI still broken:[/yellow] {err[:400]}")
    except Exception as exc:
        console.print(f"[yellow]pip reinstall skipped:[/yellow] {exc}")

    _print_reinstall_recovery(spec)
    # Code may be on origin/main, but the venv is broken — fail the update
    # so operators do not run ``kazma serve`` into ModuleNotFoundError.
    return False


def _reinstall_via_subprocess(cwd: str) -> bool:
    """Run ``_reinstall_local`` in a *fresh* interpreter after git pull.

    ``kazma update`` loads ``update.py`` at process start. After
    ``git reset/pull`` the on-disk module is new, but this process still
    holds the *pre-pull* ``_reinstall_local`` (which used bare ``uv sync``
    and wiped extras). A child process re-imports from disk and applies
    the post-pull installer.
    """
    console.print(
        "[cyan]Reinstalling with the post-update installer "
        "(fresh process — picks up new update logic)…[/cyan]"
    )
    # Import path: editable checkout is on sys.path via site-packages .pth
    # or running from repo. Prefer loading the file under *cwd* explicitly.
    code = (
        "import importlib.util, sys\n"
        "from pathlib import Path\n"
        f"cwd = {cwd!r}\n"
        "root = Path(cwd)\n"
        "sys.path.insert(0, str(root))\n"
        "sys.path.insert(0, str(root / 'kazma-cli'))\n"
        "path = root / 'kazma-cli' / 'kazma_cli' / 'update.py'\n"
        "if not path.is_file():\n"
        "    # Fallback: import installed package (editable)\n"
        "    from kazma_cli.update import _reinstall_local\n"
        "    sys.exit(0 if _reinstall_local(cwd) else 1)\n"
        "spec = importlib.util.spec_from_file_location('kazma_cli_update_postpull', path)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        # A dataclass looks its module up by name while it is being defined:
        # unregistered, update.py's first @dataclass raised and every update
        # fell back to the pre-pull installer (the drill VM, 2026-11-09).
        "sys.modules[spec.name] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "ok = bool(mod._reinstall_local(cwd))\n"
        "sys.exit(0 if ok else 1)\n"
    )
    try:
        result = _run_cmd(
            [sys.executable, "-P", "-c", code],
            cwd=cwd,
            timeout=_INSTALL_TIMEOUT_HEAVY,
        )
        if result.returncode == 0:
            return True
        err = (result.stderr or result.stdout or "").strip()
        console.print(
            f"[yellow]Post-update reinstall process failed "
            f"(exit {result.returncode}):[/yellow] {err[:500]}"
        )
    except subprocess.TimeoutExpired:
        console.print("[yellow]Post-update reinstall timed out.[/yellow]")
    except Exception as exc:
        console.print(f"[yellow]Post-update reinstall error:[/yellow] {exc}")

    # Last resort: in-process (may be stale logic if pre-pull)
    console.print("[dim]Falling back to in-process reinstall…[/dim]")
    return _reinstall_local(cwd)


def needs_extras_repair(cwd: str | None = None) -> bool:
    """True when recorded/needed extras are missing from the active venv."""
    root = cwd or str(_install_root() or Path.cwd())
    # Vector DB on disk but packages gone (the common post-uv-sync failure)
    if _vector_memory_data_present(root):
        if not (
            _module_available("chromadb")
            and _module_available("sentence_transformers")
        ):
            return True
    for extra in detect_active_extras(root):
        markers = _EXTRA_MARKERS.get(extra, ())
        if not markers:
            continue
        if not any(_module_available(m) for m in markers):
            return True
    return False


def _git_status_porcelain(cwd: str) -> str:
    """Return ``git status --porcelain`` output (empty if clean)."""
    result = _run_cmd(["git", "status", "--porcelain"], cwd=cwd)
    result.check_returncode()
    return result.stdout.strip()


def _commits_ahead_of_origin(cwd: str) -> int:
    """How many local commits are not on origin/main (0 = safe to reset)."""
    try:
        result = _run_cmd(
            ["git", "rev-list", "--count", f"{_UPDATE_REMOTE_REF}..HEAD"],
            cwd=cwd,
        )
        if result.returncode == 0 and result.stdout.strip().isdigit():
            return int(result.stdout.strip())
    except Exception:
        pass
    return 0


def _current_branch(cwd: str) -> str:
    """Return current branch name, or empty if detached/unknown."""
    try:
        result = _run_cmd(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=cwd,
        )
        if result.returncode == 0:
            name = (result.stdout or "").strip()
            if name and name != "HEAD":
                return name
    except Exception:
        pass
    return ""


def _git_index_locked(cwd: str) -> bool:
    return (Path(cwd) / ".git" / "index.lock").is_file()


def _update_state_path(cwd: str) -> Path:
    """Persist mid-update state under kazma-data (survives hard reset of tracked files)."""
    try:
        from kazma_core.paths import data_dir

        root = data_dir()
    except (ImportError, OSError):
        # The updater must still run when the package it is replacing cannot
        # import mid-update. `cwd` is the checkout being updated, not the
        # process CWD, so this names the same kazma-data the install uses.
        root = Path(cwd) / "kazma-data"
    root.mkdir(parents=True, exist_ok=True)
    return root / "update-state.json"


def _write_update_state(cwd: str, **fields: object) -> None:
    path = _update_state_path(cwd)
    payload: dict[str, object] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                payload.update(raw)
        except Exception:
            payload = {}
    payload.update(fields)
    import time

    payload["updated_at"] = time.time()
    try:
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except Exception:
        logger.warning("Could not write update state", exc_info=True)


def _read_update_state(cwd: str) -> dict[str, object]:
    path = _update_state_path(cwd)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _clear_update_state(cwd: str) -> None:
    path = _update_state_path(cwd)
    try:
        if path.is_file():
            path.unlink()
    except Exception:
        logger.warning("Could not clear update state", exc_info=True)


def _preflight_git(
    cwd: str,
    *,
    sync_main: bool = False,
    accept_discard_local_commits: bool = False,
) -> tuple[bool, str]:
    """Validate that a hard-reset update is safe. Returns (ok, branch_name)."""

    try:
        ver = _run_cmd(["git", "--version"], cwd=cwd)
        if ver.returncode != 0:
            console.print("[red]git is not working correctly.[/red]")
            return False, ""
    except FileNotFoundError:
        console.print("[red]git not found. Is Git installed and on PATH?[/red]")
        return False, ""

    if _git_index_locked(cwd):
        console.print(
            "[red]Git index is locked (.git/index.lock).[/red]\n"
            "Another git process may be running. If none is, remove the lock:\n"
            "  [cyan]Remove-Item .git\\index.lock[/cyan]   (PowerShell)\n"
            "  [cyan]rm -f .git/index.lock[/cyan]         (bash)"
        )
        return False, ""

    branch = _current_branch(cwd)
    if not branch:
        console.print(
            "[red]Detached HEAD — refuse automatic update.[/red]\n"
            "Checkout a branch first:\n"
            "  [cyan]git checkout main[/cyan]\n"
            "  [cyan]kazma update[/cyan]"
        )
        return False, ""

    if branch not in _TRACKING_BRANCHES:
        if sync_main:
            console.print(
                f"[yellow]On branch [bold]{branch}[/bold] — "
                "switching to main for the operator update path…[/yellow]"
            )
            co = _run_cmd(["git", "checkout", "main"], cwd=cwd)
            if co.returncode != 0:
                co = _run_cmd(["git", "checkout", "master"], cwd=cwd)
            if co.returncode != 0:
                console.print(
                    f"[red]Could not checkout main/master:[/red]\n"
                    f"{(co.stderr or co.stdout or '').strip()}\n"
                    "Create/fetch main first, then re-run "
                    "[cyan]kazma update --sync-main[/cyan]."
                )
                return False, ""
            branch = _current_branch(cwd)
            if branch not in _TRACKING_BRANCHES:
                console.print(
                    f"[red]Still not on main after checkout (now {branch!r}).[/red]"
                )
                return False, branch
            console.print(f"[green]Now on [bold]{branch}[/bold].[/green]")
        else:
            console.print(
                f"[red]Refusing to hard-reset branch [bold]{branch}[/bold].[/red]\n"
                "[bold]kazma update[/bold] is the operator path for [cyan]main[/cyan] only.\n"
                "Options:\n"
                "  1) Switch and update:  [cyan]git checkout main[/cyan] then "
                "[cyan]kazma update[/cyan]\n"
                "  2) Auto-switch:       [cyan]kazma update --sync-main[/cyan]\n"
                "  3) Keep developing on this branch with normal git "
                "(do not use hard reset)."
            )
            return False, branch

    ahead = _commits_ahead_of_origin(cwd)
    if ahead > 0 and not accept_discard_local_commits:
        console.print(
            f"[red]You have {ahead} local commit(s) not on {_UPDATE_REMOTE_REF}.[/red]\n"
            "Hard-reset would discard them. Options:\n"
            "  • Push / move them to a branch first\n"
            "  • Or re-run with [cyan]kazma update --accept-discard-local-commits[/cyan]\n"
            "    (explicitly discards those commits when syncing to origin/main)"
        )
        return False, branch

    if ahead > 0 and accept_discard_local_commits:
        console.print(
            f"[yellow]Will discard {ahead} local commit(s) not on "
            f"{_UPDATE_REMOTE_REF} (--accept-discard-local-commits).[/yellow]"
        )

    return True, branch


def _stash_local_changes(cwd: str) -> str | None:
    """Save tracked and untracked edits and return their immutable object ID."""
    status = _git_status_porcelain(cwd)
    if not status:
        return None

    console.print("[yellow]Local changes detected (would block a normal pull):[/yellow]")
    for line in status.splitlines()[:20]:
        console.print(f"  [dim]{line}[/dim]")
    if status.count("\n") >= 20:
        console.print("  [dim]…[/dim]")

    import time
    import uuid

    msg = f"{_STASH_MSG_PREFIX}{int(time.time())}-{uuid.uuid4().hex[:8]}"
    console.print(
        "[cyan]Stashing local changes so update can run without merge conflicts…[/cyan]"
    )
    # Include untracked so new local files don't block either.
    # Do NOT use -a (all): ignored files (secrets, .env) stay put.
    before = _stash_ids(cwd)
    result = _run_cmd(["git", "stash", "push", "-u", "-m", msg], cwd=cwd)
    after = _stash_ids(cwd)
    if result.returncode or not after or after[1:] != before:
        console.print(
            operator_message("packages.update.cannot_verify_stash") + "\n  git status\n  git stash list --format=%H"
        )
        return None
    oid = after[0]
    console.print(operator_message("packages.update.saved", oid=oid), soft_wrap=True)
    return oid


def _stash_ids(cwd: str) -> list[str]:
    result = _run_cmd(["git", "stash", "list", "--format=%H"], cwd=cwd)
    result.check_returncode()
    return result.stdout.splitlines()


def _show_saved_edits(oid: str) -> None:
    console.print(
        operator_message("packages.update.apply") + f"\n  git stash apply --index {oid}",
        soft_wrap=True, markup=False,
    )


def _finish_stash(cwd: str, oid: str) -> None:
    """Git drops by position only. Leave the copy alone if the stack moved."""
    try:
        if _stash_ids(cwd)[:1] == [oid]:
            result = _run_cmd(["git", "stash", "drop", "stash@{0}"], cwd=cwd)
            if not result.returncode:
                return
    except (OSError, subprocess.SubprocessError):
        logger.warning("Could not remove update stash %s", oid, exc_info=True)
    console.print(operator_message("packages.update.retained", oid=oid), soft_wrap=True)


def _restore_stash(cwd: str, oid: str) -> bool:
    """Apply once. Keep the saved copy through reinstall and guard resume."""
    result = _run_cmd(["git", "stash", "apply", "--index", oid], cwd=cwd)
    if result.returncode == 0:
        console.print(operator_message("packages.update.restored"), style="green")
        return True

    # Do not let the next boot read conflict markers in configuration files.
    console.print(operator_message("packages.update.not_restored"), style="yellow")
    _show_saved_edits(oid)
    reset = _run_cmd(["git", "reset", "--hard", "HEAD"], cwd=cwd)
    if reset.returncode:
        console.print(
            operator_message("packages.update.conflicts") + "\n  git status", style="red"
        )
    return False


def _heads_match_origin_main(cwd: str) -> bool:
    head = get_git_commit("HEAD")
    remote = get_git_commit(_UPDATE_REMOTE_REF)
    return bool(head and remote and head != "unknown" and head == remote)


def _fresh_version_report(cwd: str) -> tuple[str, str]:
    """Return (version, short_HEAD) from a clean subprocess (no stale imports)."""
    head = get_git_commit("HEAD")
    probe = (
        "import sys\n"
        "from pathlib import Path\n"
        f"root = Path({cwd!r})\n"
        "sys.path.insert(0, str(root / 'kazma-cli'))\n"
        "sys.path.insert(0, str(root))\n"
        "ver = 'unknown'\n"
        "try:\n"
        "    from kazma_cli.banner import _get_version\n"
        "    ver = _get_version() or ver\n"
        "except Exception:\n"
        "    try:\n"
        "        from importlib.metadata import version\n"
        "        ver = version('kazma')\n"
        "    except Exception:\n"
        "        pass\n"
        "print(ver)\n"
    )
    try:
        result = _run_cmd([sys.executable, "-P", "-c", probe], cwd=cwd, timeout=30.0)
        if result.returncode == 0 and (result.stdout or "").strip():
            return (result.stdout.strip(), head)
    except Exception:
        pass
    return (get_current_version(), head)


def _unmerged_paths(cwd: str) -> list[str]:
    """Files git holds in a conflict: a tree a boot must not read."""
    result = _run_cmd(["git", "diff", "--name-only", "--diff-filter=U"], cwd=cwd)
    return [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]


def _postflight_ok(cwd: str) -> bool:
    """True when HEAD matches origin/main, no file is in a conflict, and the CLI imports."""
    ok = True
    unmerged = _unmerged_paths(cwd)
    if unmerged:
        console.print(
            "[red]Postflight: files are in a conflict:[/red] " + ", ".join(unmerged[:8])
        )
        ok = False
    if not _heads_match_origin_main(cwd):
        console.print(
            f"[yellow]Postflight: HEAD ({get_git_commit('HEAD')}) "
            f"≠ {_UPDATE_REMOTE_REF} ({get_git_commit(_UPDATE_REMOTE_REF)}).[/yellow]"
        )
        ok = False
    else:
        console.print(
            f"[green]Postflight: HEAD matches {_UPDATE_REMOTE_REF} "
            f"({get_git_commit('HEAD')}).[/green]"
        )
    if not _verify_cli_importable():
        console.print(
            "[red]Postflight: kazma_cli / kazma_core not importable in this venv.[/red]"
        )
        ok = False
    else:
        console.print("[green]Postflight: CLI import OK.[/green]")
    return ok


def _is_server_running(port: int | None = None) -> bool:
    """Check if the Kazma server is running by probing the port."""
    import socket
    port = port or _resolve_server_port()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        result = sock.connect_ex(("127.0.0.1", port))
        sock.close()
        return result == 0
    except Exception:
        return False


def _packages_in_use() -> bool:
    """Kazma's server answers on its port, so it has the packages loaded."""
    return _is_server_running(_resolve_server_port())


_IN_USE = (
    "[red]Kazma's server is running; not replacing the packages it has loaded "
    "(on Windows the install would fail half way).[/red]"
)

# The pause reason `kazma update` gives the guard. An update that finds it
# (an earlier one failed half way) takes the pause over, and lifts it once
# its own install succeeds: the repair is the same one command.
_UPDATE_PAUSE_REASON = "kazma update: replacing Kazma's packages"
# How long an update waits for running chat turns before it stops Kazma.
_IDLE_TIMEOUT_S = 900.0
# What the updater calls on the guard (scripts/service/kazma_guard.py).
_GUARD_API = ("maintenance_preview", "stop_for_maintenance", "resume_after_maintenance", "read_pause")


def _guard_command() -> str:
    """This install's guard, as typed in the install folder."""
    script = os.path.join("scripts", "service", "kazma_guard.py")
    return f"{_install_python(_install_root())} {script}"


def _load_guard(root: Path | None) -> ModuleType | None:
    """This install's guard, loaded from ``scripts/service/kazma_guard.py``.

    The updater asks it to stop and start Kazma (:class:`_ServerHold`). None
    when the install has none (a wheel install) or it does not load. The
    guard is standard library only, and loading it runs only definitions.
    """
    if root is None:
        return None
    path = root / "scripts" / "service" / "kazma_guard.py"
    if not path.is_file():
        return None
    name = "kazma_guard_for_update"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name while it is being defined.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError, ImportError, ValueError):
        # Unreadable, broken, or a KAZMA_GUARD_* setting it cannot parse.
        logger.warning("Could not load the guard at %s", path, exc_info=True)
        return None
    finally:
        sys.modules.pop(name, None)
    if not all(callable(getattr(module, fn, None)) for fn in _GUARD_API):
        logger.warning("The guard at %s has no maintenance API", path)
        return None
    return module


class _ServerHold:
    """Kazma's server kept stopped, through its guard, while packages change.

    The running server holds its packages' files open -- on Windows a
    reinstall under it fails half way (WinError 32), leaving some packages
    new and some old -- and its guard restarts a server stopped any other way
    within seconds. So an update asks the guard. :meth:`acquire` waits until
    no chat turn runs, then has the guard stop Kazma and hold it; it holds a
    guard whose server is down too (crash-looping, in a backoff), which
    would otherwise start one in the middle of the install. :meth:`release`
    lifts the hold after a good install, and Kazma starts on the new
    packages. After a failed one Kazma stays stopped -- the guard would
    restart, again and again, a server that may not boot -- and the repair is
    the same command, which takes the hold over and lifts it once it
    succeeds. A server no guard supervises is never stopped here: the
    operator stops and starts it.

    Until 2026-10-02 every update refused while the server ran and printed
    the three guard commands to type around it.
    """

    def __init__(self, command: str) -> None:
        self.command = command
        self.port = _resolve_server_port()
        self.guard = _load_guard(_install_root())
        self.held = False

    def _plan(self) -> str:
        """``"guard"``: a live guard will stop and start Kazma. Otherwise why
        not: ``"no_guard"`` (none runs), ``"paused"`` (paused for something
        else) or ``"no_guard_script"`` (the install has no guard)."""
        if self.guard is None:
            return "no_guard_script"
        # Reads two files and never raises (the guard's own --status relies on it).
        return str(self.guard.maintenance_preview(_UPDATE_PAUSE_REASON))

    def preview(self) -> tuple[bool, str]:
        """Before anything changes: ``(True, what happens to Kazma)`` -- empty
        when nothing does -- or ``(False, why the update must not run)``.
        Print the refusal with ``soft_wrap=True``: Rich breaks a long line
        with a real newline, and a pasted command split in two runs half."""
        running = _is_server_running(self.port)
        plan = self._plan()
        if plan == "guard":
            if running:
                return True, (
                    "Kazma is stopped through its guard once no chat turn is running, "
                    "and started again after."
                )
            return True, "Kazma's guard is paused while the packages change, and starts Kazma after."
        if not running:
            return True, ""
        return False, self._refusal(plan)

    def _refusal(self, plan: str) -> str:
        head = (
            f"[red]Kazma's server is running (port {self.port}); its packages "
            "cannot be replaced while it has them loaded.[/red]\n"
        )
        if plan == "paused":
            pause = self._pause() or {}
            return head + (
                f"Its guard is paused ({pause.get('reason') or 'maintenance'}), so it did "
                "not start the server on the port and cannot stop it. Stop that server, "
                "then run the update again:\n"
                f"  [cyan]{self.command}[/cyan]"
            )
        if plan == "no_guard":
            return head + (
                "No guard is running for this install, so the update cannot stop and "
                "restart Kazma. The guard:\n"
                f"  [cyan]{_guard_command()} --status[/cyan]\n"
                "Or stop the server yourself, run this, then start it again:\n"
                f"  [cyan]{self.command}[/cyan]"
            )
        return head + (
            "Stop the server, run this, then start it again:\n"
            f"  [cyan]{self.command}[/cyan]"
        )

    def _pause(self) -> dict | None:
        # read_pause never raises: an unreadable file reads as a pause.
        pause = self.guard.read_pause() if self.guard is not None else None
        return pause if isinstance(pause, dict) else None

    def stop_for_update(self) -> bool:
        """Make the packages replaceable. False -- the reason printed, nothing
        changed -- when the update must not run."""
        running = _is_server_running(self.port)
        plan = self._plan()
        if plan != "guard":
            if running:
                console.print(self._refusal(plan), soft_wrap=True)
                return False
            return True
        if running:
            console.print("[cyan]Stopping Kazma through its guard once no chat turn is running…[/cyan]")
        else:
            console.print("[cyan]Pausing Kazma's guard while the packages change…[/cyan]")
        before = self._pause()
        outcome = ""
        try:
            outcome = str(self.guard.stop_for_maintenance(
                _UPDATE_PAUSE_REASON, idle_timeout_s=_IDLE_TIMEOUT_S,
            ))
        except OSError as exc:  # the pause file could not be written
            console.print(f"[red]The guard could not stop Kazma ({exc}); nothing was installed.[/red]")
        finally:
            # Interrupted (Ctrl+C in the wait) or failed part way: never leave
            # a pause behind that holds Kazma stopped for nothing. One an
            # earlier, failed update took stays: the packages may be broken.
            if not outcome and before is None:
                self.guard.resume_after_maintenance(_UPDATE_PAUSE_REASON, wait=False)
        if not outcome:
            return False
        if outcome == "held":
            self.held = True
            console.print("[green]Kazma is stopped; its guard holds it until the update is done.[/green]")
            return True
        if outcome == "busy":
            console.print(
                f"[red]A chat turn was still running after {_IDLE_TIMEOUT_S / 60:.0f} minutes, "
                "so Kazma was not stopped and nothing was installed.[/red]\n"
                "Run the update again when Kazma is idle."
            )
            return False
        if outcome in ("no_guard", "paused"):
            # Changed since the plan was read (the guard stopped, or someone paused it).
            if _is_server_running(self.port):
                console.print(self._refusal(outcome), soft_wrap=True)
                return False
            return True
        console.print(
            "[red]Kazma's guard did not stop the server in time; nothing was installed.[/red]\n"
            f"  [cyan]{_guard_command()} --status[/cyan]",
            soft_wrap=True,
        )
        return False

    def resume_after_update(self, ok: bool) -> bool:
        """After the install: start Kazma again after a good one, keep it
        stopped after a failed one. True when nothing more is needed."""
        if self.guard is None:
            return True
        guard = _guard_command()
        if not ok:
            pause = self._pause()
            if pause is not None and pause.get("reason") == _UPDATE_PAUSE_REASON:
                until = float(pause.get("until") or 0.0)
                when = (
                    datetime.fromtimestamp(until, UTC).strftime("%H:%M UTC")
                    if until else "you resume it"
                )
                console.print(
                    "[red]Kazma stays stopped: the update failed, and its packages may be "
                    "half replaced. Its guard would restart a server that may not boot, "
                    "again and again.[/red]\n"
                    "Repair with the same command; it starts Kazma again when it succeeds:\n"
                    f"  [cyan]{_update_command('--reinstall', '-y')}[/cyan]\n"
                    "Or start Kazma as it is:\n"
                    f"  [cyan]{guard} --resume[/cyan]\n"
                    f"The guard holds until {when}, then starts Kazma by itself.",
                    soft_wrap=True,
                )
            return False
        try:
            result = str(self.guard.resume_after_maintenance(_UPDATE_PAUSE_REASON))
        except OSError as exc:  # the pause file could not be removed
            console.print(
                f"[red]Could not start Kazma again ({exc}).[/red]\n  [cyan]{guard} --resume[/cyan]",
                soft_wrap=True,
            )
            return False
        if result == "up":
            return True
        if result == "slow":
            console.print(
                "[yellow]The update is installed, but Kazma has not answered within its "
                "start budget. Its guard keeps at it:[/yellow]\n"
                f"  [cyan]{guard} --status[/cyan]",
                soft_wrap=True,
            )
            return False
        if result == "unsupervised":
            console.print(
                "[yellow]The update is installed. No guard is running for this install, "
                "so nothing starts Kazma; this starts the guard, which starts it:[/yellow]\n"
                f"  [cyan]{guard} --reload[/cyan]",
                soft_wrap=True,
            )
            return not self.held
        if self.held:
            # not_paused / not_ours: the pause went away during the install.
            console.print(
                "[yellow]Supervision was resumed during the update (by someone else, or its "
                "pause expired), so Kazma may have started before the packages were in "
                "place. Reload it once it is idle:[/yellow]\n"
                f"  [cyan]{guard} --reload --when-idle[/cyan]",
                soft_wrap=True,
            )
            return False
        if result == "not_ours":
            pause = self._pause() or {}
            console.print(
                f"[dim]Supervision stays paused ({pause.get('reason')}); resume it when you "
                f"are done: {guard} --resume[/dim]",
                soft_wrap=True,
            )
        return True


# ---------------------------------------------------------------------------
# What new packages bring along: Chromium, and the containers' pinned images
# ---------------------------------------------------------------------------

#: Asked in a child (the packages just installed, Kazma's code as on disk
#: now): "absent" -- no Playwright, or no Chromium was ever set up --,
#: "current" or "missing".
_CHROMIUM_PROBE = (
    "import importlib.util\n"
    "from kazma_core.web_acquire import browser_isolation as b\n"
    "if importlib.util.find_spec('playwright') is None or not b.chromium_was_installed():\n"
    "    print('absent')\n"
    "elif b.chromium_installed():\n"
    "    print('current')\n"
    "else:\n"
    "    print('missing')\n"
)

#: Asked in a child, with the install's .env loaded (the container engine's
#: choice is a setting): one "<title>\t<outcome>" line per container service.
_IMAGES_PROBE = (
    "from kazma_core.env_files import load_env_files\n"
    "load_env_files(include_cwd=False)\n"
    "from kazma_core import container_services as cs\n"
    "from kazma_core.docker_cli import docker_argv\n"
    "from kazma_core.paths import get_project_root\n"
    "if docker_argv(['version']) is None:\n"
    "    raise SystemExit(0)\n"
    "docker = docker_argv\n"
    "root = get_project_root()\n"
    "for state, outcome in cs.refresh_images(root, root / '.env', docker):\n"
    "    print(f'{state.svc.title}\\t{outcome}')\n"
)


def _last_line(text: str | None) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _bring_chromium_along() -> bool:
    """The Chromium build the Playwright just installed launches.

    A Playwright release launches one Chromium build, and ``kazma update``
    installed a new Playwright without it: the browser tools and the daily
    canary's browser leg failed until someone ran ``playwright install
    chromium`` by hand. Only where Chromium was set up before; False when it
    was needed and could not be downloaded (said, with the command).
    """
    try:
        probe = subprocess.run([sys.executable, "-P", "-c", _CHROMIUM_PROBE], capture_output=True, text=True,
                               timeout=180, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        console.print(f"[yellow]Could not check Kazma's Chromium: {exc}[/yellow]")
        return False
    if _last_line(probe.stdout) != "missing":
        return True
    command = f"{_install_python(_install_root())} -m playwright install chromium"
    console.print("Downloading the Chromium build the new Playwright launches…")
    try:
        done = subprocess.run([sys.executable, "-P", "-m", "playwright", "install", "chromium"], capture_output=True,
                              text=True, timeout=1800, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        console.print(f"[yellow]Chromium was not downloaded ({exc}). The browser tools need it:[/yellow]\n"
                      f"  [cyan]{command}[/cyan]", soft_wrap=True)
        return False
    if done.returncode == 0:
        console.print("[green]Kazma's Chromium matches its Playwright.[/green]")
        return True
    console.print(f"[yellow]Chromium was not downloaded ({_last_line(done.stderr or done.stdout)}). "
                  f"The browser tools need it:[/yellow]\n  [cyan]{command}[/cyan]", soft_wrap=True)
    return False


def _refresh_container_images() -> bool:
    """Every container setup made, on the image its compose file now pins.

    The compose files pin each image by version and digest, and a new pin
    reached the file and never the running container (2026-11-13: SearXNG
    still ran ``searxng:latest``). Compose recreates a container whose image
    changed and keeps its volumes. A container setup did not make from this
    install's own compose file is left as it is. False when one could not be
    updated (said).
    """
    try:
        probe = subprocess.run([sys.executable, "-P", "-c", _IMAGES_PROBE], capture_output=True, text=True,
                               timeout=3600, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        console.print(f"[yellow]Could not check Kazma's containers: {exc}[/yellow]")
        return False
    ok = True
    for line in (probe.stdout or "").splitlines():
        title, _, outcome = line.partition("\t")
        if outcome == "updated":
            console.print(f"[green]{title} now runs the image its compose file pins; its old image "
                          "is removed.[/green]")
        elif outcome.startswith("updated; old image kept:"):
            console.print(f"[green]{title} now runs the image its compose file pins.[/green] "
                          f"[yellow]Its old image was kept: {outcome.split(':', 1)[1].strip()}[/yellow]",
                          soft_wrap=True)
        elif outcome.startswith("failed"):
            ok = False
            console.print(f"[yellow]{title} could not be moved to its pinned image: {outcome[7:].strip()}[/yellow]")
        elif outcome.startswith("needs_setup:"):
            ok = False
            secrets, _, command = outcome[len("needs_setup:"):].strip().partition(" (")
            console.print(
                f"[yellow]{title} was left on its old image: {secrets} is not in .env, and recreated it "
                f"would start on the shipped placeholder. Run {command.rstrip(')') or 'kazma setup install'}: "
                "it generates the secret, then moves it to its pinned image.[/yellow]",
                soft_wrap=True)
    if probe.returncode != 0:
        console.print(f"[yellow]Could not check Kazma's containers: {_last_line(probe.stderr)}[/yellow]")
        return False
    return ok


def _bring_along() -> bool:
    """After new packages are installed and Kazma serves again: what they
    need outside the environment (:func:`_bring_chromium_along`,
    :func:`_refresh_container_images`). Never fails the update: each says
    what it could not do."""
    chromium = _bring_chromium_along()
    images = _refresh_container_images()
    return chromium and images


def _install_held(command: str, install: Callable[[], bool]) -> str:
    """Run *install* with Kazma's server held stopped (:class:`_ServerHold`).

    ``"refused"``: nothing was stopped or installed (the reason is printed).
    ``"failed"``: the install failed; Kazma stays stopped where the guard
    held it. ``"done"``: installed, and Kazma is serving again where it was
    held. ``"not_back"``: installed, but Kazma did not come back (printed).
    """
    hold = _ServerHold(command)
    if not hold.stop_for_update():
        return "refused"
    ok = False
    try:
        ok = bool(install())
    finally:
        back = hold.resume_after_update(ok)
    if not ok:
        return "failed"
    _bring_along()
    return "done" if back else "not_back"


def _install_python(root: Path | None) -> str:
    """This install's Python, as typed in the install folder.

    A bare ``python`` may be another interpreter, or none at all on Windows.
    ``sys.executable`` is the one running ``kazma`` -- the install's own.
    Inside the install folder it is given relative (``.venv\\Scripts\\python.exe``
    runs as typed in cmd, PowerShell and a POSIX shell), in full elsewhere.
    """
    exe = sys.executable or "python"
    if root is not None:
        try:
            rel = os.path.relpath(exe, root)
        except ValueError:  # on another drive
            rel = ""
        if rel and not rel.startswith(".."):
            exe = rel
    return f'"{exe}"' if " " in exe else exe


def do_git_update(
    *,
    sync_main: bool = False,
    accept_discard_local_commits: bool = False,
) -> bool | str:
    """Primary operator update: preflight → stash → reset main → restore → reinstall.

    Safety rules:
    * Only hard-resets main/master (use ``--sync-main`` to checkout main first).
    * Local commits ahead of origin require ``--accept-discard-local-commits``.
    * Keep the exact stash until the update or rollback is complete.
    * Reinstall must leave ``kazma_cli`` importable or the update fails.
    """
    git_root = _find_git_root()
    if git_root is None:
        console.print("[red]Could not locate git repository root.[/red]")
        return False

    # Preflight, before git moves: on Windows the running server holds its
    # packages' files and a running launcher cannot be replaced, so the
    # reinstall would fail with WinError 32 halfway through (git updated but
    # package not reinstalled -- a broken state). A server its guard can stop
    # is stopped later, for the reinstall alone (_ServerHold).
    command = _update_command(
        "--sync-main" if sync_main else "",
        "--accept-discard-local-commits" if accept_discard_local_commits else "",
        "-y",
    )
    refusal = _launcher_refusal(command)
    if refusal is None:
        go, why = _ServerHold(command).preview()
        refusal = None if go else why
    if refusal:
        console.print(refusal, soft_wrap=True)
        return False

    cwd = str(git_root)
    stash_oid: str | None = None
    edits_restored = True
    # Crash-recovery (audit): _write_update_state records the phase at every
    # transition, but nothing ever read it — so an update killed mid-flight
    # (Ctrl+C during reinstall, OOM) left kazma-data/update-state.json at e.g.
    # phase="reset_ok" (HEAD advanced, reinstall never finished) with no
    # warning on the next `kazma update`. Surface it.
    try:
        _prior = _read_update_state(cwd)
        if _prior.get("phase") not in (None, "done"):
            console.print(
                "[yellow]WARNING: a previous update was interrupted "
                f"(phase={_prior.get('phase')!r}, "
                f"from_commit={_prior.get('from_commit')!r}).[/yellow]\n"
                "If `kazma serve` is broken, recover with: "
                f"[cyan]{_update_command('--reinstall', '-y')}[/cyan]",
                soft_wrap=True,
            )
            if _prior.get("stash_oid"):
                _show_saved_edits(str(_prior["stash_oid"]))
    except Exception:
        pass

    # Supply-chain gate (audit): refuse to pull+exec from a non-canonical
    # origin. kazma update hard-resets to origin/main and runs the freshly-
    # pulled installer, so an attacker who can redirect `origin` would gain
    # code execution on every operator who upgrades. Forks opt in via
    # KAZMA_UPDATE_REMOTE_ALLOWLIST.
    trusted, origin_url = _origin_is_trusted(cwd)
    if not trusted:
        console.print(
            "[red]Refusing update: origin remote is not the canonical Kazma repo.[/red]\n"
            f"  origin = {_shown_remote(origin_url) or '(unreadable)'}\n"
            "kazma update pulls and runs the installer from origin/main — an "
            "untrusted origin could execute arbitrary code.\n\n"
            "[yellow]If this is a legitimate fork, allow it with:[/yellow]\n"
            "  [dim]KAZMA_UPDATE_REMOTE_ALLOWLIST=github.com/youruser/yourfork "
            "kazma update[/dim]"
        )
        return False

    try:
        ok, branch = _preflight_git(
            cwd,
            sync_main=sync_main,
            accept_discard_local_commits=accept_discard_local_commits,
        )
        if not ok:
            return False

        from_commit = _checkout_head(cwd)
        if not from_commit:
            console.print(operator_message("packages.update.cannot_verify_head"))
            return False
        _write_update_state(
            cwd,
            phase="preflight_ok",
            stash_oid=None,
            branch=branch,
            from_commit=from_commit,
            target=_UPDATE_REMOTE_REF,
        )

        if _git_status_porcelain(cwd):
            stash_oid = _stash_local_changes(cwd)
            if not stash_oid or _git_status_porcelain(cwd):
                console.print(
                    "[red]Working tree still dirty — cannot update safely.[/red]"
                )
                return False
            _write_update_state(cwd, phase="stashed", stash_oid=stash_oid)

        console.print("[cyan]Fetching origin…[/cyan]")
        fetch = _run_cmd(["git", "fetch", "origin"], cwd=cwd)
        if fetch.returncode != 0:
            console.print(
                f"[red]git fetch failed:[/red]\n"
                f"{(fetch.stderr or fetch.stdout or '').strip()}"
            )
            if stash_oid:
                _restore_stash(cwd, stash_oid)
            return False

        ahead = _commits_ahead_of_origin(cwd)
        if ahead > 0 and not accept_discard_local_commits:
            console.print(
                f"[red]After fetch: {ahead} local commit(s) not on "
                f"{_UPDATE_REMOTE_REF}.[/red]\n"
                "Re-run with [cyan]--accept-discard-local-commits[/cyan] to discard them."
            )
            if stash_oid:
                _restore_stash(cwd, stash_oid)
            return False

        console.print(
            f"[cyan]Updating to {_UPDATE_REMOTE_REF} "
            "(hard reset — no merge commits)…[/cyan]"
        )
        # Optional supply-chain hardening: verify the target commit's signature
        # before resetting to it. Opt-in via KAZMA_UPDATE_VERIFY_SIGNATURES=1.
        if os.environ.get("KAZMA_UPDATE_VERIFY_SIGNATURES", "").strip().lower() in (
            "1", "true", "yes", "on",
        ):
            if not _target_commit_signed(cwd, _UPDATE_REMOTE_REF):
                console.print(
                    f"[red]Refusing update: target ({_UPDATE_REMOTE_REF}) is not "
                    "signed by a trusted key.[/red]\n"
                    "Unset KAZMA_UPDATE_VERIFY_SIGNATURES to skip this check."
                )
                if stash_oid:
                    _restore_stash(cwd, stash_oid)
                return False
            console.print("[green]Target commit signature verified.[/green]")
        _write_update_state(cwd, phase="resetting")
        result = _run_cmd(
            ["git", "reset", "--hard", _UPDATE_REMOTE_REF],
            cwd=cwd,
        )
        if result.returncode != 0:
            console.print(
                f"[red]git reset --hard {_UPDATE_REMOTE_REF} failed:[/red]\n"
                f"{(result.stderr or result.stdout or '').strip()}"
            )
            if stash_oid:
                _restore_stash(cwd, stash_oid)
            return False
        console.print(
            f"[green]Now at {_UPDATE_REMOTE_REF}[/green] "
            f"[dim]({get_git_commit('HEAD')})[/dim]"
        )
        _write_update_state(
            cwd,
            phase="reset_ok",
            to_commit=get_git_commit("HEAD"),
        )

        if stash_oid:
            _write_update_state(cwd, phase="restoring_stash")
            edits_restored = _restore_stash(cwd, stash_oid)

    except Exception as exc:
        from kazma_core.errors import described_error

        console.print(described_error(operator_message("packages.update.failed"), exc))
        if stash_oid:
            _show_saved_edits(stash_oid)
        return False

    # The server is stopped for the reinstall alone: the git work above runs
    # under it, as a deploy's pull does, and a refusal here (a turn still
    # running at the deadline) puts the checkout back.
    hold = _ServerHold(command)
    if not hold.stop_for_update():
        _roll_back_checkout(cwd, from_commit, stash_oid)
        return False
    ok = False
    try:
        ok = _reinstall_after_reset(cwd, from_commit, stash_oid)
    finally:
        back = hold.resume_after_update(ok)
    if ok:
        _bring_along()
    if not ok and not hold.held:
        console.print(
            "Repair the packages with:\n"
            f"  [cyan]{_update_command('--reinstall', '-y')}[/cyan]",
            soft_wrap=True,
        )
    if ok and back:
        if not edits_restored:
            return EDITS_NOT_RESTORED
        if stash_oid:
            _finish_stash(cwd, stash_oid)
        _clear_update_state(cwd)
    elif ok and stash_oid:
        _show_saved_edits(stash_oid)
    return ok and back


def _checkout_head(cwd: str) -> str:
    head = _run_cmd(["git", "rev-parse", "--verify", "HEAD"], cwd=cwd)
    return head.stdout.strip() if head.returncode == 0 else ""


def _restore_original_tree(cwd: str, oid: str) -> None:
    """Restore tracked content and index separately at the original base.

    A second stash apply fails on untracked files already put back by the
    first apply. They survive reset unless the update tracked the same name.
    Restore only missing ones, never overwrite new work.
    """
    for tree, flags in ((oid, ["--staged", "--worktree"]), (oid + "^2", ["--staged"])):
        result = _run_cmd(["git", "restore", "--source", tree, *flags, "--", "."], cwd=cwd)
        result.check_returncode()
    files = _run_cmd(["git", "ls-tree", "-rz", "--name-only", oid + "^3"], cwd=cwd)
    files.check_returncode()
    for name in files.stdout.split("\0"):
        if name and not os.path.lexists(Path(cwd) / name):
            result = _run_cmd(["git", "--literal-pathspecs", "restore", "--source", oid + "^3",
                               "--worktree", "--", name], cwd=cwd)
            result.check_returncode()


def _roll_back_checkout(cwd: str, from_commit: str, stash_oid: str | None) -> None:
    """Only report a verified reset, separately from package recovery."""
    actual = ""
    try:
        reset = _run_cmd(["git", "reset", "--hard", from_commit], cwd=cwd)
        actual = _checkout_head(cwd)
        if not reset.returncode and actual == from_commit:
            if stash_oid:
                _restore_original_tree(cwd, stash_oid)
            console.print(operator_message("packages.update.back", commit=from_commit), soft_wrap=True)
            _clear_update_state(cwd)
            return
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        from kazma_core.errors import described_error

        console.print(described_error(operator_message("packages.update.rollback_failed"), exc))
    _write_update_state(cwd, phase="rollback_failed", actual_head=actual, stash_oid=stash_oid)
    status = (operator_message("packages.update.incomplete", head=actual) if actual
              else operator_message("packages.update.unknown_head"))
    console.print(
        status + "\n" + operator_message("packages.update.reset_help") + f"\n  git reset --hard {from_commit}",
        soft_wrap=True, markup=False,
    )
    if stash_oid:
        _show_saved_edits(stash_oid)


def _reinstall_after_reset(cwd: str, from_commit: str, stash_oid: str | None) -> bool:
    """The git update's reinstall and postflight, with the server stopped."""
    _write_update_state(cwd, phase="reinstalling")
    if not _reinstall_via_subprocess(cwd):
        _write_update_state(cwd, phase="reinstall_failed")
        # Roll the tree back to the pre-update commit so the venv (still
        # expecting the old code) stays consistent. Previously a reinstall
        # failure left source advanced to origin/main while the venv was stale
        # → kazma serve hit ModuleNotFoundError on next boot (audit finding).
        console.print(
            "[yellow]Reinstall failed — rolling HEAD back to pre-update commit…[/yellow]"
        )
        _roll_back_checkout(cwd, from_commit, stash_oid)
        console.print(operator_message("packages.update.packages_incomplete"), style="red")
        return False

    _write_update_state(cwd, phase="postflight")
    if not _postflight_ok(cwd):
        _write_update_state(cwd, phase="postflight_failed")
        if stash_oid:
            _show_saved_edits(stash_oid)
        return False
    return True


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def print_help() -> None:
    """Print the update subcommand help text."""
    console.print("Kazma Update — [bold]primary[/bold] operator upgrade path")
    console.print()
    console.print("Usage: kazma update [options]")
    console.print()
    console.print("Options:")
    console.print("  --check, -c       Only check for updates, don't install (dry run)")
    console.print("  --force, -f       Sync git, or reinstall the release wheel, even if already latest")
    console.print("  --reinstall, -r   Only reinstall packages/extras: a checkout without git pull,")
    console.print("                    a wheel install from its own GitHub release")
    console.print("  --sync-main       If on a feature branch, checkout main first")
    console.print("  --accept-discard-local-commits")
    console.print(
        "                    Allow hard-reset when local commits are ahead of origin/main"
    )
    console.print("  --yes, -y         Skip confirmation prompt")
    console.print("  --help, -h        Show this help message")
    console.print()
    console.print("[bold]Operator installs (git / main):[/bold]")
    console.print("  • Preferred command: [cyan]kazma update[/cyan] (not manual git pull)")
    console.print("  • Only hard-resets [cyan]main[/cyan]/[cyan]master[/cyan] to origin/main")
    console.print("  • " + operator_message("packages.update.stash_help"))
    console.print(
        "  • Reinstall preserves optional extras; verifies [cyan]kazma_cli[/cyan] imports"
    )
    console.print("  • Ignored files (.env, secrets) are never stashed away")
    console.print(
        "  • A running server is stopped through its guard once no chat turn runs,"
    )
    console.print(
        "    and started again after; a failed install keeps it stopped (run it again)"
    )
    console.print()
    console.print("[bold]Developer clones:[/bold]")
    console.print(
        "  • Feature branches: use git, or [cyan]kazma update --sync-main[/cyan]"
    )
    console.print(
        "  • Local commits on main: move them, or pass --accept-discard-local-commits"
    )
    console.print()
    console.print(f"Repair wiped packages: [cyan]{_update_command('--reinstall', '-y')}[/cyan]", soft_wrap=True)
    console.print(
        '  or  [cyan]uv pip install -e ".[rag]"[/cyan]  '
        "(avoid bare [red]uv sync[/red])"
    )


def _confirm(prompt: str) -> bool:
    """Ask for yes/no confirmation. Returns ``True`` for yes."""
    try:
        response = input(prompt).strip().lower()
        return response in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _print_version_table(
    install_type: str,
    current_version: str,
    latest_version: str | None = None,
    current_commit: str | None = None,
    remote_commit: str | None = None,
) -> None:
    """Render a rich table summarising version information."""
    table = Table(title="Kazma Version Info", show_header=True)
    table.add_column("Field", style="cyan", no_wrap=True)
    table.add_column("Value", style="green")

    table.add_row("Install type", install_type)
    table.add_row("Current version", f"v{current_version}")
    if latest_version is not None:
        table.add_row("Latest version", f"v{latest_version}")
    if current_commit is not None:
        table.add_row("Current HEAD", current_commit)
    if remote_commit is not None:
        table.add_row("Remote main", remote_commit)

    console.print(table)


# ---------------------------------------------------------------------------
# Check & update flows
# ---------------------------------------------------------------------------

def _run_pip_check_and_update(
    current_version: str, check_only: bool, force: bool, skip_confirm: bool
) -> None:
    """Check the latest GitHub release and optionally install its wheel."""
    # If a monorepo is present, prefer git update even when pip-installed
    if _find_git_root() is not None:
        console.print("[dim]Local git repo detected — using git update path.[/dim]")
        _run_git_check_and_update(
            current_version,
            check_only,
            force,
            skip_confirm,
            sync_main=False,
            accept_discard_local_commits=False,
        )
        return

    release = get_latest_release()

    if release is None:
        console.print()
        console.print("[red]Could not read the latest release from GitHub.[/red]")
        console.print("If you cloned the repo, run from the monorepo: [cyan]git pull[/cyan]")
        console.print(f"Or check network / GitHub releases: https://github.com/{_GITHUB_REPO}")
        sys.exit(1)

    if not release.version:
        # A tag that is not vMAJOR.MINOR.PATCH: nothing to compare or install.
        console.print()
        console.print(f"[red]The newest release cannot be installed: {release.problem}.[/red]")
        console.print(f"Releases: {release.page}")
        sys.exit(1)

    latest = release.version
    console.print(f"  Latest:       [cyan]v{latest}[/cyan] (GitHub release)")
    console.print()
    _print_version_table("pip", current_version, latest_version=latest)

    update_available = is_newer(current_version, latest)

    if update_available:
        console.print()
        console.print(f"[green]Update available![/green] v{current_version} -> v{latest}")
    elif force:
        console.print()
        console.print("[yellow]Forcing update (--force)[/yellow]")
    else:
        console.print()
        console.print("[green]Already up to date.[/green]")
        return

    if check_only:
        console.print()
        console.print("[yellow]--check mode: not installing.[/yellow]")
        return

    command = _update_command("--force" if force else "", "-y")
    note = _refuse_or_note(command)

    if not skip_confirm:
        if not _confirm(f"Update kazma from v{current_version} to v{latest}?{note} [y/N] "):
            console.print("Update cancelled.")
            return

    extras = detect_active_extras()
    outcome = _install_held(
        command, lambda: do_pip_update(release, extras, reinstall=not update_available),
    )
    if outcome != "done":
        sys.exit(1)
    new_version = get_current_version()
    console.print()
    console.print(f"[green]Update complete![/green] Now at v{new_version}")


def _run_git_check_and_update(
    current_version: str,
    check_only: bool,
    force: bool,
    skip_confirm: bool,
    *,
    sync_main: bool = False,
    accept_discard_local_commits: bool = False,
) -> None:
    """Check git for updates and optionally sync main + reinstall."""
    try:
        commits_behind, log_lines = check_git_behind()
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        from kazma_ui.i18n import current_language, t

        console.print(t("settings.update_check_failed", current_language()), "Git", type(exc).__name__,
                      style="red", markup=False)
        sys.exit(1)
    current_commit = get_git_commit("HEAD")
    remote_commit = get_git_commit(_UPDATE_REMOTE_REF)

    console.print(f"  Current HEAD: [cyan]{current_commit}[/cyan]")
    console.print(f"  Remote main:  [cyan]{remote_commit}[/cyan]")
    console.print()
    _print_version_table(
        "git",
        current_version,
        current_commit=current_commit,
        remote_commit=remote_commit,
    )

    update_available = commits_behind > 0
    git_root = _find_git_root()
    cwd = str(git_root) if git_root else str(Path.cwd())

    if update_available:
        console.print()
        console.print(
            f"[green]Update available![/green] "
            f"{commits_behind} commit(s) behind {_UPDATE_REMOTE_REF}"
        )
        if log_lines:
            console.print()
            console.print("[bold]Recent changes:[/bold]")
            for line in log_lines[:10]:
                console.print(f"  {line}")
    elif force:
        console.print()
        console.print("[yellow]Forcing update (--force)[/yellow]")
    else:
        console.print()
        console.print("[green]Already up to date.[/green]")
        if needs_extras_repair(cwd):
            console.print()
            console.print(
                "[yellow]Optional packages missing "
                "(e.g. chromadb / sentence-transformers for VectorMemory).[/yellow]"
            )
            if check_only:
                console.print("[yellow]--check mode: not installing.[/yellow]")
                return
            command = _update_command("-y")
            note = _refuse_or_note(command)
            if not skip_confirm and not _confirm(f"Reinstall the preserved extras now?{note} [y/N] "):
                console.print("Cancelled.")
                return
            outcome = _install_held(command, lambda: _reinstall_via_subprocess(cwd))
            if outcome == "done":
                console.print("[green]Package repair finished.[/green]")
                return
            if outcome == "failed":
                console.print(
                    "[red]Repair incomplete.[/red] Try:\n"
                    f"  [cyan]{_update_command('--reinstall', '-y')}[/cyan]",
                    soft_wrap=True,
                )
            sys.exit(1)
        return

    if check_only:
        console.print()
        console.print("[yellow]--check mode: not installing.[/yellow]")
        return

    # Said before the question, not after it (do_git_update checks again).
    command = _update_command(
        "--sync-main" if sync_main else "",
        "--accept-discard-local-commits" if accept_discard_local_commits else "",
        "-y",
    )
    note = _refuse_or_note(command)

    if not skip_confirm:
        if not _confirm(
            f"Sync to {_UPDATE_REMOTE_REF} ({commits_behind} commit(s)) and reinstall?{note} [y/N] "
        ):
            console.print("Update cancelled.")
            return

    outcome = do_git_update(
        sync_main=sync_main,
        accept_discard_local_commits=accept_discard_local_commits,
    )
    if outcome == EDITS_NOT_RESTORED:
        new_version, new_commit = _fresh_version_report(cwd)
        console.print()
        console.print(
            "[yellow]Updated, but your local edits were NOT reapplied (see above): "
            "they are in the git stash.[/yellow]"
        )
        console.print(f"  Version: v{new_version}")
        console.print(f"  HEAD:    {new_commit}")
        sys.exit(3)
    if outcome:
        new_version, new_commit = _fresh_version_report(cwd)
        console.print()
        console.print("[green]Update complete![/green]")
        console.print(f"  Version: v{new_version}")
        console.print(f"  HEAD:    {new_commit}")
        if new_commit != "unknown" and new_commit not in new_version:
            # Soft note when version embedding lags HEAD (rare)
            console.print("  [dim]Tip: open a new shell if `kazma --version` still looks stale.[/dim]")
    else:
        sys.exit(1)


# ---------------------------------------------------------------------------
# A release install (kazma_cli.release_tree): updated from the source archive
# ---------------------------------------------------------------------------

#: A Kazma source archive is about 32 MB; nothing larger is downloaded.
_MAX_SOURCE_BYTES = 256 * 1024 * 1024


def _download_source(release: ReleaseInfo, folder: Path) -> Path | None:
    """*release*'s source archive in *folder*, once its SHA-256 matches the
    release's and its Sigstore bundle holds (required from SIGNED_FROM on);
    None, with the reason printed, otherwise. The rules of :func:`do_pip_update`."""
    import httpx

    page = release.page or f"https://github.com/{_GITHUB_REPO}/releases"
    path = folder / release.source_name
    sha = hashlib.sha256()
    size = 0
    bundle = b""
    with httpx.Client(timeout=_INSTALL_TIMEOUT, follow_redirects=True) as client:
        with client.stream("GET", release.source_url) as resp:
            resp.raise_for_status()
            with path.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > _MAX_SOURCE_BYTES:
                        console.print("[red]The download is larger than any Kazma source archive; "
                                      "not installing.[/red]")
                        return None
                    sha.update(chunk)
                    fh.write(chunk)
        if release.source_bundle_url:
            with client.stream("GET", release.source_bundle_url) as resp:
                resp.raise_for_status()
                for chunk in resp.iter_bytes():
                    bundle += chunk
                    if len(bundle) > MAX_BUNDLE_BYTES:
                        console.print("[red]The signature download is larger than any Sigstore "
                                      "bundle; not installing.[/red]")
                        return None
    if sha.hexdigest() != release.source_sha256:
        console.print("[red]The downloaded source archive does not match the release's SHA-256; "
                      "not installing.[/red]")
        console.print(f"Release: {page}")
        return None
    if release.source_bundle_url:
        try:
            signer = check_bundle(sha.digest(), bundle)
        except SignatureRefused as exc:
            console.print(f"[red]The source archive's Sigstore signature does not hold ({exc}); "
                          "not installing.[/red]")
            console.print(f"Release: {page}")
            return None
        console.print(f"[cyan]Signature verified: made by {signer}[/cyan]")
    else:
        console.print(f"[yellow]v{release.version} is older than Kazma's signed releases: its source "
                      "archive is checked by its SHA-256 only.[/yellow]")
    return path


def do_release_update(release: ReleaseInfo, root: Path, command: str) -> bool:
    """Update the release install at *root* to *release*: its verified source
    archive laid over the tree (:func:`kazma_cli.release_tree.apply_archive`),
    then the locked packages installed with Kazma held stopped, as after a git
    pull (:func:`_reinstall_via_subprocess`). An install that is refused or
    fails puts the tree back and its packages with it. Returns ``True`` on
    success; the newest backup is kept to roll back by hand."""
    from kazma_cli import release_tree

    if release.source_problem or not release.source_url:
        console.print(f"[red]Not updating to v{release.version}: "
                      f"{release.source_problem or 'the release has no source archive'}.[/red]")
        console.print(f"Release: {release.page}")
        return False
    with tempfile.TemporaryDirectory(prefix="kazma-update-") as tmp:
        archive = _download_source(release, Path(tmp))
        if archive is None:
            return False
        try:
            applied = release_tree.apply_archive(root, archive, release.version)
        except release_tree.ArchiveRefused as exc:
            console.print(f"[red]Not updating to v{release.version}: its source archive is refused ({exc}).[/red]")
            return False
        except OSError as exc:
            console.print(f"[red]Could not lay down v{release.version}'s files ({exc}); "
                          "nothing was changed.[/red]")
            return False
    console.print(f"[cyan]v{release.version}'s files are in place ({len(applied.replaced)} replaced, "
                  f"{len(applied.added)} added, {len(applied.removed)} removed).[/cyan]")
    outcome = _install_held(command, lambda: _reinstall_via_subprocess(str(root)))
    if outcome in ("done", "not_back"):
        release_tree.prune_backups(root, keep=applied.backup)
        return outcome == "done"
    console.print("[yellow]Putting back the previous release's files...[/yellow]")
    release_tree.rollback(applied)
    if outcome == "failed":
        # The new packages may be half installed: the old tree's, again.
        again = _install_held(command, lambda: _reinstall_via_subprocess(str(root)))
        if again != "done":
            console.print(f"[red]v{applied.old_version}'s packages are not back either. Run "
                          f"{_update_command('--reinstall', '-y')} to repair them.[/red]", soft_wrap=True)
    console.print(f"[red]Kazma stays at v{applied.old_version or 'its previous release'}.[/red]")
    return False


def _run_release_check_and_update(
    current_version: str, check_only: bool, force: bool, skip_confirm: bool
) -> None:
    """``kazma update`` on a release install: the newest release's source archive."""
    root = _find_release_root()
    if root is None:
        console.print("[red]This is not a release install.[/red]")
        sys.exit(1)
    release = get_latest_release()
    if release is None:
        console.print()
        console.print("[red]Could not read the latest release from GitHub.[/red]")
        console.print(f"Check network / GitHub releases: https://github.com/{_GITHUB_REPO}/releases")
        sys.exit(1)
    if not release.version:
        console.print()
        console.print(f"[red]The newest release cannot be installed: {release.problem}.[/red]")
        console.print(f"Releases: {release.page}")
        sys.exit(1)
    latest = release.version
    console.print(f"  Latest:       [cyan]v{latest}[/cyan] (GitHub release)")
    console.print()
    _print_version_table("release", current_version, latest_version=latest)
    if is_newer(current_version, latest):
        console.print()
        console.print(f"[green]Update available![/green] v{current_version} -> v{latest}")
    elif force:
        console.print()
        console.print("[yellow]Forcing update (--force)[/yellow]")
    else:
        console.print()
        console.print("[green]Already up to date.[/green]")
        return
    if check_only:
        console.print()
        console.print("[yellow]--check mode: not installing.[/yellow]")
        return
    command = _update_command("--force" if force else "", "-y")
    note = _refuse_or_note(command)
    if not skip_confirm and not _confirm(f"Update kazma from v{current_version} to v{latest}?{note} [y/N] "):
        console.print("Update cancelled.")
        return
    if not do_release_update(release, root, command):
        sys.exit(1)
    console.print()
    console.print(f"[green]Update complete![/green] Now at v{latest}")


# ---------------------------------------------------------------------------
# Sync entry point
# ---------------------------------------------------------------------------

def _refuse_or_note(command: str) -> str:
    """Before an install is asked for: exit when it cannot run now (a held
    launcher, a server nothing can stop), else what happens to Kazma, for
    the question (``" ..."``, or ``""`` when nothing does)."""
    refusal = _launcher_refusal(command)
    if refusal is None:
        go, note = _ServerHold(command).preview()
        if go:
            return f" {note}" if note else ""
        refusal = note
    console.print(refusal, soft_wrap=True)
    sys.exit(1)


def _reinstall_release_wheel(current_version: str, skip_confirm: bool, note: str = "") -> None:
    """``--reinstall`` on a release-wheel install: its own release again, with its extras."""
    release = _get_release(current_version)
    if release is None:
        console.print(f"[red]Could not read release v{current_version} from GitHub.[/red]")
        console.print(f"Releases: https://github.com/{_GITHUB_REPO}/releases")
        sys.exit(1)
    extras = detect_active_extras()
    if not skip_confirm and not _confirm(
        f"Reinstall kazma v{release.version} from its GitHub release?{note} [y/N] "
    ):
        console.print("Cancelled.")
        return
    outcome = _install_held(
        _update_command("--reinstall", "-y"),
        lambda: do_pip_update(release, extras, reinstall=True),
    )
    if outcome != "done":
        sys.exit(1)
    console.print("[green]Reinstall complete.[/green]")


def run(args: list[str]) -> None:
    """Dispatch the ``kazma update`` command."""
    flags, _positionals = parse_update_flags(args)

    if "--help" in flags or "-h" in flags:
        print_help()
        return

    check_only = "--check" in flags or "-c" in flags
    force = "--force" in flags or "-f" in flags
    skip_confirm = "--yes" in flags or "-y" in flags
    reinstall_only = "--reinstall" in flags or "-r" in flags
    sync_main = "--sync-main" in flags
    accept_discard_local_commits = "--accept-discard-local-commits" in flags

    install_type = detect_install_type()
    current_version = get_current_version()

    console.print()
    console.print("[bold]Kazma Update[/bold]")
    console.print(f"  Install type: [cyan]{install_type}[/cyan]")
    console.print(f"  Current:      [cyan]v{current_version}[/cyan]")

    # Package-only path (no git) — recover from bare uv sync / missing rag
    if reinstall_only:
        command = _update_command("--reinstall", "-y")
        note = _refuse_or_note(command)
        git_root = _install_root()  # a checkout's or a release install's folder
        if git_root is None:
            # A release-wheel install has no checkout to reinstall from: it
            # reinstalls its own release's wheel. Until 2026-09-30 this took
            # the current folder for the project and ran an editable install
            # of whatever the operator stood in.
            _reinstall_release_wheel(current_version, skip_confirm, note)
            return
        cwd = str(git_root)
        extras = detect_active_extras(cwd)
        # Always ensure rag when memory data exists or nothing detected but
        # user asked for reinstall after a wipe — default to rag for recovery.
        if not extras and _vector_memory_data_present(cwd):
            extras = ["rag"]
        if not extras:
            extras = ["rag"]  # safe recovery default for memory installs
            console.print(
                "[dim]No extras recorded — defaulting to [rag] for memory restore.[/dim]"
            )
        persist_extras(extras)
        console.print(f"[cyan]Reinstall extras:[/cyan] {', '.join(extras)}")
        if not skip_confirm and not _confirm(
            f"Reinstall packages for extras [{', '.join(extras)}]?{note} [y/N] "
        ):
            console.print("Cancelled.")
            return
        # In-process is fine: no git pull happened, module matches disk
        outcome = _install_held(command, lambda: _reinstall_local(cwd))
        if outcome == "done":
            console.print("[green]Reinstall complete.[/green]")
            return
        if outcome == "failed":
            console.print("[red]Reinstall failed.[/red]")
        sys.exit(1)

    if install_type == "release":
        _run_release_check_and_update(current_version, check_only, force, skip_confirm)
    elif install_type == "git":
        _run_git_check_and_update(
            current_version,
            check_only,
            force,
            skip_confirm,
            sync_main=sync_main,
            accept_discard_local_commits=accept_discard_local_commits,
        )
    else:
        _run_pip_check_and_update(current_version, check_only, force, skip_confirm)
