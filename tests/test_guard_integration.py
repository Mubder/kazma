"""End-to-end supervision tests: the REAL guard against a fake server.

The unit tests in test_service_supervision.py check the guard's parts. These
run the actual ``kazma_guard.py`` process against a controllable stand-in
and assert on what it does to a live child -- the only kind of evidence
that would have caught the defects found on 2026-08-28, every one of which
survived unit tests and appeared the first time the thing was run:

  * a start budget that killed healthy boots
  * children orphaned by a hard stop, then a second server spawned
  * a guard reporting healthy while supervising a stranger
  * startup blocked before anything was logged

Each test below is one of those failures, reproduced in seconds instead of
against a production agent holding real credentials.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts" / "service" / "kazma_guard.py"
FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_kazma.py"

pytestmark = pytest.mark.timeout(180)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class GuardRun:
    """A real guard subprocess supervising a real fake-server subprocess."""

    def __init__(self, tmp: Path, port: int, *, creationflags: int = 0, **fake_env: str):
        self.tmp = tmp
        self.port = port
        self.creationflags = creationflags
        self.marker = tmp / "marker.jsonl"
        self.log = tmp / "guard.log"
        self.proc: subprocess.Popen | None = None
        env = dict(os.environ)
        env.update({
            "KAZMA_GUARD_CMD": f'"{sys.executable}" "{FAKE}"',
            "KAZMA_GUARD_CWD": str(tmp),
            "KAZMA_GUARD_HEALTH_URL": f"http://127.0.0.1:{port}/health/ready",
            "KAZMA_GUARD_LOG": str(self.log),
            "KAZMA_GUARD_STATE": str(tmp / "state.json"),
            "KAZMA_GUARD_PAUSE_FILE": str(tmp / "paused"),
            "KAZMA_GUARD_RELOAD_FILE": str(tmp / "guard.reload"),
            "KAZMA_GUARD_START_TIMEOUT": fake_env.pop("START_TIMEOUT", "25"),
            "KAZMA_GUARD_INTERVAL": fake_env.pop("INTERVAL", "2"),
            "KAZMA_GUARD_PROBE_TIMEOUT": "3",
            "KAZMA_GUARD_FAILURES": fake_env.pop("FAILURES", "2"),
            "FAKE_PORT": str(port),
            "FAKE_MARKER": str(self.marker),
            # never let a test try to message a real chat
            "KAZMA_GUARD_TELEGRAM_TOKEN": "",
            "KAZMA_GUARD_TELEGRAM_CHAT": "",
            "SWARM_BOT_TOKEN": "",
            "SWARM_CHAT_ID": "",
            # never let a test guard start this machine's Docker Desktop or
            # its containers (a test that wants it says so in fake_env)
            "KAZMA_GUARD_START_DEPENDENCIES": "off",
        })
        env.update(fake_env)
        self.env = env

    def __enter__(self) -> GuardRun:
        self.proc = subprocess.Popen(
            [sys.executable, str(GUARD)], env=self.env, cwd=str(self.tmp),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=self.creationflags,
        )
        return self

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                               capture_output=True, check=False)
            else:
                self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except Exception:
                self.proc.kill()

    # -- observation helpers ------------------------------------------

    @staticmethod
    def _json_lines(path: Path) -> list[dict]:
        """Every complete JSON line in *path*. A line still being written --
        the guard appends while the test reads -- is skipped, not allowed to
        void the whole read: one partial line used to return [] and hid the
        event being waited for ("guard never logged ...; saw []", a full-suite
        run on 2026-09-26)."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        out = []
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def events(self) -> list[dict]:
        return self._json_lines(self.log)

    def event_names(self) -> list[str]:
        return [e.get("event", "") for e in self.events()]

    def generations(self) -> list[dict]:
        return self._json_lines(self.marker)

    def wait_generations(self, event: str, n: int, timeout: float = 60.0) -> list[str]:
        """The fake server's generation events once *event* appears *n*
        times (or the timeout passes). The guard logs
        ``guard.operator_reload`` BEFORE it spawns the next child, so a
        count read right after that line races the respawn (CI 2026-09-30:
        ``['spawned', 'ready', 'graceful_exit']``)."""
        end = time.time() + timeout
        while True:
            gens = [x.get("event", "") for x in self.generations()]
            if gens.count(event) >= n or time.time() >= end:
                return gens
            time.sleep(0.2)

    def wait_for(self, event: str, timeout: float = 90.0) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            for e in self.events():
                if e.get("event") == event:
                    return e
            time.sleep(0.4)
        raise AssertionError(
            f"guard never logged {event!r}; saw {self.event_names()}"
        )

    def count(self, event: str) -> int:
        return sum(1 for e in self.events() if e.get("event") == event)


# ── the happy path ────────────────────────────────────────────────────


def test_guard_starts_and_reports_the_child_ready(tmp_path):
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        assert g.event_names()[0] == "guard.start", (
            "guard.start must be the FIRST line: if the guard is alive, that "
            "line exists, so a hang is diagnosable rather than silent"
        )
        assert g.count("child.spawned") == 1


# ── the failures that actually happened ───────────────────────────────


def test_a_crashed_child_is_restarted(tmp_path):
    """The core promise: the server dies, it comes back, nobody types."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_EXIT_AFTER_S="3") as g:
        g.wait_for("child.ready", timeout=60)
        g.wait_for("guard.restarting", timeout=60)
        g.wait_for("child.spawned", timeout=60)
        # a second generation of the fake server actually ran
        end = time.time() + 60
        while time.time() < end and len(
            [x for x in g.generations() if x["event"] == "spawned"]
        ) < 2:
            time.sleep(0.5)
        spawned = [x for x in g.generations() if x["event"] == "spawned"]
        assert len(spawned) >= 2, "the child was never actually restarted"
        assert spawned[0]["pid"] != spawned[1]["pid"]


def test_a_crashed_childs_last_words_are_kept(tmp_path):
    """The server's stderr is kept and quoted when it dies (2026-09-30).

    On 2026-09-25 the guard logged "process exited (code 1)" and nothing
    anywhere said why: serve.py printed the error to stdout, and under the
    scheduled task the guard's own output goes nowhere.
    """
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_EXIT_AFTER_S="3") as g:
        g.wait_for("child.ready", timeout=60)
        ev = g.wait_for("guard.restarting", timeout=60)
        assert "process exited" in str(ev.get("reason"))
        assert "fake_kazma crashed on purpose" in str(ev.get("stderr_tail", "")), ev
        kept = (tmp_path / "server.stderr.log").read_text(encoding="utf-8", errors="replace")
        assert "RuntimeError: fake_kazma crashed on purpose" in kept


def test_a_wedged_child_is_killed_and_replaced(tmp_path):
    """Alive, port open, answers nothing -- invisible to every OS supervisor.

    This is the failure the whole guard exists for.
    """
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_HANG_AFTER_S="4", FAILURES="2") as g:
        g.wait_for("child.ready", timeout=60)
        g.wait_for("health.failed", timeout=60)
        ev = g.wait_for("guard.restarting", timeout=90)
        assert "unhealthy" in str(ev.get("reason", ""))


def test_a_not_ready_child_is_ridden_out_not_restarted(tmp_path):
    """503 / not_ready: Kazma answers, its database does not.

    A restart cannot bring a database back. On 2026-09-28 a Docker Desktop
    update took Postgres away for two minutes and the old rule ("a critical
    dependency is gone: restart it") restarted Kazma over it. The outage is
    now paged once and ridden out.
    """
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_NOT_READY_AFTER_S="4", FAILURES="2",
                  INTERVAL="2", KAZMA_GUARD_DEPENDENCY_OUTAGE_S="600") as g:
        g.wait_for("child.ready", timeout=60)
        ev = g.wait_for("health.dependency_down", timeout=60)
        assert "database" in str(ev.get("detail", ""))
        time.sleep(8)  # several more probe cycles against a not-ready server
        assert g.count("guard.restarting") == 0
        assert g.count("child.spawned") == 1


def test_a_not_ready_that_only_a_restart_clears_is_restarted(tmp_path):
    """The volatile settings store: a boot while the database was away keeps
    the in-memory fallback for the life of the process. The app says so
    (``restart_required``), and the guard does not ride it out."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_NOT_READY_AFTER_S="4",
                  FAKE_NOT_READY_RESTART_REQUIRED="1", FAILURES="2", INTERVAL="2",
                  KAZMA_GUARD_DEPENDENCY_OUTAGE_S="600") as g:
        g.wait_for("child.ready", timeout=60)
        ev = g.wait_for("guard.restarting", timeout=60)
        assert "unhealthy" in str(ev.get("reason", ""))
        assert "not ready for" not in str(ev.get("reason", ""))
        assert g.count("health.dependency_down") == 0


def test_a_server_waiting_for_setup_is_up_and_never_restarted(tmp_path):
    """No provider key (the drill VM, 2026-11-06): Kazma is up, its pages
    serve, and readiness says the owner has something to set up. A restart
    cannot add a key. The guard restarted it every 15 minutes, saying only
    "not_ready", while its owner tried to set it up."""
    port = _free_port()
    done = tmp_path / "setup-done"
    with GuardRun(tmp_path, port, FAKE_NEEDS_SETUP="1", FAKE_SETUP_DONE_FILE=str(done),
                  START_TIMEOUT="10", FAILURES="2", INTERVAL="2",
                  KAZMA_GUARD_DEPENDENCY_OUTAGE_S="6") as g:
        ev = g.wait_for("child.up_needs_setup", timeout=60)
        assert "llm_provider: no API key" in str(ev.get("detail")), ev
        time.sleep(16)  # past the start budget (10 s) and the outage runway (6 s)
        assert g.count("guard.restarting") == 0 and g.count("child.never_ready") == 0
        assert g.count("child.spawned") == 1
        assert g.count("health.needs_setup") == 1, "said once, not every probe"
        done.write_text("", encoding="utf-8")  # the owner added a key
        g.wait_for("health.setup_done", timeout=30)


def test_a_setup_wait_without_its_flag_was_restarted(tmp_path):
    """Negative control: the same answer from a build before needs_setup."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_NEEDS_SETUP="old", START_TIMEOUT="8",
                  FAILURES="2", INTERVAL="2") as g:
        ev = g.wait_for("child.never_ready", timeout=60)
        assert "llm_provider: no API key" in str(ev.get("last")), "the check is named, at least"
        g.wait_for("guard.restarting", timeout=30)


def test_a_server_waiting_for_docker_is_up_and_never_restarted(tmp_path):
    """2026-11-12: a Windows update restarted the PC at 06:30 and nobody
    signed in, so Docker Desktop never started. Code execution is required on
    the live install, readiness answered "not ready: code_execution", and the
    guard restarted a Kazma that served chat 18 times in six hours, paging
    each time. Readiness now says it waits for Docker (``waits_for``); the
    guard keeps it up, says so once, and sees the wait end."""
    port = _free_port()
    over = tmp_path / "docker-back"
    with GuardRun(tmp_path, port, FAKE_WAITS_FOR="docker", FAKE_WAIT_OVER_FILE=str(over),
                  START_TIMEOUT="10", FAILURES="2", INTERVAL="2",
                  KAZMA_GUARD_DEPENDENCY_OUTAGE_S="6") as g:
        ev = g.wait_for("child.up_waiting_for", timeout=60)
        assert ev.get("waits_for") == "docker", ev
        assert "code_execution" in str(ev.get("detail")), ev
        time.sleep(16)  # past the start budget (10 s) and the outage runway (6 s)
        assert g.count("guard.restarting") == 0 and g.count("child.never_ready") == 0
        assert g.count("child.spawned") == 1
        assert g.count("health.waiting_for") == 1, "said once, not every probe"
        over.write_text("", encoding="utf-8")  # Docker answers again
        g.wait_for("health.wait_over", timeout=30)
        assert g.count("guard.restarting") == 0


def test_a_docker_wait_without_its_flag_was_restarted(tmp_path):
    """Negative control: the morning's answer, from a build before
    ``waits_for``: never ready, stopped and restarted -- and the page did not
    quote the boot's stderr as the stopped server's last words."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_WAITS_FOR="old", START_TIMEOUT="8",
                  FAILURES="2", INTERVAL="2") as g:
        ev = g.wait_for("child.never_ready", timeout=60)
        assert "code_execution" in str(ev.get("last")), ev
        g.wait_for("guard.restarting", timeout=30)


def test_a_long_dependency_outage_is_restarted_after_the_runway(tmp_path):
    """Past the runway the guard restarts anyway: the database may be back
    and Kazma's own connections what is stuck."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_NOT_READY_AFTER_S="4", FAILURES="2",
                  INTERVAL="2", KAZMA_GUARD_DEPENDENCY_OUTAGE_S="8") as g:
        g.wait_for("child.ready", timeout=60)
        ev = g.wait_for("guard.restarting", timeout=90)
        assert "not ready for" in str(ev.get("reason", ""))


def test_a_degraded_child_keeps_serving_and_is_not_restarted(tmp_path):
    """The dangerous false positive.

    /health/ready reports "degraded" with HTTP 200 when a NON-critical
    dependency fails -- one bad MCP server, say -- and explicitly means
    "still accepts traffic". A guard that restarts on any word other than
    "ready" would kill a healthy agent every 90 seconds forever.
    """
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_DEGRADED_AFTER_S="3",
                  FAILURES="2", INTERVAL="2") as g:
        g.wait_for("child.ready", timeout=60)
        time.sleep(12)  # several probe cycles against a degraded server
        assert g.count("guard.restarting") == 0, (
            "a degraded-but-serving app must never be restarted"
        )
        assert g.count("child.spawned") == 1


def test_a_child_that_never_binds_is_reaped_after_the_budget(tmp_path):
    """The 180s budget killed healthy boots; the budget must still exist."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_NEVER_READY="1",
                  START_TIMEOUT="8") as g:
        ev = g.wait_for("child.never_ready", timeout=60)
        assert float(ev.get("waited_s", 0)) >= 7
        g.wait_for("guard.restarting", timeout=30)


def test_a_slow_boot_is_waited_out_not_killed(tmp_path):
    """The defect that cost the most downtime: a healthy boot slower than
    the budget was killed on every attempt, forever."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_BOOT_DELAY_S="6",
                  START_TIMEOUT="40") as g:
        g.wait_for("child.ready", timeout=90)
        assert g.count("child.never_ready") == 0
        assert g.count("guard.restarting") == 0, "a slow boot is not a failure"


# ── maintenance switch ────────────────────────────────────────────────


def test_pause_stops_restarts_and_resume_brings_it_back(tmp_path):
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_EXIT_AFTER_S="300") as g:
        g.wait_for("child.ready", timeout=60)

        env = dict(g.env)
        subprocess.run([sys.executable, str(GUARD), "--pause", "--stop",
                        "--reason", "integration test", "--ttl", "600"],
                       env=env, capture_output=True, timeout=60, check=False)

        g.wait_for("maintenance.active", timeout=60)
        before = g.count("child.spawned")
        time.sleep(6)
        assert g.count("child.spawned") == before, (
            "a paused guard must not restart the server"
        )

        subprocess.run([sys.executable, str(GUARD), "--resume"],
                       env=env, capture_output=True, timeout=60, check=False)
        g.wait_for("maintenance.resumed", timeout=60)
        end = time.time() + 60
        while time.time() < end and g.count("child.spawned") <= before:
            time.sleep(0.5)
        assert g.count("child.spawned") > before, "resume must restart the server"


def test_pause_is_not_counted_as_a_crash(tmp_path):
    """Treating a deliberate pause as a crash would push the operator into a
    30-minute cooldown for diagnosing carefully."""
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        subprocess.run([sys.executable, str(GUARD), "--pause", "--stop",
                        "--reason", "t", "--ttl", "600"],
                       env=dict(g.env), capture_output=True, timeout=60, check=False)
        g.wait_for("guard.paused_by_operator", timeout=60)
        restarting = [e for e in g.events() if e.get("event") == "guard.restarting"]
        assert not restarting, "maintenance must not enter the restart/backoff path"


# ── kazma update: the guard holds Kazma stopped while packages change ──


def _point_updater_at(g: GuardRun, monkeypatch) -> object:
    """This process's updater and guard API, aimed at *g*'s guard and server."""
    from kazma_cli import update

    for name in ("KAZMA_GUARD_STATE", "KAZMA_GUARD_PAUSE_FILE", "KAZMA_GUARD_LOG",
                 "KAZMA_GUARD_RELOAD_FILE", "KAZMA_GUARD_HEALTH_URL"):
        monkeypatch.setenv(name, g.env[name])
    monkeypatch.setenv("KAZMA_PORT", str(g.port))
    monkeypatch.setattr(update, "_find_git_root", lambda: ROOT)
    return update


def _answers(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=3):
            return True
    except Exception:
        return False


def test_an_update_holds_kazma_stopped_and_starts_it_again(tmp_path, monkeypatch):
    """The whole one-command update against a real guard: Kazma stops once
    idle, nothing restarts it while the packages change, and it comes back."""
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        update = _point_updater_at(g, monkeypatch)
        seen: dict = {}

        def install() -> bool:
            spawned = g.count("child.spawned")
            seen["answered"] = _answers(port)
            time.sleep(4)  # a respawn would show within this
            seen["respawned"] = g.count("child.spawned") != spawned or _answers(port)
            return True

        assert update._install_held("kazma update --reinstall -y", install) == "done"
        assert seen == {"answered": False, "respawned": False}
        assert _answers(port), "Kazma is serving again"
        names = g.event_names()
        assert "maintenance.held" in names and "child.stopped_gracefully" in names
        assert g.count("guard.restarting") == 0, "a maintenance stop is not a crash"
        assert not Path(g.env["KAZMA_GUARD_PAUSE_FILE"]).exists()


def test_a_busy_kazma_is_not_stopped_for_an_update(tmp_path, monkeypatch):
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_ACTIVE_TURNS="1") as g:
        g.wait_for("child.ready", timeout=60)
        update = _point_updater_at(g, monkeypatch)
        monkeypatch.setattr(update, "_IDLE_TIMEOUT_S", 3.0)
        ran: list[bool] = []
        assert update._install_held("kazma update --reinstall -y", lambda: ran.append(True)) == "refused"
        assert ran == []
        assert _answers(port)
        assert not Path(g.env["KAZMA_GUARD_PAUSE_FILE"]).exists()
        assert g.count("child.spawned") == 1


def test_a_failed_update_keeps_kazma_stopped_until_the_repair_succeeds(tmp_path, monkeypatch):
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        update = _point_updater_at(g, monkeypatch)
        assert update._install_held("kazma update --reinstall -y", lambda: False) == "failed"
        pause = json.loads(Path(g.env["KAZMA_GUARD_PAUSE_FILE"]).read_text(encoding="utf-8"))
        assert pause["reason"] == update._UPDATE_PAUSE_REASON
        spawned = g.count("child.spawned")
        time.sleep(5)
        assert g.count("child.spawned") == spawned and not _answers(port), (
            "a half-replaced install must not be started"
        )
        # The repair: the same command takes the hold over and starts Kazma.
        assert update._install_held("kazma update --reinstall -y", lambda: True) == "done"
        assert _answers(port)
        assert not Path(g.env["KAZMA_GUARD_PAUSE_FILE"]).exists()


def test_a_pause_while_kazma_boots_stops_the_boot(tmp_path, monkeypatch):
    """A pause during a boot is held at once; the boot used to run to its end
    (minutes on the live install) before the pause was seen."""
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_BOOT_DELAY_S="60", START_TIMEOUT="120") as g:
        g.wait_for("child.spawned", timeout=30)
        update = _point_updater_at(g, monkeypatch)
        guard = update._load_guard(ROOT)
        started = time.monotonic()
        assert guard.stop_for_maintenance("integration test", hold_timeout_s=40) == "held"
        assert time.monotonic() - started < 40, "held long before the 60 s boot ends"
        assert "maintenance.requested_while_starting" in g.event_names()
        state = json.loads(Path(g.env["KAZMA_GUARD_STATE"]).read_text(encoding="utf-8"))
        assert "pause_held" in state.get("guard_features", [])
        assert guard.resume_after_maintenance("integration test", wait=False) == "resumed"


# ── operator reload: the guard does the stop ──────────────────────────


def _reload_cli(g: GuardRun, timeout: float = 150.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GUARD), "--reload"],
        env=dict(g.env), cwd=str(g.tmp), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )


def _probe_count(g: GuardRun) -> int:
    return sum(1 for x in g.generations() if x["event"] == "probe")


def test_the_servers_own_restart_request_is_carried_out_by_the_guard(tmp_path, monkeypatch):
    """Settings' "Restart server" asks the guard (2026-09-30).

    It used to start a detached copy of the server and hard-exit: the guard
    restarted its own child and killed the copy as a foreign server on its
    port, and no shutdown hook ran. The server now writes the guard's reload
    request -- this is that call, from the server's side, against a real
    guard -- and the guard does a graceful reload.
    """
    from kazma_core.observability import supervisor_watch

    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        # What the guard hands the server it starts.
        monkeypatch.setenv("KAZMA_GUARD_STATE_FILE", str(tmp_path / "state.json"))
        monkeypatch.setenv("KAZMA_GUARD_RELOAD_FILE", g.env["KAZMA_GUARD_RELOAD_FILE"])
        assert supervisor_watch.request_guard_reload("test") is True
        ev = g.wait_for("guard.operator_reload", timeout=60)
        assert ev.get("graceful") is True, g.event_names()
        gens = g.wait_generations("spawned", 2)
        assert gens.count("spawned") == 2, gens
        assert "port.reaping_holder" not in g.event_names()


def test_a_reload_is_carried_out_by_the_guard_and_is_graceful(tmp_path):
    """The guard stops its own child -- an operator shell may lack the rights
    (the KazmaAgent task runs elevated; live 2026-09-26 "Access is denied"
    and the old build kept serving) -- and asks it to shut down instead of
    killing it, so the app's shutdown hooks run."""
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        done = _reload_cli(g)
        assert done.returncode == 0, done.stdout + done.stderr
        ev = g.wait_for("guard.operator_reload", timeout=30)
        assert ev.get("graceful") is True, g.event_names()
        names = g.event_names()
        assert "guard.reload_requested" in names
        assert "child.stopped_gracefully" in names
        # The shell never had to stop anything itself.
        assert "reload.child_stopped" not in names
        assert "port.reaping_holder" not in names
        gens = g.wait_generations("spawned", 2)
        assert gens.count("graceful_exit") == 1, gens
        assert gens.count("spawned") == 2, gens
        assert not (tmp_path / "guard.reload").exists()


def test_a_reload_whose_new_code_cannot_start_keeps_the_server_running(tmp_path):
    """Live 2026-11-26 11:30 UTC: Windows' Application Control refused the
    new process a library the running server had loaded, and the reload left
    Kazma read-only for thirty minutes. The real guard runs its preflight (a
    child with the server's python, in its folder) first: with Windows'
    refusal planted there, the server is kept and ``--reload`` says the
    update waits. The control is the same guard once the plant is gone: the
    next reload switches servers."""
    port = _free_port()
    pkg = tmp_path / "psycopg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "raise ImportError('DLL load failed while importing pq: An Application Control "
        "policy has blocked this file.')\n", encoding="utf-8")
    # On the import path the preflight's interpreter reads (it starts with -P,
    # so the install's folder itself is not on it), as a refused library is.
    with GuardRun(tmp_path, port, PYTHONPATH=str(tmp_path)) as g:
        g.wait_for("child.ready", timeout=60)
        done = _reload_cli(g)
        assert done.returncode == 4, done.stdout + done.stderr
        assert "An update waits; Kazma keeps running." in done.stdout
        ev = g.wait_for("guard.reload_preflight_failed", timeout=30)
        assert ev.get("step") == "psycopg" and ev.get("windows_check") is True
        names = g.event_names()
        assert "guard.reload_requested" not in names and "guard.operator_reload" not in names
        assert [x["event"] for x in g.generations()].count("spawned") == 1, "the server was replaced"
        # Control: the same guard switches once the new code can start.
        shutil.rmtree(pkg)  # the check's import may have left a __pycache__ there (Linux)
        done = _reload_cli(g)
        assert done.returncode == 0, done.stdout + done.stderr
        g.wait_for("guard.operator_reload", timeout=60)
        gens = g.wait_generations("spawned", 2)
        assert gens.count("spawned") == 2, gens


def test_a_server_that_ignores_the_stop_request_is_killed_after_the_grace(tmp_path):
    port = _free_port()
    with GuardRun(tmp_path, port, FAKE_IGNORE_STOP="1",
                  KAZMA_GUARD_GRACEFUL_STOP_S="3") as g:
        g.wait_for("child.ready", timeout=60)
        done = _reload_cli(g)
        assert done.returncode == 0, done.stdout + done.stderr
        ev = g.wait_for("guard.operator_reload", timeout=30)
        assert ev.get("graceful") is False
        assert "child.graceful_timeout" in g.event_names()
        # Instrument check: the request did reach the server.
        assert "stop_ignored" in [x["event"] for x in g.generations()]


def test_a_leftover_reload_request_does_not_make_the_guard_probe_nonstop(tmp_path):
    """A request older than the running server is satisfied, not a reason to
    wake. A leftover one made the guard probe 53 times a second for 47 hours
    (2026-09-20..22)."""
    port = _free_port()
    leftover = tmp_path / "guard.reload"
    leftover.write_text(json.dumps({"ts": time.time() - 3600}), encoding="utf-8")
    with GuardRun(tmp_path, port, FAKE_COUNT_PROBES="1", INTERVAL="2") as g:
        g.wait_for("child.ready", timeout=60)
        g.wait_for("reload.already_satisfied", timeout=30)
        before = _probe_count(g)
        time.sleep(8)
        during = _probe_count(g) - before
        # Eight seconds at a two-second interval is about four probes.
        assert 2 <= during <= 6, during
        assert g.count("child.spawned") == 1, "a satisfied request must not restart"
        assert not leftover.exists()


def test_the_guard_keeps_a_heartbeat_that_status_reads(tmp_path):
    port = _free_port()
    with GuardRun(tmp_path, port) as g:
        g.wait_for("child.ready", timeout=60)
        state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        assert time.time() - float(state["heartbeat"]) < 30
        out = subprocess.run(
            [sys.executable, str(GUARD), "--status"], env=dict(g.env),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, check=False,
        ).stdout
        assert "guard       : running" in out, out


# ── priority ──────────────────────────────────────────────────────────


@pytest.mark.skipif(sys.platform != "win32", reason="Windows priority classes")
@pytest.mark.parametrize(("setting", "server_class"), [
    ("", "0x20"),         # the default: raised, and the server starts at NORMAL
    ("keep", "0x4000"),   # negative control: stays where the task put it
])
def test_a_guard_started_below_normal_starts_its_server_at_normal_priority(
        tmp_path, setting, server_class):
    """The live KazmaAgent task, registered without a priority, starts the
    guard at Task Scheduler's background priority (7): BELOW_NORMAL, and a
    child inherits it -- base priority 6 all the way down to the server
    (2026-09-30). The guard raises itself before it spawns anything."""
    port = _free_port()
    with GuardRun(tmp_path, port, creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS,
                  KAZMA_PROCESS_PRIORITY=setting) as g:
        ev = g.wait_for("guard.priority", timeout=30)
        g.wait_for("child.ready", timeout=60)
        if setting == "keep":
            assert ev["kept"] is True and ev["raised"] == [], ev
        else:
            assert "CPU" in ev["raised"] and ev["before"].startswith("CPU below normal"), ev
            assert ev["after"].startswith("CPU normal"), ev
        spawned = next(x for x in g.generations() if x["event"] == "spawned")
        assert spawned["priority"]["class"] == server_class, spawned
