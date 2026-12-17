"""A stage that stops making progress no longer keeps its job for ever.

The worker renewed a job's lease from its own heartbeat for as long as the
worker lived, whatever the stage was doing: a host-side step that hung (the
copy of the original, a scan) kept the lease renewed indefinitely, so the
job was never recovered and the worker's slot never freed. Now a stage's
progress is tracked (``StageContext.note_progress``; an OCR run that ends
is progress): with none for ``stall_seconds`` the heartbeat stops renewing,
the lease runs out and the queue's recovery takes the job over, and the
worker leaves the stage (its thread cannot be killed; the lease it no longer
holds fences what it writes: its transition is refused, and its parse is
staged for its own attempt).

Negative control: a long stage that keeps making progress keeps its lease
and finishes.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import threading
import time

import pytest
from kazma_core.documents import worker as worker_module
from kazma_core.documents.models import DocumentJobState
from kazma_core.documents.worker import DocumentWorker, StageResult

from tests._documents_seed import seeded_service

TENANT = "default"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_module, "_STALL_GRACE_S", 0.2, raising=False)
    service = seeded_service(tmp_path / "store")
    try:
        yield service
    finally:
        service.close()


def _claimed(svc):
    body = f"stall {time.time_ns()}".encode()
    sha = hashlib.sha256(body).hexdigest()
    svc.storage.for_space(TENANT).put_stream(io.BytesIO(body), kind="originals", max_bytes=1 << 20)
    blob = svc.repository.register_blob(tenant_id=TENANT, sha256=sha, byte_size=len(body), storage_kind="originals")
    record = svc.repository.create_document(tenant_id=TENANT, owner_id="owner", title="stall")
    version = svc.repository.create_version(
        tenant_id=TENANT, document_id=record.id, actor_id="owner", source_blob_id=blob.id,
        source_sha256=sha, original_filename="s.txt", mime_type="text/plain")
    job = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id, version_id=version.id,
                           idempotency_key=f"k-{version.id}", actor_id="owner")
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    claimed = svc.jobs.claim_next(owner="w:0", lease_seconds=0.6, tenant_id=TENANT)
    assert claimed is not None
    return claimed


def _then(state):
    return lambda job, context: StageResult(state, stage=state.value)


def _worker(svc, handler) -> DocumentWorker:
    handlers = {
        DocumentJobState.PARSING: handler,
        DocumentJobState.NORMALIZING: _then(DocumentJobState.INDEXING),
        DocumentJobState.INDEXING: _then(DocumentJobState.VERIFYING),
        DocumentJobState.VERIFYING: _then(DocumentJobState.READY),
    }
    worker = DocumentWorker(svc.jobs, handlers, lease_seconds=0.6, heartbeat_interval=0.1)
    worker.stall_seconds = 1.0  # set after: a build without the bound ignores it
    return worker


def test_a_hung_stage_lets_its_lease_run_out_and_frees_the_worker(svc):
    hung = threading.Event()
    release = threading.Event()

    def copy_that_hangs(job, context):
        hung.set()
        release.wait(30)  # a host-side copy that never returns, no progress
        return StageResult(DocumentJobState.NORMALIZING, stage="normalizing")

    job = _claimed(svc)
    worker = _worker(svc, copy_that_hangs)

    async def scenario():
        started = time.monotonic()
        try:
            # The worker leaves the stage: it does not wait for the copy.
            await asyncio.wait_for(worker._process_claimed(job, "w:0"), timeout=8)
            left_after = time.monotonic() - started
            await asyncio.sleep(0.8)  # the lease it no longer renews runs out
            # The queue's recovery takes the job over: claimed again, a new attempt.
            again = await asyncio.to_thread(svc.jobs.claim_next, owner="w:1", lease_seconds=60, tenant_id=TENANT)
            return left_after, again
        finally:
            release.set()  # the copy returns at last (asyncio.run waits for its thread)

    left_after, again = asyncio.run(scenario())
    assert hung.is_set() and left_after < 8
    assert again is not None and again.id == job.id and again.attempt == job.attempt + 1
    # The left stage ended: its result changed nothing (it no longer held the lease).
    latest = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert latest.lease_owner == "w:1" and latest.state is DocumentJobState.PARSING


def test_control_a_long_stage_that_makes_progress_keeps_its_lease(svc):
    def long_ocr(job, context):
        for _ in range(15):  # 1.5 s, past stall_seconds, a run ending every 0.1 s
            time.sleep(0.1)
            context.note_progress()
        return StageResult(DocumentJobState.NORMALIZING, stage="normalizing")

    job = _claimed(svc)
    asyncio.run(asyncio.wait_for(_worker(svc, long_ocr)._process_claimed(job, "w:0"), timeout=8))
    latest = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert latest.state is DocumentJobState.READY and latest.attempt == job.attempt
