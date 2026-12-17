"""Retry after a cancelled retry, and two Retry presses at once.

Recheck 2:

* X10: after Retry, cancelling the successor left the failed version with no
  way on: Retry pressed again returned the same cancelled job and scheduled
  nothing. A cancelled retry is retryable now (``ingestion._retryable``): the
  next Retry makes it one successor of its own (``jobs.retry_key`` of the
  cancelled job), and every later press returns that one.
* X11: a Retry pressed while another press of the same job was between its
  reservation and its job answered CapacityError ("intake already in
  progress"); pressed after, it answered the first press's job. Both answer
  the same job now: Retry finds or makes its one successor in one
  transaction (recheck 3; ``tests/test_document_retry_one_transaction.py``).

Negative controls: a cancelled job that is not a retry is not retried; a
full queue is still refused as capacity.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from kazma_core.documents.capacity import CapacityError
from kazma_core.documents.jobs import InvalidJobTransitionError
from kazma_core.documents.models import DocumentJobState

from tests._as_request import in_space
from tests._documents_seed import seed_unready_document, seeded_service
from tests.test_document_retry_once import _dead, _jobs_of

TENANT = "default"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    service = seeded_service(tmp_path / "store")
    # Validation at the retry inspects the source; no parser process here.
    monkeypatch.setattr(service.service, "inspect_path",
                        lambda _path: SimpleNamespace(mime_type="text/plain", extension=".txt"))
    try:
        yield service
    finally:
        service.close()


def _failed(svc, marker="first run"):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker=marker)
    return _dead(svc, seeded.job_id)


def _retry(svc, job_id) -> str:
    with in_space(TENANT, "owner"):
        return svc.retry_job(tenant_id=TENANT, actor_id="owner", job_id=job_id)["job_id"]


def _cancel(svc, job_id) -> None:
    with in_space(TENANT, "owner"):
        svc.cancel_job(tenant_id=TENANT, job_id=job_id, actor_id="owner")


def _state(svc, job_id):
    return svc.jobs.get(tenant_id=TENANT, job_id=job_id).state


# ── X10 ─────────────────────────────────────────────────────────────────────


def test_a_retry_after_a_cancelled_retry_makes_a_new_one(svc):
    dead = _failed(svc)
    first = _retry(svc, dead.id)
    _cancel(svc, first)
    assert _state(svc, first) is DocumentJobState.CANCELLED
    again = _retry(svc, dead.id)
    assert again != first and _state(svc, again) is not DocumentJobState.CANCELLED
    # Every later press, on either row, answers that one.
    assert _retry(svc, dead.id) == again
    assert _retry(svc, first) == again
    assert len(_jobs_of(svc, dead.version_id)) == 3


def test_control_a_cancelled_job_that_is_not_a_retry_is_not_retried(svc):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="cancelled upload")
    _cancel(svc, seeded.job_id)
    assert _state(svc, seeded.job_id) is DocumentJobState.CANCELLED
    with pytest.raises(InvalidJobTransitionError):
        _retry(svc, seeded.job_id)


# ── X11 ─────────────────────────────────────────────────────────────────────


def test_two_retries_at_once_answer_the_same_job(svc, monkeypatch):
    dead = _failed(svc)
    real = svc.admissions.charge_successor
    reserved, go_on = threading.Event(), threading.Event()

    def charge_then_wait(*args, **kwargs):
        # Inside the first press's transaction: the second press waits for it.
        real(*args, **kwargs)
        if not reserved.is_set():
            reserved.set()
            assert go_on.wait(10)

    monkeypatch.setattr(svc.admissions, "charge_successor", charge_then_wait)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(_retry, svc, dead.id)
        try:
            assert reserved.wait(5)
            second = pool.submit(_retry, svc, dead.id)
            time.sleep(0.2)  # the second press waits on the first's transaction
        finally:
            go_on.set()
        first_id = first.result(timeout=10)
        second = second.result(timeout=10)
    assert second == first_id
    assert _retry(svc, dead.id) == first_id
    assert len(_jobs_of(svc, dead.version_id)) == 2


def test_control_a_full_queue_is_still_refused_as_capacity(svc, monkeypatch):
    dead = _failed(svc)

    def full(*_args, **_kwargs):
        raise CapacityError("queue_full", "The document processing queue is at capacity; retry shortly.",
                            status=503, retry_after=30, reason="queue_backpressure")

    monkeypatch.setattr(svc.admissions, "charge_successor", full)
    with pytest.raises(CapacityError) as refused:
        _retry(svc, dead.id)
    assert refused.value.code == "queue_full"
    # Refused inside the transaction: nothing was made.
    assert len(_jobs_of(svc, dead.version_id)) == 1
