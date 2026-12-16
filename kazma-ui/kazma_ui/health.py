"""Health check endpoints for Kazma.

Provides /health/live and /health/ready endpoints for Kubernetes
liveness/readiness probes.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from kazma_core.diagnostic_scope import read_only_diagnostic
from kazma_core.spaces.row_work import install_statements

logger = logging.getLogger(__name__)

__all__ = [
    "check_agent_runner",
    "check_config_store",
    "check_model_registry",
    "check_swarm_engine",
    "get_build_info",
    "router",
]

router = APIRouter(tags=["health"])

# Resolved once at import (process start): which git commit + when. This is
# what ends the "did the restart actually pick the fix up?" loop — the UI
# footer and /health/live both surface it (2026-08-26 restart-mid-turn
# incident: fixes were on disk but the process predating them ran the turn).
_BUILD_INFO: dict[str, Any] = {"commit": "unknown", "started_at": time.time()}
try:
    from pathlib import Path as _Path

    _repo_root = _Path(__file__).resolve().parents[2]
    _git_out = subprocess.run(
        ["git", "-C", str(_repo_root), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    _commit = (_git_out.stdout or "").strip()
    if _commit:
        _BUILD_INFO["commit"] = _commit
except Exception:
    logger.debug("[Health] build commit probe failed", exc_info=True)


def get_build_info() -> dict[str, Any]:
    """Running build identity: git commit (short) + process start time."""
    return dict(_BUILD_INFO)


def _check_failure(what: str, exc: BaseException) -> str:
    """The ``error`` a health answer shows for a failed check (FA-131).

    The probes answer without sign-in, so they never carry the exception's
    text -- a DSN's host, a path, a key in a URL. They carry its type and
    :func:`~kazma_core.errors.safe_error`'s stable code and reference, and the
    exception is logged under that reference.
    """
    from kazma_core.db import availability
    from kazma_core.errors import safe_error

    info = safe_error(exc, log=False)
    # While the database is away the outage is said once, by
    # db.availability; every probe's failed check repeating it at ERROR is
    # what filled the log on 2026-11-04 (plan A3).
    level = logging.DEBUG if availability.is_away() or availability.is_outage(exc) else logging.ERROR
    logger.log(level, "%s (ref: %s): %s: %s", what, info.ref, type(exc).__name__, exc)
    return f"{type(exc).__name__}: {info}"


def check_config_store() -> dict[str, Any]:
    """Check ConfigStore connectivity AND durability.

    A read works equally well against the in-memory fallback, so the old
    check passed while every settings save silently went to RAM (live
    2026-09-04: hours of 200-OK saves, none persisted). Volatile store =
    failed readiness — that is the honest signal.
    """
    try:
        from kazma_core.config_store import get_config_store, is_config_store_volatile

        store = get_config_store()
        if is_config_store_volatile():
            return {
                "status": "failed",
                "component": "config_store",
                "error": (
                    "settings store is the VOLATILE in-memory fallback — "
                    "writes are refused; restore the configured database and restart"
                ),
                # The fallback is for the life of the process: a boot while
                # the database was away stays volatile after it is back. The
                # guard rides out a dependency outage but must restart this.
                "restart_required": True,
            }
        # Durability first: a readable temporary store is not healthy.
        _ = store.get("health.check", "ok")
        return {"status": "ok", "component": "config_store"}
    except Exception as e:
        err = _check_failure("ConfigStore health check failed", e)
        return {"status": "failed", "component": "config_store", "error": err}


def check_swarm_engine() -> dict[str, Any]:
    """Check SwarmEngine availability."""
    try:
        from kazma_core.swarm import get_swarm_engine
        engine = get_swarm_engine()
        if engine is None:
            return {"status": "not_initialized", "component": "swarm_engine"}
        # Public API only (no private _workers access)
        workers = engine.list_workers() if hasattr(engine, "list_workers") else []
        return {"status": "ok", "component": "swarm_engine", "workers": len(workers)}
    except Exception as e:
        logger.error("SwarmEngine health check failed: %s", e)
        return {"status": "failed", "component": "swarm_engine", "error": "check failed"}


def check_model_registry() -> dict[str, Any]:
    """Check ModelRegistry availability and surface the active profile."""
    try:
        from kazma_core.model_registry import get_model_registry
        registry = get_model_registry()
        if registry is None:
            return {"status": "not_initialized", "component": "model_registry"}
        providers = registry.list_providers() if hasattr(registry, "list_providers") else []
        profile: dict[str, Any] = {}
        try:
            profile = registry.get_active_profile() or {}
        except Exception:
            profile = {}
        return {
            "status": "ok",
            "component": "model_registry",
            "providers": len(providers),
            "active_model": str(profile.get("model") or ""),
            "active_provider": str(profile.get("provider") or ""),
        }
    except Exception as e:
        logger.error("ModelRegistry health check failed: %s", e)
        return {"status": "failed", "component": "model_registry", "error": "check failed"}


def check_mcp() -> dict[str, Any]:
    """Connected vs failed MCP servers.

    MCP failed to connect 60 times in the eight days the audit covered, and
    no health endpoint reported it. Tools silently vanish from the agent's
    repertoire and it keeps planning around capabilities it no longer has,
    so a partial outage is ``degraded`` -- visible -- rather than ok.
    """
    try:
        from kazma_core.mcp import get_active_mcp_manager

        manager = get_active_mcp_manager()
        if manager is None:
            return {"status": "not_initialized", "component": "mcp"}
        errors = dict(getattr(manager, "connection_errors", {}) or {})
        tools = 0
        try:
            listed = manager.list_tools() if hasattr(manager, "list_tools") else []
            tools = len(listed or [])
        except Exception:
            tools = 0
        if errors:
            return {
                "status": "degraded",
                "component": "mcp",
                "failed_servers": sorted(errors)[:10],
                "failed": len(errors),
                "tools": tools,
            }
        return {"status": "ok", "component": "mcp", "tools": tools}
    except Exception as e:
        logger.error("MCP health check failed: %s", e)
        return {"status": "failed", "component": "mcp", "error": "check failed"}


def check_cron() -> dict[str, Any]:
    """Is the scheduler's poll loop alive, by its heartbeat?

    A stopped scheduler is indistinguishable from "no jobs due" without
    this: scheduled work simply never fires and nothing says so. It read the
    ``_running`` flag, which stays True after the poll task dies, so a dead
    loop read "ok" (Scheduled audit SCH-E11). Now the poll task must be alive
    and its last pass no older than two intervals (plus a margin):
    ``degraded`` otherwise, naming why.
    """
    try:
        from kazma_core.cron.scheduler import get_cron_scheduler

        sched = get_cron_scheduler()
        if sched is None:
            return {"status": "not_initialized", "component": "cron"}
        live = sched.liveness() if hasattr(sched, "liveness") else {
            "state": "ok" if getattr(sched, "_running", False) else "stopped"}
        state = live.get("state")
        status = {"ok": "ok", "starting": "ok", "stopped": "stopped"}.get(str(state), "degraded")
        out = {"status": status, "component": "cron", "running": state in ("ok", "starting"), **live}
        if status == "degraded":
            out["error"] = ("the poll loop is not running" if state == "dead"
                            else "the poll loop has not run within two intervals")
        return out
    except Exception as e:
        logger.error("Cron health check failed: %s", e)
        return {"status": "failed", "component": "cron", "error": "check failed"}


def check_schedulers() -> dict[str, Any]:
    """Both schedulers in one check, because Kazma has two by design.

    ``CronScheduler`` wakes the agent with a PROMPT at time T; the X fire
    loop publishes a fixed PAYLOAD at time T. They are not duplicates -- one
    is non-deterministic and costs LLM tokens, the other is deterministic and
    costs nothing -- but a partial outage of either is invisible without
    this, and "scheduled work silently stopped" is the failure mode that
    started this project.

    Lateness is not a fault here: cron fires a job that is late by less than
    its catch-up window (a reload, a slow poll) and records one later than
    that as missed, with a notice to its chat; the X loop holds a post more
    than five minutes late for review, never catching it up (Scheduled audit
    SCH-E06). A dead or stale cron poll loop is a fault (SCH-E11).
    """
    out: dict[str, Any] = {"status": "ok", "component": "schedulers"}
    problems: list[str] = []

    try:
        cron = check_cron()
        out["cron"] = {"ok": "running", "stopped": "stopped",
                       "not_initialized": "not_initialized"}.get(cron["status"], cron.get("state", "error"))
        if cron["status"] == "stopped":
            problems.append("cron scheduler stopped")
        elif cron["status"] not in ("ok", "not_initialized"):
            problems.append("cron " + str(cron.get("error") or "check failed"))
    except Exception:
        out["cron"] = "error"
        problems.append("cron check failed")

    try:
        from kazma_core.x_api.scheduled_fire import get_scheduled_x_task

        task = get_scheduled_x_task()
        if task is None:
            out["x_posts"] = "not_started"
        elif task.done():
            # A finished fire loop is silent, permanent, and looks identical
            # to "nothing scheduled" from outside.
            out["x_posts"] = "stopped"
            problems.append("X fire loop is no longer running")
        else:
            out["x_posts"] = "running"
    except Exception:
        out["x_posts"] = "unavailable"

    if problems:
        out["status"] = "degraded"
        out["problems"] = problems
    return out


def _check_knowledge_vectors() -> dict[str, Any]:
    """Knowledge Library meaning search, from the last repair pass (Knowledge
    audit KB-E11): a vector store down for two months once showed nowhere.
    Reads no store; never critical (a library still answers by keyword)."""
    try:
        from kazma_core.stores.knowledge_index import vector_readiness

        return vector_readiness()
    except Exception:
        logger.warning("Knowledge vectors health check failed", exc_info=True)
        return {"status": "failed", "component": "knowledge_vectors", "error": "check failed"}


#: What the owner does when the provider check needs setup.
_PROVIDER_SETUP = "Settings -> Providers: add the provider's API key, or choose a local model"


def check_llm_provider() -> dict[str, Any]:
    """Is an LLM provider configured with usable credentials?

    Deliberately does NOT call the provider: a health endpoint that bills
    money and takes seconds gets polled less, or not at all. This reports
    configuration, which is what actually breaks -- a missing key after an
    edit, or a profile pointing at nothing.
    """
    try:
        from kazma_core.model_registry import get_model_registry

        registry = get_model_registry()
        if registry is None:
            return {"status": "not_initialized", "component": "llm_provider"}
        profile = registry.get_active_profile() or {}
        model = str(profile.get("model") or "")
        base_url = str(profile.get("base_url") or "")
        key = str(profile.get("api_key") or "")
        needs_key = base_url.startswith("http") and "localhost" not in base_url             and "127.0.0.1" not in base_url
        # needs_setup: only the owner can fix it (a restart cannot add a key).
        # The guard reads it from /health/ready and does not restart for it:
        # on the drill VM (2026-11-06) a fresh install with no key was
        # restarted every 15 minutes while its owner tried to set it up.
        if not model:
            return {"status": "degraded", "component": "llm_provider",
                    "error": "no active model", "needs_setup": _PROVIDER_SETUP}
        if needs_key and key in ("", "not-needed"):
            return {"status": "degraded", "component": "llm_provider",
                    "model": model, "error": "no API key for a remote provider",
                    "needs_setup": _PROVIDER_SETUP}
        return {"status": "ok", "component": "llm_provider", "model": model}
    except Exception as e:
        logger.error("LLM provider health check failed: %s", e)
        return {"status": "failed", "component": "llm_provider",
                "error": "check failed"}


def check_agent_runner() -> dict[str, Any]:
    """Check AgentRunner availability (structural — module + class importable).

    ``KazmaAgent`` is constructed on-demand per chat turn (not held as a
    process singleton), so this verifies the ``agent_runner`` module and
    ``KazmaAgent`` class import cleanly and that ``get_streaming_graph`` is
    present. A failure here means the chat subsystem cannot build its graph.
    """
    try:
        from kazma_core.agent_runner import KazmaAgent

        # get_streaming_graph is the per-request entry the SSE chat path uses.
        if not hasattr(KazmaAgent, "get_streaming_graph"):
            return {
                "status": "degraded",
                "component": "agent_runner",
                "error": "KazmaAgent.get_streaming_graph missing",
            }
        return {"status": "ok", "component": "agent_runner"}
    except Exception as e:
        err = _check_failure("AgentRunner health check failed", e)
        return {"status": "failed", "component": "agent_runner", "error": err}


def check_database() -> dict[str, Any]:
    """Check configured DB backend (SQLite always ok; Postgres must ping)."""
    try:
        from kazma_core.db.backend import get_backend, is_postgres

        backend = get_backend().value
        if not is_postgres():
            return {"status": "ok", "component": "database", "backend": backend}
        from kazma_core.db.postgres_pool import get_postgres_pool

        pool = get_postgres_pool()
        if pool is None:
            return {
                "status": "failed",
                "component": "database",
                "backend": backend,
                "error": "pool unavailable",
            }
        with install_statements("a ping: whether the database answers"):
            row = pool.execute_one("SELECT 1 AS ok")
        if not row:
            return {
                "status": "failed",
                "component": "database",
                "backend": backend,
                "error": "ping empty",
            }
        return {"status": "ok", "component": "database", "backend": backend}
    except Exception as e:
        err = _check_failure("Database health check failed", e)
        return {"status": "failed", "component": "database", "error": err}


@router.get("/health/live")
async def liveness():
    """Liveness probe - returns 200 if process is alive.
    
    This endpoint should never fail - it only checks that the
    Python process is running and can respond to HTTP requests.
    Used by multi-replica load balancers / Kubernetes.
    """
    with read_only_diagnostic("/health/live"):
        return {"status": "alive", "timestamp": time.time(), "build": get_build_info()}


@router.get("/api/build")
def signed_in_build() -> dict[str, Any]:
    """The build the server runs, for a signed-in page.

    The sidebar's build watch compares it with the build that drew the page
    and offers a Refresh after a deploy. It read ``/health/live``, which the
    access gate in front of the public address answers itself (403, live
    11 Dec 2026), so the notice never came through the tunnel. A page reaches
    this route with the same sign-in as every other; ``/health/live`` stays
    the local probes'. No I/O: a plain ``def``."""
    build = get_build_info()
    return {"commit": str(build.get("commit") or ""), "started_at": build.get("started_at")}


def _is_local_client(host: str) -> bool:
    from kazma_core.security.peer_integrity import loopback_peer

    return loopback_peer(host)


@router.get("/health/activity")
async def activity(request: Request):
    """What a restart would interrupt right now -- for callers on THIS machine.

    ``kazma_guard.py --reload --when-idle`` waits here until no turn is
    running: a reload mid-turn drops the reply in flight, and once cost a
    finished answer that existed only in memory. Counts only -- no thread ids,
    no content -- and only to a local caller: behind a tunnel or proxy the
    resolved client is the visitor (auth.client_address), and whether
    someone is mid-turn is not a visitor's business. A pending approval is
    reported but is not "busy": a paused turn is in the checkpoint and its
    card survives a restart.
    """
    import sqlite3

    with read_only_diagnostic("/health/activity"):
        from kazma_ui.auth import client_address

        if not _is_local_client(client_address(request)):
            return JSONResponse({"detail": "local callers only"}, status_code=403)
        from kazma_ui.active_turns import running_turn_count

        running = running_turn_count()
        # A scheduled fire in flight is work a reload would interrupt too
        # (Scheduled audit SCH-E04): --when-idle waits for it.
        fires = 0
        try:
            from kazma_core.cron.scheduler import get_cron_scheduler

            sched = get_cron_scheduler()
            fires = int(sched.active_fire_count()) if sched is not None and hasattr(sched, "active_fire_count") else 0
        except (ImportError, AttributeError, TypeError, ValueError):
            logger.debug("[health] cron fires unreadable", exc_info=True)
        pending: int | None
        try:
            from kazma_core.safety.hitl_gates import pending_gates_async

            pending = len(await pending_gates_async())
        except (ImportError, OSError, RuntimeError, sqlite3.Error):
            logger.debug("[health] pending approvals unreadable", exc_info=True)
            pending = None
        return {"active_turns": running, "active_fires": fires, "pending_approvals": pending,
                "idle": running == 0 and fires == 0}


# Every /health route runs inside read_only_diagnostic: a probe that writes
# can change -- or destroy -- what it is probing (kazma_core.diagnostic_scope).
# tests/test_diagnostics_are_read_only.py enforces it for each route here.


@router.get("/health/ready")
async def readiness(request: Request):
    """Readiness probe; the checks are in :func:`_readiness`."""
    with read_only_diagnostic("/health/ready"):
        runtime = getattr(request.app.state, "kazma_runtime", None)
        configured = (getattr(getattr(runtime, "config", None), "raw", {}) or {}).get("health", {})
        required = configured.get("required_capabilities", []) if isinstance(configured, dict) else ["invalid_health_configuration"]
        import json

        from kazma_ui.auth import _arrived_through_a_proxy, client_address

        result = await _readiness(runtime=runtime, required=required)
        if not _arrived_through_a_proxy(request) and _is_local_client(client_address(request)):
            return result
        return JSONResponse({"status": json.loads(result.body)["status"]}, status_code=result.status_code)


#: The thread each component's check is running in, while it runs (FA-259).
#: A thread cannot be cancelled: a check past its cap keeps running, and
#: every later probe used to start another beside it. During a database
#: outage each probe left ten to twelve threads waiting on the pool, the
#: shared worker threads filled, and the probe itself could not answer. One
#: check per component at a time: a probe that finds one still running waits
#: for that one, up to its own cap.
_running_checks: dict[str, asyncio.Future[Any]] = {}


async def _offloaded_check(check: Any, component: str, timeout_s: float, *,
                           key: str = "", awaits: bool = False) -> dict[str, Any]:
    """Run a check that can reach a database or the network off the loop, capped.

    The guard probes readiness every 30s, and a probe that blocks the loop
    freezes every stream while it waits -- then fails, and gets Kazma killed.
    Timing out is an answer: the component did not respond in time.

    *key* names the check in :data:`_running_checks` where another probe has a
    component of the same name; *awaits* is a check that offloads its own work.
    """
    loop = asyncio.get_running_loop()
    key = key or component
    running = _running_checks.get(key)
    if running is None or running.done() or running.get_loop() is not loop:
        running = asyncio.ensure_future(check() if awaits else asyncio.to_thread(check))
        running.add_done_callback(_retrieve_check)
        _running_checks[key] = running
    done, _ = await asyncio.wait({running}, timeout=timeout_s)
    if running in done:
        return running.result()
    return {
        "status": "failed",
        "component": component,
        "error": f"timed out ({timeout_s:.0f}s)",
    }


def _retrieve_check(task: asyncio.Future[Any]) -> None:
    """Read a check's outcome so one nobody awaited is never reported unretrieved."""
    if not task.cancelled():
        task.exception()


def _check_chat_runtime(runtime: Any) -> dict[str, Any]:
    """Inspect the running graph and saver; imports alone cannot prove readiness."""
    graph = (getattr(runtime, "_graph_holder", {}) or {}).get("graph")
    checkpointer = getattr(runtime, "_checkpointer", None)
    checkpoint_bound = checkpointer is not None and getattr(graph, "checkpointer", None) is checkpointer
    ready = graph is not None and checkpoint_bound
    return {"status": "ok" if ready else "not_initialized", "component": "chat_runtime",
            "graph_ready": graph is not None, "checkpointer_ready": checkpointer is not None,
            "checkpoint_bound": checkpoint_bound}


def _check_temporal_runtime() -> dict[str, Any]:
    """Inspect the existing worker; never construct a worker during a probe."""
    from kazma_core.swarm import durable

    running, problem = durable.durable_ready()
    out: dict[str, Any] = {"status": "ok" if running else "not_initialized", "component": "temporal"}
    if not running:
        out["detail"] = problem
    return out


#: How long a Docker daemon that answered stays trusted while a later probe
#: only times out. ``docker info`` on Docker Desktop takes seconds when the
#: machine is busy: on 2026-10-15 three slow answers in a row (2 s limit)
#: made readiness 503 for 90 s and paged the owner over a daemon that was
#: running. A daemon that answers with an error fails at once; one that has
#: not answered for this long fails too.
_DOCKER_SLOW_GRACE_S = 300.0
_docker_answered_at: float | None = None
# Whether the Docker outage was said: once at WARNING while it lasts, then
# DEBUG; once at INFO when the daemon answers again. Every probe said it --
# 4,666 WARNING lines in the five hours of 2026-11-12's outage.
_docker_down_said = False


def _say_docker_down(message: str, *args: Any, exc_info: bool = False) -> None:
    global _docker_down_said
    if _docker_down_said:
        logger.debug(message, *args, exc_info=exc_info)
        return
    _docker_down_said = True
    logger.warning(message + " (said once until it answers)", *args, exc_info=exc_info)


def _say_docker_answers(label: str = "the Docker daemon") -> None:
    global _docker_down_said
    if _docker_down_said:
        _docker_down_said = False
        logger.info("[Health] %s answers again", label)


def _check_code_execution() -> dict[str, Any]:
    """Check the local jail daemon without running code or pulling an image.

    A Docker-backed answer names the engine it probed (``engine``: ``kazma``,
    ``desktop``, ``system``, ``other``; ``docker_cli.engine_in_force``), and
    a failure says it in its ``error``: "Kazma's container engine does not
    answer" and "Docker Desktop does not answer" call for different steps
    (the guard brings the first back by itself; the second waits for a
    sign-in), and the guard's page and ``--status`` quote the error.
    """
    global _docker_answered_at
    from kazma_core.docker_cli import engine_in_force, engine_label
    from kazma_core.safety.deployment_policy import container_required
    from kazma_core.sandbox.e2b import e2b_available
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.tools import code_exec

    if not container_required() and e2b_available():
        return {"status": "ok", "component": "code_execution", "backend": "e2b",
                "check_mode": "sdk_and_credentials_present", "remote_service_verified": False}
    if not code_exec.local_exec_forbidden():
        return {"status": "ok", "component": "code_execution", "backend": "trusted_host",
                "isolated": False}
    # The child's environment is tool_child_env's (no secret reaches docker),
    # with the route's own entries on top (WSL_UTF8 on the wsl.exe route, so
    # its messages are UTF-8 and not UTF-16: review L-3, 2026-11-27).
    docker = code_exec._docker_command(["info", "--format", "{{.ServerVersion}}"], env=tool_child_env())
    # Read after the lookup: its first call in a process pins the chosen
    # engine (docker_cli.find_docker_cli, through docker_cli.docker_command).
    engine = engine_in_force()
    label = engine_label()

    # A Docker engine that is not installed, not running or not answering
    # waits for something outside Kazma: no restart of Kazma brings it back
    # (``waits_for``; the guard keeps Kazma up). After a Windows update
    # restart on 2026-11-12 nobody was signed in to start Docker Desktop, and
    # the guard restarted a Kazma that served chat 18 times in six hours.
    def waiting(problem: str) -> dict[str, Any]:
        return {"status": "failed", "component": "code_execution",
                "error": f"No available isolated execution backend: {label} {problem}",
                "waits_for": "docker", "engine": engine}

    if docker is None:
        return waiting("has no docker CLI on this machine")
    if code_exec.use_docker_jail():
        try:
            probe = subprocess.run(docker.argv, capture_output=True, text=True, timeout=2,
                                   env=tool_child_env(docker.env))
            if probe.returncode == 0 and probe.stdout.strip():
                _docker_answered_at = time.monotonic()
                _say_docker_answers(label)
                return {"status": "ok", "component": "code_execution", "backend": "docker",
                        "check_mode": "daemon_only", "image_verified": False, "engine": engine}
            _docker_answered_at = None  # it answered: not running
            _say_docker_down("[Health] %s is not running (docker info exit %s): %s",
                             label, probe.returncode, (probe.stderr or "").strip()[:200])
            return waiting("is not running")
        except subprocess.TimeoutExpired:
            seen = _docker_answered_at
            if seen is not None and time.monotonic() - seen < _DOCKER_SLOW_GRACE_S:
                logger.info("[Health] docker info is slow (over 2 s); %s answered %.0f s ago",
                            label, time.monotonic() - seen)
                return {"status": "ok", "component": "code_execution", "backend": "docker",
                        "check_mode": "daemon_recently_answered", "probe": "slow",
                        "image_verified": False, "engine": engine}
            _say_docker_down("[Health] code execution daemon probe failed: %s did not answer "
                             "docker info in 2 s, nor in the last %.0f s", label, _DOCKER_SLOW_GRACE_S)
        except OSError:
            _docker_answered_at = None
            _say_docker_down("[Health] code execution daemon probe failed (%s)", label, exc_info=True)
        return waiting("does not answer")
    return {"status": "failed", "component": "code_execution",
            "error": "No available isolated execution backend"}


async def _readiness(*, runtime: Any = None, required: Any = None):
    """Readiness probe - returns 200 if all critical dependencies are healthy.
    
    Checks:
    - ConfigStore
    - Database backend (Postgres ping when configured)
    - SwarmEngine (if enabled)
    - ModelRegistry
    - AgentRunner
    
    Returns 200 if ready, 503 if critical dependency failed
    (so LB / multi-replica can stop routing traffic).
    """
    # Every check off the loop, capped, and all at once. Off the loop: live
    # stall-20260831-181156.txt shows the Postgres ping blocking the loop in
    # ``psycopg_pool.getconn`` until the guard killed the child, and the
    # ConfigStore and model-registry checks are database reads on a
    # Postgres install too (stall-20260915-064232; on 2026-09-28 "ModelRegistry
    # health check failed: couldn't get a connection after 5.00 sec", on the
    # loop). All at once: one after another they could take 16 s while
    # Postgres was away -- past the guard's 10 s probe -- and a probe that
    # times out reads as a dead Kazma. Together they answer within the
    # longest cap. The mcp / cron / schedulers checks are the components that
    # failed in production invisibly (audit 2026-08-28); resolving the active
    # provider can read settings and probe the machine for a GCP project
    # (stall-20260922-231218: 15 s on the loop).
    plan = (
        ("config_store", check_config_store, 3.0),
        ("database", check_database, 3.0),
        ("swarm_engine", check_swarm_engine, 3.0),
        ("model_registry", check_model_registry, 3.0),
        ("agent_runner", check_agent_runner, 3.0),
        ("mcp", check_mcp, 3.0),
        ("cron", check_cron, 3.0),
        ("schedulers", check_schedulers, 3.0),
        ("llm_provider", check_llm_provider, 5.0),
        ("knowledge_vectors", _check_knowledge_vectors, 3.0),
    )
    if runtime is not None:
        plan += (("chat_runtime", lambda: _check_chat_runtime(runtime), 3.0),)
    from kazma_core.swarm.durable import durable_required

    temporal_required = durable_required()
    from kazma_core.safety.deployment_policy import container_required, policy_read_failures

    policy_error = False
    try:
        strict_container = await asyncio.wait_for(asyncio.to_thread(container_required), timeout=2)
    except policy_read_failures():
        strict_container = False
        policy_error = True
    if temporal_required or (isinstance(required, (list, tuple)) and "temporal" in required):
        plan += (("temporal", _check_temporal_runtime, 3.0),)
    if strict_container or (isinstance(required, (list, tuple)) and "code_execution" in required):
        plan += (("code_execution", _check_code_execution, 3.0),)
    results = await asyncio.gather(
        *(_offloaded_check(check, name, cap) for name, check, cap in plan),
        # One check that raises fails itself, never the whole probe.
        return_exceptions=True,
    )
    checks = {}
    for (name, _check, _cap), result in zip(plan, results):
        if isinstance(result, BaseException):
            logger.error("%s health check raised", name, exc_info=result)
            result = {"status": "failed", "component": name, "error": "check failed"}
        checks[name] = result
    
    # The minimum admits chat only when its graph and durable saver are ready.
    critical = {"config_store", "database", "model_registry", "agent_runner", "llm_provider"}
    if runtime is not None:
        critical.add("chat_runtime")
    if temporal_required:
        critical.add("temporal")
    if strict_container:
        critical.add("code_execution")
    if policy_error:
        critical.add("execution_policy")
        checks["execution_policy"] = {"status": "failed", "error": "Execution policy unavailable"}
    if isinstance(required, (list, tuple)):
        critical.update(str(name) for name in required)
    elif required is not None:
        critical.add("invalid_required_capabilities_configuration")
    critical_failed = [
        name
        for name, check in checks.items()
        if name in critical and check.get("status") != "ok"
    ]
    critical_failed.extend(sorted(critical - checks.keys()))
    failed = [name for name, check in checks.items() if check.get("status") == "failed"]
    not_initialized = [name for name, check in checks.items() if check.get("status") == "not_initialized"]
    
    if critical_failed:
        overall_status = "not_ready"
        http_status = 503
    elif failed or any(c.get("status") in ("degraded", "stopped") for c in checks.values()):
        overall_status = "degraded"
        http_status = 200  # non-critical failure still accepts traffic
    elif not_initialized:
        overall_status = "starting"
        http_status = 200
    else:
        overall_status = "ready"
        http_status = 200
    
    response = {
        "status": overall_status,
        "timestamp": time.time(),
        "checks": checks,
        "required_capabilities": sorted(critical),
        "unavailable_capabilities": critical_failed,
    }
    # The database's availability as the process sees it (plan A3): away
    # since when, why, and whether the owner was already paged -- the guard
    # reads it so it does not page the same outage a second time.
    from kazma_core.db import availability

    response["database_availability"] = availability.snapshot()
    # A failure that only a restart can clear (the volatile settings store):
    # the guard restarts on it instead of riding it out as an outage.
    if any(c.get("restart_required") for c in checks.values() if isinstance(c, dict)):
        response["restart_required"] = True
    # Its opposite: every required check that fails waits for the owner (a
    # provider key). Kazma is up and its pages serve; the guard does not
    # restart it, and says once what to set up.
    setup = {name: str(checks[name].get("needs_setup"))
             for name in critical_failed
             if isinstance(checks.get(name), dict) and checks[name].get("needs_setup")}
    if critical_failed and len(setup) == len(critical_failed):
        response["needs_setup"] = sorted(setup)
        response["setup"] = setup
    # And: every required check that fails waits for the owner or for
    # something outside Kazma (``waits_for``: the Docker engine). Kazma is up
    # and serves what does not need it; the guard keeps it up and does not
    # restart it, which cannot bring the dependency back.
    waits = {name: str(checks[name].get("waits_for"))
             for name in critical_failed
             if isinstance(checks.get(name), dict) and checks[name].get("waits_for")}
    if waits and len(waits) + len(setup) == len(critical_failed) and not response.get("restart_required"):
        response["waits_for"] = waits

    return JSONResponse(content=response, status_code=http_status)


@router.get("/health/details")
def health_details():
    """Detailed health information for debugging.

    A plain ``def`` (threadpooled): every check below is synchronous, and as
    ``async def`` with no await they all ran on the event loop (AGENTS §35).
    """
    with read_only_diagnostic("/health/details"):
        return _health_details()


def _health_details():
    checks = {}

    checks["config_store"] = check_config_store()
    checks["swarm_engine"] = check_swarm_engine()
    checks["model_registry"] = check_model_registry()
    checks["agent_runner"] = check_agent_runner()

    # Add system info
    import platform
    import sys

    active_model = str(checks.get("model_registry", {}).get("active_model") or "")
    active_provider = str(checks.get("model_registry", {}).get("active_provider") or "")

    llm_gateway: dict[str, Any] = {}
    try:
        from kazma_core.llm_gateway import gateway_status

        llm_gateway = gateway_status()
    except Exception as exc:
        logger.debug("[health] llm_gateway status skipped: %s", exc)
        llm_gateway = {"enabled": False, "error": type(exc).__name__}

    voice_duplex: dict[str, Any] = {}
    try:
        from kazma_core.voice.livekit import livekit_status

        voice_duplex = livekit_status()
    except Exception as exc:
        logger.debug("[health] voice duplex status skipped: %s", exc)
        voice_duplex = {"enabled": False, "mode": "turn_based"}

    response = {
        "timestamp": time.time(),
        "checks": checks,
        "active_model": active_model,
        "active_provider": active_provider,
        "llm_gateway": llm_gateway,
        "voice_duplex": voice_duplex,
        "system": {
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
        },
    }

    return response


# ── Deep canary (/health/deep) ─────────────────────────────────────────
#
# The structural checks above prove components EXIST; this canary proves
# they WORK by exercising one real roundtrip per critical path. It exists
# because this codebase's worst bugs were silent no-ops (a recall
# NameError swallowed for a day, dead buttons, write-only settings) —
# "quietly broken" must show up red somewhere.
#
# Bounded: the endpoint is open before sign-in, so however many ask, one run
# of the checks is in progress at a time (they all wait for it) and its answer
# is replayed for 30s. The cache alone did not bound it: it is filled when a
# run ends, and a burst before that started one run per request.

_DEEP_TTL_S = 30.0
#: A check past this is answered as failed; it keeps its one thread, and the
#: next run waits for that one (``_offloaded_check``).
_DEEP_CHECK_CAP_S = 25.0
_deep_cache: dict[str, Any] = {"ts": 0.0, "payload": None}
_deep_running: list[asyncio.Task[dict[str, Any]]] = []


_CANARY_KEY = "system.canary.config_roundtrip"


def _check_config_roundtrip() -> dict[str, Any]:
    """Write → read → delete one ConfigStore key (catches read-only / locked
    / corrupted-settings breakage the plain read check misses)."""
    t0 = time.perf_counter()
    key = _CANARY_KEY
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        store.set(key, "ping")
        value = store.get(key)
        store.delete(key)
        if value != "ping":
            return {
                "status": "failed",
                "component": "config_roundtrip",
                "error": f"roundtrip mismatch: {value!r}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        return {
            "status": "ok",
            "component": "config_roundtrip",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as e:
        err = _check_failure("[health.deep] config roundtrip failed", e)
        return {
            "status": "failed",
            "component": "config_roundtrip",
            "error": err,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }


async def _check_memory_recall() -> dict[str, Any]:
    """One REAL recall() roundtrip — the exact call the supervisor makes
    every turn (this is the check that would have caught the swallowed
    recall NameError)."""
    import asyncio

    t0 = time.perf_counter()
    try:
        from kazma_core.memory.recall import recall
        from kazma_core.spaces.row_work import statements_of
        from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope, spaces_enforced

        # The install's own canary, in a read-only scope: the owner's space,
        # never a member's (Spaces S1-02), whoever asks and with nobody asking.
        # Not enforced: nothing is bound, as before.
        with (bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID) if spaces_enforced()
              else statements_of(OWNER_SPACE_ID)):
            result = await asyncio.to_thread(
                recall,
                "health canary probe",
                limit=1,
                session_id="health-canary",
                tenant_id=OWNER_SPACE_ID,
                explain=False,
            )
        beliefs = getattr(result, "beliefs", None)
        episodes = getattr(result, "episodes", None)
        if getattr(result, "failed", False) is True:
            # Recall catches its own failures and reports them in
            # `degraded`: an empty result there is not a passing canary
            # (audit 2026-10-26 AUD-026).
            return {
                "status": "failed",
                "component": "memory_recall",
                "error": str(result.degraded)[:300],
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        return {
            "status": "ok",
            "component": "memory_recall",
            "beliefs": len(beliefs) if beliefs is not None else None,
            "episodes": len(episodes) if episodes is not None else None,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as e:
        err = _check_failure("[health.deep] memory recall failed", e)
        return {
            "status": "failed",
            "component": "memory_recall",
            "error": err,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }


def _check_workspace_binding() -> dict[str, Any]:
    """resolve_active_root() returns an existing directory (the §10A ladder
    the file tools gate on)."""
    t0 = time.perf_counter()
    try:
        from kazma_core.workspace.binding import resolve_active_root

        root = resolve_active_root()
        if not root or not root.exists():
            return {
                "status": "failed",
                "component": "workspace_binding",
                "error": f"resolved root missing: {root}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        return {
            "status": "ok",
            "component": "workspace_binding",
            "root_ok": True,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as e:
        err = _check_failure("[health.deep] workspace binding failed", e)
        return {
            "status": "failed",
            "component": "workspace_binding",
            "error": err,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }


def _check_research_stack() -> dict[str, Any]:
    """Reuse the research pipeline's own preflight (local-only — no network
    probe) so 'deep research quietly broken' is visible here too."""
    t0 = time.perf_counter()
    try:
        from kazma_core.tools.research_readiness import (
            format_readiness_message,
            research_readiness,
        )

        ready = research_readiness(probe_search=False)
        return {
            "status": "ok" if ready.get("ready") else "degraded",
            "component": "research_stack",
            "message": format_readiness_message(ready),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as e:
        err = _check_failure("[health.deep] research readiness failed", e)
        return {
            "status": "failed",
            "component": "research_stack",
            "error": err,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }


def _check_brain_imports() -> dict[str, Any]:
    """The crawl.py incident class: a dangling import breaks the brain at
    first USE, not at boot. Import the load-bearing entry points here."""
    t0 = time.perf_counter()
    try:
        import importlib

        gb = importlib.import_module("kazma_core.agent.graph_builder")
        ru = importlib.import_module("kazma_core.tools.read_url")
        wa = importlib.import_module("kazma_core.web_acquire")
        missing = [
            name
            for name, mod, attr in (
                ("build_supervisor_graph", gb, "build_supervisor_graph"),
                ("fetch_full_text", ru, "fetch_full_text"),
                ("fetch_text", wa, "fetch_text"),
                ("search", wa, "search"),
            )
            if not hasattr(mod, attr)
        ]
        if missing:
            return {
                "status": "failed",
                "component": "brain_imports",
                "error": f"missing entry points: {missing}",
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        return {
            "status": "ok",
            "component": "brain_imports",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as e:
        err = _check_failure("[health.deep] brain import check failed", e)
        return {
            "status": "failed",
            "component": "brain_imports",
            "error": err,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }


@router.get("/health/deep")
async def deep_canary() -> JSONResponse:
    """Deep health canary — one real roundtrip per critical path.

    Checks: config write→read→delete, a real memory recall(), workspace
    binding, research-stack readiness, brain entry-point imports, and the
    DB backend ping. 200 when every check is ok/degraded, 503 when any
    failed -- a replayed answer too. One run at a time, its answer kept 30s.
    """
    now = time.time()
    cached = _deep_cache.get("payload")
    age = now - float(_deep_cache.get("ts") or 0.0)
    if cached is not None and age < _DEEP_TTL_S:
        return _deep_answer({**cached, "cached": True, "age_seconds": round(age, 1)})

    loop = asyncio.get_running_loop()
    running = _deep_running[0] if _deep_running else None
    if running is None or running.done() or running.get_loop() is not loop:
        from kazma_core.background import spawn_background

        # Read-only, except the one key whose write->read->delete IS the check.
        # The scope is a ContextVar: the task copies it here and each check's
        # thread from the task; without it the real recall() bumped access
        # counts on every poll.
        with read_only_diagnostic("/health/deep", allow=(_CANARY_KEY,)):
            running = spawn_background(_run_deep_checks(), name="health-deep")
        _deep_running[:] = [running]
    # Shielded: a caller that goes away does not end the run the others wait for.
    return _deep_answer(await asyncio.shield(running))


def _deep_answer(payload: dict[str, Any]) -> JSONResponse:
    return JSONResponse(content=payload, status_code=200 if payload.get("ok") else 503)


async def _run_deep_checks() -> dict[str, Any]:
    """Run every deep check once and keep the answer for :func:`deep_canary`.

    Every check is a blocking (SQLite / filesystem) call, so each runs off the
    event loop; they are independent, so they run together -- the wait is the
    slowest check's, up to its cap.
    """
    checks_to_run: dict[str, Any] = {
        "config_roundtrip": _check_config_roundtrip,
        "memory_recall": _check_memory_recall,
        "workspace_binding": _check_workspace_binding,
        "research_stack": _check_research_stack,
        "brain_imports": _check_brain_imports,
        "database": check_database,
    }
    results = await asyncio.gather(*(
        _offloaded_check(check, name, _DEEP_CHECK_CAP_S, key=f"deep:{name}", awaits=name == "memory_recall")
        for name, check in checks_to_run.items()
    ))
    checks: dict[str, Any] = dict(zip(checks_to_run, results, strict=True))

    failed = [n for n, c in checks.items() if c.get("status") == "failed"]
    now = time.time()
    payload = {
        "status": "unhealthy" if failed else "healthy",
        "ok": not failed,
        "failed": failed,
        "timestamp": now,
        "checks": checks,
    }
    _deep_cache.update(ts=now, payload=payload)
    return payload
