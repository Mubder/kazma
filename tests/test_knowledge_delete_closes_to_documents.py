"""A library delete closes the library to new documents before it reads them.

The delete read the documents it tells the Documents platform about, then
removed the library's rows. A document published into the library between
the two had its chunks removed with the library and its Documents record
left active: the document was listed in a library that no longer existed,
its own delete was refused (it could not be taken out of that library), and
the restore reconcile put it back into a library made again under the id.
The delete now closes the library to new documents first
(``KnowledgeStore.closed_to_documents``), then reads: a publication either
committed before and is in what the delete reads -- it is unindexed with
the others -- or comes after and is refused (``library_not_found``, nothing
written), until the rows are gone. A delete that stops leaves the library
open again.
"""

from __future__ import annotations

import ast
import uuid
from types import SimpleNamespace

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import DocumentId
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores import knowledge_index, knowledge_ingest, knowledge_lifecycle
from kazma_core.stores.knowledge import KnowledgeLibraryGone
from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
from kazma_core.web_acquire import crawl_jobs

from tests._as_request import in_space, own
from tests.test_document_reindex_after_restore import _library_store, _ready, _service
from tests.test_knowledge_document_admission import _document_ir, _index, at_share  # noqa: F401
from tests.test_static_gates import PRODUCT_DIRS, REPO_ROOT

SECOND = b"Annual boiler pressure test procedure for the southern plant.\n"
ORDERS = ["published_before_the_read", "published_after_the_read"]


@pytest.fixture()
def library(tmp_path, monkeypatch):
    """Library "docs" holding one document, a second document ready, and the
    lifecycle's delete wired to this Knowledge store and Documents service."""
    tenant = f"close-{uuid.uuid4().hex[:12]}"
    store = _library_store(tmp_path / "settings.db", tenant)
    svc = _service(tmp_path / "content", "sqlite", store)
    first = _ready(svc, tenant)
    second = _ready(svc, tenant, body=SECOND)
    with in_space(tenant, "alice"):
        svc.index_document(tenant_id=tenant, actor_id="alice", document_id=first.document_id,
                           library_id="docs")
    adapter = svc.knowledge_adapter
    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(knowledge_index, "get_knowledge_index", lambda: adapter.index)
    monkeypatch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
    monkeypatch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
    monkeypatch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)
    monkeypatch.setattr(adapter.index, "clear_vectors", lambda *a: True)
    monkeypatch.setattr(ingestion, "get_ingestion_service", lambda: svc)
    try:
        yield SimpleNamespace(svc=svc, store=store, tenant=tenant, first=first, second=second)
    finally:
        svc.close()
        store.close()


def _publish(lib, document) -> str:
    """Index *document* into "docs" as alice's request: "indexed", or the
    code it was refused with."""
    with in_space(lib.tenant, "alice"):
        try:
            lib.svc.index_document(tenant_id=lib.tenant, actor_id="alice",
                                   document_id=document.document_id, library_id="docs")
        except DocumentIngestionError as exc:
            return exc.code
    return "indexed"


def _recorded(lib, document) -> tuple[str, ...]:
    """The libraries the documents store records *document* as searchable in."""
    return own(lib.svc.repository).list_indexed_libraries(
        tenant_id=lib.tenant, document_id=DocumentId(document.document_id))


def _delete_with_the_second_published(lib, monkeypatch, order: str) -> tuple[dict, str]:
    """Delete "docs" with the second document published before the delete
    reads the library's documents, or right after it read them."""
    published: dict[str, str] = {}
    if order == "published_before_the_read":
        published["code"] = _publish(lib, lib.second)
    else:
        real = lib.store.library_document_ids

        def read(*args, **kwargs):
            found = real(*args, **kwargs)
            monkeypatch.setattr(lib.store, "library_document_ids", real)
            published["code"] = _publish(lib, lib.second)
            return found

        monkeypatch.setattr(lib.store, "library_document_ids", read)
    with in_space(lib.tenant, "alice"):
        outcome = knowledge_lifecycle.delete_library("docs")
    assert published, "the second document was never published"
    return outcome, published["code"]


@pytest.mark.parametrize("order", ORDERS)
def test_a_document_published_while_its_library_is_deleted_is_never_left_recorded_there(
        library, monkeypatch, order):
    outcome, code = _delete_with_the_second_published(library, monkeypatch, order)
    assert outcome["deleted"] is True and outcome["complete"]
    assert library.store.library_generation("docs") is None
    assert _recorded(library, library.second) == (), "recorded in a library that no longer exists"
    assert _recorded(library, library.first) == ()
    if order == "published_before_the_read":
        assert code == "indexed" and outcome["documents"] == 2  # in what it read: unindexed with it
    else:
        assert code == "library_not_found" and outcome["documents"] == 1  # refused, nothing written


@pytest.mark.parametrize("order", ORDERS)
def test_the_documents_own_delete_goes_through_after_its_library_was_deleted(
        library, monkeypatch, order):
    """Its record said a library held it, the unindex of a library that no
    longer exists was refused, and so was the document's delete."""
    _delete_with_the_second_published(library, monkeypatch, order)
    with in_space(library.tenant, "alice"):
        deleted = library.svc.delete_document(tenant_id=library.tenant, actor_id="alice",
                                              document_id=library.second.document_id)
    assert deleted["deleted"] is True
    assert own(library.svc.repository).get_document(
        tenant_id=library.tenant, document_id=DocumentId(library.second.document_id)) is None


@pytest.mark.parametrize("order", ORDERS)
def test_a_library_made_again_does_not_take_the_document_back_on_the_reconcile(
        library, monkeypatch, order):
    """The reconcile puts back what the documents store records as
    searchable: a record left behind put the document into a library made
    again under the id, though no one indexed it there."""
    _delete_with_the_second_published(library, monkeypatch, order)
    token = set_current_tenant_id(library.tenant)
    try:
        library.store.create_library("docs", "Made again")
    finally:
        reset_current_tenant_id(token)
    report = library.svc.reconcile_index(tenant_id=library.tenant)
    assert report["reindexed"] == [] and report["failed"] == []
    for document in (library.first, library.second):
        assert library.store.get_document_chunks(
            tenant_id=library.tenant, library_id="docs", document_id=str(document.document_id)) == []
        assert _recorded(library, document) == ()


def test_a_delete_that_stops_leaves_the_library_open_to_documents(library, monkeypatch):
    def unreachable(**kwargs):
        raise RuntimeError("documents store unavailable")

    monkeypatch.setattr(library.svc, "unindex_document", unreachable)
    with in_space(library.tenant, "alice"), pytest.raises(knowledge_lifecycle.KnowledgeDocumentsUnavailable):
        knowledge_lifecycle.delete_library("docs")
    assert library.store.library_generation("docs") is not None
    assert _publish(library, library.second) == "indexed"
    assert _recorded(library, library.second) == ("docs",)


# ── the closure itself ───────────────────────────────────────────────────


def test_a_closed_library_refuses_documents_until_the_last_closure_ends(at_share):
    repository, store, adapter, document, _limit = at_share
    generation = store.library_generation("docs")
    publication = _document_ir(repository, document, "Closed library text", "c1")
    with store.closed_to_documents("docs", generation):
        with store.closed_to_documents("docs", generation):  # two deletes of one library
            pass
        refused = _index(adapter, publication)
        assert refused.ok is False and refused.code == "library_not_found"
        assert store.count_chunks("docs") == 0, "a refused publication wrote"
        assert repository.list_indexed_libraries(tenant_id="tenant-a", document_id=document.id) == ()
    assert _index(adapter, publication).ok  # the closure ended: open again


def test_a_library_made_again_while_the_old_one_is_closed_is_open(at_share, monkeypatch):
    from kazma_core.spaces import scope

    repository, store, adapter, document, _limit = at_share
    monkeypatch.setattr(scope, "spaces_enforced", lambda: False)  # "docs" made again by its own id
    old = store.library_generation("docs")
    with store.closed_to_documents("docs", old):
        assert store.delete_library("docs")
        token = set_current_tenant_id("tenant-a")
        try:
            store.create_library("docs", "Made again")
        finally:
            reset_current_tenant_id(token)
        assert _index(adapter, _document_ir(repository, document, "New library text", "n1")).ok


def test_a_closure_of_a_library_no_longer_there_closes_nothing(at_share):
    repository, store, adapter, document, _limit = at_share
    with pytest.raises(KnowledgeLibraryGone):
        with store.closed_to_documents("docs", "2000-01-01T00:00:00+00:00"):
            pass
    assert _index(adapter, _document_ir(repository, document, "Open library text", "o1")).ok


# ── the class: a delete reads a library's documents only once it is closed ──


def _read_unclosed(source: str) -> list[int]:
    """Lines of *source* that read a library's documents for a delete
    (``library_document_ids``) in a function that has not closed the library
    to new documents (``closed_to_documents``) on an earlier line."""
    found = []
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        calls = [node for node in ast.walk(function)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
        closed = [c.lineno for c in calls if c.func.attr == "closed_to_documents"]
        found += [c.lineno for c in calls if c.func.attr == "library_document_ids"
                  and not any(line < c.lineno for line in closed)]
    return sorted(set(found))


def test_no_product_code_reads_a_librarys_documents_before_closing_it():
    found = []
    for base in PRODUCT_DIRS:
        for path in base.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "library_document_ids(" in text:
                found += [f"{path.relative_to(REPO_ROOT).as_posix()}:{line}"
                          for line in _read_unclosed(text)]
    assert found == []


def test_negative_control_the_gate_finds_a_read_before_the_closure():
    unclosed = ("def delete(store, lib, gen):\n"
                "    documents = store.library_document_ids(lib, generation=gen)\n"
                "    with store.closed_to_documents(lib, gen):\n"
                "        pass\n")
    assert _read_unclosed(unclosed) == [2]
    closed = ("def delete(store, lib, gen):\n"
              "    with store.closed_to_documents(lib, gen):\n"
              "        documents = store.library_document_ids(lib, generation=gen)\n")
    assert _read_unclosed(closed) == []
