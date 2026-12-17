"""A parse is readable once its job is ready, never before.

The parse wrote the version's manifest where every reader looks, before the
job was verified. A cancel between the parse and the next stage left the
job cancelled and its parse readable and indexable (content and index only
asked whether the manifest had an IR); a parse that failed verification
stayed readable the same way. Now a parse is staged for its job's attempt
(``storage.write_manifest(attempt=...)``), the stages read their own, and it
is published as the version's manifest only once the job's transition to
ready is committed (``StageResult.after_commit``). A ready job whose
publication a crash cut short is published at its first read.

The parser is a stand-in (no subprocess): what is tested is where its
result is written and when readers see it.

Negative controls: a run that is not cancelled is readable when ready; the
first-read repair never publishes a job that is not ready.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
from types import SimpleNamespace

import pytest
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import (
    BlockType,
    DocumentBlock,
    DocumentJobState,
    DocumentPage,
    Provenance,
)
from kazma_core.documents.worker import DocumentWorker

from tests._documents_seed import seeded_service

TENANT = "default"
TEXT = "Deadline: 3 March 2027"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    service = seeded_service(tmp_path / "store")

    def parse(_path, **_kwargs):
        return SimpleNamespace(
            pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, TEXT),)),),
            provenance=Provenance(source="note.txt", parser="stand-in", parser_version="1"),
            schema_version="1.0", metadata={"language": "en"},
        )

    monkeypatch.setattr(service.service, "parse_ingested_blob", parse)
    try:
        yield service
    finally:
        service.close()


def _queued(svc):
    """A validated version waiting for its parse."""
    body = f"{TEXT} {id(svc)}".encode()
    sha = hashlib.sha256(body).hexdigest()
    svc.storage.for_space(TENANT).put_stream(io.BytesIO(body), kind="originals", max_bytes=1 << 20)
    blob = svc.repository.register_blob(tenant_id=TENANT, sha256=sha, byte_size=len(body),
                                        storage_kind="originals")
    record = svc.repository.create_document(tenant_id=TENANT, owner_id="owner", title="note",
                                            metadata={"original_filename": "note.txt", "workspace_id": "w"})
    version = svc.repository.create_version(
        tenant_id=TENANT, document_id=record.id, actor_id="owner", source_blob_id=blob.id,
        source_sha256=sha, original_filename="note.txt", mime_type="text/plain")
    job = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id, version_id=version.id,
                           idempotency_key=f"k-{version.id}", actor_id="owner")
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    return record, job


def _run(svc, handlers=None) -> None:
    worker = DocumentWorker(svc.jobs, handlers or svc.stage_handlers())
    claimed = svc.jobs.claim_next(owner="w", lease_seconds=60, tenant_id=TENANT)
    assert claimed is not None
    asyncio.run(worker._process_claimed(claimed, "w"))


def _content(svc, record):
    return svc.get_content(tenant_id=TENANT, actor_id="owner", document_id=record.id)


def _cancel_after(svc, state):
    handlers = dict(svc.stage_handlers())
    real = handlers[state]

    def then_cancel(job, context):
        result = real(job, context)
        svc.cancel_job(tenant_id=TENANT, job_id=job.id, actor_id="owner")
        return result

    handlers[state] = then_cancel
    return handlers


def test_a_parse_cancelled_before_it_was_verified_is_never_read(svc):
    record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.PARSING))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.CANCELLED
    with pytest.raises(DocumentIngestionError) as read:
        _content(svc, record)
    assert read.value.code == "not_ready"
    with pytest.raises(DocumentIngestionError) as index:
        svc.index_document(tenant_id=TENANT, actor_id="owner", document_id=record.id, library_id="lib")
    assert index.value.code == "not_ready"


def test_a_parse_that_fails_verification_is_never_read(svc, monkeypatch):
    record, job = _queued(svc)
    real = svc._write_manifest

    def damaged(job, ir):
        real(job, ir)
        space = svc.storage.for_space(TENANT)
        for _job, _n, path in space.staged_manifests(document_id=job.document_id, version_id=job.version_id):
            path.write_text(path.read_text(encoding="utf-8").replace("3 March", "8 March"), encoding="utf-8")

    monkeypatch.setattr(svc, "_write_manifest", damaged)
    _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.REJECTED
    with pytest.raises(DocumentIngestionError):
        _content(svc, record)


def test_control_a_run_to_ready_is_read_and_leaves_no_staged_parse(svc):
    record, job = _queued(svc)
    _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    assert TEXT in _content(svc, record)["text"]
    space = svc.storage.for_space(TENANT)
    assert space.staged_manifests(document_id=record.id, version_id=job.version_id) == []


def test_a_publication_cut_short_is_made_at_the_first_read(svc, monkeypatch):
    record, job = _queued(svc)
    monkeypatch.setattr(svc, "_publish_manifest", lambda _job: (_ for _ in ()).throw(OSError("crash")))
    _run(svc)
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.READY
    monkeypatch.undo()
    assert TEXT in _content(svc, record)["text"]
    space = svc.storage.for_space(TENANT)
    assert space.read_manifest(document_id=record.id, version_id=job.version_id) is not None


def test_control_the_first_read_never_publishes_a_job_that_is_not_ready(svc):
    record, job = _queued(svc)
    _run(svc, _cancel_after(svc, DocumentJobState.VERIFYING))
    assert svc.jobs.get(tenant_id=TENANT, job_id=job.id).state is DocumentJobState.CANCELLED
    space = svc.storage.for_space(TENANT)
    assert space.staged_manifests(document_id=record.id, version_id=job.version_id)  # its parse is there
    with pytest.raises(DocumentIngestionError):
        _content(svc, record)
    assert space.read_manifest(document_id=record.id, version_id=job.version_id) is None
