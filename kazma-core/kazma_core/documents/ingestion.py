"""Durable ingestion coordinator — the shared, transport-neutral entry point.

This module wires the Phase 2-7 building blocks (``DocumentRepository``,
``ContentAddressedStorage``, ``DocumentJobRepository``, ``DocumentService``,
``DocumentKnowledgeAdapter``, ``DocumentWorker``) into one restart-safe
ingestion pipeline used by every transport (Web API, native tools, gateway,
IDE/TUI, swarm).

Pipeline (canonical states from :class:`DocumentJobState`)::

    upload bytes
      -> quarantine CAS blob            (streamed, bounded, quota-checked)
      -> repository document + version  (tenant-owned, immutable version)
      -> durable job (RECEIVED)
      -> [intake]  QUARANTINED -> VALIDATING -> READY_TO_PARSE / OCR_REQUIRED
      -> [worker]  PARSING/OCR_RUNNING -> NORMALIZING -> INDEXING
                   -> VERIFYING -> READY

Design invariants:

* **One parsing path.** All parsing goes through ``DocumentService`` (which
  runs the isolated subprocess worker). This module never re-implements
  parsing; the stage handlers call ``DocumentService`` only.
* **Quarantine + validation are synchronous at intake** because the durable
  claim protocol only makes ``READY_TO_PARSE`` / ``OCR_REQUIRED`` /
  ``RETRY_WAIT`` claimable. The *heavy* work (parse/OCR/normalize/index/
  verify) is durable and restart-safe in the worker.
* **Content is stored as an atomic per-version manifest** (canonical
  ``DocumentIR`` JSON) so the paged read API never re-parses hostile bytes.
* **Auto-index is off by default.** Parsing lands a document at ``READY`` and
  indexing is an explicit action (matches the plan: "default parse to READY
  and expose explicit index action").
* **No content in logs.** Only ids, states, and safe codes are logged.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from kazma_core.db import availability
from kazma_core.db.pg_helpers import store_errors
from kazma_core.spaces.identity import AskerLeft, IdentityUnavailable, may_act_here
from kazma_core.spaces.row_work import SpaceErasing, install_loops, install_statements, resolve_act_of, statements_of, work_of
from kazma_core.spaces.scope import NoSpaceBound, spaces_enforced
from kazma_core.stores.knowledge import DocumentHeld

from . import live_scratch, ocr_progress, telemetry
from .admission import (
    IntakeAdmissionStore,
    current_owner,
    holding,
    is_live,
    lease_lapsed,
    owner_state,
    provably_over,
)
from .audit import DocumentAuditStore
from .capacity import CapacityError, DocumentCapacityGuard
from .config import DocumentConfig, get_document_rollout
from .errors import DocumentParseError, infrastructure_errors, storage_full
from .jobs import (
    RECORDED,
    UNRECORDED,
    UNRESOLVED,
    DocumentJobRecord,
    DocumentJobRepository,
    IntakeFencedError,
    InvalidJobTransitionError,
    JobConflictError,
    JobNotFoundError,
    ReadyParse,
    reserved_key,
    retried_job,
    retry_key,
)
from .jobs_pg import (
    document_storage_readiness,
    resolve_job_repository,
)
from .indexer import knowledge_chunk_id
from .knowledge import DocumentKnowledgeAdapter
from .models import (
    ArtifactId,
    DocumentId,
    DocumentIR,
    DocumentJobState,
    JobId,
    ManifestDamaged,
    PublishedParse,
    VersionId,
    checked_manifest,
    ir_digest,
    new_document_id,
    new_version_id,
)
from .policy import DocumentPolicy, policy_operation
from .read_gaps import read_gaps, unreadable_scan
from .repository import DocumentAccessError, DocumentRepository, IndexRecord
from .retention import DocumentGarbageCollector
from .service import DocumentService
from .sniff import SniffResult
from .storage import (
    BlobChecksumError,
    BlobLengthError,
    BlobTooLargeError,
    ContentAddressedStorage,
    StorageQuotaExceeded,
    StorageUncertain,
    bounded_stream_digest,
)
from .worker import (
    DocumentWorker,
    DocumentWorkerManager,
    PermanentDocumentError,
    StageContext,
    StageResult,
    TransientDocumentError,
)
from .worker_container import isolation_report

logger = logging.getLogger(__name__)

#: Tombstone reasons only Kazma's own document move writes (Spaces S2-12):
#: ``taken_out`` is the line a shared space keeps for a document its maker
#: took back to their own space; a delete route can name neither.
MOVE_REASONS = frozenset({"taken_out", "shared_to_space"})

__all__ = [
    "DocumentIngestionError",
    "DocumentIngestionService",
    "IngestionResult",
    "create_default_ingestion_service",
    "get_ingestion_service",
    "peek_ingestion_service",
    "set_ingestion_service",
]

#: How many ready jobs an older build made the upgrade records per pass.
_LEGACY_RECORD_BATCH = 500
#: Why a version an older build made ready is not settled NOW: a place its
#: parse can be could not be listed or read completely (recheck 6, B3). Never
#: stored and never evidence: the version stays unsettled, every file is kept,
#: and it is tried again at the next read and the next start.
_STORAGE_UNCERTAIN = "storage_unreadable"


# Deterministic namespace so an idempotency key maps to stable opaque IDs.
_INGEST_NS = uuid.uuid5(uuid.NAMESPACE_URL, "https://kazma.local/documents/ingest")

# Conservative bound on generation payloads (serialized JSON bytes). A huge
# nested/serialized payload is rejected *before* any renderer is invoked.
_GENERATE_MAX_PAYLOAD_BYTES = 1024 * 1024
_GENERATE_MAX_PAYLOAD_DEPTH = 32

# Keys that expose a server filesystem path — never returned to a caller.
_ARTIFACT_PATH_KEYS = frozenset({"storage_path", "export_path"})


class DocumentIngestionError(RuntimeError):
    """Safe, caller-facing ingestion failure carrying a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Outcome of a successful intake."""

    document_id: DocumentId
    version_id: VersionId
    job_id: JobId
    state: DocumentJobState
    reused: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": str(self.document_id),
            "version_id": str(self.version_id),
            "job_id": str(self.job_id),
            "state": self.state.value,
            "reused": self.reused,
        }


@dataclass(frozen=True, slots=True)
class _IntakeSniff:
    """One inspection of an intake's quarantined bytes (audit 2026-10-26 AUD-114).

    Intake inspected the bytes for their type, then validation inspected the
    same bytes again moments later -- two parser launches, two containers in
    the container profile, for one check. The record names what it inspected
    (digest, file name) and under which policy, so validation reuses it only
    for exactly that.
    """

    sha256: str
    filename: str
    policy_revision: str
    result: SniffResult


class DocumentIngestionService:
    """Shared durable-ingestion coordinator (one per process)."""

    def __init__(
        self,
        *,
        config: DocumentConfig | None = None,
        storage: ContentAddressedStorage | None = None,
        repository: DocumentRepository | None = None,
        jobs: DocumentJobRepository | None = None,
        service: DocumentService | None = None,
        knowledge_adapter: DocumentKnowledgeAdapter | None = None,
    ) -> None:
        self._policy = DocumentPolicy(config)
        initial = self._policy.initial
        self.storage = storage or ContentAddressedStorage(initial.storage_root)
        sqlite_meta = repository or DocumentRepository(
            initial.storage_root / "documents.db",
            tenant_quota_bytes=initial.quota_tenant_bytes,
        )
        # Prefer Postgres multi-replica metadata when configured; fall back to SQLite.
        from .repository_pg import resolve_document_repository

        self.repository = resolve_document_repository(
            sqlite_meta,
            tenant_quota_bytes=initial.quota_tenant_bytes,
        )
        # Job queue needs a SQLite DocumentRepository only as a local fallback
        # when Postgres jobs are unavailable. If metadata is already SQLite,
        # share that connection; otherwise use a sidecar jobs-only DB.
        if getattr(self.repository, "backend_name", "sqlite") == "postgres":
            jobs_meta = DocumentRepository(
                initial.storage_root / "documents-jobs-fallback.db",
                tenant_quota_bytes=initial.quota_tenant_bytes,
            )
        else:
            jobs_meta = self.repository
        # The SQLite stores this service opened beside a Postgres one (the
        # metadata store the resolver did not take, the job queue's
        # fallback) are its to close too: close() left their connections
        # open (S4-01 step 5, the space matrix on Postgres).
        self._opened_beside = [store for store in (None if repository is not None else sqlite_meta, jobs_meta)
                               if store is not None and store is not self.repository]
        sqlite_jobs = jobs or DocumentJobRepository(
            jobs_meta,
            retry_base_seconds=float(initial.worker_retry_base_seconds),
            retry_max_seconds=float(initial.worker_retry_max_seconds),
        )
        # Use the Postgres multi-replica job queue when configured; otherwise
        # (or if the pool is unavailable) stay on the single-node SQLite queue.
        self.jobs = resolve_job_repository(
            sqlite_jobs,
            retry_base_seconds=float(initial.worker_retry_base_seconds),
            retry_max_seconds=float(initial.worker_retry_max_seconds),
        )
        self.knowledge_adapter = knowledge_adapter
        self.service = service or DocumentService(
            policy=self._policy,
            knowledge_adapter=knowledge_adapter,
            storage=self.storage,
            repository=self.repository,
        )
        # Phase 9 operations: append-only audit, backpressure guard, GC.
        self.audit = DocumentAuditStore(self.repository)
        self.admissions = IntakeAdmissionStore(self.jobs)
        self.admissions.reconcile_published()
        #: Set to stop the intake sweep: its pass runs in a thread, and
        #: cancelling the task does not stop the thread (2026-11-08).
        self._intake_sweep_stop = threading.Event()
        #: Interrupted intakes whose space's people could not be read: the
        #: sweep tries them again.
        self._interrupted_left = False
        #: What a pass has said once (:class:`_Pass`): (row, kind of failure).
        self._said_failures: set[tuple[str, str]] = set()
        #: Versions said once to need reprocessing: (tenant, version, why).
        self._said_reprocessing: set[tuple[str, str, str]] = set()
        self._recover_stranded_intakes()
        self.capacity = DocumentCapacityGuard(
            config=initial,
            policy=self._policy,
            jobs=self.jobs,
            storage_root=initial.storage_root,
            admissions=self.admissions,
            library=self.repository,
        )
        self.gc = DocumentGarbageCollector(
            repository=self.repository,
            storage=self.storage,
            audit=self.audit,
            config=initial,
            policy=self._policy,
            jobs=self.jobs,
        )
        self._manager: DocumentWorkerManager | None = None
        self._intake_sweeper: asyncio.Task[None] | None = None
        self._index_reconcile: asyncio.Task[Any] | None = None
        self._reconcile_stop = threading.Event()
        self._space_files: asyncio.Task[Any] | None = None
        self._space_files_stop = threading.Event()
        #: (space, member) -> when ``grant_member_access`` last looked (monotonic).
        self._member_checked: dict[tuple[str, str], float] = {}
        self._member_lock = threading.Lock()

    @property
    def config(self) -> DocumentConfig:
        return self._policy.current

    # ── Worker lifecycle ────────────────────────────────────────────────

    @property
    def worker_running(self) -> bool:
        return self._manager is not None and self._manager.worker.running

    @policy_operation
    async def start_workers(self) -> None:
        """Start the bounded worker pool (idempotent)."""
        if self.worker_running:
            return
        self._intake_sweep_stop.clear()  # a stop of before; from here one ends the pass below
        recovered_intake = await asyncio.to_thread(self.recover_interrupted_intake)
        # A move a stop or a crash cut off is settled before any new one
        # (Spaces S2-12 review, finding 5).
        try:
            settled = await asyncio.to_thread(self.settle_moves)
        except store_errors() as exc:
            settled = []
            logger.warning("[documents.ingestion] the moves under way could not be settled (%s); the "
                           "next start tries again", type(exc).__name__)
        if settled:
            logger.info("[documents.ingestion] settled %d move(s) a stop cut off", len(settled))
        if recovered_intake:
            logger.info(
                "[documents.ingestion] recovered %d interrupted intake job(s)",
                recovered_intake,
            )
        # The upgrade: versions an older build made ready get their record of
        # the published parse before any worker or backup needs it.
        try:
            recorded = await asyncio.to_thread(self.record_legacy_publications)
        except store_errors() as exc:
            recorded = 0
            logger.warning("[documents.ingestion] the published parses of older ready versions were not "
                           "recorded (%s); each is recorded at its first read", type(exc).__name__)
        if recorded:
            logger.info("[documents.ingestion] recorded the published parse of %d version(s) an older "
                        "build made ready", recorded)
        worker = DocumentWorker(
            self.jobs,
            self.stage_handlers(),
            concurrency=self.config.worker_concurrency,
            poll_interval=0.25,
            lease_seconds=float(self.config.worker_lease_seconds),
            heartbeat_interval=float(self.config.worker_heartbeat_seconds),
            # A stage makes progress at least once per isolated run (each
            # bounded by worker_timeout_seconds); the host-side steps around
            # it (a copy, a scan, a promotion) get as long again.
            stall_seconds=2.0 * float(self.config.worker_timeout_seconds) + float(self.config.worker_lease_seconds),
        )
        self._manager = DocumentWorkerManager(worker)
        from kazma_core.background import spawn_background

        # The first document tool of a turn starts these too: a task keeps
        # the context it was made in, so without this they would hold that
        # person's space for good (S4-01).
        with install_loops("the document workers, one set for every space"):
            with self._policy.detached():
                await self._manager.start()
            self._intake_sweeper = spawn_background(
                self._sweep_stranded_intakes(), name="documents:stranded-intakes", never_completes=True
            )
            if self.knowledge_adapter is not None:
                self._reconcile_stop.clear()
                self._index_reconcile = spawn_background(
                    self._reconcile_index_once(), name="documents:index-reconcile"
                )
            self._space_files_stop.clear()
            self._space_files = spawn_background(self._copy_space_files_once(), name="documents:space-files")
        logger.info(
            "[documents.ingestion] worker pool started concurrency=%d",
            self.config.worker_concurrency,
        )

    async def _sweep_stranded_intakes(self) -> None:
        """Roll back dead owners' intakes while the service runs.

        Start-up recovery alone left an intake killed in ANOTHER process (a
        CLI import, a second worker) holding its capacity until this server
        restarted; the soak harness found it (2026-10-13, Q01). Only owners
        proven dead are touched, so a live intake -- here or elsewhere -- is
        never raced.
        """
        from kazma_core.shutdown import sleep_or_shutdown

        while not self._intake_sweep_stop.is_set():
            if await sleep_or_shutdown(_INTAKE_SWEEP_SECONDS) or self._intake_sweep_stop.is_set():
                return
            # The intake reservations are in the job store: a sweep while the
            # database is away only fails. The outage is said once, elsewhere.
            if await availability.wait_while_away():
                return
            try:
                await asyncio.to_thread(self._recover_stranded_intakes)
                if self._interrupted_left and not self._intake_sweep_stop.is_set():
                    await asyncio.to_thread(self.recover_interrupted_intake, unleased_only=True)
            except store_errors() as exc:
                logger.warning("[documents.ingestion] stranded intake sweep failed (%s: %s)",
                               type(exc).__name__, exc)

    async def _copy_space_files_once(self) -> None:
        """Each space's files in its own folder (Spaces S1-12): once Spaces
        is enforced, an older install's files of another tenant are copied
        out of the root, journaled (``documents.space_files``; before, every
        tenant's files stay in the root and nothing is copied). Reads look in
        the root too, so nothing waits for this. A bad file is the copy's own
        WARNING; only a failure of the whole run reaches here."""
        from .space_files import copy_into_space_folders

        try:
            report = await asyncio.to_thread(
                copy_into_space_folders, self.storage, self.repository, stop=self._space_files_stop,
            )
        except (OSError, *store_errors()) as exc:
            logger.warning("[documents.ingestion] the copy of space files failed (%s); the next start "
                           "tries again", type(exc).__name__)
            return
        if report["left"]:
            logger.warning("[documents.ingestion] %d space(s) still read some of their files from the "
                           "root; the next start tries again", len(report["left"]))

    async def _reconcile_index_once(self) -> None:
        """Bring the knowledge index back to what this store records, once
        per start. A restore of the documents store alone (the Postgres
        backup, ``backup_pg``) leaves the libraries without the chunks of
        documents it records as indexed; this re-publishes them."""
        try:
            report = await asyncio.to_thread(self.reconcile_index, stop=self._reconcile_stop)
        except store_errors() as exc:
            logger.warning("[documents.ingestion] index reconcile failed (%s)", type(exc).__name__)
            return
        drift = report.get("extra") or report.get("orphaned")
        if (report.get("reindexed") or report.get("failed") or report.get("library_missing")
                or report.get("taken_out") or report.get("mismatched") or report.get("conflict")
                or report.get("withdrawn") or drift):
            # Searchable chunks the documents store does not record (a
            # restored knowledge store) are a WARNING and an ops alert
            # (KB-E09): this used to log nothing for them. So is a record
            # kept with its text withheld (``conflict``): it waits for a
            # person to index or take out the document.
            logger.log(
                logging.WARNING if report.get("failed") or report.get("conflict") or drift else logging.INFO,
                "[documents.ingestion] index reconcile: reindexed=%d failed=%d "
                "library_missing=%d stale_version=%d unavailable=%d extra=%d orphaned=%d pruned=%d "
                "taken_out=%d mismatched=%d conflict=%d withdrawn=%d",
                len(report["reindexed"]), len(report["failed"]), len(report["library_missing"]),
                len(report["stale_version"]), len(report["unavailable"]),
                len(report["extra"]), len(report["orphaned"]), len(report["pruned"]),
                len(report["taken_out"]), len(report["mismatched"]), len(report["conflict"]),
                len(report["withdrawn"]),
            )
        if drift:
            try:
                from kazma_core.observability.ops_alerts import alert

                await asyncio.to_thread(
                    alert, "documents.index_drift",
                    "The Knowledge Library held document chunks the documents store does not record",
                    f"orphaned={len(report['orphaned'])} (deleted ones unindexed: "
                    f"{len(report['pruned'])}), extra={len(report['extra'])}",
                    severity="warn",
                )
            except Exception:
                logger.debug("[documents.ingestion] index drift alert not raised", exc_info=True)

    @policy_operation
    def reconcile_index(
        self,
        *,
        apply: bool = True,
        prune: bool = False,
        tenant_id: str | None = None,
        stop: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Compare what this store records as searchable with what the
        knowledge libraries hold, and repair the difference.

        The documents store is the truth: ``document_chunks`` rows that are
        active and indexed say a version must be searchable in a library.
        A version the library does not hold is re-published from its own
        manifest, as the document's owner, through the normal publication
        path (``index_document_ir``). The reads below only pick the
        documents to look at: each one is decided, and acted on, inside the
        document's hold (``DocumentKnowledgeAdapter.holding``, across
        processes) from what both stores hold then (:func:`_index_repair`),
        so an unindex, a delete or a publication that ran meanwhile is
        never undone (the ninth re-check). Nothing is invented: a library that
        does not exist here is reported (``library_missing``), and so is a
        version that is no longer the document's current one
        (``stale_version``) or whose manifest is gone (``unavailable``). A
        version the library holds nothing searchable of, whose latest unindex
        there came after the publication the record names (``taken_out``:
        the unindex's Documents mark failed, or the Documents store was
        restored from an older copy) has its mark finished instead of its
        text published again; one whose record came after (an older library
        restored) is published again. Both stores keep each publication's
        and unindex's place in the document's order; where it cannot be told
        (a record and tombstones from before there was one), the record is
        kept, its text withheld, and reported (``conflict``). A version the
        library holds under other chunks or another publication than the
        record names is published again (``mismatched``), which records what
        the library holds.

        The other direction is reported: ``extra`` -- a live document the
        store records as not indexed in that library -- and ``orphaned`` --
        a document this store does not have, or has deleted. A document the
        store records as DELETED is unindexed at once (``apply``; KB-E09: a
        tombstone is the store's own word), and so is one this store took out
        of the library after the publication the library holds
        (``withdrawn``: an older library restored); the rest are removed
        only with ``prune`` and stay searchable until then.

        ``apply=False`` reports what would be done and changes nothing;
        ``tenant_id`` limits both sides to one tenant.
        """
        adapter = self.knowledge_adapter
        report: dict[str, Any] = {
            "ok": adapter is not None, "applied": bool(apply), "checked": 0,
            "reindexed": [], "needs_reindex": [], "failed": [], "library_missing": [],
            "stale_version": [], "unavailable": [], "extra": [], "orphaned": [], "pruned": [],
            "taken_out": [], "mismatched": [], "conflict": [], "withdrawn": [], "stopped": False,
        }
        if adapter is None:
            report["reason"] = "knowledge_unavailable"
            return report
        wanted = self.repository.active_index_entries()
        held = adapter.store.document_index_entries()
        recorded_chunks = self.repository.active_index_chunk_ids()
        held_chunks = adapter.store.document_index_chunk_ids()
        recorded_named = self.repository.active_index_publications()
        held_named = adapter.store.document_index_publications()
        if tenant_id is not None:
            only = _clean(tenant_id, "tenant_id")
            wanted = [item for item in wanted if item[0] == only]
            held = {item for item in held if item[0] == only}
        report["checked"] = len(wanted)
        wanted_places = {(tenant, library, document) for tenant, library, document, _v in wanted}

        def entry(tenant: str, library: str, document: str, version: str) -> dict[str, str]:
            return {"tenant_id": tenant, "library_id": library,
                    "document_id": document, "version_id": version}

        rows = _Pass(self._said_failures, "documents put back in the Knowledge index")
        for tenant, library, document, version in wanted:
            key = (tenant, library, document, version)
            if (key in held and _same_chunks(key, recorded_chunks, held_chunks)
                    and _same_publications(key, recorded_named, held_named)):
                continue
            if stop is not None and stop.is_set():
                report["stopped"] = True
                break
            item = entry(tenant, library, document, version)
            try:
                self._put_back_in_the_index(adapter, item, report, apply=apply)
                rows.went_on()
            except _row_errors() as exc:
                over = rows.failed(exc, f"document {document} was not put back in the Knowledge index")
                report["failed"].append({**item, "code": _failed_code(exc)})
                if over:
                    report["stopped"] = True
                    break

        wanted_keys = set(wanted)
        rows = _Pass(self._said_failures, "documents removed from the Knowledge index")
        for tenant, library, document, version in sorted(held - wanted_keys):
            if (tenant, library, document) in wanted_places:
                continue  # an older version the re-publication above retires
            item = entry(tenant, library, document, version)
            try:
                self._settle_unrecorded(adapter, item, report, apply=apply, prune=prune)
                rows.went_on()
            except _row_errors() as exc:
                over = rows.failed(exc, f"document {document} stayed in the Knowledge index")
                report["failed"].append({**item, "code": _failed_code(exc)})
                if over:
                    report["stopped"] = True
                    break
        return report

    def _put_back_in_the_index(self, adapter: DocumentKnowledgeAdapter, item: dict[str, str],
                               report: dict[str, Any], *, apply: bool) -> None:
        """One entry of :meth:`reconcile_index` the store records as
        searchable and the library does not hold as recorded; what came of
        it goes in *report*. Decided and acted on inside the document's hold
        (``DocumentKnowledgeAdapter.holding``, across processes), from the
        record and the library's rows read inside it (:func:`_index_repair`):
        a peer that removed, replaced, made again or published the document
        meanwhile changed what is read here, and nothing is acted on from
        the reads that picked the entry."""
        tenant, library, version = item["tenant_id"], item["library_id"], item["version_id"]
        doc_id = DocumentId(item["document_id"])
        audited: Any = None
        # Whose work a publication again would be: resolved before the hold,
        # which reads no other store (a checkout of a held space is refused
        # once Spaces' second lock is armed); checked again inside it.
        with statements_of(tenant):
            known = self.repository.get_document(tenant_id=tenant, document_id=doc_id)
            # The queue may need its own checkout and publication guard.
            # Only use these bytes if the held decision below still calls
            # for this exact owner's version to be published.
            manifest = (self._published_manifest(tenant, doc_id, known.current_version_id)
                        if known is not None and str(known.current_version_id) == version else None)
        if known is None:
            report["unavailable"].append({**item, "reason": "document_missing"})
            return
        with statements_of(tenant), work_of(tenant, known.owner_id), adapter.holding(tenant, doc_id):
            still = self.repository.list_document_chunks(tenant_id=tenant, library_id=library, document_id=doc_id)
            if {str(row.version_id) for row in still} != {version}:
                return  # unindexed, deleted or recorded anew while this ran: the next pass decides
            held = adapter.store.document_state(tenant_id=tenant, library_id=library, document_id=str(doc_id))
            if held.generation is None:
                report["library_missing"].append(item)
                return
            decision = _index_repair(library, still, held)
            if decision == "agree":
                return  # made whole while this ran
            if decision == "conflict":
                # Taken out by an unindex whose order against the record
                # cannot be told (both from before there was one): kept,
                # its text withheld, said.
                report["conflict"].append({**item, "reason": "removal_order_unknown"})
                return
            if decision == "finish_unindex":
                # The library's latest unindex of the document came after
                # the publication this record names: the removal stands,
                # its mark of this record is finished -- never the removed
                # text published again.
                report["taken_out"].append(item)
                if apply:
                    adapter.finish_unindex(tenant_id=tenant, library_id=library, document_id=doc_id,
                                           sequence=held.withdrawn)
                return
            if held.searchable:
                report["mismatched"].append(item)
            record = self.repository.get_document(tenant_id=tenant, document_id=doc_id)
            if record is None:
                report["unavailable"].append({**item, "reason": "document_missing"})
                return
            if record.owner_id != known.owner_id:
                return  # given to another owner while this ran: the next pass decides as theirs
            if str(record.current_version_id) != version:
                report["stale_version"].append(
                    {**item, "current_version_id": str(record.current_version_id)}
                )
                return
            if manifest is None or "ir" not in manifest:
                report["unavailable"].append({**item, "reason": "manifest_missing"})
                return
            report["needs_reindex"].append(item)
            if not apply:
                return
            # The publication is the document's own, in its own space
            # (Knowledge refuses a page of a library of another, S1-13), as
            # its owner's work; inside this hold (joined): what was decided
            # above still holds. Pass that same record so rewriting the
            # text cannot turn the repair into a newer user decision.
            result = adapter.index_document_ir(
                DocumentIR.from_dict(manifest["ir"]),
                tenant_id=tenant, actor_id=record.owner_id, library_id=library,
                repair=IndexRecord.of_rows(
                    (row.version_id, row.id, row.publication, row.index_sequence) for row in still
                ),
            )
            if not result.ok:
                report["failed"].append({**item, "code": result.code})
                return
            audited = record
        if audited is None:
            return
        # The record and its audit must succeed before reporting success.
        with work_of(tenant, audited.owner_id):
            self.audit.record(
                tenant_id=tenant, event_type="index", action="reconcile",
                outcome="success", actor_id=audited.owner_id, document_id=doc_id,
                version_id=audited.current_version_id, detail={"library_id": library},
            )
        report["reindexed"].append(item)

    def _settle_unrecorded(self, adapter: DocumentKnowledgeAdapter, item: dict[str, str],
                           report: dict[str, Any], *, apply: bool, prune: bool) -> None:
        """One entry a library holds and the store does not record as
        searchable: reported, and removed as :meth:`reconcile_index` says --
        decided inside the document's hold from what both stores hold then."""
        tenant, library, document = item["tenant_id"], item["library_id"], item["document_id"]
        try:
            found: DocumentId | None = DocumentId(document)
        except ValueError:
            found = None
        if found is None:  # no Documents record can name it: the library's alone
            with work_of(tenant), adapter.publication_lock(tenant, document):
                held = adapter.store.document_state(tenant_id=tenant, library_id=library, document_id=document)
                if item["version_id"] not in held.versions:
                    return
                report["orphaned"].append(item)
                if not (apply and prune):
                    return
                adapter.index.unindex_document(tenant_id=tenant, library_id=library, document_id=document,
                                               generation=held.generation)
            report["pruned"].append(item)
            return
        with work_of(tenant), adapter.holding(tenant, found):
            if library in self.repository.list_indexed_libraries(tenant_id=tenant, document_id=found):
                return  # indexed meanwhile
            held = adapter.store.document_state(tenant_id=tenant, library_id=library, document_id=document)
            if item["version_id"] not in held.versions:
                return  # removed or replaced since the scan
            # A tombstone is an explicit removal even without prune. An
            # unknown document stays report-only unless prune was requested.
            record = self.repository.get_document(tenant_id=tenant, document_id=found, include_deleted=True)
            deleted = record is not None and record.deleted_at is not None
            report["extra" if record is not None and not deleted else "orphaned"].append(item)
            if not apply:
                return
            withdrawn = self.repository.withdrawn_index_sequence(
                tenant_id=tenant, library_id=library, document_id=found)
            later = _withdrawn_later(withdrawn, held)
            if not (prune or deleted or later):
                return
            # Completing a recorded withdrawal preserves its place, even
            # when prune would also have taken this text out.
            sequence = withdrawn if later else self.repository.next_index_sequence(
                tenant_id=tenant, document_id=found, floor=held.top)
            taken: list[str] = []
            adapter.index.unindex_document(tenant_id=tenant, library_id=library, document_id=document,
                                           generation=held.generation, sequence=sequence, later=taken)
            adapter.when_free(lambda: adapter.index.retire_vectors(library, taken, f"unindexed document {document}"),
                              cleanup=True)
        report["withdrawn" if later and not (prune or deleted) else "pruned"].append(item)

    async def stop_workers(self) -> None:
        """Stop the worker pool, awaiting in-flight stages (idempotent)."""
        sweeper, self._intake_sweeper = self._intake_sweeper, None
        if sweeper is not None:
            # Ask the sweep to stop, and let a pass in its thread end before
            # ``close()`` takes the database away. Cancelling the task left the
            # thread running: its next statement met a closed database
            # (ProgrammingError), and an intake it had just claimed was held
            # until the process exited (the drill VM's soak, 2026-11-08). A
            # pass stops between intakes.
            from kazma_core.bounded_cancel import wait_then_cancel

            self._intake_sweep_stop.set()
            await wait_then_cancel(sweeper, what="documents intake sweep", wait=_INTAKE_SWEEP_STOP_WAIT_S)
        reconcile, self._index_reconcile = self._index_reconcile, None
        if reconcile is not None:
            # The thread finishes the document it is on and stops.
            self._reconcile_stop.set()
            await asyncio.gather(reconcile, return_exceptions=True)
        copying, self._space_files = self._space_files, None
        if copying is not None:
            # The thread finishes the space it is on and stops; the journal
            # lets the next start go on from there.
            self._space_files_stop.set()
            await asyncio.gather(copying, return_exceptions=True)
        manager = self._manager
        self._manager = None
        if manager is not None:
            await manager.stop()
            logger.info("[documents.ingestion] worker pool stopped")

    def close(self) -> None:
        """Close the shared repository connection, and the SQLite stores this
        service opened beside a Postgres one."""
        for store in (self.repository, *getattr(self, "_opened_beside", ())):
            try:
                store.close()
            except Exception:  # pragma: no cover - defensive
                logger.debug("[documents.ingestion] repository close failed", exc_info=True)

    def _intake_owner_is_live(self, job: DocumentJobRecord) -> bool:
        """True when the process that published *job* may still be advancing it.

        The upload validates synchronously after it publishes the job, so a
        job in an intake state is either an upload in progress or one a crash
        left behind. Its reservation's owner tells which (audit 2026-10-26
        AUD-022): this process or another live one is an upload in progress;
        a provably dead owner, a reservation restored from a backup, or a job
        with no reservation (an older build) is stranded. An owner that
        cannot be proven either way counts as live while its reservation is
        held and its lease is current.
        """

        reservation = self.admissions.reservation_for_job(
            tenant_id=job.tenant_id, job_id=str(job.id)
        )
        if reservation is None:
            return False
        if is_live(str(reservation.get("token") or "")):
            return True  # code in this process works on it, whatever its record reads
        state = owner_state(str(reservation.get("owner") or ""))
        if state in {"self", "alive"}:
            return True
        if state == "dead":
            return False
        return bool(int(reservation.get("active") or 0)) and not lease_lapsed(
            reservation, self.admissions.now_epoch()
        )

    @policy_operation
    def recover_interrupted_intake(self, *, unleased_only: bool = False) -> int:
        """Resume pre-worker intake states left behind by a hard process
        crash. *unleased_only* (the sweep's pass, while workers run): a job
        under a lease is a worker's, which its own recovery takes back."""

        from kazma_core.spaces.space_move import importing_spaces

        recoverable = getattr(self.jobs, "interrupted_intake_jobs", None)
        if not callable(recoverable):
            return 0
        recovered, left = 0, False
        snapshots = recoverable()
        # Read after the rows and before the identity store (importing_spaces).
        arriving = importing_spaces() if spaces_enforced() and snapshots else frozenset()
        rows = _Pass(self._said_failures, "interrupted intakes")
        for snapshot in snapshots:
            if spaces_enforced() and self._intake_sweep_stop.is_set():
                return recovered  # stopping: the next start takes the rest
            if unleased_only and snapshot.lease_owner:
                continue
            try:
                # Each job in its own space (S4-01): one whose space refuses
                # is left as it is, and the rest are recovered.
                with work_of(snapshot.tenant_id, snapshot.actor_id):
                    recovered += self._recover_interrupted_job(snapshot)
                rows.went_on()
            except _row_errors() as exc:
                over = rows.failed(exc, f"interrupted intake job={snapshot.id} was not resumed")
                left = left or over or isinstance(exc, (IdentityUnavailable, SpaceErasing)) or (
                    isinstance(exc, NoSpaceBound) and snapshot.tenant_id in arriving)
                if over:
                    break
        # What could not be read, or was coming or going: the sweep asks again.
        self._interrupted_left = left
        return recovered

    def _recover_interrupted_job(self, snapshot: DocumentJobRecord) -> bool:
        """Resume one job :meth:`recover_interrupted_intake` listed; True
        when it left its intake states."""
        current = self.jobs.get(tenant_id=snapshot.tenant_id, job_id=snapshot.id)
        if current is None or current.state not in {
            DocumentJobState.RECEIVED,
            DocumentJobState.QUARANTINED,
            DocumentJobState.VALIDATING,
        }:
            return False
        if self._intake_owner_is_live(current):
            # Another process (the server validating an upload, while a
            # CLI or a second replica starts its workers) still owns it.
            return False
        version = self.repository.get_version(
            tenant_id=current.tenant_id,
            version_id=current.version_id,
        )
        force_ocr = current.force_ocr if current.request_digest else bool(version and version.metadata.get("force_ocr"))
        try:
            result = self._advance_intake(
                current,
                tenant=current.tenant_id,
                actor=None,
                force_ocr=force_ocr,
            )
        except JobConflictError as exc:
            # Another actor moved the job first (audit 2026-10-26
            # AUD-022): losing the compare-and-swap raises
            # StaleJobUpdateError, a sibling of the transition error this
            # caught, and it failed the whole start_workers().
            logger.info(
                "[documents.ingestion] intake recovery skipped job=%s: %s",
                current.id, type(exc).__name__,
            )
            return False
        return result.state not in {
            DocumentJobState.RECEIVED,
            DocumentJobState.QUARANTINED,
            DocumentJobState.VALIDATING,
        }

    # ── Intake ──────────────────────────────────────────────────────────

    @policy_operation
    def ingest_stream(
        self,
        source: BinaryIO | Iterable[bytes],
        *,
        filename: str,
        tenant_id: str,
        workspace_id: str,
        actor_id: str,
        title: str | None = None,
        document_id: DocumentId | str | None = None,
        idempotency_key: str | None = None,
        force_ocr: bool = False,
        max_attempts: int | None = None,
        content_length: int | None = None,
    ) -> IngestionResult:
        """Stream bytes into quarantine, register, and enqueue a durable job.

        Raises :class:`~kazma_core.documents.capacity.CapacityError` (409/429/503/
        507) if backpressure/rate/storage limits are exceeded, before any
        bytes are stored.
        """

        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        workspace = _clean(workspace_id, "workspace_id")
        actor = _clean(actor_id, "actor_id")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str) or not idempotency_key.strip()
            or len(idempotency_key) > 256
        ):
            raise DocumentIngestionError("invalid_request", "idempotency_key must contain 1 to 256 characters")
        if idempotency_key is not None and reserved_key(idempotency_key):
            # Retry's own prefix: an upload that took it was later read as a
            # cancelled retry it never was (recheck 3, Y5).
            raise DocumentIngestionError("invalid_request", "idempotency_key may not begin with 'retry:'")
        safe_name = _safe_filename(filename)
        doc_title = (title or safe_name).strip() or safe_name
        if content_length is not None and (
            isinstance(content_length, bool) or not isinstance(content_length, int) or content_length < 0
        ):
            raise DocumentIngestionError("invalid_request", "content_length must be a non-negative integer")
        if content_length is not None and content_length > self.config.intake_max_bytes:
            raise DocumentIngestionError("intake_too_large", "Document exceeds the configured intake size limit")
        attempts = max(1, int(max_attempts) if max_attempts else self.config.worker_max_retries)
        request_digest = hashlib.sha256(json.dumps({
            "actor_id": actor, "workspace_id": workspace, "filename": safe_name,
            "title": doc_title, "document_id": str(DocumentId(document_id)) if document_id is not None else None,
            "force_ocr": bool(force_ocr), "max_attempts": attempts,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

        # Deterministic ids on idempotent replay.
        det_doc = det_ver = det_job = None
        if idempotency_key:
            key = idempotency_key.strip()
            if not key:
                raise DocumentIngestionError("invalid_request", "idempotency_key is empty")
            det_job = JobId(_ingest_identifier(tenant, key, "job"))
            # The stored tenant/key constraint is the lookup authority. Older
            # jobs retain their IDs when the derivation changes.
            existing = self.jobs.get_by_idempotency_key(tenant_id=tenant, idempotency_key=key)
            if existing is not None:
                # Authorize before returning even an opaque id or state. A
                # tenant-level key is not authority to inspect another actor:
                # its holder gets the same conflict as a different request,
                # never a sign of whose document the key named.
                try:
                    self._authorize_job_read(tenant, existing.document_id, actor)
                except DocumentAccessError as exc:
                    raise DocumentIngestionError(
                        "idempotency_conflict", "Idempotency key belongs to another request"
                    ) from exc
                version = self.repository.get_version(
                    tenant_id=tenant, version_id=existing.version_id, actor_id=actor
                )
                if version is None or existing.request_digest != request_digest:
                    raise DocumentIngestionError(
                        "idempotency_conflict", "Idempotency key belongs to another request"
                    )
                try:
                    replay_sha, replay_size = bounded_stream_digest(source, max_bytes=self.config.intake_max_bytes)
                except BlobTooLargeError as exc:
                    raise DocumentIngestionError("intake_too_large", str(exc)) from exc
                if replay_sha != version.source_sha256:
                    raise DocumentIngestionError(
                        "idempotency_conflict", "Idempotency key belongs to different content"
                    )
                if content_length is not None and replay_size != content_length:
                    raise DocumentIngestionError("intake_length_mismatch", "Document length does not match the declared length")
                return IngestionResult(
                    document_id=existing.document_id,
                    version_id=existing.version_id,
                    job_id=existing.id,
                    state=existing.state,
                    reused=True,
                )
            det_doc = DocumentId(_ingest_identifier(tenant, key, "doc"))
            det_ver = VersionId(_ingest_identifier(tenant, key, "ver"))

        # Recheck write authority again at publication, including revocation.
        if document_id is not None and not self.repository.has_access(
            tenant_id=tenant, document_id=DocumentId(document_id), actor_id=actor, permission="write"
        ):
            raise DocumentIngestionError("document_access_denied", "Target document is unavailable")
        det_job = det_job or JobId(uuid.uuid4())
        key = idempotency_key.strip() if idempotency_key else f"intake:{det_job}"
        try:
            self.capacity.check_intake(tenant_id=tenant, byte_size=content_length or 0)
            reservation = self.admissions.reserve(
                tenant_id=tenant, request_key=key, request_digest=request_digest,
                job_id=str(det_job), byte_size=content_length if content_length is not None else self.config.intake_max_bytes,
                config=self.config,
            )
        except CapacityError as exc:
            self.audit.record(
                tenant_id=tenant, event_type="intake", action="refused", outcome="denied",
                actor_id=actor, workspace_id=workspace,
                detail={"reason": exc.reason, "http_status": exc.status, "code": exc.code},
            )
            telemetry.record_intake(accepted=False)
            telemetry.record_intake_rejection(exc.reason)
            raise
        published = False
        lease = _IntakeLease(self.admissions, reservation, float(self.config.intake_lease_seconds))
        try:
            result = self._ingest_reserved(
                source, safe_name=safe_name, tenant=tenant, workspace=workspace, actor=actor,
                doc_title=doc_title, document_id=document_id, det_doc=det_doc, det_ver=det_ver,
                det_job=det_job, key=key, request_digest=request_digest, attempts=attempts,
                force_ocr=force_ocr, content_length=content_length, reservation=reservation,
                lease=lease,
            )
            published = True
            return result
        except IntakeFencedError as exc:
            raise DocumentIngestionError(
                "intake_taken_over",
                "This upload took too long to finish and was cancelled; nothing was saved. Retry it.",
            ) from exc
        finally:
            lease.stop()
            if not published:
                # All or nothing: undo what this intake published before it
                # failed, so the reservation can close and a retry starts clean.
                self._abandon_own_intake(reservation)
            self.admissions.finish(reservation)

    @policy_operation
    def precheck_upload(
        self, *, tenant_id: str, actor_id: str, workspace_id: str, byte_size: int | None,
    ) -> None:
        """Answer an upload BEFORE its body is received (2026-10-13, F08).

        Every refusal ``ingest_stream`` would give for budget reasons --
        writes disabled, too large, storage floor, queue, tenant caps, rate
        window -- is given here, with nothing consumed. The body used to be
        received in full (up to the intake limit) and spooled to the system
        temp directory before any of these was asked. ``ingest_stream``
        remains the authority and re-checks everything.
        """
        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        _clean(actor_id, "actor_id")
        _clean(workspace_id, "workspace_id")
        # A required scanner that cannot run refuses every upload; say so
        # before the body (DOC-A9). Intake still scans and stays the authority.
        # The operator is told once when this begins and when it ends
        # (malware.intake_refusal), never once per upload (5 Dec 2026).
        from .malware import intake_refusal

        refused = intake_refusal(self.config)
        if refused:
            raise DocumentIngestionError(*refused)
        if byte_size is not None and byte_size > self.config.intake_max_bytes:
            raise DocumentIngestionError("intake_too_large", "Document exceeds the configured intake size limit")
        expected = byte_size if byte_size is not None else self.config.intake_max_bytes
        self.capacity.check_intake(tenant_id=tenant, byte_size=expected)
        self.admissions.check(tenant_id=tenant, byte_size=expected, config=self.config)

    def upload_spool_dir(self) -> Path:
        """Where the Web route spools a body: under the storage root, so the
        free-space floor measures it and garbage collection removes what a
        crash left (it used to be the system temp directory)."""
        path = self.config.storage_root / ".upload-staging"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _ingest_reserved(
        self, source: BinaryIO | Iterable[bytes], *, safe_name: str, tenant: str,
        workspace: str, actor: str, doc_title: str, document_id: DocumentId | str | None,
        det_doc: DocumentId | None, det_ver: VersionId | None, det_job: JobId,
        key: str, request_digest: str, attempts: int, force_ocr: bool,
        content_length: int | None, reservation: str, lease: _IntakeLease | None = None,
    ) -> IngestionResult:
        # 1) Stream to quarantine CAS (bounded + tenant-quota enforced).
        try:
            stored = self.storage.for_space(tenant).put_stream(
                source,
                kind="quarantine",
                max_bytes=self.config.intake_max_bytes,
                tenant_id=tenant,
                repository=self.repository,
                tenant_quota_bytes=_space_documents_bytes(tenant, self.config.quota_tenant_bytes),
                expected_byte_size=content_length,
            )
        except BlobTooLargeError as exc:
            self._audit_intake_rejection(tenant, workspace, actor, "intake_too_large")
            raise DocumentIngestionError("intake_too_large", str(exc)) from exc
        except StorageQuotaExceeded as exc:
            self._audit_intake_rejection(tenant, workspace, actor, "quota_exceeded")
            raise DocumentIngestionError("quota_exceeded", str(exc)) from exc
        except BlobChecksumError as exc:
            self._audit_intake_rejection(tenant, workspace, actor, "intake_corrupt")
            raise DocumentIngestionError("intake_corrupt", str(exc)) from exc
        except BlobLengthError as exc:
            self._audit_intake_rejection(tenant, workspace, actor, "intake_length_mismatch")
            raise DocumentIngestionError("intake_length_mismatch", str(exc)) from exc

        # 1b) Optional malware scan on the quarantined bytes (ClamAV when present).
        try:
            from .malware import scan_if_configured

            scan_if_configured(stored.path, self.config, label="intake")
        except DocumentParseError as exc:
            self._audit_intake_rejection(
                tenant, workspace, actor, getattr(exc, "code", "unsafe_document")
            )
            telemetry.record_intake(accepted=False)
            telemetry.record_intake_rejection(getattr(exc, "code", "unsafe_document"))
            raise DocumentIngestionError(
                getattr(exc, "code", "unsafe_document"),
                getattr(exc, "safe_message", str(exc)),
            ) from exc

        # 2) Register blob + document + immutable version. The ids are fixed
        # and recorded first, and every row this intake creates is tagged
        # with its reservation, so a rollback removes exactly those rows.
        planned_doc = DocumentId(document_id) if document_id is not None else (det_doc or new_document_id())
        planned_ver = det_ver or new_version_id()
        if lease is not None:
            lease.check()
        self.admissions.mark_publishing(
            reservation,
            byte_size=stored.byte_size,
            source_sha256=stored.sha256,
            document_id=str(planned_doc),
            version_id=str(planned_ver),
            created_document=document_id is None,
        )
        blob = self.repository.register_blob(
            tenant_id=tenant,
            sha256=stored.sha256,
            byte_size=stored.byte_size,
            storage_kind="quarantine",
        )
        if document_id is not None:
            doc_id = DocumentId(document_id)
            record = self.repository.get_document(
                tenant_id=tenant, document_id=doc_id, actor_id=actor
            )
            if record is None:
                raise DocumentIngestionError(
                    "document_access_denied", "Target document is unavailable"
                )
        else:
            doc_id = planned_doc
            self.repository.create_document(
                tenant_id=tenant,
                owner_id=actor,
                title=doc_title,
                metadata={
                    "original_filename": safe_name,
                    "workspace_id": workspace,
                    "intake_token": reservation,
                },
                document_id=doc_id,
            )

        sniffed = self._probe(stored, safe_name)
        mime = sniffed.result.mime_type if sniffed is not None else "application/octet-stream"
        version = self.repository.create_version(
            tenant_id=tenant,
            document_id=doc_id,
            actor_id=actor,
            source_blob_id=blob.id,
            source_sha256=stored.sha256,
            original_filename=safe_name,
            mime_type=mime,
            metadata={
                "force_ocr": bool(force_ocr),
                "intake_policy_revision": self._policy.revision,
                "intake_token": reservation,
            },
            version_id=planned_ver,
        )

        # 3) Enqueue durable job: the publication, and the fence. It commits
        # only while the reservation is still this process's (admission).
        if lease is not None:
            lease.check()
        job = self.jobs.enqueue(
            tenant_id=tenant,
            workspace_id=workspace,
            document_id=doc_id,
            version_id=version.id,
            idempotency_key=key,
            max_attempts=attempts,
            job_id=det_job,
            actor_id=actor, request_digest=request_digest, force_ocr=bool(force_ocr),
            intake_fence=(reservation, current_owner()),
        )

        # 4) Synchronous quarantine + validation, then hand to the worker.
        job = self._advance_intake(
            job, tenant=tenant, actor=actor, force_ocr=force_ocr, sniffed=sniffed,
        )
        telemetry.record_intake(accepted=True, byte_size=stored.byte_size)
        self.audit.record(
            tenant_id=tenant,
            event_type="intake",
            action="upload",
            outcome="success",
            actor_id=actor,
            workspace_id=workspace,
            document_id=doc_id,
            version_id=version.id,
            job_id=job.id,
            detail={"byte_size": stored.byte_size, "state": job.state.value},
        )
        if document_id is None:
            self._forget_member_checks(tenant)
        logger.info(
            "[documents.ingestion] intake accepted",
            extra=telemetry.correlation_extra(
                tenant_id=tenant,
                workspace_id=workspace,
                document_id=doc_id,
                version_id=version.id,
                job_id=job.id,
            ),
        )
        return IngestionResult(
            document_id=doc_id,
            version_id=version.id,
            job_id=job.id,
            state=job.state,
            reused=False,
        )

    # ── unpublished intakes: own rollback and dead-owner recovery ──────────

    def _rollback_intake(self, row: Mapping[str, Any]) -> bool:
        """Undo one unpublished intake this process owns; True when released.

        A job for it means publication completed: the ordinary close applies.
        Otherwise the rows it created (tagged with its token) are removed and
        the reservation is released; its quarantine bytes are left to GC.
        """

        token, tenant = str(row["token"]), str(row["tenant_id"])
        if self.jobs.get(tenant_id=tenant, job_id=JobId(str(row["job_id"]))) is not None:
            self.admissions.finish(token)
            return True
        if int(row.get("publishing") or 0):
            self.repository.discard_unpublished_intake(
                tenant_id=tenant,
                intake_token=token,
                document_id=str(row.get("document_id") or ""),
                version_id=str(row.get("version_id") or ""),
                created_document=bool(int(row.get("created_document") or 0)),
            )
        return self.admissions.release_owned(token)

    def _discard_tagged(self, row: Mapping[str, Any]) -> bool:
        """Remove the rows one intake tagged with its token, unless its job
        exists (it published). Idempotent: only rows carrying the token."""
        tenant = str(row["tenant_id"])
        if self.jobs.get(tenant_id=tenant, job_id=JobId(str(row["job_id"]))) is not None:
            return False
        removed = self.repository.discard_unpublished_intake(
            tenant_id=tenant,
            intake_token=str(row["token"]),
            document_id=str(row.get("document_id") or ""),
            version_id=str(row.get("version_id") or ""),
            created_document=bool(int(row.get("created_document") or 0)),
        )
        return any(removed.values())

    def _abandon_own_intake(self, token: str) -> None:
        """Best effort, never raising: the intake's own error is the answer."""

        try:
            row = self.admissions.get(token)
            if row is None or not int(row.get("publishing") or 0):
                return  # nothing published: ``finish`` closes it
            if str(row.get("owner") or "") != current_owner():
                # Taken over (fenced): remove what this process wrote under
                # its token -- possibly after the new owner's rollback. The
                # reservation is no longer ours to release.
                self._discard_tagged(row)
                return
            if not int(row.get("active") or 0):
                return
            self._rollback_intake(row)
        except store_errors() + (RuntimeError, ValueError, OSError) as exc:
            logger.warning(
                "[documents.ingestion] a failed intake could not be rolled back (%s); "
                "its reservation stays held until this process restarts",
                type(exc).__name__,
            )

    def _recover_stranded_intakes(self) -> int:
        """Roll back intakes whose owner is provably dead or whose lease lapsed.

        Runs when a service starts and every minute while it runs. A dead
        owner (this host) cannot publish again. An owner that cannot be
        proven dead (another host, an unreadable process) is taken over only
        once its lease has lapsed, and is then fenced (``admission``). A
        legacy row (no owner or no heartbeat) is never taken over: it stays
        held and is reported (``capacity.admission.stranded``). Rows a fenced
        owner wrote after its takeover are removed for a day after it.
        """

        try:
            rows = self.admissions.unpublished()
            now = self.admissions.now_epoch()
        except store_errors() as exc:
            logger.warning("[documents.ingestion] stranded intake scan failed (%s: %s)", type(exc).__name__, exc)
            return 0
        recovered = 0
        this_pass = _Pass(self._said_failures, "stranded intakes")
        for row in rows:
            if self._intake_sweep_stop.is_set():
                return recovered  # stopping: the next start or sweep takes the rest
            owner = str(row.get("owner") or "")
            token = str(row["token"])
            held = is_live(token)  # code here works on it: never taken back, whatever its record reads
            if provably_over(owner, held=held):
                # Its process is gone, or it is this one and no code here works
                # on it: a service of this process that stopped left it (2026-11-08).
                expected_heartbeat = None
            elif not held and lease_lapsed(row, now):
                expected_heartbeat = float(row["heartbeat_epoch"])
            else:
                continue
            # Its own space's statements (S4-01): looked up in another's, a
            # published intake's job reads as missing and it would be removed.
            try:
                with statements_of(row["tenant_id"]), holding(token):  # a concurrent sweep here leaves it alone
                    recovered += self._roll_back_stranded(row, owner, expected_heartbeat)
                this_pass.went_on()
            except _row_errors() as exc:
                if this_pass.failed(exc, f"stranded intake {token} was not taken over"):
                    break
        if recovered:
            logger.info("[documents.ingestion] rolled back %d intake(s) left by a stopped process", recovered)
        if self._intake_sweep_stop.is_set():
            return recovered
        this_pass = _Pass(self._said_failures, "fenced intakes")
        try:
            for row in self.admissions.fenced_recent():
                try:
                    with statements_of(row["tenant_id"]):
                        removed = self._discard_tagged(row)
                    this_pass.went_on()
                except _row_errors() as exc:
                    if this_pass.failed(exc, f"rows a fenced intake ({row['token']}) wrote were not removed"):
                        break
                    continue
                if removed:
                    logger.info(
                        "[documents.ingestion] removed rows a fenced intake wrote after its takeover (%s)",
                        row["token"],
                    )
        except store_errors() + (RuntimeError, ValueError, OSError) as exc:
            logger.warning("[documents.ingestion] fenced intake sweep failed (%s: %s)", type(exc).__name__, exc)
        return recovered

    def _roll_back_stranded(self, row: Mapping[str, Any], owner: str, expected_heartbeat: float | None) -> bool:
        """Take one stranded intake over and undo it; True when released."""
        token = str(row["token"])
        if not self.admissions.claim(
            token, expected_owner=owner, expected_heartbeat=expected_heartbeat
        ):
            return False  # another recoverer took it, its lease was renewed, or it published
        try:
            return self._rollback_intake(row)
        except store_errors() + (RuntimeError, ValueError, OSError) as exc:
            logger.warning(
                "[documents.ingestion] stranded intake %s could not be rolled back (%s: %s); "
                "the next sweep or start retries it",
                token, type(exc).__name__, exc,
            )
            return False

    def _audit_intake_rejection(
        self, tenant: str, workspace: str, actor: str, reason: str
    ) -> None:
        telemetry.record_intake(accepted=False)
        telemetry.record_intake_rejection(reason)
        self.audit.record(
            tenant_id=tenant,
            event_type="intake",
            action="rejected",
            outcome="failure",
            actor_id=actor,
            workspace_id=workspace,
            detail={"reason": reason},
        )

    def _advance_intake(
        self,
        job: DocumentJobRecord,
        *,
        tenant: str,
        actor: str | None,
        force_ocr: bool,
        sniffed: _IntakeSniff | None = None,
    ) -> DocumentJobRecord:
        """RECEIVED -> QUARANTINED -> VALIDATING -> READY_TO_PARSE/OCR_REQUIRED.

        *sniffed*: the inspection this intake already made of the same bytes
        under the same policy (AUD-114); validation reuses it instead of
        launching the parser worker a second time.
        """

        if job.state is DocumentJobState.RECEIVED:
            job = self._transition(job, DocumentJobState.QUARANTINED)
        if job.state is DocumentJobState.QUARANTINED:
            job = self._transition(job, DocumentJobState.VALIDATING)
        if job.state is not DocumentJobState.VALIDATING:
            return job
        try:
            self._validate_and_promote(tenant=tenant, actor=actor, job=job, sniffed=sniffed)
        except DocumentParseError as exc:
            if exc.retryable:
                return self.jobs.record_failure(
                    tenant_id=job.tenant_id, job_id=job.id,
                    expected_state=job.state, expected_version=job.version,
                    owner="intake", error_code=exc.code,
                    error_message=exc.safe_message, transient=True,
                )
            return self._transition(
                job,
                DocumentJobState.REJECTED,
                error_code=exc.code,
                error_message=exc.safe_message,
                event_type="rejected",
            )
        except infrastructure_errors() as exc:
            # Transient infra fault (disk full while staging, OS error re-
            # reading the quarantine blob, momentary DB error on SQLite OR
            # Postgres -- a psycopg error used to reach the generic handler
            # below and REJECT the document permanently). The worker
            # tier already routes TransientDocumentError to RETRY_WAIT; do the
            # same here instead of permanently REJECTing (terminal) — a flaky
            # disk shouldn't force the user to re-upload (audit finding).
            logger.warning(
                "[documents.ingestion] transient validation failure job=%s type=%s",
                job.id, type(exc).__name__,
            )
            # Route through record_failure (the exact worker-tier path) so the
            # row keeps its ACTIVE stage ("validating") and gets retry_at
            # stamped with the shared backoff helper — a bare transition to
            # RETRY_WAIT leaves stage="retry_wait" with retry_at NULL, which
            # claim_next/_claim_target can never reclaim (orphan).
            return self.jobs.record_failure(
                tenant_id=job.tenant_id,
                job_id=job.id,
                expected_state=job.state,
                expected_version=job.version,
                owner="intake",
                error_code="storage_full" if storage_full(exc) else "validation_transient",
                error_message=(
                    f"Document validation hit a transient error ({type(exc).__name__})"
                ),
                transient=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[documents.ingestion] validation failed job=%s type=%s",
                job.id,
                type(exc).__name__,
            )
            return self._transition(
                job,
                DocumentJobState.REJECTED,
                error_code="validation_failed",
                error_message=f"Document validation failed safely ({type(exc).__name__})",
                event_type="rejected",
            )
        target = (
            DocumentJobState.OCR_REQUIRED if force_ocr else DocumentJobState.READY_TO_PARSE
        )
        return self._transition(job, target, event_type="validated")

    def _validate_and_promote(
        self, *, tenant: str, actor: str | None, job: DocumentJobRecord,
        sniffed: _IntakeSniff | None = None,
    ) -> None:
        """Sniff the quarantined blob and physically promote it to originals.

        A *sniffed* inspection is reused only for the same source digest under
        the same policy revision (§19 C); a worker retry, a recovery or a
        policy change sniffs again.
        """

        version = self.repository.get_version(
            tenant_id=tenant, version_id=job.version_id, actor_id=actor
        )
        if version is None:
            raise DocumentParseError("Document version is unavailable", code="document_missing")
        space = self.storage.for_space(tenant)
        quarantine_path = space.locate_blob(kind="quarantine", sha256=version.source_sha256)
        if not quarantine_path.is_file():
            # A validated immutable source can have lost its redundant
            # quarantine copy to GC (or restore). Revalidate the original
            # against today's policy instead of making recovery depend on it.
            quarantine_path = space.locate_blob(kind="originals", sha256=version.source_sha256)
            if not quarantine_path.is_file():
                raise DocumentParseError(
                    "Document source bytes are missing", code="document_missing"
                )
        if (
            sniffed is not None
            and sniffed.sha256 == version.source_sha256
            and sniffed.filename == version.original_filename
            and sniffed.policy_revision == self._policy.revision
        ):
            # The intake's own inspection of these bytes, moments ago, under
            # this policy (audit 2026-10-26 AUD-114): a second parser launch
            # -- a second container in the container profile -- would check
            # exactly the same thing.
            result = sniffed.result
        else:
            with self._materialize(quarantine_path, version.original_filename) as staged:
                result = self.service.inspect_path(staged)
        self.service.registry.resolve(
            mime_type=result.mime_type, extension=result.extension
        )
        # Physically promote to the immutable originals store (same sha).
        with quarantine_path.open("rb") as handle:
            space.put_stream(
                handle,
                kind="originals",
                max_bytes=self.config.intake_max_bytes,
                expected_sha256=version.source_sha256,
            )

    # ── Stage handlers (durable worker) ─────────────────────────────────

    def stage_handlers(self) -> dict[DocumentJobState, Any]:
        return {
            DocumentJobState.VALIDATING: self._stage_validate,
            DocumentJobState.PARSING: self._stage_parse,
            DocumentJobState.OCR_RUNNING: self._stage_ocr,
            DocumentJobState.NORMALIZING: self._stage_normalize,
            DocumentJobState.INDEXING: self._stage_index,
            DocumentJobState.VERIFYING: self._stage_verify,
        }

    @policy_operation
    def _stage_validate(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult:
        context.raise_if_cancelled()
        self._validate_and_promote(tenant=job.tenant_id, actor=None, job=job)
        version = self.repository.get_version(
            tenant_id=job.tenant_id, version_id=job.version_id
        )
        target = (
            DocumentJobState.OCR_REQUIRED
            if (job.force_ocr if job.request_digest else bool(version and version.metadata.get("force_ocr")))
            else DocumentJobState.READY_TO_PARSE
        )
        return StageResult(target, stage=target.value)

    @policy_operation
    def _stage_parse(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult:
        context.raise_if_cancelled()
        self._parse_to_manifest(job, force_ocr=False, context=context)
        return StageResult(DocumentJobState.NORMALIZING, stage="normalizing")

    @policy_operation
    def _stage_ocr(self, job: DocumentJobRecord, context: StageContext) -> StageResult:
        context.raise_if_cancelled()
        self._parse_to_manifest(job, force_ocr=True, context=context)
        return StageResult(DocumentJobState.NORMALIZING, stage="normalizing")

    def _stage_normalize(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult:
        context.raise_if_cancelled()
        if self._read_manifest(job)[1] is None:
            raise TransientDocumentError(
                "manifest_missing", "Normalized document IR is missing"
            )
        return StageResult(DocumentJobState.INDEXING, stage="indexing")

    def _stage_index(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult:
        context.raise_if_cancelled()
        # Auto-index policy is OFF: indexing is an explicit action. This stage
        # only confirms the canonical IR exists before verification.
        return StageResult(DocumentJobState.VERIFYING, stage="verifying")

    def _stage_verify(
        self, job: DocumentJobRecord, context: StageContext
    ) -> StageResult:
        context.raise_if_cancelled()
        space = self.storage.for_space(job.tenant_id)
        staged = space.staged_parse(document_id=job.document_id, version_id=job.version_id,
                                    job_id=str(job.id), attempt=int(job.attempt))
        attempt, data = staged if staged is not None else (None, None)
        if data is None:
            # A parse an earlier build wrote in place, as the version's manifest.
            in_place = space.locate_manifest(document_id=job.document_id, version_id=job.version_id)
            try:
                data = in_place.read_bytes()
            except FileNotFoundError:
                data = None
        if data is None:
            raise TransientDocumentError(
                "manifest_missing", "Verification could not load the document IR"
            )
        try:
            checked_manifest(data, document_id=job.document_id, version_id=job.version_id)
        except ManifestDamaged as exc:
            message = ("Document IR hash failed verification" if exc.code == "ir_hash_mismatch"
                       else "Document IR failed verification")
            raise PermanentDocumentError(exc.code, message) from exc
        # Readers see this parse once the job is ready, never before: a parse
        # cancelled, failed or still unverified was read and indexed when it
        # was written where the version's manifest is (2026-12). The ready
        # transition records which parse this is -- the attempt and the
        # digest of the bytes verified here -- in its own transaction, and
        # only those bytes are ever published or read (recheck 3).
        publication = PublishedParse(attempt, hashlib.sha256(data).hexdigest())
        return StageResult(DocumentJobState.READY, stage="ready", publication=publication,
                           after_commit=(lambda: self._publish_manifest(job, publication))
                           if attempt is not None else None)

    def _parse_to_manifest(
        self, job: DocumentJobRecord, *, force_ocr: bool, context: StageContext | None = None,
    ) -> None:
        from .extract_salvage import salvage_audit_scope

        record = self.repository.get_document(
            tenant_id=job.tenant_id, document_id=job.document_id
        )
        if record is None:
            raise PermanentDocumentError("document_missing", "Document is unavailable")
        actor = job.actor_id

        def audit_egress(provider: str, path: Path, size: int, phase: str) -> None:
            if not isinstance(actor, str) or not actor.strip():
                from .errors import DocumentSecurityError

                raise DocumentSecurityError(
                    "Remote parsing requires the original operation's actor",
                    code="remote_parse_audit_unavailable",
                )
            self.audit.record(
                tenant_id=job.tenant_id, actor_id=actor,
                workspace_id=job.workspace_id, document_id=job.document_id,
                version_id=job.version_id, job_id=job.id,
                event_type="egress", action=f"remote_parse_{phase}",
                outcome="failure" if phase == "failure" else "success",
                detail={"provider": provider, "bytes": int(size)}, required=True,
            )

        # A remote parser is paid with the install's key: a job for a person
        # past their daily limit parses locally only (Spaces S2-02, the review
        # of 3faf46175). Read in this stage's own thread; nothing read while
        # Spaces is not enforced.
        from kazma_core.spaces.daily_limits import call_refusal

        past_limit = call_refusal(actor) if isinstance(actor, str) and actor.strip() else None
        with salvage_audit_scope(audit_egress, remote_refusal=past_limit):
            # Its status says the stage is running before a page is read.
            ocr_progress.start(str(job.id))
            try:
                self._parse_to_manifest_impl(job, force_ocr=force_ocr, context=context)
            finally:
                ocr_progress.clear(str(job.id))

    def _parse_to_manifest_impl(
        self, job: DocumentJobRecord, *, force_ocr: bool, context: StageContext | None = None,
    ) -> None:
        version = self.repository.get_version(
            tenant_id=job.tenant_id, version_id=job.version_id
        )
        if version is None:
            raise PermanentDocumentError(
                "document_missing", "Document version is unavailable"
            )
        originals_path = self.storage.for_space(job.tenant_id).locate_blob(
            kind="originals", sha256=version.source_sha256
        )
        if not originals_path.is_file():
            raise TransientDocumentError(
                "originals_missing", "Original document bytes are unavailable"
            )
        force = force_ocr or (job.force_ocr if job.request_digest else bool(version.metadata.get("force_ocr")))
        # The headroom is the original's own size (audit 2026-10-26 AUD-040):
        # a VersionRecord has no byte_size, so ``getattr(version, "byte_size",
        # 0)`` asked for 0 bytes and a stage started into a disk the copy and
        # the manifest would fill.
        source_bytes = originals_path.stat().st_size
        if self.capacity.below_floor(extra_bytes=2 * source_bytes):
            # Parsing stages a copy and writes a run directory and a manifest:
            # held and retried, never started into a full disk (F08).
            raise TransientDocumentError(
                "storage_full", "Document storage is below its free-space floor"
            )
        # A queued job must obey today's malware policy, not intake's old one.
        from .malware import scan_if_configured

        scan_if_configured(originals_path, self.config, label=f"job {job.id}")
        with self._materialize(originals_path, version.original_filename) as staged:
            # A long scan is OCR'd a few pages per worker run; its status says
            # how far it has got, and a cancel stops it between runs.
            parsed = self.service.parse_ingested_blob(
                staged, force_ocr=force,
                on_progress=lambda done, total: self._progressed(job, context, done, total),
                check_cancelled=context.raise_if_cancelled if context is not None else None,
            )
        # Bind the parsed IR to the durable document/version identity.
        ir = DocumentIR(
            document_id=version.document_id,
            version_id=version.id,
            pages=parsed.pages,
            provenance=parsed.provenance,
            schema_version=parsed.schema_version,
            metadata=parsed.metadata,
        )
        unreadable = unreadable_scan(ir)
        if unreadable is not None:
            # Never "ready" with nothing in it: an outage, retried here (the
            # parse runs again), then a failure the Dashboard says, with Retry.
            raise TransientDocumentError(
                "ocr_unavailable",
                f"This document is a scan and none of its text could be read: {unreadable}. "
                "Turn on OCR or install its engine, then press Retry.",
            )
        self._write_manifest(job, ir)

    # ── Content + inspection ────────────────────────────────────────────

    @policy_operation
    def get_content(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        document_id: DocumentId | str,
        page: int | None = None,
        page_start: int | None = None,
        page_end: int | None = None,
        block: str | int | None = None,
        offset: int = 0,
        max_chars: int = 20_000,
        fence: bool = True,
    ) -> dict[str, Any]:
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        record = self.repository.get_document(
            tenant_id=tenant, document_id=doc_id, actor_id=actor
        )
        if record is None or record.current_version_id is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            )
        version = self.repository.get_version(
            tenant_id=tenant, version_id=record.current_version_id, actor_id=actor
        )
        if version is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document version is unavailable"
            )
        manifest = self._published_manifest(tenant, doc_id, version.id)
        if manifest is None or "ir" not in manifest:
            raise DocumentIngestionError(
                "not_ready", "Document has not finished processing"
            )
        ir = DocumentIR.from_dict(manifest["ir"])
        read = self.service.read_ir(
            ir,
            page=page,
            page_start=page_start,
            page_end=page_end,
            block=block,
            offset=offset,
            max_chars=max_chars,
            fence=fence,
        )
        self.audit.record(
            tenant_id=tenant,
            event_type="access",
            action="read_content",
            outcome="success",
            actor_id=actor,
            document_id=doc_id,
            version_id=version.id,
            detail={"page_start": page_start, "page_end": page_end, "page": page},
        )
        return {
            "document_id": str(doc_id),
            "version_id": str(version.id),
            "page_count": len(ir.pages),
            "mime_type": version.mime_type,
            "text": read.text,
            "fenced": read.fenced,
            "continuation": read.continuation,
            # What the read left out (pages OCR did not read, a truncated sheet).
            "read": read_gaps(ir),
        }

    #: How often a member's share of a space is looked over again in this
    #: process for documents the member cannot open. A document ingested here
    #: clears its space's checks at once (:meth:`_forget_member_checks`); one
    #: ingested by another process is shared within this interval.
    MEMBER_GRANT_INTERVAL_SECONDS = 60.0

    def grant_member_access(self, *, tenant_id: str, member: str, force: bool = False) -> int:
        """Give *member* an ``owner`` ACL row on every document of the space
        *tenant_id* it lacks (Spaces S1-12).

        Inside a space members share everything, so each member reaches every
        document of it; across spaces nothing is shared (every read names its
        tenant). The caller decides that *member* belongs to the space
        (``documents.principal.surface_scope``). Each grant is made by the
        document's own owner through the normal ACL path and audited
        (``grant_member``); ownership never changes. The documents an install
        made before Spaces (owned by ``operator``, ``auto-cookie``, ``agent``)
        reach the owner's account the same way. Returns how many were added.
        Blocking.
        """
        tenant = _clean(tenant_id, "tenant_id")
        principal = _clean(member, "member")
        now = time.monotonic()
        key = (tenant, principal)
        with self._member_lock:
            last = self._member_checked.get(key)
            if not force and last is not None and now - last < self.MEMBER_GRANT_INTERVAL_SECONDS:
                return 0
        granted = 0
        # Only the documents the member lacks, in one joined query (audit
        # 2026-10-26 AUD-115): every document was checked with a query of its
        # own, every minute.
        for record in self.repository.list_documents_by_access(
            tenant_id=tenant, actor_id=principal, permission="owner", granted=False,
        ):
            self.repository.grant_access(
                tenant_id=tenant, document_id=record.id, actor_id=record.owner_id,
                principal_id=principal, permission="owner",
            )
            self.audit.record(
                tenant_id=tenant, event_type="access", action="grant_member",
                outcome="success", actor_id=record.owner_id, document_id=record.id,
                detail={"member": principal},
            )
            granted += 1
        with self._member_lock:
            if len(self._member_checked) >= 4096:
                self._member_checked.clear()
            self._member_checked[key] = now
        if granted:
            logger.info("[documents] shared %d document(s) of space %s with a member", granted, tenant)
        return granted

    def revoke_member_access(self, *, tenant_id: str, member: str) -> int:
        """Take back the share :meth:`grant_member_access` gave *member* in
        the space *tenant_id*: its ACL rows on the documents it does not own
        (Spaces S2-12, a member who left or was removed). The documents it
        owns stay its own. Audited (``revoke_member``) per document. Returns
        how many went. Blocking."""
        tenant = _clean(tenant_id, "tenant_id")
        principal = _clean(member, "member")
        taken = self.repository.revoke_member_access(tenant_id=tenant, principal_id=principal)
        for document_id in taken:
            self.audit.record(
                tenant_id=tenant, event_type="access", action="revoke_member",
                outcome="success", actor_id=principal, document_id=document_id,
                detail={"member": principal},
            )
        with self._member_lock:
            self._member_checked.pop((tenant, principal), None)
        if taken:
            logger.info("[documents] took back %d document share(s) of a member of space %s",
                        len(taken), tenant)
        return len(taken)

    def _forget_member_checks(self, tenant: str) -> None:
        """A document was added to *tenant*: its members are looked over
        again at their next call, not a minute later."""
        with self._member_lock:
            for key in [k for k in self._member_checked if k[0] == tenant]:
                del self._member_checked[key]

    def list_documents(
        self, *, tenant_id: str, actor_id: str
    ) -> list[dict[str, Any]]:
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        rows: list[dict[str, Any]] = []
        # Two queries for the whole list (audit 2026-10-26 AUD-115): the
        # documents the actor may read, joined with their ACL, and each
        # document's newest job. It was a has_access query and a query per
        # job, for every document. The jobs may live in another database
        # than the documents (a SQLite catalog beside a Postgres queue), so
        # the two are not one join. Documents first: a job is created after
        # its document, so every listed document's job is already there.
        readable = self.repository.list_documents_by_access(
            tenant_id=tenant, actor_id=actor, permission="read",
        )
        newest = self.jobs.latest_jobs_by_document(tenant_id=tenant) if readable else {}
        for record in readable:
            job = newest.get(str(record.id))
            latest = [self._job_dict(job)] if job is not None else []
            state = latest[0]["state"] if latest else None
            row = {
                "document_id": str(record.id),
                "title": record.title,
                "current_version_id": str(record.current_version_id)
                if record.current_version_id
                else None,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "state": state,
                "job_id": latest[0]["job_id"] if latest else None,
                # The asker's own document: the one they may move to
                # another of their spaces (Spaces S2-12).
                "mine": record.owner_id == actor,
            }
            need = self._reprocessing_of(job)
            if need is not None:
                # Ready, but never published: it needs reprocessing (recheck 5).
                row.update(state="needs_reprocessing", source_stored=need["source_stored"])
            rows.append(row)
        return rows

    def _reprocessing_of(self, job: DocumentJobRecord | None) -> dict[str, Any] | None:
        """:meth:`reprocessing_needed` of a document's newest job, asked only
        of a ready job with no whole record (an older build's); None when it
        cannot be read (the list still answers)."""
        if job is None or job.state is not DocumentJobState.READY or job.publication_state == RECORDED:
            return None
        try:
            need = self.reprocessing_needed(job.tenant_id, job.document_id, job.version_id)
        except (*store_errors(), OSError) as exc:
            logger.warning("[documents.ingestion] whether a ready version needs reprocessing could not be "
                           "read (%s) job=%s", type(exc).__name__, job.id)
            return None
        return need if need is not None and need["job_id"] == str(job.id) else None

    def get_document_detail(
        self, *, tenant_id: str, actor_id: str, document_id: DocumentId | str
    ) -> dict[str, Any]:
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        record = self.repository.get_document(
            tenant_id=tenant, document_id=doc_id, actor_id=actor
        )
        if record is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            )
        versions = [
            {
                "version_id": str(v.id),
                "version_number": v.version_number,
                "original_filename": v.original_filename,
                "mime_type": v.mime_type,
                "source_sha256": v.source_sha256,
                "created_at": v.created_at,
            }
            for v in self.repository.list_versions(
                tenant_id=tenant, document_id=doc_id, actor_id=actor
            )
        ]
        jobs = self.jobs_for_document(tenant_id=tenant, document_id=doc_id, actor_id=SYSTEM_ACTOR)
        for item in jobs:
            # The one job of the version a Retry rebuilds, when it is ready
            # and never published (recheck 5).
            if item["state"] == DocumentJobState.READY.value:
                need = self._reprocessing_of(self.jobs.get(tenant_id=tenant, job_id=JobId(item["job_id"])))
                if need is not None:
                    item.update(needs_reprocessing=True, source_stored=need["source_stored"])
        try:
            artifacts = self.list_document_artifacts(
                tenant_id=tenant, actor_id=actor, document_id=doc_id
            )
        except DocumentIngestionError:
            artifacts = []
        return {
            "document_id": str(record.id),
            "title": record.title,
            "current_version_id": str(record.current_version_id)
            if record.current_version_id
            else None,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "versions": versions,
            "jobs": jobs,
            "artifacts": artifacts,
            "libraries": self._libraries_holding(tenant, record.id),
        }

    def _libraries_holding(self, tenant: str, doc_id: DocumentId) -> list[dict[str, str]] | None:
        """The Knowledge libraries a document is searchable in, named, for the
        Documents page's remove control (the page could add a document to a
        library and never take it out). None when that is unknown -- no
        knowledge wiring, or the lookup failed -- never an empty list that
        would claim the document is in none."""
        adapter = getattr(self.service, "knowledge_adapter", None)
        if adapter is None:
            return None
        try:
            held = adapter.libraries_holding(tenant_id=tenant, document_id=doc_id)
            out: list[dict[str, str]] = []
            for library_id in held:
                lib = adapter.store.get_library_for_tenant(library_id, tenant) or {}
                out.append({"id": library_id, "name": str(lib.get("name") or library_id)})
            return out
        except Exception:
            logger.warning("[documents] libraries of %s could not be read", doc_id, exc_info=True)
            return None

    def jobs_for_document(
        self, *, tenant_id: str, document_id: DocumentId | str,
        actor_id: str | _SystemActor,
    ) -> list[dict[str, Any]]:
        tenant = _clean(tenant_id, "tenant_id")
        doc_id = DocumentId(document_id)
        self._authorize_job_read(tenant, doc_id, actor_id)
        # Backend-agnostic: works whether the queue is SQLite or Postgres.
        job_ids = self.jobs.document_job_ids(tenant_id=tenant, document_id=doc_id)
        result: list[dict[str, Any]] = []
        for job_id in job_ids:
            job = self.jobs.get(tenant_id=tenant, job_id=JobId(job_id))
            if job is not None:
                result.append(self._job_dict(job))
        return result

    def job_status(
        self, *, tenant_id: str, job_id: JobId | str,
        actor_id: str | _SystemActor,
    ) -> dict[str, Any] | None:
        """The job, or None when it does not exist OR the actor cannot read
        its document -- the two are indistinguishable to the caller."""
        job = self._readable_job(tenant_id, job_id, actor_id)
        if job is None:
            return None
        status = self._job_dict(job)
        progress = ocr_progress.get(str(job.id))
        if progress is not None:
            status["progress"] = progress
        if job.state is DocumentJobState.READY:
            status["read"] = self._read_gaps_of(job)
        return status

    def _read_gaps_of(self, job: DocumentJobRecord) -> dict[str, Any] | None:
        """What a ready job's read left out (``read_gaps``), or None when its
        manifest cannot be read."""
        try:
            manifest = self._published_manifest(job.tenant_id, job.document_id, job.version_id)
            return read_gaps(DocumentIR.from_dict(manifest["ir"])) if manifest and "ir" in manifest else None
        except (OSError, ValueError, KeyError, TypeError, DocumentIngestionError) as exc:
            logger.warning("[documents.ingestion] a ready job's read could not be described (%s)",
                           type(exc).__name__)
            return None

    def job_events(
        self, *, tenant_id: str, job_id: JobId | str,
        actor_id: str | _SystemActor,
    ) -> list[dict[str, Any]]:
        tenant = _clean(tenant_id, "tenant_id")
        if self._readable_job(tenant, job_id, actor_id) is None:
            raise JobNotFoundError("job is unavailable in this tenant")
        events = self.jobs.events(tenant_id=tenant, job_id=JobId(job_id))
        return [
            {
                "event_type": e.event_type,
                "from_state": e.from_state.value if e.from_state else None,
                "to_state": e.to_state.value,
                "stage": e.stage,
                "error_code": e.error_code,
                "error_message": e.error_message,
                "created_at": e.created_at,
            }
            for e in events
        ]

    def _authorize_job_read(
        self, tenant: str, document_id: DocumentId, actor_id: str | _SystemActor,
        *, permission: str = "read",
    ) -> None:
        """Every transport passes its resolved actor; only ``SYSTEM_ACTOR``
        (code that already authorized the read) skips the check. A missing
        actor is refused -- it used to mean "no check" (2026-10-13, F05)."""
        if actor_id is SYSTEM_ACTOR:
            return
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise DocumentAccessError("document access requires an actor")
        if not self.repository.has_access(
            tenant_id=tenant, document_id=document_id,
            actor_id=_clean(actor_id, "actor_id"), permission=permission,
        ):
            raise DocumentAccessError("document is unavailable to this actor")

    def _readable_job(
        self, tenant_id: str, job_id: JobId | str, actor_id: str | _SystemActor,
        *, permission: str = "read",
    ) -> DocumentJobRecord | None:
        tenant = _clean(tenant_id, "tenant_id")
        # A missing caller is refused before the lookup, whether or not the
        # job exists (Q04 defensive check C8, 2026-10-15: an unknown job
        # answered None for a caller with no name).
        if actor_id is not SYSTEM_ACTOR and (not isinstance(actor_id, str) or not actor_id.strip()):
            raise DocumentAccessError("a job read must name its caller")
        job = self.jobs.get(tenant_id=tenant, job_id=JobId(job_id))
        if job is None:
            return None
        try:
            self._authorize_job_read(tenant, job.document_id, actor_id, permission=permission)
        except DocumentAccessError:
            if actor_id is not SYSTEM_ACTOR and (not isinstance(actor_id, str) or not actor_id.strip()):
                raise  # a caller bug, not an access answer
            return None
        return job

    def cancel_job(
        self, *, tenant_id: str, job_id: JobId | str, actor_id: str | _SystemActor
    ) -> dict[str, Any]:
        tenant = _clean(tenant_id, "tenant_id")
        # The same per-principal read gate as get_content: cancelling is
        # destructive control over another principal's ingestion. The actor
        # is required -- the agent tool used to omit it and cancel any job in
        # the tenant -- and an unreadable job is "not found".
        job = self._readable_job(tenant, job_id, actor_id)
        if job is None:
            raise JobNotFoundError("job is unavailable in this tenant")
        # Cancelling changes the document's ingestion: write permission, as a
        # retry needs (Q04 defensive check C8, 2026-10-15: read was enough).
        self._authorize_job_read(tenant, job.document_id, actor_id, permission="write")
        job = self.jobs.request_cancel(tenant_id=tenant, job_id=job.id)
        self.audit.record(
            tenant_id=tenant,
            event_type="cancel",
            action="request_cancel",
            outcome="success",
            actor_id=actor_id if isinstance(actor_id, str) else None,
            document_id=job.document_id,
            job_id=job.id,
            detail={"state": job.state.value},
        )
        return self._job_dict(job)

    @policy_operation
    def retry_job(
        self, *, tenant_id: str, job_id: JobId | str, actor_id: str | _SystemActor
    ) -> dict[str, Any]:
        """Re-enqueue a dead-lettered/rejected job as a fresh version job.

        A failed job has at most one successor (``jobs.retry_key``, the
        store's unique key, made in the enqueue transaction): Retry pressed
        again returns it, and on a successor that failed too it retries
        that one. A new job at every press parsed one version twice.
        """
        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        if self._readable_job(tenant, job_id, actor_id) is None:
            raise JobNotFoundError("job is unavailable in this tenant")
        job = self.jobs.get(tenant_id=tenant, job_id=JobId(job_id))
        if job is None:
            raise JobNotFoundError("job is unavailable in this tenant")
        # Write access first: a repeated Retry returns the successor only to
        # whoever may retry (cancel and retry need write, §19 B4).
        self._authorize_job_read(tenant, job.document_id, actor_id, permission="write")
        seen = {str(job.id)}
        while (successor := self.jobs.retry_successor(tenant_id=tenant, job_id=job.id)) is not None:
            if str(successor.id) in seen:
                break
            seen.add(str(successor.id))
            job = successor
        if len(seen) > 1 and not self._retryable(job):
            return self._job_dict(job)  # already retried: the one successor
        if not self._retryable(job):
            raise InvalidJobTransitionError(
                "only dead-lettered or rejected jobs, a cancelled retry, or a ready version that needs "
                "reprocessing can be retried"
            )
        if job.state is DocumentJobState.READY and not self._source_stored(tenant, job.version_id):
            raise DocumentIngestionError(
                "source_not_stored",
                "The original file of this document is not stored, so it cannot be processed again; "
                "upload the document again",
            )
        version = self.repository.get_version(
            tenant_id=tenant, version_id=job.version_id
        )
        if version is None:
            raise JobNotFoundError("document version is unavailable")
        owner_record = self.repository.get_document(
            tenant_id=tenant, document_id=job.document_id
        )
        if owner_record is None:
            raise DocumentAccessError("document is unavailable to this actor")
        actor_text = actor_id if isinstance(actor_id, str) else ""
        owner = owner_record.owner_id
        force = job.force_ocr if job.request_digest else bool(version.metadata.get("force_ocr"))
        identifier = JobId(uuid.uuid4())
        key = retry_key(job.id)
        digest = hashlib.sha256(json.dumps({
            "retry_of": str(job.id), "actor_id": actor_text, "force_ocr": force,
            "workspace_id": job.workspace_id, "source_sha256": version.source_sha256,
            "max_attempts": job.max_attempts,
        }, sort_keys=True).encode("utf-8")).hexdigest()
        self.capacity.check_intake(tenant_id=tenant)
        config = self.config
        # Find or make the one successor in ONE transaction keyed by the
        # retry key, the queue's budgets charged inside it (recheck 3, Y3 and
        # X11): another press's successor is answered only once it is
        # committed, and a press that fails leaves nothing anyone was told of.
        fresh = self.jobs.enqueue(
            tenant_id=tenant, workspace_id=job.workspace_id,
            document_id=job.document_id, version_id=job.version_id,
            idempotency_key=key, job_id=identifier, max_attempts=job.max_attempts,
            actor_id=actor_text, request_digest=digest, force_ocr=force,
            successor_of=job.id,
            admit=lambda cursor: self.admissions.charge_successor(
                cursor, tenant_id=tenant, request_key=key, request_digest=digest,
                job_id=str(identifier), config=config,
            ),
        )
        if str(fresh.id) != str(identifier):
            return self._job_dict(fresh)  # made by another press; it advances it
        fresh = self._advance_intake(
            fresh, tenant=tenant, actor=owner, force_ocr=force
        )
        self.audit.record(
            tenant_id=tenant,
            event_type="retry",
            action="reenqueue",
            outcome="success",
            actor_id=actor_id or owner,
            document_id=job.document_id,
            job_id=fresh.id,
            detail={"state": fresh.state.value},
        )
        return self._job_dict(fresh)

    def _retryable(self, job: DocumentJobRecord) -> bool:
        """Whether Retry makes *job* a successor: a failed job (dead-lettered
        or rejected), or a retry that was cancelled (recheck 2, X10: a
        cancelled successor left its failed version with no way on). A
        cancelled job is a retry only when its key names a real job of the
        same document and version (``jobs.retried_job``; recheck 3, Y5: an
        upload keyed ``retry:...`` was taken for one). One rule for the
        retry chain and a Retry pressed on the job itself."""
        if job.state in {DocumentJobState.DEAD_LETTER, DocumentJobState.REJECTED}:
            return True
        if job.state is DocumentJobState.READY:
            # A ready version never published -- no positive evidence of the
            # parse that made it ready (recheck 5) -- is rebuilt by Retry from
            # its stored original.
            return self._reprocessing_of(job) is not None
        if job.state is not DocumentJobState.CANCELLED:
            return False
        named = retried_job(job.idempotency_key)
        if named is None:
            return False
        before = self.jobs.get(tenant_id=job.tenant_id, job_id=JobId(named))
        return (before is not None and str(before.document_id) == str(job.document_id)
                and str(before.version_id) == str(job.version_id))

    # ── Knowledge integration (explicit index/search) ───────────────────

    @policy_operation
    def index_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        document_id: DocumentId | str,
        library_id: str,
    ) -> dict[str, Any]:
        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        record = self.repository.get_document(
            tenant_id=tenant, document_id=doc_id, actor_id=actor
        )
        if record is None or record.current_version_id is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            )
        manifest = self._published_manifest(tenant, doc_id, record.current_version_id)
        if manifest is None or "ir" not in manifest:
            raise DocumentIngestionError(
                "not_ready", "Document has not finished processing"
            )
        ir = DocumentIR.from_dict(manifest["ir"])
        result = self.service.index_document_ir(
            ir, tenant_id=tenant, actor_id=actor, library_id=_clean(library_id, "library_id")
        )
        payload = self._result_payload(result)
        if isinstance(payload, dict):
            payload["read"] = read_gaps(ir)  # what the index could not hold
        chunk_count = int(payload.get("chunk_count") or payload.get("chunks") or 0)
        telemetry.record_indexing(chunks=chunk_count)
        self.audit.record(
            tenant_id=tenant,
            event_type="index",
            action="publish",
            outcome="success",
            actor_id=actor,
            document_id=doc_id,
            version_id=record.current_version_id,
            detail={"library_id": _clean(library_id, "library_id"), "chunk_count": chunk_count},
        )
        return payload

    def unindex_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        document_id: DocumentId | str,
        library_id: str,
        library_generation: str | None = None,
    ) -> dict[str, Any]:
        """Take a document out of a library. *library_generation*: the
        library a Knowledge delete read; a library made again under the id
        since is not touched (``library_not_found``; recheck 3, X1)."""
        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        lib = _clean(library_id, "library_id")
        doc_id = DocumentId(document_id)
        result = self.service.unindex_document(
            tenant_id=tenant,
            actor_id=actor,
            library_id=lib,
            document_id=doc_id,
            library_generation=library_generation,
        )
        payload = self._result_payload(result)
        self.audit.record(
            tenant_id=tenant,
            event_type="unindex",
            action="remove",
            outcome="success",
            actor_id=actor,
            document_id=doc_id,
            detail={"library_id": lib},
        )
        return payload

    def indexed_document_ids(self, *, tenant_id: str, library_id: str) -> tuple[str, ...]:
        """The documents this store records as searchable in a library of
        *tenant_id* -- what a Knowledge library delete must still finish
        besides what the library holds searchable (an unindex whose mark of
        the record failed). Read in that space."""
        tenant = _clean(tenant_id, "tenant_id")
        with statements_of(tenant):
            return self.repository.indexed_document_ids(tenant_id=tenant,
                                                        library_id=_clean(library_id, "library_id"))

    async def search_library(
        self, *, tenant_id: str, library_id: str, query: str, top_k: int = 5,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        result = await self.service.search_library(
            _clean(query, "query"),
            tenant_id=_clean(tenant_id, "tenant_id"),
            library_id=_clean(library_id, "library_id"),
            top_k=top_k,
            actor_id=(_clean(actor_id, "actor_id") if actor_id else None),
        )
        return self._result_payload(result)

    def delete_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        document_id: DocumentId | str,
        reason: str = "user_requested",
    ) -> dict[str, Any]:
        """Unindex + tombstone a document (physical bytes reclaimed later by GC).

        *reason* may not be one Kazma's own move writes (:data:`MOVE_REASONS`):
        the line a shared space keeps for a document taken out of it is
        never written by a delete (Spaces S2-12)."""
        if _clean(reason, "reason") in MOVE_REASONS:
            raise DocumentIngestionError("reserved_reason", "That reason is Kazma's own.")
        return self._tombstone(tenant_id=tenant_id, actor_id=actor_id, document_id=document_id,
                               reason=reason)

    def move_document(
        self,
        *,
        document_id: DocumentId | str,
        from_tenant: str,
        to_tenant: str,
        actor_id: str,
        workspace_id: str,
        taken_out: bool,
    ) -> dict[str, Any]:
        """Move *actor_id*'s own document from the space *from_tenant* to
        *to_tenant* (Spaces S2-12): its original goes through the target
        space's own intake, as an upload by the same person would (checked,
        parsed and indexed there), then the source is unindexed and
        tombstoned. Never two copies: a source that cannot be retired takes
        the new one back. *taken_out*: leaving a shared space for the
        person's own, which the shared space keeps as a line
        (:meth:`taken_out_documents`). The caller checks the spaces
        (``spaces.moves``). Blocking."""
        self._require_writes_enabled()
        source = _clean(from_tenant, "from_tenant")
        target = _clean(to_tenant, "to_tenant")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        # One move of a document at a time, from reading it to retiring it
        # (the S2-12 review, finding 3: two at once left it in neither space).
        with _move_lock(source, str(doc_id)):
            moved = self._move_locked(source=source, target=target, actor=actor, doc_id=doc_id,
                                      workspace_id=workspace_id, taken_out=taken_out)
        for tenant, action, document in ((source, "moved_out", doc_id), (target, "moved_in", moved.document_id)):
            with statements_of(tenant):
                self.audit.record(
                    tenant_id=tenant, event_type="access", action=action, outcome="success",
                    actor_id=actor, document_id=document,
                    detail={"reason": "taken_out" if taken_out else "shared_to_space"},
                )
        logger.info("[documents] a document moved from space %s to %s", source, target)
        return {"document_id": str(moved.document_id), "job_id": str(moved.job_id)}

    def _move_locked(self, *, source: str, target: str, actor: str, doc_id: DocumentId,
                     workspace_id: str, taken_out: bool) -> IngestionResult:
        """The move itself, under its document's lock: recorded before it
        starts (:data:`MOVES_KEY`) and settled when it ends, its own copy
        under a key of this attempt alone."""
        try:
            record = self.repository.get_document(tenant_id=source, document_id=doc_id, actor_id=actor)
        except DocumentAccessError:
            record = None  # not theirs to read: not theirs to move
        if (record is None or record.deleted_at or record.owner_id != actor
                or record.current_version_id is None):
            raise DocumentIngestionError("not_movable", "Only your own document can be moved.")
        if len(self.repository.list_versions(tenant_id=source, document_id=doc_id, actor_id=actor)) > 1:
            raise DocumentIngestionError(
                "more_than_one_version",
                "This document has earlier versions, and a move would leave them behind, so it cannot "
                "be moved yet. Keep it where it is, or upload its current file in the other space.",
            )
        version = self.repository.get_version(
            tenant_id=source, version_id=record.current_version_id, actor_id=actor)
        blob = self.repository.get_blob(tenant_id=source, blob_id=version.source_blob_id) if version else None
        if version is None or blob is None:
            raise DocumentIngestionError("not_movable", "This document's original is not there to move.")
        # The copy is made, and taken back, inside the target as the same
        # person (S4-01): the request is bound to the source. Asked here,
        # after the wait for the lock and before anything moves: in the
        # meantime they may have left either space, or one is being erased.
        in_target = self._still_in_both(source, target, actor)
        attempt = uuid.uuid4().hex
        key = f"move:{attempt}"
        _record_move(attempt, {"source": source, "target": target, "document_id": str(doc_id),
                               "actor": actor, "key": key, "copy": "", "at": time.time()})
        try:
            original = self.storage.for_space(source).locate_blob(kind=blob.storage_kind, sha256=blob.sha256)
            with original.open("rb") as stream, in_target():
                moved = self.ingest_stream(
                    stream, filename=version.original_filename, tenant_id=target,
                    workspace_id=workspace_id, actor_id=actor, title=record.title, idempotency_key=key,
                    content_length=blob.byte_size,
                )
            _record_move(attempt, {"copy": str(moved.document_id)})
            retired = False
            try:
                # Once more, the copy made, as every other move asks: a space
                # they left meanwhile does not keep what they moved into it.
                self._still_in_both(source, target, actor)
                self._tombstone(tenant_id=source, actor_id=actor, document_id=doc_id,
                                reason="taken_out" if taken_out else "shared_to_space")
                retired = True
            finally:
                # Only a copy this attempt made, and only while the source
                # is still there: never the one thing left of the document.
                if not retired and not moved.reused and self._still_there(source, doc_id):
                    logger.warning("[documents] a move's source was not retired: the copy is taken back")
                    with in_target():
                        self._tombstone(tenant_id=target, actor_id=actor, document_id=moved.document_id,
                                        reason="user_requested")
        finally:
            _settle_move(attempt)
        return moved

    @staticmethod
    def _still_in_both(source: str, target: str, actor: str) -> Callable[[], AbstractContextManager[object]]:
        """What *actor*'s own act in *target* runs in, while they are in both
        of the move's spaces; else the move's refusal."""
        try:
            if spaces_enforced() and not may_act_here(actor, source):
                raise AskerLeft("the person is no longer in the space this document is in")
            return resolve_act_of(target, actor)
        except AskerLeft as exc:
            raise DocumentIngestionError("not_yours", "That is not yours to move there.") from exc

    def _still_there(self, tenant: str, document_id: DocumentId | str) -> bool:
        with statements_of(tenant):
            record = self.repository.get_document(tenant_id=tenant, document_id=DocumentId(document_id))
        return record is not None and not record.deleted_at

    def settle_moves(self) -> list[dict[str, Any]]:
        """Settle every move a stop or a crash cut off (the S2-12 review,
        finding 5): a copy the move made while its source is still there is
        taken back, so the document is where it was; a move whose source was
        retired is done. Blocking; run at every start, before any move."""
        settled: list[dict[str, Any]] = []
        rows = _Pass(self._said_failures, "cut-off moves")
        for attempt, entry in sorted(_moves_under_way().items()):
            try:
                outcome = self._settle_one_move(entry)
                rows.went_on()
            except _row_errors() as exc:
                # This move stays recorded; the others are settled.
                if rows.failed(exc, f"a cut-off move ({attempt}) was not settled"):
                    break
                continue
            _settle_move(attempt)
            settled.append({"attempt": attempt, "outcome": outcome})
            logger.info("[documents] a cut-off move settled: %s", outcome)
        return settled

    def _settle_one_move(self, entry: Mapping[str, Any]) -> str:
        """Settle one move :meth:`settle_moves` found; what came of it. Each
        half in its own space (S4-01): the source's is only read, the copy is
        taken back as its person, where it is."""
        source, target = str(entry.get("source") or ""), str(entry.get("target") or "")
        doc_id, actor = str(entry.get("document_id") or ""), str(entry.get("actor") or "")
        copy = str(entry.get("copy") or "")
        if not copy and target and entry.get("key"):
            with statements_of(target):
                job = self.jobs.get_by_idempotency_key(tenant_id=target, idempotency_key=str(entry["key"]))
            copy = str(job.document_id) if job is not None else ""
        if not copy:
            return "nothing_copied"
        if not (source and doc_id and self._still_there(source, doc_id) and self._still_there(target, copy)):
            return "done"
        with work_of(target, actor):
            self._tombstone(tenant_id=target, actor_id=actor, document_id=copy, reason="user_requested")
        return "copy_taken_back"

    def taken_out_documents(self, *, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The documents taken out of the space *tenant_id* by the people who
        made them (Spaces S2-12), newest first: what the shared space keeps
        as a line. Only Kazma's own move writes such a tombstone."""
        tenant = _clean(tenant_id, "tenant_id")
        return [
            {"document_id": str(row["document_id"]), "title": str(row["title"] or ""),
             "by": str(row["deleted_by"] or ""), "at": str(row["deleted_at"] or "")}
            for row in self.repository.taken_out(tenant_id=tenant, limit=max(1, min(int(limit), 200)))
        ]

    def _tombstone(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        document_id: DocumentId | str,
        reason: str,
    ) -> dict[str, Any]:
        self._require_writes_enabled()
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        result = self.service.delete_document(
            tenant_id=tenant,
            actor_id=actor,
            document_id=doc_id,
            reason=_clean(reason, "reason"),
        )
        if not result.ok:
            self.audit.record(
                tenant_id=tenant,
                event_type="delete",
                action="tombstone",
                outcome="failure",
                actor_id=actor,
                document_id=doc_id,
                detail={"code": result.code},
            )
            raise DocumentIngestionError(
                result.code or "document_delete_failed",
                result.message or "Document deletion failed",
            )
        self.audit.record(
            tenant_id=tenant,
            event_type="delete",
            action="tombstone",
            outcome="success",
            actor_id=actor,
            document_id=doc_id,
            detail={"reason": _clean(reason, "reason")},
        )
        serialized = result.to_dict()
        return {"document_id": str(doc_id), "deleted": True, "data": serialized.get("data")}

    # ── Document actions (convert / pdf / redact / generate) ─────────────

    @policy_operation
    async def convert_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_id: DocumentId | str,
        target_format: str,
        output_name: str | None = None,
    ) -> dict[str, Any]:
        """Convert a document's current immutable version to ``target_format``.

        Resolves the version with tenant+actor ACL, materializes only its
        immutable ``originals`` blob, and delegates to
        :meth:`DocumentService.convert` under the exact durable scope. No raw
        path is ever accepted; the produced artifact is tenant-owned.
        """

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        fmt = _clean(target_format, "target_format").lower().lstrip(".")
        doc_id = DocumentId(document_id)
        _record, version = await asyncio.to_thread(
            self._resolve_current_version,
            tenant=tenant, actor=actor, doc_id=doc_id
        )
        ocr_export = await asyncio.to_thread(
            self._ocr_text_payload,
            doc_id, version, fmt, title=output_name or _record.title or "Document")
        if ocr_export is not None:
            # A scanned document's Word or Markdown file is its OCR text: the
            # scan itself converted is page images with no text, and slow
            # enough to time out (2026-10-22, a 54-page scan).
            generated_format, payload = ocr_export
            # Under the document's durable scope, as the non-OCR convert: the
            # service stores an artifact only for a scope that names the
            # document and version. Without them the returned artifact_id was
            # never recorded, the download answered 404 and the agent's
            # saved copy failed (audit 2026-10-26 AUD-009).
            result = await self.service.generate(
                generated_format,
                self._bounded_payload(payload),
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                output_name=output_name or _record.title or "Document",
                export_dir=None,
                document_id=doc_id,
                version_id=version.id,
            )
            return await asyncio.to_thread(
            self._audited_artifact,
                result, tenant=tenant, actor=actor, doc_id=doc_id,
                event_type="convert", action="convert",
                detail={"target_format": fmt, "source": "ocr_text"},
                failure_metric="generation",
            )
        with await asyncio.to_thread(self._materialize_original, version) as staged:
            result = await self.service.convert(
                staged,
                fmt,
                approved_path=staged,
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                output_name=output_name,
                export_dir=None,
                document_id=doc_id,
                version_id=version.id,
            )
        return await asyncio.to_thread(
            self._audited_artifact,
            result, tenant=tenant, actor=actor, doc_id=doc_id,
            event_type="convert", action="convert",
            detail={"target_format": fmt}, failure_metric="generation",
        )

    #: Target formats a scanned document is exported to from its OCR text.
    _OCR_TEXT_FORMATS = {"docx": "docx", "md": "markdown", "markdown": "markdown"}

    def _ocr_text_payload(
        self, doc_id: DocumentId, version: Any, fmt: str, *, title: str,
    ) -> tuple[str, dict[str, Any]] | None:
        """The generator payload of a scanned document's text, or None.

        None unless the target is Word or Markdown and the stored read came
        from OCR (its manifest names OCR'd pages): a document with a text
        layer converts from its original file as before. One section a page,
        headed by the page number, its blocks in reading order.
        """

        generated = self._OCR_TEXT_FORMATS.get(fmt)
        if generated is None:
            return None
        manifest = self._published_manifest(version.tenant_id, doc_id, version.id)
        if not manifest or "ir" not in manifest:
            return None
        ir = DocumentIR.from_dict(manifest["ir"])
        ocr = dict(ir.metadata.get("ocr") or {})
        if not ocr.get("completed_pages"):
            return None
        from kazma_core.documents.arabic import is_rtl_dominant

        bodies = [("\n\n".join(block.text.strip() for block in page.blocks if block.text.strip()),
                   page.page_number) for page in ir.pages]
        # The headings are in the document's own language: "Page 3" over an
        # Arabic page read as an English heading in an Arabic file.
        arabic = is_rtl_dominant(" ".join(body for body, _ in bodies)[:20000])
        page_word, empty = ("\u0635\u0641\u062d\u0629", "(\u0644\u0645 \u064a\u064f\u0642\u0631\u0623 \u0646\u0635)") if arabic else ("Page", "(no text read)")
        sections = [{"heading": f"{page_word} {number}", "body": body or empty} for body, number in bodies]
        return generated, {"title": title, "sections": sections, "tables": []}

    @policy_operation
    async def pdf_info_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_id: DocumentId | str,
    ) -> dict[str, Any]:
        """Return a safe structural report for a document's current PDF version."""

        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        doc_id = DocumentId(document_id)
        _record, version = await asyncio.to_thread(
            self._resolve_current_version,
            tenant=tenant, actor=actor, doc_id=doc_id
        )
        with await asyncio.to_thread(self._materialize_original, version) as staged:
            result = await self.service.pdf_info(
                staged,
                approved_path=staged,
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
            )
        return self._report_payload(result)

    @policy_operation
    async def pdf_split_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_id: DocumentId | str,
        start_page: int = 1,
        end_page: int = 0,
        output_name: str | None = None,
    ) -> dict[str, Any]:
        """Split a page range from a document's current PDF version."""

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        doc_id = DocumentId(document_id)
        start = self._require_page(start_page, "start_page")
        end = self._require_page(end_page, "end_page", allow_zero=True)
        if end and end < start:
            raise DocumentIngestionError(
                "invalid_request", "end_page must be greater than or equal to start_page"
            )
        _record, version = await asyncio.to_thread(
            self._resolve_current_version,
            tenant=tenant, actor=actor, doc_id=doc_id
        )
        with await asyncio.to_thread(self._materialize_original, version) as staged:
            result = await self.service.pdf_split(
                staged,
                approved_path=staged,
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                start_page=start,
                end_page=end,
                output_name=output_name,
                export_dir=None,
                document_id=doc_id,
                version_id=version.id,
            )
        return await asyncio.to_thread(
            self._audited_artifact,
            result, tenant=tenant, actor=actor, doc_id=doc_id,
            event_type="mutate", action="split",
            detail={"page_start": start, "page_end": end}, failure_metric="generation",
        )

    @policy_operation
    async def pdf_fill_form_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_id: DocumentId | str,
        fields: dict[str, str],
        output_name: str | None = None,
    ) -> dict[str, Any]:
        """Fill AcroForm fields on a document's current PDF version."""

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        doc_id = DocumentId(document_id)
        clean_fields = self._require_form_fields(fields)
        _record, version = await asyncio.to_thread(
            self._resolve_current_version,
            tenant=tenant, actor=actor, doc_id=doc_id
        )
        with await asyncio.to_thread(self._materialize_original, version) as staged:
            result = await self.service.pdf_fill_form(
                staged,
                clean_fields,
                approved_path=staged,
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                output_name=output_name,
                export_dir=None,
                document_id=doc_id,
                version_id=version.id,
            )
        return await asyncio.to_thread(
            self._audited_artifact,
            result, tenant=tenant, actor=actor, doc_id=doc_id,
            event_type="mutate", action="fill_form",
            detail={"field_count": len(clean_fields)}, failure_metric="generation",
        )

    @policy_operation
    async def redact_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_id: DocumentId | str,
        terms: list[str],
        output_name: str | None = None,
    ) -> dict[str, Any]:
        """Physically redact terms from a document's current PDF version.

        Redaction terms are validated but never logged or persisted here; the
        isolated worker protocol/manifest deliberately excludes them.
        """

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        doc_id = DocumentId(document_id)
        clean_terms = self._require_terms(terms)
        _record, version = await asyncio.to_thread(
            self._resolve_current_version,
            tenant=tenant, actor=actor, doc_id=doc_id
        )
        with await asyncio.to_thread(self._materialize_original, version) as staged:
            result = await self.service.redact(
                staged,
                clean_terms,
                approved_path=staged,
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                output_name=output_name,
                export_dir=None,
                document_id=doc_id,
                version_id=version.id,
            )
        return await asyncio.to_thread(
            self._audited_artifact,
            result, tenant=tenant, actor=actor, doc_id=doc_id,
            event_type="redact", action="redact",
            detail={"term_count": len(clean_terms)}, failure_metric="redaction",
        )

    @policy_operation
    async def merge_documents(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        document_ids: list[DocumentId | str],
        output_name: str | None = None,
    ) -> dict[str, Any]:
        """Merge several documents' current PDF versions into one artifact.

        All inputs must belong to the same tenant/actor/workspace. The merged
        artifact is owned by the first input document so it is tenant-scoped
        and downloadable by its opaque artifact ID.
        """

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        if not isinstance(document_ids, (list, tuple)) or len(document_ids) < 2:
            raise DocumentIngestionError(
                "invalid_request", "merge requires at least two document IDs"
            )
        if len(document_ids) > self.config.intake_max_files:
            raise DocumentIngestionError("invalid_request", "too many documents to merge")
        doc_ids = [DocumentId(value) for value in document_ids]
        owner_doc: DocumentId | None = None
        owner_version_id: VersionId | None = None
        materialized: list[DocumentIngestionService._Materialized] = []
        paths: list[Path] = []
        try:
            for doc_id in doc_ids:
                _record, version = await asyncio.to_thread(
            self._resolve_current_version,
                    tenant=tenant, actor=actor, doc_id=doc_id
                )
                if owner_doc is None:
                    owner_doc = doc_id
                    owner_version_id = version.id
                handle = await asyncio.to_thread(self._materialize_original, version)
                staged = handle.__enter__()
                materialized.append(handle)
                paths.append(staged)
            result = await self.service.pdf_merge(
                tuple(paths),
                approved_paths=tuple(paths),
                tenant_id=tenant,
                workspace_id=workspace,
                actor_id=actor,
                output_name=output_name,
                export_dir=None,
                document_id=owner_doc,
                version_id=owner_version_id,
            )
        finally:
            for handle in reversed(materialized):
                handle.__exit__(None, None, None)
        return await asyncio.to_thread(
            self._audited_artifact,
            result, tenant=tenant, actor=actor, doc_id=owner_doc,
            event_type="generate", action="merge",
            detail={"count": len(doc_ids)}, failure_metric="generation",
        )

    @policy_operation
    async def generate_document(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        workspace_id: str,
        target_format: str,
        payload: dict[str, Any],
        output_name: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Generate a verified artifact, then durably ingest it as a document.

        The renderer runs in isolation with **no** durable scope (a transient
        CAS artifact). Its verified bytes are then re-ingested through the
        normal durable pipeline so the caller receives a tenant-owned
        ``document_id``/``version_id``/``job_id`` and a downloadable result.
        """

        await asyncio.to_thread(self._require_writes_enabled)
        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        workspace = _clean(workspace_id, "workspace_id")
        fmt = _clean(target_format, "target_format").lower().lstrip(".")
        bounded = self._bounded_payload(payload)
        result = await self.service.generate(
            fmt,
            bounded,
            tenant_id=tenant,
            workspace_id=workspace,
            actor_id=actor,
            output_name=output_name,
            export_dir=None,
        )
        if not result.ok:
            telemetry.record_generation_failure("generate")
            await asyncio.to_thread(
                self.audit.record,
                tenant_id=tenant, event_type="generate", action="generate",
                outcome="failure", actor_id=actor,
                detail={"target_format": fmt, "code": result.code or "generation_failed"},
            )
            raise DocumentIngestionError(
                result.code or "document_operation_failed",
                result.message or "Document generation failed",
            )
        artifact = result.data
        if artifact is None:
            raise DocumentIngestionError(
                "document_service_contract_error",
                "Generation succeeded but returned no artifact",
            )
        extension = artifact.manifest.output_extension.lstrip(".") or fmt
        stem = _safe_filename(output_name or str(bounded.get("title", "document")))
        stem = Path(stem).stem or "document"
        filename = f"{stem}.{extension}"
        storage_path = artifact.storage_path

        def _ingest_generated() -> Any:
            # Intake launches the parser worker twice, scans, fsyncs and
            # writes the catalog: seconds normally, minutes under load. It ran
            # on the event loop and froze every chat stream meanwhile (audit
            # 2026-10-26 AUD-110).
            #
            # The transient artifact is left to garbage collection (audit
            # 2026-10-26 AUD-041): its CAS path is shared by every tenant, and
            # a cleanup that asked only this tenant's references unlinked a
            # blob another tenant's artifact row still named. GC asks every
            # tenant, waits out its grace period and re-checks before it
            # deletes (retention._sweep_kind / _is_live_reference).
            with storage_path.open("rb") as source:
                return self.ingest_stream(
                    source,
                    filename=filename,
                    tenant_id=tenant,
                    workspace_id=workspace,
                    actor_id=actor,
                    title=title or stem,
                )

        ingest = await asyncio.to_thread(_ingest_generated)
        payload_out = ingest.to_dict()
        payload_out["target_format"] = fmt
        payload_out["warnings"] = list(result.warnings)
        await asyncio.to_thread(
            self.audit.record,
            tenant_id=tenant, event_type="generate", action="generate",
            outcome="success", actor_id=actor,
            document_id=ingest.document_id, version_id=ingest.version_id,
            job_id=ingest.job_id, detail={"target_format": fmt},
        )
        return payload_out

    # ── Secure artifact retrieval ────────────────────────────────────────

    def resolve_artifact_blob(
        self, *, tenant_id: str, actor_id: str, artifact_id: ArtifactId | str
    ) -> dict[str, Any]:
        """Resolve a downloadable artifact blob by opaque ID (ACL enforced).

        Returns a safe descriptor (physical path + download filename + mime)
        without exposing any server path to the caller. Returns cross-tenant
        and cross-actor requests as an access denial (mapped to 404 upstream).
        """

        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        try:
            identifier = ArtifactId(artifact_id)
        except (TypeError, ValueError) as exc:
            raise DocumentIngestionError(
                "artifact_access_denied", "Artifact is unavailable"
            ) from exc
        try:
            record = self.repository.get_artifact(
                tenant_id=tenant, artifact_id=identifier, actor_id=actor
            )
        except Exception as exc:  # ACL/lookup failures are denials
            raise DocumentIngestionError(
                "artifact_access_denied", "Artifact is unavailable"
            ) from exc
        if record is None:
            raise DocumentIngestionError(
                "artifact_access_denied", "Artifact is unavailable"
            )
        blob = self.repository.get_blob(tenant_id=tenant, blob_id=record.blob_id)
        if blob is None:
            raise DocumentIngestionError(
                "artifact_access_denied", "Artifact content is unavailable"
            )
        path = self.storage.for_space(tenant).locate_blob(kind=blob.storage_kind, sha256=blob.sha256)
        if not path.is_file():
            raise DocumentIngestionError(
                "not_ready", "Artifact content is unavailable"
            )
        metadata = record.metadata if isinstance(record.metadata, dict) else {}
        extension = str(metadata.get("output", {}).get("extension") or "").lstrip(".")
        mime = str(metadata.get("output", {}).get("mime_type") or "application/octet-stream")
        operation = str(record.artifact_type or "artifact").replace(":", "-")
        short = str(identifier)[:8]
        suffix = f".{extension}" if extension else ""
        self.audit.record(
            tenant_id=tenant,
            event_type="download",
            action="artifact",
            outcome="success",
            actor_id=actor,
            document_id=record.document_id,
            version_id=record.version_id,
            detail={"artifact_type": operation, "byte_size": blob.byte_size},
        )
        return {
            "path": path,
            "filename": f"{operation}-{short}{suffix}",
            "mime_type": mime,
            "size": blob.byte_size,
            "artifact_id": str(identifier),
        }

    def list_document_artifacts(
        self, *, tenant_id: str, actor_id: str, document_id: DocumentId | str
    ) -> list[dict[str, Any]]:
        """List sanitized artifact descriptors for a document (ACL enforced)."""

        tenant = _clean(tenant_id, "tenant_id")
        actor = _clean(actor_id, "actor_id")
        doc_id = DocumentId(document_id)
        try:
            record = self.repository.get_document(
                tenant_id=tenant, document_id=doc_id, actor_id=actor
            )
        except DocumentAccessError as exc:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            ) from exc
        if record is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            )
        rows = self.repository.list_artifacts(
            tenant_id=tenant, document_id=doc_id
        )
        artifacts: list[dict[str, Any]] = []
        for row in rows:
            metadata = row.metadata if isinstance(row.metadata, dict) else {}
            output = metadata.get("output", {}) if isinstance(metadata, dict) else {}
            artifacts.append(
                {
                    "artifact_id": str(row.id),
                    "operation": row.artifact_type,
                    "created_at": row.created_at,
                    "output": {
                        "extension": output.get("extension"),
                        "mime_type": output.get("mime_type"),
                        "size": output.get("size"),
                    },
                    "warnings": metadata.get("warnings", [])
                    if isinstance(metadata, dict)
                    else [],
                }
            )
        return artifacts

    # ── Health ──────────────────────────────────────────────────────────

    @policy_operation
    def health(self) -> dict[str, Any]:
        data = self.service.health()
        data["policy"] = self._policy.status()
        data["rollout"] = get_document_rollout().to_dict()
        data["worker"] = {
            "running": self.worker_running,
            "concurrency": self.config.worker_concurrency,
        }
        data["storage_root"] = str(self.config.storage_root)
        return data

    # ── Phase 9 operations (capacity / metrics / audit / GC / readiness) ──

    @policy_operation
    def capacity_snapshot(self, *, tenant_id: str | None = None) -> dict[str, Any]:
        """Return the live capacity/backpressure snapshot and refresh gauges."""
        snap = self.capacity.snapshot(tenant_id=tenant_id)
        rollout = get_document_rollout()
        snap["rollout"] = rollout.to_dict()
        if not rollout.enabled:
            reasons = list(snap.get("degraded_reasons", []))
            if "durable_writes_disabled" not in reasons:
                reasons.append("durable_writes_disabled")
            snap["degraded_reasons"] = reasons
            snap["status"] = "disabled"
        try:
            queue = snap.get("queue", {})
            if "error" not in queue:
                telemetry.set_queue_gauges(
                    depth=queue.get("depth", 0),
                    oldest_age_seconds=queue.get("oldest_age_seconds", 0),
                    active_leases=queue.get("active_leases", 0),
                    retry_waiting=queue.get("retry_waiting", 0),
                    dead_letter=queue.get("dead_letter", 0),
                )
        except Exception:  # noqa: BLE001 - telemetry must not break the snapshot
            logger.debug("[documents.ingestion] queue gauge refresh failed", exc_info=True)
        return snap

    @policy_operation
    def metrics_snapshot(self, *, tenant_id: str | None = None) -> dict[str, Any]:
        """Refresh queue/storage gauges and return a document metrics view.

        Numeric-only, no content: queue health, storage bytes/dedup, and (when
        a tenant is given) that tenant's quota consumption via the query API.
        """
        cap = self.capacity_snapshot(tenant_id=tenant_id)
        logical, physical = self._storage_bytes()
        telemetry.set_storage_gauges(logical_bytes=logical, physical_bytes=physical)
        out: dict[str, Any] = {
            "queue": cap.get("queue", {}),
            "storage": {
                "logical_bytes": logical,
                "physical_bytes": physical,
                "dedup_ratio": round(logical / physical, 4) if physical > 0 else 1.0,
            },
            "status": cap.get("status"),
            "degraded_reasons": cap.get("degraded_reasons", []),
        }
        if tenant_id is not None:
            out["tenant_quota"] = telemetry.tenant_quota_snapshot(
                self.repository,
                tenant_id=tenant_id,
                quota_bytes=self.config.quota_tenant_bytes,
            )
        return out

    def audit_events(
        self,
        *,
        tenant_id: str,
        document_id: DocumentId | str | None = None,
        event_type: str | None = None,
        limit: int = 50,
        before_id: int | None = None,
    ) -> dict[str, Any]:
        """Return a tenant-scoped page of operational audit events."""
        return self.audit.list_events(
            tenant_id=_clean(tenant_id, "tenant_id"),
            document_id=str(document_id) if document_id is not None else None,
            event_type=event_type,
            limit=limit,
            before_id=before_id,
        )

    @policy_operation
    def run_maintenance(
        self, *, dry_run: bool = False, actor_id: str | None = None
    ) -> dict[str, Any]:
        """Run one garbage-collection pass (dry-run or real) and audit it."""
        if not dry_run:
            self._require_writes_enabled()
        report = self.gc.collect(dry_run=dry_run)
        data = report.to_dict()
        # Audit under a system tenant so operator GC actions are recorded.
        with install_statements("the garbage collection's audit row, of no space"):
            self.audit.record(
                tenant_id="system",
                event_type="gc",
                action="dry_run" if dry_run else "collect",
                outcome="failure" if report.errors else "success",
                actor_id=actor_id,
                detail={
                    "dry_run": dry_run,
                    "deleted_blobs": report.deleted_blobs,
                    "deleted_manifests": report.deleted_manifests,
                    "deleted_rows": report.deleted_blob_rows,
                    "reclaimed_bytes": report.reclaimed_bytes,
                    "batch": report.budget,
                },
            )
        return data

    @policy_operation
    def readiness(self) -> dict[str, Any]:
        """Report multi-replica readiness of document storage (truthful)."""
        data = document_storage_readiness(
            jobs_repo=self.jobs, metadata_repo=self.repository
        )
        data["policy"] = self._policy.status()
        try:
            from .malware import probe_malware_scanner

            data["malware"] = {
                **probe_malware_scanner(),
                "mode": self.config.security_malware_scan,
                "fail_closed": self.config.security_malware_fail_closed,
            }
        except Exception:  # noqa: BLE001
            data["malware"] = {"available": False, "mode": self.config.security_malware_scan}
        # Hostile-document execution profile: ``process`` is reported as
        # having no filesystem/network isolation; ``container`` is ready only
        # while the broker's attested policy holds.
        isolation = isolation_report()
        data["worker_isolation"] = isolation
        problems = []
        if not isolation.get("ready"):
            problems.append("document_worker_isolation_unavailable")
        try:
            from .malware import signature_problem

            # Signatures too old, or of no known age (FA-232): a scanner
            # that has quietly stopped learning is not a working control.
            signature = signature_problem(data["malware"])
        except (KeyError, TypeError, AttributeError):
            signature = None
        if signature:
            problems.append(signature)
        try:
            stranded = int(self.admissions.snapshot().get("stranded", 0))
        except store_errors():
            stranded = 0  # the admission store's own outage is reported elsewhere
        data["stranded_intake_reservations"] = stranded
        if stranded:
            # Held by an owner no process can prove dead (another host, a
            # legacy row): capacity only the operator can free.
            problems.append("document_intake_reservations_stranded")
        if (
            isolation.get("image_code_matches") is False
            or isolation.get("image_current") is False
            or isolation.get("image_fallback")
        ):
            # The worker image runs other document code than this Kazma, is
            # older than the tag this code builds, or is a fallback build
            # served while that tag is missing (AGENTS.md section 19 E1; only
            # the first was flagged until the Q04 defensive check, 2026-10-15).
            problems.append("document_worker_image_outdated")
        if problems:
            reasons = list(data.get("degraded_reasons") or [])
            reasons += [reason for reason in problems if reason not in reasons]
            data["degraded_reasons"] = reasons
            if data.get("status") in {"ok", "ready"}:
                data["status"] = "degraded"
        rollout = get_document_rollout()
        data["rollout"] = rollout.to_dict()
        data["accepting_durable_writes"] = rollout.enabled
        try:
            from .malware import malware_blocks_intake

            blocked = malware_blocks_intake(self.config, data.get("malware"))
        except Exception:  # noqa: BLE001
            blocked = None
        if blocked:
            data["accepting_durable_writes"] = False
            reasons = list(data.get("degraded_reasons") or [])
            if blocked not in reasons:
                reasons.append(blocked)
            data["degraded_reasons"] = reasons
            if data.get("status") in {"ok", "ready"}:
                data["status"] = "degraded"
        if not rollout.enabled:
            data["underlying_status"] = data["status"]
            data["status"] = "disabled"
            reasons = list(data.get("degraded_reasons", []))
            if "durable_writes_disabled" not in reasons:
                reasons.append("durable_writes_disabled")
            data["degraded_reasons"] = reasons
        return data

    @staticmethod
    def _require_writes_enabled() -> None:
        rollout = get_document_rollout()
        if not rollout.enabled:
            raise DocumentIngestionError(
                "document_platform_disabled",
                (
                    "Durable document writes are disabled. Existing documents, "
                    "jobs, and readiness data remain available."
                ),
            )

    @install_statements("the storage totals, of every space together")
    def _storage_bytes(self) -> tuple[int, int]:
        """Return (logical_referenced_bytes, physical_on_disk_bytes)."""
        logical = 0
        physical = 0
        _sql = """
            SELECT
              COALESCE(SUM(byte_size), 0) AS logical,
              COALESCE(SUM(CASE WHEN rn = 1 THEN byte_size ELSE 0 END), 0) AS physical
            FROM (
              SELECT byte_size,
                     -- one file per space and content (Spaces S1-12)
                     ROW_NUMBER() OVER (PARTITION BY tenant_id, sha256, storage_kind ORDER BY id) AS rn
              FROM document_blobs
            )
        """
        try:
            if getattr(self.repository, "_conn", None) is not None:
                with self.repository._lock:  # noqa: SLF001
                    row = self.repository._conn.execute(_sql).fetchone()  # noqa: SLF001
                logical = int(row["logical"])
                physical = int(row["physical"])
            else:
                # Postgres metadata backend: _conn is None (pool-based).
                # Previously the bare _conn.execute raised AttributeError,
                # swallowed at debug → storage gauges reported 0 forever in
                # the multi-replica deployment (audit finding).
                _pool = getattr(self.repository, "_pool", None)
                if _pool is None:
                    return 0, 0
                with _pool.connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(_sql)
                        row = cur.fetchone()
                    conn.commit()
                logical = int(row["logical"])
                physical = int(row["physical"])
        except Exception:  # noqa: BLE001
            # 0 here is "not known", and the gauges say it as a size.
            logger.warning("[documents.ingestion] storage byte accounting failed", exc_info=True)
        return logical, physical

    def _audited_artifact(
        self,
        result: Any,
        *,
        tenant: str,
        actor: str,
        doc_id: Any,
        event_type: str,
        action: str,
        detail: dict[str, Any] | None = None,
        failure_metric: str | None = None,
    ) -> dict[str, Any]:
        """Unwrap an artifact result, recording an audit event + failure metric."""
        try:
            payload = self._artifact_payload(result)
        except DocumentIngestionError as exc:
            if failure_metric == "generation":
                telemetry.record_generation_failure(action)
            elif failure_metric == "redaction":
                telemetry.record_redaction_failure()
            self.audit.record(
                tenant_id=tenant,
                event_type=event_type,
                action=action,
                outcome="failure",
                actor_id=actor,
                document_id=doc_id,
                detail={"code": exc.code},
            )
            raise
        self.audit.record(
            tenant_id=tenant,
            event_type=event_type,
            action=action,
            outcome="success",
            actor_id=actor,
            document_id=doc_id,
            detail=detail or {},
        )
        return payload

    @staticmethod
    def _result_payload(result: Any) -> dict[str, Any]:
        """Unwrap a typed service result without turning failures into success."""

        serialized = result.to_dict()
        if not result.ok:
            raise DocumentIngestionError(
                result.code or "document_operation_failed",
                result.message or "Document operation failed",
            )
        payload = serialized.get("data")
        if not isinstance(payload, dict):
            raise DocumentIngestionError(
                "document_service_contract_error",
                "Document service returned an invalid result",
            )
        return payload

    @staticmethod
    def _artifact_payload(result: Any) -> dict[str, Any]:
        """Sanitize an artifact-producing result (never expose server paths)."""

        serialized = result.to_dict()
        if not result.ok:
            raise DocumentIngestionError(
                result.code or "document_operation_failed",
                result.message or "Document operation failed",
            )
        data = serialized.get("data")
        manifest: dict[str, Any] = {}
        if isinstance(data, dict):
            manifest = {
                key: value
                for key, value in data.items()
                if key not in _ARTIFACT_PATH_KEYS
            }
        return {
            "artifact_id": serialized.get("artifact_id"),
            "document_id": serialized.get("document_id"),
            "version_id": serialized.get("version_id"),
            "job_id": serialized.get("job_id"),
            "warnings": serialized.get("warnings", []),
            "manifest": manifest,
        }

    @staticmethod
    def _report_payload(result: Any) -> dict[str, Any]:
        """Sanitize a report-producing result (e.g. pdf-info)."""

        serialized = result.to_dict()
        if not result.ok:
            raise DocumentIngestionError(
                result.code or "document_operation_failed",
                result.message or "Document operation failed",
            )
        report = serialized.get("data")
        if not isinstance(report, dict):
            raise DocumentIngestionError(
                "document_service_contract_error",
                "Document service returned an invalid report",
            )
        return {
            "document_id": serialized.get("document_id"),
            "version_id": serialized.get("version_id"),
            "report": report,
        }

    def _resolve_current_version(
        self, *, tenant: str, actor: str, doc_id: DocumentId
    ) -> tuple[Any, Any]:
        """Return (document record, current version) with tenant+actor ACL."""

        try:
            record = self.repository.get_document(
                tenant_id=tenant, document_id=doc_id, actor_id=actor
            )
        except DocumentAccessError as exc:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            ) from exc
        if record is None or record.current_version_id is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document is unavailable"
            )
        try:
            version = self.repository.get_version(
                tenant_id=tenant, version_id=record.current_version_id, actor_id=actor
            )
        except DocumentAccessError as exc:
            raise DocumentIngestionError(
                "document_access_denied", "Document version is unavailable"
            ) from exc
        if version is None:
            raise DocumentIngestionError(
                "document_access_denied", "Document version is unavailable"
            )
        return record, version

    def _materialize_original(
        self, version: Any
    ) -> "DocumentIngestionService._Materialized":
        """Materialize only the immutable ``originals`` blob for a version."""

        blob_path = self.storage.for_space(version.tenant_id).locate_blob(
            kind="originals", sha256=version.source_sha256
        )
        if not blob_path.is_file():
            raise DocumentIngestionError(
                "not_ready", "Document original bytes are unavailable"
            )
        return self._materialize(blob_path, version.original_filename)

    @staticmethod
    def _require_page(value: Any, name: str, *, allow_zero: bool = False) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise DocumentIngestionError("invalid_request", f"{name} must be an integer")
        if value < 0 or (value == 0 and not allow_zero) or (value < 1 and not allow_zero):
            raise DocumentIngestionError("invalid_request", f"{name} is out of range")
        return int(value)

    @staticmethod
    def _require_terms(terms: Any) -> list[str]:
        if not isinstance(terms, (list, tuple)) or not terms:
            raise DocumentIngestionError(
                "invalid_request", "At least one redaction term is required"
            )
        if len(terms) > 100:
            raise DocumentIngestionError("invalid_request", "Too many redaction terms")
        cleaned: list[str] = []
        for term in terms:
            if not isinstance(term, str):
                raise DocumentIngestionError(
                    "invalid_request", "Redaction terms must be strings"
                )
            text = term.strip()
            if not text:
                raise DocumentIngestionError(
                    "invalid_request", "Redaction terms must not be empty"
                )
            if len(text) > 256:
                raise DocumentIngestionError(
                    "invalid_request", "A redaction term is too long"
                )
            cleaned.append(text)
        return cleaned

    @staticmethod
    def _require_form_fields(fields: Any) -> dict[str, str]:
        if not isinstance(fields, dict) or not fields:
            raise DocumentIngestionError(
                "invalid_request", "At least one form field is required"
            )
        if len(fields) > 500:
            raise DocumentIngestionError("invalid_request", "Too many form fields")
        cleaned: dict[str, str] = {}
        for key, value in fields.items():
            if not isinstance(key, str) or not key.strip():
                raise DocumentIngestionError(
                    "invalid_request", "Form field names must be non-empty strings"
                )
            if not isinstance(value, str):
                raise DocumentIngestionError(
                    "invalid_request", "Form field values must be strings"
                )
            if len(key) > 256 or len(value) > 4096:
                raise DocumentIngestionError(
                    "invalid_request", "A form field name/value is too long"
                )
            cleaned[key] = value
        return cleaned

    def _bounded_payload(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise DocumentIngestionError(
                "invalid_request", "Generation payload must be an object"
            )
        try:
            serialized = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise DocumentIngestionError(
                "invalid_request", "Generation payload is not JSON-serializable"
            ) from exc
        if len(serialized.encode("utf-8")) > _GENERATE_MAX_PAYLOAD_BYTES:
            raise DocumentIngestionError(
                "intake_too_large", "Generation payload exceeds the size limit"
            )
        if self._payload_depth(payload) > _GENERATE_MAX_PAYLOAD_DEPTH:
            raise DocumentIngestionError(
                "invalid_request", "Generation payload is too deeply nested"
            )
        return payload

    @staticmethod
    def _payload_depth(value: Any, _depth: int = 0) -> int:
        if _depth > _GENERATE_MAX_PAYLOAD_DEPTH:
            return _depth
        if isinstance(value, dict):
            return max(
                (
                    DocumentIngestionService._payload_depth(item, _depth + 1)
                    for item in value.values()
                ),
                default=_depth,
            )
        if isinstance(value, (list, tuple)):
            return max(
                (
                    DocumentIngestionService._payload_depth(item, _depth + 1)
                    for item in value
                ),
                default=_depth,
            )
        return _depth

    # ── Internal helpers ────────────────────────────────────────────────

    def _probe(self, stored: Any, filename: str) -> _IntakeSniff | None:
        """Inspect the quarantined bytes once for the intake (type + validation).

        None when the inspection refused them: the real rejection is left to
        the VALIDATING stage, which inspects again and records it, and the
        version is stored with a generic type meanwhile.
        """
        try:
            with self._materialize(stored.path, filename) as staged:
                result = self.service.inspect_path(staged)
        except DocumentParseError:
            return None
        return _IntakeSniff(
            sha256=stored.sha256, filename=filename,
            policy_revision=self._policy.revision, result=result,
        )

    class _Materialized:
        __slots__ = ("_dir", "path")

        def __init__(self, blob_path: Path, filename: str, scratch: Path | None = None) -> None:
            suffix = Path(filename).suffix or ""
            if scratch is not None:
                scratch.mkdir(parents=True, exist_ok=True)
            self._dir = Path(tempfile.mkdtemp(prefix="doc-stage-", dir=scratch))
            self.path = self._dir / f"source{suffix}"
            shutil.copyfile(blob_path, self.path)

        def __enter__(self) -> Path:
            # Held while in use, so garbage collection never takes a stage
            # a long OCR run is still reading (audit 2026-10-26 AUD-023).
            live_scratch.hold(self._dir)
            return self.path

        def __exit__(self, *exc: object) -> None:
            live_scratch.release(self._dir)
            shutil.rmtree(self._dir, ignore_errors=True)

    def _materialize(self, blob_path: Path, filename: str) -> "DocumentIngestionService._Materialized":
        # Under the storage root: measured by the free-space floor and swept
        # by garbage collection if a crash leaves it behind.
        return self._Materialized(blob_path, filename, self.config.storage_root / ".stage")

    @staticmethod
    def _progressed(job: DocumentJobRecord, context: StageContext | None, done: int, total: int) -> None:
        """A run of a long OCR moved on: its status says so, and so does its
        stage (the worker renews the lease while a stage makes progress)."""
        ocr_progress.record(str(job.id), done, total)
        if context is not None and hasattr(context, "note_progress"):
            context.note_progress()

    def _write_manifest(self, job: DocumentJobRecord, ir: DocumentIR) -> None:
        """The parse's manifest, staged for this attempt of this job: no
        reader of the document sees it until the job is ready
        (:meth:`_publish_manifest`), and a writer that lost its lease never
        overwrites a later attempt's."""
        payload = {
            "policy_revision": self._policy.revision,
            "ir": ir.to_dict(),
            "ir_sha256": ir_digest(ir),
        }
        self.storage.for_space(job.tenant_id).write_manifest(
            document_id=job.document_id,
            version_id=job.version_id,
            manifest=payload,
            attempt=(str(job.id), int(job.attempt)),
        )

    def _read_manifest(self, job: DocumentJobRecord) -> tuple[bool, dict[str, Any] | None]:
        """``(staged, manifest)`` a stage of *job* works on: the one its
        attempt staged (or an earlier attempt's, when a later stage is
        retried), else the version's own (a parse an earlier build wrote in
        place)."""
        space = self.storage.for_space(job.tenant_id)
        staged = space.read_staged_manifest(document_id=job.document_id, version_id=job.version_id,
                                            job_id=str(job.id), attempt=int(job.attempt))
        if staged is not None:
            return True, staged
        return False, space.read_manifest(document_id=job.document_id, version_id=job.version_id)

    def _publish_manifest(self, job: DocumentJobRecord, publication: PublishedParse) -> bool:
        """The worker's publication of *job*'s recorded parse once it is ready
        (``StageResult.after_commit``), by the one serialized rule
        (:meth:`_settle_publication`): only while *job* is still the
        version's authoritative job with that record. Blocking."""
        return self._settle_publication(job.tenant_id, job.document_id, job.version_id,
                                        job_id=job.id, publication=publication) is not None

    @staticmethod
    def _publication_lock(tenant: str, document_id: Any) -> Any:
        """The one lock every publication of a document holds
        (``DocumentKnowledgeAdapter.publication_lock``): the worker's, a first
        read's and the upgrade's publication of a version's parse are
        serialized under it (recheck 5, A3), as the Knowledge index's are."""
        return DocumentKnowledgeAdapter.publication_lock(tenant, document_id)

    @contextmanager
    def _publication_guard(self, tenant: str, document_id: Any) -> Iterator[None]:
        """The document's publication lock in this process
        (:meth:`_publication_lock`), then the queue's across processes
        (``jobs.publication_guard``: a lock in the Postgres database, recheck
        6 A3), always in that order. Everything that re-reads a version's
        record and moves its manifest holds both."""
        guard = getattr(self.jobs, "publication_guard", None)
        with self._publication_lock(tenant, document_id), (
                guard(tenant_id=tenant, document_id=document_id) if guard is not None else nullcontext()):
            yield

    def _published_manifest(
        self, tenant: str, document_id: DocumentId, version_id: VersionId,
    ) -> dict[str, Any] | None:
        """The manifest every reader of a document reads (content, index,
        conversion, the index's repair): the version's published one, by the
        record of its ONE authoritative job -- its newest ready job
        (``jobs.ready_parse``; recheck 3 and 5).

        * A manifest is the version's only when its bytes hash to that job's
          recorded digest; read with no lock when it is in place.
        * Otherwise -- a publication a crash cut short, or a job an older
          build made ready with no record -- it is settled under the
          publication lock (:meth:`_settle_publication`): published from
          exactly the recorded attempt, or recorded only with positive
          evidence (:meth:`_legacy_evidence`). Anything else is never
          published: the version reads as not ready and needs reprocessing.
        * A queue that cannot be read is said as ``repository_unavailable``,
          never answered as "not ready" or from the disk alone.
        """
        space = self.storage.for_space(tenant)
        try:
            ready = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
            if ready is None:
                return None
            found = (space.recorded_manifest(document_id=document_id, version_id=version_id,
                                             publication=ready.publication)
                     if ready.publication is not None else None)
            if found is None:
                settled = self._settle_publication(tenant, document_id, version_id)
                found = (space.recorded_manifest(document_id=document_id, version_id=version_id,
                                                 publication=settled)
                         if settled is not None else None)
        except store_errors() as exc:
            logger.warning("[documents.ingestion] which parse is published could not be read (%s)",
                           type(exc).__name__)
            raise DocumentIngestionError(
                "repository_unavailable", "The document store could not be read; retry shortly."
            ) from exc
        if found is None:
            return None
        value = json.loads(found[1].decode("utf-8"))
        return value if isinstance(value, dict) else None

    def _settle_publication(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, *,
        job_id: JobId | None = None, publication: PublishedParse | None = None,
    ) -> PublishedParse | None:
        """Make the version's published parse what its authoritative job's
        record says, under the publication lock: the one place a version's
        manifest is ever moved (recheck 5, A3). Returns the record the
        version now holds, or None when it holds none.

        The record is read again under the lock right before any move, so
        a move is only ever of the authoritative job's recorded attempt: an
        older job's parse never replaces a newer one's, and a recorded
        manifest is never overwritten by anything else. *job_id* and
        *publication* (the worker's): publish only while that job is still
        the authoritative one with that record. A job an older build made
        ready is recorded here only with positive evidence
        (:meth:`_record_legacy`); a partial or malformed record, or a reason
        stored instead, is never published (the version needs
        reprocessing). The re-read and the move hold the document's lock in
        this process AND the queue's across processes
        (:meth:`_publication_guard`; recheck 6, A3).

        Nothing inside the guard asks another store (recheck 7, R7-1): the
        queue's statements run on the guard's own connection, and what is
        said of a version that needs reprocessing -- which looks its source
        up in the catalog -- is said once the guard is let go, and only when
        what it settled was kept.

        The staged parse a publication moved is the evidence of its record
        until that record is committed (recheck 8, R8-3): a record the guard
        wrote rolls back with it, and the next read must find the stage
        again, never only what stands in place. The stage is retired once
        the guard has committed (``storage.retire_published_stages``) --
        never when the guard raised, nor inside a guard still open."""
        said: list[tuple[ReadyParse, str]] = []
        published: list[str] = []
        with self._publication_guard(tenant, document_id):
            record = self._settle_guarded(tenant, document_id, version_id, job_id=job_id,
                                          publication=publication, said=said, published=published)
        if record is not None and published and not self._guard_open():
            self._retire_stages(tenant, document_id, version_id, published[0], record)
        for ready, reason in said:
            self._say_needs_reprocessing(tenant, document_id, version_id, ready, reason)
        return record

    def _guard_open(self) -> bool:
        """Whether this thread is still inside a publication transaction of
        the queue (``jobs.publication_guard_open``): what it wrote is not
        committed yet."""
        is_open = getattr(self.jobs, "publication_guard_open", None)
        return bool(is_open()) if is_open is not None else False

    def _retire_stages(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, job_id: str, record: PublishedParse,
    ) -> None:
        """The staged parses of *job_id* a committed *record* no longer needs
        as evidence (``storage.retire_published_stages``); one that cannot be
        removed now is garbage collection's, by the same rule."""
        try:
            self.storage.for_space(tenant).retire_published_stages(
                document_id=document_id, version_id=version_id, job_id=job_id, publication=record)
        except OSError as exc:
            logger.info("[documents.ingestion] a published version's staged parse was left for garbage "
                        "collection (%s) job=%s", type(exc).__name__, job_id)

    def _settle_guarded(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, *,
        job_id: JobId | None, publication: PublishedParse | None, said: list[tuple[ReadyParse, str]],
        published: list[str],
    ) -> PublishedParse | None:
        """:meth:`_settle_publication`'s work under the guard; what is to be
        said of a version that needs reprocessing goes in *said*, and the job
        whose record the version holds in *published*."""
        ready = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
        if ready is None:
            return None
        if job_id is not None and (str(ready.job_id) != str(job_id) or ready.publication != publication):
            logger.info("[documents.ingestion] a ready job's parse was not published: a newer job of the "
                        "version is the one published job=%s", job_id)
            return None
        if ready.state == UNRECORDED:
            record = self._record_legacy(tenant, document_id, version_id, ready, said)
        elif ready.state == RECORDED:
            record = ready.publication
        else:
            said.append((ready, ready.reason if ready.state == UNRESOLVED else f"{ready.state}_record"))
            record = None
        if record is None:
            return None
        published.append(str(ready.job_id))
        space = self.storage.for_space(tenant)
        if record.attempt is None or space.recorded_manifest(
                document_id=document_id, version_id=version_id, publication=record) is not None:
            return record  # in place already: nothing to move
        try:
            moved = space.publish_staged_manifest(document_id=document_id, version_id=version_id,
                                                  job_id=str(ready.job_id), publication=record)
        except ManifestDamaged as exc:
            logger.error("[documents.ingestion] a ready version's recorded parse failed its check when it "
                         "was published (%s) and was set aside; the document reads as not ready until it is "
                         "processed again job=%s", exc.code, ready.job_id)
            return None
        return record if moved else None

    def _legacy_evidence(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, ready: ReadyParse,
    ) -> tuple[PublishedParse, bytes] | str:
        """``(record, bytes)`` of the parse that made an older build's ready
        job ready, when there is POSITIVE evidence of it, else why not
        (recheck 5, A3 and A4). Evidence is exactly one of:

        * the old layout's parse in place -- the version's own manifest --
          with no staged parse of the job beside it (attempt None); or
        * exactly one parse staged by the job at the attempt its row holds
          (the attempt its verification ran in), with nothing different in
          place.

        Both must be whole and the version's own (``models.checked_manifest``).
        Nothing is inferred from what survives: several ready jobs, a staged
        attempt missing or not the job's, two places or both kinds
        disagreeing, or no parse at all is ambiguous.

        Every lookup is complete or it is no evidence at all (recheck 6, B3):
        each place the parse can be is listed and read completely
        (``storage.in_place_manifests``, ``staged_manifests(strict=True)``);
        one that could not be -- refused, failing part way, a file gone
        between its listing and its read -- answers
        :data:`_STORAGE_UNCERTAIN`, never "nothing there"."""
        if ready.ready_jobs != 1:
            return "several_ready_jobs"
        space = self.storage.for_space(tenant)
        try:
            places = space.in_place_manifests(document_id=document_id, version_id=version_id)
            own = [(n, path) for job, n, path in space.staged_manifests(
                document_id=document_id, version_id=version_id, strict=True) if job == str(ready.job_id)]
            at_attempt = {_read_listed(path) for n, path in own if ready.attempt is not None and n == ready.attempt}
        except StorageUncertain:
            return _STORAGE_UNCERTAIN
        if len({data for _path, data in places}) > 1:
            return "in_place_differs"
        in_place: bytes | None = places[0][1] if places else None
        if len(at_attempt) > 1:
            return "staged_attempt_differs"
        if at_attempt:
            data = at_attempt.pop()
            if in_place is not None and in_place != data:
                return "in_place_differs"
            attempt: int | None = ready.attempt
        elif own:
            return "staged_attempt_missing"
        elif in_place is not None:
            data, attempt = in_place, None
        else:
            return "no_parse"
        try:
            checked_manifest(data, document_id=document_id, version_id=version_id)
        except ManifestDamaged as exc:
            return f"damaged_{exc.code}"
        return PublishedParse(attempt, hashlib.sha256(data).hexdigest()), data

    def _record_legacy(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, ready: ReadyParse,
        said: list[tuple[ReadyParse, str]],
    ) -> PublishedParse | None:
        """The upgrade of one version an older build made ready (its
        authoritative job ready, no record), under the publication lock
        (:meth:`_settle_publication` holds it): recorded once, only with
        positive evidence (:meth:`_legacy_evidence`); the move is the
        caller's, after it reads the record again. None when there is no
        such evidence: nothing is published, every file is kept, and the
        version needs reprocessing (:meth:`reprocessing_needed`) -- settled
        so, with why, in its job's row (:meth:`_settle_unresolved`). None
        too when the evidence could not be read completely: then nothing is
        decided or stored, and it is tried again (recheck 6, B3). What is to
        be said once the guard is let go goes in *said*."""
        evidence = self._legacy_evidence(tenant, document_id, version_id, ready)
        if evidence == _STORAGE_UNCERTAIN:
            self._say_unsettled_now(tenant, document_id, version_id, ready)
            return None
        if isinstance(evidence, str):
            return self._settle_unresolved(tenant, document_id, version_id, ready, evidence, said)
        record, _data = evidence
        if not self.jobs.record_publication(tenant_id=tenant, job_id=ready.job_id, publication=record):
            # Recorded meanwhile (another process): its record, when it is still the authoritative one.
            again = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
            return again.publication if again is not None and str(again.job_id) == str(ready.job_id) else None
        again = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
        if again is None or str(again.job_id) != str(ready.job_id) or again.publication != record:
            return None  # a newer job of the version became ready meanwhile: it is the one published
        logger.info("[documents.ingestion] recorded the published parse of a version an older build "
                    "made ready job=%s", ready.job_id)
        return record

    def _settle_unresolved(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, ready: ReadyParse, reason: str,
        said: list[tuple[ReadyParse, str]],
    ) -> PublishedParse | None:
        """Store in the job's row, once, that the version can never be
        published and why (``jobs.mark_unresolved``; recheck 6, B2): every
        backup carries the row, so a restored store keeps the version
        unresolved -- the staged parses that made it ambiguous are not in a
        backup -- until it is processed again. What to say goes in *said*.
        None, unless another process recorded the job meanwhile (its
        record, then)."""
        mark = getattr(self.jobs, "mark_unresolved", None)
        if mark is not None and not mark(tenant_id=tenant, job_id=ready.job_id, reason=reason):
            again = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
            if again is not None and str(again.job_id) == str(ready.job_id) and again.state == RECORDED:
                return again.publication
        said.append((ready, reason))
        return None

    def _say_unsettled_now(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, ready: ReadyParse,
    ) -> None:
        """Say once per process that a version an older build made ready
        could not be settled now: a place its parse can be could not be
        listed or read completely (recheck 6, B3)."""
        key = (tenant, str(version_id), _STORAGE_UNCERTAIN)
        if key in self._said_reprocessing:
            return
        if len(self._said_reprocessing) >= 10_000:
            self._said_reprocessing.clear()
        self._said_reprocessing.add(key)
        logger.warning(
            "[documents.ingestion] a place where a ready version's parse can be could not be listed or read "
            "completely; nothing is decided from it: the version is not published, all its files are kept, and "
            "it is tried again at the next read and the next start document=%s version=%s job=%s",
            document_id, version_id, ready.job_id)

    def _say_needs_reprocessing(
        self, tenant: str, document_id: DocumentId, version_id: VersionId, ready: ReadyParse, reason: str,
    ) -> None:
        """Say once per process that a version is never published and needs
        reprocessing, why, and whether its source is stored."""
        key = (tenant, str(version_id), reason)
        if key in self._said_reprocessing:
            return
        if len(self._said_reprocessing) >= 10_000:
            self._said_reprocessing.clear()
        self._said_reprocessing.add(key)
        stored = self._source_stored(tenant, version_id)
        logger.warning(
            "[documents.ingestion] a ready version cannot be proven to hold the parse that made it ready "
            "(%s); it is not published, all its files are kept, and it needs reprocessing (%s) "
            "document=%s version=%s job=%s", reason,
            "Retry on the Documents page rebuilds it from the stored original" if stored
            else "its original file is not stored: upload it again", document_id, version_id, ready.job_id)

    def _source_stored(self, tenant: str, version_id: VersionId) -> bool:
        """Whether the version's source is stored (quarantined or promoted),
        so reprocessing can rebuild it; False when it cannot be found."""
        try:
            version = self.repository.get_version(tenant_id=tenant, version_id=version_id)
        except (*store_errors(), DocumentAccessError):
            return False
        if version is None:
            return False
        space = self.storage.for_space(tenant)
        return any(space.locate_blob(kind=kind, sha256=version.source_sha256).is_file()
                   for kind in ("originals", "quarantine"))

    def reprocessing_needed(
        self, tenant: str, document_id: DocumentId, version_id: VersionId,
    ) -> dict[str, Any] | None:
        """``{"job_id", "reason", "source_stored"}`` when the version's
        authoritative ready job has no whole record and none can be made
        (:meth:`_settle_publication` is asked, so one with positive evidence
        is recorded now): the version is never published until it is
        processed again. None when it is published, or not ready at all."""
        ready = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
        if ready is None or ready.state == RECORDED:
            return None
        if ready.state == UNRECORDED and self._settle_publication(tenant, document_id, version_id) is not None:
            return None
        again = self.jobs.ready_parse(tenant_id=tenant, document_id=document_id, version_id=version_id)
        if again is None or again.state == RECORDED:
            return None
        if again.state == UNRESOLVED:
            reason = again.reason  # stored, as the row says it (recheck 6, B2)
        elif again.state != UNRECORDED:
            reason = f"{again.state}_record"
        else:
            evidence = self._legacy_evidence(tenant, document_id, version_id, again)
            reason = evidence if isinstance(evidence, str) else "unrecorded"
        return {"job_id": str(again.job_id), "reason": reason,
                "source_stored": self._source_stored(tenant, version_id)}

    def record_legacy_publications(self) -> int:
        """The upgrade: settle every version whose authoritative job an older
        build made ready (:meth:`_settle_publication`), so backups and
        garbage collection hold it to its record from the first start. Each
        in its own space, a page at a time by the rows' raw keys
        (``jobs.unsettled_ready_jobs``): a row that cannot be read or settled
        is counted, said and passed over -- never holding back the ones
        after it (recheck 4 and 5, Z5). One with positive evidence is
        recorded (and published); one without is settled as needing
        reprocessing, why stored in its row, with all its files kept, and is
        said; one whose files could not be read completely is left as it was
        and tried again at the next start (recheck 6, B2 and B3).

        Every page must start after the one before: a page whose last key
        came back already ends the pass with a logged diagnostic (recheck 6,
        B4) -- the start never waits on a pass that does not advance.
        Blocking; returns how many were recorded."""
        recorded = left = unresolved = 0
        after: tuple[Any, Any] | None = None
        seen: set[tuple[Any, Any]] = set()
        while True:
            page = self.jobs.unsettled_ready_jobs(limit=_LEGACY_RECORD_BATCH, after=after)
            left += page.undecodable
            for job in page.jobs:
                state = job.publication_state
                try:
                    with statements_of(job.tenant_id):
                        done = (state == UNRECORDED and self._settle_publication(
                            job.tenant_id, job.document_id, job.version_id) is not None)
                        if state != UNRECORDED:
                            reason = str(job.unresolved_reason) if state == UNRESOLVED else f"{state}_record"
                            self._say_needs_reprocessing(
                                job.tenant_id, job.document_id, job.version_id,
                                ReadyParse(job_id=job.id, publication=None, state=state, reason=reason), reason)
                except _row_errors() as exc:
                    done = False
                    logger.warning("[documents.ingestion] the published parse of a ready version was not "
                                   "settled (%s) job=%s", type(exc).__name__, job.id)
                recorded += 1 if done else 0
                unresolved += 1 if not done and state == UNRESOLVED else 0
                left += 1 if not done and state != UNRESOLVED else 0
            if not page.full or page.last is None:
                break
            if page.last == after or page.last in seen:
                logger.error("[documents.ingestion] the upgrade's pass over ready jobs did not advance: a page "
                             "ended at a key it had read already (%d page(s) read); the pass ends here, and the "
                             "jobs after it are tried again at the next start", len(seen) + 1)
                left += 1
                break
            seen.add(page.last)
            after = page.last
        if unresolved:
            logger.warning("[documents.ingestion] %d version(s) an older build made ready are settled as needing "
                           "reprocessing (why is stored in each job); none is published and all their files are "
                           "kept until Retry on the Documents page processes it again", unresolved)
        if left:
            logger.warning("[documents.ingestion] %d version(s) an older build made ready could not be recorded; "
                           "none is published, all their files are kept, and each needs reprocessing (Retry on "
                           "the Documents page), or is tried again at the next start when its files could not be "
                           "read", left)
        return recorded

    def _transition(
        self,
        job: DocumentJobRecord,
        new_state: DocumentJobState,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
        event_type: str = "transitioned",
    ) -> DocumentJobRecord:
        return self.jobs.transition(
            tenant_id=job.tenant_id,
            job_id=job.id,
            expected_state=job.state,
            expected_version=job.version,
            new_state=new_state,
            stage=new_state.value,
            error_code=error_code,
            error_message=error_message,
            event_type=event_type,
        )

    @staticmethod
    def _job_dict(job: DocumentJobRecord) -> dict[str, Any]:
        return {
            "job_id": str(job.id),
            "document_id": str(job.document_id),
            "version_id": str(job.version_id),
            "workspace_id": job.workspace_id,
            "state": job.state.value,
            "stage": job.stage,
            "attempt": job.attempt,
            "max_attempts": job.max_attempts,
            "cancel_requested": job.cancel_requested,
            "error_code": job.error_code,
            "error_message": job.error_message,
            "created_at": job.created_at,
            "updated_at": job.updated_at,
        }


def create_default_ingestion_service(
    config: DocumentConfig | None = None,
) -> DocumentIngestionService:
    """Build a fully-wired coordinator, including the knowledge adapter.

    Best-effort: if the Knowledge stack is unavailable, ingestion still works
    (index/search operations then report the adapter is missing).
    """

    service = DocumentIngestionService(config=config)
    cfg = service._policy.initial
    try:
        from kazma_core.stores.knowledge import get_knowledge_store
        from kazma_core.stores.knowledge_index import knowledge_index_for

        store = get_knowledge_store()
        adapter = DocumentKnowledgeAdapter(
            repository=service.repository,
            knowledge_store=store,
            # The store's one index, shared with the Knowledge Library: a
            # second instance kept dead collection handles (KB-E12).
            knowledge_index=knowledge_index_for(store),
            config=cfg,
            policy=service._policy,
        )
        service.knowledge_adapter = adapter
        service.service.knowledge_adapter = adapter
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[documents.ingestion] knowledge adapter unavailable: %s", type(exc).__name__
        )
    return service


# ── Process-wide singleton (shared by tools / gateway / TUI) ────────────

_singleton: DocumentIngestionService | None = None


def set_ingestion_service(service: DocumentIngestionService | None) -> None:
    """Install the process-wide ingestion coordinator (called by app startup)."""
    global _singleton
    _singleton = service


def peek_ingestion_service() -> DocumentIngestionService | None:
    """Return the installed coordinator without creating stores or workers."""
    return _singleton


def get_ingestion_service() -> DocumentIngestionService:
    """Return the shared coordinator, lazily creating one if unset.

    In the Web UI process the app installs the coordinator with a running
    worker pool via :func:`set_ingestion_service`. In headless/CLI/gateway
    processes a lazy default is created; callers that need processing must
    ensure workers are started (``await service.start_workers()``).
    """
    global _singleton
    if _singleton is None:
        _singleton = create_default_ingestion_service()
    return _singleton


class _IntakeLease:
    """Renews one intake's reservation while it runs (``admission``).

    A daemon thread renews every quarter of the lease. When a renewal finds
    the reservation no longer this process's, the intake has been taken over:
    ``check`` raises before the next write and the job's own fence refuses
    publication whatever this thread saw. A renewal that fails on a store
    error is retried at the next tick; a lease that lapses because the store
    stayed unreachable ends in the same fence.
    """

    def __init__(self, admissions: IntakeAdmissionStore, token: str, lease_seconds: float) -> None:
        self._admissions = admissions
        self._token = token
        self._interval = max(0.5, lease_seconds / 4.0)
        self._stop = threading.Event()
        self.fenced = False
        self._thread = threading.Thread(target=self._run, name="documents-intake-lease", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                if not self._admissions.heartbeat(self._token):
                    self.fenced = True
                    return
            except store_errors() as exc:
                logger.debug("[documents.ingestion] intake lease renewal failed (%s)", type(exc).__name__)

    def check(self) -> None:
        if self.fenced:
            raise IntakeFencedError("the intake's reservation was taken over")

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10.0)


def _row_errors() -> tuple[type[BaseException], ...]:
    """What one row's work can fail with: a store's error, or a row that is
    not as this code reads it."""
    return (*store_errors(), LookupError, AttributeError)


#: How many rows in a row may fail the way a whole store fails.
_SAME_IN_A_ROW = 3


def _same_chunks(key: tuple[str, str, str, str], recorded: Mapping[tuple[str, str, str, str], frozenset[str]],
                 held: Mapping[tuple[str, str, str, str], frozenset[str]]) -> bool:
    """Whether the library holds the version under exactly the chunks the
    store records for it (in the library's ids); an entry either side does
    not list has nothing to compare."""
    if key not in recorded or key not in held:
        return True
    return {knowledge_chunk_id(key[1], chunk) for chunk in recorded[key]} == held[key]


def _same_publications(key: tuple[str, str, str, str], recorded: Mapping[tuple[str, str, str, str], frozenset[str]],
                       held: Mapping[tuple[str, str, str, str], frozenset[str]]) -> bool:
    """Whether the library holds the version under the publication the
    store's record names (the ninth re-check: the same chunk ids under
    another publication read as agreement); an entry either side does not
    list has nothing to compare."""
    if key not in recorded or key not in held:
        return True
    return recorded[key] == held[key]


def _named(rows: Iterable[Any]) -> str:
    """The publication a record's rows name: one, or none known ('')."""
    named = {str(getattr(row, "publication", "") or "") for row in rows}
    return named.pop() if len(named) == 1 else ""


def _ordered(rows: Iterable[Any]) -> int:
    """The place in the document's order a record's rows hold: one, or none known (0)."""
    order = {int(getattr(row, "index_sequence", 0) or 0) for row in rows}
    return order.pop() if len(order) == 1 else 0


def _index_repair(library: str, recorded: Iterable[Any], held: DocumentHeld) -> str:
    """What the index reconcile does for a document the Documents store
    records as searchable in *library* (*recorded*: its active rows), by
    what the library holds for it (*held*,
    ``KnowledgeStore.document_state``) -- both read inside the document's
    hold, so the answer is about what holds now:

    - ``"agree"``: the library holds the recorded chunks searchable under
      the publication the record names. Nothing to do.
    - ``"republish"``: the record's version is published again. Either both
      stores say it is searchable (the library under other chunks, another
      publication or another version -- the publication then records what
      the library holds), or the library holds nothing searchable and the
      record came after the library's latest unindex of the document (an
      older library restored; tombstones from before there was an order;
      an undone publication, which is no unindex).
    - ``"finish_unindex"``: the library holds nothing searchable and its
      latest unindex came after the record's publication -- a mark that
      failed, or an older Documents store restored (the ninth re-check: a
      newer successful removal came back). The removal stands.
    - ``"conflict"``: nothing searchable, and which came last cannot be told
      (a record and tombstones from before there was an order, the
      tombstones not of the record's publication; or the same order on
      both). Never published again: the record is kept, its text withheld,
      and said.
    """
    rows = list(recorded)
    ids = frozenset(knowledge_chunk_id(library, str(row.id)) for row in rows)
    named = _named(rows)
    order = _ordered(rows)
    if held.searchable:
        if held.searchable == ids and held.publications == {named}:
            return "agree"
        return "republish"
    if held.withdrawn and order:
        if held.withdrawn > order:
            return "finish_unindex"
        return "republish" if held.withdrawn < order else "conflict"
    if order:
        # No unindex since there has been an order, which this record has:
        # every tombstone the library holds is older than it, or an undo's.
        return "republish"
    if held.withdrawn:
        # A record from before there was an order; the unindex, after.
        return "finish_unindex"
    if not held.tombstones:
        return "republish"  # never held: an older library restored, or a delete that stopped part way
    if named and any(publication == named for _version, publication in held.tombstones):
        return "finish_unindex"  # tombstones of the very publication the record names
    return "conflict"


def _withdrawn_later(withdrawn: int, held: DocumentHeld) -> bool:
    """Whether the Documents store's latest unindex of a document from a
    library (*withdrawn*) came after every publication the library holds
    searchable for it (*held*): an older library restored brought back
    text this store had taken out, which goes again."""
    return withdrawn > 0 and withdrawn > max(held.sequences, default=0)


class _Pass:
    """A pass over rows of several spaces: one row's failure is said, and the
    pass goes on with the rest."""

    def __init__(self, said: set[tuple[str, str]], name: str) -> None:
        self._said = said
        self._name = name
        self._kind: type | None = None
        self._in_a_row = 0

    def went_on(self) -> None:
        self._kind, self._in_a_row = None, 0

    def failed(self, exc: BaseException, what: str) -> bool:
        """Say one row's failure, once as a WARNING; True when the pass is
        over, because the last rows failed as a whole store does. Raised again
        when it is not the row's alone: an outage -- and any failure while
        Spaces is off, as before."""
        if not spaces_enforced() or availability.is_outage(exc):
            raise exc
        key = (what, type(exc).__name__)
        level = logging.DEBUG if key in self._said else logging.WARNING
        if len(self._said) >= 1000:
            self._said.clear()
        self._said.add(key)
        logger.log(level, "[documents.ingestion] %s (%s); tried again at the next pass or start", what,
                   type(exc).__name__, exc_info=None if isinstance(exc, IdentityUnavailable) else exc)
        kind = type(exc) if _fails_every_row(exc) else None
        self._in_a_row = self._in_a_row + 1 if kind is not None and kind is self._kind else int(kind is not None)
        self._kind = kind
        if self._in_a_row < _SAME_IN_A_ROW:
            return False
        logger.warning("[documents.ingestion] %s: the pass stopped after %d in a row failed (%s); tried again "
                       "at the next pass or start", self._name, self._in_a_row, type(exc).__name__)
        return True


def _read_listed(path: Path) -> bytes:
    """The bytes of a file a complete listing just named; one that cannot be
    read now -- gone since, refused -- makes the evidence uncertain
    (``StorageUncertain``; recheck 6, B3), never absent."""
    try:
        return path.read_bytes()
    except OSError as exc:
        raise StorageUncertain(f"a listed manifest could not be read ({type(exc).__name__})") from exc


def _fails_every_row(exc: BaseException) -> bool:
    """Whether *exc* is how a store that answers nothing fails (locked, gone,
    people unreadable), never how one row does (missing, torn, refused)."""
    from kazma_core.config_store import ConfigStoreUnavailableError

    if isinstance(exc, DocumentIngestionError) and exc.__cause__ is not None:
        return _fails_every_row(exc.__cause__)  # a store's failure, said as unavailable
    return isinstance(exc, (IdentityUnavailable, ConfigStoreUnavailableError)) or type(exc).__name__ in ("OperationalError", "InterfaceError")


def _failed_code(exc: BaseException) -> str:
    return "no_space" if isinstance(exc, NoSpaceBound) else type(exc).__name__


def _ingest_identifier(tenant: str, key: str, kind: str) -> uuid.UUID:
    # Delimiter joins alias ("a", "b:c") and ("a:b", "c") across tenants.
    return uuid.uuid5(_INGEST_NS, json.dumps([tenant, key, kind], separators=(",", ":")))


def _clean(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DocumentIngestionError("invalid_request", f"{name} is required")
    return value.strip()


#: How often a running service looks for intakes whose owner died.
_INTAKE_SWEEP_SECONDS = 60.0

#: The moves of a document between spaces under way (Spaces S2-12, the
#: review's finding 5): each recorded before it starts and removed when it
#: ends; one a stop or a crash cut off is settled at the next start
#: (:meth:`DocumentIngestionService.settle_moves`). Ids, never content.
MOVES_KEY = "system.documents.moves"
_MOVE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_MOVE_LOCKS_GUARD = threading.Lock()


class _move_lock:  # noqa: N801 -- a context manager, named as it is used
    """One move of a document at a time in this process, held from reading
    it to retiring it; another process's is refused by the record
    (:func:`_record_move`)."""

    def __init__(self, tenant: str, document_id: str) -> None:
        with _MOVE_LOCKS_GUARD:
            self._lock = _MOVE_LOCKS.setdefault((tenant, document_id), threading.Lock())

    def __enter__(self) -> None:
        self._lock.acquire()

    def __exit__(self, *_exc: object) -> None:
        self._lock.release()


def _moves_under_way() -> dict[str, dict[str, Any]]:
    from kazma_core.config_store import get_config_store

    value = get_config_store().get(MOVES_KEY)
    return dict(value) if isinstance(value, Mapping) else {}


def _record_move(attempt: str, fields: dict[str, Any]) -> None:
    """Record (or update) a move under way; a new one is refused while
    another move of the same document is recorded."""
    from kazma_core.config_store import get_config_store

    def update(current: Any) -> dict[str, Any]:
        moves = dict(current) if isinstance(current, Mapping) else {}
        entry = dict(moves.get(attempt) or {})
        if not entry:
            for other in moves.values():
                if (isinstance(other, Mapping) and other.get("source") == fields.get("source")
                        and other.get("document_id") == fields.get("document_id")):
                    raise DocumentIngestionError(
                        "move_in_progress", "This document is already being moved. Try again in a moment.")
        entry.update(fields)
        moves[attempt] = entry
        return moves

    get_config_store().atomic_update(MOVES_KEY, update)


def _settle_move(attempt: str) -> None:
    from kazma_core.config_store import get_config_store

    def update(current: Any) -> dict[str, Any]:
        moves = dict(current) if isinstance(current, Mapping) else {}
        moves.pop(attempt, None)
        return moves

    get_config_store().atomic_update(MOVES_KEY, update)
#: How long stopping the workers waits for a sweep pass to end on its own; a
#: pass stops between intakes, so it ends within one intake's rollback.
_INTAKE_SWEEP_STOP_WAIT_S = 30.0


class _SystemActor:
    """The service itself (listing it already authorized, recovery, tests).

    Not a string, so no request, header or chat message can produce it.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "SYSTEM_ACTOR"


#: Pass as ``actor_id`` only from code that has authorized the read itself.
SYSTEM_ACTOR = _SystemActor()


def _safe_filename(filename: str) -> str:
    name = Path(str(filename or "").strip()).name
    if not name or name in {".", ".."}:
        raise DocumentIngestionError("invalid_request", "A valid filename is required")
    return name


def _space_documents_bytes(tenant_id: str, install_value: int) -> int:
    """The documents quota an intake streams under: the space's own limit
    once Spaces is enforced (S2-08), else the install's value, as before."""
    from kazma_core.spaces.space_limits import documents_bytes

    return documents_bytes(tenant_id, install_value)
