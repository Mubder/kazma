"""Deleting a Knowledge library removes every copy, or says which one is left.

A library's meaning vectors (its Chroma collection) and its fetched pages
(``knowledge_provenance/<library>``) live outside knowledge.db. A collection
that could not be dropped, or a folder a file lock held, was logged and
forgotten: the delete answered "deleted", and nothing visited them again --
the repair pass walks the libraries that exist. Now each is owed before the
delete starts, cleared only once confirmed gone, said in the answer, and
retried by every repair pass.

A page being stored while its library was deleted wrote the folder back,
the page's whole text in it, after the delete had answered; and once the
library was made again under the same id, the stale page landed in the new
one. Now a page carries the library generation it was published into, and
its vectors and fetched copy are kept only while that generation exists.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import types

import pytest
from kazma_core import config_store
from kazma_core.memory import vector_store_global as vsg
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores import knowledge_index as ki
from kazma_core.stores import knowledge_ingest, knowledge_lifecycle
from kazma_core.stores.knowledge import KnowledgeLibraryGone

from tests._module_stubs import stub_modules
from tests.test_knowledge_meaning_search import _chromadb_stub, _Client, _Embedder

PAGE = "# Webhooks\n\nZephyrine gateway retries webhooks five times.\n\n## Tokens\n\nTokens expire after an hour.\n"
URL = "https://docs.example.test/webhooks"


@pytest.fixture(autouse=True)
def fresh_sweep(monkeypatch):
    monkeypatch.setattr(ki, "_SWEEP", {"report": None, "unavailable": False, "bad_passes": 0, "at": None})


@pytest.fixture()
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_VECTOR_PATH", str(tmp_path / "vector_memory"))
    journal = config_store.ConfigStore(str(tmp_path / "journal.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: journal)
    monkeypatch.setattr(vsg, "_CLIENTS", {})
    monkeypatch.setattr(_Client, "made", [])
    monkeypatch.setattr(_Client, "settings_seen", [])
    embedder = _Embedder()
    monkeypatch.setattr(vsg, "get_encoder", lambda model_name=None: embedder)
    ki.reset_knowledge_index()
    store = kb_module.KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(kb_module, "_knowledge_store", store)
    with stub_modules(_chromadb_stub()):
        yield types.SimpleNamespace(store=store, index=ki.get_knowledge_index(), dir=tmp_path)
    ki.reset_knowledge_index()
    store.close()
    journal.close()


def _client():
    [client] = vsg._CLIENTS.values()
    return client


def _add_page(kb, library: str = "docs", url: str = URL, text: str = PAGE) -> None:
    if kb.store.library_generation(library) is None:
        kb.store.create_library(library, library.title())
    knowledge_ingest._store_page(kb.index, library, url, text)


def _folder(kb, library: str = "docs"):
    return kb.dir / "knowledge_provenance" / library


# ── the vectors ───────────────────────────────────────────────────────────


def test_a_healthy_delete_removes_every_copy_and_owes_nothing(kb):
    """The negative control: nothing failed, nothing is owed or said."""
    _add_page(kb)
    assert "kazma_kb_docs" in _client().collections and any(_folder(kb).iterdir())
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["deleted"] and outcome["complete"] and outcome["pending"] == []
    assert "kazma_kb_docs" not in _client().collections and not _folder(kb).exists()
    assert kb.store.removals_owed() == []


def test_a_collection_that_could_not_be_dropped_is_said_and_dropped_by_the_repair_pass(kb, monkeypatch):
    _add_page(kb)
    real = _Client.delete_collection

    def locked(self, name):
        raise RuntimeError("the collection's files are held by another process")

    monkeypatch.setattr(_Client, "delete_collection", locked)
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["deleted"] and outcome["complete"] is False and outcome["pending"] == ["vectors"]
    assert "kazma_kb_docs" in _client().collections  # the copy is still there, and said
    assert not kb.store.library_exists("docs")
    assert [r["copy"] for r in kb.store.removals_owed("docs")] == ["vectors"]

    # Still held at the next pass: still owed, and readiness says so.
    report = ki.run_repair_sweep(time_budget_s=30)
    assert report["removals"]["owed"][0]["copy"] == "vectors"
    readiness = ki.vector_readiness()
    assert readiness["status"] == "degraded" and readiness["removals_owed"] == 1
    assert "kazma_kb_removals_owed 1" in ki.repair_metric_lines()

    monkeypatch.setattr(_Client, "delete_collection", real)
    report = ki.run_repair_sweep(time_budget_s=30)
    assert report["removals"] == {"finished": 1, "owed": []}
    assert "kazma_kb_docs" not in _client().collections
    assert kb.store.removals_owed() == []


def _catalog_listing(kb, name: str) -> None:
    """Chroma's catalog on disk, listing *name* (what a store that cannot be
    opened still holds)."""
    folder = kb.dir / "vector_memory"
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(folder / "chroma.sqlite3"))
    conn.execute("CREATE TABLE IF NOT EXISTS collections (id TEXT, name TEXT)")
    conn.execute("INSERT INTO collections VALUES ('c1', ?)", (name,))
    conn.commit()
    conn.close()


def test_a_store_that_cannot_open_drops_nothing_unless_nothing_is_on_disk(kb, monkeypatch):
    kb.store.create_library("docs", "Docs")
    kb.store.create_library("empty", "Empty")
    monkeypatch.setattr(vsg, "_shared_client", lambda persist_dir: (_ for _ in ()).throw(
        RuntimeError("the vector store will not open")))
    ki.reset_knowledge_index()
    _catalog_listing(kb, "kazma_kb_docs")
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["complete"] is False and outcome["pending"] == ["vectors"]
    # Its catalog does not list this one: there is nothing to remove.
    assert knowledge_lifecycle.delete_library("empty")["complete"] is True


# ── the fetched pages ─────────────────────────────────────────────────────


def test_fetched_pages_that_could_not_be_removed_are_said_and_removed_by_the_repair_pass(kb, monkeypatch):
    _add_page(kb)
    real = shutil.rmtree

    def locked(path, *a, **k):
        raise PermissionError("a file in the folder is open in another program")

    monkeypatch.setattr(shutil, "rmtree", locked)
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["complete"] is False and outcome["pending"] == ["fetched_pages"]
    assert outcome["provenance_removed"] is False and any(_folder(kb).iterdir())
    monkeypatch.setattr(shutil, "rmtree", real)
    ki.run_repair_sweep(time_budget_s=30)
    assert not _folder(kb).exists() and kb.store.removals_owed() == []


def test_a_library_made_again_keeps_its_own_pages_while_the_old_ones_go(kb, monkeypatch):
    """The other side: under the same id a new library's folder and
    collection are its own; only what it does not hold is removed."""
    _add_page(kb)
    real = shutil.rmtree
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(PermissionError("held")))
    knowledge_lifecycle.delete_library("docs")
    monkeypatch.setattr(shutil, "rmtree", real)
    old = {p.name for p in _folder(kb).iterdir()}
    new_url = "https://docs.example.test/tokens"
    _add_page(kb, url=new_url, text="# Tokens\n\nA token lasts one hour, then a new one is asked for.\n")
    ki.run_repair_sweep(time_budget_s=30)
    kept = {p.name for p in _folder(kb).iterdir()}
    assert kept == {knowledge_ingest._provenance_file("docs", new_url).name}
    assert not kept & old
    assert kb.store.removals_owed() == []
    assert kb.index.search_sync("token hour", "docs")


def test_a_library_still_there_is_left_whole_and_a_dead_deletes_debt_cleared(kb, monkeypatch):
    """A removal owed for a library that still exists is a delete in flight
    (left alone), or one whose process died before the rows went (cleared
    once old): never a reason to remove a live library's copies."""
    _add_page(kb)
    made = kb.store.library_generation("docs")
    kb.store.owe_removal("docs", "fetched_pages", made)  # a delete stopped right after this
    kb.store.owe_removal("docs", "vectors", made)
    assert knowledge_lifecycle.finish_owed_removals(kb.index, {}) == {"finished": 0, "owed": []}
    assert len(kb.store.removals_owed("docs")) == 2
    monkeypatch.setattr(knowledge_lifecycle, "_IN_FLIGHT_S", 0.0)
    assert knowledge_lifecycle.finish_owed_removals(kb.index, {})["finished"] == 2
    assert kb.store.removals_owed() == []
    assert any(_folder(kb).iterdir()) and "kazma_kb_docs" in _client().collections
    assert kb.index.search_sync("zephyrine gateway", "docs")


def test_the_page_answers_an_incomplete_delete(kb, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import kb_api

    _add_page(kb)
    monkeypatch.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(
        RuntimeError("held")))
    app = FastAPI()
    app.include_router(kb_api.create_kb_router())
    answer = TestClient(app).delete("/api/kb/libraries/docs").json()
    assert answer["ok"] is True and answer["complete"] is False and answer["pending"] == ["vectors"]


# ── a page stored while its library is deleted ───────────────────────────


def _delete_after_publication(kb, monkeypatch, *, make_again: bool):
    real = kb.index.index

    def index_then_delete(library_id, chunks, **kw):
        out = real(library_id, chunks, **kw)
        knowledge_lifecycle.delete_library(library_id)  # the delete lands here
        if make_again:
            kb.store.create_library(library_id, "Docs again")
        return out

    monkeypatch.setattr(kb.index, "index", index_then_delete)


@pytest.mark.parametrize("make_again", [False, True], ids=["deleted", "made-again"])
def test_a_page_stored_while_its_library_is_deleted_keeps_no_copy(kb, monkeypatch, make_again):
    kb.store.create_library("docs", "Docs")
    _delete_after_publication(kb, monkeypatch, make_again=make_again)
    with pytest.raises(KnowledgeLibraryGone):
        knowledge_ingest._store_page(kb.index, "docs", URL, PAGE)
    assert not _folder(kb).exists() or not any(_folder(kb).iterdir())
    if make_again:
        assert kb.store.count_chunks("docs") == 0  # nothing of the stale page in the new library
    assert kb.store.removals_owed() == []


def test_vectors_written_after_the_delete_dropped_the_collection_are_taken_out(kb, monkeypatch):
    kb.store.create_library("docs", "Docs")
    real = kb.index._write_vectors

    def delete_then_write(library_id, published, on_vectors=None):
        knowledge_lifecycle.delete_library(library_id)  # rows and collection gone first
        return real(library_id, published, on_vectors)  # the late write makes the collection again

    monkeypatch.setattr(kb.index, "_write_vectors", delete_then_write)
    with pytest.raises(KnowledgeLibraryGone):
        knowledge_ingest._store_page(kb.index, "docs", URL, PAGE)
    collection = _client().collections.get("kazma_kb_docs")
    assert collection is None or not collection.rows  # the late vectors were taken out
    assert [r["copy"] for r in kb.store.removals_owed("docs")] == ["vectors"]
    ki.run_repair_sweep(time_budget_s=30)
    assert "kazma_kb_docs" not in _client().collections and kb.store.removals_owed() == []


def test_a_page_for_a_library_made_again_is_refused_before_it_is_written(kb):
    kb.store.create_library("docs", "Docs")
    first = kb.store.library_generation("docs")
    kb.index.delete_library("docs")
    kb.store.create_library("docs", "Docs again")
    chunks = [{"library_id": "docs", "source_url": URL, "chunk_index": 0, "content": "stale",
               "content_hash": hashlib.sha256(b"stale").hexdigest()}]
    with pytest.raises(KnowledgeLibraryGone):
        kb.store.publish_page("docs", URL, chunks, generation=first)
    assert kb.store.count_chunks("docs") == 0
    kb.store.publish_page("docs", URL, chunks, generation=kb.store.library_generation("docs"))
    assert kb.store.count_chunks("docs") == 1


# ── a document taken out of a library leaves no text behind ──────────────


def test_an_unindexed_document_leaves_identifiers_and_no_text(tmp_path):
    from kazma_core.documents.models import BlockType, DocumentBlock, DocumentPage

    from tests.test_document_knowledge_phase6 import _ir, _setup, _version

    repository, store, _index, adapter, document = _setup(tmp_path)
    try:
        texts = {"v1": "rotating credentials safely", "v2": "تدوير بيانات الاعتماد بأمان"}
        for tag, text in texts.items():  # two versions: the first one is history
            version, digest = _version(repository, document, tag)
            ir = _ir(document.id, version.id, digest, [DocumentPage(1, (DocumentBlock(tag, BlockType.TEXT, text),))])
            assert adapter.index_document_ir(ir, tenant_id="tenant-a", actor_id="owner", library_id="docs").ok
        assert store._purge_due() is None
        assert adapter.unindex_document(tenant_id="tenant-a", actor_id="owner", library_id="docs",
                                        document_id=document.id).ok
        rows = store._get_conn().execute(
            "SELECT id, version_id, active, tombstoned, content, metadata_json, document_title, section_header "
            "FROM knowledge_chunks WHERE document_id = ?", (str(document.id),)).fetchall()
        assert len(rows) == 2 and len({r[1] for r in rows}) == 2  # both versions, as tombstones
        for row in rows:  # the tombstone: identifiers and flags, no text
            assert row[0] and row[1] and row[2] == 0 and row[3] == 1
            assert (row[4], row[5], row[6], row[7]) == ("", "{}", "", "")
        assert store._purge_due() is not None  # the words leave the keyword index's segments too
        store.finish_pending_purge()
        for text in texts.values():
            assert store.fts_search(text.split()[0], "docs") == []

        # The control: indexed again, the current version is whole and searchable.
        version, digest = _version(repository, document, "v3")
        ir = _ir(document.id, version.id, digest,
                 [DocumentPage(1, (DocumentBlock("v3", BlockType.TEXT, "rotating keys weekly"),))])
        assert adapter.index_document_ir(ir, tenant_id="tenant-a", actor_id="owner", library_id="docs").ok
        assert store.fts_search("rotating", "docs")
    finally:
        store.close()
