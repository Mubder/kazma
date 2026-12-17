"""What a document's read leaves out is said; nothing is "ready" with nothing.

* A scan with no text layer, read with OCR unavailable (or off, or failing
  on every page), became a ready document of empty pages: its content was
  page headings, indexing published nothing, and no answer said why. Its
  parse now fails as an outage (retried, then a failure with Retry), named
  ``ocr_unavailable``.
* What a read did leave out (a sheet cut at the row limit, pages OCR could
  not read) is said on the job's status, the content and the indexing
  answers (``read_gaps``), in English and Arabic documents alike.

The OCR pipeline's own "unavailable" answer is used (no engine runs); the
parser of the scan is the real image parser, in process.

Negative controls: a photograph OCR read and found no words in is ready; a
complete read has nothing to say.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core.documents.config import DocumentConfig
from kazma_core.documents.models import (
    BlockType,
    DocumentBlock,
    DocumentIR,
    DocumentJobState,
    DocumentPage,
    Provenance,
)
from kazma_core.documents.parsers.common import ParseContext
from kazma_core.documents.read_gaps import read_gaps, unreadable_scan
from kazma_core.documents.worker import DocumentWorker

from tests._documents_seed import seeded_service

TENANT = "default"


def _png(path: Path) -> Path:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (240, 80), "white")
    ImageDraw.Draw(image).text((10, 30), "Deadline 3 March", fill="black")
    image.save(path, format="PNG")
    return path


def _context(path: Path, mime: str, parser_id: str) -> ParseContext:
    return ParseContext(config=DocumentConfig(storage_root=path.parent), source_sha256=hashlib.sha256(
        path.read_bytes()).hexdigest(), mime_type=mime, extension=path.suffix, parser_id=parser_id,
        parser_version="1")


def _scan_read_without_ocr(path: Path, status: str = "unavailable") -> DocumentIR:
    """What the pipeline returns for a scan, in its non-forced mode, when
    OCR cannot run: the image parser's empty page and its own answer."""
    from kazma_core.documents.ocr import pipeline
    from kazma_core.documents.parsers.image import ImageParser

    document = ImageParser().parse(path, _context(path, "image/png", "image"))
    if status == "unavailable":
        return pipeline._unavailable(document, "Tesseract OCR is unavailable", force=False)
    return document  # OCR turned off: the pipeline never ran


@pytest.mark.parametrize("status", ["unavailable", "off"])
def test_a_scan_read_without_ocr_is_unreadable(tmp_path, status):
    ir = _scan_read_without_ocr(_png(tmp_path / "receipt.png"), status)
    assert unreadable_scan(ir) is not None
    gaps = read_gaps(ir)
    assert gaps["complete"] is False and gaps["has_text"] is False


def test_control_a_photo_ocr_read_with_no_words_is_not_unreadable(tmp_path):
    from dataclasses import replace

    from kazma_core.documents.parsers.image import ImageParser

    path = _png(tmp_path / "photo.png")
    document = ImageParser().parse(path, _context(path, "image/png", "image"))
    read = replace(document, metadata={**dict(document.metadata),
                                       "ocr": {"status": "completed", "completed_pages": [1], "failed_pages": []}})
    assert unreadable_scan(read) is None


# ── the job: never ready with nothing; what is left out is said ────────────


@pytest.fixture
def svc(tmp_path):
    service = seeded_service(tmp_path / "store")
    try:
        yield service
    finally:
        service.close()


def _queued(svc, body: bytes, filename: str, mime: str):
    sha = hashlib.sha256(body).hexdigest()
    svc.storage.for_space(TENANT).put_stream(io.BytesIO(body), kind="originals", max_bytes=1 << 22)
    blob = svc.repository.register_blob(tenant_id=TENANT, sha256=sha, byte_size=len(body), storage_kind="originals")
    record = svc.repository.create_document(tenant_id=TENANT, owner_id="owner", title=filename,
                                            metadata={"original_filename": filename, "workspace_id": "w"})
    version = svc.repository.create_version(
        tenant_id=TENANT, document_id=record.id, actor_id="owner", source_blob_id=blob.id,
        source_sha256=sha, original_filename=filename, mime_type=mime)
    job = svc.jobs.enqueue(tenant_id=TENANT, workspace_id="w", document_id=record.id, version_id=version.id,
                           idempotency_key=f"k-{version.id}", actor_id="owner")
    for state in (DocumentJobState.QUARANTINED, DocumentJobState.VALIDATING, DocumentJobState.READY_TO_PARSE):
        job = svc.jobs.transition(tenant_id=TENANT, job_id=job.id, expected_state=job.state,
                                  expected_version=job.version, new_state=state)
    return record, job


def _drain(svc) -> None:
    import asyncio

    worker = DocumentWorker(svc.jobs, svc.stage_handlers())
    claimed = svc.jobs.claim_next(owner="w", lease_seconds=60, tenant_id=TENANT)
    assert claimed is not None
    asyncio.run(worker._process_claimed(claimed, "w"))


def test_an_unreadable_scan_is_never_ready(svc, tmp_path, monkeypatch):
    png = _png(tmp_path / "receipt.png")
    monkeypatch.setattr(svc.service, "parse_ingested_blob", lambda path, **_k: _scan_read_without_ocr(Path(path)))
    record, job = _queued(svc, png.read_bytes(), "receipt.png", "image/png")
    _drain(svc)
    after = svc.jobs.get(tenant_id=TENANT, job_id=job.id)
    assert after.state is not DocumentJobState.READY
    assert after.error_code == "ocr_unavailable", after
    assert "OCR" in (after.error_message or "") and "Retry" in (after.error_message or "")


def _ir(text: str, *, warnings=(), ocr=None) -> SimpleNamespace:
    metadata = {"warnings": list(warnings)}
    if ocr is not None:
        metadata["ocr"] = ocr
    return SimpleNamespace(
        pages=(DocumentPage(page_number=1, blocks=(DocumentBlock("p1", BlockType.TABLE, text),)),),
        provenance=Provenance(source="sheet.xlsx", parser="stand-in", parser_version="1"),
        schema_version="1.0", metadata=metadata)


@pytest.mark.parametrize("text", ["Region | Sales\nKuwait | 10", "المنطقة | المبيعات\nالكويت | 10"],
                         ids=["english", "arabic"])
def test_what_a_read_left_out_is_said_on_status_content_and_index(svc, monkeypatch, text):
    warning = "Sheet S rows truncated at the configured limit"
    monkeypatch.setattr(svc.service, "parse_ingested_blob",
                        lambda _p, **_k: _ir(text, warnings=[warning],
                                             ocr={"status": "partial", "completed_pages": [1], "failed_pages": [2]}))
    record, job = _queued(svc, text.encode() + b" sheet", "sheet.xlsx",
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    _drain(svc)
    status = svc.job_status(tenant_id=TENANT, job_id=job.id, actor_id="owner")
    assert status["state"] == "ready"
    assert status["read"]["complete"] is False and warning in status["read"]["warnings"]
    assert status["read"]["unread_pages"] == [2]
    content = svc.get_content(tenant_id=TENANT, actor_id="owner", document_id=record.id)
    assert content["read"]["warnings"] == [warning]

    class _Result:
        ok, code, message = True, "ok", ""

        @staticmethod
        def to_dict():
            return {"data": {"chunk_count": 1}}

    monkeypatch.setattr(svc.service, "index_document_ir", lambda *_a, **_k: _Result())
    indexed = svc.index_document(tenant_id=TENANT, actor_id="owner", document_id=record.id, library_id="lib")
    assert indexed["read"]["unread_pages"] == [2]


def test_control_a_complete_read_has_nothing_to_say(svc, monkeypatch):
    monkeypatch.setattr(svc.service, "parse_ingested_blob", lambda _p, **_k: _ir("Kuwait | 10"))
    record, job = _queued(svc, b"complete sheet", "sheet.xlsx",
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    _drain(svc)
    assert svc.job_status(tenant_id=TENANT, job_id=job.id, actor_id="owner")["read"]["complete"] is True
