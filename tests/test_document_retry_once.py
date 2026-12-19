"""Retry pressed twice runs the failed version once.

Each Retry of a dead letter made a new job with a fresh key, for the same
version: two presses (or the page's Retry and the incident's) parsed the
version twice, OCR included, and both wrote its manifest. A failed job has
one successor now (its retry key is the store's unique key, made in the
enqueue transaction); Retry pressed again returns it, and on a successor
that failed too it retries that one, once.

Negative control: a job with no successor is retried (a new job).
"""

from __future__ import annotations

import pytest
from kazma_core.documents.ingestion import SYSTEM_ACTOR
from kazma_core.documents.models import DocumentJobState

from tests._as_request import in_space
from tests._documents_seed import seed_unready_document, seeded_service

TENANT = "default"


@pytest.fixture
def svc(tmp_path):
    service = seeded_service(tmp_path / "store")
    try:
        yield service
    finally:
        service.close()


def _dead(svc, job_id: str):
    """The job's processing failed after every retry."""
    job = svc.jobs.get(tenant_id=TENANT, job_id=job_id)
    owner = None
    if job.state is DocumentJobState.RECEIVED:
        for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING):
            job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                      expected_version=job.version, new_state=state)
    else:  # validated at the retry: a worker claims it and its parse fails
        owner = "w"
        job = svc.jobs.claim_next(owner=owner, lease_seconds=60, tenant_id=TENANT)
        assert job is not None and str(job.id) == str(job_id)
    return svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                               expected_version=job.version, new_state=DocumentJobState.DEAD_LETTER,
                               lease_owner=owner, error_code="parse_failed")


def _jobs_of(svc, version_id: str) -> list[str]:
    with svc.repository._lock:
        rows = svc.repository._conn.execute(
            "SELECT id FROM document_jobs WHERE tenant_id = ? AND version_id = ?", (TENANT, version_id)).fetchall()
    return [row[0] for row in rows]


def test_retry_pressed_twice_makes_one_successor(svc):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="retried twice")
    dead = _dead(svc, seeded.job_id)
    with in_space(TENANT, "owner"):
        first = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
        second = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
        # Another surface (the incident's Retry) gets the same one.
        third = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id=SYSTEM_ACTOR)
    assert first["job_id"] == second["job_id"] == third["job_id"]
    assert len(_jobs_of(svc, seeded.version_id)) == 2  # the failed job and its one successor


def test_retrying_a_failed_retry_retries_its_successor_once(svc):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="failed again")
    dead = _dead(svc, seeded.job_id)
    with in_space(TENANT, "owner"):
        first = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
    _dead(svc, first["job_id"])
    with in_space(TENANT, "owner"):
        # Pressed on the original's row: the failed successor is retried.
        again = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
        same = svc.retry_job(tenant_id=TENANT, job_id=first["job_id"], actor_id="owner")
    assert again["job_id"] not in {str(dead.id), first["job_id"]}
    assert same["job_id"] == again["job_id"]
    assert len(_jobs_of(svc, seeded.version_id)) == 3


def test_control_a_job_never_retried_gets_a_new_job(svc):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="first retry")
    dead = _dead(svc, seeded.job_id)
    assert svc.jobs.retry_successor(tenant_id=TENANT, job_id=dead.id) is None
    with in_space(TENANT, "owner"):
        fresh = svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
    assert fresh["job_id"] != str(dead.id)
    assert str(svc.jobs.retry_successor(tenant_id=TENANT, job_id=dead.id).id) == fresh["job_id"]


def test_a_reader_who_may_not_retry_is_refused_even_once_it_was_retried(svc):
    from kazma_core.documents.repository import DocumentAccessError

    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="read only")
    dead = _dead(svc, seeded.job_id)
    with in_space(TENANT, "owner"):
        svc.repository.grant_access(tenant_id=TENANT, document_id=seeded.document_id, actor_id="owner",
                                    principal_id="bob", permission="read")
        svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="owner")
    with in_space(TENANT, "bob"), pytest.raises(DocumentAccessError):
        svc.retry_job(tenant_id=TENANT, job_id=dead.id, actor_id="bob")
