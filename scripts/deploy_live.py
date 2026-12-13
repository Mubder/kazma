#!/usr/bin/env python3
"""Deploy to the live install, check it, and undo it when it fails (resilience plan C2).

Run from the dev checkout, after pushing ``main``::

    .venv/Scripts/python.exe scripts/deploy_live.py --live C:/Users/balfa/kazma

It uses only what the live install allows: a plain ``git pull`` (the checkout
must have no modified tracked files), the live guard's ``--reload
--when-idle``, ``kazma update --reinstall -y`` when ``pyproject.toml``
changed, and the document worker image build when Kazma's core changed.
Then it checks, in order:

1. the server answers ``/health/ready`` and ``/health/deep`` with the new
   commit (``/health/live``'s build);
2. one test turn in a private chat kept out of memory ("Reply with the word
   OK"), answered OK, then the chat deleted; an approval card it raises is
   denied through the approval route first, never left waiting;
3. no ERROR or CRITICAL line in the server's log since the new boot.

When a check fails it undoes the deploy the only way the live install allows:
it reverts the deployed commits on ``origin/main`` (in a worktree of its own,
never on a checkout's HEAD), pushes, pulls the revert
into the live install and reloads; then it pages the owner (the live guard's
``--page``) with what failed. ``--no-revert`` stops after the page instead.
Every step is printed; nothing secret is.

Each deploy keeps the whole output of every step it ran on the live install
in ``.kazma/deploy/<time>.log`` of the dev checkout, and a failure names the
lines that say what went wrong, never the last 300 characters (2026-11-13: a
package update's error was lost behind a settings warning). When the deploy
had changed ``pyproject.toml``, the revert puts the reverted code's packages
back -- ``kazma update --reinstall -y``, else every package rewritten with
uv while the guard holds Kazma (:func:`repair_packages`) -- instead of a
reload: that day the failed update had removed Kazma itself, the revert's
reload lifted the update's hold, and the server crash-looped for 18 minutes.

What the deploy puts on disk is recorded at once (the live install's own
``install_drift --record``): right after the pull, and again after the
package update. Its progress is in the same record (:func:`progress`: before
the pull, and as each later step begins), so a step that fails or a deploy
that is killed leaves the install as recorded and the deploy named as not
finished; the next run carries it on from the commit before its pull, and
the drift check says "a deploy pulled X and stopped at <step>". Live
2026-12-12, before this: a deploy pulled, its image build failed, the pull
was never recorded, the drift check called it a change outside a deploy and
every later deploy refused the tree. ``--resume-pulled <sha>`` is the way
out of that state, once and only when nothing but the pull moved the install
(:func:`resume_after_pull`).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

DEV = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 9090  # kazma_core.server_port.DEFAULT_PORT; this script runs before the live install's code


def _atomic_files():
    """``kazma_core.atomic_files``, loaded by its file path, a module of the
    standard library only: this script imports nothing of Kazma's package,
    whose ``__init__`` sets git and libpq variables a later ``git push``
    would inherit."""
    return _load_by_path("_kazma_atomic_files", DEV / "kazma-core" / "kazma_core" / "atomic_files.py")


def _git_read():
    """``kazma_core.safety.git_read``, loaded by its file path as
    :func:`_atomic_files` is (it too imports the standard library only)."""
    return _load_by_path("_kazma_git_read", DEV / "kazma-core" / "kazma_core" / "safety" / "git_read.py")


def _load_by_path(name: str, source: Path):
    loaded = sys.modules.get(name)
    if loaded is not None:
        return loaded
    spec = importlib.util.spec_from_file_location(name, source)
    if spec is None or spec.loader is None:
        raise OSError(f"cannot load {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a module run from a path is registered first
    spec.loader.exec_module(module)
    return module


def _read_shared_text(path: Path) -> str:
    """A file another process replaces (a guard file, the deploy record),
    read through its rename (section 39)."""
    return _atomic_files().read_shared_text(path)


def live_base(live: Path) -> str:
    """The live install's page: its ``KAZMA_PORT`` (its .env), else 9090."""
    raw = env_value(live / ".env", "KAZMA_PORT").strip()
    port = int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else DEFAULT_PORT
    return f"http://127.0.0.1:{port}"
# The document worker image's tag hashes every file of kazma_core the build
# sends, its Dockerfile and requirements (kazma_core.documents.worker_image):
# any change there needs the image built for the new code, BEFORE the reload.
DOCUMENT_PATHS = ("kazma-core/kazma_core/", "deploy/document-worker/")


def say(text: str) -> None:
    print(text, flush=True)


#: This deploy's log: the whole output of every step run on the live install.
_LOG: list[Path] = []


def _start_log(dev: Path) -> Path:
    folder = dev / ".kazma" / "deploy"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("%Y%m%d-%H%M%S.log")
    _LOG[:] = [path]
    return path


def _record(argv: list[str], code: int, out: str) -> None:
    if not _LOG:
        return
    try:
        with _LOG[0].open("a", encoding="utf-8") as handle:
            handle.write(f"\n$ {' '.join(argv)}\n[exit {code}]\n{out}\n")
    except OSError:
        pass


#: Words of a line that says what went wrong.
_PROBLEM_WORDS = ("error", "failed", "denied", "traceback", "exception", "cannot", "could not", "refused",
                  "not found", "no module")


def essential(out: str, limit: int = 6) -> str:
    """The lines of *out* that say what went wrong (the last *limit*), else
    its last 300 characters. Kazma's settings-store notice is never one."""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    picked = [ln for ln in lines
              if any(w in ln.lower() for w in _PROBLEM_WORDS) and not ln.startswith("[ConfigStore]")]
    text = " | ".join(picked[-limit:]) if picked else (out or "")[-300:]
    where = f" (whole output: {_LOG[0]})" if _LOG else ""
    return text[-1200:] + where


def _git_programs_off() -> tuple[str, ...]:
    """The ``-c`` words under which git runs on the live checkout: none of
    its hooks and no fsmonitor, since a hook or a command its configuration
    names would run as the owner at the deploy's pull. The hooks part is
    ``git_read.no_hook_settings()``, the one copy: the null device by its
    absolute name and every hook event off. ``os.devnull`` is ``nul`` on
    Windows, which git takes as a folder of the work tree."""
    words: list[str] = []
    for key, value in _git_read().no_hook_settings():
        words += ["-c", f"{key}={value}"]
    return (*words, "-c", "core.fsmonitor=false")


#: Every git command run on the live checkout takes these (above).
GIT_PROGRAMS_OFF = _git_programs_off()


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(repo), *GIT_PROGRAMS_OFF, *args], capture_output=True,
                          text=True, check=False)
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout.strip()


#: Endings that make a file at the live checkout's top importable by an
#: interpreter that starts there (store_registry.IMPORTABLE_SUFFIXES).
IMPORTABLE_SUFFIXES = (".py", ".pyc", ".pyd", ".pyw", ".so", ".pth")


def untracked_importables(live: Path) -> list[str]:
    """Entries at the live checkout's top that an interpreter started there
    would import and git does not track: a module a tool wrote beside
    serve.py (uvicorn.py) would be the server's own once it restarts, and a
    pull leaves an untracked file where it is."""
    tracked = set(git(live, "ls-tree", "--name-only", "HEAD").splitlines())
    found = []
    for entry in sorted(live.iterdir(), key=lambda p: p.name):
        if entry.name in tracked:
            continue
        if (entry.is_file() and entry.name.lower().endswith(IMPORTABLE_SUFFIXES)) or (
                entry.is_dir() and (entry / "__init__.py").is_file()):
            found.append(entry.name)
    return found


def live_python(live: Path) -> str:
    for candidate in (live / ".venv" / "Scripts" / "python.exe", live / ".venv" / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    raise RuntimeError(f"no virtual environment in {live}")


def run_live(live: Path, *args: str, timeout: float = 1800) -> tuple[int, str]:
    argv = [live_python(live), "-P", *args]
    done = subprocess.run(argv, cwd=str(live), capture_output=True, text=True,
                          timeout=timeout, check=False, encoding="utf-8", errors="replace")
    out = ((done.stdout or "") + (done.stderr or "")).strip()
    _record(argv, done.returncode, out)
    return done.returncode, out


def run_cmd(argv: list[str], cwd: Path, timeout: float = 3600) -> tuple[int, str]:
    """A program other than the live Python (uv), logged like :func:`run_live`."""
    try:
        done = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        _record(argv, -1, str(exc))
        return -1, str(exc)
    out = ((done.stdout or "") + (done.stderr or "")).strip()
    _record(argv, done.returncode, out)
    return done.returncode, out


#: Imported in a child of the live Python: what a broken environment loses
#: first (Kazma itself, its server, its settings loader).
_WHOLE = "import kazma_core, kazma_cli, kazma_gateway, kazma_ui.app, dotenv"


def environment_problem(live: Path) -> str:
    """Why the live environment cannot run Kazma, or "" when it can."""
    code, out = run_live(live, "-c", _WHOLE, timeout=600)
    return "" if code == 0 else essential(out)


def recorded_extras(live: Path) -> list[str]:
    """The optional extras the live install records (``.kazma/installed_extras.json``)."""
    try:
        data = json.loads((live / ".kazma" / "installed_extras.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    extras = data.get("extras") if isinstance(data, dict) else None
    return [str(e) for e in extras or () if str(e).replace("-", "").isalnum()]


def repair_packages(live: Path, attempts: int = 2, pause_s: float = 15.0) -> str:
    """Every package of the live environment rewritten for the checkout as it
    is now, with Kazma held stopped by its guard; "" when Kazma can run again
    (then resumed), else the problem (Kazma stays held: resumed broken, the
    guard would only restart it and page).

    ``--reinstall``: a failed install can leave a package's record with its
    files gone, and a plain install takes it as installed (2026-11-13:
    ``dotenv``)."""
    uv = shutil.which("uv")
    if not uv:
        return "uv is not on PATH: the packages cannot be put back"
    extras = recorded_extras(live)
    spec = ".[" + ",".join(extras) + "]" if extras else "."
    code, out = run_live(live, "scripts/service/kazma_guard.py", "--pause", "--stop", "--reason",
                         "deploy: putting Kazma's packages back", timeout=300)
    if code != 0:
        return f"the guard did not hold Kazma: {essential(out)}"
    problem = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(pause_s)
        code, out = run_cmd([uv, "pip", "install", "--reinstall", "--python", live_python(live), "-e", spec], live)
        problem = essential(out) if code != 0 else environment_problem(live)
        if not problem:
            run_live(live, "scripts/service/kazma_guard.py", "--resume", timeout=120)
            return ""
    return f"the packages could not be put back; Kazma stays held: {problem}"


def env_value(path: Path, key: str) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    value = ""
    for line in lines:
        name, sep, rest = line.partition("=")
        if sep and name.strip() == key and not line.lstrip().startswith("#"):
            value = rest.strip().strip('"').strip("'")
    return value


def owner_token(live: Path) -> str:
    """The owner's API token for the deploy check (``kazma spaces migrate``
    makes it: ``<install>/.kazma/owner_api.token``), or "" when there is
    none."""
    try:
        return (live / ".kazma" / "owner_api.token").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


#: The owner's own space, which every check names. Once Spaces is on, an
#: owner in more than one space (a shared one too) is refused a space route
#: that names none (``space_required``, 400): live 6 Dec, the test chat
#: could not be kept out of memory and a good deploy was paged as failed.
#: With Spaces off, naming the space a request runs in anyway is a no-op.
OWNER_SPACE = "default"


class Server:
    """The live server's HTTP API, signed in as the owner: with the owner's
    API token when the install has one (Spaces decision N15), else with the
    install's shared secret. A token the server no longer takes (expired,
    revoked) falls back to the secret for the rest of the run. Every request
    names the owner's own space (:data:`OWNER_SPACE`)."""

    def __init__(self, live: Path, base: str | None = None) -> None:
        self.base = base or live_base(live)
        self.secret = env_value(live / ".env", "KAZMA_SECRET")
        self.token = owner_token(live)

    def _open(self, method: str, path: str, body: dict | None, timeout: float):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if OWNER_SPACE:
            req.add_header("X-Kazma-Space", OWNER_SPACE)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        elif self.secret:
            req.add_header("X-Kazma-Secret", self.secret)
        return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 -- loopback, fixed scheme

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0):
        try:
            return self._open(method, path, body, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code != 401 or not (self.token and self.secret):
                raise
            self.token = ""
            return self._open(method, path, body, timeout)

    def json(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, dict]:
        try:
            with self.request(method, path, body, timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8") or "{}")
            except ValueError:
                return exc.code, {}
        except (urllib.error.URLError, OSError, ValueError):
            return 0, {}


def wait_for_build(server: Server, commit: str, timeout: float = 900.0) -> str:
    """Wait until the live server answers with *commit*. Returns the problem or ""."""
    deadline = time.monotonic() + timeout
    seen = ""
    while time.monotonic() < deadline:
        status, data = server.json("GET", "/health/live", timeout=10)
        build = (data.get("build") or {}) if isinstance(data, dict) else {}
        seen = str(build.get("commit") or "")
        if status == 200 and seen and commit.startswith(seen[:7]):
            return ""
        time.sleep(5)
    return f"the server did not come back on {commit[:12]} within {int(timeout)} s (it answers {seen or 'nothing'})"


def check_health(server: Server) -> str:
    for path in ("/health/ready", "/health/deep"):
        deadline = time.monotonic() + 300
        status = 0
        while time.monotonic() < deadline:
            status, _data = server.json("GET", path, timeout=30)
            if status == 200:
                break
            time.sleep(10)
        if status != 200:
            return f"{path} answered {status or 'nothing'}"
    return ""


#: Approval cards one test turn may raise; each is denied. More is a turn
#: that keeps asking, and the check fails.
MAX_DENIALS = 3


def deny_approval(server: Server, payload: dict) -> str:
    """Deny the card the test turn raised, through the approval route a
    person's Deny uses (the card's own thread and interrupt id). Returns the
    problem or ""."""
    thread_id = str(payload.get("thread_id") or "")
    if not thread_id:
        return "the test turn asked for an approval that names no chat"
    status, data = server.json("POST", f"/api/approve/{thread_id}",
                               {"action": "deny", "interrupt_id": str(payload.get("interrupt_id") or ""),
                                "reason": "deploy check: a test turn runs no tool"})
    if status != 200:
        reason = (data.get("reason") or data.get("error") or "") if isinstance(data, dict) else ""
        return f"the test turn's approval could not be denied (HTTP {status}{': ' + str(reason) if reason else ''})"
    return ""


def test_turn(server: Server) -> str:
    """One turn in a private chat kept out of memory; the chat deleted after.

    A turn that stops for an approval is never left waiting: the card is
    denied through the approval route, as a person's Deny is, the turn's
    answer is read on, and only then is the chat deleted. Live 2026-11-27 the
    check's model asked for ``python_exec``, the stream waited at the card,
    the chat was deleted under it, and the run supervisor paged the turn
    "stuck: nothing is running it"."""
    session = f"deploy-check-{uuid.uuid4().hex[:12]}"
    status, _ = server.json("PUT", f"/api/memory/v2/chats/{session}/memory", {"remember": False})
    if status not in (200, 404):
        return f"the test chat could not be kept out of memory (HTTP {status})"
    answer, done, denied, problem = "", False, 0, ""
    try:
        with server.request("POST", "/api/chat/stream",
                            {"message": "Reply with the word OK and nothing else.", "session_id": session},
                            timeout=300) as resp:
            event = ""
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                    continue
                if not line.startswith("data:") or event not in ("done", "turn_complete", "approval_required"):
                    continue
                try:
                    payload = json.loads(line[5:].strip() or "{}")
                except ValueError:
                    payload = {}
                if event == "approval_required":
                    denied += 1
                    problem = ("the test turn kept asking for approvals" if denied > MAX_DENIALS
                               else deny_approval(server, payload if isinstance(payload, dict) else {}))
                    if problem:
                        break
                    continue  # the turn goes on in this stream after the Deny
                answer = str(payload.get("content") or answer) if isinstance(payload, dict) else answer
                done = True
                if event == "done":
                    break
    except (urllib.error.URLError, OSError) as exc:
        return f"the test turn failed: {type(exc).__name__}"
    finally:
        server.json("DELETE", f"/api/chat/sessions/{session}", {})
    if problem:
        return problem
    if not done:
        return "the test turn never finished"
    if "OK" not in answer.upper():
        return f"the test turn answered {answer[:80]!r}, not OK"
    return ""


def new_boot(live: Path, after_epoch: float) -> float:
    """When the server the reload started was spawned: the guard's last
    ``child.spawned`` event at or after *after_epoch*, else *after_epoch*.

    The log check reads from there. Read from the reload request, it took the
    old server's last seconds as the new build's: on 2026-11-12 the guard's
    stop also stopped the old server's restic check, which logged "restic
    check FAILED" 4 s before the new server existed, and the deploy reverted
    a good commit."""
    from datetime import datetime

    try:
        lines = (live / ".kazma" / "guard.log").read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]
    except OSError:
        return after_epoch
    found = after_epoch
    for line in lines:
        try:
            rec = json.loads(line)
            if rec.get("event") != "child.spawned":
                continue
            when = datetime.fromisoformat(str(rec.get("ts"))).timestamp()
        except (ValueError, AttributeError):
            continue
        if when >= after_epoch:
            found = when
    return found


def log_errors(live: Path, since_epoch: float) -> list[str]:
    """ERROR and CRITICAL lines of the server's log written since *since_epoch*."""
    found = []
    log = live / ".kazma" / "kazma.log"
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-20000:]
    except OSError:
        return []
    from datetime import datetime

    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("level") not in ("ERROR", "CRITICAL"):
            continue
        try:
            when = datetime.fromisoformat(str(rec.get("timestamp"))).timestamp()
        except ValueError:
            continue
        if when >= since_epoch:
            found.append(f"{rec.get('level')} {rec.get('logger')}: {str(rec.get('message'))[:160]}")
    return found


#: ``kazma_guard.py --reload``'s exit when the guard kept the running server
#: because the new code could not start on this PC (its reload preflight).
RELOAD_WAITS_EXIT = 4


def reload_waits_for_windows(live: Path) -> dict | None:
    """After ``--reload`` exited :data:`RELOAD_WAITS_EXIT`: the guard's
    preflight record when Windows' file check refused a file the new code
    needs (``windows_check``), else None -- the code itself failed, or there
    is no record to tell, and the deploy is undone as any failed one."""
    try:
        state = json.loads(_read_shared_text(live / ".kazma" / "guard.state.json") or "{}")
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("reload_action") != "kept_running":
        return None
    record = state.get("reload_preflight")
    return record if isinstance(record, dict) and record.get("windows_check") is True else None


#: ``install_drift --check``'s exit codes (kazma_core.safety.install_drift).
CHECK_CLEAN, CHECK_CHANGED = 0, 10

#: The deploy's record in the live install (``store_registry.
#: INSTALL_DEPLOY_RECORD``) and the key of the deploy's progress in it
#: (``install_drift.PROGRESS_KEY``): this script imports nothing of Kazma's.
DEPLOY_RECORD = ".kazma/install_deploy.json"
PROGRESS_KEY = "deploy"

#: The deploy's steps from its pull on, each written to the record's
#: progress as it begins (``install_drift.DEPLOY_STEP_WORDS`` says each).
STEPS = ("pull", "packages", "image", "reload", "checks", "revert")


def _load_record(live: Path) -> dict | None:
    """The live install's deploy record: {} when there is none, None when it
    cannot be read (then it is never written over)."""
    try:
        data = json.loads(_read_shared_text(live / DEPLOY_RECORD))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_record(live: Path, text: str) -> None:
    """The record replaced whole, as ``install_drift.record_deploy`` writes
    it (``atomic_files``: a reader never sees half, and the rename waits out
    the server's drift check reading it)."""
    target = live / DEPLOY_RECORD
    target.parent.mkdir(parents=True, exist_ok=True)
    _atomic_files().atomic_write_text(target, text)


def progress(live: Path, run: dict, step: str, *, failed: bool = False, finished: bool = False) -> bool:
    """Write where the deploy is into its record's progress: *run* holds
    ``from`` (the commit before its pull), ``base`` (origin/main before it)
    and ``to`` (the commit pulled, "" until the pull is recorded). The next
    deploy carries an unfinished one on, and the drift check names it in its
    own words. False when it could not be written (said)."""
    if step not in STEPS:
        raise ValueError(f"not a step of the deploy: {step}")
    run.update(step=step, failed=failed, finished=finished, at=time.time())
    record = _load_record(live)
    if record is None:
        say("   the deploy record cannot be read: the deploy's progress was not written")
        return False
    record[PROGRESS_KEY] = dict(run)
    try:
        _write_record(live, json.dumps(record))
    except OSError as exc:
        say(f"   the deploy's progress could not be written: {type(exc).__name__}")
        return False
    return True


def unfinished_deploy(live: Path) -> dict | None:
    """The record's progress when a deploy began and did not finish, else None."""
    found = (_load_record(live) or {}).get(PROGRESS_KEY)
    return found if isinstance(found, dict) and found.get("finished") is False else None


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    done = subprocess.run(["git", "-C", str(repo), *GIT_PROGRAMS_OFF, "merge-base", "--is-ancestor", older,
                           newer], capture_output=True, text=True, check=False)
    return done.returncode == 0


def _drift_check(live: Path) -> tuple[int, str]:
    return run_live(live, "-m", "kazma_core.safety.install_drift", "--check", timeout=1800)


def _resume_hint(live: Path, out: str) -> str:
    """When the check's findings include a moved HEAD that is on origin/main:
    the way out if a deploy pulled it and stopped before recording it."""
    if not any(line.startswith("<HEAD is not the deployed commit") for line in out.splitlines()):
        return ""
    head = git(live, "rev-parse", "HEAD", check=False)
    if not head or not is_ancestor(live, head, "origin/main"):
        return ""
    return (f"If a deploy pulled {head[:12]} and stopped before recording it, and nothing else changed: "
            f"scripts/deploy_live.py --live {live} --resume-pulled {head[:12]} finishes it (it refuses "
            "anything else).")


def install_as_recorded(live: Path) -> bool:
    """Before a pull, the live install is held to its last deploy's record
    (its own code, ``install_drift --check``): a change since then would be
    taken into the next record and called restored. A change is named and
    nothing is done; an install whose code cannot check yet (deployed before
    the check) goes on, said."""
    say("-> checking the install against its last deploy")
    code, out = _drift_check(live)
    if code == CHECK_CLEAN:
        return True
    if code == CHECK_CHANGED:
        say("   the install changed since its last deploy; nothing was done:")
        for line in out.splitlines()[:20]:
            say(f"     {line}")
        hint = _resume_hint(live, out)
        if hint:
            say(f"   {hint}")
        page(live, "A deploy found the install changed since the last one",
             "Nothing was deployed. Look at what changed, restore it, then deploy: "
             + "; ".join(out.splitlines()[:10]) + (f". {hint}" if hint else ""))
        return False
    say(f"   the install could not check itself (exit {code}): {essential(out)}; going on")
    return True


#: A commit id as ``--resume-pulled`` takes it.
_COMMIT_ID = re.compile(r"[0-9a-f]{7,64}")


def _refuse_resume(why: str) -> bool:
    say(f"   --resume-pulled refused: {why}. Nothing was done.")
    return False


def resume_after_pull(live: Path, sha: str) -> bool:
    """``--resume-pulled <sha>``: the way out, once, for an install a deploy
    pulled into and never recorded (live 2026-12-12: the record then came
    after the image build, which failed after the pull, and the drift check
    called the deploy's own pull a change outside a deploy). It goes on only
    when all of these hold; otherwise nothing is done:

    - HEAD is *sha* exactly, and *sha* is on origin/main (fetched now) and
      follows the recorded commit;
    - git sees no change to a tracked file (the deploy's first check);
    - with the record's commit set to *sha*, the install's own drift check
      finds nothing: every file is *sha*'s, nothing is added, and the
      environment and git's own programs are as the record holds them. So
      the only finding was that HEAD moved; a hand edit, even to a file the
      pull also changed, is still found and refused.

    The record then names *sha* and holds an unfinished deploy from the
    recorded commit, saying it was resumed (its ``resumed``: from, to, when,
    kept until the next deploy begins), which this deploy carries on (the
    package update and the image build judged from there). The deploy's log
    says it too. A refusal after the record was set puts it back byte for
    byte."""
    sha = sha.strip().lower()
    say(f"-> --resume-pulled {sha}: is the install only what a deploy pulled?")
    loaded = _load_record(live)
    recorded = str((loaded or {}).get("commit") or "")
    if loaded is None or not recorded:
        return _refuse_resume("no deploy record names a commit (deploy without --resume-pulled)")
    if not _COMMIT_ID.fullmatch(sha):
        return _refuse_resume(f"{sha!r} is not a commit id")
    head = git(live, "rev-parse", "HEAD")
    if git(live, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}", check=False) != head:
        return _refuse_resume(f"HEAD is {head[:12]}, not {sha}")
    if head == recorded:
        return _refuse_resume(f"the record already names {head[:12]}: there is nothing to resume")
    try:
        git(live, "fetch", "origin")
    except RuntimeError as exc:
        return _refuse_resume(f"origin could not be fetched ({exc})")
    if not is_ancestor(live, head, "origin/main"):
        return _refuse_resume(f"{head[:12]} is not on origin/main")
    if not is_ancestor(live, recorded, head):
        return _refuse_resume(f"{head[:12]} does not follow the recorded commit {recorded[:12]}")
    original = _read_shared_text(live / DEPLOY_RECORD)
    now = time.time()
    resumed = dict(loaded, commit=head)
    resumed[PROGRESS_KEY] = {"from": recorded, "base": recorded, "to": head, "step": "pull", "failed": False,
                             "finished": False, "at": now,
                             "resumed": {"from": recorded, "to": head, "at": now}}
    _write_record(live, json.dumps(resumed))
    say("-> checking the install against the pulled commit")
    code, out = _drift_check(live)
    if code == CHECK_CLEAN:
        _record(["--resume-pulled", sha], 0, f"the record's commit {recorded} -> {head}: only the pull had moved it")
        say(f"   only the pull moved the install: the record names {head[:12]}, and this deploy carries on "
            f"from {recorded[:12]}")
        return True
    _write_record(live, original)
    if code == CHECK_CHANGED:
        say("   more than the pull changed the install; the record is as it was:")
        for line in out.splitlines()[:20]:
            say(f"     {line}")
        page(live, "A deploy's --resume-pulled found the install changed",
             f"Beyond the pull of {head[:12]}, these differ: " + "; ".join(out.splitlines()[:10])
             + ". Nothing was deployed; look at what changed and restore it.")
        return False
    return _refuse_resume(f"the install could not check itself (exit {code}): {essential(out)}")


def record_deploy(live: Path) -> str:
    """The deploy's record (``safety/install_drift``): the commit on disk and
    the server environment's files, written by the live install's own code
    right after each pull and after each step that writes the install, so
    its drift check compares the install with what the deploy put there, not
    with whatever HEAD says later. "" when written, else the problem."""
    say("-> recording what the deploy put on disk")
    code, out = run_live(live, "-m", "kazma_core.safety.install_drift", "--record", timeout=600)
    if code != 0:
        problem = essential(out)
        say(f"   the record could not be written: {problem}")
        return problem
    return ""


def page(live: Path, title: str, detail: str) -> None:
    code, out = run_live(live, "scripts/service/kazma_guard.py", "--page", title, "--detail", detail, timeout=120)
    say(f"   paged the owner ({'sent' if code == 0 else 'NOT sent: ' + out[-200:]})")


def deploy(live: Path, *, dev: Path = DEV, revert: bool = True, skip_turn: bool = False,
           server: Server | None = None, resume_pulled: str = "") -> int:
    if git(live, "status", "--porcelain", "--untracked-files=no"):
        say("The live checkout has modified tracked files: a pull would refuse. Nothing was done.")
        return 2
    strays = untracked_importables(live)
    if strays:
        say("The live checkout holds modules git does not track at its top, which the server "
            f"would import: {', '.join(strays)}. Look at them and remove them. Nothing was done.")
        return 2
    if resume_pulled:
        if not resume_after_pull(live, resume_pulled):
            return 2
    elif not install_as_recorded(live):
        return 2
    before = git(live, "rev-parse", "HEAD")
    say(f"live is at {before[:12]}")
    unfinished = unfinished_deploy(live)
    if unfinished:
        # A deploy that stopped after its pull: this one carries it on, so
        # what it pulled is updated, built, reloaded and checked too.
        start = str(unfinished.get("from") or before)
        base = str(unfinished.get("base") or start)
        say(f"   the deploy from {start[:12]} did not finish (it stopped at {unfinished.get('step')}): "
            "this one carries it on")
    else:
        # The live checkout may keep a local commit (its kazma.yaml), so its
        # pull is a merge: what was deployed is what origin/main gained.
        start, base = before, git(live, "rev-parse", "origin/main")
    run = {"from": start, "base": base, "to": ""}
    if unfinished and isinstance(unfinished.get("resumed"), dict):
        run["resumed"] = unfinished["resumed"]  # --resume-pulled's note stays with the deploy it began
    # Named before the pull: stopped anywhere after it, the deploy is never
    # taken for a change outside a deploy.
    if not progress(live, run, "pull"):
        say("Nothing was done.")
        return 2
    say("-> pull")
    try:
        # A merge, named: with no `pull.rebase` set (a fresh machine) git
        # refuses to pick for a checkout with its own commit.
        git(live, "pull", "--no-rebase", "--no-edit")
    except RuntimeError as exc:
        progress(live, run, "pull", failed=True)
        say(f"FAILED: {exc}")
        page(live, "A deploy's pull failed", f"{exc}. Nothing new was deployed; the next deploy pulls again.")
        return 1
    after = git(live, "rev-parse", "HEAD")
    shipped = (base, git(live, "rev-parse", "origin/main"))
    if after == start:
        progress(live, run, "pull", finished=True)
        say("Nothing new to deploy.")
        return 0
    # What the pull put on disk is recorded at once: a later step that
    # fails (the image build, live 2026-12-12) leaves the install as
    # recorded, and the progress says the deploy has not finished.
    trouble = record_deploy(live)
    if trouble:
        progress(live, run, "pull", failed=True)
        page(live, "A deploy pulled new code and could not record it",
             f"{after[:12]} is pulled; Kazma keeps running the code it had. The drift check names the pulled files "
             f"until they are recorded: {trouble}. Once the record can be written, finish the deploy: "
             f"scripts/deploy_live.py --live {live} --resume-pulled {after[:12]}")
        return 1
    run["to"] = after
    progress(live, run, "pull")
    changed = git(live, "diff", "--name-only", start, after).splitlines()
    say(f"-> deployed {start[:12]}..{after[:12]} ({len(changed)} files)")
    packages = "pyproject.toml" in changed
    if packages:
        progress(live, run, "packages")
        say("-> pyproject.toml changed: kazma update --reinstall -y")
        code, out = run_live(live, "-m", "kazma_cli", "update", "--reinstall", "-y", timeout=3600)
        # What the update wrote is the deploy's, whether or not it worked.
        trouble = record_deploy(live)
        if code != 0:
            return fail(live, dev, shipped, after, f"the package update failed: {essential(out)}", revert,
                        packages=True, run=run)
        if trouble:
            progress(live, run, "packages", failed=True)
            page(live, "A deploy updated Kazma's packages and could not record them",
                 f"{after[:12]}: {trouble}. Kazma keeps running the code it had; nothing was reverted. Once the"
                 " environment is right, record it (<live python> -P -m kazma_core.safety.install_drift --record)"
                 " and deploy again: the next deploy carries this one on.")
            return 1
    if any(path.startswith(DOCUMENT_PATHS) for path in changed):
        progress(live, run, "image")
        say("-> Kazma's core changed: building the document worker image for it")
        code, out = run_live(live, "scripts/document_worker_image.py", "build", timeout=3600)
        if code != 0:
            return fail(live, dev, shipped, after, f"the worker image build failed: {essential(out)}", revert,
                        packages=packages, run=run)
    progress(live, run, "reload")
    boot_from = time.time()
    say("-> reload when idle")
    code, out = run_live(live, "scripts/service/kazma_guard.py", "--reload", "--when-idle", timeout=1200)
    waits = reload_waits_for_windows(live) if code == RELOAD_WAITS_EXIT else None
    if waits is not None:
        # The code is not at fault: a revert would push an undo of good code
        # to main, and its own reload would wait the same way (review M3).
        step = str(waits.get("step") or "a part of the new version")
        say(f"   the update waits: Windows' file check did not allow a file the new version needs ({step});"
            " Kazma keeps running the version it had. Not reverted.")
        # The live tree now holds the new version: anything that starts Kazma
        # without the guard's check (a crash restart, `kazma update`, a
        # reboot) starts it, so the page says so (review L-5, 2026-11-27).
        page(live, "A deploy waits for Windows' file check",
             f"{after[:12]} is pulled; Kazma keeps running the version it had. Windows' file check did not allow"
             f" a file the new version needs ({step}). Nothing is wrong with the code or the PC; not reverted."
             " Until a signed update is in, a start that skips the guard's check (a crash restart,"
             " `kazma update`, a reboot) would start the new version, which cannot load that file here."
             " The next deploy carries this one on.")
        return RELOAD_WAITS_EXIT
    if code != 0:
        return fail(live, dev, shipped, after, f"the reload did not happen: {essential(out)}", revert,
                    packages=packages, run=run)
    progress(live, run, "checks")
    server = server or Server(live)
    for check in (lambda: wait_for_build(server, after), lambda: check_health(server),
                  (lambda: "") if skip_turn else (lambda: test_turn(server))):
        problem = check()
        if problem:
            return fail(live, dev, shipped, after, problem, revert, packages=packages, run=run)
    errors = log_errors(live, new_boot(live, boot_from))
    if errors:
        say("   errors in the log since the boot:")
        for line in errors[:10]:
            say(f"     {line}")
        return fail(live, dev, shipped, after, f"{len(errors)} ERROR/CRITICAL line(s) in the log since the boot",
                    revert, packages=packages, run=run)
    progress(live, run, "checks", finished=True)
    say(f"Deployed {after[:12]}: healthy, the test turn answered, the log is clean.")
    return 0


def revert_on_origin(repo: Path, first: str, last: str) -> None:
    """Revert ``first..last`` on top of ``origin/main`` and push that, built
    in a worktree of its own: never on a checkout's HEAD.

    On 2026-11-12 this script ran from the live install's copy, so ``dev`` was
    the live checkout: the revert was made on its HEAD and ``HEAD:main``
    pushed the live install's own commits (its local kazma.yaml since
    2026-10-03) to the public repository, and main shipped that kazma.yaml.
    A revert built on origin/main pushes the revert and nothing else, from
    whichever checkout this runs in."""
    import tempfile

    git(repo, "fetch", "origin")
    where = Path(tempfile.mkdtemp(prefix="kazma-revert-"))
    git(repo, "worktree", "add", "--detach", str(where), "origin/main")
    try:
        git(where, "revert", "--no-edit", f"{first}..{last}")
        git(where, "push", "origin", "HEAD:main")
    finally:
        try:
            git(repo, "worktree", "remove", "--force", str(where))
        except RuntimeError:
            say(f"   the revert's worktree {where} was left behind; remove it with git worktree prune")


def put_packages_back(live: Path) -> str:
    """After a revert of a ``pyproject.toml`` change: the reverted code's
    packages, through the update (it holds and resumes Kazma itself), else
    every package rewritten (:func:`repair_packages`). "" or the problem."""
    say("-> putting back the reverted code's packages: kazma update --reinstall -y")
    code, out = run_live(live, "-m", "kazma_cli", "update", "--reinstall", "-y", timeout=3600)
    problem = (essential(out) if code != 0 else "") or environment_problem(live)
    if not problem:
        return ""
    say(f"   the update could not ({problem}); rewriting every package")
    return repair_packages(live)


def fail(live: Path, dev: Path, shipped: tuple[str, str], after: str, problem: str, revert: bool,
         *, packages: bool = False, run: dict | None = None) -> int:
    """A step after the pull failed: the step is marked failed in the
    deploy's progress, then the deploy is undone (unless ``--no-revert``)
    and the owner paged. Only a revert that was pulled, recorded and running
    finishes the deploy; anything less leaves it for the next one."""
    say(f"FAILED: {problem}")
    if run is not None:
        progress(live, run, str(run.get("step") or "pull"), failed=True)
    if not revert:
        page(live, "A deploy failed its checks",
             f"{after[:12]}: {problem}. Not reverted (--no-revert); the next deploy carries it on.")
        return 1
    first, last = shipped
    say(f"-> reverting {first[:12]}..{last[:12]} on main")
    if run is not None:
        progress(live, run, "revert")
    unrecorded = ""
    try:
        revert_on_origin(dev, first, last)
        git(live, "pull", "--no-rebase", "--no-edit")
        unrecorded = record_deploy(live)
        if packages:
            # A reload cannot bring back packages a failed update removed,
            # and it lifts the update's hold on Kazma (2026-11-13).
            trouble = put_packages_back(live)
            unrecorded = record_deploy(live)
            if trouble:
                say(f"   {trouble}")
            reverted = not trouble
        else:
            code, out = run_live(live, "scripts/service/kazma_guard.py", "--reload", "--when-idle", timeout=1200)
            reverted = code == 0
    except RuntimeError as exc:
        say(f"   the revert did not complete: {exc}")
        reverted = False
    if run is not None:
        done = reverted and not unrecorded
        progress(live, run, "revert", failed=not done, finished=done)
    note = f" The revert could not be recorded: {unrecorded}." if unrecorded else ""
    page(live, "A deploy failed and was undone" if reverted else "A deploy failed; undoing it did not finish",
         f"{after[:12]}: {problem}.{note}")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--live", required=True, type=Path, help="the live install's folder")
    ap.add_argument("--no-revert", action="store_true", help="page on failure, but do not revert")
    ap.add_argument("--skip-turn", action="store_true", help="skip the test turn (no model calls)")
    ap.add_argument("--resume-pulled", metavar="SHA", default="",
                    help="once, for an install a deploy pulled SHA into and never recorded: go on only when "
                         "HEAD is SHA, SHA is on origin/main, and nothing but the pull moved the install")
    options = ap.parse_args()
    say(f"(the whole output of each step: {_start_log(DEV)})")
    return deploy(options.live.resolve(), revert=not options.no_revert, skip_turn=options.skip_turn,
                  resume_pulled=options.resume_pulled)


if __name__ == "__main__":
    sys.exit(main())
