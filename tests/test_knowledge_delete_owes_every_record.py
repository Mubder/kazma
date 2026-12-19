"""A library delete that stopped part way leaves no record behind, whenever it is retried.

The eighth outside re-check (release blocker, High): a library delete took one
document's chunks out and then failed to mark its Documents record (one
refused read of the library inside the mark). The retry read only the
documents the library held searchable -- none -- removed the library and said
it was complete. The record stayed: the reconcile reported the library
missing, and once a library was made again under the same id it put the old
text into it, searchable.

Each delete now also tells the Documents platform about every document the
Documents store records as searchable in the library
(``knowledge_lifecycle._with_records_left``, ``indexed_document_ids``),
whenever the library holds or held a document's row, and removes nothing
until every record is marked. The records themselves are the debt: read
again at every retry, before or after a restart. The index reconcile, run
before the retry, finishes the mark itself (the record names the publication
the library holds only as tombstones).

Both Documents backends (the library is SQLite in both); each case has its
control: the delete as it was at de8be1213, which reproduces the re-check.
"""

from __future__ import annotations

import sqlite3
import uuid
from types import SimpleNamespace

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.models import DocumentId
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores import knowledge_index, knowledge_ingest, knowledge_lifecycle
from kazma_core.stores.knowledge import KnowledgeStore
from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
from kazma_core.web_acquire import crawl_jobs

from tests._as_request import in_space, own
from tests._knowledge_backends import documents_backend
from tests.test_document_reindex_after_restore import _hits, _library_store, _ready, _service

SECOND = b"Annual boiler pressure test procedure for the southern plant.\n"


def _wire(monkeypatch, store, svc) -> None:
    """The lifecycle's delete wired to this Knowledge store and Documents
    service, as a running Kazma is."""
    adapter = svc.knowledge_adapter
    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: adapter.index)
    monkeypatch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
    monkeypatch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
    monkeypatch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)
    monkeypatch.setattr(adapter.index, "clear_vectors", lambda *a: True)
    monkeypatch.setattr(ingestion, "get_ingestion_service", lambda: svc)


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def backend(request, monkeypatch):
    yield from documents_backend(request.param, monkeypatch, "owed")


@pytest.fixture()
def lib(tmp_path, monkeypatch, backend):
    """Library "docs" holding one document of *backend*'s Documents store, a
    second document ready; the delete wired to both."""
    tenant = backend.tenant
    store = _library_store(tmp_path / "knowledge.db", tenant)
    svc = _service(tmp_path / "content", backend.name, store)
    first = _ready(svc, tenant)
    second = _ready(svc, tenant, body=SECOND)
    with in_space(tenant, "alice"):
        svc.index_document(tenant_id=tenant, actor_id="alice", document_id=first.document_id, library_id="docs")
    _wire(monkeypatch, store, svc)
    world = SimpleNamespace(svc=svc, store=store, tenant=tenant, first=first, second=second,
                            backend=backend.name, root=tmp_path, monkeypatch=monkeypatch)
    try:
        yield world
    finally:
        world.svc.close()
        world.store.close()


def _restart(world) -> None:
    """Every store closed and opened again, as a new Kazma process would."""
    world.svc.close()
    world.store.close()
    world.store = KnowledgeStore(str(world.root / "knowledge.db"))
    world.svc = _service(world.root / "content", world.backend, world.store)
    _wire(world.monkeypatch, world.store, world.svc)


def _recorded(world, document) -> tuple[str, ...]:
    return own(world.svc.repository).list_indexed_libraries(
        tenant_id=world.tenant, document_id=DocumentId(document.document_id))


def _delete(world) -> dict:
    with in_space(world.tenant, "alice"):
        return knowledge_lifecycle.delete_library("docs")


def _mark_refused_once(world, monkeypatch) -> list[str]:
    """The next Documents mark has its question to the library -- a read of
    the library's chunks, asked inside the mark's transaction -- refused once
    by a SQLite authorizer; everything else goes through."""
    repository = world.svc.knowledge_adapter.repository
    mark = repository.tombstone_document_chunks
    denied: list[str] = []

    def refused(**kwargs):
        conn = world.store._get_conn()

        def once(action, table, *rest):
            if not denied and action == sqlite3.SQLITE_READ and table == "knowledge_chunks":
                denied.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn.set_authorizer(once)
        try:
            return mark(**kwargs)
        finally:
            conn.set_authorizer(None)

    monkeypatch.setattr(repository, "tombstone_document_chunks", refused)
    return denied


def _stopped_part_way(world) -> str:
    """The first delete: the document's chunks are out, its record's mark
    refused, the delete said so and removed nothing else."""
    before = world.store.library_generation("docs")
    with pytest.MonkeyPatch.context() as patch:
        denied = _mark_refused_once(world, patch)
        with pytest.raises(knowledge_lifecycle.KnowledgeDocumentsUnavailable):
            _delete(world)
    assert denied == ["knowledge_chunks"]
    assert world.store.library_generation("docs") == before, "the library went with a record left"
    assert world.store.count_chunks("docs") == 0 and _recorded(world, world.first) == ("docs",)
    return before


def _made_again(world) -> None:
    token = set_current_tenant_id(world.tenant)
    try:
        world.store.create_library("docs", "Made again")
    finally:
        reset_current_tenant_id(token)


def _as_at_de8be1213(monkeypatch) -> None:
    """The control: the delete tells only the documents the library holds
    searchable, as before this change."""
    monkeypatch.setattr(knowledge_lifecycle, "_with_records_left", lambda service, library_id, documents, held: documents)


SCHEDULES = ["retried", "retried_after_a_restart", "reconciled_then_retried", "reconciled_after_a_restart"]


@pytest.mark.parametrize("schedule", [*SCHEDULES, "control_retried"])
def test_a_retried_delete_leaves_no_record_and_a_library_made_again_gets_none_of_the_text(lib, schedule):
    old = _stopped_part_way(lib)
    if "restart" in schedule:
        _restart(lib)
    if schedule == "control_retried":
        _as_at_de8be1213(lib.monkeypatch)
    if schedule.startswith("reconciled"):
        report = lib.svc.reconcile_index(tenant_id=lib.tenant)
        assert len(report["taken_out"]) == 1 and report["reindexed"] == [] and report["failed"] == []
        assert _recorded(lib, lib.first) == ()
    retry = _delete(lib)
    assert retry["deleted"] is True and retry["complete"] is True and retry["pending"] == []
    assert lib.store.library_generation("docs") is None
    left = _recorded(lib, lib.first)
    missing = lib.svc.reconcile_index(tenant_id=lib.tenant)["library_missing"]
    _made_again(lib)
    assert lib.store.library_generation("docs") != old
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    with in_space(lib.tenant, "alice"):
        hits = _hits(lib.svc, lib.tenant, lib.first.document_id)
    if schedule == "control_retried":
        # The re-check: complete, the record left, the old text in the new library.
        assert retry["documents"] == 0 and left == ("docs",) and len(missing) == 1
        assert len(report["reindexed"]) == 1 and hits, "the control: the removed text came back"
        return
    assert retry["documents"] == (0 if schedule.startswith("reconciled") else 1)
    assert left == () and missing == [] and report["reindexed"] == [] and report["failed"] == []
    assert hits == [] and _recorded(lib, lib.first) == () and lib.store.count_chunks("docs") == 0


@pytest.mark.parametrize("delete", ["finishes_it", "control_as_at_de8be1213"])
def test_a_delete_finishes_an_unindex_whose_mark_failed_on_its_own(lib, monkeypatch, delete):
    """Not only a delete's own stop: a document taken out of the library by
    hand whose mark failed is listed by the Documents store alone, and the
    library's delete finishes it before it removes anything."""
    with pytest.MonkeyPatch.context() as patch, in_space(lib.tenant, "alice"):
        denied = _mark_refused_once(lib, patch)
        with pytest.raises(sqlite3.DatabaseError, match="prohibited"):
            lib.svc.unindex_document(tenant_id=lib.tenant, actor_id="alice",
                                     document_id=lib.first.document_id, library_id="docs")
    assert denied == ["knowledge_chunks"] and _recorded(lib, lib.first) == ("docs",)
    if delete == "control_as_at_de8be1213":
        _as_at_de8be1213(monkeypatch)
    outcome = _delete(lib)
    assert outcome["deleted"] is True and outcome["complete"] is True
    _made_again(lib)
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    with in_space(lib.tenant, "alice"):
        hits = _hits(lib.svc, lib.tenant, lib.first.document_id)
    if delete == "control_as_at_de8be1213":
        assert _recorded(lib, lib.first) == ("docs",) and len(report["reindexed"]) == 1 and hits
        return
    assert outcome["documents"] == 1 and report["reindexed"] == [] and hits == []
    assert _recorded(lib, lib.first) == ()


def test_a_delete_that_cannot_ask_the_documents_platform_removes_nothing(lib, monkeypatch):
    """The library held a document: with the Documents platform unable to
    say what it still lists, nothing is removed and the delete says why."""
    _stopped_part_way(lib)

    def unreachable():
        raise RuntimeError("the documents metadata store is down")

    monkeypatch.setattr(ingestion, "get_ingestion_service", unreachable)
    generation = lib.store.library_generation("docs")
    with pytest.raises(knowledge_lifecycle.KnowledgeDocumentsUnavailable, match="could not be told"):
        _delete(lib)
    assert lib.store.library_generation("docs") == generation and lib.store.library_closures() == []
    assert _recorded(lib, lib.first) == ("docs",)


def test_a_library_that_never_held_a_document_never_asks_the_documents_platform(tmp_path, monkeypatch):
    """A library of web pages alone: no record can name it, so its delete
    never builds or asks the Documents platform."""
    tenant = f"web-{uuid.uuid4().hex[:10]}"
    store = _library_store(tmp_path / "web.db", tenant)
    token = set_current_tenant_id(tenant)
    try:
        store.publish_page("docs", "https://example.com/valves", [{"content": "Valve torque table", "chunk_index": 0}])
    finally:
        reset_current_tenant_id(token)

    def never():
        raise AssertionError("a library of web pages asked the Documents platform")

    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
    monkeypatch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
    monkeypatch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)
    monkeypatch.setattr(ingestion, "get_ingestion_service", never)
    index = knowledge_index.KnowledgeIndex(store=store)
    monkeypatch.setattr(index, "clear_vectors", lambda *a: True)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: index)
    try:
        with in_space(tenant, "alice"):
            outcome = knowledge_lifecycle.delete_library("docs")
        assert outcome["deleted"] is True and outcome["documents"] == 0 and outcome["complete"]
    finally:
        store.close()
