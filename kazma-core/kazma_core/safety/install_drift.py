"""A change to Kazma's install that no check stopped: noticed and said, never undone.

The text checks (``safety/python_writes``, ``safety/shell_paths``) and the
install guard (``safety/install_guard``) refuse what they see. What they do
not -- native code, a program started some other way, a person at the
keyboard -- would leave the install changed until the next deploy refused the
tree (live 2026-12-01: the deploy is how the change was found). So the
install's code is compared with its commit (review of the install block's
follow-ups):

- after a tool that writes or runs on this machine (``install_edits.
  INSTALL_DOORS``) finishes, at most once a minute (``agent/effect_journal``
  asks :func:`note_host_change`), in a process that runs the maintenance
  cadence (the server);
- on every maintenance pass (``worker_bootstrap._MAINTENANCE_SWEEPS``).

What counts, against the commit the deploy recorded (:data:`DEPLOY_RECORD`,
written after each pull by :func:`record_deploy`; HEAD when no deploy
recorded one): a file of the install's code whose bytes are not that
commit's blob (hashed here: git's own view can be hidden by an exclude, a
skip-worktree flag or a clean filter, and a filter would run its command in
the server), a HEAD that is not the deployed commit (code that got past the
checks could commit its change), a file under its code folders the commit
does not hold (its own ``.gitignore`` aside), a module or package at its top
git does not track, a folder a test or lint run leaves there
(``.pytest_cache``, ``.ruff_cache``, ...), a file of the base interpreter's
tree that changed since this process first looked (not its package and
scripts folders when the server never loads from them), and a file of the
server's environment (``.venv``) that is not as the record hashed it. Git is
asked only what the commit holds, with no global or system configuration,
no index lock and no fsmonitor. A file is read again when its size or time
changes, and every file once a day whatever they say.

A change is one alert (``install.changed``, its words in the catalog in both
languages) and a problem on the Dashboard naming the files, said again when
the set of files changes, until the tree is clean (``install.restored``).
Nothing is reverted: what changed may be the owner's own work, and undoing
it is the owner's call.

The record also holds the deploy's own progress (:data:`PROGRESS_KEY`,
written by ``scripts/deploy_live.py`` before its pull and as each later step
begins). A deploy that has not finished is said in its own words
(``install.deploy_unfinished``: "a deploy pulled X and stopped at <step>"),
never as a change outside a deploy, when files differ from its record or
once its last step began longer ago than any step runs (a deploy killed
mid-way sends no page of its own). While a step that writes the install is
under way (its pull, its package update, a revert's pull) and has not
failed, what differs is the deploy's own work and is said only once the
step stopped; the deploy records it when the step ends. Live 2026-12-12: a deploy pulled, its
image build failed, the pull was never recorded, and this check called the
deploy's own pull a change outside a deploy.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path

from kazma_core.store_registry import INSTALL_DEPLOY_RECORD

logger = logging.getLogger(__name__)

__all__ = [
    "CHANGED_KEY",
    "DEPLOY_RECORD",
    "DEPLOY_STEP_WORDS",
    "LEFT_BY_RUNS",
    "PROGRESS_KEY",
    "maintenance_check",
    "note_host_change",
    "record_deploy",
]

CHANGED_KEY = "install.changed"

#: The deploy's progress in its record, written by ``scripts/deploy_live.py``
#: (its ``progress``) and kept by :func:`record_deploy`: ``from`` the commit
#: before its pull, ``base`` origin/main before it, ``to`` the commit it
#: pulled ("" until the pull is in), ``step`` the step it began last (one of
#: :data:`DEPLOY_STEP_WORDS`), ``failed`` whether that step failed,
#: ``finished`` whether the deploy ended (deployed, or undone), ``at`` when
#: the step began.
PROGRESS_KEY = "deploy"

#: Each step of a deploy (``deploy_live.STEPS``) in words.
DEPLOY_STEP_WORDS: dict[str, str] = {
    "pull": "its pull",
    "packages": "the package update",
    "image": "the document worker image build",
    "reload": "the reload",
    "checks": "the checks of the new code",
    "revert": "undoing it",
}

#: An unfinished deploy whose last step began longer ago than this has
#: stopped: no step of a deploy runs this long (the longest waits an hour).
_DEPLOY_STOPPED_S = 2 * 3600.0
#: The deploy's steps that write the install before they record it (the
#: pull, the package update, the revert's pull): while one is under way,
#: what differs from the record is the deploy's own work.
_WRITING_STEPS = frozenset({"pull", "packages", "revert"})

#: Folders a test or lint run leaves at the install's top: git ignores them,
#: so their presence is asked (the 2026-12-01 deploy break).
LEFT_BY_RUNS: tuple[str, ...] = (".pytest_cache", ".pytest_tmp_run_skills_tests", ".ruff_cache",
                                 ".mypy_cache", "node_modules")

#: The fewest seconds between two checks a tool's finish starts.
_SOON_S = 60.0
#: How many files the alert names.
_NAMED = 20
#: Every file is read again at least this often, whatever its size and time
#: say (a rewrite of the same size with its time set back passes a look by
#: size and time alone).
_FULL_EVERY_S = 24 * 3600.0
#: The deploy's record, beside the checkout's other state (git never writes
#: it, and a guarded process may not): the commit deployed and the server's
#: environment as it was then.
DEPLOY_RECORD = INSTALL_DEPLOY_RECORD

_lock = threading.Lock()
_said: frozenset[str] = frozenset()
_since = 0.0
_cadence_seen = False
_scheduled = False
_last_check = 0.0
#: When every file was last read whatever its size and time (monotonic).
_full_at = 0.0
#: path -> ((size, mtime_ns, blob id), differs): a file not read again while unchanged.
_hashes: dict[str, tuple[tuple[int, int, str], bool]] = {}
#: The base interpreter's files as first seen: relative path -> ((size, mtime_ns), sha256).
_interpreter_seen: dict[str, tuple[tuple[int, int], str]] | None = None
#: The server environment's files: relative path -> ((size, mtime_ns), differs from the record).
_venv_seen: dict[str, tuple[tuple[int, int], bool]] = {}


def _install_changes() -> list[str] | None:
    """The install's code files that differ from its commit, relative to the
    checkout, sorted; [] for none; None when it cannot be told (no checkout,
    no git, git failed). Blocking: async callers use ``asyncio.to_thread``.

    Git's own view is not trusted: a global or repository exclude, a
    skip-worktree flag or a clean filter can hide a change from
    ``git status``, and a filter would run its command in this process. So
    git only lists what HEAD holds (``ls-tree``, with no global or system
    configuration) and this module hashes the files itself; the only ignore
    rules are HEAD's own ``.gitignore``."""
    from kazma_core.store_registry import (
        INSTALL_CODE_ENTRIES,
        install_checkout_root,
        untracked_code_at_top,
    )

    global _full_at
    checkout = install_checkout_root()
    if checkout is None or not (checkout / ".git").exists():
        return None
    git = shutil.which("git")
    if git is None:
        logger.warning("[install_drift] git is not on PATH; changes to the install cannot be seen")
        return None
    env = _git_env()
    full = time.monotonic() - _full_at >= _FULL_EVERY_S
    if full:
        _hashes.clear()
        _venv_seen.clear()
        _full_at = time.monotonic()
    record = _deploy_record(checkout)
    commit = str(record.get("commit") or "") if record else ""
    found: set[str] = set()
    if commit:
        # The deployed commit, not HEAD: code that got past every check could
        # commit its change, or move the branch, and HEAD would hold it.
        head = _git(git, checkout, env, "rev-parse", "HEAD")
        if head is not None and head.decode("ascii", errors="replace").strip() != commit:
            found.add(f"<HEAD is not the deployed commit {commit[:12]}>")
    commit = commit or "HEAD"
    tracked = _tracked(git, checkout, env, commit)
    if tracked is None:
        return None
    entries = {n.lower() for n in INSTALL_CODE_ENTRIES} - {".git", ".venv"}
    found |= {name for name in LEFT_BY_RUNS if (checkout / name).exists()}
    for path, sha in tracked.items():
        if path.split("/", 1)[0].lower() in entries and _differs(checkout / path, sha):
            found.add(path)
    folders = sorted(n for n in INSTALL_CODE_ENTRIES
                     if n.lower() in entries and n not in LEFT_BY_RUNS and (checkout / n).is_dir())
    added = _untracked(git, checkout, env, folders, tracked, commit)
    if added is None:
        return None
    found.update(added)
    # What an interpreter started in the checkout would import that git does
    # not hold: the install check's own rule (store_registry).
    found.update(untracked_code_at_top(checkout, {p.split("/", 1)[0] for p in tracked}))
    found.update(_interpreter_changes())
    if record:
        found.update(_venv_changes(checkout, record.get("venv")))
        if isinstance(record.get("git"), dict):
            # git's own programs: a hook or a configured command runs as the
            # owner at the next deploy's pull.
            now = _git_state(checkout)
            recorded = record["git"]
            found.update(name for name in set(now) | set(recorded)
                         if now.get(name) != recorded.get(name))
    if full:
        found.update(_bytecode_changes(checkout, folders))
    return sorted(found)


def _git_state(checkout: Path) -> dict[str, str]:
    """The checkout's own git programs: its configuration, its attributes
    (which name the filters the configuration runs) and every hook, each with
    its sha256."""
    git_dir = checkout / ".git"
    state = {}
    for rel in (".git/config", ".git/info/attributes"):
        if (checkout / rel).is_file():
            state[rel] = _file_hash(checkout / rel)
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        for hook in sorted(hooks.iterdir()):
            if hook.is_file() and not hook.name.endswith(".sample"):
                state[f".git/hooks/{hook.name}"] = _file_hash(hook)
    return state


#: Loads a cached code file and compiles its source in a process of its own
#: (a crafted cache could take down the process that loads it) and says
#: whether the two are the same code: ``same`` or ``differ``.
_SAME_CODE = """
import marshal, sys
cached, source, optimize = sys.argv[1], sys.argv[2], int(sys.argv[3])
with open(cached, "rb") as f:
    code = marshal.loads(f.read()[16:])
with open(source, "rb") as f:
    print("same" if code == compile(f.read(), source, "exec", dont_inherit=True,
                                    optimize=optimize) else "differ")
"""


def _bytecode_changes(checkout: Path, folders: list[str]) -> set[str]:
    """Cached code (``__pycache__``) of the install's code folders that this
    interpreter would load in place of its source and that is not its
    source's: a cache whose header matches the source's time and size (or
    hash) is loaded without the source being read. Compared by bytes, and by
    the code itself in a child when the bytes differ (marshal does not give
    the same bytes twice). Read on the daily full pass."""
    import importlib.util
    import struct
    import sys

    tag = sys.implementation.cache_tag
    changed: set[str] = set()
    for name in folders:
        for cached in (checkout / name).rglob(f"__pycache__/*.{tag}*.pyc"):
            try:
                source = Path(importlib.util.source_from_cache(str(cached)))
                data = cached.read_bytes()
                text = source.read_bytes()
                st = source.stat()
            except (OSError, ValueError):
                continue
            if len(data) < 16:
                continue
            flags = struct.unpack("<I", data[4:8])[0]
            if flags == 0:
                current = (struct.unpack("<I", data[8:12])[0] == (int(st.st_mtime) & 0xFFFFFFFF)
                           and struct.unpack("<I", data[12:16])[0] == (st.st_size & 0xFFFFFFFF))
            else:
                current = data[8:16] == importlib.util.source_hash(text)
            if not current:
                continue  # stale: the interpreter compiles the source instead
            optimize = 2 if ".opt-2." in cached.name else 1 if ".opt-1." in cached.name else 0
            if _same_code(cached, source, data, text, optimize):
                continue
            changed.add(cached.relative_to(checkout).as_posix())
    return changed


def _same_code(cached: Path, source: Path, data: bytes, text: bytes, optimize: int) -> bool:
    import marshal
    import sys

    code = compile(text, str(source), "exec", dont_inherit=True, optimize=optimize)
    if marshal.dumps(code) == data[16:]:
        return True
    try:
        done = subprocess.run(  # nosec B603 - this interpreter, a fixed script
            [sys.executable, "-I", "-c", _SAME_CODE, str(cached), str(source), str(optimize)],
            capture_output=True, text=True, timeout=60, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.stdout.strip() == "same"


def _deploy_record(checkout: Path) -> dict | None:
    """The deploy's record (:data:`DEPLOY_RECORD`), or None: an install no
    deploy recorded (a developer's checkout, one deployed before the record)
    is compared with its HEAD, as before. Read through a rename in flight:
    the deploy replaces it while the server reads it (``atomic_files``)."""
    import json

    from kazma_core.atomic_files import read_shared_text

    try:
        data = json.loads(read_shared_text(checkout / DEPLOY_RECORD))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("[install_drift] the deploy record cannot be read; HEAD is compared")
        return None
    return data if isinstance(data, dict) else None


def _venv_files(venv: Path) -> dict[str, tuple[int, int]]:
    """The server environment's files (bytecode caches aside): relative
    path -> (size, mtime_ns)."""
    import os

    now: dict[str, tuple[int, int]] = {}
    for folder, dirs, files in os.walk(venv):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            path = os.path.join(folder, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            now[os.path.relpath(path, venv).replace("\\", "/")] = (st.st_size, st.st_mtime_ns)
    return now


def _venv_changes(checkout: Path, baseline: object) -> set[str]:
    """Files of the server's environment (``.venv``) that are not as the
    deploy recorded them: added (a ``.pth`` file there runs at the server's
    start), removed, or with other bytes."""
    venv = checkout / ".venv"
    if not isinstance(baseline, dict) or not venv.is_dir():
        return set()
    changed: set[str] = set()
    now = _venv_files(venv)
    for rel, stat in now.items():
        recorded = baseline.get(rel)
        if not isinstance(recorded, list) or len(recorded) != 3:
            changed.add(rel)
            continue
        seen = _venv_seen.get(rel)
        if seen is not None and seen[0] == stat:
            differs = seen[1]
        else:
            differs = _file_hash(venv / rel) != recorded[2]
            _venv_seen[rel] = (stat, differs)
        if differs:
            changed.add(rel)
    changed |= {rel for rel in baseline if rel not in now}
    return {f".venv/{rel}" for rel in changed}


def record_deploy(checkout: Path | None = None) -> Path:
    """Write the deploy's record for *checkout* (this install's when None):
    the commit HEAD is now and the server environment's files with their
    hashes. The deploy runs this with the live install's own Python at once
    after each pull, and again after each step that writes the install (the
    package update). The deploy's progress (:data:`PROGRESS_KEY`) is kept:
    it is the deploy's to write. Written whole, its rename waiting out a
    reader (``atomic_files``). Blocking."""
    import json

    from kazma_core.atomic_files import atomic_write_text
    from kazma_core.store_registry import install_checkout_root

    checkout = checkout or install_checkout_root()
    if checkout is None:
        raise RuntimeError("no install checkout to record")
    git = shutil.which("git")
    head = _git(git, checkout, _git_env(), "rev-parse", "HEAD") if git else None
    if head is None:
        raise RuntimeError("git cannot say the deployed commit")
    venv = checkout / ".venv"
    files = _venv_files(venv) if venv.is_dir() else {}
    record = {
        "commit": head.decode("ascii", errors="replace").strip(),
        "written": time.time(),
        "git": _git_state(checkout),
        "venv": {rel: [size, mtime, _file_hash(venv / rel)]
                 for rel, (size, mtime) in sorted(files.items())},
    }
    progress = (_deploy_record(checkout) or {}).get(PROGRESS_KEY)
    if isinstance(progress, dict):
        record[PROGRESS_KEY] = progress
    target = checkout / DEPLOY_RECORD
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(record))
    return target


def _git_env() -> dict[str, str]:
    """git with no global or system configuration, no lock, no pager."""
    import os

    from kazma_core.security.child_env import tool_child_env

    return tool_child_env({"GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_GLOBAL": os.devnull,
                           "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1",
                           "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0"})


def _git(git: str, checkout: Path, env: dict[str, str], *args: str) -> bytes | None:
    try:
        done = subprocess.run(  # nosec B603 - fixed argv, no shell
            [git, "-C", str(checkout), "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.quotepath=false", *args],
            capture_output=True, timeout=120, check=False, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("[install_drift] git %s could not run: %s", args[0], type(exc).__name__)
        return None
    if done.returncode != 0:
        logger.warning("[install_drift] git %s failed (exit %s)", args[0], done.returncode)
        return None
    return done.stdout


def _tracked(git: str, checkout: Path, env: dict[str, str],
             commit: str = "HEAD") -> dict[str, str] | None:
    """Every file *commit* holds and its blob's id (submodules aside)."""
    out = _git(git, checkout, env, "ls-tree", "-r", "-z", "--full-tree", commit)
    if out is None:
        return None
    tracked: dict[str, str] = {}
    for record in out.decode("utf-8", errors="replace").split("\0"):
        meta, _, path = record.partition("\t")
        fields = meta.split()
        if len(fields) == 3 and fields[1] == "blob" and path:
            tracked[path] = fields[2]
    return tracked


def _blob_id(data: bytes, length: int) -> str:
    algorithm = "sha256" if length == 64 else "sha1"
    return hashlib.new(algorithm, b"blob %d\0" % len(data) + data,
                       usedforsecurity=False).hexdigest()


def _differs(file: Path, sha: str) -> bool:
    """Whether *file* is not HEAD's blob *sha*: missing, or its bytes (with
    Windows line endings folded, as the checkout writes them) hash to
    another blob. A file whose size and time are as last seen is not read
    again."""
    import os

    try:
        st = os.lstat(file)
    except OSError:
        return True
    key = (st.st_size, st.st_mtime_ns, sha)
    cached = _hashes.get(str(file))
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        data = os.readlink(file).encode("utf-8") if file.is_symlink() else file.read_bytes()
    except OSError:
        return True
    ids = {_blob_id(data, len(sha))}
    if b"\0" not in data[:8000]:
        # A text file, as git tells one (no NUL in its first 8000 bytes): the
        # checkout may have written it with Windows line endings. A binary's
        # bytes are compared as they are, so a \r put into one is seen.
        ids.add(_blob_id(data.replace(b"\r\n", b"\n"), len(sha)))
    differs = sha not in ids
    _hashes[str(file)] = (key, differs)
    return differs


def _untracked(git: str, checkout: Path, env: dict[str, str], folders: list[str],
               tracked: dict[str, str], commit: str = "HEAD") -> set[str] | None:
    """Files under the code folders HEAD does not hold, HEAD's own
    ``.gitignore`` aside: untracked ones, and any the index holds that HEAD
    does not."""
    import os
    import tempfile

    if not folders:
        return set()
    rules = (_git(git, checkout, env, "show", f"{commit}:.gitignore") if ".gitignore" in tracked
             else b"")
    handle, name = tempfile.mkstemp(prefix="kazma_drift_", suffix=".gitignore")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(rules or b"")
        others = _git(git, checkout, env, "ls-files", "-z", "--others", "--directory",
                      "--no-empty-directory",
                      f"--exclude-from={name}", "--", *folders)
        indexed = _git(git, checkout, env, "ls-files", "-z", "--", *folders)
    finally:
        try:
            os.unlink(name)
        except OSError:
            logger.warning("[install_drift] a temporary file was left: %s", name)
    if others is None or indexed is None:
        return None
    found = {p for p in others.decode("utf-8", errors="replace").split("\0") if p}
    found |= {p for p in indexed.decode("utf-8", errors="replace").split("\0")
              if p and p not in tracked}
    return found


def _interpreter_root() -> Path:
    import sys

    return Path(sys.base_prefix).resolve()


def _never_loaded(root: Path) -> set[str]:
    """Folders of the base interpreter this server never loads from: its
    package folders when none of them is on ``sys.path`` (an environment that
    leaves the system's packages out, as the install's ``.venv`` does), and
    then its scripts folder unless the interpreter itself lives there.
    Live 2026-12-18: the owner installed a package for his own work into
    that Python, and the watcher paged a change to Kazma that Kazma never
    loads."""
    import os
    import sys
    import sysconfig

    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    base = str(root)
    paths = sysconfig.get_paths(vars={"base": base, "platbase": base,
                                      "installed_base": base, "installed_platbase": base})
    on_path = {key(p) for p in sys.path if p}
    packages = {key(paths[name]) for name in ("purelib", "platlib") if paths.get(name)}
    if not packages or packages & on_path:
        return set()
    scripts = paths.get("scripts")
    executable = getattr(sys, "_base_executable", "") or sys.executable
    if scripts and key(scripts) != key(base) and key(os.path.dirname(executable)) != key(scripts):
        packages.add(key(scripts))
    return packages


def _interpreter_changes() -> set[str]:
    """Files of the base interpreter's tree (its standard library, which the
    server runs) that changed since this process first looked: none are
    reported on that first look, which is taken as the baseline. Folders the
    server never loads from (:func:`_never_loaded`) are not watched."""
    import os

    global _interpreter_seen
    root = _interpreter_root()
    skipped = _never_loaded(root)
    now: dict[str, tuple[int, int]] = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"
                   and os.path.normcase(os.path.abspath(os.path.join(folder, d))) not in skipped]
        for name in files:
            path = os.path.join(folder, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            now[os.path.relpath(path, root)] = (st.st_size, st.st_mtime_ns)
    if _interpreter_seen is None:
        _interpreter_seen = {rel: (stat, _file_hash(root / rel)) for rel, stat in now.items()}
        return set()
    changed: set[str] = set()
    for rel, stat in now.items():
        seen = _interpreter_seen.get(rel)
        if seen is None or (seen[0] != stat and seen[1] != _file_hash(root / rel)):
            changed.add(rel)
    changed |= {rel for rel in _interpreter_seen if rel not in now}
    return {f"<interpreter {root}>/{rel}" for rel in changed}


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _check_install_changes() -> list[str] | None:
    """Look at the install, and say a change once (a new set of files again)
    and when it is gone. Returns what :func:`_install_changes` found.
    Blocking."""
    global _said, _since, _last_check
    found = _install_changes()
    at_work, unfinished = _unfinished_deploy(found) if found is not None else (False, None)
    with _lock:
        _last_check = time.monotonic()
        if found is None or at_work:
            # A deploy writing the install that has not recorded it yet:
            # said once it records it, or once the step stopped.
            return found
        files = frozenset(found)
        if unfinished is not None:
            files |= {f"<deploy {unfinished.get('to')} {unfinished.get('step')} "
                      f"{unfinished.get('failed')}>"}
        if files and files != _said:
            _since = _since or time.time()
            _said = files
            if unfinished is not None:
                _say_unfinished(unfinished, sorted(found), _since)
            else:
                _say_changed(sorted(found), _since)
        elif not files and _said:
            lasted = time.time() - _since if _since else 0.0
            _said, _since = frozenset(), 0.0
            _say_restored(lasted)
    return found


def _unfinished_deploy(found: list[str]) -> tuple[bool, dict | None]:
    """``(at work, progress)`` for a deploy that has not finished
    (:data:`PROGRESS_KEY`). At work: one of :data:`_WRITING_STEPS` began
    less than :data:`_DEPLOY_STOPPED_S` ago and has not failed, so what
    differs is the deploy's own writing, not yet recorded; nothing is said.
    Otherwise the progress is returned when there is something to say:
    files differ from its record, or its last step began longer ago than
    any step runs (it stopped, and a deploy killed mid-way pages no one).
    ``(False, None)`` for nothing of a deploy's to say. Blocking."""
    from kazma_core.store_registry import install_checkout_root

    checkout = install_checkout_root()
    record = _deploy_record(checkout) if checkout is not None else None
    progress = record.get(PROGRESS_KEY) if record else None
    if not isinstance(progress, dict) or progress.get("finished") is not False:
        return False, None
    try:
        began = float(progress.get("at") or 0.0)
    except (TypeError, ValueError):
        began = 0.0
    stopped = time.time() - began >= _DEPLOY_STOPPED_S
    if (found and not stopped and progress.get("step") in _WRITING_STEPS
            and progress.get("failed") is not True):
        return True, None
    return False, (progress if found or stopped else None)


def _named(files: list[str]) -> str:
    return ", ".join(files[:_NAMED]) + (f" and {len(files) - _NAMED} more" if len(files) > _NAMED
                                        else "")


def _unfinished_words(progress: dict, files: list[str]) -> str:
    """What a deploy that did not finish left, in plain words: what it
    pulled, the step it stopped at, what differs from its record, and the
    way on."""
    step = str(progress.get("step") or "")
    doing = DEPLOY_STEP_WORDS.get(step, step or "a step")
    try:
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(progress.get("at") or 0.0)))
    except (TypeError, ValueError, OverflowError, OSError):
        when = "an unknown time"
    start = str(progress.get("from") or "")[:12] or "the commit it had"
    pulled = str(progress.get("to") or "")[:12]
    if step == "pull" and files:
        return (f"A deploy began pulling new code into Kazma's install at {when} (from {start}) "
                "and stopped before it recorded what it pulled, so these differ from the record: "
                f"{_named(files)}. If HEAD is the commit that deploy pulled and nothing else "
                "changed, finish it: scripts/deploy_live.py --live <install> --resume-pulled "
                "<that commit>. That refuses anything else.")
    stopped = "failed at" if progress.get("failed") is True else "stopped during"
    said = (f"A deploy of Kazma from {start}{f' to {pulled}' if pulled else ''} {stopped} {doing} "
            f"({when}). Kazma may still be running the code it had, and a restart would start "
            "what is on disk unchecked.")
    if files:
        way = ("the package update writes the server's environment: once it is right, record it "
               "(python -P -m kazma_core.safety.install_drift --record in the install), then "
               "deploy again" if step == "packages" else
               "look at what changed and put it back, then deploy again")
        return (f"{said} These files differ from what it recorded: {_named(files)}. The next "
                f"deploy refuses them: {way}.")
    return f"{said} Deploy again to finish it: the next deploy carries it on from {start}."


def _say_unfinished(progress: dict, files: list[str], since: float) -> None:
    from kazma_core.observability.alerts import AlertDispatcher
    from kazma_core.observability.ops_alerts import alert

    title = "A deploy of Kazma did not finish"
    detail = _unfinished_words(progress, files)
    # The step is read from a file: only one of the deploy's own step names is
    # logged, so the record cannot write a line of its own into the log.
    step = next((name for name in DEPLOY_STEP_WORDS if name == progress.get("step")), "unknown")
    logger.warning("[install_drift] a deploy did not finish (step %s, %d files differ)", step, len(files))
    alert("install.deploy_unfinished", title, detail, severity="warn", cooldown_s=0)
    AlertDispatcher.post_banner(subsystem=CHANGED_KEY, title=title, reason=detail,
                                severity="WARNING", status="DEGRADED", since=since,
                                link="/settings?tab=system")


def _say_changed(files: list[str], since: float) -> None:
    from kazma_core.observability.alerts import AlertDispatcher
    from kazma_core.observability.ops_alerts import alert

    named = _named(files)
    detail = (f"These files of Kazma's own install differ from its deploy: {named}. No check "
              "stopped this change, and Kazma has not undone it: look at what changed, then "
              "deploy again or restore the files. The next deploy refuses a changed tree.")
    logger.warning("[install_drift] the install was changed outside a deploy: %s", named)
    alert("install.changed", "Kazma's install was changed outside a deploy", detail,
          severity="error",
          cooldown_s=0)
    AlertDispatcher.post_banner(subsystem=CHANGED_KEY, title="Kazma's install was changed "
                                "outside a deploy", reason=detail, severity="ERROR",
                                status="DEGRADED", since=since, link="/settings?tab=system")


def _say_restored(lasted: float) -> None:
    from kazma_core.observability.alerts import AlertDispatcher
    from kazma_core.observability.ops_alerts import alert

    AlertDispatcher.resolve_alerts_for_subsystem(CHANGED_KEY)
    logger.info("[install_drift] the install matches its deploy again")
    alert("install.restored", "Kazma's install matches its deploy again",
          f"The changed files are back as deployed (the change lasted {lasted / 60:.0f} min).",
          severity="success", cooldown_s=0)


def maintenance_check() -> None:
    """The maintenance pass's look (``worker_bootstrap._MAINTENANCE_SWEEPS``):
    also marks this process as one that runs the cadence, so a tool's finish
    may start a look of its own. Blocking."""
    global _cadence_seen
    _cadence_seen = True
    _check_install_changes()


def note_host_change(tool: str) -> None:
    """A tool that writes or runs on this machine finished: look at the
    install soon (once a minute at most, one look at a time), in a process
    that runs the maintenance cadence. Never blocks; called on the loop."""
    global _scheduled
    from kazma_core.safety.install_edits import INSTALL_DOORS

    if tool not in INSTALL_DOORS or not _cadence_seen:
        return
    with _lock:
        if _scheduled:
            return
        _scheduled = True
        wait = max(0.0, _SOON_S - (time.monotonic() - _last_check))
    from kazma_core.background import spawn_background

    spawn_background(_look_soon(), name="install-drift-check", start_after=wait)


async def _look_soon() -> None:
    global _scheduled
    try:
        await asyncio.to_thread(_check_install_changes)
    finally:
        with _lock:
            _scheduled = False


#: ``--check``'s exit codes: the install is as recorded; it is not; it cannot be told.
CHECK_CLEAN, CHECK_CHANGED, CHECK_UNKNOWN = 0, 10, 11


def _main(argv: list[str]) -> int:
    """The deploy's two steps: ``--check`` before it pulls (a change since
    the last deploy is named, so the next record does not take it in) and
    ``--record`` after."""
    global _full_at
    if argv == ["--record"]:
        print(f"recorded {record_deploy()}")
        return 0
    if argv == ["--check"]:
        _full_at = time.monotonic() - _FULL_EVERY_S - 1  # every file read, cached code too
        found = _install_changes()
        if found is None:
            print("the install cannot be compared with its deploy here")
            return CHECK_UNKNOWN
        for name in found:
            print(name)
        return CHECK_CHANGED if found else CHECK_CLEAN
    print("usage: python -P -m kazma_core.safety.install_drift --check | --record")
    return 2


if __name__ == "__main__":  # the deploy: python -P -m kazma_core.safety.install_drift ...
    import sys

    raise SystemExit(_main(sys.argv[1:]))
