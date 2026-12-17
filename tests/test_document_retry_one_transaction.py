"""Retry finds or makes its one successor in one transaction.

Recheck 3:

* Y3: a Retry pressed while another press of the same job held its
  reservation answered the job that reservation named, before that job
  existed. When the first press then failed, the second had been told of a
  job that was never made (a later Retry made another).
* X11 (partly fixed): the second press looked for the successor, then for
  the reservation; the first press could commit its job and close its
  reservation between the two reads, and the second answered "intake in
  progress" although the job was there.
* Y5: an ordinary upload could take the key ``retry:<anything>``; cancelled,
  it was read as a cancelled retry and Retry made it a successor it never was.

Retry now asks the job store once (``jobs.enqueue(successor_of=...)``): in
one transaction keyed by ``retry:<id>`` it returns the committed successor
or makes it, with the queue's budgets checked inside the same transaction.
No reservation is consulted, so nothing that is not committed is answered.
``retry:`` is reserved: an upload's own key cannot take it, and a job is a
retry only when its key names a real job of the same document and version
(``jobs.retried_job`` is the one parser).

Negative controls: two presses without a failure answer one job; an ordinary
key is still accepted; a real cancelled retry is still retried.
"""

from __future__ import annotations

import io
import itertools
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from kazma_core.documents.capacity import CapacityError
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.jobs import InvalidJobTransitionError
from kazma_core.documents.models import DocumentJobState

from tests._as_request import in_space
from tests._documents_seed import seed_unready_document, seeded_service
from tests.test_document_retry_once import _dead, _jobs_of

TENANT = "default"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    service = seeded_service(tmp_path / "store")
    monkeypatch.setattr(service.service, "inspect_path",
                        lambda _path: SimpleNamespace(mime_type="text/plain", extension=".txt"))
    try:
        yield service
    finally:
        service.close()


def _failed(svc, marker="first run"):
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker=marker)
    return _dead(svc, seeded.job_id)


def _press(svc, job_id) -> dict:
    with in_space(TENANT, "owner"):
        return svc.retry_job(tenant_id=TENANT, actor_id="owner", job_id=job_id)


def _first_call_held(svc, monkeypatch, *, fail: bool):
    """``jobs.enqueue`` whose first call waits for *release* before it does
    anything (and then fails, when *fail*); every later call is the store's."""
    real = svc.jobs.enqueue
    calls = itertools.count()
    entered, release = threading.Event(), threading.Event()

    def held(**kwargs):
        if next(calls) == 0:
            entered.set()
            assert release.wait(10)
            if fail:
                raise OSError("synthetic enqueue failure")
        return real(**kwargs)

    monkeypatch.setattr(svc.jobs, "enqueue", held)
    return entered, release


# ── Y3 ──────────────────────────────────────────────────────────────────────


def test_a_retry_is_never_answered_with_a_job_that_was_not_made(svc, monkeypatch):
    dead = _failed(svc)
    entered, release = _first_call_held(svc, monkeypatch, fail=True)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(_press, svc, dead.id)
        try:
            assert entered.wait(5)
            second = _press(svc, dead.id)
        finally:
            release.set()
        with pytest.raises(OSError):
            first.result(timeout=10)
    assert svc.jobs.get(tenant_id=TENANT, job_id=second["job_id"]) is not None, "answered a job never made"
    assert _press(svc, dead.id)["job_id"] == second["job_id"]
    assert len(_jobs_of(svc, dead.version_id)) == 2


def test_control_two_presses_without_a_failure_answer_one_job(svc, monkeypatch):
    dead = _failed(svc)
    entered, release = _first_call_held(svc, monkeypatch, fail=False)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(_press, svc, dead.id)
        try:
            assert entered.wait(5)
            second = _press(svc, dead.id)
        finally:
            release.set()
        assert first.result(timeout=10)["job_id"] == second["job_id"]
    assert len(_jobs_of(svc, dead.version_id)) == 2


# ── X11: no gap between two reads ───────────────────────────────────────────


def test_a_press_that_misses_the_other_presses_job_by_a_moment_still_answers_it(svc, monkeypatch):
    """The first press commits its job (and closes what it held) between the
    second press's look for the job and anything it reads after."""
    dead = _failed(svc)
    entered, release = _first_call_held(svc, monkeypatch, fail=False)
    real_lookup = svc.jobs.get_by_idempotency_key
    first_done = threading.Event()

    def gap(**kwargs):
        found = real_lookup(**kwargs)
        if threading.current_thread() is threading.main_thread() and not release.is_set():
            release.set()  # the first press finishes now, between this read and the next
            assert first_done.wait(10)
        return found

    monkeypatch.setattr(svc.jobs, "get_by_idempotency_key", gap)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(_press, svc, dead.id)
        first.add_done_callback(lambda _f: first_done.set())
        try:
            assert entered.wait(5)
            try:
                second = _press(svc, dead.id)["job_id"]
            except CapacityError as exc:
                second = exc.code
        finally:
            release.set()
        assert second == first.result(timeout=10)["job_id"]


# ── Y5: the retry prefix is reserved ────────────────────────────────────────


def _upload(svc, key: str):
    with in_space(TENANT, "owner"):
        return svc.ingest_stream(io.BytesIO(b"plain text report"), filename="report.txt", tenant_id=TENANT,
                                 workspace_id="w", actor_id="owner", idempotency_key=key)


def test_an_upload_key_cannot_take_the_retry_prefix(svc):
    with pytest.raises(DocumentIngestionError) as refused:
        _upload(svc, "retry:ordinary-import")
    assert refused.value.code == "invalid_request"


def test_control_an_ordinary_upload_key_is_accepted(svc):
    created = _upload(svc, "ordinary-import")
    assert svc.jobs.get(tenant_id=TENANT, job_id=created.job_id) is not None


@pytest.mark.parametrize("named", ["not-a-job", "another-documents-job"])
def test_a_cancelled_job_keyed_like_a_retry_of_no_real_predecessor_is_not_retried(svc, named):
    """A row an older build let an upload write with such a key."""
    other = _failed(svc, marker="another document")
    seeded = seed_unready_document(svc, tenant_id=TENANT, owner="owner", marker="ordinary upload")
    predecessor = other.id if named == "another-documents-job" else "ordinary-import"
    impostor = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=seeded.document_id,
                                version_id=seeded.version_id, idempotency_key=f"retry:{predecessor}",
                                actor_id="owner")
    impostor = svc.jobs.transition(tenant_id=TENANT, job_id=impostor.id, expected_state=impostor.state,
                                   expected_version=impostor.version, new_state=DocumentJobState.CANCELLED)
    with pytest.raises(InvalidJobTransitionError):
        _press(svc, impostor.id)
    assert len(_jobs_of(svc, seeded.version_id)) == 2  # the seed's job and the impostor: nothing made
    # Nor is the impostor taken for the other document's successor.
    assert svc.jobs.retry_successor(tenant_id=TENANT, job_id=other.id) is None


def test_control_a_real_cancelled_retry_is_retried(svc):
    dead = _failed(svc)
    first = _press(svc, dead.id)["job_id"]
    with in_space(TENANT, "owner"):
        svc.cancel_job(tenant_id=TENANT, job_id=first, actor_id="owner")
    again = _press(svc, first)["job_id"]
    assert again != first
    assert svc.jobs.get(tenant_id=TENANT, job_id=again).state is not DocumentJobState.CANCELLED


# ── the one parser of a retry key ───────────────────────────────────────────


def test_one_parser_says_which_job_a_retry_key_names():
    from kazma_core.documents.jobs import reserved_key, retried_job, retry_key

    job = "3f2b1c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
    assert retried_job(retry_key(job)) == job
    assert retried_job(f"retry:{job}:2") == job  # an older build's key
    for key in ("retry:ordinary-import", f"retry:{job}:x", f"retry:{job.upper()}", "ordinary", f"intake:{job}"):
        assert retried_job(key) is None, key
    assert reserved_key(" retry:ordinary-import") and not reserved_key("ordinary-import")
