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

Since the ninth re-check both are made only inside the document's hold
(``holding_document_index``, one owner across processes): asked for
outside it, they are refused before anything is written
(``DocumentNotHeld``, the class's own gate below).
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


def _held(repo, tenant: str, document):
    """The document's hold, as every product publication, unindex and repair takes it."""
    return repo.holding_document_index(tenant_id=tenant, document_id=document.id)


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

    with _held(repo, tenant, document):
        marked = repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                                library_id="docs", still_searchable=still_searchable)
    assert asked == [rows]
    assert marked == len(rows) - 1
    assert _searchable(repo, tenant, document) == {rows[0]}


def test_negative_control_with_nothing_searchable_every_row_is_marked(recorded):
    repo, tenant, document = recorded
    rows = _searchable(repo, tenant, document)
    with _held(repo, tenant, document):
        marked = repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                                library_id="docs", still_searchable=lambda ids: set())
    assert marked == len(rows) and _searchable(repo, tenant, document) == set()
    assert repo.list_indexed_libraries(tenant_id=tenant, document_id=document.id) == ()


def test_a_reader_that_fails_marks_nothing(recorded):
    repo, tenant, document = recorded
    rows = _searchable(repo, tenant, document)

    def unreadable(ids):
        raise RuntimeError("knowledge store unavailable")

    with pytest.raises(RuntimeError, match="unavailable"), _held(repo, tenant, document):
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

    with _held(repo, tenant, document):
        repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id,
                                       library_id="docs", still_searchable=still_searchable)
    writer.join(timeout=30)
    assert landed == [None]
    assert _searchable(repo, tenant, document) == {c.chunk_id for c in chunks}


# ── a publication's record is written only while the library holds it ─────
#
# The sixth re-check (Part 1, "Closure"): a publisher in another process
# recorded its chunks after the library's delete had taken them out and
# removed the library -- a record of a library that no longer existed.
# ``record_indexed_version(still_published=...)`` asks the library inside the
# transaction that writes the record, serialized per document with the
# unindex's mark above, and records nothing when it does not hold every chunk.


@pytest.fixture()
def unrecorded(repo, tmp_path):
    """A document of a fresh tenant with one version and no record in "docs"."""
    tenant = f"rec-{uuid.uuid4().hex[:10]}"
    document = repo.create_document(tenant_id=tenant, owner_id="owner", title="Runbook")
    version, chunks = _publication(repo, tmp_path, tenant, document, "inspecting relief valves")
    return repo, tenant, document, version, chunks


def test_a_record_is_written_while_the_library_holds_every_chunk(unrecorded):
    repo, tenant, document, version, chunks = unrecorded
    asked: list[list[str]] = []

    def held(ids):
        asked.append(sorted(ids))
        return set(ids)

    with _held(repo, tenant, document):
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=held)
    assert asked == [sorted(c.chunk_id for c in chunks)]
    assert _searchable(repo, tenant, document) == {c.chunk_id for c in chunks}


@pytest.mark.parametrize("held", ["one_missing", "none"])
def test_a_record_of_chunks_the_library_no_longer_holds_writes_nothing(recorded, tmp_path, held):
    """The record already there (an earlier version) stays as it was."""
    from kazma_core.documents.repository import PublicationNotHeld

    repo, tenant, document = recorded
    before = _searchable(repo, tenant, document)
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating keys every month")
    keep = {chunks[0].chunk_id} if held == "one_missing" and len(chunks) > 1 else set()
    with pytest.raises(PublicationNotHeld), _held(repo, tenant, document):
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=lambda ids: keep)
    assert _searchable(repo, tenant, document) == before


def test_a_record_whose_reader_fails_writes_nothing(recorded, tmp_path):
    repo, tenant, document = recorded
    before = _searchable(repo, tenant, document)
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating keys every week")

    def unreadable(ids):
        raise RuntimeError("knowledge store unavailable")

    with pytest.raises(RuntimeError, match="unavailable"), _held(repo, tenant, document):
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=unreadable)
    assert _searchable(repo, tenant, document) == before


def test_an_unindex_mark_waits_for_a_first_record_being_written_and_marks_it(unrecorded):
    """The document's first record in the library: no row of it exists yet
    for the mark to lock, so only the record's own serialization makes the
    mark (another thread's) wait. Run outside, it found no record, marked
    nothing, and the record landed after it."""
    repo, tenant, document, version, chunks = unrecorded
    marked: list[BaseException | int] = []

    def unindex() -> None:
        with tests_own():
            try:
                with _held(repo, tenant, document):
                    marked.append(repo.tombstone_document_chunks(
                        tenant_id=tenant, document_id=document.id, library_id="docs",
                        still_searchable=lambda ids: set()))
            except BaseException as exc:  # noqa: BLE001 - said to the test below
                marked.append(exc)

    marker = threading.Thread(target=unindex, name="mark-meanwhile")

    def held(ids):
        marker.start()
        marker.join(timeout=0.5)
        assert marker.is_alive(), "an unindex marked the document between the record's check and its write"
        return set(ids)

    with _held(repo, tenant, document):
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=held)
    marker.join(timeout=30)
    assert marked == [len(chunks)]
    assert _searchable(repo, tenant, document) == set()


# ── the undo of a failed publication decides while the record is held ─────
#
# The seventh re-check (Part 1): an undo put back the cached version, or took
# the document out, whatever had been recorded meanwhile. It now decides from
# the versions recorded for the document, read while no record or mark of it
# can be written (``while_index_record_held``), and writes nothing here.


def _recorded_versions(repo, tenant: str, document) -> frozenset[str]:
    return frozenset(str(c.version_id) for c in repo.list_document_chunks(
        tenant_id=tenant, library_id="docs", document_id=document.id))


def test_the_held_record_answers_what_is_recorded_and_writes_nothing(recorded):
    repo, tenant, document = recorded
    before = _searchable(repo, tenant, document)
    versions = _recorded_versions(repo, tenant, document)
    assert len(versions) == 1
    held = repo.while_index_record_held(tenant_id=tenant, library_id="docs", document_id=document.id,
                                        act=lambda held: held)
    assert held.versions == versions and held.chunk_ids == before and held.publications == {""}
    assert held.sequences == {0} and held.sequence == 0  # recorded with no place in the order
    assert repo.while_index_record_held(tenant_id=tenant, library_id="elsewhere", document_id=document.id,
                                        act=lambda held: held) == ((frozenset(),) * 4)
    assert _searchable(repo, tenant, document) == before


def test_a_record_waits_while_an_undo_decides(recorded, tmp_path):
    """A publication's record (another thread's) written while the undo
    decides waits, and lands whole after: the undo's decision never stands
    on a record that changed under it."""
    repo, tenant, document = recorded
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating keys every year")
    landed: list[BaseException | None] = []

    def publish() -> None:
        with tests_own():
            try:
                _record(repo, tenant, document, version, chunks)
            except BaseException as exc:  # noqa: BLE001 - said to the test below
                landed.append(exc)
            else:
                landed.append(None)

    writer = threading.Thread(target=publish, name="record-while-held")

    def decide(held):
        writer.start()
        writer.join(timeout=0.5)
        assert writer.is_alive(), "a record was written while the undo decided"
        return held

    before = _recorded_versions(repo, tenant, document)
    assert repo.while_index_record_held(tenant_id=tenant, library_id="docs", document_id=document.id,
                                        act=decide).versions == before
    writer.join(timeout=30)
    assert landed == [None]
    assert _recorded_versions(repo, tenant, document) == {str(version.id)}


def test_a_decision_that_fails_leaves_the_record_free(recorded):
    repo, tenant, document = recorded

    def unreadable(held):
        raise RuntimeError("knowledge store unavailable")

    with pytest.raises(RuntimeError):
        repo.while_index_record_held(tenant_id=tenant, library_id="docs", document_id=document.id,
                                     act=unreadable)
    if repo.backend_name == "sqlite":  # no transaction left on the kept connection
        assert not repo._conn.in_transaction
    with _held(repo, tenant, document):
        assert repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id, library_id="docs",
                                              still_searchable=lambda ids: set()) >= 1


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


def _recorded_without_asking(source: str) -> list[int]:
    """Lines of *source* that record a publication's chunks with no reader of
    what the library holds (``record_indexed_version`` without
    ``still_published=``)."""
    return [node.lineno for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "record_indexed_version"
            and "still_published" not in {keyword.arg for keyword in node.keywords}]


def test_no_product_code_records_a_publication_without_asking_the_library():
    """Every product record of a publication's chunks is written only while
    the library holds them (the sixth re-check: one written after the
    library's delete was left behind)."""
    found = []
    for base in PRODUCT_DIRS:
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "record_indexed_version(" in text:
                found += [f"{path.relative_to(REPO_ROOT).as_posix()}:{line}"
                          for line in _recorded_without_asking(text)]
    assert found == []


def test_negative_control_the_gate_finds_a_record_without_asking():
    assert _recorded_without_asking(
        "repo.record_indexed_version(tenant_id=t, library_id=lib, document_id=d,\n"
        "                            version_id=v, chunks=c)\n") == [1]
    assert _recorded_without_asking(
        "repo.record_indexed_version(tenant_id=t, library_id=lib, document_id=d,\n"
        "                            version_id=v, chunks=c, still_published=held)\n") == []


# ── the class: a write that asks the library is made inside the hold ──────


def test_a_write_that_asks_the_library_is_refused_outside_the_documents_hold(recorded, tmp_path):
    """A publication's record, an unindex's mark and the document's order
    decide by what the library holds: outside the document's hold they are
    refused before anything is written (``DocumentNotHeld``) -- a repair or
    a replay can no longer act on reads another process changed (the ninth
    re-check). The negative control: the same writes inside the hold go
    through."""
    from kazma_core.documents.repository import DocumentNotHeld

    repo, tenant, document = recorded
    before = _searchable(repo, tenant, document)
    version, chunks = _publication(repo, tmp_path, tenant, document, "rotating keys at once")
    with pytest.raises(DocumentNotHeld):
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=lambda ids: set(ids))
    with pytest.raises(DocumentNotHeld):
        repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id, library_id="docs",
                                       still_searchable=lambda ids: set())
    with pytest.raises(DocumentNotHeld):
        repo.next_index_sequence(tenant_id=tenant, document_id=document.id)
    assert _searchable(repo, tenant, document) == before
    with _held(repo, tenant, document):
        order = repo.next_index_sequence(tenant_id=tenant, document_id=document.id)
        repo.record_indexed_version(tenant_id=tenant, library_id="docs", document_id=document.id,
                                    version_id=version.id, chunks=chunks, still_published=lambda ids: set(ids),
                                    publication="p", index_sequence=order)
    assert _searchable(repo, tenant, document) == {c.chunk_id for c in chunks}
    with _held(repo, tenant, document):
        assert repo.next_index_sequence(tenant_id=tenant, document_id=document.id) == order + 1
        assert repo.tombstone_document_chunks(tenant_id=tenant, document_id=document.id, library_id="docs",
                                              still_searchable=lambda ids: set(), index_sequence=order + 1) >= 1
    assert repo.withdrawn_index_sequence(tenant_id=tenant, library_id="docs", document_id=document.id) == order + 1


def test_the_documents_order_passes_every_number_either_store_holds(recorded):
    """The next place in the document's order is past the document's
    counter, its own rows and the Knowledge store's highest (*floor*): an
    older copy of either store, restored, never hands out a number the other
    holds."""
    repo, tenant, document = recorded
    with _held(repo, tenant, document):
        first = repo.next_index_sequence(tenant_id=tenant, document_id=document.id)
        assert repo.next_index_sequence(tenant_id=tenant, document_id=document.id, floor=first + 40) == first + 41
        assert repo.next_index_sequence(tenant_id=tenant, document_id=document.id) == first + 42
