"""Core swarm orchestration engine."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from kazma_core.swarm.aggregator import ResultAggregator
from kazma_core.swarm.blackboard import BlackboardStore, SwarmDispatchContext
from kazma_core.swarm.checkpoint import HITLCheckpoint, HITLCheckpointHandler
from kazma_core.swarm.checkpoint_manager import CheckpointManager
from kazma_core.swarm.config import SwarmConfig, WorkerConfig
from kazma_core.swarm.handoff import (
    MAX_HANDOFF_TARGETS,
    HandoffOffer,
    HandoffRequest,
    HandoffTarget,
)
from kazma_core.swarm.metrics import MetricsCollector
from kazma_core.swarm.patterns import (
    PatternExecution,
    PipelineConfigurationError,
    resume_pipeline,
)
from kazma_core.swarm.phonebook import WorkerPhonebook
from kazma_core.swarm.reliability import (
    BoundedConcurrency,
    CircuitBreaker,
    FallbackChain,
    OutputValidator,
    RetryPolicy,
    TimeoutGuard,
)
from kazma_core.swarm.reliability_registry import ReliabilityRegistry
from kazma_core.routing_engine import UnifiedRouter
from kazma_core.spaces.row_work import install_statements, statements_of
from kazma_core.swarm.single_operator import space_of_task
from kazma_core.swarm.task import (
    TERMINAL_STATUSES,
    HandoffRecord,
    SwarmTask,
    TaskResult,
    TaskStatus,
    TaskType,
    WorkerCapabilities,
    WorkerResult,
    task_has_ended,
)
from kazma_core.swarm.dispatch_helpers import (
    aggregate_outputs as _aggregate_outputs_impl,
    build_dispatch_context as _build_dispatch_context_impl,
    build_handoff_context as _build_handoff_context_impl,
    build_result_metadata as _build_result_metadata_impl,
    normalize_worker_type as _normalize_worker_type,
    overall_status as _overall_status_impl,
    resolve_max_concurrent as _resolve_max_concurrent_impl,
    with_outside_text as _with_outside_text,
)
from kazma_core.swarm.handoff_guards import (
    build_available_workers_list as _build_available_workers_list_impl,
    handoff_guard_error as _handoff_guard_error,
    register_visit as _register_handoff_visit,
)
from kazma_core.swarm.sse_bridge import SseBridge
from kazma_core.swarm.task_control import build_retry_task as _build_retry_task
from kazma_core.swarm.task_control import cancel_active_task as _cancel_active_task
from kazma_core.swarm.task_lifecycle import get_task as _hist_get_task
from kazma_core.swarm.task_lifecycle import list_tasks as _hist_list_tasks
from kazma_core.swarm.task_lifecycle import record_task as _hist_record_task
from kazma_core.swarm.task_lifecycle import update_task as _hist_update_task
from kazma_core.metrics import record_swarm_failure, record_swarm_handoff
from kazma_core.swarm.task_store import TaskStore
from kazma_core.swarm.tracing import TracingEmitter
from kazma_core.swarm.worker import SwarmWorker
from kazma_core.swarm.worker_factory import create_worker as _create_worker_impl
from kazma_core.swarm.worker_factory import register_worker as _register_worker
from kazma_core.swarm.worker_factory import unregister_worker as _unregister_worker

__all__ = ["SwarmEngine", "get_swarm_engine", "set_swarm_engine"]

logger = logging.getLogger(__name__)

_swarm_engine: SwarmEngine | None = None


def peek_task_store() -> TaskStore | None:
    """The task store of the running engine, or None when there is none."""
    return _swarm_engine._task_store if _swarm_engine is not None else None


def set_swarm_engine(engine: SwarmEngine | None) -> None:
    """Set the module-level swarm engine singleton."""
    global _swarm_engine
    _swarm_engine = engine


def get_swarm_engine() -> SwarmEngine | None:
    """Return the module-level swarm engine singleton."""
    return _swarm_engine


#: Every status a run can end with, and the task status it is stored as
#: (Swarm audit SW-E08: anything unnamed was stored COMPLETED -- a pipeline
#: whose writing step failed read "completed"). An unknown status is FAILED.
_RESULT_STATUS_TO_TASK: dict[str, TaskStatus] = {
    "success": TaskStatus.COMPLETED,
    "partial": TaskStatus.COMPLETED,  # with metadata.result_status = "partial"
    "failed": TaskStatus.FAILED,
    "error": TaskStatus.FAILED,
    "timeout": TaskStatus.TIMEOUT,
    "cancelled": TaskStatus.CANCELLED,
    "paused": TaskStatus.PAUSED,
}


def _task_status_for(status: str) -> TaskStatus:
    """The task status a run's result status is stored as."""
    return _RESULT_STATUS_TO_TASK.get(status, TaskStatus.FAILED)


#: How long a stop (cancel, watchdog, a caller giving up) waits for the work
#: to end before the ending is recorded anyway, as an unknown outcome.
_STOP_GRACE_S = 10.0

#: Waits between the attempts of a task write the store refused for a reason
#: that passes -- a lock, a busy file, a database that is away (Swarm tracker
#: SQ04). Each attempt also waits out the store's own busy timeout (SQLite,
#: 5 s) or connection timeout (Postgres), so the whole write gives up after
#: about 4 x 5 s + 3.5 s.
_WRITE_RETRY_WAITS: tuple[float, ...] = (0.5, 1.0, 2.0)

#: Tasks whose newest write the store did not take, kept for the run's caller.
_MAX_UNSAVED = 256

#: The code of a new task the store would not record as running: not run,
#: try again (the dispatch route answers 503 with Retry-After).
STORE_UNAVAILABLE = "task_store_unavailable"

#: The code of a new task the database refused for its space (Spaces
#: enforced): not run, and trying again answers the same.
SPACE_REFUSED = "space_refused"


def _store_error_passes(exc: BaseException) -> bool:
    """Whether a task store error may pass if the write is tried again: a
    locked or busy SQLite file, a Postgres server that refused or dropped
    the connection, a pool with no connection to give. Never a refused
    value or a programming error."""
    import sqlite3

    if isinstance(exc, (sqlite3.OperationalError, ConnectionError, TimeoutError)):
        return True
    if type(exc).__name__ in ("OperationalError", "InterfaceError", "PoolTimeout"):
        return True  # psycopg's and psycopg_pool's, without importing them
    if type(exc).__name__ == "ConfigStoreUnavailableError":
        return True  # the settings store's outage (FA-259): a pool timeout before
    return isinstance(exc, RuntimeError) and "pool unavailable" in str(exc).lower()


def _store_errors() -> tuple[type[BaseException], ...]:
    """The classes of the task store errors ``_store_error_passes`` may let
    pass: SQLite's, a socket's, a timeout, a pool's, psycopg's (imported only
    here, when a write has failed: the driver is optional)."""
    import sqlite3

    errors: list[type[BaseException]] = [sqlite3.OperationalError, ConnectionError, TimeoutError, RuntimeError]
    try:
        import psycopg

        errors += [psycopg.OperationalError, psycopg.InterfaceError]
    except ImportError:
        pass  # no Postgres driver: no Postgres store
    try:
        import psycopg_pool

        errors.append(psycopg_pool.PoolTimeout)
    except ImportError:
        pass
    return tuple(errors)


def _new_run_id() -> str:
    """This process and one run of a task: who owns the row (SW-E03)."""
    import os
    import uuid

    return f"{os.getpid()}:{uuid.uuid4().hex[:12]}"


def _utc_now_iso() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


# Pattern task types whose ``task.timeout`` is applied PER STEP by the
# pattern executors (patterns.py ``wait_timeout`` wraps each individual
# dispatch), NOT as a whole-task deadline. dispatch() exempts these from
# the whole-task deadline and reap_stale_tasks() must scale its
# watchdog deadline by the pattern's step count accordingly.
_PER_STEP_PATTERN_TYPES = (
    TaskType.PIPELINE,
    TaskType.FAN_OUT,
    TaskType.CONSULT,
    TaskType.CONDITIONAL,
)


#: How long past its budget the watchdog lets a task run before it stops it.
WATCHDOG_MARGIN_S = 30.0

#: The watchdog's clock: steady, so a wall clock set forward (a time sync, a
#: machine woken from sleep) never ends running work early. The wall clock
#: says only how long a task had run when this process first saw it.
_steady_clock = time.monotonic


def _wall_elapsed(started_iso: str) -> float:
    """Seconds since the wall-clock stamp *started_iso*, never below 0 (a
    clock set back since)."""
    started = datetime.fromisoformat(started_iso.replace("Z", "+00:00"))
    return max(0.0, (datetime.now(UTC) - started).total_seconds())


def task_budget(task: Any) -> tuple[float, int] | None:
    """A running task's time budget: (seconds per step, steps), or None for
    a task with no deadline (``timeout`` 0 or less).

    The one budget every deadline reads (Swarm tracker SW-E16): the
    watchdog stops a task ``WATCHDOG_MARGIN_S`` past it, and the durable
    path's Temporal limits sit after that (``durable.activity_timeouts``).
    Pattern tasks (PIPELINE/FAN_OUT/CONSULT/CONDITIONAL) get ``task.timeout``
    PER STEP, not as a whole-task deadline -- dispatch() exempts them from
    the whole-task deadline and patterns.py applies wait_timeout(task.timeout)
    around EACH step -- so the budget scales with the step count: pipeline
    steps run sequentially (len(workers)); fan-out/consult waves are bounded
    above by sequential steps; conditional is router + one branch (at least
    2). A missing timeout reads as 300 s."""
    raw_timeout = getattr(task, "timeout", None)
    if raw_timeout is not None and float(raw_timeout) <= 0:
        return None
    timeout = float(raw_timeout or 300.0)
    step_budget = 1
    if getattr(task, "type", None) in _PER_STEP_PATTERN_TYPES:
        step_budget = max(len(getattr(task, "workers", None) or []), 1)
        if task.type == TaskType.CONDITIONAL:
            step_budget = max(step_budget, 2)
        elif task.type == TaskType.PIPELINE:
            # The Refiner runs after the last step, within the step deadline
            # (SW-E15): one step more, or a pipeline whose steps took their
            # time is reaped while it refines.
            step_budget += 1
    return timeout, step_budget


class SwarmEngine:
    """Central async orchestrator for swarm workers."""

    def __init__(
        self,
        config: SwarmConfig | None = None,
        *,
        result_aggregator: ResultAggregator | None = None,
        task_store: TaskStore | None = None,
        metrics_collector: MetricsCollector | None = None,
        tracing_emitter: TracingEmitter | None = None,
    ) -> None:
        self.config = config or SwarmConfig(enabled=True, workers=[])
        self._workers: dict[str, SwarmWorker] = {}
        self._task_history: dict[str, SwarmTask] = {}
        self._active_tasks: dict[str, SwarmTask] = {}  # in-flight tasks
        self._task_handles: dict[str, asyncio.Task] = {}  # asyncio handles for cancel
        # The engine's own run of each task (Swarm audit SW-E02): created by
        # dispatch() / a resume before the first await, so cancel and the
        # watchdog can always stop the work, whoever called. The ending a
        # stop asked for (status, error) waits in _interrupts for the run's
        # CancelledError path to record it once the work has stopped.
        self._runs: dict[str, asyncio.Task] = {}
        self._interrupts: dict[str, tuple[str, str, str]] = {}
        # When each running task started on the steady clock, with the
        # wall-clock stamp it was taken for (a resume stamps a new start).
        self._steady_starts: dict[str, tuple[str, float]] = {}
        # Each run's effect tracker (SW-E04): the tools that change things it
        # invoked, recorded with any interruption.
        self._effects: dict[str, Any] = {}
        # Each task's newest store write (SW-E07): writes run in threads,
        # each after the one before it for the same task.
        self._writes: dict[str, asyncio.Task] = {}
        # Admitted tasks whose ending is recorded and whose slot stays until
        # that ending is stored (_release_admission_slot). A second finalize
        # in that window keeps the first ending.
        self._endings_recorded: set[str] = set()
        # An admission write whose run or approval was stopped while it ran:
        # kept for the code that records the stop, which reads its outcome
        # (the write itself goes on in its thread).
        self._stopped_admissions: dict[str, asyncio.Future] = {}
        # Why a task's newest write did not land, after its retries (SQ04):
        # the run's caller is never told the work ended as stored.
        self._unsaved: dict[str, str] = {}
        # Strong refs for fire-and-forget alert tasks (see get_autoscaler).
        self._alert_tasks: set[asyncio.Task] = set()
        # threading.Lock: usable from both sync (_finalize_task) and async paths
        self._task_lock = threading.Lock()  # protects _task_history mutations
        self._max_history = 500  # LRU cap to prevent unbounded memory growth
        self._result_aggregator = result_aggregator or ResultAggregator()
        self._routing_engine = UnifiedRouter()
        # Reliability config delegated to ReliabilityRegistry (P2-1 refactor).
        self._reliability = ReliabilityRegistry(
            worker_names=lambda: list(self._workers.keys()),
        )
        self._checkpoint_handler = HITLCheckpointHandler()
        self._task_store = task_store
        self._metrics_collector = metrics_collector or MetricsCollector(task_store=task_store)
        self._tracing_emitter = tracing_emitter or TracingEmitter()
        self._autoscaler = None  # lazily initialized
        self._phonebook = WorkerPhonebook()
        self._checkpoint_mgr = CheckpointManager(
            checkpoint_handler=self._checkpoint_handler,
            task_store=task_store,
            task_history=self._task_history,
            max_history=self._max_history,
            task_lock=self._task_lock,
        )
        # Register reject callback so the checkpoint timeout auto-reject
        # can call back into the engine without a circular reference.
        self._checkpoint_mgr.set_reject_callback(self.reject_checkpoint)
        self._sse = SseBridge()
        # Register SSE emission so a fresh pause notifies listeners the
        # same way _finalize_task does for non-paused outcomes.
        self._checkpoint_mgr.set_sse_emit_callback(self._emit_sse)
        self._checkpoint_mgr.set_persist_callback(self._persist_now)
        self._build_workers()

    @property
    def _sse_bus(self) -> Any:
        """Backward-compat alias for tests/callers that read ``_sse_bus``."""
        return self._sse.bus

    @_sse_bus.setter
    def _sse_bus(self, bus: Any) -> None:
        self._sse.set_bus(bus)

    def get_autoscaler(self):
        """Return the AutoScaler, lazily initializing it."""
        if self._autoscaler is None:
            try:
                from kazma_core.swarm.autoscaler import AutoScaler
                # Build + load locally, then assign only on success —
                # assigning before load_templates() left a half-initialized
                # singleton (empty _templates) that was never reloaded if
                # load raised (audit finding).
                _scaler = AutoScaler(self)
                _scaler.load_templates()
                self._autoscaler = _scaler
            except Exception as exc:
                logger.warning("[SwarmEngine] AutoScaler initialization failed: %s", exc)
                try:
                    from kazma_core.observability import AlertDispatcher
                    import asyncio
                    loop = asyncio.get_running_loop()
                    _alert_task = loop.create_task(AlertDispatcher.trigger_system_alert(
                        subsystem="AutoScaler",
                        status="DEGRADED",
                        message=f"AutoScaler initialization failed: {exc}"
                    ))
                    # Strong ref: the loop holds only weak refs — a GC'd task
                    # silently dropped the DEGRADED alert (the one signal an
                    # autoscaler failure exists).
                    self._alert_tasks.add(_alert_task)
                    _alert_task.add_done_callback(self._alert_tasks.discard)
                except Exception as alert_exc:
                    logger.warning(
                        "[SwarmEngine] Failed to dispatch degraded alert for AutoScaler: %s",
                        alert_exc,
                        exc_info=True,
                    )
        return self._autoscaler

    def _build_workers(self) -> None:
        """Instantiate workers from the configured topology."""
        for worker_config in self.config.workers:
            self.add_worker(worker_config)

    def _create_worker(self, worker_config: WorkerConfig) -> SwarmWorker:
        """Instantiate a concrete worker from its config (delegates to worker_factory)."""
        return _create_worker_impl(worker_config)

    def add_worker(self, worker_config: WorkerConfig) -> SwarmWorker:
        """Register a worker in the unified registry."""
        return _register_worker(
            self._workers,
            worker_config,
            factory=self._create_worker,
        )

    def remove_worker(self, name: str) -> SwarmWorker:
        """Unregister a worker by name and clean up reliability state."""
        return _unregister_worker(
            self._workers,
            name,
            on_removed=self._reliability.cleanup_worker,
        )

    def get_worker(self, name: str) -> SwarmWorker | None:
        """Return a worker by name."""
        return self._workers.get(name)

    def forget_task(self, task_id: str) -> None:
        """Drop a task from this process's history (its row was removed)."""
        with self._task_lock:
            self._task_history.pop(task_id, None)

    def get_task(self, task_id: str) -> SwarmTask | None:
        """Return a task by id from the history."""
        return _hist_get_task(self._task_history, self._task_lock, task_id)

    def _task_has_ended(self, task: SwarmTask) -> bool:
        """The one check that *task* is not active to a caller.

        The slot can still be held until the ending is stored
        (:meth:`_occupies_admission_slot`)."""
        return task_has_ended(task, self._endings_recorded)

    def list_active_tasks(self) -> list[SwarmTask]:
        """Running or paused tasks. A task whose ending is recorded is left
        out, for as long as its slot waits on the ending write."""
        return [task for task in self._active_tasks.values() if not self._task_has_ended(task)]

    def get_active_task(self, task_id: str) -> SwarmTask | None:
        """The active task *task_id*, or None when it is absent or has ended."""
        task = self._active_tasks.get(task_id)
        if task is None or self._task_has_ended(task):
            return None
        return task

    def get_task_handle(self, task_id: str) -> Any | None:
        """Public accessor for task handle (avoids direct _task_handles access from UI)."""
        return self._task_handles.get(task_id)

    def register_task_handle(self, task_id: str, handle: Any) -> None:
        """Register a task handle publicly (used by swarm panel for SSE task tracking)."""
        self._task_handles[task_id] = handle

    def unregister_task_handle(self, task_id: str) -> None:
        """Remove a task handle publicly."""
        self._task_handles.pop(task_id, None)

    def list_workers(self) -> list:
        """Public accessor returning worker objects. Preferred over direct _workers access from UI layers."""
        # Direct registry read — the previous "prefer phonebook" branch read
        # ``_phonebook._entries``, an attribute WorkerPhonebook never had, so
        # every call took the exception-per-call fallback.
        return list(getattr(self, "_workers", {}).values())

    def set_sse_bus(self, bus: Any) -> None:
        """Register an SSEEventBus for task/worker lifecycle events.

        This is the clean replacement for previous monkey-patching of
        dispatch/_finalize_task/_dispatch_worker.
        """
        self._sse.set_bus(bus)

    def _emit_sse(self, task_id: str, event: str, data: dict[str, Any]) -> None:
        """Internal helper to emit via registered SSE bus (if any)."""
        self._sse.emit(task_id, event, data)

    def list_tasks(self, task_type: TaskType | str | None = None) -> list[SwarmTask]:
        """Return completed task snapshots, optionally filtered by task type."""
        normalized_type = (
            task_type.value
            if isinstance(task_type, TaskType)
            else str(task_type).strip().lower()
            if task_type
            else None
        )
        tasks = _hist_list_tasks(self._task_history, self._task_lock)
        if normalized_type:
            tasks = [task for task in tasks if task.type.value == normalized_type]
        return sorted(
            tasks,
            key=lambda item: item.completed_at or item.started_at or item.created_at,
            reverse=True,
        )

    @property
    def worker_names(self) -> list[str]:
        """Return registered worker names in sorted order."""
        return sorted(self._workers.keys())

    async def spawn_worker(
        self,
        name: str,
        role: str,
        capabilities: WorkerCapabilities | dict[str, Any] | None,
        model: str = "",
        provider: str = "",
        worker_type: str = "in_process",
    ) -> SwarmWorker:
        """Create and register a worker at runtime."""
        normalized_type = _normalize_worker_type(worker_type)
        worker_capabilities = WorkerCapabilities.from_dict(
            capabilities or {"role": role}
        )
        if not worker_capabilities.role:
            worker_capabilities.role = role
        worker_config = WorkerConfig(
            name=name,
            type=normalized_type,
            model=model,
            provider=provider,
            role=role,
            capabilities=worker_capabilities,
        )
        return self.add_worker(worker_config)

    def _max_concurrent_tasks(self) -> int:
        """Global admission limit for in-flight swarm tasks (audit M11)."""
        import os

        env = (os.environ.get("KAZMA_SWARM_MAX_ACTIVE") or "").strip()
        if env.isdigit():
            return max(1, int(env))
        return max(
            1,
            int(getattr(self.config, "max_concurrent_tasks", None) or 10),
        )

    async def dispatch(self, task: SwarmTask) -> TaskResult:
        """Dispatch a swarm task to a single worker (or broadcast to all).

        Swarm work never runs on a chat turn's HITL call authority (SW-S01):
        its danger tools ask the swarm bus, whoever awaits this."""
        from kazma_core.safety.call_authority import without_call_authority

        with without_call_authority():
            return await self._run_owned(task, lambda: self._dispatch(task))

    async def _run_owned(
        self, task: SwarmTask, body: Any, *, resumed: bool = False, wait: bool = True,
    ) -> TaskResult:
        """Run *body()* as the engine's own task for *task*.

        One run per task id (SW-E03): a second dispatch of an id that is
        running waits on that run; an id that already ended (or paused) is
        answered from its record and never executed again. The run is
        registered before the first await, so ``cancel_task`` and the
        watchdog can stop it whoever called (SW-E02); a caller that stops
        waiting stops the run too, and waits (bounded) for it to end."""
        current = self._runs.get(task.id)
        if current is not None and not current.done():
            logger.info("[SwarmEngine] task '%s' is already running: waiting on that run", task.id)
            return await asyncio.shield(current)
        if not resumed:
            earlier = self._recorded_result(task.id)
            if earlier is not None:
                logger.info("[SwarmEngine] task '%s' already ran (%s): not run again", task.id, earlier.status)
                return earlier
        from kazma_core.agent.dispatch_effects import DispatchEffects, track_effects

        tracker = DispatchEffects()

        async def _tracked() -> TaskResult:
            with track_effects(tracker):
                return await body()

        run = asyncio.create_task(_tracked(), name=f"swarm-task:{task.id}")
        self._runs[task.id] = run
        self._task_handles[task.id] = run
        self._effects[task.id] = tracker

        def _forget(done: asyncio.Task, tid: str = task.id) -> None:
            if self._runs.get(tid) is done:
                self._runs.pop(tid, None)
                self._effects.pop(tid, None)
            if self._task_handles.get(tid) is done:
                self._task_handles.pop(tid, None)
            self._interrupts.pop(tid, None)

        run.add_done_callback(_forget)
        if not wait:
            # The caller does not wait (an approve answering 202): the run is
            # the engine's own, registered, stoppable and watched like any.
            return TaskResult(
                task_id=task.id, status="running",
                metadata={"resumed": resumed, "generation": int(task.generation or 0)},
            )
        try:
            result = await asyncio.shield(run)
            await self._flush_writes(task.id)
            return self._unsaved_ending(task, result)
        except asyncio.CancelledError:
            if not run.done():
                self._interrupts.setdefault(
                    task.id, ("cancelled", "Stopped: the caller stopped waiting.", "caller_stopped"))
                run.cancel()
                await asyncio.wait({run}, timeout=_STOP_GRACE_S)
            await self._flush_writes(task.id)
            # The caller's own cancellation goes on (SW-E04): its deadline
            # raises TimeoutError, never reads as a user's cancel.
            raise

    def _unsaved_ending(self, task: SwarmTask, result: TaskResult) -> TaskResult:
        """*result*, unless the task store did not take the run's ending.

        Then the caller is never told the work ended as stored (Swarm tracker
        SQ04): a success or partial result is reported failed, with the
        reason and the result it would have stored (``unsaved``,
        ``store_error``, ``result_status``; the output is kept), and the
        engine's own record and the task's stream say the same. The row keeps
        its last stored state (RUNNING after an admission): the next start
        holds it as interrupted with an unknown outcome."""
        reason = self._unsaved.pop(task.id, None)
        if reason is None or result is None or getattr(result, "status", "") == "running":
            return result
        stored_as = result.status
        marked = TaskResult.from_dict(result.to_dict())
        metadata = dict(marked.metadata or {})
        metadata.setdefault("result_status", stored_as)
        metadata.update(unsaved=True, store_error=reason)
        marked.metadata = metadata
        note = (f"The task store did not take this ending ({reason}): it is not in the "
                "task history, and after a restart the task reads as interrupted.")
        if stored_as in ("success", "partial"):
            marked.status = "failed"
            marked.error = note
        else:
            marked.error = f"{result.error} {note}" if result.error else note
        logger.warning("[SwarmEngine] task '%s' ended %s but its ending was not saved (%s): "
                       "reported as %s", task.id, stored_as, reason, marked.status)
        if task.result is result:
            task.result = marked
            if marked.status == "failed":
                task.status = TaskStatus.FAILED
            _hist_record_task(self._task_history, self._task_lock, task,
                              max_history=self._max_history)
        if stored_as != "paused":
            self._emit_sse(task.id, "task_completed", {"task_id": task.id, "result": marked.to_dict()})
        return marked

    def _recorded_result(self, task_id: str) -> TaskResult | None:
        """The result of a task this engine already ended or paused, if any."""
        earlier = _hist_get_task(self._task_history, self._task_lock, task_id)
        if earlier is None or earlier.result is None:
            return None
        if (earlier.result.metadata or {}).get("code") in (STORE_UNAVAILABLE, SPACE_REFUSED):
            return None  # refused before it ran: dispatching it again runs it
        if earlier.status in TERMINAL_STATUSES or earlier.status == TaskStatus.PAUSED:
            return earlier.result
        return None

    def _store_refused(self, task: SwarmTask, exc: BaseException) -> TaskResult:
        """A new task the store would not record as running: not run.

        Its refusal is the task's ending in this process only (the store
        holds nothing of it): the engine's record and the task's stream say
        it, so a page watching it hears why; the caller is told to try again
        (``task_store_unavailable``, retryable), or, of a refusal that trying
        again does not change, that it was refused (``space_refused``).
        Dispatching it again runs it (``_recorded_result`` does not answer
        from a refusal)."""
        from kazma_core.db.pg_helpers import is_space_refusal

        refused = is_space_refusal(exc)
        task.status = TaskStatus.FAILED
        task.completed_at = _utc_now_iso()
        result = TaskResult(
            task_id=task.id, status="failed",
            error=("The database refused this task for its space, so it was not run. Nothing ran, and "
                   "trying again answers the same." if refused else
                   f"The task store could not record this task as running ({type(exc).__name__}), "
                   "so it was not run. Nothing ran: try again shortly."),
            metadata={"admission_unrecorded": True, "code": SPACE_REFUSED if refused else STORE_UNAVAILABLE,
                      "retryable": not refused, "execution_outcome": "none_invoked"},
        )
        task.result = result
        self._active_tasks.pop(task.id, None)
        _hist_record_task(self._task_history, self._task_lock, task, max_history=self._max_history)
        self._emit_sse(task.id, "task_completed", {"task_id": task.id, "result": result.to_dict()})
        return result

    def _interrupted(self, task: SwarmTask, started: float, task_span: Any = None) -> TaskResult:
        """Record the ending a stop asked for, after the work stopped.

        What the work changed outside is recorded from the run's effect
        tracker (SW-E04): the tools that change things it had invoked, and
        ``execution_outcome: unknown`` when there were any."""
        status, error, cause = self._interrupts.pop(
            task.id, ("cancelled", "Cancelled by user", "cancelled_by_user"))
        evidence, note = self._effect_evidence(task.id, cause)
        if task_span is not None:
            self._tracing_emitter.end_span(task_span, status="cancelled" if status == "cancelled" else "error",
                                           status_msg=error)
        return self._finalize_task(
            task,
            worker_results=[],
            status=status,
            error=error + note,
            duration_seconds=perf_counter() - started,
            metadata=evidence,
        )

    def _interrupt_cause(self, task_id: str) -> str | None:
        """Why a task's run is being stopped, if it is (its interruption)."""
        entry = self._interrupts.get(task_id)
        return entry[2] if entry else None

    def _effect_evidence(self, task_id: str, cause: str) -> tuple[dict[str, Any], str]:
        """What an interrupted run is known to have changed, and a sentence
        for its error. With no tracker (nothing recorded what ran) the
        outcome is unknown."""
        tracker = self._effects.get(task_id)
        if tracker is not None and not tracker.invoked:
            return {"execution_outcome": "none_invoked", "interrupted_by": cause}, ""
        tools = list(getattr(tracker, "tools", None) or [])
        evidence = {"execution_outcome": "unknown", "interrupted_by": cause, "invoked_tools": tools}
        if not tools:
            return evidence, ""
        return evidence, (f" Tools that change things had already run ({', '.join(tools)}): "
                          "inspect their effects before running it again.")

    def _occupies_admission_slot(self, task: SwarmTask) -> bool:
        """True when *task* counts toward the admission cap.

        Paused work waits on a person and does not. A task that has ended
        still does, until :meth:`_release_admission_slot`: the soak reads a
        row with no ``completed_at`` as running, so the slot and that row
        change together. Callers that ask what is active use
        :meth:`_task_has_ended` instead."""
        return task.status != TaskStatus.PAUSED

    def _at_capacity(self) -> int | None:
        """The admission cap when it is reached (resumed and running tasks
        count; paused ones wait on a human and do not), else None.

        A task whose work has finished still counts until its ending is
        stored (:meth:`_release_admission_slot`)."""
        max_active = self._max_concurrent_tasks()
        holding = sum(1 for task in self._active_tasks.values() if self._occupies_admission_slot(task))
        return max_active if holding >= max_active else None

    def at_capacity(self) -> int | None:
        """Public: the admission cap when a new task would be refused now."""
        return self._at_capacity()

    def running_in(self, space_id: str) -> int:
        """How many of *space_id*'s tasks run now (paused ones wait on a
        human and do not count, as for the install's cap)."""
        return sum(1 for task in self._active_tasks.values()
                   if self._occupies_admission_slot(task) and space_of_task(task) == space_id)

    def _running_ahead_of(self, task: SwarmTask) -> tuple[int, int]:
        """``(of its space, of its person)``: how many tasks of *task*'s
        space, and of the person who asked for it, were admitted before it
        and run now (paused ones do not count). On the loop: the in-flight
        table is the loop's."""
        space, asker = space_of_task(task), str((task.metadata or {}).get("asker") or "")
        ahead = mine = 0
        for other in list(self._active_tasks.values()):
            if other is task:
                break
            if self._occupies_admission_slot(other) and space_of_task(other) == space:
                ahead += 1
                mine += bool(asker) and str((other.metadata or {}).get("asker") or "") == asker
        return ahead, mine

    @staticmethod
    def _space_share_refusal(task: SwarmTask, ahead: tuple[int, int]) -> str | None:
        """Why *task* is refused for its space's share of the slots, or its
        person's share of the space's (Spaces S4-04), when *ahead* --
        ``(of its space, of its person)`` -- run before it
        (``spaces.space_limits.running_refusal``), or None. Its space and
        person are the ones ``_stamp_whose`` recorded. Blocking (the identity
        store)."""
        from kazma_core.spaces.scope import spaces_enforced
        from kazma_core.spaces.space_limits import running_refusal

        if not spaces_enforced():
            return None
        return running_refusal("swarm", space_of_task(task), ahead[0],
                               person=str((task.metadata or {}).get("asker") or ""), person_running=ahead[1])

    async def _admit_to_store(self, task: SwarmTask, *, must_record: bool = False) -> TaskResult | None:
        """Record *task* RUNNING at its new generation (SW-E03). None when
        admitted; the stored outcome when another run already holds the id;
        a refusal when the store did not take the row.

        A write the store refuses for a reason that passes (a lock, a busy
        file, a database that is away: ``_store_error_passes``) is tried
        again with the waits a task write uses (``_WRITE_RETRY_WAITS``). One
        that still fails refuses the run, nothing run (Swarm tracker SQ04,
        2026-10-15): a new task ends ``task_store_unavailable`` (retryable,
        its slot freed); it used to run with no RUNNING row, so a crash in it
        left effects no recovery could see. An approval (*must_record*)
        resumes nothing (``admission_unrecorded``): the row stays PAUSED, and
        a resumed run a crash would offer again ran its steps twice (SW-E01).

        The write is the task's first store write (``_writes``): one recording
        the task's ending waits for it, and a stop that lands while it runs
        does not stop it -- the thread writes the row whatever happens to the
        run, so the run's ending must come after it (the SQ01 soak found five
        RUNNING rows a shutdown had stopped mid-write left unended). It writes
        a snapshot: the run may record its ending on the task meanwhile."""
        if self._task_store is None:
            return None
        snapshot = SwarmTask.from_dict(task.to_dict())
        store = self._task_store

        def _admit() -> bool:
            # The task's own space (S4-01): a step resumed after a restart is
            # admitted with nothing bound.
            with statements_of(space_of_task(snapshot)):
                return _admitted()

        def _admitted() -> bool:
            waits = list(_WRITE_RETRY_WAITS)
            tried_again = False
            while True:
                try:
                    admitted = store.admit(snapshot)
                except _store_errors() as exc:  # anything else is raised as it is
                    if waits and _store_error_passes(exc):
                        logger.info("[SwarmEngine] task '%s' not admitted yet (%s): trying again",
                                    snapshot.id, exc)
                        time.sleep(waits.pop(0))
                        tried_again = True
                        continue
                    raise
                if admitted or not tried_again:
                    return admitted
                # Refused after a failed attempt: that attempt may have landed
                # before its connection was lost. Our own row is ours.
                stored = store.get_task(snapshot.id)
                return bool(stored is not None and stored.run_id == snapshot.run_id
                            and int(stored.generation or 0) == int(snapshot.generation or 0))

        write = asyncio.ensure_future(asyncio.to_thread(_admit))
        self._writes[task.id] = write

        def _done(finished: asyncio.Future, tid: str = task.id) -> None:
            if self._writes.get(tid) is finished:
                self._writes.pop(tid, None)
            if not finished.cancelled():
                finished.exception()  # seen by the await below, or by nobody after a stop

        write.add_done_callback(_done)
        try:
            admitted = await asyncio.shield(write)
        except asyncio.CancelledError:
            self._stopped_admissions[task.id] = write
            raise  # the caller records the stop (_stopped_at_admission)
        except Exception as exc:
            # The RUNNING row is the only crash evidence: without it, nothing runs.
            logger.warning(
                "[SwarmEngine] could not record task '%s' as running; %s",
                task.id, "nothing resumes" if must_record else "it is not run",
                exc_info=True,
            )
            record_swarm_failure("running_row")
            from kazma_core.db.pg_helpers import is_space_refusal

            if must_record and is_space_refusal(exc):
                return TaskResult(
                    task_id=task.id, status="failed",
                    error=("The database refused this approval for its space. Nothing was resumed, the "
                           "checkpoint stays open, and approving again answers the same."),
                    metadata={"admission_unrecorded": True, "checkpoint_open": True,
                              "code": SPACE_REFUSED, "retryable": False},
                )
            if must_record:
                return TaskResult(
                    task_id=task.id, status="failed",
                    error=(f"The approval could not be recorded ({type(exc).__name__}: {exc}). "
                           "Nothing was resumed and the checkpoint stays open: approve again."),
                    metadata={"admission_unrecorded": True, "checkpoint_open": True},
                )
            return self._store_refused(task, exc)
        if admitted:
            return None
        with statements_of(space_of_task(task)):
            stored = await asyncio.to_thread(self._task_store.get_task, task.id)
        logger.warning(
            "[SwarmEngine] task '%s' is already held at generation %s (%s): not run again",
            task.id, getattr(stored, "generation", "?"), getattr(stored, "status", "?"),
        )
        if stored is not None and stored.result is not None:
            return stored.result
        return TaskResult(
            task_id=task.id, status="failed",
            error="This task is already running or finished elsewhere; it was not run again.",
            metadata={"duplicate_admission": True},
        )

    async def _stopped_at_admission(self, task: SwarmTask, started: float) -> TaskResult:
        """The ending of a run stopped (a shutdown, a cancel, a caller that
        stopped waiting) while its RUNNING row was being written.

        Nothing has run. Once the write has landed (bounded wait) the stop is
        recorded as the run's interruption -- cancelled, its cause,
        ``none_invoked`` -- and written after the RUNNING row. If the store
        refused the admission (another run holds the id), that run's row is
        not this one's to end: the slot is freed and the dispatch answered."""
        write = self._stopped_admissions.pop(task.id, None) or self._writes.get(task.id)
        admitted: bool | None = None
        if write is not None:
            try:
                await asyncio.wait({write}, timeout=_STOP_GRACE_S)
            except asyncio.CancelledError:
                pass  # stopped again: the ending is recorded all the same
            if write.done() and not write.cancelled() and write.exception() is None:
                admitted = bool(write.result())
        if admitted is False:
            status, _error, cause = self._interrupts.pop(
                task.id, ("cancelled", "Cancelled by user", "cancelled_by_user"))
            self._active_tasks.pop(task.id, None)
            logger.warning("[SwarmEngine] task '%s' was stopped (%s) while another run held it; not run",
                           task.id, cause)
            return TaskResult(
                task_id=task.id, status=status,
                error="Stopped before it was admitted; another run holds this task, which was not run again.",
                metadata={"duplicate_admission": True, "interrupted_by": cause,
                          "execution_outcome": "none_invoked"},
            )
        return self._interrupted(task, started)

    async def _approval_stopped_at_admission(self, entry: Any, task: SwarmTask,
                                             paused_as: tuple[Any, Any, Any, Any]) -> None:
        """An approval stopped while its RUNNING row was being written.

        Nothing has resumed, and the human's decision did not take effect: the
        checkpoint is opened again, its auto-reject armed again, so the
        approval can be given again. The write goes on in its thread; its
        outcome (waited for, bounded) decides how:

        * admitted: the approval's RUNNING row is written back to PAUSED at
          its new generation, after the admission;
        * the write failed: the row is still the paused one, kept as it was;
        * refused: another run holds the task and owns it; the checkpoint
          closes.

        An outcome not known in time (the write still running) leaves the
        claim held, so no second approval races it; the next start decides
        from the row: PAUSED is offered again, RUNNING is held as an
        interrupted run and never resumed (SW-E01)."""
        if self._task_store is None:
            task.status, task.generation, task.run_id, task.started_at = paused_as
            entry.claim = "pending"
            return
        write = self._stopped_admissions.pop(task.id, None) or self._writes.get(task.id)
        if write is not None and not write.done():
            try:
                await asyncio.wait({write}, timeout=_STOP_GRACE_S)
            except asyncio.CancelledError:
                pass  # stopped again: decided all the same, from what is known
        if write is None or not write.done() or write.cancelled():
            logger.warning(
                "[SwarmEngine] approval of '%s' was stopped while being recorded and its outcome is not "
                "known yet; the checkpoint stays claimed until the next start decides from the task's row",
                task.id)
            record_swarm_failure("approval_stopped")
            return
        failed = write.exception()
        reopen = False
        if failed is None and write.result():
            # Admitted: written back to PAUSED, ordered after the admission.
            task.status = TaskStatus.PAUSED
            task.started_at = paused_as[3]
            self._persist(task, "paused", None)
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(self._flush_writes(task.id))
            reopen = True
        elif failed is not None:
            # The write never landed: the row is still the paused one.
            logger.warning("[SwarmEngine] the stopped approval of '%s' was not recorded (%s: %s)",
                           task.id, type(failed).__name__, failed)
            task.status, task.generation, task.run_id, task.started_at = paused_as
            reopen = True
        if not reopen:
            logger.warning("[SwarmEngine] approval of '%s' was stopped; another run holds the task, "
                           "which was not resumed here", task.id)
            self._active_tasks.pop(task.id, None)
            self._checkpoint_handler.close(task.id)
            return
        entry.claim = "pending"
        timeout = (task.metadata or {}).get("checkpoint_timeout")
        if timeout and float(timeout) > 0:
            self._checkpoint_mgr._arm_checkpoint_timeout(task.id, float(timeout))
        logger.warning(
            "[SwarmEngine] approval of '%s' was stopped before it resumed anything; the checkpoint is "
            "open again: approve again", task.id)

    async def _dispatch(self, task: SwarmTask) -> TaskResult:
        from kazma_core.swarm.durable import (
            durable_enabled,
            durable_required,
            in_durable_activity,
            run_via_durable,
        )

        # Refuse before admission/persistence: an unavailable required backend
        # must not leave a task marked RUNNING without any executor.
        if durable_required() and not durable_enabled() and not in_durable_activity():
            return await run_via_durable(self, task, perf_counter(), None)

        # Sweep stale tasks before checking capacity
        self.reap_stale_tasks()

        # Global admission control (audit M11): reject when at capacity so
        # chat→swarm / panel spam cannot unbounded-grow _active_tasks + LLM spend.
        # PAUSED tasks do NOT count against the cap (audit M-S2): ten
        # pipelines parked at HITL checkpoints must not block all new swarm
        # work with "Swarm at capacity".
        # Bounded inputs from every entry point (Swarm audit SW-S14/SW-E15).
        from kazma_core.swarm import limits

        problem = limits.task_problem(task)
        if problem is None and (task.metadata or {}).get("hitl_checkpoints"):
            paused = sum(
                1 for task in self._active_tasks.values()
                if task.status == TaskStatus.PAUSED and not self._task_has_ended(task))
            if paused >= limits.MAX_PAUSED_TASKS:
                problem = ("too_many_paused",
                           f"{paused} pipelines already wait at a checkpoint; answer some first.")
        if problem is not None:
            logger.warning("[SwarmEngine] task '%s' refused: %s", task.id, problem[1])
            return TaskResult(
                task_id=task.id, status="failed", error=problem[1],
                metadata={"input_refused": True, "code": problem[0]},
            )

        max_active = self._at_capacity()
        if max_active is not None:
            logger.warning(
                "[SwarmEngine] Admission denied task=%s max=%d",
                task.id,
                max_active,
            )
            return TaskResult(
                task_id=task.id,
                status="failed",
                error=(
                    f"Swarm at capacity ({max_active} concurrent tasks). "
                    "Wait for running tasks to finish or raise "
                    "swarm.max_concurrent_tasks / KAZMA_SWARM_MAX_ACTIVE."
                ),
                metadata={"admission_denied": True, "max_concurrent_tasks": max_active},
            )

        started = perf_counter()
        as_it_was = (task.status, task.started_at, task.generation, task.run_id)
        task.started_at = task.started_at or _utc_now_iso()
        task.status = TaskStatus.RUNNING
        task.generation = int(task.generation or 0) + 1
        task.run_id = _new_run_id()
        # Stamp tenant for multi-tenant list isolation (metadata filter), and
        # the account that asked (Spaces S1-15, always stamped when one is
        # bound): once Spaces is enforced the task's workers run as them.
        try:
            self._stamp_whose(task)
        except Exception:
            # An unstamped task is listed for every tenant (SW-E14: was silent).
            logger.warning("[SwarmEngine] could not stamp the tenant of task '%s'", task.id, exc_info=True)
        from kazma_core.spaces.scope import NoSpaceBound, spaces_enforced

        if spaces_enforced() and not str((task.metadata or {}).get("tenant_id") or "").strip():
            # New work of no space is refused, never the owner's (S4-01, M2):
            # only a row written before Spaces is read as theirs (N19).
            return self._store_refused(task, NoSpaceBound(
                f"swarm task {task.id}: no space is bound to what dispatched it"))
        self._active_tasks[task.id] = task  # track in-flight
        with contextlib.suppress(TypeError, ValueError):  # the watchdog says it
            self._steady_start(task.id, task.started_at)

        # A space's share of the slots (Spaces S2-08): one space's tasks never
        # take them all, so another space's task is never refused for them;
        # and a person's share of the space's (S4-04).
        # The slot is held while the share is read (off the loop), and only
        # the space's tasks admitted ahead of this one count: two dispatches
        # at once never both pass, nor both fail, the share.
        held = None
        if spaces_enforced():
            ahead = self._running_ahead_of(task)
            try:
                held = await asyncio.to_thread(self._space_share_refusal, task, ahead)
            except asyncio.CancelledError:
                # Stopped before it was admitted: nothing ran, its slot goes.
                self._active_tasks.pop(task.id, None)
                task.status, task.started_at, task.generation, task.run_id = as_it_was
                raise
        if held is not None:
            self._active_tasks.pop(task.id, None)
            task.status, task.started_at, task.generation, task.run_id = as_it_was
            logger.warning("[SwarmEngine] task '%s' refused: its space holds its share", task.id)
            return TaskResult(
                task_id=task.id, status="failed", error=held,
                metadata={"admission_denied": True, "code": "space_limit"},
            )

        # Persist the RUNNING row immediately (audit H-9): tasks used to be
        # persisted only at terminal/paused states, so a crash mid-task left
        # NO DB row and the boot-time requeue_orphaned_running recovery had
        # nothing to recover — "crash recovery" was decorative. The write is
        # the admission compare-and-set (SW-E03): an id another run holds is
        # not run twice. A stop during it is this run's ending, like a stop
        # during the work below: it raised past every handler, and the task
        # kept its slot and a RUNNING row until the next boot (SQ01 soak).
        try:
            held = await self._admit_to_store(task)
        except asyncio.CancelledError:
            return await self._stopped_at_admission(task, started)
        if held is not None:
            self._active_tasks.pop(task.id, None)
            return held

        self._emit_sse(task.id, "task_started", {
            "task_id": task.id,
            "workers": list(task.workers) if task.workers else [],
        })

        # Broadcast fans out to every worker; it is admitted, recorded RUNNING,
        # tenant-stamped and finalized like any task (it used to return before
        # all four), and has no task span of its own.
        task_span = None
        if task.type != TaskType.BROADCAST:
            task_span = self._tracing_emitter.start_task_span(
                task_id=task.id,
                task_type=task.type.value,
                workers=list(task.workers),
            )

        if (durable_enabled() or durable_required()) and not in_durable_activity():
            # The durable path (Swarm tracker SQ03/SW-E16): a Temporal workflow
            # whose activity runs _run_admitted below, in this process, under
            # the same deadline, recording the same endings.
            try:
                return await run_via_durable(self, task, started, task_span)
            except asyncio.CancelledError:
                return self._interrupted(task, started, task_span)
            except Exception as exc:
                logger.exception("[SwarmEngine] durable dispatch of task '%s' failed", task.id)
                if task_span is not None:
                    self._tracing_emitter.record_exception(task_span, exc)
                    self._tracing_emitter.end_span(task_span, status="error", status_msg=str(exc))
                return self._finalize_task(task, worker_results=[], status="failed", error=str(exc),
                                           duration_seconds=perf_counter() - started)
        return await self._run_admitted(task, started, task_span)

    async def _run_admitted(self, task: SwarmTask, started: float, task_span: Any) -> TaskResult:
        """An admitted task's work under the engine's own deadline; every
        ending is recorded here.

        The one body of a task's run: the in-process run calls it, and so
        does the durable path's Temporal activity (in this same process), so
        the deadline, the watchdog and the endings -- ``interrupted_by`` and
        ``execution_outcome`` included -- are the same either way (SW-E16:
        one deadline owner, the engine; Temporal's own time limits sit after
        it, ``durable.activity_timeouts``).

        Pattern executors (pipeline/fan_out/consult/conditional) apply
        ``task.timeout`` PER STEP (patterns.py ``wait_timeout``): a whole-task
        deadline of the same value capped the TOTAL runtime at one step's
        budget (2026-08-15 audit), so only a single-worker DISPATCH keeps the
        whole-task deadline; the watchdog covers the rest
        (``task_budget_s``). A broadcast keeps its workers' own timeouts."""
        try:
            if task.type == TaskType.BROADCAST:
                return await self._broadcast_task(task)
            if (
                task.timeout
                and float(task.timeout) > 0
                and task.type not in _PER_STEP_PATTERN_TYPES
            ):
                # In the run's own task: on Python 3.11 ``asyncio.wait_for``
                # ran the work in a task of its own, and a second stop of the
                # run (a shutdown after a cancel) left it running after the
                # run had ended (tests/test_work_deadlines_stay_in_the_task.py).
                async with asyncio.timeout(float(task.timeout)):
                    return await self._dispatch_inner(task, started, task_span)
            return await self._dispatch_inner(task, started, task_span)
        except asyncio.TimeoutError:
            logger.warning("[SwarmEngine] Task '%s' timed out after %.1fs", task.id, float(task.timeout or 0))
            if task_span is not None:
                self._tracing_emitter.end_span(
                    task_span,
                    status="error",
                    status_msg=f"Task timed out after {float(task.timeout or 0):.1f}s",
                )
            evidence, note = self._effect_evidence(task.id, "deadline")
            return self._finalize_task(
                task,
                worker_results=[],
                status="timeout",
                error=f"Task timed out after {float(task.timeout or 0):.1f}s." + note,
                duration_seconds=perf_counter() - started,
                metadata=evidence,
            )
        except asyncio.CancelledError:
            # Stopped by cancel_task(), the watchdog, a shutdown, a caller
            # that gave up, or Temporal: the work has stopped, so its ending
            # is recorded now (SW-E02), with the cause the stop named.
            return self._interrupted(task, started, task_span)
        except Exception as exc:
            # Catch-all: any unhandled exception finalizes the task as
            # failed and closes the tracing span so neither leaks.
            logger.exception("[SwarmEngine] Unhandled error in dispatch for task '%s'", task.id)
            if task_span is not None:
                self._tracing_emitter.record_exception(task_span, exc)
                self._tracing_emitter.end_span(task_span, status="error", status_msg=str(exc))
            return self._finalize_task(
                task,
                worker_results=[],
                status="failed",
                error=str(exc),
                duration_seconds=perf_counter() - started,
            )

    def reap_stale_tasks(self) -> int:
        """Stop every running task past its deadline (timeout + margin).

        The work is stopped, never only relabelled (Swarm audit SW-E02): a
        task with a run is cancelled with the ending "timeout", which its run
        records once the work has ended; one with no run (nothing executing)
        is finalized here. A task whose ``timeout`` is 0 or less has no
        deadline and is never reaped. A paused task waits on a human: its
        lifetime is its checkpoint timeout, or none, before and after a
        restart alike (SW-E05)."""
        reaped = 0
        for gone in self._steady_starts.keys() - self._active_tasks.keys():
            self._steady_starts.pop(gone, None)
        for tid, t in list(self._active_tasks.items()):
            # A task whose ending is already recorded is not running. Reaping
            # it wrote a timeout over that ending while the write was in flight.
            if self._task_has_ended(t) or getattr(t, "status", None) == TaskStatus.PAUSED:
                continue
            budget = task_budget(t)
            if budget is None:
                continue
            if tid in self._interrupts:
                continue  # already being stopped
            timeout, step_budget = budget
            started_iso = getattr(t, "started_at", None)
            if not started_iso:
                continue
            try:
                elapsed = _steady_clock() - self._steady_start(tid, started_iso)
            except (TypeError, ValueError) as exc:
                logger.warning("[SwarmEngine] cannot read the start time of task %s: %s", tid, exc)
                continue
            if elapsed <= timeout * step_budget + WATCHDOG_MARGIN_S:
                continue
            logger.warning(
                "[SwarmEngine] Reaping stale task %s (elapsed: %.1fs, timeout: %.1fs x %d steps)",
                tid, elapsed, timeout, step_budget,
            )
            error = f"Task timed out after {timeout * step_budget:.1f}s (reaped by watchdog)."
            run = self._runs.get(tid)
            if run is not None and not run.done():
                self._interrupts[tid] = ("timeout", error, "deadline")
                run.cancel()
            else:
                self._finalize_task(
                    t,
                    worker_results=[],
                    status="timeout",
                    error=error,
                    duration_seconds=elapsed,
                    metadata={"execution_outcome": "unknown", "interrupted_by": "deadline"},
                )
            reaped += 1
        return reaped

    def _steady_start(self, task_id: str, started_iso: str | None) -> float:
        """When *task_id* started on the steady clock. Taken once per
        wall-clock start stamp: from the stamp's age at that moment, so a task
        this process did not start (a restart, another path) keeps the time it
        had run; a wall clock moved after that changes nothing."""
        if not started_iso:
            raise ValueError("the task has no start time")
        known = self._steady_starts.get(task_id)
        if known is None or known[0] != started_iso:
            known = (started_iso, _steady_clock() - _wall_elapsed(started_iso))
            self._steady_starts[task_id] = known
        return known[1]

    async def reap_stale_tasks_async(self) -> int:
        """:meth:`reap_stale_tasks`, then wait (bounded) for the stopped runs
        to end. A run that does not stop within the grace has its ending
        recorded anyway, as an unknown outcome; anything it reports later is
        kept as evidence, never as its result (SW-E03)."""
        reaped = self.reap_stale_tasks()
        stopping = {tid: run for tid, run in self._runs.items()
                    if tid in self._interrupts and not run.done()}
        if stopping:
            await asyncio.wait(set(stopping.values()), timeout=_STOP_GRACE_S)
            for tid, run in stopping.items():
                if not run.done():
                    self._record_unstoppable(tid)
        for tid in list(self._writes):
            await self._flush_writes(tid)
        return reaped

    def _record_unstoppable(self, task_id: str) -> None:
        """A run that did not end when stopped: record the ending it was
        stopped for, with the outcome unknown, and say so."""
        task = self._active_tasks.get(task_id)
        if task is not None and self._task_has_ended(task):
            return
        status, error, cause = self._interrupts.get(
            task_id, ("cancelled", "Cancelled by user", "cancelled_by_user"))
        logger.warning(
            "[SwarmEngine] task '%s' did not stop within %.0fs of being stopped (%s); "
            "its ending is recorded and anything it still does is unknown",
            task_id, _STOP_GRACE_S, status,
        )
        if task is not None:
            evidence, note = self._effect_evidence(task_id, cause)
            evidence["execution_outcome"] = "unknown"  # it is still running
            self._finalize_task(
                task, worker_results=[], status=status,
                error=f"{error} The work did not stop within {_STOP_GRACE_S:.0f}s." + note,
                duration_seconds=0.0,
                metadata=evidence,
            )

    def redispatch_recovered_tasks(self, max_tasks: int = 5) -> int:
        """Reconcile legacy recovery rows without replaying uncertain effects.

        Older versions requeued interrupted whole-agent tasks. Keep the public
        entry point, but finalize those rows as unknown outcomes for inspection.
        Ordinary pending work and active/paused tasks are never changed here.
        """
        if self._task_store is None:
            return 0
        from kazma_core.spaces.scope import spaces_enforced

        # Every space's, at a start, with nothing bound: asked for in so many
        # words once Spaces is enforced (the list was refused, and the boot
        # held nothing), each task then written as its own space's.
        every = {"tenant_id": "*"} if spaces_enforced() else None
        try:
            with install_statements("every space's pending tasks, listed at a start"):
                rows = self._task_store.list_tasks(status="pending", page_size=max_tasks, metadata_filter=every)
            tasks = rows[0] if isinstance(rows, tuple) else rows
        except Exception:
            # Recovered tasks wait for the next start: say so (SW-E14).
            logger.warning("[SwarmEngine] pending-task recovery read failed", exc_info=True)
            record_swarm_failure("recovery_read")
            return 0
        count = 0
        for task in tasks[:max_tasks]:
            # Only tasks that carry a recovery marker (crash survivors), not
            # rows that some future producer may enqueue for other reasons.
            if not (task.metadata or {}).get("recovery_count"):
                continue
            held = self._active_tasks.get(task.id)
            if held is not None and (
                self._occupies_admission_slot(held) or held.status == TaskStatus.PAUSED
            ):
                continue
            task.metadata = dict(task.metadata or {})
            task.metadata["execution_outcome"] = "unknown"
            self._finalize_task(
                task, worker_results=[], status="failed", duration_seconds=0,
                error=("Interrupted task has uncertain external effects; automatic replay refused. "
                       "Inspect checkpoints, Temporal history and actual effects before resubmitting."),
                metadata=task.metadata,
            )
            count += 1
        if count:
            logger.warning("[SwarmEngine] Held %d interrupted task(s) for effect reconciliation", count)
        return 0  # no task was re-dispatched

    def start_maintenance_loop(self, interval_seconds: float = 60.0) -> None:
        """Start the background watchdog (stale-task reap + idle reap).

        Previously ``reap_stale_tasks()`` only ran inside ``dispatch()`` — a
        stuck or paused task held an admission slot FOREVER until some other
        dispatch happened to trigger the sweep (audit H-9). This loop makes
        reaping periodic and independent of traffic.
        """
        if getattr(self, "_maintenance_task", None) is not None:
            return

        async def _loop() -> None:
            import asyncio as _aio

            from kazma_core.db import availability

            while True:
                await _aio.sleep(max(15.0, interval_seconds))
                # A reap writes the task's ending and the breakers' shared
                # state: while the database is away it would leave the ending
                # unsaved. The outage is said once, by db.availability.
                if await availability.wait_while_away():
                    return
                try:
                    await self.reap_stale_tasks_async()
                except Exception:
                    logger.warning("[SwarmEngine] maintenance reap failed", exc_info=True)
                    record_swarm_failure("reap")
                try:
                    scaler = self.get_autoscaler()
                    if scaler is not None:
                        scaler.reap_idle()
                except Exception:
                    logger.warning("[SwarmEngine] maintenance idle-reap failed", exc_info=True)
                    record_swarm_failure("idle_reap")

        from kazma_core.background import spawn_background

        self._maintenance_task = spawn_background(
            _loop(), name="swarm-maintenance", never_completes=True
        )

    async def stop_all_runs(self, reason: str = "Stopped: Kazma shut down.") -> int:
        """Stop every running task at shutdown, recording each ending with
        its cause and effect evidence (SW-E04), and wait (bounded) for the
        work to end. Paused tasks stay paused for the next boot."""
        live = {tid: run for tid, run in self._runs.items() if not run.done()}
        for tid, run in live.items():
            self._interrupts.setdefault(tid, ("cancelled", reason, "shutdown"))
            run.cancel()
        if live:
            await asyncio.wait(set(live.values()), timeout=_STOP_GRACE_S)
            for tid, run in live.items():
                if not run.done():
                    self._record_unstoppable(tid)
            # The endings are written in threads (_persist). Returning before
            # they land let the process exit first, and the next boot's orphan
            # recovery recorded a task the shutdown had stopped as a failure
            # of unknown outcome (the SQ01 soak measured 4 of 4 pending).
            await self._flush_stopped_writes(set(live))
        return len(live)

    async def _flush_stopped_writes(self, task_ids: set[str]) -> None:
        """Wait, bounded, for the store writes of *task_ids* (later writes a
        flushed one chained included); one left unwritten is a WARNING."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _STOP_GRACE_S
        while True:
            pending = {w for tid in task_ids
                       if (w := self._writes.get(tid)) is not None and not w.done()}
            if not pending:
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                logger.warning(
                    "[SwarmEngine] %d stopped task(s) not yet written %.0fs after shutdown "
                    "stopped them; the next boot records them as interrupted with an "
                    "unknown outcome", len(pending), _STOP_GRACE_S)
                record_swarm_failure("shutdown_write")
                return
            await asyncio.wait(pending, timeout=remaining)

    def stop_maintenance_loop(self) -> None:
        """Stop the background maintenance watchdog (idempotent)."""
        task = getattr(self, "_maintenance_task", None)
        if task is not None:
            task.cancel()
            self._maintenance_task = None

    async def _dispatch_inner(self, task: SwarmTask, started: float, task_span: Any) -> TaskResult:
        """Inner dispatch logic, wrapped by dispatch() for catch-all safety."""
        if task.type == TaskType.BROADCAST:
            return await self._broadcast_task(task)
        from kazma_core.swarm.dispatch_inner import dispatch_inner as _dispatch_inner_impl

        return await _dispatch_inner_impl(self, task, started, task_span)


    async def broadcast(self, task: SwarmTask) -> TaskResult:
        """Dispatch *task* to every registered worker (or its listed ones).

        A thin wrapper over :meth:`dispatch` (Swarm audit SW-E06/SW-S06): a
        broadcast is admitted, recorded RUNNING, tenant-stamped and finalized
        like any task. Called directly it bypassed all four."""
        task.type = TaskType.BROADCAST
        return await self.dispatch(task)

    async def _broadcast_task(self, task: SwarmTask) -> TaskResult:
        """The broadcast executor, run inside dispatch()'s lifecycle only."""
        from kazma_core.swarm.broadcast import broadcast_task

        return await broadcast_task(self, task)

    async def start_all(self) -> None:
        """Start all registered workers."""
        results = await asyncio.gather(
            *(worker.start() for worker in self._workers.values()),
            return_exceptions=True,
        )
        failed = sum(1 for r in results if isinstance(r, Exception))
        if failed:
            logger.warning("[SwarmEngine] %d/%d workers failed to start", failed, len(results))
        else:
            logger.info("[SwarmEngine] all %d workers started", len(self._workers))

    async def stop_all(self) -> None:
        """Stop all registered workers."""
        results = await asyncio.gather(
            *(worker.stop() for worker in self._workers.values()),
            return_exceptions=True,
        )
        failed = sum(1 for r in results if isinstance(r, Exception))
        if failed:
            logger.warning("[SwarmEngine] %d/%d workers failed to stop cleanly", failed, len(results))
        else:
            logger.info("[SwarmEngine] all workers stopped")

    async def start_worker(self, name: str) -> bool:
        """Start a single worker by name.

        Returns True if the worker was started (or already running).
        Returns False if the worker is not found.
        """
        worker = self._workers.get(name)
        if worker is None:
            logger.warning("[SwarmEngine] start_worker: '%s' not found", name)
            return False
        if getattr(worker, "_running", False):
            logger.debug("[SwarmEngine] worker '%s' already running", name)
            return True
        await worker.start()
        logger.info("[SwarmEngine] worker '%s' started", name)
        return True

    async def stop_worker(self, name: str) -> bool:
        """Stop a single worker by name.

        Returns True if the worker was stopped (or already stopped).
        Returns False if the worker is not found.
        """
        worker = self._workers.get(name)
        if worker is None:
            logger.warning("[SwarmEngine] stop_worker: '%s' not found", name)
            return False
        if not getattr(worker, "_running", True):
            logger.debug("[SwarmEngine] worker '%s' already stopped", name)
            return True
        await worker.stop()
        logger.info("[SwarmEngine] worker '%s' stopped", name)
        return True

    async def cancel_task(self, task_id: str) -> bool:
        """Cancel a running task by task_id.

        Cancels the asyncio task handle if one is stored, then finalizes
        the SwarmTask with CANCELLED status once that run has ended.

        Returns True only when the run has ended. False when the task is
        missing, already terminal, or still running after the grace wait.
        A run that does not end is recorded as an unknown ending, and the
        caller must not say it was cancelled. A paused pipeline restored
        after a restart is in history only, and cancels too.
        """
        task = self._active_tasks.get(task_id)
        if task is not None and self._task_has_ended(task):
            # The work already ended. Cancelling it told the caller "cancelled"
            # and kept a cancelled orphan beside a success (2026-11-27).
            return False
        run = self._runs.get(task_id)
        if run is not None and not run.done():
            # Stop the work first, then record the ending (SW-E02): the run's
            # CancelledError path records "cancelled" once it has ended.
            self._interrupts.setdefault(task_id, ("cancelled", "Cancelled by user", "cancelled_by_user"))
            run.cancel()
            await asyncio.wait({run}, timeout=_STOP_GRACE_S)
            if not run.done():
                # The run ignored the cancel. Returning true here told Stop
                # the child was cancelled while the work went on (2026-12-08).
                self._record_unstoppable(task_id)
                await self._flush_writes(task_id)
                return False
            await self._flush_writes(task_id)
            logger.info("[SwarmEngine] task '%s' cancelled", task_id)
            return True
        cancelled = _cancel_active_task(
            task_id=task_id,
            active_tasks=self._active_tasks,
            task_handles=self._task_handles,
            finalize=self._finalize_task,
            history=self._task_history,
            history_lock=self._task_lock,
            endings=self._endings_recorded,
        )
        await self._flush_writes(task_id)
        return cancelled

    async def retry_task(self, task_id: str, *, acknowledge_unknown: bool = False) -> SwarmTask | None:
        """Retry a failed/timeout/cancelled task by creating a fresh dispatch.

        Builds a new SwarmTask with a new ID, copying the prompt/type/
        workers/context from the original. The ID of the chain's first task
        is recorded in metadata['retry_of'] for lineage (a retry of a retry
        names the same root).

        Returns the new SwarmTask, or None if the original was not found.
        """
        return _build_retry_task(
            task_id=task_id,
            history=self._task_history,
            history_lock=self._task_lock,
            active_tasks=self._active_tasks,
            task_store=self._task_store,
            acknowledge_unknown=acknowledge_unknown,
        )

    async def status(self) -> list[dict[str, Any]]:
        """Return status for all registered workers."""
        return await asyncio.gather(*(worker.status() for worker in self._workers.values()))

    def _resolve_worker(self, worker_name: str) -> SwarmWorker | None:
        """One name resolution for every pattern and for a handoff (Swarm
        audit SW-E12): a registered worker, else an instance spawned from the
        template of that name, as "auto" does."""
        worker = self.get_worker(worker_name)
        if worker is None:
            scaler = self.get_autoscaler()
            spawn = getattr(scaler, "spawn_by_name", None)
            worker = spawn(worker_name) if callable(spawn) else None
        return worker

    async def _dispatch_worker_by_name_all(
        self,
        worker_name: str,
        prompt: str,
        context: str | SwarmDispatchContext,
        *,
        timeout: float | None = None,
        validation_schema: dict[str, Any] | None = None,
        trace_id: str | None = None,
        _visited: dict[str, int] | None = None,
        _depth: int = 0,
    ) -> list[WorkerResult]:
        """Dispatch by name and return all results (including handoff chain)."""
        worker = self._resolve_worker(worker_name)
        if worker is None:
            return [WorkerResult(
                worker=worker_name,
                task_id="",
                status="error",
                output="",
                error=f"Worker '{worker_name}' not found.",
            )]
        return await self._dispatch_worker(
            worker,
            prompt,
            context,
            timeout=timeout,
            validation_schema=validation_schema,
            trace_id=trace_id,
            _visited=_visited,
            _depth=_depth,
        )

    async def _dispatch_worker_by_name(
        self,
        worker_name: str,
        prompt: str,
        context: str | SwarmDispatchContext,
        *,
        timeout: float | None = None,
        validation_schema: dict[str, Any] | None = None,
        fallback_chain: list[str] | None = None,
        trace_id: str | None = None,
        _visited: dict[str, int] | None = None,
        _depth: int = 0,
    ) -> WorkerResult:
        worker = self._resolve_worker(worker_name)
        if worker is None:
            return WorkerResult(
                worker=worker_name,
                task_id="",
                status="error",
                output="",
                error=f"Worker '{worker_name}' not found.",
            )
        results = await self._dispatch_worker(
            worker,
            prompt,
            context,
            timeout=timeout,
            validation_schema=validation_schema,
            trace_id=trace_id,
            _visited=_visited,
            _depth=_depth,
        )
        result = results[-1]

        # If the primary worker succeeded or no fallback chain, return.
        if result.status == "success" or not fallback_chain:
            return result

        # Execute the fallback chain (returns final result + all attempted).
        # Thread hop budget so A→B→fallback→A cannot reset visit counts (M13).
        final_result, _all_results = await self._execute_fallback_chain(
            result,
            fallback_chain,
            prompt=prompt,
            context=context,
            timeout=timeout,
            validation_schema=validation_schema,
            trace_id=trace_id,
            _visited=_visited if _visited is not None else {},
            _depth=_depth,
        )
        return final_result

    async def _execute_fallback_chain(
        self,
        primary_result: WorkerResult,
        fallback_chain: list[str],
        *,
        prompt: str,
        context: str | SwarmDispatchContext,
        timeout: float | None = None,
        validation_schema: dict[str, Any] | None = None,
        trace_id: str | None = None,
        _visited: dict[str, int] | None = None,
        _depth: int = 0,
    ) -> tuple[WorkerResult, list[WorkerResult]]:
        """Execute fallback workers sequentially after primary failure.

        Each fallback is dispatched through the full reliability path
        (circuit breaker check, retry, timeout, validation).  The first
        successful fallback ends the chain.  If all fail, a terminal
        failure result is returned with a summary error.

        Hop budget (``_visited`` / ``_depth``) is threaded through so
        fallbacks cannot reset cycle guards (audit M13).

        Returns:
            A tuple of ``(final_result, all_attempted_results)``.  The
            ``all_attempted_results`` list includes the primary result
            followed by each fallback result in order.
        """
        chain = FallbackChain(fallback_workers=fallback_chain)
        task_id = primary_result.task_id
        visited = _visited if _visited is not None else {}

        async def _dispatch_fallback(name: str) -> WorkerResult:
            fallback_worker = self.get_worker(name)
            if fallback_worker is None:
                return WorkerResult(
                    worker=name,
                    task_id=task_id,
                    status="error",
                    output="",
                    error=f"Worker '{name}' not found.",
                )
            results = await self._dispatch_worker(
                fallback_worker,
                prompt,
                context,
                timeout=timeout,
                validation_schema=validation_schema,
                trace_id=trace_id,
                _visited=visited,
                _depth=_depth + 1,
            )
            return results[-1]

        final_result = await chain.execute(
            primary_result, dispatch_worker=_dispatch_fallback
        )
        all_results = [primary_result] + list(chain.attempted_results)
        return final_result, all_results

    async def _dispatch_worker(
        self,
        worker: SwarmWorker,
        prompt: str,
        context: str | SwarmDispatchContext,
        *,
        timeout: float | None = None,
        validation_schema: dict[str, Any] | None = None,
        trace_id: str | None = None,
        _visited: dict[str, int] | None = None,
        _depth: int = 0,
    ) -> list[WorkerResult]:
        """Dispatch a worker and return all results (including handoff chain)."""
        from kazma_core.swarm.worker_dispatch import dispatch_worker as _dispatch_worker_impl

        return await _dispatch_worker_impl(
            self,
            worker,
            prompt,
            context,
            timeout=timeout,
            validation_schema=validation_schema,
            trace_id=trace_id,
            _visited=_visited,
            _depth=_depth,
        )


    async def _handle_handoff(
        self,
        *,
        handoff_req: HandoffRequest,
        source_worker: SwarmWorker,
        prompt: str,
        context: str | SwarmDispatchContext,
        timeout: float | None,
        validation_schema: dict[str, Any] | None,
        started: float,
        breaker: CircuitBreaker,
        trace_id: str | None = None,
        _visited: dict[str, int] | None = None,
        _depth: int = 0,
        admission: Any = None,
    ) -> list[WorkerResult]:
        """Process a handoff request from a worker.

        Dispatches to the target worker with accumulated context, records
        a :class:`HandoffRecord`, and returns all results (source + target chain).

        Includes cycle detection: tracks visit counts per worker. A worker
        may be revisited up to ``_MAX_VISITS`` times (allowing return
        handoffs A->B->A) before the handoff is aborted. The depth limit
        is the hard backstop against infinite recursion. Visits count by
        worker identity (:meth:`_handoff_identity`): a pool instance is its
        template, so a hop between two templates is counted however many
        instances it spawns.
        """
        # ── Cycle detection (handoff_guards) ─────────────────────
        if _visited is None:
            _visited = {}
        _register_handoff_visit(_visited, self._handoff_identity(source_worker))
        guard_err = _handoff_guard_error(
            source_worker=source_worker.name,
            target_worker=self._handoff_identity_for(handoff_req.target_worker),
            visited=_visited,
            depth=_depth,
            started=started,
        )
        if guard_err is not None:
            # Cycle/depth abort: count as failure for the source breaker so
            # half-open probes don't stick and we don't skip accounting.
            try:
                await asyncio.to_thread(breaker.record_failure, admission)
            except Exception:
                logger.warning("[SwarmEngine] could not record a handoff guard failure on a breaker",
                               exc_info=True)
                if hasattr(breaker, "release_probe"):
                    await asyncio.to_thread(breaker.release_probe)
            guard_err.tokens_used = handoff_req.tokens_used
            guard_err.cost = handoff_req.cost
            # The source's dispatch ends here too: it stayed in flight, and
            # the autoscaler never reaps a busy worker.
            self._release_handoff_source(source_worker, guard_err.status)
            return [guard_err]

        logger.info(
            "[SwarmEngine] worker '%s' handoff to '%s'",
            source_worker.name,
            handoff_req.target_worker,
        )
        record_swarm_handoff()

        # The Swarm page draws the chain from this event (swarm.js).
        self._emit_sse(
            getattr(context, "task_id", None) or "",
            "handoff",
            {"from": source_worker.name, "to": handoff_req.target_worker,
             "reason": handoff_req.reason},
        )

        # Emit a tracing span for the handoff.
        if trace_id:
            handoff_span = self._tracing_emitter.start_handoff_span(
                trace_id,
                from_worker=source_worker.name,
                to_worker=handoff_req.target_worker,
            )
            handoff_span.set_attribute("swarm.handoff.task", handoff_req.task[:200])
            self._tracing_emitter.end_span(handoff_span, status="ok")

        # Build accumulated context for the target worker.
        handoff_context = self._build_handoff_context(
            original_prompt=prompt,
            original_context=context,
            intermediate_results=handoff_req.context,
            blackboard=(
                context.blackboard
                if isinstance(context, SwarmDispatchContext)
                else None
            ),
        )
        # The target's task is the source worker's words: when the source
        # had read outside text, the target starts having read it, with the
        # real user's hosts (safety.outside_text_fetch.delegation_state).
        handoff_context = _with_outside_text(handoff_context, getattr(handoff_req, "outside_text", None))

        # Dispatch to the target worker (recursive, supports multi-hop chaining).
        target_results = await self._dispatch_worker_by_name_all(
            handoff_req.target_worker,
            handoff_req.task,
            handoff_context,
            timeout=timeout,
            validation_schema=validation_schema,
            trace_id=trace_id,
            _visited=_visited,
            _depth=_depth,
        )
        target_result = target_results[-1]

        # Record the handoff, naming the worker that ran (a template's name
        # runs on an instance spawned from it).
        handoff_record = HandoffRecord(
            from_worker=source_worker.name,
            to_worker=target_results[0].worker or handoff_req.target_worker,
            context_transferred=handoff_req.context,
            reason=handoff_req.reason,
        )

        # Build source worker result reflecting the handoff outcome. What the
        # source spent before it handed off is its own (the task's totals
        # sum every worker result).
        duration = perf_counter() - started
        if target_result.status == "success":
            source_result = WorkerResult(
                worker=source_worker.name,
                task_id=target_result.task_id,
                status="success",
                output=target_result.output,
                tokens_used=handoff_req.tokens_used,
                cost=handoff_req.cost,
                duration_seconds=duration,
                handoffs=[handoff_record],
            )
            outcome_ok = True
        else:
            source_result = WorkerResult(
                worker=source_worker.name,
                task_id=target_result.task_id,
                status="error",
                output="",
                error=target_result.error,
                tokens_used=handoff_req.tokens_used,
                cost=handoff_req.cost,
                duration_seconds=duration,
                handoffs=[handoff_record],
            )
            outcome_ok = False

        # The source's outcome, with its admission (SW-E11), and the shared
        # copy -- settings I/O -- in a thread (SW-E07).
        def _record_source(ok: bool = outcome_ok) -> None:
            if ok:
                breaker.record_success(admission)
            else:
                breaker.record_failure(admission)
            try:
                if hasattr(self, "_reliability") and hasattr(
                    self._reliability, "note_breaker_outcome"
                ):
                    self._reliability.note_breaker_outcome(source_worker.name)
                else:
                    breaker.persist_shared(source_worker.name)
            except Exception:
                logger.warning("[SwarmEngine] could not share the breaker of '%s'",
                               source_worker.name, exc_info=True)

        await asyncio.to_thread(_record_source)

        self._release_handoff_source(source_worker, source_result.status)
        return [source_result] + target_results

    def _release_handoff_source(self, source_worker: SwarmWorker, status: str) -> None:
        """End the handing-off worker's dispatch, whatever became of the hop.

        Its dispatch handed the work on instead of returning, so
        ``dispatch_worker`` never ends it: every ending of
        :meth:`_handle_handoff` must, or the worker stays in flight (busy)
        for good and the autoscaler never reaps it (SW-E12)."""
        source_worker.mark_completed(status)
        if self._autoscaler is not None:
            self._autoscaler.record_activity(source_worker.name)

    @staticmethod
    def _handoff_identity(worker: Any) -> str:
        """Who a worker is to the handoff cycle guard: a pool instance is its
        template (a hop to a template spawns a new instance each time)."""
        template = getattr(worker, "template_name", None)
        return template if isinstance(template, str) and template else str(worker.name)

    def _handoff_identity_for(self, name: str) -> str:
        """The guard's identity for the worker or template a handoff names."""
        worker = self.get_worker(name)
        return self._handoff_identity(worker) if worker is not None else name

    def _handoff_targets(self, source: SwarmWorker) -> tuple[HandoffTarget, ...]:
        """Who *source* may hand off to: the registered workers, and each
        template once (by its name; an instance is spawned from it), never
        itself."""
        seen = {self._handoff_identity(source)}
        targets: list[HandoffTarget] = []
        for worker in list(self._workers.values()):
            if getattr(worker, "auto_spawned", False) is True:
                continue  # offered as its template, below
            if worker.name in seen:
                continue
            seen.add(worker.name)
            role = worker.role or getattr(worker.capabilities, "role", "") or ""
            targets.append(HandoffTarget(worker.name, str(role)))
        scaler = self.get_autoscaler()
        for template in (scaler.list_templates() if scaler is not None else []):
            if template.name in seen:
                continue
            seen.add(template.name)
            targets.append(HandoffTarget(template.name, str(template.role or "")))
        return tuple(targets[:MAX_HANDOFF_TARGETS])

    def _handoff_offer(
        self, source: SwarmWorker, visited: dict[str, int] | None, depth: int,
    ) -> HandoffOffer:
        """What one dispatch of *source* is offered (Swarm audit SW-E13): the
        workers it may hand off to, and the cycle guard as
        :meth:`_handle_handoff` will apply it to a hop from this dispatch
        (``dispatch_worker`` passes ``depth + 1``; *visited* is the chain's
        live count)."""
        identity = self._handoff_identity(source)

        def _refusal(target: str) -> str | None:
            probe = dict(visited or {})
            _register_handoff_visit(probe, identity)
            refused = _handoff_guard_error(
                source_worker=source.name,
                target_worker=self._handoff_identity_for(target),
                visited=probe,
                depth=depth + 1,
                started=perf_counter(),
            )
            return refused.error if refused is not None else None

        return HandoffOffer(
            source=source.name,
            targets=lambda: self._handoff_targets(source),
            refusal=_refusal,
        )

    @staticmethod
    def _aggregate_outputs(worker_results: list[WorkerResult]) -> str | None:
        return _aggregate_outputs_impl(worker_results)

    @staticmethod
    def _overall_status(worker_results: list[WorkerResult]) -> str:
        return _overall_status_impl(worker_results)

    def _finalize_task(
        self,
        task: SwarmTask,
        worker_results: list[WorkerResult],
        status: str,
        duration_seconds: float,
        individual_opinions: list[WorkerResult] | None = None,
        aggregated_output: str | None = None,
        synthesized_output: str | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
        synthesis_tokens: int = 0,
        synthesis_cost: float = 0.0,
    ) -> TaskResult:
        """Record a task's ending. *synthesis_tokens* / *synthesis_cost* are
        the pattern's own model call (the Refiner, a synthesis: SW-E15),
        added to the workers' in the task's totals."""
        # Idempotent terminal finalize (audit H7): avoid double SSE/persist
        # when cancel() and CancelledError both race. The slot stays until
        # the ending write lands, so a second call in that window is the
        # same ending, not a task still to record.
        prior_status = getattr(task, "status", None)
        if (
            prior_status in TERMINAL_STATUSES
            and task.result is not None
            and self._task_has_ended(task)
            and (task.id not in self._active_tasks or task.id in self._endings_recorded)
        ):
            # A finished task is never reopened (SW-E03): a late "paused" from
            # a run the watchdog already ended used to bring it back.
            if status != getattr(task.result, "status", status):
                self._keep_as_evidence(task, status, error)
            return task.result

        # The slot stays until the ending is stored. An exception between the
        # status stamp and the write used to leave that slot held until
        # restart (2026-11-27): the ending is recorded first, and the slot is
        # released here unless the write took over the release.
        release_unless_the_write_owns_it = False
        try:
            task.status = _task_status_for(status)
            if status not in _RESULT_STATUS_TO_TASK:
                logger.warning("[SwarmEngine] task '%s' ended with an unknown status %r: recorded failed",
                               task.id, status)
            uncertain = status != "success" and any(
                not getattr(wr, "retry_safe", True) for wr in worker_results)
            if status == "partial" or uncertain:
                # What "completed" hides (SW-E08): only part of the work finished,
                # and a step that changed things did not finish.
                metadata = dict(metadata or {})
                metadata.setdefault("result_status", status)
                if uncertain:
                    metadata["effects_uncertain"] = True
                    metadata.setdefault("execution_outcome", "unknown")
                    if task.status == TaskStatus.COMPLETED:
                        # A step that changes things did not finish: the task did
                        # not complete, whatever part of it did.
                        task.status = TaskStatus.FAILED
                    tracker = self._effects.get(task.id)
                    if tracker is not None and tracker.tools:
                        metadata.setdefault("invoked_tools", list(tracker.tools))
            ending = task.status != TaskStatus.PAUSED
            if ending:
                self._endings_recorded.add(task.id)
                release_unless_the_write_owns_it = True
            task.completed_at = _utc_now_iso()

            # A paused task keeps its slot: it waits on a person.
            if ending:
                self._close_open_checkpoint(task.id)

            # Record per-worker metrics for any worker results not yet recorded.
            for wr in worker_results:
                self._metrics_collector.record_worker_result(wr)

            result = TaskResult(
                task_id=task.id,
                status=status,
                worker_results=worker_results,
                individual_opinions=list(individual_opinions or []),
                aggregated_output=aggregated_output,
                synthesized_output=synthesized_output,
                error=error,
                total_cost=sum(item.cost for item in worker_results) + float(synthesis_cost or 0.0),
                total_tokens=sum(item.tokens_used for item in worker_results) + int(synthesis_tokens or 0),
                duration_seconds=duration_seconds,
                metadata=dict(metadata or {}),
            )
            task.result = result
            _hist_record_task(
                self._task_history,
                self._task_lock,
                task,
                max_history=self._max_history,
            )

            # Emit lifecycle event for observers (SSE etc.)
            if status == "paused":
                checkpoint_data = (metadata or {}).get("checkpoint", {})
                self._emit_sse(
                    task.id,
                    "checkpoint",
                    {
                        "step": checkpoint_data.get("step", 0),
                        "needs_approval": True,
                        "output_preview": checkpoint_data.get("output_preview", ""),
                    },
                )
            else:
                self._emit_sse(
                    task.id,
                    "task_completed",
                    {"task_id": task.id, "result": result.to_dict()},
                )
                # A task from a chat app sends its ending back to that chat
                # (the chat's turn may be long over).
                from kazma_core.swarm.chat_delivery import deliver_finished_task

                deliver_finished_task(task, result)

            # Persist to SQLite when a task store is configured. The store's
            # transition table refuses a write from a superseded run or over a
            # finished row; that result is kept as evidence (SW-E03). The
            # admission slot is released when that write lands, not before.
            if self._task_store is not None:
                self._persist(task, status, error)
                release_unless_the_write_owns_it = False
            elif ending:
                self._release_admission_slot(task.id)
                release_unless_the_write_owns_it = False
            if ending:
                self._schedule_child_end_note(
                    task.id,
                    status,
                    error or synthesized_output or aggregated_output or "",
                    child_space=space_of_task(task),
                )
            return result
        finally:
            if release_unless_the_write_owns_it:
                self._release_admission_slot(task.id)

    def _schedule_child_end_note(self, child_id: str, status: str, summary: str, *, child_space: str = "") -> None:
        """Tell a parent long task this swarm child ended.

        *child_space* is the task's own space: an ending after a restart runs
        with no space bound, and the parent task is found only through it.

        Only a real ending calls this (a pause stays open). ``stop_gen`` stays
        unset, so the note uses the generation stored on the child entry.
        With no running loop the note is not sent; the ending is already stored.
        """
        cid = str(child_id or "").strip()
        if not cid:
            return
        state = str(status or "")
        text = str(summary or "")[:240]

        async def _send() -> None:
            try:
                from kazma_core.agent.child_run_tool import deliver_child_run_end_note

                await deliver_child_run_end_note("swarm", cid, state, summary=text, child_space=child_space)
            except (RuntimeError, ValueError, OSError, LookupError):
                logger.warning(
                    "[SwarmEngine] child-run end note failed for %s", cid, exc_info=True,
                )

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.warning(
                "[SwarmEngine] child-run end note for %s was not sent: no running loop",
                cid,
            )
            return
        try:
            from kazma_core.background import spawn_background

            spawn_background(_send(), name=f"swarm-child-end:{cid}")
        except (RuntimeError, ValueError, OSError):
            logger.warning(
                "[SwarmEngine] child-run end note for %s was not started",
                cid, exc_info=True,
            )

    def _release_admission_slot(self, task_id: str) -> None:
        """Drop *task_id*'s admission slot now that its ending is stored.

        The limit counts ``_active_tasks``. A row with no ``completed_at``
        still reads as running, so the slot is not free until the ending
        write has returned. A task that is running or paused is left: this
        run does not take its slot."""
        task = self._active_tasks.get(task_id)
        if task is not None and not task_has_ended(task, self._endings_recorded):
            return
        self._endings_recorded.discard(task_id)
        self._active_tasks.pop(task_id, None)
        self._task_handles.pop(task_id, None)

    def _release_if_ending_stored(self, task_id: str) -> None:
        """Release *task_id*'s slot when its ending is recorded and no later
        store write is still in flight (that write releases)."""
        if task_id not in self._endings_recorded:
            return
        newer = self._writes.get(task_id)
        if newer is not None and not newer.done():
            return
        self._release_admission_slot(task_id)

    def _release_ended_without_a_write(self, task_id: str) -> None:
        """Release *task_id* when its ending is recorded and no write is in flight.

        The ending write releases the slot when it returns. This is the safety
        for a finalize that raised before that write was scheduled
        (``reject_checkpoint`` calls it from ``finally``)."""
        task = self._active_tasks.get(task_id)
        if task is None or not self._task_has_ended(task):
            return
        write = self._writes.get(task_id)
        if write is not None and not write.done():
            return
        self._release_admission_slot(task_id)

    def _persist(self, task: SwarmTask, status: str = "", error: str | None = None) -> None:
        """Write *task* as it is now. With an event loop running the write
        runs in a thread (Swarm audit SW-E07: every task write ran on the
        loop), after the task's previous write; :meth:`_flush_writes` waits
        for it. A write the transition table refuses is kept as evidence.
        When this task's ending is recorded, the last write to finish
        releases its admission slot."""
        if self._task_store is None:
            return
        snapshot = SwarmTask.from_dict(task.to_dict())
        store = self._task_store

        def _write() -> None:
            # The task's own space (S4-01): an ending is written by whoever
            # ends it -- the watchdog, a shutdown, an auto-reject, another
            # person's dispatch that reaps a stale task.
            with statements_of(space_of_task(snapshot)):
                _written()

        def _written() -> None:
            # A lock or an absent database may pass: tried again, bounded
            # (Swarm tracker SQ04). A write that never lands is recorded for
            # the run's caller (_unsaved_ending): the work did not end as
            # stored, whatever its own status says.
            waits = list(_WRITE_RETRY_WAITS)
            while True:
                try:
                    written = store.persist_task(snapshot)
                except Exception as exc:
                    if waits and _store_error_passes(exc):
                        logger.info("[SwarmEngine] task '%s' not saved yet (%s): trying again",
                                    snapshot.id, exc)
                        time.sleep(waits.pop(0))
                        continue
                    logger.exception("[SwarmEngine] failed to persist task '%s'", snapshot.id)
                    record_swarm_failure("task_write")
                    if len(self._unsaved) >= _MAX_UNSAVED:
                        # The oldest note goes (another thread may be popping one).
                        with contextlib.suppress(RuntimeError, StopIteration):
                            self._unsaved.pop(next(iter(self._unsaved)), None)
                    self._unsaved[snapshot.id] = f"{type(exc).__name__}: {exc}"[:300]
                    return
                self._unsaved.pop(snapshot.id, None)
                if not written:
                    self._keep_as_evidence(snapshot, status or snapshot.status.value, error)
                return

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            _write()
            self._release_if_ending_stored(task.id)
            return
        previous = self._writes.get(task.id)

        async def _in_order() -> None:
            if previous is not None and not previous.done():
                await asyncio.wait({previous})
            await asyncio.to_thread(_write)
            # Before this task is marked done: a flush waiting on it must
            # already see the slot free. A newer write of this task owns
            # the release.
            if self._writes.get(task.id) is asyncio.current_task():
                self._writes.pop(task.id, None)
            self._release_if_ending_stored(task.id)

        from kazma_core.background import spawn_background

        write = spawn_background(_in_order(), name=f"swarm-persist:{task.id}")
        self._writes[task.id] = write

        def _done(finished: asyncio.Task, tid: str = task.id) -> None:
            # Cancelled before _in_order released: the slot must not stay.
            if self._writes.get(tid) is finished:
                self._writes.pop(tid, None)
            self._release_if_ending_stored(tid)

        write.add_done_callback(_done)

    async def _flush_writes(self, task_id: str) -> None:
        """Wait for *task_id*'s store writes so far (bounded)."""
        for _ in range(8):
            write = self._writes.get(task_id)
            if write is None or write.done():
                return
            await asyncio.wait({write}, timeout=_STOP_GRACE_S)

    def _persist_now(self, task: SwarmTask) -> None:
        """The checkpoint manager's pause write, ordered with the rest."""
        self._persist(task, "paused", None)

    def _keep_as_evidence(self, task: SwarmTask, status: str, error: str | None) -> None:
        """A late or superseded outcome: on the row as evidence, never as the
        task's result (Swarm audit SW-E03)."""
        logger.warning(
            "[SwarmEngine] task '%s': a %s outcome from run %s (generation %s) arrived after "
            "the task was recorded otherwise; kept as evidence",
            task.id, status, getattr(task, "run_id", ""), getattr(task, "generation", ""),
        )
        if self._task_store is None:
            return
        try:
            self._task_store.record_orphan(task.id, {
                "status": status,
                "error": error,
                "generation": int(getattr(task, "generation", 0) or 0),
                "run_id": getattr(task, "run_id", ""),
                "at": _utc_now_iso(),
            })
        except Exception:
            logger.warning("[SwarmEngine] could not keep the late outcome of '%s'", task.id, exc_info=True)
            record_swarm_failure("orphan_evidence")

    def _close_open_checkpoint(self, task_id: str) -> None:
        """Close the checkpoint of a paused pipeline that ended another way.

        Approve and reject close their own checkpoint. Cancel and the
        stale-task reaper end a paused pipeline too, and until 2026-09-25
        cancel left the checkpoint open: the panel kept offering Approve on
        a finished task, its auto-reject timer kept running, and its gate
        row stayed pending on the approvals list (the reaper dropped the
        entry but never settled the row). Every terminal finalize comes
        through here, so no ending can leave one behind.
        """
        if self._checkpoint_handler.close(task_id) is None:
            return
        logger.info(
            "[SwarmEngine] closed the open checkpoint of finished task '%s'", task_id
        )
        from kazma_core.swarm.checkpoint_manager import _gate_settle_pipeline

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No loop in this thread, so there is nothing to block.
            _gate_settle_pipeline(task_id, "deny")
            return
        from kazma_core.background import spawn_background

        spawn_background(
            asyncio.to_thread(_gate_settle_pipeline, task_id, "deny"),
            name=f"swarm-gate-settle:{task_id}",
        )

    @staticmethod
    def _build_handoff_context(
        *,
        original_prompt: str,
        original_context: str | SwarmDispatchContext,
        intermediate_results: str,
        blackboard: BlackboardStore | None = None,
    ) -> str | SwarmDispatchContext:
        """Build the accumulated context for a handoff target worker."""
        return _build_handoff_context_impl(
            original_prompt=original_prompt,
            original_context=original_context,
            intermediate_results=intermediate_results,
            blackboard=blackboard,
        )

    @staticmethod
    def _stamp_whose(task: SwarmTask) -> None:
        """Record whose *task* is, at its admission.

        Once Spaces is enforced and the admitting work is bound to a scope,
        that scope IS the task's: its space and person overwrite whatever the
        task arrived with, so no value carried in from a request or a copy
        can make a worker run as someone else (Spaces S1-15 review). Bound to
        nothing (a pipeline resumed after a restart, the durable path), the
        task keeps the space and person it was admitted with. Otherwise, as
        before Spaces: the tenant when the task has none, and the person when
        one is bound. ``require_tenant_id`` is asked only for a task with no
        tenant: asked for one that had it, it warned for nothing.
        """
        from kazma_core.spaces.scope import bound_asker, current_scope, spaces_enforced

        task.metadata = dict(task.metadata or {})
        bound = current_scope() if spaces_enforced() else None
        if bound is not None:
            task.metadata["tenant_id"] = bound.space_id
            if bound.asker:
                task.metadata["asker"] = bound.asker
            return
        if "tenant_id" not in task.metadata:
            from kazma_core.tenant_isolation import require_tenant_id

            task.metadata["tenant_id"] = require_tenant_id()
        asker = bound_asker()
        if asker and "asker" not in task.metadata:
            task.metadata["asker"] = asker

    @staticmethod
    def _build_dispatch_context(
        task: SwarmTask,
        *,
        blackboard: BlackboardStore | None = None,
        system_prompt: str = "",
    ) -> str | SwarmDispatchContext:
        """Build the context passed to worker.dispatch()."""
        return _build_dispatch_context_impl(
            task,
            blackboard=blackboard,
            system_prompt=system_prompt,
        )

    @staticmethod
    async def _build_result_metadata(
        blackboard: BlackboardStore | None = None,
    ) -> dict[str, Any]:
        return await _build_result_metadata_impl(blackboard)

    def _resolve_max_concurrent(self, task: SwarmTask) -> int:
        """Resolve the fan-out concurrency limit for a task."""
        configured_default = max(1, int(getattr(self.config, "max_concurrent", 5) or 5))
        return _resolve_max_concurrent_impl(task, configured_default)

    def _build_available_workers_list(self) -> list[dict[str, Any]]:
        """Build worker info dicts for the capability router, with what
        semantic routing describes a worker by (SW-E10): its system prompt,
        and an autoscaler instance's template."""
        infos = _build_available_workers_list_impl(self._workers)
        for info in infos:
            worker = self._workers.get(info["name"])
            info.setdefault("system_prompt", str(getattr(worker, "system_prompt", "") or ""))
            info.setdefault("template", str(getattr(worker, "template_name", "") or ""))
        return infos

    # ------------------------------------------------------------------
    # HITL Checkpoint management — state delegated to CheckpointManager
    # (P2-1 refactor). Resume/finalize logic stays on the engine.
    # ------------------------------------------------------------------

    def _handle_pipeline_checkpoint(
        self, *, task: SwarmTask, pattern_result: PatternExecution, started: float,
    ) -> TaskResult:
        """Handle a pipeline that paused at an HITL checkpoint."""
        return self._checkpoint_mgr.handle_pipeline_checkpoint(
            task=task, pattern_result=pattern_result, started=started,
        )

    def get_checkpoint_info(self, task_id: str) -> HITLCheckpoint | None:
        """Return checkpoint info for a paused task, or ``None``."""
        return self._checkpoint_mgr.get_checkpoint_info(task_id)

    def restore_paused_tasks(self) -> list[SwarmTask]:
        """Load paused tasks from the store so they can be resumed.

        They are tracked as PAUSED in-flight tasks (Swarm audit SW-E09), not
        in history alone: the history is an LRU, and a restored pipeline
        evicted from it could not be cancelled, and its reject was never
        saved -- it came back paused at every boot. Paused tasks do not count
        against admission."""
        restored = self._checkpoint_mgr.restore_paused_tasks()
        for task in restored:
            if task.status == TaskStatus.PAUSED:
                self._active_tasks.setdefault(task.id, task)
        return restored

    async def arm_pending_checkpoint_timeouts(self) -> int:
        """Arm checkpoint auto-reject timeouts deferred during sync-boot restore."""
        return await self._checkpoint_mgr.arm_pending_checkpoint_timeouts()

    @property
    def task_store(self) -> TaskStore | None:
        """Return the configured task store, or ``None``."""
        return self._task_store

    @property
    def metrics_collector(self) -> MetricsCollector:
        """Return the metrics collector."""
        return self._metrics_collector

    @property
    def tracing_emitter(self) -> TracingEmitter:
        """Return the tracing emitter."""
        return self._tracing_emitter

    async def approve_checkpoint(self, task_id: str, *, wait: bool = True) -> TaskResult | None:
        """Approve a paused HITL checkpoint and resume the pipeline.

        Returns the final ``TaskResult`` after the remaining pipeline steps
        complete, or ``None`` if no active checkpoint exists for *task_id*.
        """
        # Terminal-state guard (audit M-S1): a task reaped as TIMEOUT by the
        # watchdog used to keep its paused entry approvable — the approve
        # re-executed the remaining steps (real LLM spend) and the fresh
        # result was then silently discarded by _finalize_task's idempotency
        # guard. refuse to approve anything already terminal.
        try:
            existing = (await asyncio.to_thread(self._task_store.get_task, task_id)
                        if self._task_store else None)
        except Exception:
            # The admission compare-and-set still refuses a second run (SW-E03).
            logger.warning("[SwarmEngine] could not read task %s before approving it", task_id, exc_info=True)
            existing = None
        if existing is not None and getattr(existing, "status", None) in TERMINAL_STATUSES:
            logger.warning(
                "[SwarmEngine] approve_checkpoint refused for terminal task %s "
                "(status=%s) — stale card", task_id, existing.status,
            )
            self._close_open_checkpoint(task_id)
            return existing.result if getattr(existing, "result", None) is not None else None

        # The same admission as dispatch (SW-E05): a resumed pipeline runs, so
        # it needs a slot; with none free the checkpoint stays open.
        cap = self._at_capacity()
        if cap is not None and self._checkpoint_handler.get_checkpoint(task_id) is not None:
            logger.warning("[SwarmEngine] approve of '%s' deferred: swarm at capacity (%d)", task_id, cap)
            return TaskResult(
                task_id=task_id,
                status="failed",
                error=(f"Swarm at capacity ({cap} concurrent tasks). The checkpoint stays open: "
                       "approve again when a running task finishes."),
                metadata={"admission_denied": True, "max_concurrent_tasks": cap, "checkpoint_open": True},
            )

        # Temporal required and not available here: the resumed run could
        # not start, so nothing is claimed and the checkpoint stays open
        # (SW-E16). Decided before the approval is recorded: a recorded one
        # would end the pipeline unrun.
        from kazma_core.swarm.durable import durable_ready, durable_required

        if durable_required() and self._checkpoint_handler.get_checkpoint(task_id) is not None:
            ready, problem = durable_ready()
            if not ready:
                logger.warning("[SwarmEngine] approve of '%s' deferred: %s", task_id, problem)
                return TaskResult(
                    task_id=task_id, status="failed",
                    error=(f"{problem} Nothing resumed and the checkpoint stays open: approve again "
                           "once Temporal is back."),
                    metadata={"checkpoint_open": True, "code": "temporal_unavailable"},
                )

        entry = self._checkpoint_handler.try_claim(task_id, "approving")
        if entry is None:
            return None

        checkpoint = entry.checkpoint
        task = entry.task
        worker_results = list(entry.worker_results)
        blackboard_data = dict(entry.blackboard_data)

        self._checkpoint_handler._cancel_timeout_if_foreign(entry)

        # PAUSED -> RUNNING at the next generation, recorded before anything
        # resumes (SW-E03, SW-E05): a second approval of this checkpoint --
        # another tab, another process -- finds the generation taken.
        paused_as = (task.status, task.generation, task.run_id, task.started_at)
        task.status = TaskStatus.RUNNING
        task.generation = int(task.generation or 0) + 1
        task.run_id = _new_run_id()
        task.started_at = _utc_now_iso()  # the resumed run's own watchdog start
        from kazma_core.spaces.scope import spaces_enforced

        if spaces_enforced():
            # A pipeline paused before Spaces names no space: it goes on as
            # the owner's, whose it is (N19). Its workers run in the space the
            # task carries, and with none they refuse and it ends failed.
            task.metadata = {**(task.metadata or {}), "tenant_id": space_of_task(task)}
        self._active_tasks[task.id] = task
        with contextlib.suppress(TypeError, ValueError):  # the watchdog says it
            self._steady_start(task.id, task.started_at)
        try:
            held = await self._admit_to_store(task, must_record=True)
        except asyncio.CancelledError:
            # The approval was stopped (a shutdown, the approving request
            # gone) while its write ran: nothing resumed, so the checkpoint
            # is offered again once the write's outcome is known.
            await self._approval_stopped_at_admission(entry, task, paused_as)
            raise
        if held is not None and (held.metadata or {}).get("admission_unrecorded"):
            # The store did not take the approval: nothing resumes, and the
            # checkpoint is pending again, its auto-reject armed again.
            task.status, task.generation, task.run_id, task.started_at = paused_as
            entry.claim = "pending"
            timeout = (task.metadata or {}).get("checkpoint_timeout")
            if timeout and float(timeout) > 0:
                self._checkpoint_mgr._arm_checkpoint_timeout(task.id, float(timeout))
            return held
        if held is not None:
            # Another run resumed this checkpoint first: it owns the task now.
            self._active_tasks.pop(task.id, None)
            self._checkpoint_handler.close(task_id)
            return held

        checkpoint.status = "approved"
        checkpoint.needs_approval = False
        logger.info(
            "[SwarmEngine] checkpoint approved for pipeline '%s' at step %d, resuming",
            task_id,
            checkpoint.step,
        )
        # Gate registry (P4): record the decision. Best-effort.
        try:
            from kazma_core.swarm.checkpoint_manager import _gate_settle_pipeline

            await asyncio.to_thread(_gate_settle_pipeline, task_id, "approve")
        except Exception:
            logger.warning("[SwarmEngine] gate settle failed for '%s'", task_id, exc_info=True)

        # Remove from paused state before resuming.
        self._checkpoint_mgr.pop_paused_entry(task_id)

        next_step = checkpoint.step + 1
        return await self._run_owned(
            task,
            lambda: self._resume_run(task, next_step, worker_results, blackboard_data),
            resumed=True,
            wait=wait,
        )

    async def _resume_run(
        self,
        task: SwarmTask,
        next_step: int,
        worker_results: list[WorkerResult],
        blackboard_data: dict[str, Any],
    ) -> TaskResult:
        """An approved pipeline's resumed run: through Temporal when the
        durable path is on (SW-E16: approved resumes take the durable path,
        a workflow of their own), in process otherwise -- ``_resume`` either
        way."""
        from kazma_core.swarm.durable import (
            durable_enabled,
            durable_required,
            in_durable_activity,
            run_via_durable,
        )

        if (durable_enabled() or durable_required()) and not in_durable_activity():
            started = perf_counter()
            try:
                return await run_via_durable(self, task, started, None,
                                             resume=(next_step, worker_results, blackboard_data))
            except asyncio.CancelledError:
                return self._interrupted(task, started)
        return await self._resume(task, next_step, worker_results, blackboard_data)

    async def _journal_step(self, task: SwarmTask, step: int, state: str) -> None:
        """Record a resumed step's begin and commit on the task's row, under
        its generation (SW-E01): a run that dies mid-step leaves "begun" and
        is held as an unknown outcome at the next boot, never resumed or
        offered again (its row is RUNNING, not PAUSED)."""
        task.metadata = dict(task.metadata or {})
        task.metadata["step_journal"] = {
            "step": int(step), "state": state, "generation": int(task.generation or 0),
            "at": _utc_now_iso(),
        }
        if self._task_store is None:
            return
        try:
            with statements_of(space_of_task(task)):
                written = await asyncio.to_thread(self._task_store.persist_task, task)
        except Exception:
            # The step runs: the row is RUNNING (its admission), so a crash in
            # it is still held as unknown at the next start; only which step
            # it stopped in is lost (SQ04: was a WARNING, never counted).
            logger.warning("[SwarmEngine] could not journal step %d of '%s'", step, task.id, exc_info=True)
            record_swarm_failure("step_journal")
            return
        if not written:
            # Refused by the transition table (roadmap theme 1): a newer run
            # owns the row, or it is finished. Said, not taken for journaled.
            logger.warning("[SwarmEngine] the store refused the journal of step %d of '%s' "
                           "(a newer run owns its row, or it is finished)", step, task.id)
            record_swarm_failure("step_journal")

    async def _resume(
        self,
        task: SwarmTask,
        next_step: int,
        worker_results: list[WorkerResult],
        blackboard_data: dict[str, Any],
    ) -> TaskResult:
        """The resumed pipeline, as the engine's own run of the task."""
        started = perf_counter()
        try:
            pattern_result = await resume_pipeline(
                task,
                starting_step=next_step,
                worker_results=worker_results,
                blackboard_data=blackboard_data,
                dispatch_worker_by_name=self._dispatch_worker_by_name,
                on_step=self._journal_step,
            )
        except PipelineConfigurationError as exc:
            return self._finalize_task(
                task,
                worker_results=worker_results,
                status="failed",
                error=str(exc),
                duration_seconds=perf_counter() - started,
            )
        except asyncio.CancelledError:
            return self._interrupted(task, started)
        except Exception as exc:
            logger.exception("[SwarmEngine] resumed pipeline '%s' failed", task.id)
            return self._finalize_task(
                task,
                worker_results=worker_results,
                status="failed",
                error=str(exc),
                duration_seconds=perf_counter() - started,
            )

        # If the resumed pipeline hit another checkpoint, handle it.
        if pattern_result.status == "paused":
            return self._handle_pipeline_checkpoint(
                task=task,
                pattern_result=pattern_result,
                started=started,
            )

        return self._finalize_task(
            task,
            worker_results=pattern_result.worker_results,
            status=pattern_result.status,
            aggregated_output=pattern_result.aggregated_output,
            synthesized_output=pattern_result.synthesized_output,
            error=pattern_result.error,
            duration_seconds=perf_counter() - started,
            metadata=pattern_result.metadata,
            synthesis_tokens=pattern_result.synthesis_tokens,
            synthesis_cost=pattern_result.synthesis_cost,
        )

    async def reject_checkpoint(
        self,
        task_id: str,
        reason: str = "Checkpoint rejected by user",
    ) -> TaskResult | None:
        """Reject a paused HITL checkpoint and abort the pipeline.

        Returns the finalized ``TaskResult`` with ``status="failed"``, or
        ``None`` if *task_id* is neither at a checkpoint nor paused. A paused
        task with no checkpoint pending is closed the same way.

        The ending write releases the admission slot. If recording that ending
        raises before the write is scheduled, the slot is released here, and
        only when no store write is still in flight.

        The checkpoint handler stamps ``failed`` on the shared task before
        this save. That stamp is this reject, not an ending already recorded:
        judging it used to skip the save, and the row stayed paused
        (2026-09-25). An ending recorded before this call is left as it is.
        """
        try:
            # "Already terminally finalized" is decided BEFORE the handler runs.
            # ``_checkpoint_handler.reject`` marks the shared task object failed
            # and gives it a result, and judging afterwards took this reject's own
            # change for an earlier terminal record: a pipeline restored after a
            # restart (in history, not in _active_tasks) was never saved as
            # rejected, and came back paused at every boot. Live 2026-09-25: four
            # rejected with 200s, still ``paused`` in Postgres.
            _before = _hist_get_task(self._task_history, self._task_lock, task_id)
            _already_final = (
                _before is not None
                and getattr(_before, "status", None) in TERMINAL_STATUSES
                and getattr(_before, "result", None) is not None
            )
            result = await self._checkpoint_handler.reject(task_id, reason=reason)
            if (
                result is None
                and _before is not None
                and getattr(_before, "status", None) == TaskStatus.PAUSED
            ):
                # Paused with no checkpoint pending: nothing can approve or resume
                # it. Product code only pauses a pipeline together with its
                # checkpoint (CheckpointManager.handle_pipeline_checkpoint); the
                # live store had one such row, left by a 2026-08-14 test run.
                # Rejecting closes it, where the route used to answer "not found"
                # for a task that exists.
                result = TaskResult(
                    task_id=task_id,
                    status="failed",
                    error=f"{reason} (no checkpoint was pending)",
                )
            if result is not None:
                # Gate registry (P4): record the rejection. Best-effort.
                try:
                    from kazma_core.swarm.checkpoint_manager import (
                        _gate_settle_pipeline,
                    )

                    await asyncio.to_thread(_gate_settle_pipeline, task_id, "deny")
                except Exception:
                    logger.warning("[SwarmEngine] could not settle the gate row of rejected task '%s'",
                                   task_id, exc_info=True)
                    record_swarm_failure("gate_settle")
                # Paused tasks stay in _active_tasks until reject/resume. The
                # handler has already stamped this reject on the shared task,
                # so its status is terminal before the save. That stamp is not
                # an ending recorded earlier. Skip only an id recorded before
                # this call: a second "failed" would sit beside a success
                # whose write is still in flight.
                active = self._active_tasks.get(task_id)
                recorded_before = active is not None and active.id in self._endings_recorded
                if active is not None and not (
                    self._task_has_ended(active) and recorded_before
                ):
                    self._finalize_task(
                        active,
                        worker_results=list(getattr(result, "worker_results", None) or []),
                        status="failed",
                        error=reason,
                        duration_seconds=float(getattr(result, "duration_seconds", 0.0) or 0.0),
                        aggregated_output=getattr(result, "aggregated_output", None),
                        metadata=dict(getattr(result, "metadata", None) or {}),
                    )
                elif active is None:
                    # Update task history with the failed result — unless the
                    # task already carried a terminal record BEFORE this reject
                    # (reaped/cancelled while paused): overwriting would persist a
                    # SECOND terminal result for the same task (deep-audit
                    # 2026-08-19). See _already_final above for why "before".
                    if _already_final:
                        logger.debug(
                            "[SwarmEngine] reject_checkpoint('%s'): task already "
                            "terminally finalized (status=%s) — skipping duplicate persist",
                            task_id,
                            getattr(_before, "status", None),
                        )
                    else:
                        def _mark_failed(task: SwarmTask) -> None:
                            task.status = TaskStatus.FAILED
                            task.result = result
                            # The handler stamps this for a checkpointed task; a
                            # task with no checkpoint ends here and must say when,
                            # or retention dates it by its creation.
                            task.completed_at = task.completed_at or _utc_now_iso()

                        updated = _hist_update_task(
                            self._task_history,
                            self._task_lock,
                            task_id,
                            _mark_failed,
                            max_history=self._max_history,
                        )
                        if updated is not None:
                            self._persist(updated, "failed", reason)
                        else:
                            # If task not in history, store the result directly.
                            self._checkpoint_mgr.complete_pipeline(task_id, result)
                # The ending write releases the slot. Flush waits until it has,
                # so a reject does not free the slot while the row is still open.
                await self._flush_writes(task_id)
            return result
        finally:
            # A finalize that raised never scheduled the write. Releasing while
            # a write is in flight would free the slot before ``completed_at``
            # is stored.
            self._release_ended_without_a_write(task_id)

    # ------------------------------------------------------------------
    # Reliability layer — delegated to ReliabilityRegistry (P2-1 refactor)
    # ------------------------------------------------------------------

    def get_circuit_breaker(self, worker_name: str) -> CircuitBreaker:
        """Return (or create) the circuit breaker for a worker."""
        return self._reliability.get_circuit_breaker(worker_name)

    def reset_circuit_breaker(self, worker_name: str) -> CircuitBreaker:
        """Manually reset a worker's circuit breaker to closed state."""
        return self._reliability.reset_circuit_breaker(worker_name)

    def get_retry_policy(self, worker_name: str) -> RetryPolicy:
        """Return the retry policy for a worker (or the default)."""
        return self._reliability.get_retry_policy(worker_name)

    def set_retry_policy(self, worker_name: str, policy: RetryPolicy) -> None:
        """Set a per-worker retry policy."""
        self._reliability.set_retry_policy(worker_name, policy)

    def set_circuit_breaker_config(
        self, worker_name: str, *,
        failure_threshold: int = 5, cooldown_seconds: float = 60.0,
    ) -> CircuitBreaker:
        """Create or reconfigure a per-worker circuit breaker."""
        return self._reliability.set_circuit_breaker_config(
            worker_name, failure_threshold=failure_threshold, cooldown_seconds=cooldown_seconds,
        )

    def get_circuit_breaker_status(self, worker_name: str) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of a worker's circuit breaker."""
        return self._reliability.get_circuit_breaker_status(worker_name)

    def get_all_circuit_breaker_status(self) -> dict[str, dict[str, Any]]:
        """Return circuit breaker status for all registered workers."""
        return self._reliability.get_all_circuit_breaker_status()

    def get_timeout_guard(
        self, worker_name: str, task_timeout: float | None = None,
    ) -> TimeoutGuard:
        """Return (or create) the timeout guard for a worker."""
        return self._reliability.get_timeout_guard(worker_name, task_timeout)

    def set_timeout_guard(self, worker_name: str, guard: TimeoutGuard) -> None:
        """Set a per-worker timeout guard."""
        self._reliability.set_timeout_guard(worker_name, guard)

    def get_output_validator(
        self, worker_name: str, task_schema: dict[str, Any] | None = None,
    ) -> OutputValidator | None:
        """Return the output validator for a worker or task schema."""
        return self._reliability.get_output_validator(worker_name, task_schema)

    def set_output_validator(self, worker_name: str, validator: OutputValidator) -> None:
        """Set a per-worker output validator."""
        self._reliability.set_output_validator(worker_name, validator)

    def get_bounded_concurrency(self, task_max_concurrent: int | None = None) -> BoundedConcurrency:
        """Return a BoundedConcurrency instance for the given concurrency limit."""
        return self._reliability.get_bounded_concurrency(task_max_concurrent)

    # ------------------------------------------------------------------
    # Phonebook — delegated to WorkerPhonebook (P2-1 refactor)
    # -----------------------------------------------------------------

    def summon(self, worker_name: str) -> SwarmWorker | None:
        """Instantiate a worker from the WorkerRegistry by name."""
        return self._phonebook.summon(worker_name)

    async def dispatch_by_name(self, worker_name: str, task: str) -> dict[str, Any]:
        """Dispatch *task* to one worker by name, through :meth:`dispatch`
        (Swarm audit SW-E06: it ran a summoned worker outside admission, the
        RUNNING row and cancellation). The task carries the fenced memory
        context (:func:`phonebook.memory_context`); a name the engine does not
        hold is summoned from the WorkerRegistry and registered first."""
        from kazma_core.swarm.phonebook import memory_context

        if self.get_worker(worker_name) is None:
            summoned = self._phonebook.summon(worker_name)
            if summoned is not None:
                self._workers.setdefault(worker_name, summoned)
        prompt = await memory_context(worker_name, task)
        result = await self.dispatch(SwarmTask(prompt=prompt, workers=[worker_name]))
        if result.worker_results:
            return result.worker_results[0].to_dict()
        return {"worker": worker_name, "task_id": result.task_id, "status": result.status,
                "output": "", "error": result.error}
