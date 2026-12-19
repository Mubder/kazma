"""A Knowledge step that fails part way neither puts removed text back nor leaves its own.

The seventh outside re-check, Part 1, proved three faults with one injected
SQLite failure each (its probes are these tests, with real processes, real
stores and real keyword searches):

- **High.** A publication's record asks the library whether it still holds
  the chunks (``record_indexed_version(still_published=...)``). When that
  read failed, the undo put the cached previous version back, or took the
  document out by its id, whatever had happened meanwhile: an unindexed
  document became searchable again, a library made again under the id took
  the old text, and a newer publication of the document was erased. The
  undo now acts only on what is still the failed publication's -- the
  library made at its generation, every searchable row carrying its token --
  and only by what the Documents store records, decided while that record
  is held; a publication that wrote nothing undoes nothing
  (``DocumentKnowledgeAdapter._withdraw``,
  ``KnowledgeStore.withdraw_document_publication``).
- **Medium.** A second writer replaced a first writer's chunks that were
  never recorded; its own record failed, and its undo put the first
  writer's version back with no record. A predecessor is put back only when
  the Documents store records it.
- **Medium.** The library read of ``held_chunk_ids`` ended its snapshot with
  a ``COMMIT``; one refused left the transaction open, and every later read
  on the shared connection reused that snapshot -- a document another
  connection unindexed stayed searchable. A snapshot now ends with a
  rollback, and a connection whose rollback cannot be confirmed is closed
  and opened again (``KnowledgeStore._rollback_or_discard``).

And the same class in the unindex: its Knowledge write landed, its
Documents mark failed (the library's answer refused), and the index
reconcile published the removed text again from the record left behind. The
reconcile now finishes the mark for a version the library holds only as
taken out, by an unindex later in the document's order than the record
(``ingestion._index_repair``).

Each test has its control: the same injected failure with the undo, the
snapshot ending or the reconcile as they were at 0f8fc9a4a reproduces the
fault.

Since the ninth re-check a publication and its record (and its undo) are one
hold of the document across processes, so the other process's unindex,
delete or publication waits for them: the interleavings above -- a step of
another process between a publication's chunks and its record -- exist only
with no lock across processes (``no_owner``, both processes). They run so:
the undo's own rules still hold where the hold is missing. With the hold,
the other step waits and comes after (``..._waits_for_...``).
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from tests import test_knowledge_delete_closes_to_documents as h
from tests.test_document_reindex_after_restore import _hits
from tests.test_knowledge_delete_closes_to_documents import (  # noqa: F401 - fixtures
    at_share,
    library,
    same_install,
)
from tests.test_knowledge_late_document_record import _publishes_slowly
from tests.test_knowledge_sessions_interleave import _write_lock_free, no_owner


def _blind_undo(adapter, document, *, tenant_id, library_id, publication, previous) -> None:
    """The undo of a failed publication as it was at 0f8fc9a4a: the cached
    previous version put back, or the document taken out by its id, whatever
    happened meanwhile. The controls run it in place of the product's."""
    if previous:
        adapter.index.publish_document_version(
            tenant_id=tenant_id, library_id=library_id, document_id=str(document.document_id),
            version_id=str(previous[0]["version_id"]), source_sha256=str(previous[0]["source_sha256"]),
            chunks=previous, admit=False)
    else:
        adapter.index.unindex_document(tenant_id=tenant_id, library_id=library_id,
                                       document_id=str(document.document_id))


def _unset_authorizer(conn) -> None:
    with contextlib.suppress(sqlite3.ProgrammingError):  # a connection the store closed
        conn.set_authorizer(None)


# ── High: the record's question to the library refused once ──────────────


def _records_after_a_refused_read(db: str, root: str, tenant: str, document: str, marker: str, gate: str,
                                  result: str, undo: str, owner: str = "held") -> None:
    """The other process indexes *document* into "docs", paused before its
    record. Let go, one read of the library's generation -- the record's
    question, asked inside its transaction -- is refused by a SQLite
    authorizer; every other read and write is allowed. With no lock across
    processes unless *owner* is ``held``."""
    from kazma_core.documents.ingestion import DocumentIngestionError

    with h._other_process(db, root) as (store, svc, patch), h.in_space(tenant, "alice"):
        if owner == "no_owner":
            no_owner(patch)
        adapter = svc.knowledge_adapter
        repository = adapter.repository
        record = repository.record_indexed_version
        denied: list[str] = []

        def recording(**kwargs):
            h._pause(marker, gate)
            conn = store._get_conn()

            def once(action, table, column, *rest):
                if (not denied and action == sqlite3.SQLITE_READ and table == "knowledge_libraries"
                        and column == "created_at"):
                    denied.append(table)
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            conn.set_authorizer(once)
            try:
                return record(**kwargs)
            finally:
                _unset_authorizer(conn)

        patch.setattr(repository, "record_indexed_version", recording)
        if undo == "blind":
            patch.setattr(adapter, "_withdraw", partial(_blind_undo, adapter))
        try:
            svc.index_document(tenant_id=tenant, actor_id="alice", document_id=document, library_id="docs")
            code = "indexed"
        except DocumentIngestionError as exc:
            code = exc.code
    Path(result).write_text(f"{code} {len(denied)}", encoding="utf-8")


@pytest.mark.parametrize(("schedule", "undo"), [
    ("unindexed", "fixed"),
    ("made_again", "fixed"),
    ("newer_publication", "fixed"),
    ("unindexed", "blind"),
    ("newer_publication", "blind"),
])
def test_a_refused_verification_read_never_puts_text_back_or_erases_a_newer_publication(
        library, tmp_path, same_install, monkeypatch, schedule, undo):
    """The re-check's ``test_read_fault``. While the other process waits
    before its record, this one unindexes the document, or deletes the
    library and makes it again empty, or deletes it, makes it again and
    indexes the other process's (new) document there itself (no lock across
    processes: with one, these wait for the record and its undo)."""
    no_owner(monkeypatch)
    lib = library
    document = lib.second if schedule == "newer_publication" else lib.first
    marker, gate, result = (tmp_path / name for name in ("paused", "go", "result"))
    child = h._spawn(_records_after_a_refused_read, str(lib.store.path), str(lib.svc.storage.root), lib.tenant,
                     str(document.document_id), str(marker), str(gate), str(result), undo, "no_owner")
    try:
        h._wait_for(marker, child)
        with h.in_space(lib.tenant, "alice"):
            if schedule == "unindexed":
                lib.svc.unindex_document(tenant_id=lib.tenant, actor_id="alice",
                                         document_id=document.document_id, library_id="docs")
            else:
                before = lib.store.library_generation("docs")
                outcome = h.knowledge_lifecycle.delete_library("docs")
                assert outcome["deleted"] and outcome["complete"]
                lib.store.create_library("docs", "Made again")
                assert lib.store.library_generation("docs") != before
            assert lib.store.count_chunks("docs") == 0
            if schedule == "newer_publication":
                assert h._publish(lib, document) == "indexed"
                assert lib.store.count_chunks("docs") > 0 and h._recorded(lib, document) == ("docs",)
    finally:
        gate.write_text("go", encoding="utf-8")
        assert h._join(child) == 0, "the publishing process failed"
    answer = result.read_text(encoding="utf-8")
    assert answer == "document_index_failed 1", answer  # the read was refused once, and said
    recorded, count = h._recorded(lib, document), lib.store.count_chunks("docs")
    word = "boiler" if document is lib.second else "turbine"  # a word of the document's own text
    with h.in_space(lib.tenant, "alice"):
        hits = len(lib.svc.knowledge_adapter.index.search_document_sync(
            word, tenant_id=lib.tenant, library_id="docs", document_id=str(document.document_id)))
    if schedule == "newer_publication":
        # The newer publication -- recorded, in the library made again -- stands.
        if undo == "blind":
            assert count == 0 and recorded == ("docs",), "the control: the newer publication was erased"
        else:
            assert count > 0 and recorded == ("docs",) and hits > 0
    elif undo == "blind":
        assert count > 0 and hits > 0 and recorded == (), "the control: the removed text came back"
    else:
        assert count == 0 and hits == 0 and recorded == ()


# ── Medium: a replacement whose record fails, its predecessor never recorded ─


@pytest.mark.parametrize("case", ["unrecorded_predecessor", "recorded_predecessor", "healthy",
                                  "control_blind_undo"])
def test_a_failed_replacement_puts_back_only_a_recorded_predecessor(library, same_install, tmp_path,
                                                                     monkeypatch, case):
    """The re-check's ``test_replaced_while_pending``. Writer A (another
    process) put a document's first version into the library and waits
    before its record; writer B (here) publishes a new version of it,
    saving A's chunks as what it replaced. A is let go and finds its chunks
    replaced; then B's record fails once (its first ``document_chunks``
    insert refused). A that records without asking (the build before
    0f8fc9a4a) leaves a recorded predecessor to put back. (No lock across
    processes: with one, B waits for A's record.)"""
    no_owner(monkeypatch)
    lib = library
    doc = lib.second
    adapter = lib.svc.knowledge_adapter
    repo = adapter.repository
    marker, gate, result = (tmp_path / name for name in ("ready", "go", "result"))
    mode = "control_unchecked" if case == "recorded_predecessor" else "before_the_record"
    child = h._spawn(_publishes_slowly, str(lib.store.path), str(lib.svc.storage.root),
                     lib.tenant, str(doc.document_id), mode, str(marker), str(gate), str(result), "no_owner")

    def versions() -> set[str]:
        return {row["version_id"] for row in lib.store.get_document_chunks(
            tenant_id=lib.tenant, library_id="docs", document_id=str(doc.document_id))}

    original = repo.record_indexed_version
    first: list[str] = []
    denied: list[str] = []

    def finish_first(**kwargs):
        assert versions() == {str(newer.version_id)}
        gate.write_text("go", encoding="utf-8")
        h._wait_for(result, child)
        first.append(result.read_text(encoding="utf-8"))

        def once(action, table, *rest):
            if case != "healthy" and not denied and action == sqlite3.SQLITE_INSERT and table == "document_chunks":
                denied.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn = repo._conn
        conn.set_authorizer(once)
        try:
            return original(**kwargs)
        finally:
            _unset_authorizer(conn)

    if case == "control_blind_undo":
        monkeypatch.setattr(adapter, "_withdraw", partial(_blind_undo, adapter))
    try:
        h._wait_for(marker, child)
        assert versions() == {str(doc.version_id)} and not h._recorded(lib, doc)
        newer = h._ready(lib.svc, lib.tenant, b"New revision for the drainage pump.\n",
                         document_id=doc.document_id)
        assert newer.version_id != doc.version_id
        monkeypatch.setattr(repo, "record_indexed_version", finish_first)
        second = h._publish(lib, newer)
    finally:
        gate.write_text("go", encoding="utf-8")
        assert h._join(child) == 0, "the first writer failed"
    recorded = h._recorded(lib, doc)
    with h.in_space(lib.tenant, "alice"):
        old_hits = lib.svc.knowledge_adapter.index.search_document_sync(
            "boiler", tenant_id=lib.tenant, library_id="docs", document_id=str(doc.document_id))
    assert first == ["indexed" if case == "recorded_predecessor" else "document_index_failed"]
    if case == "healthy":
        assert second == "indexed" and not denied
        assert versions() == {str(newer.version_id)} and recorded == ("docs",) and not old_hits
        return
    assert denied == ["document_chunks"] and second == "document_index_failed"
    if case == "recorded_predecessor":
        # The committed predecessor, recorded, is what the library holds again.
        assert versions() == {str(doc.version_id)} and recorded == ("docs",) and old_hits
    elif case == "control_blind_undo":
        assert versions() == {str(doc.version_id)} and recorded == () and old_hits, \
            "the control: a version never recorded was put back"
    else:
        assert versions() == set() and recorded == () and not old_hits


# ── Medium: the snapshot read's ending refused ──────────────────────────


def _seed(at_share):
    repo, store, adapter, doc, _limit = at_share
    other = repo.create_document(tenant_id="tenant-a", owner_id="owner", title="Another")
    ids = []
    for i, current in enumerate([doc, other]):
        assert h._index(adapter, h._publication(repo, current, f"manual-{i}")).ok
        rows = store.get_document_chunks(tenant_id="tenant-a", library_id="docs", document_id=str(current.id))
        assert len(rows) == 1
        ids.append(rows[0]["id"])
    return store, adapter, doc, other, ids


def test_one_snapshot_reads_the_library_across_pages(at_share):
    """The re-check's ``test_paged_snapshot``: 501 ids are read in two pages
    of one snapshot while a peer removes the last chunk between them, and
    the snapshot is ended."""
    store, adapter, doc, other, ids = _seed(at_share)
    peer = h.KnowledgeStore(str(store.path))
    conn = store._get_conn()
    reads: list[str] = []

    def trace(sql):
        if "SELECT id FROM knowledge_chunks WHERE library_id =" in sql:
            reads.append(sql)
            if len(reads) == 2:
                peer.unindex_document(tenant_id="tenant-a", library_id="docs", document_id=str(other.id))

    try:
        generation = store.library_generation("docs")
        conn.set_trace_callback(trace)
        held = store.held_chunk_ids("docs", [ids[0], *(str(i) for i in range(499)), ids[1]],
                                    generation=generation)
        assert len(reads) == 2 and held == set(ids)
        assert not conn.in_transaction
        assert store.held_chunk_ids("docs", ids, generation=generation) == {ids[0]}
        assert store.held_chunk_ids("docs", ids, generation="another library") == set()
    finally:
        conn.set_trace_callback(None)
        peer.close()


def _commit_ending(store, conn) -> None:
    """How a snapshot read ended at 0f8fc9a4a: ``COMMIT``, nothing done
    when it raises."""
    if conn.in_transaction:
        conn.execute("COMMIT")


@pytest.mark.parametrize("refused", ["SELECT", "COMMIT", "ROLLBACK", "control_commit_ending"])
def test_a_snapshot_whose_ending_is_refused_never_keeps_reading_removed_text(at_share, monkeypatch, refused):
    """The re-check's ``test_snapshot_cleanup``. The first snapshot read
    of the vector cleanup in an unindex has one statement refused: its
    chunk read, a ``COMMIT`` (none is sent now), or its ``ROLLBACK`` (the
    store then closes the connection and opens another). Then another
    connection unindexes the other document: this store must not find it."""
    store, adapter, doc, other, ids = _seed(at_share)
    if refused == "control_commit_ending":
        monkeypatch.setattr(store, "_rollback_or_discard", partial(_commit_ending, store))
    statement = "COMMIT" if refused == "control_commit_ending" else refused
    peer = h.KnowledgeStore(str(store.path))
    conn = store._get_conn()
    began: list[int] = []
    failures: list[str] = []

    def refusal(action, arg, column, *rest):
        if began and not failures and (
                (statement in ("COMMIT", "ROLLBACK") and action == sqlite3.SQLITE_TRANSACTION and arg == statement)
                or (statement == "SELECT" and action == sqlite3.SQLITE_READ and arg == "knowledge_chunks")):
            failures.append(str(arg))
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    wrote: list[int] = []
    snapshots: list[int] = []

    def trace(sql):
        if sql.strip() == "BEGIN IMMEDIATE":  # the unindex's write
            wrote.append(1)
        elif sql.strip() == "BEGIN" and wrote and not began:
            # After the write: the mark's question to the library (inside the
            # document's hold), then the vector cleanup's, once it is free.
            snapshots.append(1)
            if len(snapshots) == 2:
                began.append(1)
                conn.set_authorizer(refusal)

    try:
        conn.set_trace_callback(trace)
        result = adapter.unindex_document(tenant_id="tenant-a", actor_id="owner", library_id="docs",
                                          document_id=doc.id)
        assert result.ok
    finally:
        _unset_authorizer(conn)
        with contextlib.suppress(sqlite3.ProgrammingError):
            conn.set_trace_callback(None)
    try:
        peer.unindex_document(tenant_id="tenant-a", library_id="docs", document_id=str(other.id))
        assert peer.count_chunks("docs") == 0
        stale = store.count_chunks("docs")
        hits = adapter.index.search_document_sync("Boiler", tenant_id="tenant-a", library_id="docs",
                                                  document_id=str(other.id))
        current = store._get_conn()
        if refused == "control_commit_ending":
            assert failures == ["COMMIT"] and current.in_transaction and stale == 1 and len(hits) == 1, \
                "the control: the refused COMMIT kept the old snapshot"
            current.execute("ROLLBACK")
            return
        # No COMMIT is sent any more; the chunk read is refused by its table.
        assert failures == {"COMMIT": [], "ROLLBACK": ["ROLLBACK"], "SELECT": ["knowledge_chunks"]}[refused]
        assert not current.in_transaction and stale == 0 and not hits
        if refused == "ROLLBACK":
            assert current is not conn, "a connection whose rollback was refused is closed, another opened"
    finally:
        peer.close()


# ── the unindex's mark refused: the reconcile finishes it ────────────────


@pytest.mark.parametrize("reconcile", ["finishes_the_mark", "control_publishes_again"])
def test_an_unindex_whose_mark_failed_is_finished_never_published_again(library, monkeypatch, reconcile):
    """The unindex takes the chunks out, then marks the Documents record,
    asking the library inside that transaction which chunks it still holds.
    That read refused once: the failure is said, the chunks are out and the
    record stays. The index reconcile used to publish the version again from
    that record -- the removed text back; it finishes the mark now (the
    library's unindex is later in the document's order than the record). The
    control is the reconcile that publishes whatever the library holds only
    as taken out."""
    lib = library
    repo = lib.svc.knowledge_adapter.repository
    mark = repo.tombstone_document_chunks
    denied: list[str] = []

    def refused_once(*args, **kwargs):
        conn = lib.store._get_conn()

        def once(action, table, *rest):
            if not denied and action == sqlite3.SQLITE_READ and table == "knowledge_chunks":
                denied.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn.set_authorizer(once)
        try:
            return mark(*args, **kwargs)
        finally:
            _unset_authorizer(conn)

    monkeypatch.setattr(repo, "tombstone_document_chunks", refused_once)
    with h.in_space(lib.tenant, "alice"), pytest.raises(sqlite3.DatabaseError, match="prohibited"):
        lib.svc.unindex_document(tenant_id=lib.tenant, actor_id="alice", document_id=lib.first.document_id,
                                 library_id="docs")
    monkeypatch.setattr(repo, "tombstone_document_chunks", mark)
    assert denied == ["knowledge_chunks"]
    assert lib.store.count_chunks("docs") == 0 and h._recorded(lib, lib.first) == ("docs",)
    if reconcile == "control_publishes_again":
        real = h.ingestion._index_repair
        monkeypatch.setattr(h.ingestion, "_index_repair", lambda library, recorded, held: (
            real(library, recorded, held) if held.searchable else "republish"))
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    with h.in_space(lib.tenant, "alice"):
        hits = _hits(lib.svc, lib.tenant, lib.first.document_id)
    if reconcile == "control_publishes_again":
        assert len(report["reindexed"]) == 1 and hits, "the control: the removed text was published again"
        return
    assert report["reindexed"] == [] and len(report["taken_out"]) == 1 and report["failed"] == []
    assert hits == [] and lib.store.count_chunks("docs") == 0 and h._recorded(lib, lib.first) == ()
    # Idempotent: nothing is left to finish.
    assert lib.svc.reconcile_index(tenant_id=lib.tenant)["taken_out"] == []


# ── the hold: the other step waits for the publication and its undo ──────


@pytest.mark.parametrize("schedule", ["unindexed", "made_again"])
def test_an_unindex_or_delete_here_waits_for_another_processs_failed_publication(
        library, tmp_path, same_install, monkeypatch, schedule):
    """The re-check's ``test_read_fault`` with the hold: the other process
    holds the document's publication open before its record; this one's
    unindex (or library delete) asks for the hold and waits -- the Documents
    store's write lock is the other process's. Let go, the record's read is
    refused, the publication undone; then the unindex or delete runs: the
    text is gone and nothing recorded."""
    lib = library
    document = lib.first
    marker, gate, result = (tmp_path / name for name in ("paused", "go", "result"))
    times: dict[str, float] = {}
    repository = lib.svc.knowledge_adapter.repository
    hold = repository.holding_document_index

    @contextlib.contextmanager
    def watched(**kwargs):
        times.setdefault("asked", time.monotonic())
        with hold(**kwargs):
            times.setdefault("got", time.monotonic())
            yield

    monkeypatch.setattr(repository, "holding_document_index", watched)
    child = h._spawn(_records_after_a_refused_read, str(lib.store.path), str(lib.svc.storage.root), lib.tenant,
                     str(document.document_id), str(marker), str(gate), str(result), "fixed", "held")
    done: list = []

    def step() -> None:
        with h.in_space(lib.tenant, "alice"):
            if schedule == "unindexed":
                done.append(lib.svc.unindex_document(tenant_id=lib.tenant, actor_id="alice",
                                                     document_id=document.document_id, library_id="docs"))
            else:
                done.append(h.knowledge_lifecycle.delete_library("docs"))
                lib.store.create_library("docs", "Made again")

    stepping = threading.Thread(target=step, name="step-here")
    try:
        h._wait_for(marker, child)
        stepping.start()
        deadline = time.monotonic() + 60
        while "asked" not in times and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "asked" in times and not _write_lock_free(Path(lib.svc.storage.root) / "documents.db")
        assert "got" not in times and stepping.is_alive(), "the step went past the other process's hold"
        released = time.monotonic()
    finally:
        gate.write_text("go", encoding="utf-8")
        assert h._join(child) == 0, "the publishing process failed"
        stepping.join(120)
    assert not stepping.is_alive() and done and times["got"] >= released
    answer = result.read_text(encoding="utf-8")
    assert answer in ("document_index_failed 1", "indexed 0"), answer
    with h.in_space(lib.tenant, "alice"):
        hits = lib.svc.knowledge_adapter.index.search_document_sync(
            "turbine", tenant_id=lib.tenant, library_id="docs", document_id=str(document.document_id))
    assert lib.store.count_chunks("docs") == 0 and not hits and h._recorded(lib, document) == ()


def test_a_replacement_here_waits_for_another_processs_record_and_puts_back_only_what_is_recorded(
        library, same_install, tmp_path, monkeypatch):
    """The re-check's ``test_replaced_while_pending`` with the hold: writer
    A (another process) holds the document's publication open before its
    record; writer B (here) publishes the same version again with smaller
    chunks and waits for A's hold -- the Documents store's write lock is A's,
    and B has not got it. A records; B replaces A's chunks, its record fails
    once, and its undo puts back A's chunks: recorded, under A's
    publication, so what the library holds again is what Documents lists.
    (A new version cannot even be made while A holds the document: the
    Documents store is written under one lock on SQLite.)"""
    from dataclasses import replace

    lib = library
    doc = lib.second
    adapter = lib.svc.knowledge_adapter
    repo = adapter.repository
    marker, gate, result = (tmp_path / name for name in ("ready", "go", "result"))
    child = h._spawn(_publishes_slowly, str(lib.store.path), str(lib.svc.storage.root),
                     lib.tenant, str(doc.document_id), "before_the_record", str(marker), str(gate), str(result),
                     "held")
    original = repo.record_indexed_version
    denied: list[str] = []

    def refused_once(**kwargs):
        def once(action, table, *rest):
            if not denied and action == sqlite3.SQLITE_INSERT and table == "document_chunks":
                denied.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn = repo._conn
        conn.set_authorizer(once)
        try:
            return original(**kwargs)
        finally:
            _unset_authorizer(conn)

    times: dict[str, float] = {}
    hold = repo.holding_document_index

    @contextlib.contextmanager
    def watched(**kwargs):
        times.setdefault("asked", time.monotonic())
        with hold(**kwargs):
            times.setdefault("got", time.monotonic())
            yield

    codes: list[str] = []
    writer = threading.Thread(target=lambda: codes.append(h._publish(lib, doc)), name="writer-B")
    try:
        h._wait_for(marker, child)
        monkeypatch.setattr(adapter._policy, "initial",
                            replace(adapter.config, indexing_chunk_tokens=6, indexing_overlap_tokens=1))
        monkeypatch.setattr(repo, "record_indexed_version", refused_once)
        monkeypatch.setattr(repo, "holding_document_index", watched)
        writer.start()
        deadline = time.monotonic() + 60
        while "asked" not in times and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "asked" in times and not _write_lock_free(Path(lib.svc.storage.root) / "documents.db")
        assert "got" not in times and writer.is_alive(), "writer B went past writer A's hold"
        released = time.monotonic()
    finally:
        gate.write_text("go", encoding="utf-8")
        assert h._join(child) == 0, "the first writer failed"
    writer.join(120)
    assert times["got"] >= released
    assert result.read_text(encoding="utf-8") == "indexed" and codes == ["document_index_failed"]
    assert denied == ["document_chunks"]
    recorded = {f"docs:{row.id}" for row in own_rows(lib, doc)}
    held = {row["id"] for row in lib.store.get_document_chunks(
        tenant_id=lib.tenant, library_id="docs", document_id=str(doc.document_id))}
    with h.in_space(lib.tenant, "alice"):
        old_hits = lib.svc.knowledge_adapter.index.search_document_sync(
            "boiler", tenant_id=lib.tenant, library_id="docs", document_id=str(doc.document_id))
    assert recorded and held == recorded and h._recorded(lib, doc) == ("docs",) and old_hits


def own_rows(lib, doc):
    """The document's record in "docs", read as the test's own statements."""
    return h.own(lib.svc.repository).list_document_chunks(
        tenant_id=lib.tenant, library_id="docs", document_id=h.DocumentId(doc.document_id))
