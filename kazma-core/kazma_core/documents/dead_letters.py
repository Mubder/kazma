"""Dead-lettered document jobs as open problems.

Live, 6 Dec 2026: Documents' Operations read "status: degraded,
dead_letter_present, Dead letters: 1" while the Dashboard's Open problems
said "Nothing is wrong right now". A dead-lettered job became a run
incident (``runs.adapters.documents``), but an incident expires after a
week while the job stays dead-lettered until its keeping time ends, so the
page went on calling the documents degraded with nothing on the Dashboard.

One reading of one store, the job queue's dead-lettered state: the
Operations card's count (``capacity.snapshot``'s ``dead_letter``) and the
Dashboard's problem (:func:`open_dead_letters`, read by
``observability.open_problems``) are the same jobs, by
:func:`standing_dead_letters`. A job leaves when it is retried (the
Documents page's Retry, or the incident's: its one successor stands for it,
``jobs.retried_clause``, and counts if it fails too), when its document is
deleted (or moved to another space), or when the retention sweep removes it.

The count is of every one that stands; only the jobs a problem names are
limited. Until 2026-12 the Dashboard counted the newest 50 it listed, after
taking out those a live incident already said: 51 failures read as 50, and
with incidents on the newest 50 the older one was not said at all.

A dead letter stands only while its document is in the library. Until
2026-12 a deleted document's failed job went on counting: the page said
"degraded" and the Dashboard said "press Retry" for a document the person
had removed, and a retry of it is refused (nothing is left to retry). The
library is the document store, which may be another database than the job
queue (Postgres jobs beside SQLite documents), so it is asked per job.

Blocking (the job store): async callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["open_dead_letters", "problem_tenant", "standing_dead_letters"]

#: The most dead letters one problem names.
_LIMIT = 50
#: How many dead letters are looked at for documents that left the library.
_SCAN = 500


def _epoch(value: Any) -> float | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp()


def problem_tenant() -> tuple[bool, str | None]:
    """Whose dead letters the person looking is shown, by one rule for the
    Dashboard's problem and the Documents page's count: ``(True, space)``
    once Spaces is enforced (the space bound to the page), ``(False, None)``
    with no space bound there (nothing is shown), and ``(True, None)`` on an
    install that does not enforce Spaces (every job). No I/O."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return True, None
    bound = current_scope()
    if bound is None:
        return False, None
    return True, bound.space_id


def _in_library(library: Any, job: Any, seen: dict[tuple[str, str], bool]) -> bool:
    """Whether *job*'s document is still in the library (not deleted, not
    moved out). A document store that cannot answer keeps the job said."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.spaces.row_work import statements_of
    from kazma_core.spaces.scope import current_scope

    key = (str(job.tenant_id or ""), str(job.document_id))
    if key not in seen:
        try:
            # Read with nothing bound (the install's own health), each job is its space's.
            with statements_of(job.tenant_id) if current_scope() is None else nullcontext():
                seen[key] = library.get_document(tenant_id=job.tenant_id, document_id=job.document_id) is not None
        except store_errors() as exc:
            logger.warning("[documents.dead_letters] could not tell whether a failed job's document is "
                           "still there (%s); it is still counted", type(exc).__name__)
            seen[key] = True
    return seen[key]


def standing_dead_letters(
    jobs: Any, library: Any, *, tenant_id: str | None = None, limit: int = _LIMIT, total: int | None = None,
    exclude: frozenset[str] = frozenset(),
) -> tuple[list[Any], int]:
    """The dead-lettered jobs (of *tenant_id* when given) whose document is
    still in *library*, newest first (at most *limit*), and how many there
    are in all. *total*: the queue's count of dead letters there, when the
    caller has it. With no *library* every dead letter stands. *exclude*:
    job ids said elsewhere (a live run incident), neither listed nor
    counted. Past :data:`_SCAN` dead letters the count may be high, never
    low."""
    if total is None:
        total = int(jobs.queue_stats(tenant_id=tenant_id).dead_letter)
    if total <= 0:
        return [], 0
    listed = list(jobs.dead_letter_jobs(tenant_id=tenant_id, limit=max(limit, _SCAN)))
    seen: dict[tuple[str, str], bool] = {}
    standing = listed if library is None else [job for job in listed if _in_library(library, job, seen)]
    shown = [job for job in standing if str(job.id) not in exclude]
    return shown[:limit], max(0, total - (len(listed) - len(shown)))


def open_dead_letters(
    *, tenant_id: str | None = None, service: Any = None, exclude: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], int]:
    """The dead-lettered document jobs (of *tenant_id* when given) that
    still stand (:func:`standing_dead_letters`, without *exclude*), newest
    first and at most :data:`_LIMIT` of them, and how many stand in all:
    ``job_id``, ``tenant_id``, ``document_id``, ``error_code``, ``at``
    (epoch: when it was dead-lettered). Nothing when this process runs no
    document service (nothing is created to answer)."""
    if service is None:
        from kazma_core.documents.ingestion import peek_ingestion_service

        service = peek_ingestion_service()
    if service is None:
        return [], 0
    jobs, count = standing_dead_letters(service.jobs, getattr(service, "repository", None), tenant_id=tenant_id,
                                        exclude=exclude)
    return [
        {
            "job_id": str(job.id),
            "tenant_id": str(job.tenant_id or ""),
            "document_id": str(job.document_id),
            "error_code": str(job.error_code or ""),
            "at": _epoch(job.updated_at),
        }
        for job in jobs
    ], count
