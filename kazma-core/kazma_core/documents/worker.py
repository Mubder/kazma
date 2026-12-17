"""Bounded asynchronous orchestration for durable document jobs."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from . import telemetry
from kazma_core.db.pg_helpers import store_errors
from kazma_core.spaces.row_work import SpaceErasing, statements_of, work_of_async
from kazma_core.spaces.scope import NoSpaceBound

from .cancellation import call_with_cancel
from .errors import DocumentParseError, infrastructure_errors, storage_full
from .jobs import (
    DocumentJobRecord,
    DocumentJobRepository,
    JobConflictError,
)
from .models import DocumentJobState, PublishedParse

logger = logging.getLogger(__name__)

#: Seconds to wait for worker tasks to honour ``cancel()`` during shutdown.
#:
#: Deliberately short and deliberately BOUNDED. These tasks park in
#: ``asyncio.to_thread(claim_next)``, and cancelling a task on a thread only
#: marks it — the exception lands when the thread returns. An unbounded wait
#: here therefore hangs the whole process on a stuck claim instead of shutting
#: it down, which is what CI's ``TestClient.__exit__ -> wait_shutdown``
#: timeout has been every run since 2026-09-19.
_CANCEL_GRACE_SECONDS = 2.0

__all__ = [
    "DocumentProcessingError",
    "DocumentWorker",
    "DocumentWorkerManager",
    "PermanentDocumentError",
    "StageContext",
    "StageHandler",
    "StageResult",
    "TransientDocumentError",
    "ValidationPolicyError",
]

_PROCESSING_STATES = frozenset(
    {
        DocumentJobState.VALIDATING,
        DocumentJobState.PARSING,
        DocumentJobState.OCR_RUNNING,
        DocumentJobState.NORMALIZING,
        DocumentJobState.INDEXING,
        DocumentJobState.VERIFYING,
    }
)


class DocumentProcessingError(RuntimeError):
    """Base error carrying a safe durable error code and message."""

    transient = False

    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message


class PermanentDocumentError(DocumentProcessingError):
    """A permanent parser or policy failure."""


class ValidationPolicyError(PermanentDocumentError):
    """A permanent document-validation policy rejection."""


class TransientDocumentError(DocumentProcessingError):
    """A retryable worker, parser, or infrastructure failure."""

    transient = True


class _SpaceArriving(Exception):
    """The job's space is being brought in from another install: the job is
    given back, never failed."""


class _StageAbandoned(Exception):
    """The worker left a stage that stopped making progress (its lease runs
    out; the queue's recovery takes the job over)."""


#: How long a job of an arriving space waits before it is claimed again.
_ARRIVING_WAIT_S = 30.0
#: How long a job waits when whose it is could not be read, or its space is
#: being erased.
_IDENTITY_WAIT_S = 30.0
#: The longest it waits: each time it is given back for the same reason the
#: wait doubles, or an erase stopped half way would write two job events every
#: 30 seconds.
_MAX_GIVEN_BACK_WAIT_S = 300.0
#: The shortest a stage may go without progress by default (``stall_seconds``).
_MIN_STALL_S = 600.0
#: How long a stalled stage is given to stop by itself before its worker
#: leaves it (its thread cannot be killed; the lease it no longer renews
#: fences what it writes).
_STALL_GRACE_S = 5.0


def _said_after_commit(run: asyncio.Future, job_id: object) -> None:
    """Say how a stage's post-commit work ended, when it failed."""
    if run.cancelled():
        return
    exc = run.exception()
    if exc is not None:
        logger.error("Document stage's work after its transition failed job=%s error_type=%s; "
                     "the next read repairs it", job_id, type(exc).__name__)


@dataclass(frozen=True, slots=True)
class StageResult:
    """The canonical state reached by a successful stage handler.

    ``after_commit``: work done once the transition to *next_state* is
    committed by this worker, and only then (in a thread; a failure is
    logged, the next reader repairs it): the verified parse is published
    when its job is ready, never before.

    ``publication``: the parse the verification approved (its attempt and
    the SHA-256 of its exact bytes), recorded by the transition to ready in
    the same transaction (recheck 3): the one proof of which parse is the
    version's.
    """

    next_state: DocumentJobState
    stage: str | None = None
    after_commit: Callable[[], object] | None = None
    publication: PublishedParse | None = None


class StageContext:
    """Thread-safe cooperative cancellation signal for a stage handler, and
    the stage's progress (:meth:`note_progress`): the worker renews a lease
    only while its stage makes progress (:attr:`DocumentWorker.stall_seconds`)."""

    __slots__ = ("_cancelled", "progress_at")

    def __init__(self, cancelled: threading.Event) -> None:
        self._cancelled = cancelled
        #: When the stage last made progress (``time.monotonic``): its start,
        #: then each :meth:`note_progress`.
        self.progress_at = time.monotonic()

    def note_progress(self) -> None:
        """The stage moved on (an OCR run finished, a step ended)."""
        self.progress_at = time.monotonic()

    def cancellation_requested(self) -> bool:
        return self._cancelled.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancellation_requested():
            raise TransientDocumentError(
                "cooperative_cancel", "Document processing was cancelled"
            )


class StageHandler(Protocol):
    """Synchronous handler executed off the API event-loop thread."""

    def __call__(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult: ...


class DocumentWorker:
    """Poll and execute document stages with bounded concurrency and leases."""

    def __init__(
        self,
        repository: DocumentJobRepository,
        handlers: Mapping[DocumentJobState, StageHandler],
        *,
        concurrency: int = 2,
        poll_interval: float = 0.25,
        lease_seconds: float = 60.0,
        heartbeat_interval: float | None = None,
        owner: str | None = None,
        tenant_id: str | None = None,
        shutdown_grace_seconds: float = 30.0,
        stall_seconds: float | None = None,
    ) -> None:
        if isinstance(concurrency, bool) or int(concurrency) <= 0:
            raise ValueError("concurrency must be a positive integer")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        heartbeat = heartbeat_interval or max(0.1, lease_seconds / 3)
        if heartbeat <= 0 or heartbeat >= lease_seconds:
            raise ValueError("heartbeat_interval must be positive and below lease_seconds")
        if shutdown_grace_seconds <= 0:
            raise ValueError("shutdown_grace_seconds must be positive")
        if stall_seconds is not None and stall_seconds <= heartbeat:
            raise ValueError("stall_seconds must be longer than the heartbeat")
        self._repository = repository
        self._handlers = {
            DocumentJobState(state): handler for state, handler in handlers.items()
        }
        self._concurrency = int(concurrency)
        self._poll_interval = float(poll_interval)
        self._lease_seconds = float(lease_seconds)
        self._heartbeat_interval = float(heartbeat)
        self._owner = owner or f"document-worker-{uuid.uuid4()}"
        self._tenant_id = tenant_id
        self._shutdown_grace_seconds = float(shutdown_grace_seconds)
        #: How long a stage may go without progress before its lease is left
        #: to run out (:meth:`_heartbeat`): a host-side step that hangs (a
        #: copy, a scan) kept its lease renewed for ever, and the job with it.
        self.stall_seconds = float(stall_seconds) if stall_seconds else max(_MIN_STALL_S, 10 * float(lease_seconds))
        self._stop_event = asyncio.Event()
        #: (job, reason) -> how often it was given back (said the first time).
        self._given_back: dict[tuple[str, str], int] = {}
        self._tasks: list[asyncio.Task[None]] = []

    @property
    def running(self) -> bool:
        return bool(self._tasks) and any(not task.done() for task in self._tasks)

    @property
    def owner(self) -> str:
        return self._owner

    async def start(self) -> None:
        """Run startup recovery and begin the bounded poll loops."""
        if self.running:
            raise RuntimeError("document worker is already running")
        self._stop_event.clear()
        recovered = await asyncio.to_thread(
            self._repository.recover_expired_leases, tenant_id=self._tenant_id
        )
        if recovered:
            logger.info("Recovered %d expired document jobs", recovered)
        self._tasks = [
            asyncio.create_task(
                self._worker_loop(index),
                name=f"document-worker-{index}",
            )
            for index in range(self._concurrency)
        ]

    async def stop(self) -> None:
        """Stop new claims, await active work, then cancel and await stragglers.

        **Both waits are bounded.** The second one was not, and that is a hang
        rather than a slow shutdown, because ``cancel()`` cannot reach these
        tasks: ``_worker_loop`` blocks in ``asyncio.to_thread(claim_next)``,
        and a thread is not cancellable. Cancelling a task parked on
        ``to_thread`` only marks it — the exception is delivered when the
        thread returns, so if ``claim_next`` is itself stuck (a held SQLite
        write lock, a slow Postgres round trip) the follow-up
        ``gather(*tasks)`` waits forever.

        Forever, in ``TestClient.__exit__`` -> ``wait_shutdown`` ->
        ``Future.result()``, is what CI has been failing on since 2026-09-19:
        every run red, "0 failed" in the totals, the job exiting 1 on a
        teardown timeout rather than an assertion. ``docs/KNOWN_GAPS.md``
        attributes that hang to a vault tripwire and the tripwire was reverted
        to stop it; the tripwire has been gone for days and the hang is still
        here on every commit, so the attribution was wrong and a safety
        feature was removed for a cause it did not have.

        A stuck thread cannot be forced, so after the grace period the honest
        thing is to stop WAITING on it, say so, and let the process exit. The
        jobs are durable: pending rows resume on the next boot via lease
        recovery, which is the whole reason this is allowed to be
        best-effort.
        """
        self._stop_event.set()
        tasks = list(self._tasks)
        if not tasks:
            return
        # The jobs these loops hold go back now, on the attempt they had, and
        # their stages are stopped (FA-264, FA-261): a graceful stop is not the
        # job's failure, and waiting up to the grace for an OCR stage ran a
        # reload past the guard's 60 s. The stage's result after this is
        # refused by the store (the lease is gone): the job runs again from
        # the start of its stage at the next boot.
        if await self._release_leases():
            for task in tasks:
                task.cancel()
        try:
            # ``asyncio.wait``, NOT ``asyncio.wait_for``, in BOTH phases.
            #
            # This is the whole fix and it is easy to get wrong — the first
            # attempt here used ``wait_for`` and still hung. ``wait_for``
            # CANCELS its inner awaitable when the timeout fires and then
            # AWAITS that cancellation to complete, so wrapping an
            # uncancellable task in ``wait_for`` reproduces exactly the hang
            # it was meant to bound. ``asyncio.wait`` returns the pending set
            # and leaves it alone, which is what "abandon it" requires.
            _done, pending = await asyncio.wait(
                tasks, timeout=self._shutdown_grace_seconds
            )
            if pending:
                for task in pending:
                    task.cancel()
                # A brief second chance: enough for a task sitting on a real
                # await point to process its cancellation, not enough to hang
                # the process on one that is parked in a thread.
                _done2, still_pending = await asyncio.wait(
                    pending, timeout=_CANCEL_GRACE_SECONDS
                )
                if still_pending:
                    logger.warning(
                        "[documents.worker] %d worker task(s) did not stop "
                        "within %.1fs of cancellation and are abandoned; they "
                        "are parked in asyncio.to_thread(claim_next), which "
                        "cancellation cannot interrupt. In-flight jobs resume "
                        "on next boot via lease recovery.",
                        len(still_pending),
                        _CANCEL_GRACE_SECONDS,
                    )
        finally:
            self._tasks.clear()

    async def _release_leases(self) -> int:
        """Give back the jobs this worker's loops hold; how many. Bounded:
        the store's call runs in a thread, which a stop does not wait past
        ``_CANCEL_GRACE_SECONDS``."""
        release = getattr(self._repository, "release_leases", None)
        if release is None:
            return 0
        owners = [f"{self._owner}:{index}" for index in range(self._concurrency)]
        task = asyncio.ensure_future(asyncio.to_thread(release, owners))
        done, _ = await asyncio.wait({task}, timeout=_CANCEL_GRACE_SECONDS)
        if not done:
            logger.warning("[documents.worker] releasing leases did not finish in %.1fs; the "
                           "jobs resume when their leases expire", _CANCEL_GRACE_SECONDS)
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            return 0
        try:
            released = int(task.result())
        except store_errors() as exc:
            logger.warning("[documents.worker] leases not released (%s); the jobs resume when "
                           "their leases expire", type(exc).__name__)
            return 0
        if released:
            logger.info("[documents.worker] gave back %d job(s) for the restart, on the same "
                        "attempt", released)
        return released

    async def _worker_loop(self, index: int) -> None:
        owner = f"{self._owner}:{index}"
        # A claim that fails fails on every poll while its store is away: one
        # WARNING when it starts and one line when claims work again, not an
        # ERROR per poll (FA-202: a pool outage wrote one a second per worker).
        failing_since: float | None = None
        failures = 0
        while not self._stop_event.is_set():
            try:
                job = await asyncio.to_thread(
                    self._repository.claim_next,
                    owner=owner,
                    lease_seconds=self._lease_seconds,
                    tenant_id=self._tenant_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failures += 1
                if failing_since is None:
                    failing_since = time.monotonic()
                    logger.warning(
                        "Document claims failing worker=%s error_type=%s; retrying every "
                        "poll, said again when they work",
                        owner,
                        type(exc).__name__,
                    )
                else:
                    logger.debug("Document claim failed worker=%s error_type=%s",
                                 owner, type(exc).__name__)
                await self._wait_for_poll()
                continue
            if failing_since is not None:
                logger.info(
                    "Document claims work again worker=%s after %.0fs (%d failed polls)",
                    owner, time.monotonic() - failing_since, failures,
                )
                failing_since, failures = None, 0
            if job is None:
                await self._wait_for_poll()
                continue
            try:
                await self._process_claimed(job, owner)
            except store_errors() as exc:
                # A store error while recording the outcome (the transition,
                # the failure, the refresh) used to end this loop for good: a
                # database blip silently removed a worker until restart. The
                # job keeps its lease, which expires and is recovered exactly
                # once; this loop carries on with other work.
                logger.error(
                    "Document job outcome could not be recorded worker=%s job=%s "
                    "error_type=%s; the job resumes when its lease expires",
                    owner,
                    job.id,
                    type(exc).__name__,
                )
                await self._wait_for_poll()

    async def _wait_for_poll(self) -> None:
        try:
            await asyncio.wait_for(
                self._stop_event.wait(), timeout=self._poll_interval
            )
        except TimeoutError:
            pass

    async def _process_claimed(self, job: DocumentJobRecord, owner: str) -> None:
        """Run *job*'s stages, its heartbeat and its outcome in its own space
        (S4-01): the person who asked, else the space's own account. They ran
        with no space bound, or the one of whoever started the workers."""
        from kazma_core.spaces.identity import IdentityUnavailable
        from kazma_core.spaces.scope import spaces_enforced
        from kazma_core.spaces.space_move import importing_spaces

        try:
            # The import journal first, then the identity store
            # (``importing_spaces`` says why): the other way round, a space
            # recorded in between read as no space at all, and its job was
            # rejected for good.
            arriving = await asyncio.to_thread(importing_spaces) if spaces_enforced() else frozenset()
            its_space = await work_of_async(job.tenant_id, job.actor_id)
        except IdentityUnavailable:
            # Whose job it is cannot be read.
            await self._not_worked_on(job, owner, "identity_unavailable", _IDENTITY_WAIT_S)
        except SpaceErasing:
            await self._not_worked_on(job, owner, "space_erasing", _IDENTITY_WAIT_S)
        except NoSpaceBound:
            if job.tenant_id in arriving:
                # Recorded last, when the import has brought its rows in.
                await self._not_worked_on(job, owner, "space_arriving", _ARRIVING_WAIT_S, longer=False)
                return
            with statements_of(job.tenant_id):
                await self._persist_failure(job, owner, PermanentDocumentError(
                    "no_space", "This document belongs to no space of this install, so it is not processed."))
        except store_errors() as exc:
            # The import journal could not be read: as unread people are.
            logger.debug("Document job's space not read job=%s error_type=%s", job.id, type(exc).__name__)
            await self._not_worked_on(job, owner, "identity_unavailable", _IDENTITY_WAIT_S)
        else:
            with its_space():
                await self._process_stages(job, owner)

    async def _not_worked_on(self, job: DocumentJobRecord, owner: str, reason: str, wait: float, *,
                             longer: bool = True) -> None:
        """Give *job* back on the attempt it had, and say why, once per job
        and reason; *longer*, each time for longer."""
        key = (str(job.id), reason)
        if len(self._given_back) >= 1000:
            self._given_back.pop(next(iter(self._given_back)))
        before = self._given_back.pop(key, 0)
        self._given_back[key] = before + 1
        if longer:
            wait = min(wait * 2 ** min(before, 10), _MAX_GIVEN_BACK_WAIT_S)
        logger.log(logging.DEBUG if before else logging.WARNING,
                   "Document job given back job=%s reason=%s; tried again in %.0fs", job.id, reason, wait)
        with statements_of(job.tenant_id):
            await asyncio.to_thread(
                self._repository.hand_back, tenant_id=job.tenant_id, job_id=job.id, owner=owner,
                delay_seconds=wait, reason=reason,
            )

    async def _process_stages(self, job: DocumentJobRecord, owner: str) -> None:
        from kazma_core.spaces.features import work_refusal
        from kazma_core.spaces.identity import asker_left
        from kazma_core.spaces.scope import spaces_enforced
        from kazma_core.spaces.space_move import importing_spaces

        current = job
        while current.state in _PROCESSING_STATES:
            cancellation = threading.Event()
            context = StageContext(cancellation)
            heartbeat = asyncio.create_task(
                self._heartbeat(current, owner, cancellation, context),
                name=f"document-heartbeat-{current.id}",
            )
            failure: Exception | None = None
            result: StageResult | None = None
            abandoned = False
            stage_label = current.state.value
            stage_started = time.monotonic()
            try:
                # Documents' admission, made again at every stage (Spaces
                # S2-11): the person this job is for no longer has Documents.
                # The job fails and can be retried once the feature is on
                # again; an identity store that cannot be read is an outage,
                # retried (``_classify_failure``).
                refused = await asyncio.to_thread(work_refusal, "documents", current.actor_id)
                if refused:
                    raise PermanentDocumentError("feature_off", refused)
                # A space an import is writing: its people are recorded last
                # and its files come after its rows (S4-06), so the job waits.
                if spaces_enforced() and current.tenant_id in await asyncio.to_thread(importing_spaces):
                    raise _SpaceArriving
                # The person it is for left its space: never run for anyone
                # else (the S2-12 review, finding 6).
                if await asyncio.to_thread(asker_left, current.tenant_id, current.actor_id):
                    raise PermanentDocumentError(
                        "asker_left",
                        "The person who asked for this document is no longer in its space, so it is "
                        "not processed.",
                    )
                handler = self._handlers.get(current.state)
                if handler is None:
                    raise PermanentDocumentError(
                        "handler_missing",
                        f"No document handler is configured for stage {current.state.value}",
                    )
                # The stage's own stop signal is its worker runs' too: a
                # stop, a lost lease or a cancel ends the OCR process now,
                # not at its last page (roadmap theme 2).
                stage_run = asyncio.ensure_future(
                    asyncio.to_thread(call_with_cancel, cancellation, handler, current, context)
                )
                if not await self._stage_or_stall(stage_run, heartbeat, current):
                    abandoned = True
                    raise _StageAbandoned
                result = await stage_run
                if not isinstance(result, StageResult):
                    raise PermanentDocumentError(
                        "invalid_handler_result",
                        "Document stage handler returned an invalid result",
                    )
            except asyncio.CancelledError:
                cancellation.set()
                raise
            except _StageAbandoned:
                pass
            except Exception as exc:
                failure = exc
            finally:
                cancellation.set()
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            if abandoned:
                # Its lease runs out and the queue's recovery takes the job
                # over; this slot works on other jobs meanwhile.
                telemetry.record_stage(stage_label, "failure", latency_seconds=time.monotonic() - stage_started)
                return
            if isinstance(failure, _SpaceArriving):
                # Not worked on: given back on the attempt it had. Counted as
                # a failure, the job was dead-lettered in fifteen seconds.
                await asyncio.to_thread(
                    self._repository.hand_back, tenant_id=current.tenant_id, job_id=current.id, owner=owner,
                    delay_seconds=_ARRIVING_WAIT_S, reason="space_arriving",
                )
                return
            telemetry.record_stage(
                stage_label,
                "failure" if failure is not None else "success",
                latency_seconds=time.monotonic() - stage_started,
            )

            refreshed = await asyncio.to_thread(
                self._repository.get,
                tenant_id=current.tenant_id,
                job_id=current.id,
            )
            if (
                refreshed is None
                or refreshed.lease_owner != owner
                or refreshed.state not in _PROCESSING_STATES
            ):
                return
            if refreshed.cancel_requested:
                await self._persist_cancellation(refreshed, owner)
                return
            if failure is not None:
                await self._persist_failure(refreshed, owner, failure)
                return
            if result is None:
                await self._persist_failure(
                    refreshed,
                    owner,
                    TransientDocumentError(
                        "worker_crash", "Document worker ended without a stage result"
                    ),
                )
                return
            try:
                recorded = {"publication": result.publication} if result.publication is not None else {}
                current = await asyncio.to_thread(
                    self._repository.transition,
                    tenant_id=refreshed.tenant_id,
                    job_id=refreshed.id,
                    expected_state=refreshed.state,
                    expected_version=refreshed.version,
                    new_state=result.next_state,
                    stage=result.stage,
                    lease_owner=owner,
                    event_type="stage_completed",
                    **recorded,
                )
                if result.after_commit is not None:
                    await self._after_commit(result.after_commit, current)
            except JobConflictError as exc:
                logger.warning(
                    "Document stage transition conflicted job=%s error_type=%s",
                    refreshed.id,
                    type(exc).__name__,
                )
                latest = await asyncio.to_thread(
                    self._repository.get,
                    tenant_id=refreshed.tenant_id,
                    job_id=refreshed.id,
                )
                if (
                    latest is not None
                    and latest.lease_owner == owner
                    and latest.cancel_requested
                    and latest.state in _PROCESSING_STATES
                ):
                    await self._persist_cancellation(latest, owner)
                return

    async def _after_commit(self, work: Callable[[], object], job: DocumentJobRecord) -> None:
        """Run a stage's post-commit work, waiting :data:`_STALL_GRACE_S` at
        most; a failure is said, never raised (the transition stands; the
        next reader repairs what it left, by the same rule). The job is
        already ready and its lease gone: a hung disk under the publication
        held the worker's slot for as long as it hung (recheck 2, X8). Left
        running, the work is said when it ends; its thread cannot be killed."""
        run = asyncio.ensure_future(asyncio.to_thread(work))
        run.add_done_callback(lambda ended: _said_after_commit(ended, job.id))
        done, _pending = await asyncio.wait({run}, timeout=_STALL_GRACE_S)
        if not done:
            logger.warning("Document stage's work after its transition still runs after %.1fs job=%s; "
                           "the worker moves on and the next read finishes it", _STALL_GRACE_S, job.id)

    async def _stage_or_stall(
        self, stage_run: asyncio.Future, heartbeat: asyncio.Task, job: DocumentJobRecord,
    ) -> bool:
        """Wait for the stage; False when its heartbeat gave up on it as
        stalled and it did not stop within :data:`_STALL_GRACE_S`: the
        worker leaves it (its result is dropped when it ends)."""
        await asyncio.wait({stage_run, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if (stage_run.done() or not heartbeat.done() or heartbeat.cancelled()
                or heartbeat.exception() is not None or heartbeat.result() != "stalled"):
            return True
        done, _ = await asyncio.wait({stage_run}, timeout=_STALL_GRACE_S)
        if done:
            return True
        stage_run.add_done_callback(lambda run: run.cancelled() or run.exception())
        logger.error("Document job left by its worker job=%s stage=%s: no progress in %.0fs; its lease "
                     "runs out and the job is taken over", job.id, job.state.value, self.stall_seconds)
        return False

    async def _heartbeat(
        self,
        job: DocumentJobRecord,
        owner: str,
        cancellation: threading.Event,
        context: StageContext | None = None,
    ) -> str | None:
        """Renew *job*'s lease while its stage runs. Returns ``"stalled"``
        when the stage made no progress for :attr:`stall_seconds`: the
        lease is no longer renewed (it runs out and the queue's recovery
        takes the job over, as for a dead worker)."""
        # When the lease was last known renewed (the claim set it). A store
        # error is retried at the next beat while the lease still holds; the
        # stage is stopped only by a conflict (another owner, the job gone)
        # or once the lease has actually run out (audit 2026-10-26 AUD-024:
        # one "database is locked" stopped renewal and cancelled the stage,
        # losing every OCR page read so far, or let the lease lapse under a
        # stage still running beside the next owner's).
        renewed_at = time.monotonic()
        while not cancellation.is_set():
            try:
                await asyncio.sleep(self._heartbeat_interval)
                if cancellation.is_set():
                    return None
                if context is not None and time.monotonic() - context.progress_at >= self.stall_seconds:
                    logger.error("Document stage made no progress job=%s stage=%s for %.0fs; its lease "
                                 "is no longer renewed", job.id, job.state.value, self.stall_seconds)
                    cancellation.set()
                    return "stalled"
                refreshed = await asyncio.to_thread(
                    self._repository.renew_lease,
                    tenant_id=job.tenant_id,
                    job_id=job.id,
                    owner=owner,
                    lease_seconds=self._lease_seconds,
                )
                renewed_at = time.monotonic()
                if refreshed.cancel_requested:
                    cancellation.set()
                    return
            except asyncio.CancelledError:
                raise
            except JobConflictError:
                cancellation.set()
                return
            except store_errors() as exc:
                if time.monotonic() - renewed_at >= self._lease_seconds:
                    logger.error(
                        "Document heartbeat could not renew the lease before it ran out "
                        "job=%s error_type=%s",
                        job.id,
                        type(exc).__name__,
                    )
                    cancellation.set()
                    return
                logger.warning(
                    "Document heartbeat failed job=%s error_type=%s; retrying while the lease holds",
                    job.id,
                    type(exc).__name__,
                )
            except Exception as exc:
                logger.error(
                    "Document heartbeat failed job=%s error_type=%s",
                    job.id,
                    type(exc).__name__,
                )
                cancellation.set()
                return

    async def _persist_cancellation(
        self, job: DocumentJobRecord, owner: str
    ) -> None:
        try:
            await asyncio.to_thread(
                self._repository.cancel_claimed,
                tenant_id=job.tenant_id,
                job_id=job.id,
                owner=owner,
            )
        except JobConflictError as exc:
            logger.warning(
                "Document cancellation conflicted job=%s error_type=%s",
                job.id,
                type(exc).__name__,
            )

    async def _persist_failure(
        self,
        job: DocumentJobRecord,
        owner: str,
        failure: Exception,
    ) -> None:
        code, message, transient = _classify_failure(failure)
        try:
            updated = await asyncio.to_thread(
                self._repository.record_failure,
                tenant_id=job.tenant_id,
                job_id=job.id,
                expected_state=job.state,
                expected_version=job.version,
                owner=owner,
                error_code=code,
                error_message=message,
                transient=transient,
            )
        except JobConflictError as exc:
            logger.warning(
                "Document failure persistence conflicted job=%s error_type=%s",
                job.id,
                type(exc).__name__,
            )
            return
        # Sandbox containment + dead-letter telemetry (no content, safe codes).
        if code in ("parser_timeout", "parser_oom", "parser_output_limit", "sandbox_terminated"):
            _reason = {
                "parser_timeout": "timeout",
                "parser_oom": "oom",
                "parser_output_limit": "output",
                "sandbox_terminated": "degraded",
            }[code]
            telemetry.record_sandbox_termination(_reason)
        if updated is not None and updated.state is DocumentJobState.DEAD_LETTER:
            telemetry.record_dead_letter()
        logger.warning(
            "Document stage failed job=%s stage=%s code=%s transient=%s",
            job.id,
            job.state.value,
            code,
            transient,
        )


def _classify_failure(failure: Exception) -> tuple[str, str, bool]:
    from kazma_core.spaces.identity import IdentityUnavailable

    if isinstance(failure, DocumentProcessingError):
        return failure.code, failure.safe_message, failure.transient
    if isinstance(failure, DocumentParseError):
        return failure.code, failure.safe_message, failure.retryable
    if isinstance(failure, (TimeoutError, subprocess.TimeoutExpired)):
        return "parser_timeout", "Document parser exceeded its time limit", True
    if storage_full(failure):
        return "storage_full", "Document storage is full", True
    if isinstance(failure, IdentityUnavailable):
        # Whose job it is could not be read (Spaces S2-11's check): an
        # outage, retried as one -- not a crash that spends the job's tries.
        return (
            "metadata_unavailable",
            "Accounts could not be read right now (identity store unavailable)",
            True,
        )
    if isinstance(failure, infrastructure_errors()) and not isinstance(failure, OSError):
        return (
            "metadata_unavailable",
            f"Document metadata store was unavailable ({type(failure).__name__})",
            True,
        )
    return (
        "worker_crash",
        f"Document stage failed unexpectedly ({type(failure).__name__})",
        True,
    )


class DocumentWorkerManager:
    """Explicit lifecycle owner for future application wiring."""

    def __init__(self, worker: DocumentWorker) -> None:
        self.worker = worker

    async def start(self) -> None:
        await self.worker.start()

    async def stop(self) -> None:
        await self.worker.stop()


# NOTE: `start_document_workers` / `stop_document_workers` and their
# `_default_manager` singleton used to live here — a complete second
# lifecycle API for document workers, exported in __all__, called by
# nothing: not the app, not the CLI, not a single test. The real path is
# `ingestion.py`, which builds its own DocumentWorkerManager. Removed in
# the 2026-09-16 audit (F-8). Use DocumentWorkerManager directly.

