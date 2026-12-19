"""Documents seeded straight into a space, with no parser run.

The spaces tests and the space matrix's Documents cases need ready documents
in two spaces many times over. A real intake inspects and parses each in the
sandboxed parser worker (a subprocess per step, seconds each on a loaded
machine), and none of that is what those tests are about: they check which
space and which account a surface reads as. So a document is written the way
a finished intake leaves it -- its original's bytes in the space's content
store, its blob, document, version and job rows, and the parsed manifest
whose text is the marker, with its IR's digest as every manifest the product
writes (a backup holds one without it as damaged) -- through the product's
own storage and repositories. ``tests/test_document_spaces.py`` keeps one real intake per
surface beside these.

Ready means ready by the product's own rule (recheck 3): the parse is staged
for its job, the job is walked through its states, the product's own
verification stage approves it, and the ready transition records the
published parse (its attempt and the digest of its exact bytes) before the
manifest is published. A manifest with no such record is never read, so a
seed that only wrote one in place would not be a ready document.
:func:`seed_unready_document` is that older shape, on purpose: an upload
whose job never became ready and whose parse an older build wrote in place.
"""

from __future__ import annotations

import hashlib
import io
import threading
from dataclasses import dataclass
from pathlib import Path

from kazma_core.documents.config import DocumentConfig
from kazma_core.documents.ingestion import DocumentIngestionService
from kazma_core.documents.models import (
    BlockType,
    DocumentBlock,
    DocumentIR,
    DocumentJobState,
    DocumentPage,
    Provenance,
    ir_digest,
)
from kazma_core.documents.worker import StageContext

from tests._as_request import in_space

__all__ = ["Seeded", "seed_document", "seed_unready_document", "seeded_service"]


@dataclass(frozen=True)
class Seeded:
    tenant_id: str
    document_id: str
    version_id: str
    job_id: str
    sha256: str


def seeded_service(root: Path) -> DocumentIngestionService:
    """A service on a private store, workers not started."""
    return DocumentIngestionService(config=DocumentConfig(
        storage_root=root, security_malware_scan="off",
        security_local_salvage=False, ocr_enabled=False,
    ))


def seed_document(
    svc: DocumentIngestionService, *, tenant_id: str, owner: str, marker: str, title: str = "",
) -> Seeded:
    """A ready text document of *tenant_id*, owned by *owner*, whose one
    paragraph is *marker*: seeded as *owner*'s upload request, in that space
    (with the second lock armed, nothing unbound reaches the database). Its
    job is ready with the record of its published parse."""
    with in_space(tenant_id, owner):
        return _seeded(svc, tenant_id=tenant_id, owner=owner, marker=marker, title=title, ready=True)


def seed_unready_document(
    svc: DocumentIngestionService, *, tenant_id: str, owner: str, marker: str, title: str = "",
) -> Seeded:
    """An upload whose job never became ready (left received), with its
    parse where an older build wrote it: in place, as the version's
    manifest, and no record of a published parse. What the failure and retry
    tests start from."""
    with in_space(tenant_id, owner):
        return _seeded(svc, tenant_id=tenant_id, owner=owner, marker=marker, title=title, ready=False)


#: The states a job walks from its intake to its verification.
_TO_VERIFYING = (
    DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE,
    DocumentJobState.PARSING, DocumentJobState.NORMALIZING, DocumentJobState.INDEXING,
    DocumentJobState.VERIFYING,
)


def _seeded(
    svc: DocumentIngestionService, *, tenant_id: str, owner: str, marker: str, title: str, ready: bool,
) -> Seeded:
    body = marker.encode("utf-8")
    sha = hashlib.sha256(body).hexdigest()
    svc.storage.for_space(tenant_id).put_stream(io.BytesIO(body), kind="originals", max_bytes=1 << 20)
    blob = svc.repository.register_blob(
        tenant_id=tenant_id, sha256=sha, byte_size=len(body), storage_kind="originals",
    )
    record = svc.repository.create_document(
        tenant_id=tenant_id, owner_id=owner, title=title or f"note {marker[:12]}",
        metadata={"original_filename": "note.txt", "workspace_id": "w"},
    )
    version = svc.repository.create_version(
        tenant_id=tenant_id, document_id=record.id, actor_id=owner, source_blob_id=blob.id,
        source_sha256=sha, original_filename="note.txt", mime_type="text/plain",
    )
    job = svc.jobs.enqueue(
        tenant_id=tenant_id, workspace_id="w", document_id=record.id, version_id=version.id,
        idempotency_key=f"seed-{version.id}", actor_id=owner,
    )
    ir = DocumentIR(
        document_id=record.id, version_id=version.id,
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.PARAGRAPH, marker),)),),
        provenance=Provenance(source="note.txt", parser="seed", parser_version="1",
                              metadata={"sha256": sha}),
        metadata={"source_sha256": sha, "language": "en"},
    )
    if not ready:
        svc.storage.for_space(tenant_id).write_manifest(
            document_id=record.id, version_id=version.id,
            manifest={"policy_revision": "seed", "ir": ir.to_dict(), "ir_sha256": ir_digest(ir)},
        )
    else:
        # As a parse leaves it (staged for this attempt of this job), then
        # verified and made ready by the product's own stage and transition.
        svc._write_manifest(job, ir)
        for state in _TO_VERIFYING:
            job = svc.jobs.transition(tenant_id=tenant_id, job_id=job.id, expected_state=job.state,
                                      expected_version=job.version, new_state=state)
        verified = svc._stage_verify(job, StageContext(threading.Event()))
        assert verified.next_state is DocumentJobState.READY and verified.publication is not None
        job = svc.jobs.transition(tenant_id=tenant_id, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=DocumentJobState.READY,
                                  stage="ready", publication=verified.publication)
        if verified.after_commit is not None:
            assert verified.after_commit(), "the seeded parse was not published"
    return Seeded(tenant_id=tenant_id, document_id=str(record.id), version_id=str(version.id),
                  job_id=str(job.id), sha256=sha)
