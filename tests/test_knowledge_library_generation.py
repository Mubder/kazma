"""A late writer, cleanup or repair touches only the library it was for.

A library deleted and made again under the same id is another generation.
Its copies outside knowledge.db -- the meaning vectors and the fetched
pages -- carry no generation in their names, so a repair that decided "no
library, drop the collection" and then dropped it after a new library had
written into it erased the new library's vectors or its whole folder; a
removal acknowledged late cleared a newer delete's debt; a fetched copy
that could not be unlinked was taken for a delete in flight and its debt
cleared with the file still there; a page fetched for a deleted library
made it again, or landed in its successor; and a single-page add whose
address redirected took a page out of the library made again meanwhile.

Now every write of a copy happens under the library's copies lock while
the library is still the generation it was admitted for, every removal
removes only what the library existing at that moment does not hold, an
owed removal is cleared only by the removal it names, and a page add's
generation is the one its library had when it was admitted.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from kazma_core.stores import knowledge_index as ki
from kazma_core.stores import knowledge_ingest, knowledge_lifecycle
from kazma_core.web_acquire import dns_worker

from tests.test_knowledge_every_copy import PAGE, URL, _add_page, _client, _folder, fresh_sweep, kb  # noqa: F401
from tests.test_knowledge_sessions_interleave import no_owner
from tests.test_knowledge_document_admission import _document_ir, _index, at_share  # noqa: F401
from tests.test_knowledge_meaning_search import _Client

NEW_PAGE = PAGE.replace("Zephyrine", "Hyacinth")


def _age_every_debt(kb, hours: float = 2.0) -> None:
    """The debts as a pass long after they were recorded sees them."""
    then = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    kb.store._get_conn().execute("UPDATE knowledge_removals_due SET since = ?", (then,))


# ── a repair that removes while a library is made again ──────────────────


@pytest.mark.parametrize("copy", ["vectors", "fetched_pages"])
def test_a_repair_never_removes_what_a_library_made_again_meanwhile_holds(kb, monkeypatch, copy):
    _add_page(kb)
    held = PermissionError("a file in the folder is open in another program")
    with monkeypatch.context() as failing:  # the delete leaves the copy, owed
        if copy == "vectors":
            failing.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(held))
        else:
            failing.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(held))
        assert knowledge_lifecycle.delete_library("docs")["pending"] == [copy]

    # The repair pauses right after it read which library exists (none):
    # its removal is decided, and not yet done.
    gate = {"seen": threading.Event(), "go": threading.Event()}
    real_generation = kb.store.library_generation

    def generation(library_id):
        found = real_generation(library_id)
        if threading.current_thread().name == "repair" and not gate["seen"].is_set():
            gate["seen"].set()
            assert gate["go"].wait(10), "the test never let the repair go on"
        return found

    monkeypatch.setattr(kb.store, "library_generation", generation)
    errors: list[BaseException] = []

    def run(name, target):
        def body():
            try:
                target()
            except BaseException as exc:  # noqa: BLE001 -- said by the test below
                errors.append(exc)
        thread = threading.Thread(target=body, name=name, daemon=True)
        thread.start()
        return thread

    repair = run("repair", lambda: knowledge_lifecycle.finish_owed_removals(kb.index))
    try:
        assert gate["seen"].wait(10), "the repair never reached its removal"
        # The removal is decided; the library is made again and a page added.
        adding = run("adding", lambda: _add_page(kb, url=URL + "/new", text=NEW_PAGE))
        deadline = time.monotonic() + 10
        while kb.store.count_chunks("docs") == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        adding.join(0.5)  # done, or waiting for the removal to finish
    finally:
        gate["go"].set()
    repair.join(10)
    adding.join(10)
    assert not errors, errors
    assert not repair.is_alive() and not adding.is_alive()

    assert kb.store.fts_search("hyacinth", "docs")
    if copy == "vectors":
        rows = _client().collections.get("kazma_kb_docs")
        assert rows is not None and rows.rows, "the new library's vectors were removed"
        assert kb.index.search_sync("hyacinth gateway", "docs")
    else:
        kept = knowledge_ingest._provenance_file("docs", URL + "/new")
        assert kept.exists(), "the new library's fetched page was removed"
    assert kb.store.removals_owed() == []


# ── a removal decided, then a library made again on the same thread ──────
#
# The copies lock is reentrant: a remover that read "no library" (or which
# pages the library holds) could reach a writer on its own thread -- a hook,
# a callback, a nested publication -- and then remove what that writer had
# just written (recheck 2, N1 and K1). Each removal's last check and the
# removal are now one step (``CopiesHeld.removing``): a writer reached while
# the check reads is seen and calls the removal off, and one reached after
# it, while the removal runs, is refused before it writes (recheck 3).


def _left_by_its_delete(kb, monkeypatch, copy: str) -> None:
    """A library whose delete could not remove *copy*: it stays, owed."""
    _add_page(kb)
    held = PermissionError("a file in the folder is open in another program")
    with monkeypatch.context() as failing:
        if copy == "vectors":
            failing.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(held))
        else:
            failing.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(held))
        assert knowledge_lifecycle.delete_library("docs")["pending"] == [copy]


def _kept_by_the_library_made_again(kb, copy: str) -> None:
    """The library made again keeps its words, vectors and fetched page; the
    old library's copy went (only what the new one does not hold)."""
    assert kb.store.fts_search("hyacinth", "docs") and kb.index.search_sync("hyacinth gateway", "docs")
    rows = _client().collections["kazma_kb_docs"].rows
    assert rows, "the new library's vectors were dropped"
    assert knowledge_ingest._provenance_file("docs", URL + "/new").exists(), "its fetched page went"
    if copy == "vectors":
        assert set(rows) == kb.store.held_chunk_ids("docs", list(rows)), "the old library's vectors stayed"
    else:
        assert not knowledge_ingest._provenance_file("docs", URL).exists(), "the old library's page stayed"
    assert kb.store.removals_owed() == []


@pytest.mark.parametrize("at_read", [1, 2, 3], ids=["read-1", "read-2", "read-3"])
@pytest.mark.parametrize("copy", ["vectors", "fetched_pages"])
def test_a_library_made_again_inside_a_removal_keeps_its_copies(kb, monkeypatch, copy, at_read):
    """A writer on the removal's own thread makes the library again and
    stores a page while the removal reads which library exists -- at its
    decision (read 1) or at its last check right before the drop (read 2;
    the old removal read a third time between the two checks of a drop).
    The read answers what it found before the writer ran (no library), as a
    callback inside the read would. The last check read ``moved`` before it
    read the generation, so a writer reached by that read was never seen,
    and the drop took the fresh folder or collection (recheck 3, K1/N1)."""
    _left_by_its_delete(kb, monkeypatch, copy)
    real_generation = kb.store.library_generation
    reads: list[str | None] = []

    def made_again_inside(library_id):
        found = real_generation(library_id)
        reads.append(found)
        if len(reads) == at_read:
            monkeypatch.setattr(kb.store, "library_generation", real_generation)
            assert found is None  # what the removal decides by: no library, the whole copy goes
            _add_page(kb, url=URL + "/new", text=NEW_PAGE)  # on this thread, inside its hold
        return found

    monkeypatch.setattr(kb.store, "library_generation", made_again_inside)
    assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 1, "owed": []}
    monkeypatch.setattr(kb.store, "library_generation", real_generation)
    if len(reads) < at_read:
        # The removal read fewer times than this: nothing was made again,
        # and the whole copy went.
        assert kb.store.library_generation("docs") is None
        assert "kazma_kb_docs" not in _client().collections and not _folder(kb).exists()
        return
    _kept_by_the_library_made_again(kb, copy)


@pytest.mark.parametrize("copy", ["vectors", "fetched_pages"])
def test_a_library_made_again_while_the_removal_runs_is_refused_before_it_writes(kb, monkeypatch, copy):
    """The other order: the writer is reached after the last check, inside
    the drop itself. It is refused before it writes anything -- no library
    row, no page, no copy -- so the drop never takes what was written; it
    could only have been written, then dropped (recheck 3, K1/N1)."""
    from kazma_core.stores.knowledge import CopiesBeingRemoved

    _left_by_its_delete(kb, monkeypatch, copy)
    refused: list[BaseException] = []

    def write_first(real):
        def removal(*args, **kwargs):
            try:
                _add_page(kb, url=URL + "/new", text=NEW_PAGE)  # on this thread, inside the drop
            except CopiesBeingRemoved as exc:
                refused.append(exc)
            return real(*args, **kwargs)
        return removal

    with monkeypatch.context() as hooked:
        if copy == "vectors":
            hooked.setattr(_Client, "delete_collection", write_first(_Client.delete_collection))
        else:
            hooked.setattr(shutil, "rmtree", write_first(shutil.rmtree))
        assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 1, "owed": []}
    assert len(refused) == 1, "the writer wrote inside the drop, and the drop took it"
    assert kb.store.library_generation("docs") is None and not kb.store.fts_search("hyacinth", "docs")
    assert "kazma_kb_docs" not in _client().collections and not _folder(kb).exists()
    # The control: the same writer once the removal is done stores its page.
    _add_page(kb, url=URL + "/new", text=NEW_PAGE)
    assert kb.store.fts_search("hyacinth", "docs") and _client().collections["kazma_kb_docs"].rows
    assert knowledge_ingest._provenance_file("docs", URL + "/new").exists()


@pytest.mark.parametrize("copy", ["vectors", "fetched_pages"])
def test_negative_control_a_removal_with_nothing_made_again_removes_the_whole_copy(kb, monkeypatch, copy):
    _left_by_its_delete(kb, monkeypatch, copy)
    assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 1, "owed": []}
    assert "kazma_kb_docs" not in _client().collections and not _folder(kb).exists()


def test_a_page_written_inside_a_sweep_of_the_same_library_is_kept(kb, monkeypatch):
    """The same generation: the sweep read which pages the library holds,
    and a page written on its thread after that is not among them."""
    _add_page(kb)
    kb.store.owe_removal("docs", "fetched_pages", kb.store.library_generation("docs"))
    real_urls = kb.store.web_page_urls

    def written_after_the_read(library_id):
        held = real_urls(library_id)
        monkeypatch.setattr(kb.store, "web_page_urls", real_urls)
        _add_page(kb, url=URL + "/new", text=NEW_PAGE)
        return held

    monkeypatch.setattr(kb.store, "web_page_urls", written_after_the_read)
    assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 1, "owed": []}
    assert knowledge_ingest._provenance_file("docs", URL + "/new").exists(), "the page just written went"
    assert knowledge_ingest._provenance_file("docs", URL).exists()
    assert kb.store.removals_owed() == []


# ── a delete delayed past another one ────────────────────────────────────


def _delete_paused_in(kb, monkeypatch, step: str):
    """Start a delete in its own thread, paused at the store's *step* until
    the returned event is set; returns (thread, go, outcome)."""
    paused, go, outcome = threading.Event(), threading.Event(), {}
    real = getattr(kb.store, step)

    def delayed(*args, **kwargs):
        if threading.current_thread().name == "delete-a" and not paused.is_set():
            paused.set()
            assert go.wait(10), "the test never let delete A go on"
        return real(*args, **kwargs)

    monkeypatch.setattr(kb.store, step, delayed)
    thread = threading.Thread(target=lambda: outcome.update(knowledge_lifecycle.delete_library("docs")),
                              name="delete-a", daemon=True)
    thread.start()
    assert paused.wait(10), "delete A never reached its rows"
    return thread, go, outcome


@pytest.mark.parametrize("step", ["delete_library", "library_document_ids"])
def test_a_delayed_delete_never_erases_the_library_made_again_after_it(kb, monkeypatch, step):
    """Delete A read the library and paused; delete B finished and a library
    was made again under the id with its own page. A, let go, removed the
    new library's row, words, vectors and fetched pages by its id (X1)."""
    from kazma_core.web_acquire import crawl_jobs

    _add_page(kb)
    thread, go, outcome = _delete_paused_in(kb, monkeypatch, step)
    try:
        assert knowledge_lifecycle.delete_library("docs")["complete"]  # delete B
        _add_page(kb, url=URL + "/new", text=NEW_PAGE)
        made = kb.store.library_generation("docs")
        crawl = crawl_jobs.start("docs", "https://docs.example.test/", dict(
            mode="local_only", robots=False, max_pages=1, scope="tree", delay_ms=0))
        crawl.update(lambda row: row.update(generation=made))  # the crawl of the new library
        crawl.finish("completed")
    finally:
        go.set()
    thread.join(10)
    assert not thread.is_alive() and outcome, "delete A did not finish"
    assert outcome["deleted"] is False and outcome["complete"]  # B deleted A's library
    assert kb.store.library_generation("docs") == made
    assert kb.store.fts_search("hyacinth", "docs"), "the new library's words were deleted"
    assert _client().collections["kazma_kb_docs"].rows, "the new library's vectors were dropped"
    assert knowledge_ingest._provenance_file("docs", URL + "/new").exists(), "its fetched page went"
    assert crawl_jobs.inspect_jobs(crawl.job_id) is not None, "its finished crawl left the journal"
    assert kb.store.removals_owed() == []


def test_negative_control_a_delayed_delete_with_nothing_in_the_way_deletes_everything(kb, monkeypatch):
    from kazma_core.web_acquire import crawl_jobs

    _add_page(kb)
    crawl = crawl_jobs.start("docs", "https://docs.example.test/", dict(
        mode="local_only", robots=False, max_pages=1, scope="tree", delay_ms=0))
    crawl.update(lambda row: row.update(generation=kb.store.library_generation("docs")))
    crawl.finish("completed")
    thread, go, outcome = _delete_paused_in(kb, monkeypatch, "delete_library")
    go.set()
    thread.join(10)
    assert outcome["deleted"] is True and outcome["complete"] and outcome["crawl_jobs_removed"] == 1
    assert kb.store.library_generation("docs") is None and not kb.store.fts_search("zephyrine", "docs")
    assert "kazma_kb_docs" not in _client().collections and not _folder(kb).exists()
    assert crawl_jobs.inspect_jobs(crawl.job_id) is None
    assert kb.store.removals_owed() == []


# ── a delete paused in its Documents handoff ─────────────────────────────
#
# The generation was checked before each document's lookup, and the unindex
# then wrote by the library's id: a delete paused in the lookup (or in the
# unindex's own checks), the library deleted and made again with the same
# document indexed into it meanwhile, took the new library's chunks out
# (recheck 3, X1). The generation now goes to where the unindex writes.


class _Platform:
    """The Documents platform as a library delete reaches it
    (``DocumentIngestionService``): a refusal raises."""

    def __init__(self, adapter) -> None:
        self.repository = adapter.repository
        self._adapter = adapter

    def unindex_document(self, **kwargs):
        from kazma_core.documents.ingestion import DocumentIngestionService

        return DocumentIngestionService._result_payload(self._adapter.unindex_document(**kwargs))

    def indexed_document_ids(self, **kwargs):
        """What the Documents store still lists in the library (the delete
        finishes those too: ``knowledge_lifecycle._with_records_left``)."""
        from kazma_core.documents.ingestion import DocumentIngestionService

        return DocumentIngestionService.indexed_document_ids(self, **kwargs)


@pytest.fixture()
def library_of_documents(at_share, monkeypatch):
    """Library "docs" of space tenant-a holding one document, deleted
    through the lifecycle with the Documents platform above."""
    from kazma_core.documents import ingestion
    from kazma_core.spaces import scope
    from kazma_core.stores import knowledge as kb_module
    from kazma_core.tenant_context import reset_current_tenant_id, set_current_tenant_id
    from kazma_core.web_acquire import crawl_jobs

    repository, store, adapter, document, _limit = at_share
    assert _index(adapter, _document_ir(repository, document, "Old publication", "v1")).ok
    monkeypatch.setattr(scope, "spaces_enforced", lambda: False)
    monkeypatch.setattr(kb_module, "get_knowledge_store", lambda: store)
    monkeypatch.setattr(ki, "get_knowledge_index", lambda: adapter.index)
    monkeypatch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
    monkeypatch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
    monkeypatch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)
    monkeypatch.setattr(adapter.index, "clear_vectors", lambda *a: True)
    monkeypatch.setattr(ingestion, "get_ingestion_service", lambda: _Platform(adapter))
    token = set_current_tenant_id("tenant-a")
    try:
        yield repository, store, adapter, document
    finally:
        reset_current_tenant_id(token)


@pytest.mark.parametrize("pause", ["documents_lookup", "unindex_access_check"])
def test_a_delete_paused_in_its_documents_handoff_never_unindexes_the_library_made_again(
        library_of_documents, monkeypatch, pause):
    """Delete B, the library made again and a version indexed into it, run
    inside delete A's pause -- on this thread, as another process would
    with no lock across processes (``no_owner``): with the document's hold,
    it waits for A's unindex (``test_knowledge_late_document_record``). The
    generation fences hold either way."""
    no_owner(monkeypatch)
    repository, store, adapter, document = library_of_documents
    step = {"documents_lookup": "get_document", "unindex_access_check": "has_access"}[pause]
    real = getattr(repository, step)
    made: dict[str, str | None] = {}

    def meanwhile(*args, **kwargs):
        monkeypatch.setattr(repository, step, real)
        # Delete B, the library made again, the same document indexed into it.
        assert knowledge_lifecycle.delete_library("docs")["deleted"]
        store.create_library("docs", "Replacement")
        assert _index(adapter, _document_ir(repository, document, "Hyacinth publication", "v2")).ok
        made["generation"] = store.library_generation("docs")
        return real(*args, **kwargs)

    monkeypatch.setattr(repository, step, meanwhile)
    outcome = knowledge_lifecycle.delete_library("docs")  # delete A, paused at *step*
    assert made, "delete A never reached the pause"
    assert outcome["deleted"] is False and outcome["complete"]
    assert store.library_generation("docs") == made["generation"]
    assert store.fts_search("hyacinth", "docs"), "the new library's document was unindexed"
    assert "docs" in repository.list_indexed_libraries(tenant_id="tenant-a", document_id=document.id)


def test_negative_control_a_delete_with_nothing_in_the_way_unindexes_its_documents(library_of_documents):
    repository, store, _adapter, document = library_of_documents
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["deleted"] is True and outcome["documents"] == 1 and outcome["complete"]
    assert store.library_generation("docs") is None and not store.fts_search("publication", "docs")
    assert repository.list_indexed_libraries(tenant_id="tenant-a", document_id=document.id) == ()


# ── the Documents record goes with the Knowledge write, as one decision ──
#
# The unindex took the document out of the library it read, then marked the
# documents store's record of it there by the library's id alone: the
# library deleted and made again between the two writes, with the same
# document indexed into it, kept the new chunks searchable while the
# documents store recorded the document in no library (recheck 4, X1) -- and
# the restore reconcile acts on that record. The record now goes only where
# no publication made since holds the document, read in the transaction
# that writes it. Either order of the race, and a document put back into the
# same library, leave both stores saying the same.


def _what_each_store_says(repository, store, document) -> tuple[set[str], set[str]]:
    """The document's chunks library "docs" holds searchable, and those the
    documents store records as searchable there, both as document chunk ids."""
    held: set[str] = set()
    if store.library_generation("docs") is not None:
        held = {str(row["id"]).removeprefix("docs:") for row in store.get_document_chunks(
            tenant_id="tenant-a", library_id="docs", document_id=str(document.id))}
    recorded = {chunk.id for chunk in repository.list_document_chunks(
        tenant_id="tenant-a", library_id="docs", document_id=document.id)}
    return held, recorded


def _pause(monkeypatch, repository, adapter, order: str, meanwhile) -> None:
    """Run *meanwhile* once, inside the next unindex: before its Knowledge
    write (in its access check) or after it (before the documents store's
    record is written)."""
    if order == "before_knowledge_write":
        real = repository.has_access

        def paused(*args, **kwargs):
            monkeypatch.setattr(repository, "has_access", real)
            meanwhile()
            return real(*args, **kwargs)

        monkeypatch.setattr(repository, "has_access", paused)
        return
    real_unindex = adapter.index.unindex_document

    def after_write(*args, **kwargs):
        taken_out = real_unindex(*args, **kwargs)
        monkeypatch.setattr(adapter.index, "unindex_document", real_unindex)
        meanwhile()
        return taken_out

    monkeypatch.setattr(adapter.index, "unindex_document", after_write)


ORDERS = ["before_knowledge_write", "after_knowledge_write"]


@pytest.mark.parametrize("again", ["new_version", "same_version"])
@pytest.mark.parametrize("order", ORDERS)
def test_a_library_made_again_with_the_document_keeps_it_in_both_stores(
        library_of_documents, monkeypatch, order, again):
    """Run inside delete A's unindex on this thread, as another process would
    with no lock across processes (``no_owner``; with the hold it waits)."""
    no_owner(monkeypatch)
    repository, store, adapter, document = library_of_documents
    current = _document_ir(repository, document, "Hyacinth publication", "v-read")
    assert _index(adapter, current).ok  # the version the delete reads
    made: dict[str, str | None] = {}

    def meanwhile():
        # Delete B, the library made again, the document indexed into it.
        assert knowledge_lifecycle.delete_library("docs")["deleted"]
        store.create_library("docs", "Replacement")
        put_back = current if again == "same_version" else _document_ir(
            repository, document, "Hyacinth publication revised", "v-again")
        assert _index(adapter, put_back).ok
        made["generation"] = store.library_generation("docs")
        made["version"] = str(put_back.version_id)

    _pause(monkeypatch, repository, adapter, order, meanwhile)
    outcome = knowledge_lifecycle.delete_library("docs")  # delete A
    assert made, "delete A never reached the pause"
    assert outcome["deleted"] is False and outcome["complete"]
    assert store.library_generation("docs") == made["generation"]
    held, recorded = _what_each_store_says(repository, store, document)
    assert held, "the new library's document was unindexed"
    assert recorded == held, "the documents store's record disagrees with the library"
    assert {str(c.version_id) for c in repository.list_document_chunks(
        tenant_id="tenant-a", library_id="docs", document_id=document.id)} == {made["version"]}
    assert repository.list_indexed_libraries(tenant_id="tenant-a", document_id=document.id) == ("docs",)


@pytest.mark.parametrize("order", ORDERS)
def test_control_a_library_made_again_without_the_document_records_it_in_neither_store(
        library_of_documents, monkeypatch, order):
    """The record still goes when nothing put the document back: a delete
    that skipped it whenever the library changed would leave the documents
    store saying the new library holds it."""
    repository, store, adapter, document = library_of_documents
    made: dict[str, str | None] = {}

    def meanwhile():
        assert knowledge_lifecycle.delete_library("docs")["deleted"]
        store.create_library("docs", "Replacement")
        made["generation"] = store.library_generation("docs")

    _pause(monkeypatch, repository, adapter, order, meanwhile)
    outcome = knowledge_lifecycle.delete_library("docs")
    assert made and outcome["deleted"] is False
    assert store.library_generation("docs") == made["generation"]
    assert _what_each_store_says(repository, store, document) == (set(), set())
    assert repository.list_indexed_libraries(tenant_id="tenant-a", document_id=document.id) == ()


@pytest.mark.parametrize("again", ["new_version", "same_version"])
def test_a_document_put_back_while_it_was_taken_out_stays_in_both_stores(
        library_of_documents, monkeypatch, again):
    """The same library throughout: the document published again between
    the unindex's Knowledge write and its record keeps both. (Between them
    only with no lock across processes, ``no_owner``: with the document's
    hold the publication waits for the unindex and its record.)"""
    no_owner(monkeypatch)
    repository, store, adapter, document = library_of_documents
    current = _document_ir(repository, document, "Hyacinth publication", "v-read")
    assert _index(adapter, current).ok
    generation = store.library_generation("docs")

    def meanwhile():
        put_back = current if again == "same_version" else _document_ir(
            repository, document, "Hyacinth publication revised", "v-again")
        assert _index(adapter, put_back).ok

    _pause(monkeypatch, repository, adapter, "after_knowledge_write", meanwhile)
    result = adapter.unindex_document(tenant_id="tenant-a", actor_id="owner", library_id="docs",
                                      document_id=document.id)
    assert result.ok and store.library_generation("docs") == generation
    held, recorded = _what_each_store_says(repository, store, document)
    assert held and recorded == held


def test_control_a_document_taken_out_with_nothing_in_the_way_leaves_neither_store_holding_it(
        library_of_documents):
    repository, store, adapter, document = library_of_documents
    result = adapter.unindex_document(tenant_id="tenant-a", actor_id="owner", library_id="docs",
                                      document_id=document.id)
    assert result.ok and result.data["chunk_count"] > 0
    assert _what_each_store_says(repository, store, document) == (set(), set())


def test_a_library_made_again_within_one_clock_step_is_another_generation(kb, monkeypatch):
    """Windows' clock moves in 15.6 ms steps: a library deleted and made again
    within one had its predecessor's generation, and every fence above took
    the new library for the old one."""
    from kazma_core.stores import knowledge as kb_module

    frozen = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    clock = type("OneStep", (datetime,), {"now": staticmethod(lambda tz=None: frozen)})
    monkeypatch.setattr(kb_module, "datetime", clock)
    kb.store.create_library("docs", "Docs")
    first = kb.store.library_generation("docs")
    kb.store.delete_library("docs")
    kb.store.create_library("docs", "Docs again")
    assert kb.store.library_generation("docs") != first


# ── an acknowledgement clears only the removal it names ──────────────────


def test_a_late_acknowledgement_never_clears_a_newer_deletes_debt(kb, monkeypatch):
    _add_page(kb)
    with monkeypatch.context() as failing:
        failing.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(RuntimeError("held")))
        assert knowledge_lifecycle.delete_library("docs")["pending"] == ["vectors"]
    first = kb.store.removals_owed("docs")[0]["generation"]
    kb.store._get_conn().execute("UPDATE knowledge_removals_due SET attempts = 3, error = 'held'")
    real_done = kb.store.removal_done

    def newer_delete_first(*args, **kwargs):
        # The removal succeeded; before it is acknowledged the library is
        # made again, written into, and deleted again -- that drop fails.
        monkeypatch.setattr(kb.store, "removal_done", real_done)
        _add_page(kb)
        with monkeypatch.context() as failing:
            failing.setattr(_Client, "delete_collection",
                            lambda self, name: (_ for _ in ()).throw(RuntimeError("busy")))
            assert knowledge_lifecycle.delete_library("docs")["complete"] is False
        newer = kb.store.removals_owed("docs")
        assert [row["generation"] for row in newer] != [first]
        assert newer[0]["attempts"] == 0 and newer[0]["error"] == "", "a new delete starts its own count"
        return real_done(*args, **kwargs)

    monkeypatch.setattr(kb.store, "removal_done", newer_delete_first)
    knowledge_lifecycle.finish_owed_removals(kb.index)
    assert "kazma_kb_docs" in _client().collections
    assert [row["copy"] for row in kb.store.removals_owed("docs")] == ["vectors"], \
        "the newer delete's collection is still there, and still owed"

    # The control: the next pass removes it and clears what it removed.
    knowledge_lifecycle.finish_owed_removals(kb.index)
    assert "kazma_kb_docs" not in _client().collections and kb.store.removals_owed() == []


def test_a_delete_owes_again_what_it_could_not_remove_after_a_pass_cleared_its_debt(kb, monkeypatch):
    """A pass that runs between a delete recording its debt and removing the
    rows finds the library whole and nothing of it stale; the delete's own
    failure after that is owed again, never lost."""
    _add_page(kb)
    real_delete = kb.store.delete_library

    def pass_first(library_id, *args):
        knowledge_lifecycle.finish_owed_removals(kb.index)
        return real_delete(library_id, *args)

    monkeypatch.setattr(kb.store, "delete_library", pass_first)
    monkeypatch.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(RuntimeError("held")))
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["complete"] is False and outcome["pending"] == ["vectors"]
    assert [row["copy"] for row in kb.store.removals_owed("docs")] == ["vectors"]


def test_a_library_still_there_keeps_its_copies_when_its_own_debt_is_paid(kb):
    """A debt recorded for the library that still exists (a delete whose
    process died before its rows went) removes nothing the library holds."""
    _add_page(kb)
    made = kb.store.library_generation("docs")
    kb.store.owe_removal("docs", "fetched_pages", made)
    kb.store.owe_removal("docs", "vectors", made)
    assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 2, "owed": []}
    assert any(_folder(kb).iterdir()) and _client().collections["kazma_kb_docs"].rows
    assert kb.index.search_sync("zephyrine gateway", "docs")


# ── a fetched copy that could not be unlinked ────────────────────────────


def _deny_unlink(monkeypatch, file: Path) -> None:
    real_path, real_os = Path.unlink, os.unlink

    def path_unlink(self, *a, **k):
        if Path(self) == file:
            raise PermissionError("open in another program")
        return real_path(self, *a, **k)

    def os_unlink(path, *a, **k):
        if Path(path) == file:
            raise PermissionError("open in another program")
        return real_os(path, *a, **k)

    monkeypatch.setattr(type(file), "unlink", path_unlink)
    monkeypatch.setattr(os, "unlink", os_unlink)


def test_a_fetched_copy_that_could_not_be_deleted_stays_owed_until_it_is_gone(kb, monkeypatch):
    _add_page(kb)
    _add_page(kb, url=URL + "/moved")  # its text is held under another address now
    assert kb.index.retire_page("docs", URL, keeper=URL + "/moved")["outcome"] == "retired"
    file = knowledge_ingest._provenance_file("docs", URL)
    with monkeypatch.context() as held:
        _deny_unlink(held, file)
        knowledge_ingest._drop_provenance("docs", URL, kb.store)
        assert file.exists() and [r["copy"] for r in kb.store.removals_owed("docs")] == ["fetched_pages"]
        _age_every_debt(kb)  # long past any delete that could still be running
        ki.run_repair_sweep(time_budget_s=30)
        assert file.exists()
        assert kb.store.removals_owed("docs"), "the copy is still there: its removal is still owed"
    ki.run_repair_sweep(time_budget_s=30)
    assert not file.exists() and kb.store.removals_owed() == []


def test_a_copy_the_library_holds_again_is_never_unlinked_as_stale(kb):
    """The other side: a page stored again since its copy was owed keeps it."""
    _add_page(kb)
    kb.store.owe_removal("docs", "fetched_pages", kb.store.library_generation("docs"))
    _age_every_debt(kb)
    ki.run_repair_sweep(time_budget_s=30)
    assert knowledge_ingest._provenance_file("docs", URL).exists()
    assert kb.store.removals_owed() == []


# ── a page's old address goes only while its text is held elsewhere ─────


def test_an_old_address_stays_while_the_page_that_should_hold_its_text_is_missing(kb):
    _add_page(kb)
    answer = kb.index.retire_page("docs", URL, keeper=URL + "/moved")  # never stored there
    assert answer == {"outcome": "keeper_missing", "retired_ids": []}
    assert kb.store.list_source_urls("docs") == [URL] and kb.store.fts_search("zephyrine", "docs")
    # The control: once the library holds the keeper, the old address goes.
    _add_page(kb, url=URL + "/moved")
    assert kb.index.retire_page("docs", URL, keeper=URL + "/moved")["outcome"] == "retired"
    assert kb.store.list_source_urls("docs") == [URL + "/moved"]


# ── a page add keeps to the library it was admitted for ─────────────────


@pytest.fixture()
def offline(monkeypatch):
    monkeypatch.setattr(dns_worker, "validate_public_url", AsyncMock(return_value=()))
    token = knowledge_ingest._OBSERVED_URL.set(None)
    yield
    knowledge_ingest._OBSERVED_URL.reset(token)


def _fetch(monkeypatch, *, during=None, lands_on: str | None = None, text: str = PAGE) -> None:
    async def fetched(url, **kwargs):
        if during is not None:
            await asyncio.to_thread(during)
        knowledge_ingest._OBSERVED_URL.set(lands_on)
        return text, "ok", ""

    monkeypatch.setattr(knowledge_ingest, "_extract_page", fetched)


@pytest.mark.parametrize("made_again", [False, True], ids=["deleted", "made-again"])
async def test_a_page_fetched_while_its_library_is_deleted_lands_nowhere(kb, monkeypatch, offline, made_again):
    _add_page(kb)

    def delete_during_the_fetch():
        knowledge_lifecycle.delete_library("docs")
        if made_again:
            kb.store.create_library("docs", "Docs again")

    _fetch(monkeypatch, during=delete_during_the_fetch, text=PAGE + "\nOutdatedpayload came late.\n")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 0 and result.pages_failed == 1
    assert any("deleted" in error for error in result.errors), result.errors
    if made_again:
        assert kb.store.count_chunks("docs") == 0 and not kb.store.fts_search("outdatedpayload", "docs")
        assert not _folder(kb).exists() or not any(_folder(kb).iterdir())
    else:
        assert kb.store.get_library("docs") is None, "the add made the deleted library again"
        assert not _folder(kb).exists()


async def test_an_add_with_nothing_in_the_way_stores_its_page(kb, monkeypatch, offline):
    """The control: the same add, its library left alone, is stored."""
    _add_page(kb)
    _fetch(monkeypatch, text=PAGE + "\nOutdatedpayload came late.\n")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 1 and kb.store.fts_search("outdatedpayload", "docs")


async def test_a_late_redirect_cleanup_never_takes_a_page_from_a_library_made_again(kb, monkeypatch, offline):
    _add_page(kb)  # the library holds the page at its old address
    _fetch(monkeypatch, lands_on=URL + "/moved")
    real_store = knowledge_ingest._store_page

    def stored_then_made_again(*args, **kwargs):
        out = real_store(*args, **kwargs)
        monkeypatch.setattr(knowledge_ingest, "_store_page", real_store)
        assert knowledge_lifecycle.delete_library("docs")["complete"]
        _add_page(kb, url=URL, text=PAGE.replace("Zephyrine", "Larkspur"))  # the new library's own page
        return out

    monkeypatch.setattr(knowledge_ingest, "_store_page", stored_then_made_again)
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert kb.store.fts_search("larkspur", "docs"), "the new library's page was taken out"
    assert kb.store.list_source_urls("docs") == [URL]
    assert knowledge_ingest._provenance_file("docs", URL).exists()
    assert result.pages_fetched == 0 and any("deleted" in error for error in result.errors), result.errors


async def test_a_redirect_with_nothing_in_the_way_retires_the_old_address(kb, monkeypatch, offline):
    """The control: the old address's text leaves once the page is held where it landed."""
    _add_page(kb)
    _fetch(monkeypatch, lands_on=URL + "/moved")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 1 and not result.errors
    assert kb.store.list_source_urls("docs") == [URL + "/moved"]
    assert not knowledge_ingest._provenance_file("docs", URL).exists()
