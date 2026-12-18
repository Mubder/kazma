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

The closure is a row of knowledge.db (the fifth re-check: one kept in the
deleting process let a second process's publication through), so every
process's publication is refused, in both orders of which process deletes;
a closure a delete left -- its process died, or its removal failed -- is
cleared once that delete is provably over, never while it may still run.
"""

from __future__ import annotations

import ast
import contextlib
import json
import logging
import multiprocessing
import os
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.ingestion import DocumentIngestionError
from kazma_core.documents.models import DocumentId
from kazma_core.stores import knowledge as kb_module
from kazma_core.stores import knowledge_index, knowledge_ingest, knowledge_lifecycle
from kazma_core.stores.knowledge import KnowledgeLibraryGone, KnowledgeStore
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


def _delete_with_the_second_published(lib, monkeypatch, order: str, publish=_publish) -> tuple[dict, str]:
    """Delete "docs" with the second document published (by *publish*: in
    this process, or in another) before the delete reads the library's
    documents, or right after its last read of them -- the library's, then
    what the Documents store still lists there (``_with_records_left``)."""
    published: dict[str, str] = {}
    if order == "published_before_the_read":
        published["code"] = publish(lib, lib.second)
    else:
        real = knowledge_lifecycle._with_records_left

        def read(*args, **kwargs):
            found = real(*args, **kwargs)
            published["code"] = publish(lib, lib.second)
            return found

        monkeypatch.setattr(knowledge_lifecycle, "_with_records_left", read)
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
    assert library.store.library_closures() == []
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
    assert library.store.library_closures() == []
    assert _publish(library, library.second) == "indexed"
    assert _recorded(library, library.second) == ("docs",)


# ── another Kazma process on the same files ──────────────────────────────
#
# The fifth outside re-check (Part 1, "Closure"): the closure was held in
# the deleting process only. A second Python process on the same SQLite
# files, the delete paused after its read, indexed a document; the delete
# then removed the library and left the document's Documents record behind.


def _spawn(target, *args) -> multiprocessing.Process:
    process = multiprocessing.get_context("spawn").Process(target=target, args=args)
    process.start()
    return process


def _join(process) -> int:
    process.join(timeout=120)
    if process.is_alive():
        process.kill()
        process.join(10)
        pytest.fail("the other process did not finish")
    code = process.exitcode
    process.close()  # drop the handle: its pid is gone for good
    return code


def _wait_for(marker: Path, process) -> None:
    deadline = time.monotonic() + 120
    while not marker.exists():
        if not process.is_alive() or time.monotonic() > deadline:
            pytest.fail(f"the other process never reached its pause (exit {process.exitcode})")
        time.sleep(0.05)


def _pause(marker: str, gate: str) -> None:
    """In the other process: say it is paused, then wait to be let go."""
    Path(marker).write_text("paused", encoding="utf-8")
    deadline = time.monotonic() + 120
    while not Path(gate).exists():
        if time.monotonic() > deadline:
            os._exit(9)
        time.sleep(0.05)


@contextlib.contextmanager
def _other_process(db: str, root: str):
    """The other process's own Knowledge store and Documents service on the
    same files, its library delete wired to them as the fixture wires this
    one's; yields ``(store, svc, patch)``."""
    store = KnowledgeStore(db)
    svc = _service(Path(root), "sqlite", store)
    adapter = svc.knowledge_adapter
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(kb_module, "get_knowledge_store", lambda: store)
        patch.setattr(knowledge_index, "get_knowledge_index", lambda: adapter.index)
        patch.setattr(crawl_jobs, "active_for_library", lambda *a: [])
        patch.setattr(crawl_jobs, "forget_library", lambda *a, **kw: 0)
        patch.setattr(knowledge_ingest, "clear_fetched_pages", lambda *a: True)
        patch.setattr(adapter.index, "clear_vectors", lambda *a: True)
        patch.setattr(ingestion, "get_ingestion_service", lambda: svc)
        try:
            yield store, svc, patch
        finally:
            svc.close()
            store.close()


def _publishes(db: str, root: str, tenant: str, document: str, result: str) -> None:
    """The other process indexes *document* into "docs" as alice's request."""
    with _other_process(db, root) as (_store, svc, _patch), in_space(tenant, "alice"):
        try:
            svc.index_document(tenant_id=tenant, actor_id="alice", document_id=document, library_id="docs")
            code = "indexed"
        except DocumentIngestionError as exc:
            code = exc.code
    Path(result).write_text(code, encoding="utf-8")


def _deletes(db: str, root: str, tenant: str, order: str, marker: str, gate: str, result: str) -> None:
    """The other process deletes "docs", paused before it closes the library
    (``published_before_the_read``) or right after it read its documents."""
    with _other_process(db, root) as (store, _svc, patch):
        if order == "published_before_the_read":
            patch.setattr(crawl_jobs, "active_for_library", lambda *a: _pause(marker, gate) or [])
        else:
            real = store.library_document_ids

            def read(*args, **kwargs):
                found = real(*args, **kwargs)
                _pause(marker, gate)
                return found

            patch.setattr(store, "library_document_ids", read)
        with in_space(tenant, "alice"):
            outcome = knowledge_lifecycle.delete_library("docs")
    Path(result).write_text(json.dumps(outcome), encoding="utf-8")


def _publish_elsewhere(tmp_path: Path):
    """A publish (``_delete_with_the_second_published``) made by another process."""
    def publish(lib, document) -> str:
        result = tmp_path / f"published-{uuid.uuid4().hex[:8]}"
        child = _spawn(_publishes, str(lib.store.path), str(lib.svc.storage.root), lib.tenant,
                       str(document.document_id), str(result))
        assert _join(child) == 0, "the publishing process failed"
        return result.read_text(encoding="utf-8")
    return publish


def _deleted_elsewhere(lib, tmp_path: Path, order: str) -> tuple[dict, str]:
    """Another process deletes "docs"; this one publishes the second document
    while that delete is paused before closing the library or after its read."""
    marker, gate, result = tmp_path / "paused", tmp_path / "go", tmp_path / "outcome.json"
    child = _spawn(_deletes, str(lib.store.path), str(lib.svc.storage.root), lib.tenant, order,
                   str(marker), str(gate), str(result))
    try:
        _wait_for(marker, child)
        code = _publish(lib, lib.second)
    finally:
        gate.write_text("go", encoding="utf-8")
        exited = _join(child)
    assert exited == 0, "the deleting process failed"
    return json.loads(result.read_text(encoding="utf-8")), code


def _nothing_left_behind(lib, outcome: dict, code: str, order: str) -> None:
    assert outcome["deleted"] is True and outcome["complete"]
    assert lib.store.library_generation("docs") is None
    assert lib.store.library_closures() == []
    assert _recorded(lib, lib.second) == (), "recorded in a library that no longer exists"
    assert _recorded(lib, lib.first) == ()
    if order == "published_before_the_read":
        assert code == "indexed" and outcome["documents"] == 2  # in what it read: unindexed with it
    else:
        assert code == "library_not_found" and outcome["documents"] == 1  # refused, nothing written


@pytest.mark.parametrize("order", ORDERS)
def test_a_document_another_process_publishes_while_the_library_is_deleted_is_never_left_recorded(
        library, monkeypatch, tmp_path, order):
    outcome, code = _delete_with_the_second_published(library, monkeypatch, order,
                                                      publish=_publish_elsewhere(tmp_path))
    _nothing_left_behind(library, outcome, code, order)


@pytest.mark.parametrize("order", ORDERS)
def test_a_document_published_while_another_process_deletes_the_library_is_never_left_recorded(
        library, tmp_path, order):
    outcome, code = _deleted_elsewhere(library, tmp_path, order)
    _nothing_left_behind(library, outcome, code, order)


def test_control_without_the_closure_a_document_another_process_publishes_is_left_recorded(
        library, monkeypatch, tmp_path):
    """Negative control: the delete that does not close the library (as
    before 136ec6a81). The other process's document is indexed after the
    read, its chunks go with the library, and its record is left behind --
    the leak the tests above would catch."""
    monkeypatch.setattr(library.store, "closed_to_documents", lambda *a, **kw: contextlib.nullcontext())
    outcome, code = _delete_with_the_second_published(library, monkeypatch, "published_after_the_read",
                                                      publish=_publish_elsewhere(tmp_path))
    assert outcome["deleted"] is True and code == "indexed" and outcome["documents"] == 1
    assert library.store.library_generation("docs") is None
    assert _recorded(library, library.second) == ("docs",)


# ── a closure its delete left: cleared only once that delete is over ─────

_KILLED = 17


@pytest.fixture()
def same_install():
    """Mint the install id before another process starts, so both name the
    same install (``documents.admission.current_owner``)."""
    from kazma_core.documents import admission

    admission._process_identity.cache_clear()
    admission.current_owner()
    yield
    admission._process_identity.cache_clear()


def _closes(db: str, generation: str, marker: str, gate: str) -> None:
    """Another process closes "docs" to new documents and dies holding the
    closure: at once, or once let go (*gate*) after saying it holds it."""
    store = KnowledgeStore(db)
    closure = store.closed_to_documents("docs", generation)
    closure.__enter__()  # kept referenced: a collected generator would end the closure
    if gate:
        _pause(marker, gate)
    os._exit(_KILLED)


def _publication(repository, document, tag: str):
    return _document_ir(repository, document, f"Boiler inspection notes {tag}", tag)


def _refused(adapter, repository, document, store, tag: str) -> bool:
    result = _index(adapter, _publication(repository, document, tag))
    return result.ok is False and result.code == "library_not_found" and store.count_chunks("docs") == 0


def test_a_closure_whose_process_still_runs_is_never_cleared_and_is_once_it_died(
        at_share, tmp_path, same_install):
    repository, store, adapter, document, _limit = at_share
    marker, gate = tmp_path / "closed", tmp_path / "go"
    child = _spawn(_closes, str(store.path), store.library_generation("docs"), str(marker), str(gate))
    try:
        _wait_for(marker, child)
        opened = KnowledgeStore(str(store.path))  # a Kazma process that starts meanwhile
        try:
            assert len(opened.library_closures("docs")) == 1, "an open reopened a library whose delete runs"
        finally:
            opened.close()
        assert _refused(adapter, repository, document, store, "while-it-runs")
    finally:
        gate.write_text("go", encoding="utf-8")
        exited = _join(child)
    assert exited == _KILLED and len(store.library_closures("docs")) == 1  # it died holding it
    assert _index(adapter, _publication(repository, document, "once-it-died")).ok  # the publication clears it
    assert store.library_closures() == []


def test_a_closure_a_dead_process_left_is_cleared_at_the_next_open(at_share, same_install):
    repository, store, adapter, document, _limit = at_share
    child = _spawn(_closes, str(store.path), store.library_generation("docs"), "", "")
    assert _join(child) == _KILLED
    assert len(store.library_closures("docs")) == 1
    KnowledgeStore(str(store.path)).close()  # the next start
    assert store.library_closures() == []
    assert _index(adapter, _publication(repository, document, "after-the-open")).ok


@pytest.mark.parametrize("rule", ["kept_while_held", "control_cleared_at_every_open"])
def test_an_open_never_clears_a_closure_a_running_delete_in_this_process_holds(at_share, monkeypatch, rule):
    """The control is the rule that would clear every closure at start: a
    store opened while the delete runs reopens the library, and a document
    published after the delete read is let in."""
    repository, store, adapter, document, _limit = at_share
    if rule == "control_cleared_at_every_open":
        monkeypatch.setattr(kb_module, "_closure_left_behind", lambda token, holder: True)
    with store.closed_to_documents("docs", store.library_generation("docs")):
        KnowledgeStore(str(store.path)).close()  # another part of Kazma opens the store meanwhile
        if rule == "kept_while_held":
            assert len(store.library_closures("docs")) == 1
            assert _refused(adapter, repository, document, store, "held")
        else:
            assert store.library_closures("docs") == []
            assert _index(adapter, _publication(repository, document, "let-in")).ok
    assert _index(adapter, _publication(repository, document, "after")).ok


def test_a_closure_whose_removal_failed_is_cleared_by_the_next_publication(at_share, caplog):
    repository, store, adapter, document, _limit = at_share
    conn = store._get_conn()  # the store's own connection: its removal fails, nothing else's
    conn.execute("CREATE TEMP TRIGGER closure_kept BEFORE DELETE ON knowledge_library_closures "
                 "BEGIN SELECT RAISE(ABORT, 'disk I/O error'); END")
    with caplog.at_level(logging.WARNING, logger="kazma_core.stores.knowledge"):
        with store.closed_to_documents("docs", store.library_generation("docs")):
            pass
    conn.execute("DROP TRIGGER closure_kept")
    assert "could not be removed" in caplog.text
    assert len(store.library_closures("docs")) == 1  # left, and held by no delete here
    assert _index(adapter, _publication(repository, document, "after-a-failed-removal")).ok
    assert store.library_closures() == []


def _closure_row(store, holder: dict) -> None:
    store._get_conn().execute(
        "INSERT INTO knowledge_library_closures (token, library_id, generation, holder, since) "
        "VALUES (?, 'docs', ?, ?, '2026-12-18T00:00:00+00:00')",
        (uuid.uuid4().hex, store.library_generation("docs"), json.dumps(holder, sort_keys=True)))


@pytest.mark.parametrize("holder", ["another_host", "this_pid_another_start", "control_unchanged"])
def test_a_closure_is_cleared_only_once_its_process_is_provably_gone(at_share, holder):
    """Another host's process cannot be probed: its closure stays, and the
    library's next delete removes it. A pid that names another process
    now (the holder ended and the pid was reused) is gone. The control:
    the holder as recorded for this very process while it holds it is not
    gone -- the same record, unheld, is the removal that failed (above)."""
    from kazma_core.documents.admission import current_owner

    repository, store, adapter, document, _limit = at_share
    recorded = json.loads(current_owner())
    if holder == "another_host":
        recorded["host"] = "another-machine"
    elif holder == "this_pid_another_start":
        recorded["started"] = "1.000"
        recorded.pop("stamp", None)
    if holder == "control_unchanged":
        with store.closed_to_documents("docs", store.library_generation("docs")):
            [row] = store.library_closures("docs")
            assert json.loads(row["holder"]) == recorded
            KnowledgeStore(str(store.path)).close()
            assert _refused(adapter, repository, document, store, "self")
        return
    _closure_row(store, recorded)
    KnowledgeStore(str(store.path)).close()  # the next start
    if holder == "another_host":
        assert len(store.library_closures("docs")) == 1
        assert _refused(adapter, repository, document, store, "elsewhere")
        assert store.delete_library("docs") is True
        assert store.library_closures() == []
    else:
        assert store.library_closures() == []
        assert _index(adapter, _publication(repository, document, "reused")).ok


def test_the_delete_removes_its_closure_in_the_transaction_that_removes_the_library(at_share, monkeypatch):
    """Held through every batch, gone the moment the library row's
    transaction commits -- a process killed then leaves no closure."""
    repository, store, adapter, document, _limit = at_share
    assert _index(adapter, _publication(repository, document, "to-delete")).ok
    monkeypatch.setattr(kb_module, "_DELETE_BATCH", 1)
    seen: dict[str, list] = {}

    def after(at: str) -> None:  # the two points the delete reaches with no lock held
        if at in ("delete_batch", "library_row_deleted"):
            seen.setdefault(at, []).append(len(store.library_closures("docs")))

    monkeypatch.setattr(kb_module, "_FAULT", after)
    generation = store.library_generation("docs")
    with store.closed_to_documents("docs", generation):
        assert store.delete_library("docs", generation) is True
        assert store.library_closures() == []  # before the block ends
    assert seen["delete_batch"] and set(seen["delete_batch"]) == {1}
    assert seen["library_row_deleted"] == [0]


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
