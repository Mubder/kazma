"""Supervision layer: the health-gated guard and the per-platform installers.

Phase 1 of the resilience plan. The audit found no process supervisor of any
kind on the live host -- 198 scheduled tasks, none for Kazma -- and no service
definition shipped in the repo for any platform, despite a Dockerfile, k8s
manifests and a fly.toml being present.

These tests pin the two properties that make the supervision layer worth
having: it treats "alive but unhealthy" as death (which no OS supervisor
does), and it produces a working unit on every supported platform from any
platform.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import subprocess
import sys
import time
from email.message import Message
from pathlib import Path

import pytest

_SERVICE_DIR = Path(__file__).resolve().parents[1] / "scripts" / "service"


def _load(name: str):
    path = _SERVICE_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_svc_{name}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


guard = _load("kazma_guard")
installer = _load("install_service")


# ── the probe: what counts as alive ───────────────────────────────────


class _Resp:
    def __init__(self, status: int, body: str):
        self.status = status
        self._body = body.encode()

    def read(self, _n: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _patch_urlopen(monkeypatch, result):
    def fake(_req, timeout=None):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(guard.urllib.request, "urlopen", fake)


def test_ready_status_is_healthy(monkeypatch):
    _patch_urlopen(monkeypatch, _Resp(200, json.dumps({"status": "ready"})))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is True and detail == "ready"


def test_degraded_is_still_serving_and_is_not_restarted(monkeypatch):
    """HTTP 200 is the contract, not the word in the body.

    /health/ready returns 503 only when a CRITICAL dependency is gone; a
    partial failure is "degraded" with 200 and the explicit meaning "still
    accepts traffic". Restarting on any non-"ready" word would mean one
    failing MCP server -- which happens routinely -- killing a healthy agent
    every 90 seconds forever.
    """
    body = json.dumps({
        "status": "degraded",
        "checks": {"mcp": {"status": "degraded"}, "config_store": {"status": "ok"}},
    })
    _patch_urlopen(monkeypatch, _Resp(200, body))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is True, "a degraded-but-serving app must not be restarted"
    assert "mcp" in detail, "but the degradation must be visible in the log"


def test_starting_is_not_treated_as_dead(monkeypatch):
    """Uninitialised subsystems report not_initialized -> overall 'starting',
    still HTTP 200. Killing that would restart the app during its own boot."""
    body = json.dumps({
        "status": "starting",
        "checks": {"cron": {"status": "not_initialized"}},
    })
    _patch_urlopen(monkeypatch, _Resp(200, body))
    ok, _ = guard.probe("http://x/health/ready", 1)
    assert ok is True


def test_not_ready_is_unhealthy_and_names_the_failing_check(monkeypatch):
    """The one status that DOES mean stop routing traffic."""
    body = json.dumps({
        "status": "not_ready",
        "checks": {"database": {"status": "failed"}, "config_store": {"status": "ok"}},
    })
    _patch_urlopen(monkeypatch, _Resp(200, body))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False
    assert "database" in detail


def test_non_200_is_unhealthy(monkeypatch):
    _patch_urlopen(monkeypatch, _Resp(503, "nope"))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False and "503" in detail


def test_unreachable_is_unhealthy_not_an_exception(monkeypatch):
    _patch_urlopen(monkeypatch, guard.urllib.error.URLError("connection refused"))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False and "unreachable" in detail


def test_probe_never_raises(monkeypatch):
    """A supervisor that dies on a probe error supervises nothing."""
    _patch_urlopen(monkeypatch, RuntimeError("boom"))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False and "boom" in detail


def test_unparseable_200_is_treated_as_alive(monkeypatch):
    """Don't kill a healthy server over a body we failed to parse."""
    _patch_urlopen(monkeypatch, _Resp(200, "<html>fine</html>"))
    ok, _ = guard.probe("http://x/health/ready", 1)
    assert ok is True


def _http_error(code: int, body: str, reason: str = "Service Unavailable"):
    return guard.urllib.error.HTTPError(
        "http://x/health/ready",
        code,
        reason,
        hdrs=Message(),
        fp=io.BytesIO(body.encode("utf-8")),
    )


def test_http_503_json_names_the_failing_check(monkeypatch):
    """P0: a JSON 503 must name the check, not 'unreachable: Service Unavailable'."""
    body = json.dumps({
        "status": "not_ready",
        "checks": {
            "database": {"status": "failed", "error": "ping timed out (3s)"},
            "config_store": {"status": "ok"},
        },
    })
    _patch_urlopen(monkeypatch, _http_error(503, body))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False
    assert "database" in detail
    assert "ping timed out" in detail
    assert detail != "unreachable: Service Unavailable"
    assert "unreachable" not in detail.lower()


def test_http_503_html_falls_back_to_http_code(monkeypatch):
    _patch_urlopen(monkeypatch, _http_error(503, "<html>down</html>"))
    ok, detail = guard.probe("http://x/health/ready", 1)
    assert ok is False
    assert "503" in detail
    assert "unreachable" not in detail.lower()


# ── restart policy ────────────────────────────────────────────────────


def test_backoff_grows_and_is_capped():
    g = guard.Guard.__new__(guard.Guard)
    seen = []
    for n in range(0, 12):
        g.restarts = n
        seen.append(guard.Guard._backoff(g))
    assert seen[0] < seen[3], "backoff must grow"
    assert max(seen) == guard.BACKOFF_LADDER_S[-1], "backoff must be capped"
    assert seen == sorted(seen), "backoff must be monotonic"


def test_crash_loop_detected_only_when_restarts_are_dense(monkeypatch):
    g = guard.Guard.__new__(guard.Guard)
    g.recent = guard.deque(maxlen=guard.CRASH_LOOP_COUNT)

    clock = {"t": 1000.0}
    monkeypatch.setattr(guard.time, "monotonic", lambda: clock["t"])

    # Rapid restarts -> loop.
    for _ in range(guard.CRASH_LOOP_COUNT - 1):
        assert guard.Guard._crash_looping(g) is False
        clock["t"] += 1
    assert guard.Guard._crash_looping(g) is True

    # Restarts spread far apart -> not a loop.
    g.recent.clear()
    for _ in range(guard.CRASH_LOOP_COUNT):
        guard.Guard._crash_looping(g)
        clock["t"] += guard.CRASH_LOOP_WINDOW_S
    assert guard.Guard._crash_looping(g) is False


def test_crash_loop_cooldown_exceeds_the_window():
    """Cooling down for less than the detection window re-triggers instantly."""
    assert guard.CRASH_LOOP_COOLDOWN_S > guard.CRASH_LOOP_WINDOW_S


# ── notifier ──────────────────────────────────────────────────────────


def test_notifier_is_optional_and_silent_when_unconfigured(monkeypatch, tmp_path):
    for var in ("KAZMA_GUARD_TELEGRAM_TOKEN", "KAZMA_GUARD_TELEGRAM_CHAT",
                "SWARM_BOT_TOKEN", "SWARM_CHAT_ID"):
        monkeypatch.delenv(var, raising=False)
    # The real lookup runs a child that loads the install's .env: never in a test.
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: ("", ""))
    log = guard.GuardLog(tmp_path / "g.log")
    n = guard.Notifier(log)
    assert n.configured is False
    n.send("hello")  # must not raise


def test_notifier_failure_does_not_propagate(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_CHAT", "c")
    monkeypatch.setattr(
        guard.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network down")),
    )
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is True
    n.send("hello")  # a failed alert must never take the supervisor down


def test_guard_log_is_separate_from_the_app_log():
    """If the guard logged into kazma.log it would go silent in exactly the
    failure it exists to report."""
    assert "guard" in guard._default_log_path().name


# ── installer: every platform, from any platform ──────────────────────

ALL_PLATFORMS = ["windows", "linux", "macos", "wsl", "docker"]


@pytest.mark.parametrize("target", ALL_PLATFORMS)
def test_every_platform_renders_a_unit(target, capsys):
    assert installer.do_print(target) == 0
    out = capsys.readouterr().out
    assert len(out.strip()) > 200, f"{target} produced no usable unit"


@pytest.mark.parametrize("target", ALL_PLATFORMS)
def test_units_are_pure_ascii(target, capsys):
    """A service installer must survive a cp1252 console.

    The first version of this tool used box-drawing characters and crashed
    with UnicodeEncodeError on the default Windows terminal -- on the exact
    platform it was most needed.
    """
    installer.do_print(target)
    out = capsys.readouterr().out
    bad = sorted({c for c in out if ord(c) > 127})
    assert not bad, f"{target} unit contains non-ascii: {bad}"


def test_systemd_unit_restarts_always_and_orders_after_postgres():
    unit = installer.systemd_unit()
    assert "Restart=always" in unit
    assert "RestartSec=" in unit
    assert "StartLimitBurst=" in unit, "needs a crash-loop guard"
    assert "postgresql.service" in unit, "Kazma's stores need Postgres first"


def test_launchd_plist_keeps_alive_and_throttles():
    plist = installer.launchd_plist()
    assert "<key>KeepAlive</key>" in plist
    assert "<key>SuccessfulExit</key>" in plist, "a clean stop must stay stopped"
    assert "ThrottleInterval" in plist, "needs a crash-loop guard"
    assert "RunAtLoad" in plist


def test_windows_task_restarts_and_runs_without_a_session():
    ps1 = installer.windows_task_ps1()
    assert "-RestartCount 3" in ps1
    assert "RestartInterval" in ps1
    assert "S4U" in ps1, "must run whether the user is logged on or not"
    assert "-AtStartup" in ps1, "must come back after a reboot"
    assert "MultipleInstances IgnoreNew" in ps1, "never run two Kazmas"


@pytest.mark.parametrize("elevated", [True, False])
def test_the_windows_task_runs_at_an_interactive_programs_priority(elevated):
    """A task registered without a priority runs at Task Scheduler's default,
    7 -- background: the live guard and its server ran below every normal
    program and froze whenever something heavy ran beside them
    (2026-09-30). ``-Priority 4`` is an interactive program's."""
    ps1 = installer.windows_task_ps1(elevated=elevated)
    settings = ps1[ps1.index("New-ScheduledTaskSettingsSet"):ps1.index("Register-ScheduledTask")]
    assert "-Priority 4" in settings, settings


def test_every_platform_runs_the_same_guard():
    """One health contract, five supervisors. If a platform launches the
    server directly it loses health-gated restart and silently drifts."""
    for unit in (installer.systemd_unit(), installer.launchd_plist(),
                 installer.windows_task_ps1()):
        assert "kazma_guard.py" in unit


def test_docker_notes_name_the_healthcheck_on_the_container_s_port():
    """The compose file has had a healthcheck since; the notes said it had
    none and showed one probing 9090 inside a container that listens on 8000
    (found 2026-11-13 by the gate against written-out ports)."""
    notes = installer.docker_notes()
    assert "healthcheck" in notes.lower()
    assert "/health/ready" in notes
    assert "8000" in notes and "9090" not in notes
    compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "healthcheck:" in compose and "localhost:8000/health/ready" in compose


def test_wsl_requires_both_layers():
    notes = installer.wsl_notes()
    assert "systemd=true" in notes
    assert "enable-linger" in notes


def test_platform_detection_returns_a_known_target():
    assert installer.detect_platform() in ("windows", "linux", "macos", "wsl", "unknown")


def test_userlevel_fallback_registers_without_elevation():
    """A failed install that leaves nothing behind is worse than a partial
    one that works until reboot.

    The elevated task needs S4U + Highest, which a normal user cannot
    register. The fallback must still give restart-on-failure and recovery
    at logon, and must not silently claim boot-start it cannot deliver.
    """
    limited = installer.windows_task_ps1(elevated=False)
    assert "-RunLevel Limited" in limited
    assert "S4U" not in limited, "S4U requires elevation"
    assert "-AtStartup" not in limited, "must not claim boot-start it lacks"
    assert "-AtLogOn" in limited
    assert "-RestartCount 3" in limited, "restart-on-failure still applies"
    assert "USER-LEVEL" in limited, "must say what it does not cover"


def test_elevated_task_is_still_the_default_and_the_documented_upgrade():
    elevated = installer.windows_task_ps1(elevated=True)
    assert "-AtStartup" in elevated and "S4U" in elevated
    # default arg must remain the real deployment
    assert installer.windows_task_ps1() == elevated


# ── credential resolution ─────────────────────────────────────────────


def _clear_notifier_env(monkeypatch):
    for var in ("KAZMA_GUARD_TELEGRAM_TOKEN", "KAZMA_GUARD_TELEGRAM_CHAT",
                "SWARM_BOT_TOKEN", "SWARM_CHAT_ID"):
        monkeypatch.delenv(var, raising=False)


def test_env_credentials_win_over_the_vault(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_TOKEN", "env-token")
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_CHAT", "env-chat")
    called = {"vault": False}

    def _boom(self):
        called["vault"] = True
        return ("vault-token", "vault-chat")

    monkeypatch.setattr(guard.Notifier, "_from_config_store", _boom)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.token == "env-token" and n.chat == "env-chat"
    assert called["vault"] is False, "must not touch the vault when env is set"


def test_falls_back_to_the_vault(monkeypatch, tmp_path):
    _clear_notifier_env(monkeypatch)
    monkeypatch.setattr(
        guard.Notifier, "_from_config_store",
        lambda self: ("vault-token", "vault-chat"),
    )
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is True
    assert n.token == "vault-token"


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["python"], returncode, stdout=stdout, stderr=stderr)


def test_broken_venv_loses_alerting_never_supervision(monkeypatch, tmp_path):
    """The settings lookup is the guard's ONLY reach into the app.

    If kazma_core cannot be imported -- exactly the situation where the
    guard matters most -- resolution must degrade to "no alerts" rather
    than raise and take the supervisor down with it. The lookup runs in a
    child, so a broken venv is a child that exits non-zero.
    """
    _clear_notifier_env(monkeypatch)
    monkeypatch.setattr(guard, "_settings_lookup_allowed", lambda: True)
    monkeypatch.setattr(
        guard.subprocess, "run",
        lambda *a, **k: _completed(1, stderr="Traceback ...\nModuleNotFoundError: No module named 'kazma_core'"),
    )
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is False
    assert "ModuleNotFoundError" in n.describe()
    n.send("should be a no-op")  # must not raise


def test_the_settings_lookup_runs_in_a_child_that_loads_the_install_env(monkeypatch, tmp_path):
    """Since 2026-09-22 importing kazma_core does not load a .env; entry points
    do. The in-process lookup then ran with no vault key and no database URL,
    and the guard answered "not configured" to every page from 2026-09-24
    22:30 -- a restart among them -- for a day."""
    _clear_notifier_env(monkeypatch)
    calls = []

    def _run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return _completed(0, stdout=(
            "[ConfigStore] using Postgres backend\n"
            'KAZMA_GUARD_NOTIFY {"token": "t0k-secret", "chat": "42"}\n'
        ))

    monkeypatch.setattr(guard, "_settings_lookup_allowed", lambda: True)
    monkeypatch.setattr(guard.subprocess, "run", _run)
    before = dict(os.environ)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"), cwd=tmp_path, python="srv-python")
    assert n.configured is True
    assert (n.token, n.chat) == ("t0k-secret", "42")
    assert n.describe() == "telegram via vault -> chat 42"
    (cmd, kwargs), = calls
    # -P: the install's folder (its working folder here) kept off sys.path (H-C)
    assert cmd[0] == "srv-python" and cmd[1:3] == ["-P", "-c"]
    assert "load_env_files()" in cmd[3] and "read_only_diagnostic" in cmd[3]
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["timeout"] > 0
    assert dict(os.environ) == before, "the guard's own environment must not change"


def test_the_guard_uses_the_server_interpreter_for_the_lookup(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_GUARD_CMD", json.dumps([r"C:\venvs\kazma\python.exe", "serve.py"]))
    monkeypatch.setenv("KAZMA_GUARD_LOG", str(tmp_path / "g.log"))
    g = guard.Guard(once=True)
    assert g.notify._python == r"C:\venvs\kazma\python.exe"
    assert g.notify._cwd == g.cwd


def test_a_failed_lookup_is_retried_when_a_page_is_due(monkeypatch, tmp_path):
    """Resolved once and never again: one failed lookup (the database still
    starting) used to keep the guard silent until the guard itself restarted."""
    _clear_notifier_env(monkeypatch)
    answers = [("", ""), ("tok", "chat")]
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: answers.pop(0))
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is False
    assert n.configured is False and len(answers) == 1, "not retried inside the window"
    n._looked_up_at -= guard._NOTIFY_RELOOKUP_S + 1
    assert n.configured is True and n.token == "tok"


def test_a_hung_lookup_costs_alerting_not_supervision(monkeypatch, tmp_path):
    _clear_notifier_env(monkeypatch)

    def _hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(guard, "_settings_lookup_allowed", lambda: True)
    monkeypatch.setattr(guard.subprocess, "run", _hang)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is False
    assert "TimeoutExpired" in n.describe()
    n.send("no-op")


def test_no_test_can_run_the_real_settings_lookup(monkeypatch, tmp_path):
    """The child reads a real .env and vault: under pytest it must not start,
    whatever a test forgets to patch."""
    _clear_notifier_env(monkeypatch)

    def _no_child(*a, **k):
        raise AssertionError("a test started the real settings lookup")

    monkeypatch.setattr(guard.subprocess, "run", _no_child)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert n.configured is False
    assert "pytest" in n.describe()


def _app_imports(source: str) -> list[int]:
    """Lines where *source* imports kazma_* (a string holding code is not an import)."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import) and any(a.name.startswith("kazma_") for a in node.names):
            hits.append(node.lineno)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("kazma_"):
            hits.append(node.lineno)
    return hits


def test_the_guard_never_imports_the_app():
    """Supervision stays standard-library-only; the app is reached in a child."""
    source = Path(guard.__file__).read_text(encoding="utf-8")
    assert _app_imports(source) == []


def test_the_app_import_check_sees_a_lazy_import():
    """Negative control (§28)."""
    planted = "def f():\n    from kazma_core.config_store import get_config_store\n" \
              "LOOKUP = 'from kazma_core import x'\n"
    assert _app_imports(planted) == [2]


def test_describe_never_leaks_the_token(monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_TOKEN", "SUPER-SECRET-TOKEN")
    monkeypatch.setenv("KAZMA_GUARD_TELEGRAM_CHAT", "12345")
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    desc = n.describe()
    assert "SUPER-SECRET-TOKEN" not in desc
    assert "12345" in desc, "the destination is useful; the credential is not"


def test_guard_refuses_to_start_when_the_port_is_already_served(monkeypatch, tmp_path):
    """A supervisor fooled into watching a stranger is worse than none.

    If another instance already answers the health URL, the guard's child
    cannot bind -- but the probe still returns 200 from that other process,
    so the guard would report healthy while supervising nothing.
    """
    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.health_url = "http://127.0.0.1:9090/health/ready"

    monkeypatch.setattr(guard, "probe", lambda url, t: (True, "ready"))
    assert guard.Guard._foreign_server_present(g) is True

    monkeypatch.setattr(guard, "probe", lambda url, t: (False, "unreachable"))
    assert guard.Guard._foreign_server_present(g) is False


def test_refusal_alerts_and_exits_nonzero(monkeypatch, tmp_path):
    sent: list[str] = []

    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.health_url = "http://x/health/ready"
    g.cmd = ["python", "serve.py"]
    g.cwd = tmp_path
    g._stop = False
    g.notify = type("N", (), {
        "describe": lambda self: "test",
        "send": lambda self, t: sent.append(t),
        "configured": True,
    })()
    # A refused guard supervises nothing: it must leave the document broker
    # (and the running guard's record of it) alone.
    broker_calls: list[str] = []
    g.broker = type("B", (), {
        "__getattr__": lambda self, name: (
            lambda *a, **k: broker_calls.append(name)
        ),
    })()

    monkeypatch.setattr(guard, "probe", lambda url, t: (True, "ready"))
    monkeypatch.setattr(guard.Guard, "_install_signals", lambda self: None)

    rc = guard.Guard.run(g)
    assert rc == 2, "must not exit 0 and look like a success"
    assert sent and "already serving" in sent[0]
    assert broker_calls == [], f"a refused guard touched the broker: {broker_calls}"


# ── orphan reaping (live incident 2026-08-28 12:26) ───────────────────


def test_child_pid_is_recorded_and_cleared(monkeypatch, tmp_path):
    """In-memory state cannot survive the guard being killed outright.

    Stop-ScheduledTask terminates the guard without cleanup, orphaning the
    server. Only a PID written to disk lets the NEXT guard find it.
    """
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    guard._record_child(4321)
    assert json.loads(state.read_text())["child_pid"] == 4321
    guard._record_child(None)
    assert json.loads(state.read_text())["child_pid"] == 0


def test_reaper_kills_a_live_orphan(monkeypatch, tmp_path):
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    state.write_text(json.dumps({"child_pid": 4321}), encoding="utf-8")

    killed: list[list[str]] = []
    alive = {"v": True}
    monkeypatch.setattr(guard, "_pid_alive", lambda pid: alive["v"])

    def _run(cmd, **kw):
        killed.append([str(c) for c in cmd])
        alive["v"] = False
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(guard.subprocess, "run", _run)

    # reap_orphan has TWO branches: `taskkill` on nt, `os.killpg` on POSIX.
    # This test patched only the Windows one, so on Linux it hit the real
    # os.killpg against a fabricated pid and died with ESRCH ("[Errno 3] No
    # such process"). Patch the POSIX pair as well and assert on the pid
    # rather than on which syscall got there — the contract is "the orphan
    # is killed", not "taskkill was spawned".
    monkeypatch.setattr(guard.os, "getpgid", lambda pid: pid, raising=False)

    def _killpg(pgid, sig):
        killed.append(["killpg", str(pgid), str(sig)])
        alive["v"] = False

    monkeypatch.setattr(guard.os, "killpg", _killpg, raising=False)

    guard.reap_orphan(guard.GuardLog(tmp_path / "g.log"))
    assert killed, "a live orphan must be killed before spawning a second server"
    assert "4321" in " ".join(killed[0])


def test_reaper_is_a_noop_when_the_orphan_is_gone(monkeypatch, tmp_path):
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    state.write_text(json.dumps({"child_pid": 4321}), encoding="utf-8")
    monkeypatch.setattr(guard, "_pid_alive", lambda pid: False)

    called = []
    monkeypatch.setattr(guard.subprocess, "run",
                        lambda cmd, **kw: called.append(cmd))
    guard.reap_orphan(guard.GuardLog(tmp_path / "g.log"))
    assert not called, "must not kill a PID that has already exited"


def test_reaper_never_kills_itself(monkeypatch, tmp_path):
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    state.write_text(json.dumps({"child_pid": os.getpid()}), encoding="utf-8")
    called = []
    monkeypatch.setattr(guard.subprocess, "run",
                        lambda cmd, **kw: called.append(cmd))
    guard.reap_orphan(guard.GuardLog(tmp_path / "g.log"))
    assert not called


def test_reap_runs_before_the_foreign_server_check():
    """A BOOTING orphan has bound nothing yet, so the health probe cannot
    see it. Reaping must come first or both instances race for the port."""
    import inspect

    src = inspect.getsource(guard.Guard.run)
    assert src.index("reap_orphan(") < src.index("_foreign_server_present(")


def test_start_budget_survives_a_cold_boot():
    """180s killed a healthy boot three minutes in, every time. Kazma loads
    a local embedding model before it can answer."""
    assert guard.START_TIMEOUT_S >= 600


# ── ownership: is the server answering actually OUR child? ────────────


def test_live_url_is_derived_from_the_ready_url():
    assert guard._live_url("http://h:9090/health/ready") == "http://h:9090/health/live"
    # a custom endpoint is left alone rather than mangled
    assert guard._live_url("http://h/custom") == "http://h/custom"


def test_ready_is_rejected_when_the_server_predates_our_child(monkeypatch, tmp_path):
    """The failure a port check cannot catch.

    After a restart, an orphan holding the port answers /health/ready
    perfectly. The guard would declare its own child ready and supervise a
    stranger while reporting healthy (live, 2026-08-28 12:33: server booted
    at 12:33:12, our child spawned at 12:33:31).
    """
    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.health_url = "http://127.0.0.1:9090/health/ready"
    g._stop = False
    g.proc = type("P", (), {"poll": lambda self: None})()

    spawned_at = 1000.0
    monkeypatch.setattr(guard, "probe", lambda url, t: (True, "ready"))
    # server booted BEFORE we spawned -> not ours
    monkeypatch.setattr(guard, "server_started_at", lambda url, t: spawned_at - 60)
    assert guard.Guard._wait_ready(g, spawned_at) is False


def test_ready_is_accepted_when_the_server_is_our_child(monkeypatch, tmp_path):
    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.health_url = "http://127.0.0.1:9090/health/ready"
    g._stop = False
    g.proc = type("P", (), {"poll": lambda self: None})()

    spawned_at = 1000.0
    monkeypatch.setattr(guard, "probe", lambda url, t: (True, "ready"))
    monkeypatch.setattr(guard, "server_started_at", lambda url, t: spawned_at + 40)
    assert guard.Guard._wait_ready(g, spawned_at) is True


def test_missing_build_info_does_not_block_readiness(monkeypatch, tmp_path):
    """Older builds may not expose build.started_at. Absence of evidence
    must not be treated as evidence of a stranger."""
    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.health_url = "http://127.0.0.1:9090/health/ready"
    g._stop = False
    g.proc = type("P", (), {"poll": lambda self: None})()

    monkeypatch.setattr(guard, "probe", lambda url, t: (True, "ready"))
    monkeypatch.setattr(guard, "server_started_at", lambda url, t: None)
    assert guard.Guard._wait_ready(g, 1000.0) is True


def test_startup_never_blocks_on_credential_resolution():
    """The guard must reach spawn() without importing kazma_core.

    Resolving the vault means importing the application -- tens of seconds
    on a cold cache. With that on the startup path the guard logged nothing
    and the server stayed down while it waited (live, 2026-08-28 12:37).
    """
    import inspect

    src = inspect.getsource(guard.Guard.run)
    spawn_at = src.index("spawn(self.cmd")
    # describe() is the vault-touching call; it must not appear before spawn
    # Match the CALL, not the comment that explains why it was moved.
    head = src[:spawn_at]
    assert "self.notify.describe()" not in head, (
        "credential resolution must not precede spawn"
    )
    assert 'guard.start' in head, "the guard must announce itself first"


def test_notifier_constructor_touches_only_env(monkeypatch, tmp_path):
    """Construction must not import the app; that is what made it hang."""
    called = {"vault": False}
    monkeypatch.setattr(
        guard.Notifier, "_from_config_store",
        lambda self: (called.__setitem__("vault", True), ("", ""))[1],
    )
    for var in ("KAZMA_GUARD_TELEGRAM_TOKEN", "KAZMA_GUARD_TELEGRAM_CHAT",
                "SWARM_BOT_TOKEN", "SWARM_CHAT_ID"):
        monkeypatch.delenv(var, raising=False)
    guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    assert called["vault"] is False, "constructor must not reach the vault"


# ── no duplicate alerting with the app's own notifier ─────────────────


def test_guard_does_not_announce_a_healthy_start():
    """kazma_core.lifecycle_notifier already sends the start card ("Kazma
    started" / "Kazma restarted", with each chat app's connection) from
    inside the app.

    The guard must only report what the app CANNOT -- because when those
    things are true, the app is dead. Announcing healthy starts doubled
    every message in the operator's Telegram.
    """
    import inspect

    src = inspect.getsource(guard.Guard.run)
    ready_block = src[src.index("if self._wait_ready("):src.index("reason = self._supervise()")]
    assert "notify.send" not in ready_block, (
        "the app announces its own successful start; the guard must not"
    )


def test_failure_alerts_are_attributed_to_the_guard():
    """Operators need to tell guard messages apart from the app's."""
    import inspect

    src = inspect.getsource(guard.Guard.run)
    assert "notify_restart" in src
    assert "crash-looping" in src
    card = guard.format_operator_card(
        "Guard", "warn", "Kazma stopped: unhealthy (database: x)", "Restarting in 15s."
    )
    first = card.split("\n", 1)[0]
    assert "[Guard]" in first
    assert "[guard]" not in card
    assert "gaurd" not in card.lower()
    assert '"Warn"' not in card


def test_guard_card_matches_core_alert_card_exactly():
    """The guard's stdlib formatter and kazma_core.observability.alert_card
    promise layout identity ("Keep the layout identical" — both docstrings).
    The guard cannot import kazma_core at runtime, so identity is enforced
    HERE: drift between the two copies silently splits the operator card
    style (the 2026-09-05 report: guard cards rendered in the old plain
    format while Ops/System used the professional layout)."""
    import pytest

    alert_card = pytest.importorskip("kazma_core.observability.alert_card")

    cases = [
        ("guard", "info", "Kazma is restarting for an operator reload.", "Back in a moment — no action needed."),
        ("Guard", "warn", "Kazma stopped: unhealthy (database: ping timed out)", "Restarting in 15s (attempt 2)."),
        ("GUARD", "error", "Kazma failed to start", "kazma serve exited (code 1) after 12.3s"),
        ("guard", "success", "Kazma is healthy again", "unhealthy recovered."),
        ("guard", "critical", "Crash loop", ""),
        ("guard", "", "", ""),  # defaults: warn icon + "Guard" + "Warn" head
        ("ops", "warn", "MCP server down", "still retrying"),
        ("ops", "info", "Daily digest sent", ""),
        ("system", "info", "Snapshot recorded", ""),
        ("guard", "unknown-severity", "Falls back to warn icon", "body"),
        ("[Guard]", "warn", "bracketed source normalizes", ""),
    ]
    for source, severity, title, detail in cases:
        assert guard.format_operator_card(source, severity, title, detail) == (
            alert_card.format_operator_card(source, severity, title, detail)
        ), f"card drift for source={source!r} severity={severity!r}"


def test_guard_info_cards_are_orange_others_stay_blue():
    """Guard info cards (reload/restart pulses) use the orange circle so the
    supervisor's notices are visually distinct from app-level info. Ops and
    System info cards keep the blue circle (operator request 2026-09-05)."""
    import pytest

    alert_card = pytest.importorskip("kazma_core.observability.alert_card")

    guard_card = guard.format_operator_card(
        "guard", "info", "Kazma is restarting for an operator reload."
    )
    assert guard_card.startswith("\U0001f7e0 [Guard] ")  # orange circle

    # Ops / System info cards keep blue; non-info Guard cards unchanged.
    assert alert_card.format_operator_card("ops", "info", "Digest").startswith("\U0001f535 [Ops] ")
    assert alert_card.format_operator_card("system", "info", "Snapshot").startswith("\U0001f535 [System] ")
    assert guard.format_operator_card("guard", "warn", "Stopped").startswith("\U0001f7e1 [Guard] ")
    assert guard.format_operator_card("guard", "success", "Healthy").startswith("\U0001f7e2 [Guard] ")


class _CapNotify:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)


def _guard_for_pages(tmp_path, cooldown_s: float = 900.0):
    g = guard.Guard.__new__(guard.Guard)
    g.log = guard.GuardLog(tmp_path / "g.log")
    g.notify = _CapNotify()
    g.restarts = 1
    g.page_cooldown_s = cooldown_s
    g._last_page_fp = ""
    g._last_page_at = 0.0
    g._awaiting_recovery = ""
    return g


def test_same_detail_restarts_page_once(tmp_path):
    g = _guard_for_pages(tmp_path, cooldown_s=900)
    reason = "unhealthy (database: ping timed out (3s))"
    assert g.notify_restart(reason, 15) is True
    assert g.notify_restart(reason, 30) is False
    assert g.notify_restart(reason, 60) is False
    assert len(g.notify.sent) == 1
    text = g.notify.sent[0]
    assert "[Guard]" in text.split("\n", 1)[0]
    assert "[guard]" not in text
    assert '"Warn"' not in text
    assert "database" in text


def test_operator_reload_page_starts_with_guard_and_omits_exit_code():
    """A planned --reload must not look like a crash (`process exited`)."""
    import inspect

    src = inspect.getsource(guard.Guard.run)
    assert "Kazma is restarting for an operator reload" in src
    assert "operator reload:" not in src
    assert "process exited" not in src[src.index("guard.operator_reload") :]


def test_different_unhealthy_detail_pages_again(tmp_path):
    g = _guard_for_pages(tmp_path, cooldown_s=900)
    assert g.notify_restart("unhealthy (database: a)", 15) is True
    assert g.notify_restart("unhealthy (database: b)", 15) is True
    assert len(g.notify.sent) == 2


def test_recovery_page_after_unhealthy_uses_guard_not_bracket(tmp_path):
    g = _guard_for_pages(tmp_path, cooldown_s=900)
    reason = "unhealthy (database: ping timed out (3s))"
    g.notify_restart(reason, 15)
    assert g.notify_recovered() is True
    assert g.notify_recovered() is False  # nothing pending
    text = g.notify.sent[-1]
    assert "healthy again" in text.lower()
    assert "[Guard]" in text.split("\n", 1)[0]
    assert "[guard]" not in text
    assert "gaurd" not in text.lower()


# ── port-holder reaping ───────────────────────────────────────────────


def test_port_is_parsed_from_the_health_url():
    assert guard._port_from_url("http://127.0.0.1:9090/health/ready") == 9090
    assert guard._port_from_url("not a url") == 0


def test_only_python_holders_are_killed(monkeypatch, tmp_path):
    """A mistyped port must not take out an unrelated service.

    Negative control (audit T-3): even when THIS health URL answers, a
    non-python image must not be reaped. The old `ours = python or health_ok`
    clause killed sqlservr.exe in that case.
    """
    monkeypatch.setattr(guard, "_port_holder_pid", lambda port: 4242)
    monkeypatch.setattr(guard, "_windows_image_name", lambda pid: "sqlservr.exe")
    monkeypatch.setattr(guard, "probe", lambda url, timeout: (True, ""))
    killed: list[list[str]] = []

    def _run(cmd, **kw):
        # `ps -p PID -o comm=` is the POSIX image-name lookup, not a kill —
        # recording it as one made this negative control fail on Linux (see
        # test_python_holder_is_killed for the same defect).
        if cmd and cmd[0] in ("tasklist", "ps"):
            return type("R", (), {"stdout": "sqlservr.exe", "returncode": 0})()
        killed.append(list(cmd))
        return type("R", (), {"stdout": "sqlservr.exe"})()

    monkeypatch.setattr(guard.subprocess, "run", _run)
    monkeypatch.setattr(
        guard.os, "kill",
        lambda pid, sig: killed.append(["kill", pid]),
    )
    log = guard.GuardLog(tmp_path / "g.log")
    assert guard.reap_port_holder("http://127.0.0.1:9090/health/ready", log) is False
    assert killed == []


def test_unknown_image_is_not_reaped_even_if_health_answers(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "_port_holder_pid", lambda port: 4242)
    monkeypatch.setattr(guard, "_windows_image_name", lambda pid: "")
    monkeypatch.setattr(guard, "probe", lambda url, timeout: (True, ""))
    monkeypatch.setattr(
        guard.subprocess, "run",
        lambda cmd, **kw: type("R", (), {"stdout": ""})(),
    )
    monkeypatch.setattr(guard.os, "kill", lambda pid, sig: (_ for _ in ()).throw(AssertionError("must not kill")))
    log = guard.GuardLog(tmp_path / "g.log")
    assert guard.reap_port_holder("http://127.0.0.1:9090/health/ready", log) is False


def test_is_reapable_image_allowlist() -> None:
    assert guard._is_reapable_image("python.exe") is True
    assert guard._is_reapable_image("pythonw.exe") is True
    assert guard._is_reapable_image("uvicorn.exe") is True
    assert guard._is_reapable_image("sqlservr.exe") is False
    assert guard._is_reapable_image("nginx") is False
    assert guard._is_reapable_image("") is False


def test_python_holder_is_killed(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "_port_holder_pid", lambda port: 4242)
    killed: list[list[str]] = []

    def _run(cmd, **kw):
        # The image-name LOOKUP is a subprocess call too, and it is not a
        # kill. This stub modelled only the Windows lookup (`tasklist`), so
        # on POSIX the `ps -p PID -o comm=` probe fell through to the kill
        # branch and returned an empty name — `_is_reapable_image("")` is
        # False, so the holder was never reaped and the assert below failed.
        # Invisible until CI's Tests job was repaired (2026-09-16), because
        # the job had not run since 30398512.
        if cmd and cmd[0] == "tasklist":
            return type("R", (), {"stdout": "python.exe  4242", "returncode": 0})()
        if cmd and cmd[0] == "ps":
            # `ps -p PID -o comm=` prints the bare command name.
            return type("R", (), {"stdout": "python3\n", "returncode": 0})()
        killed.append(cmd)
        return type("R", (), {"stdout": "", "returncode": 0})()

    monkeypatch.setattr(guard.subprocess, "run", _run)
    monkeypatch.setattr(guard, "_pid_alive", lambda pid: False)
    # POSIX kills with os.kill(pid, SIGKILL), not taskkill. Unpatched, that
    # runs for real against the fabricated pid 4242 and raises
    # ProcessLookupError, which reap_port_holder catches and reports as a
    # failed reap -> returns False. Record it like the Windows branch.
    monkeypatch.setattr(
        guard.os, "kill",
        lambda pid, sig: killed.append(["kill", str(pid), str(sig)]),
        raising=False,
    )
    log = guard.GuardLog(tmp_path / "g.log")
    assert guard.reap_port_holder("http://127.0.0.1:9090/health/ready", log) is True
    assert killed, "a python squatter on our own port must be cleared"


def test_foreign_server_detection_also_clears_the_squatter():
    """Detection alone left the guard refusing forever and escalating to a
    human (live, 2026-08-28 12:54)."""
    import inspect

    src = inspect.getsource(guard.Guard._wait_ready)
    assert "reap_port_holder(" in src


# ── maintenance switch ────────────────────────────────────────────────


@pytest.fixture
def pause_file(monkeypatch, tmp_path):
    path = tmp_path / "guard.paused"
    monkeypatch.setenv("KAZMA_GUARD_PAUSE_FILE", str(path))
    return path


def test_pause_round_trip(pause_file):
    assert guard.read_pause() is None
    rec = guard.write_pause("debugging a hang", 3600)
    assert pause_file.exists()
    live = guard.read_pause()
    assert live["reason"] == "debugging a hang"
    assert rec["until"] > rec["since"]
    assert guard.clear_pause() is True
    assert guard.read_pause() is None


def test_pause_expires_on_its_own(pause_file, monkeypatch):
    """A forgotten pause is an outage nobody is looking for -- the exact
    failure this project exists to prevent."""
    guard.write_pause("short", 1)
    # Capture the REAL clock first: a lambda calling time.time() would call
    # the patched function and recurse forever.
    later = time.time() + 10
    monkeypatch.setattr(guard.time, "time", lambda: later)
    assert guard.read_pause() is None
    assert not pause_file.exists(), "an expired pause must clean itself up"


def test_indefinite_pause_is_allowed(pause_file):
    guard.write_pause("long investigation", 0)
    live = guard.read_pause()
    assert live is not None and float(live["until"]) == 0.0


def test_unreadable_pause_file_still_pauses(pause_file):
    """Fail toward the operator's intent: never restart under someone who
    asked for quiet, even if the flag is corrupt."""
    pause_file.write_text("{ this is not json", encoding="utf-8")
    assert guard.read_pause() is not None


def test_maintenance_is_not_treated_as_a_crash():
    """A deliberate pause must not consume restart budget or trip the
    crash-loop cooldown -- that would punish the operator for resuming."""
    import inspect

    src = inspect.getsource(guard.Guard.run)
    idx = src.index('if reason == "maintenance"')
    tail = src[idx:idx + 400]
    assert "continue" in tail
    assert src.index('if reason == "maintenance"') < src.index("self.restarts += 1")


def test_supervise_stops_the_child_when_paused_mid_run():
    """Diagnosis should happen against a stopped Kazma, not a moving one."""
    import inspect

    src = inspect.getsource(guard.Guard._supervise)
    assert "read_pause()" in src
    assert "stop_child(" in src
    assert 'return "maintenance"' in src


def test_pause_is_a_file_not_a_stopped_task():
    """Stop-ScheduledTask does not survive logon or reboot; Kazma would come
    back mid-diagnosis. The switch has to outlive all of that."""
    import inspect

    doc = inspect.getdoc(guard._pause_path) or ""
    assert "reboot" in doc.lower()
    assert guard._pause_path().name.endswith("paused")


# ── command parsing (found by the integration lab) ────────────────────


def test_quoted_windows_path_survives_parsing(monkeypatch):
    r"""Windows quoting breaks the obvious one-liner in BOTH directions.

    shlex.split(posix=True) treats backslashes as escapes and turns
    C:\a b\serve.py into C:\x07 b\serve.py; posix=False leaves the quotes
    inside the token so the executable name literally contains a quote.
    Any path with a space -- the only reason to quote it -- hit one or the
    other, and the guard silently failed to spawn anything.
    """
    monkeypatch.setenv("KAZMA_GUARD_CMD", r'"C:\Program Files\py.exe" "C:\a b\serve.py"')
    cmd = guard.build_command()
    assert cmd == [r"C:\Program Files\py.exe", r"C:\a b\serve.py"]
    assert not any(c.startswith('"') for c in cmd), "quotes must be stripped"
    assert all("\\" in c for c in cmd), "backslashes must survive"


def test_json_list_command_is_unambiguous(monkeypatch):
    # Build the value with json.dumps rather than hand-escaping. A bare
    # backslash is not a legal JSON escape, and getting that wrong is how
    # the first version of this test "failed" against correct code.
    want = [r"C:\Program Files\py.exe", "serve.py"]
    monkeypatch.setenv("KAZMA_GUARD_CMD", json.dumps(want))
    assert guard.build_command() == want


def test_default_command_is_serve_py(monkeypatch):
    monkeypatch.delenv("KAZMA_GUARD_CMD", raising=False)
    assert guard.build_command()[-1] == "serve.py"


# -- the grandchild that outlived its parent (live, 2026-08-28 21:27) --


def test_reap_orphan_misses_a_grandchild_and_clear_stale_port_covers_it(
        monkeypatch, tmp_path):
    """The exact live failure, in one test.

    A deliberate restart killed the recorded child (76408). Its uvicorn
    grandchild (4160) survived, kept port 9090, and kept serving the OLD
    build. reap_orphan saw a dead recorded PID and returned -- correct by
    its own contract and useless here. clear_stale_port is what closes it.
    """
    state = tmp_path / "guard.state.json"
    monkeypatch.setenv("KAZMA_GUARD_STATE", str(state))
    state.write_text(json.dumps({"child_pid": 76408}), encoding="utf-8")
    monkeypatch.setattr(guard, "_pid_alive", lambda pid: False)  # parent dead

    killed = []
    monkeypatch.setattr(guard.subprocess, "run",
                        lambda cmd, **kw: killed.append(cmd))
    guard.reap_orphan(guard.GuardLog(tmp_path / "g.log"))
    assert not killed, "reap_orphan cannot see a PID it never recorded"

    # The grandchild still holds the port.
    monkeypatch.setattr(guard, "_port_holder_pid", lambda port: 4160)
    reaped = []
    monkeypatch.setattr(guard, "reap_port_holder",
                        lambda url, log: reaped.append(url) or True)
    assert guard.clear_stale_port("http://127.0.0.1:9090/health/ready",
                                  guard.GuardLog(tmp_path / "g.log"))
    assert reaped, "the surviving grandchild must be cleared before spawning"


def test_clear_stale_port_is_a_noop_when_the_port_is_free(monkeypatch, tmp_path):
    """The overwhelmingly common case: one netstat, nothing killed."""
    monkeypatch.setattr(guard, "_port_holder_pid", lambda port: 0)
    reaped = []
    monkeypatch.setattr(guard, "reap_port_holder",
                        lambda url, log: reaped.append(url) or True)
    assert not guard.clear_stale_port("http://127.0.0.1:9090/health/ready",
                                      guard.GuardLog(tmp_path / "g.log"))
    assert not reaped, "a free port must not trigger a kill"


def test_the_port_is_cleared_before_the_spawn_not_after():
    """Ordering is the whole fix.

    Detecting the squatter after spawning still recovers -- that is what
    happened live -- but it costs a discarded child and a 30s backoff, and
    it tells the operator "never became healthy" during a clean deploy.
    """
    import inspect

    src = inspect.getsource(guard.Guard.run)
    assert "clear_stale_port" in src, "the loop must clear the port itself"
    assert src.index("clear_stale_port") < src.index("spawn(self.cmd"), (
        "clearing must precede the spawn, or it is the slow path again"
    )


def test_the_foreign_server_check_survives_as_the_backstop():
    """clear_stale_port cannot see a server that binds DURING our boot."""
    import inspect

    src = inspect.getsource(guard.Guard._wait_ready)
    assert "foreign_server_holds_port" in src


def _capture_posts(monkeypatch):
    sent: list[str] = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout=10):
        from urllib.parse import parse_qs

        sent.append(parse_qs(req.data.decode())["text"][0])
        return _Resp()

    monkeypatch.setattr(guard.urllib.request, "urlopen", urlopen)
    return sent


def test_a_page_the_guard_cannot_send_is_held_then_sent_delayed(monkeypatch, tmp_path):
    """2026-10-17: a Windows reboot started the guard while Postgres was
    starting; its credentials live there, and three "never became healthy"
    pages were dropped ("notify.skipped: not configured"). They are held and
    sent, marked delayed, once the guard can page."""
    _clear_notifier_env(monkeypatch)
    answers = [("", ""), ("tok", "chat")]
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: answers.pop(0))
    sent = _capture_posts(monkeypatch)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    n.send("Kazma stopped: never became healthy")
    assert sent == []
    n._looked_up_at -= guard._NOTIFY_RELOOKUP_S + 1  # the database is back
    n.flush_held()
    assert len(sent) == 1 and sent[0].startswith("⏳ Delayed") and "never became healthy" in sent[0]
    n.send("Kazma is healthy again")
    assert sent[1] == "Kazma is healthy again", "a held page goes once"


def test_held_pages_go_before_the_next_page(monkeypatch, tmp_path):
    _clear_notifier_env(monkeypatch)
    answers = [("", ""), ("tok", "chat")]
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: answers.pop(0))
    sent = _capture_posts(monkeypatch)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    n.send("first")
    n._looked_up_at -= guard._NOTIFY_RELOOKUP_S + 1
    n.send("second")
    assert [s.split("\n")[-1] for s in sent] == ["first", "second"]


def test_kazma_ready_sends_the_held_pages_at_once(monkeypatch, tmp_path):
    """2026-10-29, after four Windows Update reboots: Kazma was ready at
    11:19 UTC, and so was its settings database, but the held pages went
    out at 11:27, when the 10-minute lookup limit next allowed. A ready
    server proves the database answers: the guard looks again then."""
    _clear_notifier_env(monkeypatch)
    answers = [("", ""), ("tok", "chat")]
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: answers.pop(0))
    sent = _capture_posts(monkeypatch)
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    n.send("Kazma stopped: never became healthy")
    n.flush_held()
    assert sent == [], "negative control: inside the rate limit nothing is looked up again"
    n.retry_lookup()
    n.flush_held()
    assert len(sent) == 1 and sent[0].startswith("⏳ Delayed")


def test_the_guard_retries_the_lookup_before_the_recovery_card():
    """In the run loop, a ready child is followed by the lookup retry and
    the held pages, then the recovery card -- so the pages arrive in order."""
    import inspect

    source = inspect.getsource(guard.Guard.run)
    ready = source.index("if self._wait_ready(spawned_at):")
    retry, flush = source.index("self.notify.retry_lookup()", ready), source.index("self.notify.flush_held()", ready)
    assert ready < retry < flush < source.index("self.notify_recovered()", ready)


def test_the_hold_is_bounded(monkeypatch, tmp_path):
    _clear_notifier_env(monkeypatch)
    monkeypatch.setattr(guard.Notifier, "_from_config_store", lambda self: ("", ""))
    n = guard.Notifier(guard.GuardLog(tmp_path / "g.log"))
    for i in range(guard._NOTIFY_HELD_MAX + 5):
        n.send(f"page {i}")
    assert len(n._held) == guard._NOTIFY_HELD_MAX and n._held[0][1] == "page 5"
