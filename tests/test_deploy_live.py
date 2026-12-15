"""Every deploy is checked, and undone if it fails (resilience plan C2).

``scripts/deploy_live.py`` pulls into the live install, reloads it, checks it
(the new commit answering, ready and deep health, one test turn kept out of
memory, a clean log since the boot) and, when a check fails, reverts the
deployed commits on ``main``, pulls the revert into the live install, reloads
and pages the owner naming the failed check.

Real git repositories in a temporary folder (an origin, a dev clone, a live
clone) and a stub server; the reload and the page are recorded, never run. A
good deploy passes; a planted bad one is undone; ``--no-revert`` (the
negative control) leaves it deployed.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("_deploy_live", ROOT / "scripts" / "deploy_live.py")
deploy_live = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = deploy_live
spec.loader.exec_module(deploy_live)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repos(tmp_path, monkeypatch):
    # The machine's git settings do not decide the deploy: with none (a fresh
    # machine, CI on 2026-11-09), a pull into a checkout with its own commit
    # stopped at "Need to specify how to reconcile divergent branches". The
    # developer's own `pull.rebase` had hidden it.
    empty = tmp_path / "gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], capture_output=True, check=True)
    dev = tmp_path / "dev"
    subprocess.run(["git", "clone", str(origin), str(dev)], capture_output=True, check=True)
    for repo in (dev,):
        _git(repo, "config", "user.email", "t@example.com")
        _git(repo, "config", "user.name", "t")
    (dev / "app.txt").write_text("v1\n", encoding="utf-8")
    _git(dev, "add", "app.txt")
    _git(dev, "commit", "-m", "v1")
    _git(dev, "push", "origin", "HEAD:main")
    live = tmp_path / "live"
    subprocess.run(["git", "clone", str(origin), str(live)], capture_output=True, check=True)
    _git(live, "config", "user.email", "t@example.com")
    _git(live, "config", "user.name", "t")
    return dev, live


def _push(dev: Path, text: str) -> str:
    (dev / "app.txt").write_text(text, encoding="utf-8")
    _git(dev, "commit", "-am", text.strip())
    _git(dev, "push", "origin", "HEAD:main")
    return _git(dev, "rev-parse", "HEAD")


class _Stub(BaseHTTPRequestHandler):
    commit = ""
    answer = "OK"
    calls: list[str] = []

    def _send(self, status, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.calls.append(f"GET {self.path}")
        if self.path == "/health/live":
            return self._send(200, {"build": {"commit": self.commit[:12]}})
        return self._send(200, {"status": "ready"})

    def do_PUT(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.calls.append(f"PUT {self.path}")
        self._send(200, {"ok": True})

    def do_DELETE(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.calls.append(f"DELETE {self.path}")
        self._send(200, {"ok": True})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.calls.append(f"POST {self.path}")
        frame = f"event: done\ndata: {json.dumps({'content': self.answer})}\n\n".encode()
        self._send(200, frame, "text/event-stream")

    def log_message(self, *args):
        return


@pytest.fixture
def stub():
    handler = type("H", (_Stub,), {"calls": [], "answer": "OK", "commit": ""})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def recorded(monkeypatch):
    calls = {"live": [], "pages": []}

    def run_live(live, *args, timeout=1800):
        calls["live"].append(args)
        return 0, ""

    monkeypatch.setattr(deploy_live, "run_live", run_live)
    monkeypatch.setattr(deploy_live, "page", lambda live, title, detail: calls["pages"].append((title, detail)))
    return calls


def _server(live: Path, url: str, handler, commit_after: str):
    handler.commit = commit_after
    return deploy_live.Server(live, base=url)


def test_a_good_deploy_passes(repos, stub, recorded):
    dev, live = repos
    handler, url = stub
    after = _push(dev, "v2\n")
    assert deploy_live.deploy(live, dev=dev, server=_server(live, url, handler, after)) == 0
    assert _git(live, "rev-parse", "HEAD") == after
    assert any(a[:2] == ("scripts/service/kazma_guard.py", "--reload") for a in recorded["live"])
    assert recorded["pages"] == []
    # The test chat was kept out of memory first, and deleted after.
    puts = [c for c in handler.calls if c.startswith("PUT /api/memory/v2/chats/deploy-check-")]
    deletes = [c for c in handler.calls if c.startswith("DELETE /api/chat/sessions/deploy-check-")]
    assert puts and deletes and handler.calls.index(puts[0]) < handler.calls.index(deletes[0])


class _TwoSpacesStub(_Stub):
    """The live server once Spaces is on and the owner is in two spaces: a
    space route that names none is refused (``space_required``, 400)."""

    def _refused(self) -> bool:
        if self.headers.get("X-Kazma-Space") == "default":
            return False
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.calls.append(f"{self.command} {self.path} (no space)")
        self._send(400, {"ok": False, "code": "space_required"})
        return True

    def do_PUT(self):
        if not self._refused():
            super().do_PUT()

    def do_POST(self):
        if not self._refused():
            super().do_POST()


@pytest.fixture
def two_spaces():
    handler = type("TwoSpaces", (_TwoSpacesStub,), {"calls": [], "answer": "OK", "commit": ""})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_the_check_names_the_owners_own_space(two_spaces, tmp_path):
    """Live 6 Dec: the owner had made a shared space, so the test chat that
    named no space was refused (HTTP 400, space_required) and a good deploy
    was paged as failed. Every check names the owner's own space."""
    handler, url = two_spaces
    assert deploy_live.test_turn(deploy_live.Server(tmp_path, base=url)) == ""
    assert not any("(no space)" in c for c in handler.calls)


def test_control_a_check_that_names_no_space_is_refused(two_spaces, tmp_path, monkeypatch):
    handler, url = two_spaces
    monkeypatch.setattr(deploy_live, "OWNER_SPACE", "")
    problem = deploy_live.test_turn(deploy_live.Server(tmp_path, base=url))
    assert problem == "the test chat could not be kept out of memory (HTTP 400)"


def test_a_bad_deploy_is_undone_and_the_page_names_the_check(repos, stub, recorded):
    dev, live = repos
    handler, url = stub
    before = _git(live, "rev-parse", "HEAD")
    after = _push(dev, "v2 broken\n")
    handler.answer = "Something went wrong."
    assert deploy_live.deploy(live, dev=dev, server=_server(live, url, handler, after)) == 1
    # Reverted on main and pulled: the live tree is the one before the deploy.
    assert (live / "app.txt").read_text(encoding="utf-8") == "v1\n"
    assert _git(live, "rev-parse", "HEAD") != before          # a revert commit, never a reset
    # The revert is on origin/main (built in a worktree of its own), never on
    # the checkout the script ran from.
    assert "Revert" in _git(dev.parent / "origin.git", "log", "-1", "--format=%s", "main")
    (title, detail), = recorded["pages"]
    assert title == "A deploy failed and was undone" and "the test turn answered" in detail


def test_without_revert_the_bad_deploy_stays(repos, stub, recorded):
    # The negative control.
    dev, live = repos
    handler, url = stub
    after = _push(dev, "v2 broken\n")
    handler.answer = "nope"
    assert deploy_live.deploy(live, dev=dev, revert=False, server=_server(live, url, handler, after)) == 1
    assert (live / "app.txt").read_text(encoding="utf-8") == "v2 broken\n"
    assert recorded["pages"][0][0] == "A deploy failed its checks"


def test_a_modified_live_checkout_is_left_alone(repos, recorded):
    dev, live = repos
    (live / "app.txt").write_text("edited by hand\n", encoding="utf-8")
    _push(dev, "v2\n")
    assert deploy_live.deploy(live, dev=dev) == 2
    assert recorded["live"] == []


def test_an_install_changed_since_its_last_deploy_is_not_deployed(repos, recorded, monkeypatch):
    """Before it pulls, the deploy asks the live install's own check whether
    it is as its last deploy recorded: changed, nothing is pulled and the
    owner is paged with what changed. An install whose code cannot check yet
    (exit 1: deployed before the check) goes on, said (the control)."""
    dev, live = repos
    _push(dev, "v2\n")
    before = _git(live, "rev-parse", "HEAD")
    asked = []

    def run_live(live_dir, *args, timeout=1800):
        asked.append(args)
        if "--check" in args:
            return 10, "kazma-core/kazma_core/x.py\n.git/hooks/post-merge\n"
        return 0, ""

    def went_on(*_args, **_kwargs):
        raise AssertionError("the deploy pulled and reloaded")

    monkeypatch.setattr(deploy_live, "run_live", run_live)
    monkeypatch.setattr(deploy_live, "wait_for_build", went_on)
    assert deploy_live.deploy(live, dev=dev, server=deploy_live.Server(live, base="http://127.0.0.1:9")) == 2
    assert _git(live, "rev-parse", "HEAD") == before
    assert asked == [("-m", "kazma_core.safety.install_drift", "--check")]
    title, detail = recorded["pages"][-1]
    assert "changed since the last" in title and ".git/hooks/post-merge" in detail

    monkeypatch.setattr(deploy_live, "run_live", lambda live_dir, *a, timeout=1800: (1, "usage"))
    assert deploy_live.install_as_recorded(live) is True


def test_the_deploys_git_runs_no_hook_of_the_live_checkout(repos, tmp_path):
    """A hook in the live checkout ran as the owner at the deploy's pull: the
    deploy's git runs none (``core.hooksPath`` to nothing). Control: git run
    without it runs the hook."""
    _dev, live = repos
    marker = tmp_path / "hook-ran"
    hook = live / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    deploy_live.git(live, "checkout", "-q", "-b", "through-the-deploy")
    assert not marker.exists()
    _git(live, "checkout", "-q", "-b", "plain")
    assert marker.exists()


def test_the_deploys_git_takes_the_one_no_hook_setting():
    """The deploy's hooks settings are ``git_read.no_hook_settings()``, not
    a copy of its own: a copy said ``core.hooksPath=nul`` on Windows, a
    folder of the live work tree to git, and left hooks a configuration
    names running."""
    from kazma_core.safety.git_read import no_hook_settings

    words = deploy_live.GIT_PROGRAMS_OFF
    pairs = {tuple(words[i + 1].split("=", 1)) for i in range(0, len(words), 2) if words[i] == "-c"}
    assert set(no_hook_settings()) <= pairs
    assert ("core.fsmonitor", "false") in pairs


@pytest.mark.skipif(sys.platform != "win32", reason="os.devnull names a work-tree folder only on Windows")
def test_a_hook_in_the_live_checkouts_nul_folder_is_never_found(repos, tmp_path):
    """A hook planted in the live checkout's ``nul`` folder (through a
    ``\\\\?\\`` path) was found by the deploy's git while its hooks path was
    ``os.devnull``. Control: that old setting finds it."""
    import os

    from tests.test_git_hooks_null_device import _plant

    _dev, live = repos
    mark = tmp_path / "hook-ran"
    written, made = _plant("nul", live, mark)
    assert written, "the hook could not be planted"

    def commit(*settings: str) -> str:
        return subprocess.run(["git", "-C", str(live), *settings, "commit", "-q", "--allow-empty", "-m", "x"],
                              capture_output=True, text=True, check=True).stderr

    try:
        assert "post-commit" in commit("-c", f"core.hooksPath={os.devnull}") or mark.exists()
        said = commit(*deploy_live.GIT_PROGRAMS_OFF)
        assert "post-commit" not in said, said
    finally:
        # Only a \\?\ path removes a "nul" folder; left, it fails the temp
        # folder's cleanup.
        for hook in written:
            with contextlib.suppress(OSError):
                os.remove(hook)
        for folder in reversed(made):
            with contextlib.suppress(OSError):
                os.rmdir(folder)


@pytest.mark.parametrize("stray", ["uvicorn.py", "kazma_core/__init__.py", "x.pth",
                                   "neo4j/GraphDatabase.py"])
def test_a_module_git_does_not_track_at_the_live_top_stops_the_deploy(repos, recorded, stray):
    """A module a tool wrote at the install's top is imported by the
    server, which starts there, and a pull leaves an untracked file where it
    is: beside serve.py, in a package, or in a new folder an import names
    with no ``__init__.py`` (a namespace package, 2026-12). The deploy names
    it and does nothing; notes, and a module in a folder no import names,
    are fine."""
    dev, live = repos
    (live / stray).parent.mkdir(parents=True, exist_ok=True)
    (live / stray).write_text("x = 1\n", encoding="utf-8")
    (live / "notes.txt").write_text("the owner's\n", encoding="utf-8")
    (live / "research").mkdir()
    (live / "research" / "a.md").write_text("# notes\n", encoding="utf-8")
    (live / "my notes").mkdir()
    (live / "my notes" / "a.py").write_text("x = 1\n", encoding="utf-8")
    before = _git(live, "rev-parse", "HEAD")
    _push(dev, "v2\n")
    assert deploy_live.deploy(live, dev=dev) == 2
    assert recorded["live"] == [] and _git(live, "rev-parse", "HEAD") == before
    assert deploy_live.untracked_importables(live) == [stray.split("/")[0]]


def test_the_deploy_asks_the_install_checks_own_rule():
    """No copy of the rule in the deploy: it asks store_registry's
    (tests/test_install_edits_refused.py holds the gate)."""
    from kazma_core import store_registry

    assert not hasattr(deploy_live, "IMPORTABLE_SUFFIXES")
    assert Path(deploy_live._store_registry().__file__).resolve() == Path(store_registry.__file__).resolve()


def test_errors_in_the_log_since_the_boot_fail_the_deploy(tmp_path):
    log = tmp_path / ".kazma" / "kazma.log"
    log.parent.mkdir()
    lines = [
        {"timestamp": "2026-11-06T10:00:00+00:00", "level": "ERROR", "logger": "old", "message": "before"},
        {"timestamp": "2026-11-06T10:05:00+00:00", "level": "INFO", "logger": "x", "message": "fine"},
        {"timestamp": "2026-11-06T10:06:00+00:00", "level": "CRITICAL", "logger": "y", "message": "after"},
    ]
    log.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    from datetime import datetime

    since = datetime.fromisoformat("2026-11-06T10:01:00+00:00").timestamp()
    assert deploy_live.log_errors(tmp_path, since) == ["CRITICAL y: after"]


def test_run_from_the_live_checkout_the_revert_pushes_none_of_its_commits(repos, stub, recorded, monkeypatch):
    """2026-11-12: the script ran from the live install's copy, so its dev
    checkout was the live one; the revert was made on the live HEAD and
    pushed the live install's own commit (its kazma.yaml) to origin."""
    dev, live = repos
    handler, url = stub
    (live / "local.yaml").write_text("the live install's own\n", encoding="utf-8")
    _git(live, "add", "local.yaml")
    _git(live, "commit", "-m", "local settings")
    _push(dev, "v2 broken\n")
    handler.answer = "no"
    handler.commit = ""
    monkeypatch.setattr(deploy_live, "wait_for_build", lambda srv, commit, timeout=900.0: "")
    assert deploy_live.deploy(live, dev=live, server=deploy_live.Server(live, base=url)) == 1
    origin = repos[0].parent / "origin.git"
    pushed = _git(origin, "log", "--format=%s", "main")
    assert "local settings" not in pushed, "the live install's own commit stayed out of origin"
    assert pushed.splitlines()[0].startswith("Revert")
    assert (live / "app.txt").read_text(encoding="utf-8") == "v1\n"
    assert (live / "local.yaml").read_text(encoding="utf-8") == "the live install's own\n"
    assert _git(live, "worktree", "list").count("\n") == 0, "the revert's worktree is gone"


def test_control_reverting_on_the_checkouts_head_pushes_its_commits(repos):
    dev, live = repos
    (live / "local.yaml").write_text("mine\n", encoding="utf-8")
    _git(live, "add", "local.yaml")
    _git(live, "commit", "-m", "local settings")
    first = _git(live, "rev-parse", "HEAD")
    after = _push(dev, "v2\n")
    _git(live, "pull", "--no-rebase", "--no-edit")
    _git(live, "revert", "--no-edit", f"{first}..{after}")  # the old way: on the live HEAD
    _git(live, "push", "origin", "HEAD:main")
    assert "local settings" in _git(repos[0].parent / "origin.git", "log", "--format=%s", "main")


def _guard_events(live: Path, *events: tuple[str, str]) -> None:
    log = live / ".kazma" / "guard.log"
    log.parent.mkdir(exist_ok=True)
    log.write_text("\n".join(json.dumps({"ts": ts, "level": "info", "event": e}) for ts, e in events),
                   encoding="utf-8")


def test_the_old_servers_stop_is_not_the_new_builds_error(tmp_path):
    """2026-11-12: the guard's stop also stopped the old server's restic
    check, which logged an ERROR 4 s before the new server was spawned; read
    from the reload request, the deploy reverted a good commit."""
    from datetime import datetime

    log = tmp_path / ".kazma" / "kazma.log"
    log.parent.mkdir()
    log.write_text("\n".join(json.dumps(x) for x in [
        {"timestamp": "2026-11-12T17:02:40+00:00", "level": "ERROR", "logger": "old", "message": "stopped mid-check"},
        {"timestamp": "2026-11-12T17:03:30+00:00", "level": "ERROR", "logger": "new", "message": "a new error"},
    ]), encoding="utf-8")
    _guard_events(tmp_path, ("2026-11-12T16:00:00+00:00", "child.spawned"),
                  ("2026-11-12T17:02:44+00:00", "child.stopped_gracefully"),
                  ("2026-11-12T17:02:45+00:00", "child.spawned"))
    requested = datetime.fromisoformat("2026-11-12T17:02:30+00:00").timestamp()
    boot = deploy_live.new_boot(tmp_path, requested)
    assert boot == datetime.fromisoformat("2026-11-12T17:02:45+00:00").timestamp()
    assert deploy_live.log_errors(tmp_path, boot) == ["ERROR new: a new error"], "an error after the spawn still fails"
    # The negative control: read from the request, the old server's line counts.
    assert len(deploy_live.log_errors(tmp_path, requested)) == 2


def test_without_a_guard_log_the_window_starts_at_the_request(tmp_path):
    assert deploy_live.new_boot(tmp_path, 123.0) == 123.0


def test_a_live_checkout_with_its_own_commit_is_undone_too(repos, stub, recorded, monkeypatch):
    # The live install keeps a local commit (its kazma.yaml): its pull is a
    # merge, and what was deployed is what origin/main gained.
    dev, live = repos
    handler, url = stub
    (live / "local.yaml").write_text("mine\n", encoding="utf-8")
    _git(live, "add", "local.yaml")
    _git(live, "commit", "-m", "local settings")
    _push(dev, "v2 broken\n")
    handler.answer = "no"
    handler.commit = ""
    server = deploy_live.Server(live, base=url)
    monkeypatch.setattr(deploy_live, "wait_for_build", lambda srv, commit, timeout=900.0: "")
    assert deploy_live.deploy(live, dev=dev, server=server) == 1
    assert (live / "app.txt").read_text(encoding="utf-8") == "v1\n"
    assert (live / "local.yaml").read_text(encoding="utf-8") == "mine\n"


def _reload_kept_running(recorded_calls, monkeypatch, live: Path, *, windows_check: bool) -> None:
    """``--reload`` exits 4 the first time: the guard kept the running server,
    its state naming why (Windows' file check, or the new code itself)."""
    state = live / ".kazma" / "guard.state.json"
    reloads = []

    def run_live(where, *args, timeout=1800):
        recorded_calls["live"].append(args)
        if args[:2] == ("scripts/service/kazma_guard.py", "--reload"):
            reloads.append(args)
            if len(reloads) == 1:
                state.parent.mkdir(parents=True, exist_ok=True)
                state.write_text(json.dumps({
                    "reload_action": "kept_running",
                    "reload_preflight": {"at": 1.0, "step": "psycopg", "detail": "refused",
                                         "windows_check": windows_check}}), encoding="utf-8")
                return 4, "An update waits"
            state.write_text(json.dumps({"reload_action": "restarting"}), encoding="utf-8")
        return 0, ""

    monkeypatch.setattr(deploy_live, "run_live", run_live)


def test_an_update_windows_held_back_is_kept_and_paged_not_reverted(repos, stub, recorded, monkeypatch):
    # Review M3 (2026-11-26): exit 4 because Windows' file check refused a
    # file is not the code's fault -- a revert would push an undo of good code
    # to main and its own reload would wait the same way.
    dev, live = repos
    handler, url = stub
    after = _push(dev, "v2\n")
    _reload_kept_running(recorded, monkeypatch, live, windows_check=True)
    assert deploy_live.deploy(live, dev=dev, server=_server(live, url, handler, after)) == deploy_live.RELOAD_WAITS_EXIT
    assert _git(live, "rev-parse", "HEAD") == after
    assert "Revert" not in _git(dev.parent / "origin.git", "log", "-1", "--format=%s", "main")
    (title, detail), = recorded["pages"]
    assert title == "A deploy waits for Windows' file check" and "not reverted" in detail
    assert "psycopg" in detail
    assert "a reboot" in detail, "what a start without the check would do is said (review L-5)"


def test_control_an_update_whose_own_code_failed_is_reverted(repos, stub, recorded, monkeypatch):
    dev, live = repos
    handler, url = stub
    after = _push(dev, "v2 broken\n")
    _reload_kept_running(recorded, monkeypatch, live, windows_check=False)
    assert deploy_live.deploy(live, dev=dev, server=_server(live, url, handler, after)) == 1
    assert (live / "app.txt").read_text(encoding="utf-8") == "v1\n"
    assert "Revert" in _git(dev.parent / "origin.git", "log", "-1", "--format=%s", "main")
    assert recorded["pages"][0][0] == "A deploy failed and was undone"


def test_the_waits_exit_is_the_guards():
    text = (ROOT / "scripts" / "service" / "kazma_guard.py").read_text(encoding="utf-8")
    assert f"RELOAD_WAITS_EXIT = {deploy_live.RELOAD_WAITS_EXIT}\n" in text


# ── a test turn that asks for an approval (2026-11-27) ───────────────────


class _AskingStub(BaseHTTPRequestHandler):
    """The chat stream raises approval cards and goes on only once each is
    answered through ``/api/approve`` (as the live stream does); with no
    answer within a few seconds it ends without a reply, as a stream cut at
    the card would."""

    cards = 1
    answer = "OK"
    calls: list[str] = []
    bodies: list[dict] = []
    answered: threading.Event

    def _body(self) -> dict:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        return json.loads(raw or b"{}")

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_PUT(self):
        self._body()
        self.calls.append(f"PUT {self.path}")
        self._send(200, {"ok": True})

    def do_DELETE(self):
        self._body()
        self.calls.append(f"DELETE {self.path}")
        self._send(200, {"status": "ok"})

    def do_POST(self):
        body = self._body()
        self.calls.append(f"POST {self.path}")
        if self.path.startswith("/api/approve/"):
            self.bodies.append(body)
            self.answered.set()
            return self._send(200, {"ok": True, "approved": False, "running": True})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for n in range(self.cards):
            card = {"thread_id": "t-check", "interrupt_id": f"intr-{n}", "tool": "python_exec"}
            self.wfile.write(f"event: approval_required\ndata: {json.dumps(card)}\n\n".encode())
            self.wfile.flush()
            if not self.answered.wait(5):
                return  # nobody answered: the stream ends at the card
            self.answered.clear()
        self.wfile.write(f"event: done\ndata: {json.dumps({'content': self.answer})}\n\n".encode())
        self.wfile.flush()

    def log_message(self, *args):
        return


@pytest.fixture
def asking():
    from http.server import ThreadingHTTPServer

    handler = type("Asking", (_AskingStub,), {"calls": [], "bodies": [], "cards": 1,
                                             "answered": threading.Event()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_a_test_turn_that_asks_for_an_approval_is_denied_then_its_chat_deleted(asking, tmp_path):
    """Never a chat deleted under a waiting card: the card is denied through
    the approval route a person's Deny uses, the answer is read on, and only
    then is the chat deleted."""
    handler, url = asking
    problem = deploy_live.test_turn(deploy_live.Server(tmp_path, base=url))
    assert problem == ""
    posts = [c for c in handler.calls if c.startswith(("POST", "DELETE"))]
    assert posts[0] == "POST /api/chat/stream"
    assert posts[1] == "POST /api/approve/t-check"
    assert posts[2].startswith("DELETE /api/chat/sessions/deploy-check-")
    assert handler.bodies == [{"action": "deny", "interrupt_id": "intr-0",
                               "reason": "deploy check: a test turn runs no tool"}]


def test_a_test_turn_that_keeps_asking_fails_and_is_still_ended(asking, tmp_path):
    handler, url = asking
    handler.cards = deploy_live.MAX_DENIALS + 1
    problem = deploy_live.test_turn(deploy_live.Server(tmp_path, base=url))
    assert problem == "the test turn kept asking for approvals"
    assert len(handler.bodies) == deploy_live.MAX_DENIALS
    assert handler.calls[-1].startswith("DELETE /api/chat/sessions/deploy-check-")


def test_control_without_a_deny_the_turn_is_left_at_its_card(asking, tmp_path, monkeypatch):
    """The check before: it read only ``done``, so the card was never
    answered and the chat was deleted under it."""
    handler, url = asking
    monkeypatch.setattr(deploy_live, "deny_approval", lambda server, payload: "")
    problem = deploy_live.test_turn(deploy_live.Server(tmp_path, base=url))
    assert problem == "the test turn never finished"
    assert handler.bodies == [] and handler.calls[-1].startswith("DELETE /api/chat/sessions/")


# ── the record follows the pull (live 2026-12-12) ───────────────────────
#
# A deploy pulled, its document worker image build failed, and it had not
# recorded the pull yet: the drift check called the deploy's own pull a
# change outside a deploy, and every later deploy refused the tree. The
# live install's own drift code runs here for real (``install_drift --check``
# and ``--record``, in this process, against the live clone); every other
# step is recorded, and one can be made to fail once.

#: The live step each deploy step runs, by its arguments' start.
_STEP_CALLS = {
    "packages": ("-m", "kazma_cli", "update"),
    "image": ("scripts/document_worker_image.py", "build"),
    "reload": ("scripts/service/kazma_guard.py", "--reload"),
}


@pytest.fixture
def installs(repos):
    """The clones with Kazma's layout: a core module (the image build
    follows it) and pyproject.toml (the package update follows it), both
    among the install's code the drift check reads."""
    dev, live = repos
    core = dev / "kazma-core" / "kazma_core"
    core.mkdir(parents=True)
    (core / "app.py").write_text("VERSION = 1\n", encoding="utf-8")
    (dev / "pyproject.toml").write_text("[project]\nname = 'kazma'\nversion = '1'\n", encoding="utf-8")
    _git(dev, "add", "-A")
    _git(dev, "commit", "-m", "layout")
    _git(dev, "push", "origin", "HEAD:main")
    _git(live, "pull", "--no-rebase", "--no-edit")
    return dev, live


def _ship(dev: Path, version: int, *, packages: bool = True) -> str:
    """A commit that changes Kazma's core (and its packages), pushed."""
    (dev / "kazma-core" / "kazma_core" / "app.py").write_text(f"VERSION = {version}\n", encoding="utf-8")
    if packages:
        (dev / "pyproject.toml").write_text(f"[project]\nname = 'kazma'\nversion = '{version}'\n",
                                            encoding="utf-8")
    _git(dev, "commit", "-am", f"v{version}")
    _git(dev, "push", "origin", "HEAD:main")
    return _git(dev, "rev-parse", "HEAD")


def _drift(*args: str) -> tuple[int, str]:
    from kazma_core.safety import install_drift

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = install_drift._main(list(args))
    return code, out.getvalue()


@pytest.fixture
def live_code(installs, tmp_path, monkeypatch):
    from kazma_core import paths
    from kazma_core.safety import install_drift

    _dev, live = installs
    monkeypatch.setattr(paths, "installed_project_root", lambda: live)
    for name, value in (("_hashes", {}), ("_interpreter_seen", None), ("_venv_seen", {}), ("_full_at", 0.0)):
        monkeypatch.setattr(install_drift, name, value)
    interpreter = tmp_path / "interpreter"
    interpreter.mkdir()
    monkeypatch.setattr(install_drift, "_interpreter_root", lambda: interpreter)
    state: dict = {"live": [], "pages": [], "fails": set()}

    def run_live(where, *args, timeout=1800):
        state["live"].append(args)
        if args[:2] == ("-m", "kazma_core.safety.install_drift"):
            return _drift(*args[2:])
        for step, start in _STEP_CALLS.items():
            if args[:len(start)] == start and step in state["fails"]:
                state["fails"].discard(step)
                return 1, f"error: the {step} step failed here"
        return 0, ""

    monkeypatch.setattr(deploy_live, "run_live", run_live)
    monkeypatch.setattr(deploy_live, "page", lambda where, title, detail: state["pages"].append((title, detail)))
    assert _drift("--record")[0] == 0  # the last deploy's record, written as a deploy writes it
    return state


def _fail_once(step: str, state: dict, handler, monkeypatch) -> None:
    """Make the deploy's *step* fail, once."""
    if step in _STEP_CALLS:
        state["fails"].add(step)
    elif step == "pull":
        real = deploy_live.git

        def git_once(repo, *args, check=True):
            if args[:1] == ("pull",) and "pull" not in state["fails"]:
                state["fails"].add("pull")
                raise RuntimeError("git pull: chdir failed 5")
            return real(repo, *args, check=check)

        monkeypatch.setattr(deploy_live, "git", git_once)
    else:  # the checks fail; for "revert", undoing it fails too
        handler.answer = "Something went wrong."
        if step == "revert":
            real_revert = deploy_live.revert_on_origin

            def revert_once(repo, first, last):
                if "revert" not in state["fails"]:
                    state["fails"].add("revert")
                    raise RuntimeError("git push: rejected")
                return real_revert(repo, first, last)

            monkeypatch.setattr(deploy_live, "revert_on_origin", revert_once)


def _progress_steps_in_source() -> set[str]:
    """Every step name the deploy writes into its progress, from its source."""
    tree = ast.parse((ROOT / "scripts" / "deploy_live.py").read_text(encoding="utf-8"))
    return {node.args[2].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "progress" and len(node.args) > 2
            and isinstance(node.args[2], ast.Constant)}


def test_the_record_is_written_while_the_server_reads_it(installs, live_code, monkeypatch):
    """The server's drift check reads the record while the deploy and its
    record writer replace it: on Windows the rename meets the reader's
    handle and fails at once (PermissionError). Both writers wait it out
    (``atomic_files.replace_shared``; the gate is
    ``tests/test_guard_files_read_through_replace.py``)."""
    import os

    _dev, live = installs
    real = os.replace
    held = [0]

    def replace(src, dst, *args, **kwargs):
        if held[0] % 3 < 2:  # two refusals before each rename goes through
            held[0] += 1
            raise PermissionError(13, "The process cannot access the file", str(dst))
        held[0] += 1
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    run = {"from": _git(live, "rev-parse", "HEAD"), "base": "", "to": ""}
    assert deploy_live.progress(live, run, "pull") is True
    assert _drift("--record")[0] == 0
    assert held[0] == 6 and deploy_live.unfinished_deploy(live)["step"] == "pull"


def test_the_deploys_steps_are_its_progress_and_the_drift_checks_words():
    """The gate below runs every step in ``STEPS``: they are the steps the
    deploy writes (read from its source), each one the drift check can say,
    in the record the drift check reads."""
    from kazma_core.safety import install_drift
    from kazma_core.store_registry import INSTALL_DEPLOY_RECORD

    assert _progress_steps_in_source() == set(deploy_live.STEPS)
    assert set(deploy_live.STEPS) <= set(install_drift.DEPLOY_STEP_WORDS)
    assert deploy_live.PROGRESS_KEY == install_drift.PROGRESS_KEY
    assert deploy_live.DEPLOY_RECORD == INSTALL_DEPLOY_RECORD


@pytest.mark.parametrize("step", deploy_live.STEPS)
def test_a_deploy_that_stops_at_any_step_leaves_the_install_as_recorded(installs, live_code, stub, step,
                                                                        monkeypatch):
    """Whichever step after the pull fails, the install is as recorded (the
    live install's own check finds nothing) and the record says the deploy
    did not finish, at that step; the next run carries it on and finishes
    it, the package update, the image build and the reload included."""
    from kazma_core.safety import install_drift

    dev, live = installs
    handler, url = stub
    after = _ship(dev, 2)
    server = _server(live, url, handler, after)
    revert = step == "revert"
    _fail_once(step, live_code, handler, monkeypatch)
    assert deploy_live.deploy(live, dev=dev, revert=revert, server=server) == 1
    assert _drift("--check") == (0, ""), "the deploy left the install unrecorded"
    stopped = deploy_live.unfinished_deploy(live)
    assert stopped is not None and stopped["step"] == step and stopped["failed"] is True, stopped
    assert install_drift.DEPLOY_STEP_WORDS[step] in install_drift._unfinished_words(stopped, [])
    handler.answer = "OK"
    live_code["live"].clear()
    assert deploy_live.deploy(live, dev=dev, revert=revert, server=server) == 0
    assert deploy_live.unfinished_deploy(live) is None
    assert _git(live, "rev-parse", "HEAD") == after
    assert _drift("--check") == (0, "")
    for start in _STEP_CALLS.values():
        assert any(args[:len(start)] == start for args in live_code["live"]), (start, live_code["live"])


def test_control_recorded_only_after_the_build_a_failed_build_leaves_the_pull_unrecorded(
        installs, live_code, stub, monkeypatch):
    """The order before: the record came after the image build. Skipping the
    record after the pull, the failed build leaves HEAD moved past the
    record, and the next deploy refuses the tree (the gate above fails)."""
    dev, live = installs
    handler, url = stub
    after = _ship(dev, 2, packages=False)
    real = deploy_live.record_deploy
    skipped = []
    monkeypatch.setattr(deploy_live, "record_deploy",
                        lambda where: skipped.append(where) or "" if not skipped else real(where))
    live_code["fails"].add("image")
    assert deploy_live.deploy(live, dev=dev, revert=False, server=_server(live, url, handler, after)) == 1
    code, out = _drift("--check")
    assert code == 10 and "<HEAD is not the deployed commit" in out
    assert deploy_live.deploy(live, dev=dev, revert=False, server=_server(live, url, handler, after)) == 2


def _pulled_and_never_recorded(dev: Path, live: Path) -> str:
    """Live 2026-12-12, deployed before the record followed the pull: a
    deploy pulled, then its image build failed; the pull is in, unrecorded."""
    after = _ship(dev, 2, packages=False)
    _git(live, "pull", "--no-rebase", "--no-edit")
    return after


def _record_bytes(live: Path) -> bytes:
    return (live / ".kazma" / "install_deploy.json").read_bytes()


def test_resume_pulled_finishes_a_deploy_that_pulled_and_never_recorded(installs, live_code, stub):
    dev, live = installs
    handler, url = stub
    recorded = _git(live, "rev-parse", "HEAD")
    after = _pulled_and_never_recorded(dev, live)
    server = _server(live, url, handler, after)
    # Without the way out the tree is refused, and the page names the way out.
    assert deploy_live.deploy(live, dev=dev, server=server) == 2
    title, detail = live_code["pages"][-1]
    assert "changed since the last" in title and f"--resume-pulled {after[:12]}" in detail
    live_code["live"].clear()
    assert deploy_live.deploy(live, dev=dev, server=server, resume_pulled=after[:9]) == 0
    record = json.loads(_record_bytes(live))
    assert record["commit"] == after and record["deploy"]["finished"] is True
    resumed = record["deploy"]["resumed"]
    assert resumed["from"] == recorded and resumed["to"] == after
    # Carried on from the recorded commit: the build the stopped deploy never
    # finished ran, then the reload.
    assert ("scripts/document_worker_image.py", "build") in live_code["live"]
    assert _drift("--check") == (0, "")


def test_resume_pulled_refuses_a_hand_edit_even_to_a_file_the_pull_changed(installs, live_code):
    """The negative control: a change git status does not show (a
    skip-worktree flag), to the very file the pull changed, is still found by
    the install's own check, and the record is put back byte for byte."""
    dev, live = installs
    after = _pulled_and_never_recorded(dev, live)
    target = "kazma-core/kazma_core/app.py"
    _git(live, "update-index", "--skip-worktree", target)
    (live / target).write_text("VERSION = 'edited by hand'\n", encoding="utf-8")
    assert _git(live, "status", "--porcelain", "--untracked-files=no") == ""
    original = _record_bytes(live)
    assert deploy_live.deploy(live, dev=dev, resume_pulled=after) == 2
    assert _record_bytes(live) == original
    title, detail = live_code["pages"][-1]
    assert "--resume-pulled found the install changed" in title and target in detail
    assert not any(args[:1] == ("scripts/service/kazma_guard.py",) for args in live_code["live"])


@pytest.mark.parametrize("case", ["another_commit", "not_on_origin", "nothing_to_resume", "a_name"])
def test_resume_pulled_refuses_every_other_state(installs, live_code, case):
    dev, live = installs
    recorded = _git(live, "rev-parse", "HEAD")
    if case == "nothing_to_resume":
        sha = recorded
    else:
        after = _pulled_and_never_recorded(dev, live)
        sha = {"another_commit": recorded, "a_name": "main"}.get(case, after)
    if case == "not_on_origin":
        (live / "kazma-core" / "kazma_core" / "app.py").write_text("VERSION = 'local'\n", encoding="utf-8")
        _git(live, "commit", "-qam", "a commit of the live install's own")
        sha = _git(live, "rev-parse", "HEAD")
    original = _record_bytes(live)
    assert deploy_live.deploy(live, dev=dev, resume_pulled=sha) == 2
    assert _record_bytes(live) == original
    assert not any(args[:1] == ("scripts/service/kazma_guard.py",) for args in live_code["live"])
