"""Durable, tenant-isolated document job queue."""

from __future__ import annotations

import logging
import math
import random
import re
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any, NamedTuple

from kazma_core.db.sqlite_columns import add_missing_columns, later_column

from .models import DocumentId, DocumentJobState, JobId, PublishedParse, VersionId, new_job_id
from .repository import DocumentRepository

logger = logging.getLogger(__name__)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "CONTRADICTORY",
    "MALFORMED",
    "PARTIAL",
    "RECORDED",
    "UNRECORDED",
    "UNRECORDED_AT_BACKUP",
    "UNRESOLVED",
    "DocumentJobEvent",
    "DocumentJobRecord",
    "DocumentJobRepository",
    "IntakeFencedError",
    "InvalidJobTransitionError",
    "JobConflictError",
    "JobPage",
    "JobLeaseConflictError",
    "JobNotFoundError",
    "QueueStats",
    "RETRY_KEY_PREFIX",
    "ReadyParse",
    "StaleJobUpdateError",
    "TenantLoad",
    "is_whole_reason",
    "no_attempt_left",
    "publication_of",
    "read_page",
    "ready_parse_of",
    "reserved_key",
    "retried_clause",
    "retried_job",
    "retry_key",
    "unresolved_reason_text",
]

# States considered "claimable / pending" for queue-depth reporting: not yet
# actively leased by a worker and not terminal.
_QUEUEABLE_STATE_VALUES = (
    "received",
    "quarantined",
    "validating",
    "ready_to_parse",
    "ocr_required",
    "retry_wait",
)
_ACTIVE_STATE_VALUES = (
    "validating",
    "parsing",
    "ocr_running",
    "normalizing",
    "indexing",
    "verifying",
)
_TERMINAL_STATE_VALUES = ("rejected", "ready", "cancelled", "dead_letter")

#: How many candidates one SQLite claim reads (it used to read the whole
#: backlog, under the write lock, on every poll of every worker loop).
_CLAIM_WINDOW = 64


def no_attempt_left(state: object, attempt: int, max_attempts: int) -> bool:
    """Whether a job about to be claimed has spent its attempts, by one rule
    for both stores. Only a retry is refused: a job its validation just
    moved forward (``ready_to_parse`` / ``ocr_required``) goes on to its
    parse. Validation and parse each spend an attempt, so a last validation
    that succeeded was dead-lettered before the document was parsed once."""
    value = state.value if isinstance(state, DocumentJobState) else str(state)
    return value == DocumentJobState.RETRY_WAIT.value and int(attempt) >= int(max_attempts)


#: The prefix of a Retry's key, reserved: an upload's own key never takes it
#: (``ingestion.ingest_stream`` refuses it), so no job is read as a retry
#: that never was one (recheck 3, Y5).
RETRY_KEY_PREFIX = "retry:"


def retry_key(job_id: object) -> str:
    """The idempotency key of the one job that retries *job_id*: a failed
    job has at most one successor, and a repeated Retry returns it (the
    store's unique key). Builds before 2026-12 made ``retry:<id>:<n>``, a
    new one at every press, so one version was parsed twice."""
    return f"{RETRY_KEY_PREFIX}{JobId(job_id)}"


def retried_job(idempotency_key: object) -> str | None:
    """The id of the job a job with this key retries, or None: the one
    parser of a retry key (:func:`retry_key`, or an older build's
    ``retry:<id>:<n>``). The id must be a job id; ``retry:ordinary-import``
    names no job. Whether that job is a real predecessor -- of the same
    document and version -- is the caller's to ask (``ingestion``)."""
    text = str(idempotency_key)
    if not text.startswith(RETRY_KEY_PREFIX):
        return None
    named, separator, count = text[len(RETRY_KEY_PREFIX):].partition(":")
    if separator and not count.isdigit():
        return None
    try:
        return str(JobId(named))
    except ValueError:
        return None


def reserved_key(idempotency_key: object) -> bool:
    """Whether an upload's own key would take the Retry prefix (refused)."""
    return str(idempotency_key).strip().startswith(RETRY_KEY_PREFIX)


def retried_clause(alias: str, *, percent: str = "%") -> str:
    """SQL true when the job *alias* has been retried: another job of its
    tenant, document and version carries its :func:`retry_key` (or an older
    build's ``retry:<id>:<n>``). One rule for both stores: a dead letter that
    was retried no longer stands (the successor stands for it, and counts if
    it fails too), and Retry finds the successor by it. *percent* is ``%%``
    in a Postgres statement with parameters."""
    return (
        f"EXISTS (SELECT 1 FROM document_jobs rs WHERE rs.tenant_id = {alias}.tenant_id"
        f" AND rs.document_id = {alias}.document_id AND rs.version_id = {alias}.version_id"
        f" AND (rs.idempotency_key = 'retry:' || {alias}.id"
        f" OR rs.idempotency_key LIKE 'retry:' || {alias}.id || ':{percent}'))"
    )


#: The record of a version's published parse on its ready job (``PublishedParse``).
PUBLICATION_COLUMNS = ("published_attempt", "manifest_sha256")
#: Why a ready job an older build made can never be published: written once,
#: instead of a record, when the upgrade found no positive evidence of the
#: parse that made it ready (recheck 6, B2). It is in the job's row, so every
#: backup carries it and a restored store keeps the version unresolved until
#: it is processed again; '' while there is none.
UNRESOLVED_COLUMN = "unresolved_reason"
#: Every column the settlement of a ready job writes, once: a whole record of
#: its published parse, or why it is unresolved (``document_jobs_published_once``).
SETTLEMENT_COLUMNS = (*PUBLICATION_COLUMNS, UNRESOLVED_COLUMN)

#: How a job row's published-parse record reads (:func:`publication_of`):
#: whole; none yet (a job an older build made ready); an attempt with no
#: digest (an older build's trigger let it through, recheck 5 A5); anything
#: else (a digest that is not 64 lowercase hex characters of text, an
#: attempt that is not a non-negative integer); settled as unresolved --
#: never published, needs reprocessing, and why is stored (recheck 6, B2);
#: or a reason that is not one whole settlement -- beside a digest or an
#: attempt, or not as this build writes one (recheck 7, R7-2). Only
#: ``recorded`` is ever published; only ``unresolved`` waives a backup's
#: need of the version's parse.
RECORDED, UNRECORDED, PARTIAL, MALFORMED, UNRESOLVED, CONTRADICTORY = (
    "recorded", "unrecorded", "partial", "malformed", "unresolved", "contradictory")
#: The reason a backup's own copy of the queue gives a ready job it found
#: with no record and no reason (``backup.perform_document_backup``): the
#: copy never holds the staged parses the evidence rule reads, so a store
#: opened from it keeps the version unresolved instead of inferring its
#: parse from what was copied (recheck 6, B2). Such a backup is not verified.
UNRECORDED_AT_BACKUP = "unrecorded_at_backup"
_REASON_CHARS = re.compile(r"[^a-z0-9_]+")
_WHOLE_REASON = re.compile(r"[a-z0-9_]{1,64}")


def unresolved_reason_text(reason: object) -> str:
    """*reason* as a row stores it: 1 to 64 characters of ``[a-z0-9_]``."""
    text = _REASON_CHARS.sub("_", str(reason).strip().lower()).strip("_")[:64]
    return text or "unresolved"


def is_whole_reason(value: object) -> bool:
    """Whether *value* is a stored reason exactly as this build writes one
    (:func:`unresolved_reason_text`): text of 1 to 64 characters of
    ``[a-z0-9_]``, taken as stored, never normalized first (recheck 7, R7-2:
    ``NO_PARSE!`` read as ``no_parse``)."""
    return type(value) is str and _WHOLE_REASON.fullmatch(value) is not None


def publication_of(attempt: object, sha: object, reason: object = None) -> tuple[PublishedParse | None, str]:
    """``(record, how it reads)`` of a row's publication fields, as the store
    gave them. Never raises: a row an older build or a hand wrote badly
    reads as :data:`PARTIAL` or :data:`MALFORMED` (it is never published;
    the version needs reprocessing), and the rows after it are read as usual
    (recheck 5, Z3 and Z5). A stored *reason* (``unresolved_reason``) reads
    as :data:`UNRESOLVED` only when it is the row's whole settlement: a
    whole reason (:func:`is_whole_reason`) with no digest and no attempt.
    Any other row holding a reason contradicts itself
    (:data:`CONTRADICTORY`): never published, and never taken as settled --
    a backup that holds one proves nothing (recheck 7, R7-2)."""
    if reason is not None and reason != "":
        if (sha is not None and sha != "") or attempt is not None or not is_whole_reason(reason):
            return None, CONTRADICTORY
        return None, UNRESOLVED
    if sha is None or sha == "":
        return None, UNRECORDED if attempt is None else PARTIAL
    try:
        return PublishedParse(attempt, sha), RECORDED  # type: ignore[arg-type]
    except ValueError:
        return None, MALFORMED


@dataclass(frozen=True, slots=True)
class ReadyParse:
    """A version's ONE authoritative job -- its newest ready job -- and what
    its ready transition recorded of the published parse (recheck 5). An
    older ready job of the version is never published.

    *state*: how the record reads (:func:`publication_of`); *publication*
    only when it is :data:`RECORDED`; *reason* the stored reason when it is
    :data:`UNRESOLVED`. *attempt*: the job's attempt counter (the one its
    verification ran in). *ready_jobs*: how many jobs of the version are
    ready (more than one, with no record, is ambiguous)."""

    job_id: JobId
    publication: PublishedParse | None
    state: str = RECORDED
    attempt: int | None = None
    ready_jobs: int = 1
    reason: str = ""


def _row_keys(row: object) -> Any:
    return row.keys() if hasattr(row, "keys") else ()  # type: ignore[union-attr]


def _stored_reason(row: object) -> object:
    """A row's ``unresolved_reason`` as stored, or None when the row has no
    such column (a database an older build made, before its upgrade)."""
    return row[UNRESOLVED_COLUMN] if UNRESOLVED_COLUMN in _row_keys(row) else None  # type: ignore[index]


def ready_parse_of(row: object) -> ReadyParse:
    """A :class:`ReadyParse` of a row holding ``id``, ``published_attempt``
    and ``manifest_sha256``, and when selected ``unresolved_reason``,
    ``attempt`` and ``ready_jobs`` (either store's). Never raises for the
    record's fields."""
    reason = _stored_reason(row)
    publication, state = publication_of(row["published_attempt"], row["manifest_sha256"], reason)  # type: ignore[index]
    keys = _row_keys(row)
    attempt = row["attempt"] if "attempt" in keys else None  # type: ignore[index]
    return ReadyParse(
        job_id=JobId(row["id"]),  # type: ignore[index]
        publication=publication,
        state=state,
        attempt=attempt if type(attempt) is int else None,
        ready_jobs=int(row["ready_jobs"]) if "ready_jobs" in keys else 1,  # type: ignore[index]
        reason=str(reason) if state == UNRESOLVED else "",  # whole, as stored
    )


class JobPage(NamedTuple):
    """One page of rows the upgrade reads (``unsettled_ready_jobs``): the
    rows read as records, the raw key of the page's last row (the next page
    starts after it, whatever the row held), whether the page was full, and
    how many rows could not be read as a record (each said).

    *last* holds the key's values exactly as the store gave them -- a SQLite
    BLOB stays bytes -- so the next page is bound by the same values and
    storage classes the rows are ordered by (recheck 6, B4: a BLOB key made
    text sorted before every BLOB, and the same page was read again)."""

    jobs: list[DocumentJobRecord]
    last: tuple[Any, Any] | None
    full: bool
    undecodable: int


def read_page(rows: list[Any], limit: int, decode: Callable[[Any], DocumentJobRecord]) -> JobPage:
    """A :class:`JobPage` of *rows* (either store's): each row is read on its
    own, and one that cannot be read is counted and passed over -- never
    holding back the rows after it (recheck 5, Z5)."""
    jobs: list[DocumentJobRecord] = []
    bad = 0
    for row in rows:
        try:
            jobs.append(decode(row))
        except (ValueError, TypeError, KeyError) as exc:
            bad += 1
            logger.warning("[documents.jobs] a ready job's row could not be read (%s); passed over",
                           type(exc).__name__)
    last = (rows[-1]["id"], rows[-1]["tenant_id"]) if rows else None
    return JobPage(jobs, last, len(rows) >= limit, bad)


def fair_claim_order() -> tuple[str, str]:
    """``(WITH clause, ORDER BY)`` shared by both job backends.

    Fair across tenants (2026-10-13, F08): the next job comes from the
    tenant with the FEWEST jobs running now, then by when it became ready
    -- a retry by its ``retry_at``, not its original ``created_at``, so a
    tenant's failing jobs no longer return to the front of the queue. One
    tenant's backlog of hundreds no longer makes every other tenant wait
    behind all of it.

    And, once Spaces is enforced, across the people of a tenant (Spaces
    S4-04: a space is a tenant): among one tenant's jobs, the person with the
    fewest running goes first, so one member's backlog never makes the
    space's other members wait behind it. On both backends; the callers join
    ``running r`` as before. With Spaces off the order is exactly the one
    before S4-04 (the switch is read per claim, in memory).
    """
    from kazma_core.spaces.scope import spaces_enforced

    active = ",".join(f"'{s}'" for s in _ACTIVE_STATE_VALUES)
    running = f"""
        WITH running AS (
            SELECT tenant_id, COUNT(*) AS n FROM document_jobs
            WHERE state IN ({active}) AND lease_owner IS NOT NULL
            GROUP BY tenant_id
        )"""
    if not spaces_enforced():
        return running, "ORDER BY COALESCE(r.n, 0), COALESCE(j.retry_at, j.created_at), j.id"
    with_clause = running + f""", running_actor AS (
            SELECT tenant_id, actor_id, COUNT(*) AS n FROM document_jobs
            WHERE state IN ({active}) AND lease_owner IS NOT NULL
            GROUP BY tenant_id, actor_id
        )"""
    order = ("ORDER BY COALESCE(r.n, 0), "
             "COALESCE((SELECT ra.n FROM running_actor ra WHERE ra.tenant_id = j.tenant_id "
             "AND ra.actor_id = j.actor_id), 0), "
             "COALESCE(j.retry_at, j.created_at), j.id")
    return with_clause, order

_ACTIVE_STATES = frozenset(
    {
        DocumentJobState.VALIDATING,
        DocumentJobState.PARSING,
        DocumentJobState.OCR_RUNNING,
        DocumentJobState.NORMALIZING,
        DocumentJobState.INDEXING,
        DocumentJobState.VERIFYING,
    }
)
_PENDING_STATES = frozenset(
    {
        DocumentJobState.RECEIVED,
        DocumentJobState.QUARANTINED,
        DocumentJobState.READY_TO_PARSE,
        DocumentJobState.OCR_REQUIRED,
        DocumentJobState.RETRY_WAIT,
    }
)
TERMINAL_STATES = frozenset(
    {
        DocumentJobState.REJECTED,
        DocumentJobState.READY,
        DocumentJobState.CANCELLED,
        DocumentJobState.DEAD_LETTER,
    }
)

ALLOWED_TRANSITIONS = MappingProxyType(
    {
        DocumentJobState.RECEIVED: frozenset(
            {
                DocumentJobState.QUARANTINED,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
            }
        ),
        DocumentJobState.QUARANTINED: frozenset(
            {
                DocumentJobState.VALIDATING,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
            }
        ),
        DocumentJobState.VALIDATING: frozenset(
            {
                DocumentJobState.READY_TO_PARSE,
                DocumentJobState.OCR_REQUIRED,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.READY_TO_PARSE: frozenset(
            {
                DocumentJobState.PARSING,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.PARSING: frozenset(
            {
                DocumentJobState.OCR_REQUIRED,
                DocumentJobState.NORMALIZING,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.OCR_REQUIRED: frozenset(
            {
                DocumentJobState.OCR_RUNNING,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.OCR_RUNNING: frozenset(
            {
                DocumentJobState.NORMALIZING,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.NORMALIZING: frozenset(
            {
                DocumentJobState.INDEXING,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.INDEXING: frozenset(
            {
                DocumentJobState.VERIFYING,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.VERIFYING: frozenset(
            {
                DocumentJobState.READY,
                DocumentJobState.RETRY_WAIT,
                DocumentJobState.REJECTED,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.RETRY_WAIT: frozenset(
            {
                DocumentJobState.VALIDATING,
                DocumentJobState.PARSING,
                DocumentJobState.OCR_RUNNING,
                DocumentJobState.NORMALIZING,
                DocumentJobState.INDEXING,
                DocumentJobState.VERIFYING,
                DocumentJobState.CANCELLED,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.REJECTED: frozenset(),
        DocumentJobState.READY: frozenset(),
        DocumentJobState.CANCELLED: frozenset(),
        DocumentJobState.DEAD_LETTER: frozenset(),
    }
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS document_jobs (
    id TEXT NOT NULL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'received', 'quarantined', 'validating', 'rejected', 'ready_to_parse',
        'parsing', 'ocr_required', 'ocr_running', 'normalizing', 'indexing',
        'verifying', 'ready', 'retry_wait', 'cancelled', 'dead_letter'
    )),
    stage TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT '',
    request_digest TEXT NOT NULL DEFAULT '',
    force_ocr INTEGER NOT NULL DEFAULT 0,
    attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    max_attempts INTEGER NOT NULL CHECK (max_attempts > 0),
    retry_at TEXT,
    lease_owner TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    error_code TEXT,
    error_message TEXT,
    row_version INTEGER NOT NULL DEFAULT 0 CHECK (row_version >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_attempt INTEGER,
    manifest_sha256 TEXT NOT NULL DEFAULT '',
    unresolved_reason TEXT NOT NULL DEFAULT '',
    UNIQUE (id, tenant_id),
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (document_id, tenant_id) REFERENCES documents(id, tenant_id),
    FOREIGN KEY (version_id, tenant_id) REFERENCES document_versions(id, tenant_id)
);

CREATE TABLE IF NOT EXISTS document_job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT NOT NULL,
    from_version INTEGER,
    to_version INTEGER NOT NULL,
    stage TEXT NOT NULL,
    lease_owner TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, job_id, to_version),
    FOREIGN KEY (job_id, tenant_id) REFERENCES document_jobs(id, tenant_id)
);

CREATE INDEX IF NOT EXISTS idx_document_jobs_claim
    ON document_jobs(state, retry_at, lease_expires_at, created_at);
CREATE INDEX IF NOT EXISTS idx_document_jobs_tenant_document
    ON document_jobs(tenant_id, document_id, version_id);
CREATE INDEX IF NOT EXISTS idx_document_job_events_history
    ON document_job_events(tenant_id, job_id, id);

CREATE TRIGGER IF NOT EXISTS document_job_events_no_update
BEFORE UPDATE ON document_job_events
BEGIN
    SELECT RAISE(ABORT, 'document job events are immutable');
END;

CREATE TRIGGER IF NOT EXISTS document_job_events_no_delete
BEFORE DELETE ON document_job_events
BEGIN
    SELECT RAISE(ABORT, 'document job events are immutable');
END;

"""

#: Every column of ``document_jobs`` but the settlement (:data:`SETTLEMENT_COLUMNS`):
#: a terminal job's are immutable (:data:`_TRIGGERS`). A column added to the
#: table is added here (``tests/test_document_published_parse_record.py``
#: checks the trigger names every one).
_JOB_COLUMNS = (
    "id", "tenant_id", "workspace_id", "document_id", "version_id", "state", "stage",
    "idempotency_key", "actor_id", "request_digest", "force_ocr", "attempt", "max_attempts",
    "retry_at", "lease_owner", "lease_expires_at", "heartbeat_at", "cancel_requested",
    "error_code", "error_message", "row_version", "created_at", "updated_at",
)

#: A terminal job is immutable, but for its published-parse record, which is
#: written once and whole: by the ready transition, or by the upgrade on a
#: ready job an older build made, while it has none (``record_publication``).
#: Once either field is set no update of either is taken, and the first must
#: be a complete record -- a SHA-256 as TEXT of exactly 64 lowercase hex
#: characters (``length`` counts characters up to a NUL, so the byte length
#: is held to 64 too: a BLOB and a digest with a NUL and more after it went
#: through, recheck 5 Z3) and an attempt that is a non-negative integer or
#: none (a parse an older build wrote in place).
_RECORD_IS_WHOLE = """typeof({sha}) = 'text' AND length({sha}) = 64
        AND length(CAST({sha} AS BLOB)) = 64 AND {sha} NOT GLOB '*[^0-9a-f]*'
        AND ({attempt} IS NULL OR (typeof({attempt}) = 'integer' AND {attempt} >= 0))"""
#: A stored reason (:func:`unresolved_reason_text`): 1 to 64 characters of
#: ``[a-z0-9_]``, as text.
_REASON_IS_WHOLE = """typeof({reason}) = 'text' AND length({reason}) BETWEEN 1 AND 64
        AND length(CAST({reason} AS BLOB)) = length({reason}) AND {reason} NOT GLOB '*[^a-z0-9_]*'"""
#: A ready job is settled once (recheck 6, B2): EITHER a whole record of its
#: published parse with no reason, OR a reason with no record. Once any of
#: the three is set no update of any is taken.
_SETTLED_ONCE = (
    f"""(NEW.unresolved_reason = '' AND {_RECORD_IS_WHOLE.format(sha="NEW.manifest_sha256",
                                                                  attempt="NEW.published_attempt")})
        OR (NEW.manifest_sha256 = '' AND NEW.published_attempt IS NULL
            AND {_REASON_IS_WHOLE.format(reason="NEW.unresolved_reason")})""")
_TRIGGERS = {
    "document_jobs_terminal_no_update": f"""CREATE TRIGGER document_jobs_terminal_no_update
BEFORE UPDATE OF {", ".join(_JOB_COLUMNS)} ON document_jobs
WHEN OLD.state IN ('rejected', 'ready', 'cancelled', 'dead_letter')
BEGIN
    SELECT RAISE(ABORT, 'terminal document jobs are immutable');
END""",
    "document_jobs_published_once": f"""CREATE TRIGGER document_jobs_published_once
BEFORE UPDATE OF {", ".join(SETTLEMENT_COLUMNS)} ON document_jobs
WHEN NEW.state <> 'ready'
    OR OLD.manifest_sha256 <> '' OR OLD.published_attempt IS NOT NULL OR OLD.unresolved_reason <> ''
    OR NOT ({_SETTLED_ONCE})
BEGIN
    SELECT RAISE(ABORT, 'a published parse is recorded once, whole, by its ready job');
END""",
    # The same rule for a row written whole (recheck 7, R7-2: a row inserted
    # by hand or an import carried a digest AND a reason, and a backup took it
    # as settled): a settlement only on a ready row, and only one whole one.
    "document_jobs_settled_on_insert": f"""CREATE TRIGGER document_jobs_settled_on_insert
BEFORE INSERT ON document_jobs
WHEN (NEW.manifest_sha256 IS NOT '' OR NEW.published_attempt IS NOT NULL OR NEW.unresolved_reason IS NOT '')
    AND (NEW.state IS NOT 'ready' OR NOT ({_SETTLED_ONCE}))
BEGIN
    SELECT RAISE(ABORT, 'a published parse is recorded once, whole, by its ready job');
END""",
}


def _ensure_triggers(conn: sqlite3.Connection) -> None:
    """The job table's triggers as :data:`_TRIGGERS` says, replaced when an
    older build made them otherwise (its terminal trigger refused every
    update of a ready row, the upgrade's record too). Nothing is written
    when they are current."""
    stale = [
        (name, sql) for name, sql in _TRIGGERS.items()
        if (row := conn.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
                                (name,)).fetchone()) is None or " ".join(str(row[0]).split()) != " ".join(sql.split())
    ]
    if not stale:
        return
    with conn:  # committed together, or rolled back together
        conn.execute("BEGIN IMMEDIATE")
        for name, sql in stale:
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
            conn.execute(sql)

_SAFE_CODE_RE = re.compile(r"[^a-z0-9_.-]+")
_MAX_ERROR_MESSAGE = 1024


class JobConflictError(RuntimeError):
    """Base class for focused durable-job conflicts."""


class JobNotFoundError(JobConflictError):
    """Raised when a job is unavailable in the requested tenant."""


class IntakeFencedError(JobConflictError):
    """The intake's reservation is no longer this process's (its lease
    lapsed and another process took it over): its job is not created."""


class InvalidJobTransitionError(JobConflictError):
    """Raised when the canonical lifecycle forbids a transition."""


class StaleJobUpdateError(JobConflictError):
    """Raised when expected state/version no longer matches durable state."""


class JobLeaseConflictError(JobConflictError):
    """Raised when a non-owner tries to modify a leased job."""


@dataclass(frozen=True, slots=True)
class DocumentJobRecord:
    id: JobId
    tenant_id: str
    workspace_id: str
    document_id: DocumentId
    version_id: VersionId
    state: DocumentJobState
    stage: str
    idempotency_key: str
    attempt: int
    max_attempts: int
    retry_at: str | None
    lease_owner: str | None
    lease_expires_at: str | None
    heartbeat_at: str | None
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
    version: int
    created_at: str
    updated_at: str
    actor_id: str = ""
    request_digest: str = ""
    force_ocr: bool = False
    #: The published parse its ready transition recorded (``PublishedParse``),
    #: as the store holds the two fields: read through :func:`publication_of`,
    #: which never raises for a row written badly (recheck 5, Z5).
    published_attempt: Any = None
    manifest_sha256: Any = ""
    #: Why a ready job an older build made is never published, as stored
    #: ('' while there is none; recheck 6, B2).
    unresolved_reason: Any = ""

    @property
    def publication(self) -> PublishedParse | None:
        """What this job's ready transition recorded, when it is whole; None
        otherwise (:attr:`publication_state` says how it reads)."""
        return publication_of(self.published_attempt, self.manifest_sha256, self.unresolved_reason)[0]

    @property
    def publication_state(self) -> str:
        """How the record reads: :data:`RECORDED`, :data:`UNRECORDED`,
        :data:`PARTIAL`, :data:`MALFORMED` or :data:`UNRESOLVED`."""
        return publication_of(self.published_attempt, self.manifest_sha256, self.unresolved_reason)[1]


@dataclass(frozen=True, slots=True)
class DocumentJobEvent:
    id: int
    tenant_id: str
    job_id: JobId
    event_type: str
    from_state: DocumentJobState | None
    to_state: DocumentJobState
    from_version: int | None
    to_version: int
    stage: str
    lease_owner: str | None
    error_code: str | None
    error_message: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class QueueStats:
    """Aggregate queue health for capacity/backpressure and metrics."""

    depth: int
    active_leases: int
    retry_waiting: int
    dead_letter: int
    non_terminal: int
    oldest_age_seconds: float


@dataclass(frozen=True, slots=True)
class TenantLoad:
    """Per-tenant in-flight job counts for backpressure enforcement."""

    queued: int
    active: int


def _required(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_jitter(base: float) -> float:
    return random.uniform(0.0, base * 0.2)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _timestamp(value: datetime) -> str:
    return _as_utc(value).isoformat()


def _sanitize_error(
    error_code: str | None, error_message: str | None
) -> tuple[str | None, str | None]:
    code = None
    if error_code:
        code = _SAFE_CODE_RE.sub("_", str(error_code).strip().lower())[:64].strip("_")
        code = code or "document_error"
    message = None
    if error_message:
        printable = "".join(
            char if char.isprintable() and char not in "\r\n" else " "
            for char in str(error_message)
        )
        message = " ".join(printable.split())[:_MAX_ERROR_MESSAGE]
    return code, message


def _job(row: sqlite3.Row) -> DocumentJobRecord:
    return DocumentJobRecord(
        id=JobId(row["id"]),
        tenant_id=row["tenant_id"],
        workspace_id=row["workspace_id"],
        document_id=DocumentId(row["document_id"]),
        version_id=VersionId(row["version_id"]),
        state=DocumentJobState(row["state"]),
        stage=row["stage"],
        idempotency_key=row["idempotency_key"],
        attempt=int(row["attempt"]),
        max_attempts=int(row["max_attempts"]),
        retry_at=row["retry_at"],
        lease_owner=row["lease_owner"],
        lease_expires_at=row["lease_expires_at"],
        heartbeat_at=row["heartbeat_at"],
        cancel_requested=bool(row["cancel_requested"]),
        error_code=row["error_code"],
        error_message=row["error_message"],
        version=int(row["row_version"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        actor_id=row["actor_id"],
        request_digest=row["request_digest"],
        force_ocr=bool(row["force_ocr"]),
        # As stored: read through ``publication_of``, never converted here.
        published_attempt=later_column(row, "published_attempt"),
        manifest_sha256=later_column(row, "manifest_sha256", ""),
        unresolved_reason=_stored_reason(row) or "",
    )


def _event(row: sqlite3.Row) -> DocumentJobEvent:
    return DocumentJobEvent(
        id=int(row["id"]),
        tenant_id=row["tenant_id"],
        job_id=JobId(row["job_id"]),
        event_type=row["event_type"],
        from_state=DocumentJobState(row["from_state"]) if row["from_state"] else None,
        to_state=DocumentJobState(row["to_state"]),
        from_version=(
            int(row["from_version"]) if row["from_version"] is not None else None
        ),
        to_version=int(row["to_version"]),
        stage=row["stage"],
        lease_owner=row["lease_owner"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        created_at=row["created_at"],
    )


class DocumentJobRepository:
    """Job repository sharing a :class:`DocumentRepository` connection and lock."""

    def __init__(
        self,
        repository: DocumentRepository,
        *,
        clock: Callable[[], datetime] = _utc_now,
        jitter: Callable[[float], float] | None = None,
        retry_base_seconds: float = 5.0,
        retry_max_seconds: float = 300.0,
    ) -> None:
        if not isinstance(repository, DocumentRepository):
            raise TypeError("repository must be a DocumentRepository")
        if retry_base_seconds <= 0:
            raise ValueError("retry_base_seconds must be positive")
        if retry_max_seconds < retry_base_seconds:
            raise ValueError("retry_max_seconds must be at least retry_base_seconds")
        self._repository = repository
        self._conn = repository._conn
        self._lock = repository._lock
        self._clock = clock
        self._jitter = jitter or _default_jitter
        self._retry_base_seconds = float(retry_base_seconds)
        self._retry_max_seconds = float(retry_max_seconds)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            add_missing_columns(self._conn, "document_jobs", [
                ("actor_id", "TEXT NOT NULL DEFAULT ''"),
                ("request_digest", "TEXT NOT NULL DEFAULT ''"),
                ("force_ocr", "INTEGER NOT NULL DEFAULT 0"),
                # The published parse, recorded at the ready transition (recheck 3).
                ("published_attempt", "INTEGER"),
                ("manifest_sha256", "TEXT NOT NULL DEFAULT ''"),
                # Or why it can never be published (recheck 6, B2).
                (UNRESOLVED_COLUMN, "TEXT NOT NULL DEFAULT ''"),
            ])
            _ensure_triggers(self._conn)

    def enqueue(
        self,
        *,
        tenant_id: str,
        workspace_id: str,
        document_id: DocumentId,
        version_id: VersionId,
        idempotency_key: str,
        max_attempts: int = 3,
        job_id: JobId | None = None,
        actor_id: str = "",
        request_digest: str = "",
        force_ocr: bool = False,
        intake_fence: tuple[str, str] | None = None,
        successor_of: JobId | str | None = None,
        admit: Callable[[sqlite3.Cursor], None] | None = None,
    ) -> DocumentJobRecord:
        """Create a received job, returning the existing row on idempotent replay.

        ``intake_fence`` (reservation token, owner) makes creation conditional
        on that reservation still being active and owned, in this same
        transaction: an intake taken over by lease cannot publish
        (``admission``; raises ``IntakeFencedError``).

        ``successor_of``: the job this one retries; the key must be its
        :func:`retry_key`. Find or make, in this one transaction (recheck 3,
        Y3 and X11): the successor already made -- by any press of Retry, by
        anyone -- is returned as it is, and only a committed job is ever
        returned; a key held by a job of another document or version is a
        ``JobConflictError``. ``admit`` runs in the same transaction before a
        new row is inserted, with a cursor on it (the queue's budgets,
        ``admission.charge_successor``; what it raises rolls back).
        """
        tenant = _required(tenant_id, "tenant_id")
        workspace = _required(workspace_id, "workspace_id")
        key = _required(idempotency_key, "idempotency_key")
        doc_id = DocumentId(document_id)
        ver_id = VersionId(version_id)
        if isinstance(max_attempts, bool) or int(max_attempts) <= 0:
            raise ValueError("max_attempts must be a positive integer")
        if successor_of is not None and key != retry_key(successor_of):
            raise ValueError("a successor's key is its predecessor's retry key")
        identifier = JobId(job_id) if job_id else new_job_id()
        now = _timestamp(self._clock())
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                existing = self._conn.execute(
                    """
                    SELECT * FROM document_jobs
                    WHERE tenant_id = ? AND idempotency_key = ?
                    """,
                    (tenant, key),
                ).fetchone()
                if existing is not None and successor_of is not None:
                    if (existing["document_id"], existing["version_id"]) != (str(doc_id), str(ver_id)):
                        raise JobConflictError("the retry key is held by a job of another version")
                    self._conn.execute("COMMIT")
                    return _job(existing)
                if existing is not None:
                    replay_fields = (
                        existing["workspace_id"],
                        existing["document_id"],
                        existing["version_id"],
                        int(existing["max_attempts"]),
                        existing["actor_id"], existing["request_digest"], bool(existing["force_ocr"]),
                    )
                    requested_fields = (
                        workspace,
                        str(doc_id),
                        str(ver_id),
                        int(max_attempts),
                        actor_id, request_digest, bool(force_ocr),
                    )
                    if replay_fields != requested_fields:
                        raise JobConflictError(
                            "idempotency key is already bound to a different request"
                        )
                    self._conn.execute("COMMIT")
                    return _job(existing)
                if intake_fence is not None and self._conn.execute(
                    "SELECT 1 FROM document_intake_reservations WHERE token = ? AND active = 1 AND owner = ?",
                    tuple(intake_fence),
                ).fetchone() is None:
                    raise IntakeFencedError("the intake's reservation was taken over")
                if admit is not None:
                    admit(self._conn.cursor())
                self._conn.execute(
                    """
                    INSERT INTO document_jobs (
                        id, tenant_id, workspace_id, document_id, version_id,
                        state, stage, idempotency_key, max_attempts,
                        created_at, updated_at, actor_id, request_digest, force_ocr
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(identifier),
                        tenant,
                        workspace,
                        str(doc_id),
                        str(ver_id),
                        DocumentJobState.RECEIVED.value,
                        DocumentJobState.RECEIVED.value,
                        key,
                        int(max_attempts),
                        now,
                        now,
                        actor_id, request_digest, int(bool(force_ocr)),
                    ),
                )
                self._insert_event_locked(
                    tenant_id=tenant,
                    job_id=identifier,
                    event_type="enqueued",
                    from_state=None,
                    to_state=DocumentJobState.RECEIVED,
                    from_version=None,
                    to_version=0,
                    stage=DocumentJobState.RECEIVED.value,
                    lease_owner=None,
                    error_code=None,
                    error_message=None,
                    created_at=now,
                )
                row = self._select_locked(tenant, identifier)
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        if row is None:
            raise RuntimeError("job insert succeeded but record was not found")
        return _job(row)

    def get(self, *, tenant_id: str, job_id: JobId) -> DocumentJobRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        with self._lock:
            row = self._select_locked(tenant, identifier)
        return _job(row) if row is not None else None

    def get_by_idempotency_key(self, *, tenant_id: str, idempotency_key: str) -> DocumentJobRecord | None:
        tenant = _required(tenant_id, "tenant_id")
        key = _required(idempotency_key, "idempotency_key")
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM document_jobs WHERE tenant_id = ? AND idempotency_key = ?",
                (tenant, key),
            ).fetchone()
        return _job(row) if row is not None else None

    def recent_jobs(self, *, since: str, limit: int = 200) -> list[DocumentJobRecord]:
        """Every unfinished job, and the finished ones updated since *since*
        (ISO), newest first, at most *limit* -- for the run supervisor's
        read model (``kazma_core.runs``). Read-only, every tenant."""
        terminal = ",".join(f"'{s}'" for s in _TERMINAL_STATE_VALUES)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM document_jobs
                WHERE state NOT IN ({terminal}) OR updated_at >= ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (since, max(1, min(int(limit), 1000))),
            ).fetchall()
        return [_job(row) for row in rows]

    def dead_letter_jobs(self, *, tenant_id: str | None = None, limit: int = 50) -> list[DocumentJobRecord]:
        """The dead-lettered jobs (of *tenant_id* when given), newest first, at
        most *limit*: what :meth:`queue_stats` counts as ``dead_letter``, by
        the same state. The Dashboard's open problems list them
        (``documents.dead_letters``)."""
        tenant = _required(tenant_id, "tenant_id") if tenant_id is not None else None
        clause = " AND tenant_id = ?" if tenant is not None else ""
        params: tuple[object, ...] = (tenant,) if tenant is not None else ()
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM document_jobs j WHERE j.state = 'dead_letter' AND NOT {retried_clause('j')}"
                f"{clause.replace('tenant_id', 'j.tenant_id')} ORDER BY j.updated_at DESC LIMIT ?",
                (*params, max(1, min(int(limit), 500))),
            ).fetchall()
        return [_job(row) for row in rows]

    def retry_successor(self, *, tenant_id: str, job_id: JobId) -> DocumentJobRecord | None:
        """The job that retries *job_id* (:func:`retry_key`), or None: a job
        of the same document and version only (recheck 3, Y5: a key that
        merely names another job is not its successor)."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = str(JobId(job_id))
        with self._lock:
            row = self._conn.execute(
                "SELECT s.* FROM document_jobs s JOIN document_jobs p ON p.tenant_id = s.tenant_id "
                "AND p.id = ? AND p.document_id = s.document_id AND p.version_id = s.version_id "
                "WHERE s.tenant_id = ? AND (s.idempotency_key = ? OR s.idempotency_key LIKE ?) "
                "ORDER BY s.created_at DESC, s.id LIMIT 1",
                (identifier, tenant, retry_key(identifier), retry_key(identifier) + ":%"),
            ).fetchone()
        return _job(row) if row is not None else None

    def ready_parse(
        self, *, tenant_id: str, document_id: DocumentId | str, version_id: VersionId | str,
    ) -> ReadyParse | None:
        """The version's ONE authoritative job -- its newest ready job -- and
        its published-parse record, in one version-scoped query (recheck 3,
        Y4: a read listed every job of the document); None when no job of the
        version is ready. An older ready job of the version is never
        published (recheck 5, A3: the older one was recorded first)."""
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, attempt, published_attempt, manifest_sha256, unresolved_reason,
                       (SELECT COUNT(*) FROM document_jobs r
                        WHERE r.tenant_id = j.tenant_id AND r.document_id = j.document_id
                          AND r.version_id = j.version_id AND r.state = 'ready') AS ready_jobs
                FROM document_jobs j
                WHERE tenant_id = ? AND document_id = ? AND version_id = ? AND state = 'ready'
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                """,
                (tenant, str(DocumentId(document_id)), str(VersionId(version_id))),
            ).fetchone()
        return ready_parse_of(row) if row is not None else None

    def record_publication(
        self, *, tenant_id: str, job_id: JobId | str, publication: PublishedParse,
    ) -> bool:
        """Record *publication* on a ready job an older build made, which has
        none (the upgrade, ``ingestion.record_legacy_publications``): once,
        whole (a ``PublishedParse``: a 64-character lowercase hex digest as
        text, an integer attempt of 0 or more, or none); False when the job is
        not ready or already holds a record or a reason (``document_jobs_published_once``)."""
        tenant = _required(tenant_id, "tenant_id")
        if not isinstance(publication, PublishedParse):
            raise TypeError("a published parse is recorded as a PublishedParse")
        with self._lock:  # one statement on an autocommit connection: atomic
            cursor = self._conn.execute(
                """
                UPDATE document_jobs SET published_attempt = ?, manifest_sha256 = ?
                WHERE tenant_id = ? AND id = ? AND state = 'ready' AND manifest_sha256 = ''
                  AND published_attempt IS NULL AND unresolved_reason = ''
                """,
                (publication.attempt, str(publication.sha256), tenant, str(JobId(job_id))),
            )
        return cursor.rowcount == 1

    def mark_unresolved(self, *, tenant_id: str, job_id: JobId | str, reason: str) -> bool:
        """Settle a ready job an older build made, which has no record and no
        reason, as unresolved -- never published, needs reprocessing -- and
        store why (recheck 6, B2): once, in the job's row, so a backup carries
        it and a restored store keeps the version unresolved until it is
        processed again. False when the job is not ready or already holds a
        record or a reason (``document_jobs_published_once``)."""
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:  # one statement on an autocommit connection: atomic
            cursor = self._conn.execute(
                """
                UPDATE document_jobs SET unresolved_reason = ?
                WHERE tenant_id = ? AND id = ? AND state = 'ready' AND manifest_sha256 = ''
                  AND published_attempt IS NULL AND unresolved_reason = ''
                """,
                (unresolved_reason_text(reason), tenant, str(JobId(job_id))),
            )
        return cursor.rowcount == 1

    def publication_guard(self, *, tenant_id: str, document_id: DocumentId | str) -> AbstractContextManager[None]:
        """What makes the re-read of a version's record and the move of its
        manifest one step across processes (recheck 6, A3). A SQLite store is
        one process's -- its connection and its lock -- so the document's
        publication lock in that process (``ingestion._publication_lock``) is
        the whole guard; the Postgres queue's takes a lock in the database."""
        return nullcontext()

    def unsettled_ready_jobs(
        self, *, limit: int = 500, after: tuple[Any, Any] | None = None,
    ) -> JobPage:
        """Each version's authoritative job (its newest ready job) whose record
        is not whole -- none yet (an older build made it ready), an attempt
        alone, one written badly, or a reason stored instead -- at most
        *limit*, by ``(id, tenant_id)`` after *after*: what the upgrade
        settles, a page at a time, by the raw key of the rows, so a row it
        cannot read or settle never holds back the ones after it (recheck 4
        and 5, Z5). *after* is bound exactly as the previous page gave it
        (``JobPage.last``): a key stored as a BLOB is compared as a BLOB, in
        the order the rows are read (recheck 6, B4). Every tenant."""
        bound, params = ("", ()) if after is None else (
            " AND (j.id, j.tenant_id) > (?, ?)", (after[0], after[1]))
        whole = (_RECORD_IS_WHOLE.format(sha="j.manifest_sha256", attempt="j.published_attempt")
                 + " AND j.unresolved_reason = ''")
        size = max(1, min(int(limit), 5000))
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT j.* FROM document_jobs j
                WHERE j.state = 'ready' AND NOT ({whole})
                  AND NOT EXISTS (SELECT 1 FROM document_jobs n
                      WHERE n.tenant_id = j.tenant_id AND n.document_id = j.document_id
                        AND n.version_id = j.version_id AND n.state = 'ready'
                        AND (n.updated_at > j.updated_at OR (n.updated_at = j.updated_at AND n.id > j.id))){bound}
                ORDER BY j.id, j.tenant_id LIMIT ?""",  # noqa: S608 - fixed clauses
                (*params, size),
            ).fetchall()
        return read_page(rows, size, _job)

    def interrupted_intake_jobs(
        self, *, tenant_id: str | None = None
    ) -> list[DocumentJobRecord]:
        """Return intake states that may have been stranded by process death."""

        tenant = _required(tenant_id, "tenant_id") if tenant_id is not None else None
        clause = " AND tenant_id = ?" if tenant is not None else ""
        params: tuple[object, ...] = (tenant,) if tenant is not None else ()
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM document_jobs
                WHERE state IN ('received', 'quarantined', 'validating')
                  AND cancel_requested = 0
                  {clause}
                ORDER BY created_at, id
                """,
                params,
            ).fetchall()
        return [_job(row) for row in rows]

    def events(
        self, *, tenant_id: str, job_id: JobId
    ) -> list[DocumentJobEvent]:
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        with self._lock:
            if self._select_locked(tenant, identifier) is None:
                raise JobNotFoundError("job is unavailable in this tenant")
            rows = self._conn.execute(
                """
                SELECT * FROM document_job_events
                WHERE tenant_id = ? AND job_id = ? ORDER BY id
                """,
                (tenant, str(identifier)),
            ).fetchall()
        return [_event(row) for row in rows]

    def queue_stats(self, *, tenant_id: str | None = None) -> QueueStats:
        """Return aggregate queue health (optionally scoped to one tenant).

        ``depth`` counts claimable/pending jobs, ``active_leases`` counts
        in-flight leased jobs, ``retry_waiting`` and ``dead_letter`` count
        those states, ``non_terminal`` is everything not in a terminal state
        (the true backlog), and ``oldest_age_seconds`` is the age of the
        oldest claimable job.
        """
        tenant = _required(tenant_id, "tenant_id") if tenant_id is not None else None
        tenant_clause = " AND tenant_id = ?" if tenant is not None else ""
        params: list[object] = [tenant] if tenant is not None else []
        queueable = ",".join(f"'{s}'" for s in _QUEUEABLE_STATE_VALUES)
        terminal = ",".join(f"'{s}'" for s in _TERMINAL_STATE_VALUES)
        active = ",".join(f"'{s}'" for s in _ACTIVE_STATE_VALUES)
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT
                  SUM(CASE WHEN state IN ({queueable}) THEN 1 ELSE 0 END) AS depth,
                  SUM(CASE WHEN state IN ({active}) AND lease_owner IS NOT NULL
                           THEN 1 ELSE 0 END) AS active_leases,
                  SUM(CASE WHEN state = 'retry_wait' THEN 1 ELSE 0 END) AS retry_waiting,
                  SUM(CASE WHEN state = 'dead_letter' AND NOT {retried_clause('j')}
                           THEN 1 ELSE 0 END) AS dead_letter,
                  SUM(CASE WHEN state NOT IN ({terminal}) THEN 1 ELSE 0 END) AS non_terminal
                FROM document_jobs j
                WHERE 1=1{tenant_clause.replace('tenant_id', 'j.tenant_id')}
                """,
                params,
            ).fetchone()
            oldest_row = self._conn.execute(
                f"""
                SELECT MIN(created_at) AS oldest FROM document_jobs
                WHERE state IN ({queueable}){tenant_clause}
                """,
                params,
            ).fetchone()
        oldest_age = 0.0
        if oldest_row is not None and oldest_row["oldest"]:
            try:
                created = datetime.fromisoformat(oldest_row["oldest"])
                oldest_age = max(
                    0.0, (_as_utc(self._clock()) - _as_utc(created)).total_seconds()
                )
            except (ValueError, TypeError):
                oldest_age = 0.0
        return QueueStats(
            depth=int(row["depth"] or 0),
            active_leases=int(row["active_leases"] or 0),
            retry_waiting=int(row["retry_waiting"] or 0),
            dead_letter=int(row["dead_letter"] or 0),
            non_terminal=int(row["non_terminal"] or 0),
            oldest_age_seconds=oldest_age,
        )

    def tenant_load(self, *, tenant_id: str) -> TenantLoad:
        """Return one tenant's in-flight job counts for backpressure caps.

        ``queued`` = non-terminal jobs (the tenant's backlog); ``active`` =
        currently leased jobs in an active processing state.
        """
        tenant = _required(tenant_id, "tenant_id")
        terminal = ",".join(f"'{s}'" for s in _TERMINAL_STATE_VALUES)
        active = ",".join(f"'{s}'" for s in _ACTIVE_STATE_VALUES)
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT
                  SUM(CASE WHEN state NOT IN ({terminal}) THEN 1 ELSE 0 END) AS queued,
                  SUM(CASE WHEN state IN ({active}) AND lease_owner IS NOT NULL
                           THEN 1 ELSE 0 END) AS active
                FROM document_jobs
                WHERE tenant_id = ?
                """,
                (tenant,),
            ).fetchone()
        return TenantLoad(
            queued=int(row["queued"] or 0),
            active=int(row["active"] or 0),
        )

    def document_job_ids(
        self, *, tenant_id: str, document_id: DocumentId | str
    ) -> list[JobId]:
        """Return a document's job ids, newest first (backend-agnostic API)."""
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id FROM document_jobs
                WHERE tenant_id = ? AND document_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (tenant, str(document_id)),
            ).fetchall()
        return [JobId(row["id"]) for row in rows]

    def latest_jobs_by_document(self, *, tenant_id: str) -> dict[str, DocumentJobRecord]:
        """Each of the tenant's documents' newest job, in one query.

        The newest is :meth:`document_job_ids`' first (``created_at``, then
        ``id``, descending). The Documents listing asked for every job of
        every document, a query each (audit 2026-10-26 AUD-115).
        """
        tenant = _required(tenant_id, "tenant_id")
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT j.* FROM document_jobs j
                WHERE j.tenant_id = ?
                  AND j.id = (
                    SELECT k.id FROM document_jobs k
                    WHERE k.tenant_id = j.tenant_id AND k.document_id = j.document_id
                    ORDER BY k.created_at DESC, k.id DESC
                    LIMIT 1
                  )
                """,
                (tenant,),
            ).fetchall()
        return {row["document_id"]: _job(row) for row in rows}

    def transition(
        self,
        *,
        tenant_id: str,
        job_id: JobId,
        expected_state: DocumentJobState,
        expected_version: int,
        new_state: DocumentJobState,
        stage: str | None = None,
        lease_owner: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        event_type: str = "transitioned",
        publication: PublishedParse | None = None,
    ) -> DocumentJobRecord:
        """Apply an allowed state transition using state/version CAS.

        *publication*: the version's published parse, recorded in this same
        transaction; only with the transition to ready (recheck 3)."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        source = DocumentJobState(expected_state)
        target = DocumentJobState(new_state)
        if publication is not None and target is not DocumentJobState.READY:
            raise ValueError("a published parse is recorded by the transition to ready only")
        code, message = _sanitize_error(error_code, error_message)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._require_expected_locked(
                    tenant, identifier, source, expected_version
                )
                self._validate_transition(source, target)
                self._require_lease_owner(row, lease_owner)
                updated = self._transition_locked(
                    row,
                    target=target,
                    stage=stage,
                    event_type=event_type,
                    error_code=code,
                    error_message=message,
                    publication=publication,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return _job(updated)

    def claim_next(
        self,
        *,
        owner: str,
        lease_seconds: float = 60.0,
        tenant_id: str | None = None,
    ) -> DocumentJobRecord | None:
        """Atomically recover expired work and claim one eligible job."""
        claimant = _required(owner, "owner")
        tenant = _required(tenant_id, "tenant_id") if tenant_id is not None else None
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now_dt = _as_utc(self._clock())
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=float(lease_seconds)))
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._recover_expired_locked(now_dt, tenant_id=tenant)
                tenant_clause = " AND j.tenant_id = ?" if tenant is not None else ""
                params: list[object] = [now]
                if tenant is not None:
                    params.append(tenant)
                params.append(_CLAIM_WINDOW)
                running, order = fair_claim_order()
                rows = self._conn.execute(
                    f"""{running}
                    SELECT j.* FROM document_jobs j
                    LEFT JOIN running r ON r.tenant_id = j.tenant_id
                    WHERE (
                        j.state IN ('ready_to_parse', 'ocr_required')
                        OR (j.state = 'retry_wait' AND j.retry_at IS NOT NULL AND j.retry_at <= ?)
                    )
                    AND j.cancel_requested = 0
                    {tenant_clause}
                    {order}
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
                claimed: sqlite3.Row | None = None
                for row in rows:
                    if no_attempt_left(row["state"], row["attempt"], row["max_attempts"]):
                        self._transition_locked(
                            row,
                            target=DocumentJobState.DEAD_LETTER,
                            stage=row["stage"],
                            event_type="attempts_exhausted",
                            error_code="max_attempts",
                            error_message="Maximum processing attempts exhausted",
                        )
                        continue
                    source = DocumentJobState(row["state"])
                    target = self._claim_target(row)
                    self._validate_transition(source, target)
                    next_version = int(row["row_version"]) + 1
                    cursor = self._conn.execute(
                        """
                        UPDATE document_jobs
                        SET state = ?, stage = ?, attempt = attempt + 1,
                            retry_at = NULL, lease_owner = ?, lease_expires_at = ?,
                            heartbeat_at = ?, error_code = NULL, error_message = NULL,
                            row_version = ?, updated_at = ?
                        WHERE tenant_id = ? AND id = ? AND state = ? AND row_version = ?
                        """,
                        (
                            target.value,
                            target.value,
                            claimant,
                            expires,
                            now,
                            next_version,
                            now,
                            row["tenant_id"],
                            row["id"],
                            source.value,
                            int(row["row_version"]),
                        ),
                    )
                    if cursor.rowcount != 1:
                        continue
                    self._insert_event_locked(
                        tenant_id=row["tenant_id"],
                        job_id=JobId(row["id"]),
                        event_type="claimed",
                        from_state=source,
                        to_state=target,
                        from_version=int(row["row_version"]),
                        to_version=next_version,
                        stage=target.value,
                        lease_owner=claimant,
                        error_code=None,
                        error_message=None,
                        created_at=now,
                    )
                    claimed = self._select_locked(row["tenant_id"], JobId(row["id"]))
                    break
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return _job(claimed) if claimed is not None else None

    def renew_lease(
        self,
        *,
        tenant_id: str,
        job_id: JobId,
        owner: str,
        lease_seconds: float = 60.0,
    ) -> DocumentJobRecord:
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        claimant = _required(owner, "owner")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now_dt = _as_utc(self._clock())
        now = _timestamp(now_dt)
        expires = _timestamp(now_dt + timedelta(seconds=float(lease_seconds)))
        with self._lock:
            cursor = self._conn.execute(
                """
                UPDATE document_jobs
                SET heartbeat_at = ?, lease_expires_at = ?, updated_at = ?
                WHERE tenant_id = ? AND id = ? AND lease_owner = ?
                  AND state IN ('validating', 'parsing', 'ocr_running',
                                'normalizing', 'indexing', 'verifying')
                """,
                (now, expires, now, tenant, str(identifier), claimant),
            )
            if cursor.rowcount != 1:
                row = self._select_locked(tenant, identifier)
                if row is None:
                    raise JobNotFoundError("job is unavailable in this tenant")
                raise JobLeaseConflictError(
                    "lease may only be renewed by its current owner"
                )
            row = self._select_locked(tenant, identifier)
        if row is None:
            raise RuntimeError("lease renewal succeeded but job was not found")
        return _job(row)

    def release_leases(self, owners: list[str]) -> int:
        """Give back the jobs *owners* hold, for a graceful stop (FA-264):
        each goes to ``retry_wait`` due now, on the attempt it had -- the
        claim's count is returned, event ``released_for_shutdown``. A reload
        is not the job's failure: every lease that expired counted an attempt,
        and three deploys during one long OCR job dead-lettered it. A job with
        a cancel requested ends cancelled, as lease recovery ends it."""
        held = [_required(o, "owner") for o in owners]
        if not held:
            return 0
        marks = ",".join("?" for _ in held)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(
                    f"""
                    SELECT * FROM document_jobs
                    WHERE state IN ('validating', 'parsing', 'ocr_running',
                                    'normalizing', 'indexing', 'verifying')
                      AND lease_owner IN ({marks})
                    ORDER BY created_at, id
                    """,
                    held,
                ).fetchall()
                now = _timestamp(_as_utc(self._clock()))
                for row in rows:
                    cancelled = bool(row["cancel_requested"])
                    self._transition_locked(
                        row,
                        target=DocumentJobState.CANCELLED if cancelled else DocumentJobState.RETRY_WAIT,
                        stage=row["stage"],
                        event_type="cancelled" if cancelled else "released_for_shutdown",
                        error_code=None,
                        error_message=None,
                        retry_at=None if cancelled else now,
                        cancel_requested=cancelled,
                        attempt_delta=0 if cancelled else -1,
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return len(rows)

    def hand_back(self, *, tenant_id: str, job_id: str, owner: str, delay_seconds: float, reason: str) -> bool:
        """Give back the one job *owner* holds, due again in *delay_seconds*,
        on the attempt it had (event ``handed_back_<reason>``): it was not
        worked on, so its wait counts against no attempt. False when *owner*
        does not hold it (any more). A job with a cancel requested ends
        cancelled."""
        with self._lock:
            done = False
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    """
                    SELECT * FROM document_jobs
                    WHERE state IN ('validating', 'parsing', 'ocr_running',
                                    'normalizing', 'indexing', 'verifying')
                      AND tenant_id = ? AND id = ? AND lease_owner = ?
                    """,
                    (_required(tenant_id, "tenant_id"), _required(job_id, "job_id"), _required(owner, "owner")),
                ).fetchone()
                if row is not None:
                    cancelled = bool(row["cancel_requested"])
                    due = _as_utc(self._clock()) + timedelta(seconds=max(0.0, float(delay_seconds)))
                    self._transition_locked(
                        row,
                        target=DocumentJobState.CANCELLED if cancelled else DocumentJobState.RETRY_WAIT,
                        stage=row["stage"],
                        event_type="cancelled" if cancelled else f"handed_back_{reason}",
                        error_code=None,
                        error_message=None,
                        retry_at=None if cancelled else _timestamp(due),
                        cancel_requested=cancelled,
                        attempt_delta=0 if cancelled else -1,
                    )
                self._conn.execute("COMMIT")
                done = True
            finally:
                if not done:
                    self._rollback_if_needed()
        return row is not None

    def recover_expired_leases(self, *, tenant_id: str | None = None) -> int:
        """Move expired active jobs to retry/dead-letter/cancelled exactly once."""
        tenant = _required(tenant_id, "tenant_id") if tenant_id is not None else None
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                count = self._recover_expired_locked(
                    _as_utc(self._clock()), tenant_id=tenant
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return count

    def record_failure(
        self,
        *,
        tenant_id: str,
        job_id: JobId,
        expected_state: DocumentJobState,
        expected_version: int,
        owner: str,
        error_code: str,
        error_message: str,
        transient: bool,
    ) -> DocumentJobRecord:
        """Persist a sanitized permanent rejection or bounded transient retry."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        source = DocumentJobState(expected_state)
        claimant = _required(owner, "owner")
        code, message = _sanitize_error(error_code, error_message)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._require_expected_locked(
                    tenant, identifier, source, expected_version
                )
                self._require_lease_owner(row, claimant)
                if not transient:
                    target = DocumentJobState.REJECTED
                    retry_at = None
                    event_type = "permanent_failure"
                elif int(row["attempt"]) >= int(row["max_attempts"]):
                    target = DocumentJobState.DEAD_LETTER
                    retry_at = None
                    event_type = "attempts_exhausted"
                else:
                    target = DocumentJobState.RETRY_WAIT
                    delay = self._retry_delay(int(row["attempt"]))
                    retry_at = _timestamp(
                        _as_utc(self._clock()) + timedelta(seconds=delay)
                    )
                    event_type = "transient_failure"
                self._validate_transition(source, target)
                updated = self._transition_locked(
                    row,
                    target=target,
                    stage=row["stage"],
                    event_type=event_type,
                    error_code=code,
                    error_message=message,
                    retry_at=retry_at,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return _job(updated)

    def request_cancel(
        self, *, tenant_id: str, job_id: JobId
    ) -> DocumentJobRecord:
        """Request cooperative cancellation, immediately cancelling pending work."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._select_locked(tenant, identifier)
                if row is None:
                    raise JobNotFoundError("job is unavailable in this tenant")
                state = DocumentJobState(row["state"])
                if state in TERMINAL_STATES:
                    raise InvalidJobTransitionError(
                        f"terminal job {state.value} is immutable"
                    )
                if state in _PENDING_STATES:
                    updated = self._transition_locked(
                        row,
                        target=DocumentJobState.CANCELLED,
                        stage=row["stage"],
                        event_type="cancelled",
                        error_code=None,
                        error_message=None,
                        cancel_requested=True,
                    )
                else:
                    next_version = int(row["row_version"]) + 1
                    now = _timestamp(self._clock())
                    self._conn.execute(
                        """
                        UPDATE document_jobs
                        SET cancel_requested = 1, row_version = ?, updated_at = ?
                        WHERE tenant_id = ? AND id = ? AND row_version = ?
                        """,
                        (
                            next_version,
                            now,
                            tenant,
                            str(identifier),
                            int(row["row_version"]),
                        ),
                    )
                    self._insert_event_locked(
                        tenant_id=tenant,
                        job_id=identifier,
                        event_type="cancellation_requested",
                        from_state=state,
                        to_state=state,
                        from_version=int(row["row_version"]),
                        to_version=next_version,
                        stage=row["stage"],
                        lease_owner=row["lease_owner"],
                        error_code=None,
                        error_message=None,
                        created_at=now,
                    )
                    updated = self._select_locked(tenant, identifier)
                    if updated is None:
                        raise RuntimeError("cancel update succeeded but job was not found")
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return _job(updated)

    def cancel_claimed(
        self, *, tenant_id: str, job_id: JobId, owner: str
    ) -> DocumentJobRecord:
        """Cooperatively finish cancellation of an active owned job."""
        tenant = _required(tenant_id, "tenant_id")
        identifier = JobId(job_id)
        claimant = _required(owner, "owner")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._select_locked(tenant, identifier)
                if row is None:
                    raise JobNotFoundError("job is unavailable in this tenant")
                state = DocumentJobState(row["state"])
                if state not in _ACTIVE_STATES:
                    raise InvalidJobTransitionError(
                        "only active work can be cooperatively cancelled"
                    )
                self._require_lease_owner(row, claimant)
                if not bool(row["cancel_requested"]):
                    raise JobConflictError("cancellation has not been requested")
                updated = self._transition_locked(
                    row,
                    target=DocumentJobState.CANCELLED,
                    stage=row["stage"],
                    event_type="cancelled",
                    error_code=None,
                    error_message=None,
                    cancel_requested=True,
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._rollback_if_needed()
                raise
        return _job(updated)

    def _recover_expired_locked(
        self, now_dt: datetime, *, tenant_id: str | None
    ) -> int:
        now = _timestamp(now_dt)
        tenant_clause = " AND tenant_id = ?" if tenant_id is not None else ""
        params: list[object] = [now]
        if tenant_id is not None:
            params.append(tenant_id)
        rows = self._conn.execute(
            f"""
            SELECT * FROM document_jobs
            WHERE state IN ('validating', 'parsing', 'ocr_running',
                            'normalizing', 'indexing', 'verifying')
              AND lease_owner IS NOT NULL
              AND lease_expires_at IS NOT NULL
              AND lease_expires_at <= ?
              {tenant_clause}
            ORDER BY created_at, id
            """,
            params,
        ).fetchall()
        for row in rows:
            source = DocumentJobState(row["state"])
            if bool(row["cancel_requested"]):
                target = DocumentJobState.CANCELLED
                event_type = "cancelled"
                code = None
                message = None
                retry_at = None
            elif int(row["attempt"]) >= int(row["max_attempts"]):
                target = DocumentJobState.DEAD_LETTER
                event_type = "attempts_exhausted"
                code = "lease_expired"
                message = "Worker lease expired after maximum attempts"
                retry_at = None
            else:
                target = DocumentJobState.RETRY_WAIT
                event_type = "lease_expired"
                code = "lease_expired"
                message = "Worker lease expired before completion"
                retry_at = now
            self._validate_transition(source, target)
            self._transition_locked(
                row,
                target=target,
                stage=row["stage"],
                event_type=event_type,
                error_code=code,
                error_message=message,
                retry_at=retry_at,
                cancel_requested=bool(row["cancel_requested"]),
            )
        return len(rows)

    @staticmethod
    def _claim_target(row: sqlite3.Row) -> DocumentJobState:
        state = DocumentJobState(row["state"])
        if state is DocumentJobState.READY_TO_PARSE:
            return DocumentJobState.PARSING
        if state is DocumentJobState.OCR_REQUIRED:
            return DocumentJobState.OCR_RUNNING
        if state is not DocumentJobState.RETRY_WAIT:
            raise InvalidJobTransitionError(f"{state.value} is not claimable")
        stage = DocumentJobState(row["stage"])
        if stage not in _ACTIVE_STATES:
            raise InvalidJobTransitionError(
                f"retry stage {stage.value} is not processable"
            )
        return stage

    @staticmethod
    def _validate_transition(
        source: DocumentJobState, target: DocumentJobState
    ) -> None:
        if target not in ALLOWED_TRANSITIONS[source]:
            raise InvalidJobTransitionError(
                f"transition {source.value} -> {target.value} is not allowed"
            )

    @staticmethod
    def _require_lease_owner(row: sqlite3.Row, owner: str | None) -> None:
        current_owner = row["lease_owner"]
        if current_owner is not None and current_owner != owner:
            raise JobLeaseConflictError(
                "leased job may only be changed by its current owner"
            )

    def _require_expected_locked(
        self,
        tenant_id: str,
        job_id: JobId,
        expected_state: DocumentJobState,
        expected_version: int,
    ) -> sqlite3.Row:
        row = self._select_locked(tenant_id, job_id)
        if row is None:
            raise JobNotFoundError("job is unavailable in this tenant")
        actual_state = DocumentJobState(row["state"])
        actual_version = int(row["row_version"])
        if actual_state is not expected_state or actual_version != int(expected_version):
            raise StaleJobUpdateError(
                f"expected {expected_state.value}@{expected_version}, "
                f"found {actual_state.value}@{actual_version}"
            )
        if actual_state in TERMINAL_STATES:
            raise InvalidJobTransitionError(
                f"terminal job {actual_state.value} is immutable"
            )
        return row

    def _transition_locked(
        self,
        row: sqlite3.Row,
        *,
        target: DocumentJobState,
        stage: str | None,
        event_type: str,
        error_code: str | None,
        error_message: str | None,
        retry_at: str | None = None,
        cancel_requested: bool | None = None,
        attempt_delta: int = 0,
        publication: PublishedParse | None = None,
    ) -> sqlite3.Row:
        source = DocumentJobState(row["state"])
        self._validate_transition(source, target)
        # Named only when written: an update that names the record's columns
        # of any other transition is refused (``document_jobs_published_once``).
        recorded = ", published_attempt = ?, manifest_sha256 = ?" if publication is not None else ""
        record = (publication.attempt, publication.sha256) if publication is not None else ()
        now = _timestamp(self._clock())
        next_version = int(row["row_version"]) + 1
        next_stage = _required(stage or target.value, "stage")
        clear_lease = target not in _ACTIVE_STATES
        next_cancel = (
            int(bool(cancel_requested))
            if cancel_requested is not None
            else int(row["cancel_requested"])
        )
        cursor = self._conn.execute(
            f"""
            UPDATE document_jobs
            SET state = ?, stage = ?, retry_at = ?,
                lease_owner = ?, lease_expires_at = ?, heartbeat_at = ?,
                cancel_requested = ?, error_code = ?, error_message = ?,
                row_version = ?, updated_at = ?, attempt = MAX(0, attempt + ?){recorded}
            WHERE tenant_id = ? AND id = ? AND state = ? AND row_version = ?
            """,
            (
                target.value,
                next_stage,
                retry_at,
                None if clear_lease else row["lease_owner"],
                None if clear_lease else row["lease_expires_at"],
                None if clear_lease else row["heartbeat_at"],
                next_cancel,
                error_code,
                error_message,
                next_version,
                now,
                int(attempt_delta),
                *record,
                row["tenant_id"],
                row["id"],
                source.value,
                int(row["row_version"]),
            ),
        )
        if cursor.rowcount != 1:
            raise StaleJobUpdateError("job changed during transition")
        self._insert_event_locked(
            tenant_id=row["tenant_id"],
            job_id=JobId(row["id"]),
            event_type=event_type,
            from_state=source,
            to_state=target,
            from_version=int(row["row_version"]),
            to_version=next_version,
            stage=next_stage,
            lease_owner=row["lease_owner"],
            error_code=error_code,
            error_message=error_message,
            created_at=now,
        )
        updated = self._select_locked(row["tenant_id"], JobId(row["id"]))
        if updated is None:
            raise RuntimeError("transition succeeded but job was not found")
        return updated

    def _insert_event_locked(
        self,
        *,
        tenant_id: str,
        job_id: JobId,
        event_type: str,
        from_state: DocumentJobState | None,
        to_state: DocumentJobState,
        from_version: int | None,
        to_version: int,
        stage: str,
        lease_owner: str | None,
        error_code: str | None,
        error_message: str | None,
        created_at: str,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO document_job_events (
                tenant_id, job_id, event_type, from_state, to_state,
                from_version, to_version, stage, lease_owner,
                error_code, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                str(job_id),
                _required(event_type, "event_type"),
                from_state.value if from_state is not None else None,
                to_state.value,
                from_version,
                to_version,
                stage,
                lease_owner,
                error_code,
                error_message,
                created_at,
            ),
        )

    def _retry_delay(self, attempt: int) -> float:
        base = min(
            self._retry_max_seconds,
            self._retry_base_seconds * (2 ** max(0, attempt - 1)),
        )
        jitter = float(self._jitter(base))
        if not math.isfinite(jitter):
            raise ValueError("retry jitter must be finite")
        return min(self._retry_max_seconds, max(0.0, base + jitter))

    def _select_locked(self, tenant_id: str, job_id: JobId) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM document_jobs WHERE tenant_id = ? AND id = ?",
            (tenant_id, str(job_id)),
        ).fetchone()

    def _rollback_if_needed(self) -> None:
        if self._conn.in_transaction:
            self._conn.execute("ROLLBACK")
