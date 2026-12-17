"""The documents store's record of a document's chunks goes as the library's did.

An unindex takes a document out of a Knowledge library, then marks the
documents store's record of its chunks there. That mark went by the
library's id alone, so a publication of the document landing between the
two writes -- into the library made again under its id, or back into the
same one -- lost its record while the library kept its chunks searchable
(recheck 4, X1). ``tombstone_document_chunks(still_searchable=...)`` now
leaves every row whose chunk the library holds searchable when the record is
written, read inside the transaction that writes it, so a record written
meanwhile waits and is never marked. Both metadata backends; SQLite is the
reference.
"""

from __future__ import annotations

import ast
import hashlib
import threading
import uuid
from collections.abc import Iterator

import pytest
from kazma_core.documents.indexer import chunk_document_ir
from kazma_core.documents.models import BlockType, DocumentBlock, DocumentPage

from tests._as_request import tests_own
from tests.test_document_knowledge_phase6 import _config, _ir
from tests.test_document_quota_both_backends import _postgres, _sqlite
from tests.test_static_gates import PRODUCT_DIRS, REPO_ROOT


@pytest.fixture(autouse=True)
def _the_tests_own_rows() -> Iterator[None]:
    """A store test: what it seeds and reads is its own, of no space."""
    with tests_own():
        yield


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def repo(request, tmp_path):
    made = (_sqlite if request.param == "sqlite" else _postgres)(tmp_path, 10**9)
    yield made
    if made.__class__.__name__ == "DocumentRepository":
        made.close()


def _publication(repo, tmp_path, tenant: str, document, text: str):
    """One new version of *document* and the chunks its publication records."""
    digest = hashlib.sha256(f"{tenant}-{text}".encode()).hexdigest()
    blob = repo.register_blob(tenant_id=tenant, sha256=digest, byte_size=len(text),
                              storage_kind="originals")
    version = repo.create_version(
        tenant_id=tenant, document_id=document.id, actor_id="owner", source_blob_id=blob.id,
        source_sha256=digest, original_filename="runbook.pdf", mime_type="application/pdf",
    )
    ir = _ir(document.id, version.id, digest,
             [DocumentPage(1, (DocumentBlock(f"b-{text}", BlockType.TEXT, text),))])
    chunks = list(chunk_document_ir(ir, _config(tmp_path, indexing_chunk_tokens=24,
                                                indexing_overlap_tokens=4)))
    assert chunks
    return version, chunks


def _record(repo, tenant: str, document, version, chunks) -> None:
    repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                version_id=version.id, chunks=chunks)


def _searchable(repo, tenant: str, document) -> set[str]:
    return {c.id for c in repo.list_document_chunks(tenant_id=tenant, library_id="docs",
                                                    document_id=document.id)}


@pytest.fixture()
def recorded(repo, tmp_path):
    """A document of a fresh tenant, one version recorded as searchable in
    library "docs"."""
    tenant = f"rec-{uuid.uuid4().hex[:10]}"
    document = repo.create_document(tenant_id=tenant, owner_id="owner", title="Runbook")
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating credentials safely")
    _record(repo, tenant, document, version, chunks)
    assert _searchable(repo, tenant, document) == {c.chunk_id for c in chunks}
    return repo, tenant, document


def test_rows_the_library_holds_searchable_now_keep_their_record(recorded):
    repo, tenant, document = recorded
    rows = sorted(_searchable(repo, tenant, document))
    asked: list[list[str]] = []

    def still_searchable(ids):
        asked.append(sorted(ids))
        return {rows[0]}  # a publication made since holds this one

    marked = repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                            library_id="docs", still_searchable=still_searchable)
    assert asked == [rows]
    assert marked == len(rows) - 1
    assert _searchable(repo, tenant, document) == {rows[0]}


def test_negative_control_with_nothing_searchable_every_row_is_marked(recorded):
    repo, tenant, document = recorded
    rows = _searchable(repo, tenant, document)
    marked = repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                            library_id="docs", still_searchable=lambda ids: set())
    assert marked == len(rows) and _searchable(repo, tenant, document) == set()
    assert repo.list_indexed_libraries(tenant_id=tenant, document_id=document.id) == ()


def test_a_reader_that_fails_marks_nothing(recorded):
    repo, tenant, document = recorded
    rows = _searchable(repo, tenant, document)

    def unreadable(ids):
        raise RuntimeError("knowledge store unavailable")

    with pytest.raises(RuntimeError):
        repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                       library_id="docs", still_searchable=unreadable)
    assert _searchable(repo, tenant, document) == rows


def test_the_reader_needs_the_library(recorded):
    repo, tenant, document = recorded
    with pytest.raises(ValueError):
        repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                       still_searchable=lambda ids: set())


def test_a_record_written_while_the_library_is_read_waits_and_is_never_marked(recorded, tmp_path):
    """The library is read inside the transaction that marks the rows: a
    publication's record (another thread's) written meanwhile waits for it,
    and lands whole after. Read outside, it landed between the reading and
    the marking -- and lost its record."""
    repo, tenant, document = recorded
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating keys every quarter")
    landed: list[BaseException | None] = []

    def publish() -> None:
        with tests_own():
            try:
                _record(repo, tenant, document, version, chunks)
            except BaseException as exc:  # noqa: BLE001 - said to the test below
                landed.append(exc)
            else:
                landed.append(None)

    writer = threading.Thread(target=publish, name="record-meanwhile")

    def still_searchable(ids):
        writer.start()
        writer.join(timeout=0.5)
        assert writer.is_alive(), "a record was written between the reading and the marking"
        return set()

    repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                   library_id="docs", still_searchable=still_searchable)
    writer.join(timeout=30)
    assert landed == [None]
    assert _searchable(repo, tenant, document) == {c.chunk_id for c in chunks}


# ── the class: a library's record is never marked by the library's id alone ──


def _marked_by_id_alone(source: str) -> list[int]:
    """Lines of *source* that mark a library's chunk record with no reader of
    what the library holds now (``library_id=`` without ``still_searchable=``)."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "tombstone_document_chunks"):
            named = {keyword.arg for keyword in node.keywords}
            if "library_id" in named and "still_searchable" not in named:
                lines.append(node.lineno)
    return lines


def test_no_product_code_marks_a_librarys_record_by_its_id_alone():
    """Every product call that marks one library's record of a document's
    chunks asks the library what it holds now (rounds 2-5 of X1 each found
    another write by the library's id alone)."""
    found = []
    for base in PRODUCT_DIRS:
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "tombstone_document_chunks(" in text:
                found += [f"{path.relative_to(REPO_ROOT).as_posix()}:{line}"
                          for line in _marked_by_id_alone(text)]
    assert found == []


def test_negative_control_the_gate_finds_a_mark_by_id_alone():
    assert _marked_by_id_alone(
        "repo.tombstone_document_chunks(tenant_id=t, document_id=d, library_id=lib)\n") == [1]
    assert _marked_by_id_alone(
        "repo.tombstone_document_chunks(tenant_id=t, document_id=d, library_id=lib,\n"
        "                               still_searchable=held)\n") == []
    assert _marked_by_id_alone("repo.tombstone_document_chunks(tenant_id=t, document_id=d)\n") == []
