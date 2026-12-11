"""Dead-lettered document jobs as open problems.

Live, 6 Dec 2026: Documents' Operations read "status: degraded,
dead_letter_present, Dead letters: 1" while the Dashboard's Open problems
said "Nothing is wrong right now". A dead-lettered job became a run
incident (``runs.adapters.documents``), but an incident expires after a
week while the job stays dead-lettered until its keeping time ends, so the
page went on calling the documents degraded with nothing on the Dashboard.

One reading of one store, the job queue's dead-lettered state: the
Operations card's count (``capacity.snapshot``'s ``dead_letter``, by
:meth:`queue_stats` over the same state) and the Dashboard's problem
(:func:`open_dead_letters`, read by ``observability.open_problems``) are the
same jobs. A job leaves when it is retried (the Documents page's Retry, or
the incident's) or when the retention sweep removes it.

Blocking (the job store): async callers use ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["open_dead_letters", "problem_tenant"]

#: The most dead letters one problem names.
_LIMIT = 50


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


def open_dead_letters(*, tenant_id: str | None = None, service: Any = None) -> list[dict[str, Any]]:
    """The dead-lettered document jobs (of *tenant_id* when given), newest
    first: ``job_id``, ``tenant_id``, ``document_id``, ``error_code``,
    ``at`` (epoch: when it was dead-lettered). Empty when this process runs
    no document service (nothing is created to answer)."""
    if service is None:
        from kazma_core.documents.ingestion import peek_ingestion_service

        service = peek_ingestion_service()
    if service is None:
        return []
    jobs = service.jobs.dead_letter_jobs(tenant_id=tenant_id, limit=_LIMIT)
    return [
        {
            "job_id": str(job.id),
            "tenant_id": str(job.tenant_id or ""),
            "document_id": str(job.document_id),
            "error_code": str(job.error_code or ""),
            "at": _epoch(job.updated_at),
        }
        for job in jobs
    ]
