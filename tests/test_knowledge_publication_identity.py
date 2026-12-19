"""A Documents record names the Knowledge publication it records; both repairs go by it.

The eighth outside re-check proved two Medium faults, each with no other
writer than the one failing step:

- **A failed reindex with other chunk sizes.** A version indexed again with
  smaller chunks wrote four new chunks over the one recorded; its record
  failed. The undo decided by version ids: the version was recorded, so it
  "stood" -- Documents recorded one chunk, the library held four others under
  the same version, and the reconcile, comparing versions, saw nothing. The
  undo now decides by the chunks the record holds and the publication it
  names (``IndexRecord``): this publication recorded stands; the chunks it
  replaced are put back only when they are exactly the recorded ones, under
  the recorded publication. The reconcile compares chunk ids within a
  version and publishes a mismatched one again (``mismatched``).
- **An older Knowledge copy restored.** A document taken out, the library
  copied, the document indexed again (searchable), then the older copy
  restored: its tombstones of that version made the reconcile "finish" the
  unindex and cancel the later index. A record now names its publication
  (``document_chunks.publication``, the token the library holds the chunks
  under) and, since the ninth re-check, both stores keep its place in the
  document's order: an unindex is finished only when the library's latest
  unindex came after the record (``ingestion._index_repair``); a record
  and tombstones from before there was an order, the tombstones of another
  publication, are kept, the text withheld, and reported (``conflict``).

The ninth re-check found that a random token names a publication but says
nothing of what came first: both stores now keep each publication's and
unindex's place in the document's order, and the reconcile decides by it
(``ingestion._index_repair``); a legacy record beside legacy tombstones of
another publication is the case order cannot settle.

Both Documents backends. Each case has a control: the decision as it was at
de8be1213 reproduces the re-check's observation.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest
from kazma_core.documents import ingestion
from kazma_core.documents.indexer import knowledge_chunk_id
from kazma_core.documents.models import DocumentId
from kazma_core.stores.knowledge import KnowledgeStore

from tests._as_request import in_space, own
from tests._knowledge_backends import documents_backend
from tests.test_document_reindex_after_restore import _hits, _service
from tests.test_knowledge_delete_owes_every_record import _mark_refused_once, _recorded, lib  # noqa: F401


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def backend(request, monkeypatch):
    yield from documents_backend(request.param, monkeypatch, "named")


def _publish(world, document) -> str:
    with in_space(world.tenant, "alice"):
        try:
            world.svc.index_document(tenant_id=world.tenant, actor_id="alice",
                                     document_id=document.document_id, library_id="docs")
        except ingestion.DocumentIngestionError as exc:
            return exc.code
    return "indexed"


def _ids(world, svc=None, store=None) -> tuple[set[str], set[str]]:
    """The first document's chunks: recorded by the Documents store (in the
    library's ids) and searchable in the library."""
    svc, store = svc or world.svc, store or world.store
    recorded = {knowledge_chunk_id("docs", row.id) for row in own(svc.repository).list_document_chunks(
        tenant_id=world.tenant, library_id="docs", document_id=DocumentId(world.first.document_id))}
    held = {row["id"] for row in store.get_document_chunks(
        tenant_id=world.tenant, library_id="docs", document_id=str(world.first.document_id))}
    return recorded, held


def _named(world) -> set[str]:
    return {row.publication for row in own(world.svc.repository).list_document_chunks(
        tenant_id=world.tenant, library_id="docs", document_id=DocumentId(world.first.document_id))}


def _search(world, svc=None) -> list:
    with in_space(world.tenant, "alice"):
        return _hits(svc or world.svc, world.tenant, world.first.document_id)


# ── Medium: a failed reindex with other chunk sizes ──────────────────────


def _record_refused_once(world, monkeypatch) -> list[str]:
    """The next record has its question to the library (the generation read
    inside its transaction) refused once: the record fails, nothing written."""
    repository = world.svc.knowledge_adapter.repository
    record = repository.record_indexed_version
    denied: list[str] = []

    def refused(**kwargs):
        conn = world.store._get_conn()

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
            conn.set_authorizer(None)

    monkeypatch.setattr(repository, "record_indexed_version", refused)
    return denied


def _undo_by_version(adapter, document, *, tenant_id, library_id, publication, previous) -> None:
    """The undo's decision as it was at de8be1213: by version ids alone."""
    token = str(publication.get("publication") or "")
    if not publication.get("published") or not token:
        return
    version = str(document.version_id)
    before = str(previous[0]["version_id"]) if previous else None

    def decide(recorded):
        if version in recorded.versions:
            return None
        restore = previous if before is not None and before in recorded.versions else None
        return adapter.store.withdraw_document_publication(
            tenant_id=tenant_id, library_id=library_id, document_id=str(document.document_id),
            generation=str(publication["generation"]), publication=token, restore=restore,
            whole_document=not recorded.versions)

    adapter.repository.while_index_record_held(tenant_id=tenant_id, library_id=library_id,
                                               document_id=document.document_id, act=decide)


@pytest.mark.parametrize("case", ["record_refused", "healthy", "control_undo_by_version",
                                  "control_reconcile_by_version"])
def test_a_failed_reindex_with_other_chunk_sizes_leaves_the_recorded_chunks(lib, monkeypatch, case):
    """The re-check's ``test_rechunk``: the first document indexed again with
    6-token chunks (overlap 1) -- four chunks where one is recorded -- and
    its record refused once."""
    recorded, held = _ids(lib)
    assert recorded == held and len(held) == 1
    named = _named(lib)
    adapter = lib.svc.knowledge_adapter
    smaller = replace(adapter.config, indexing_chunk_tokens=6, indexing_overlap_tokens=1)
    monkeypatch.setattr(adapter._policy, "initial", smaller)
    if case.startswith("control"):
        monkeypatch.setattr(adapter, "_withdraw", lambda document, **kw: _undo_by_version(adapter, document, **kw))
    if case == "control_reconcile_by_version":
        # The reconcile comparing versions alone: neither chunks nor publications.
        monkeypatch.setattr(ingestion, "_same_chunks", lambda *args: True)
        monkeypatch.setattr(ingestion, "_same_publications", lambda *args: True)
    denied = [] if case == "healthy" else _record_refused_once(lib, monkeypatch)
    result = _publish(lib, lib.first)
    after = _ids(lib)
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    final = _ids(lib)
    if case == "healthy":
        assert result == "indexed" and not denied
        assert after[0] == after[1] and len(after[1]) > 1 and report["mismatched"] == []
        return
    assert result == "document_index_failed" and denied == ["knowledge_libraries"]
    if case == "control_reconcile_by_version":
        # The re-check: one recorded, four others held, and the reconcile sees nothing.
        assert after[0] == recorded and len(after[1]) > 1 and not after[0] & after[1]
        assert report["mismatched"] == report["reindexed"] == [] and final == after
        return
    if case == "control_undo_by_version":
        # The undo left the mismatch; the reconcile now sees it and publishes the version again.
        assert after[0] == recorded and len(after[1]) > 1 and not after[0] & after[1]
        assert len(report["mismatched"]) == 1 and len(report["reindexed"]) == 1 and report["failed"] == []
        assert final[0] == final[1] and len(final[1]) > 1
        assert lib.svc.reconcile_index(tenant_id=lib.tenant)["mismatched"] == []
        return
    # The recorded chunk is what the library holds again, under its own publication.
    assert after == (recorded, held) and _named(lib) == named and named != {""}
    assert report["mismatched"] == report["reindexed"] == report["failed"] == [] and final == after
    assert _search(lib)


def test_a_replay_records_the_publication_the_library_holds(lib):
    """A publication of the version already held writes nothing; its record
    names the publication the library holds the chunks under."""
    held_under = {row["publication"] for row in lib.store.get_document_chunks(
        tenant_id=lib.tenant, library_id="docs", document_id=str(lib.first.document_id))}
    assert len(held_under) == 1 and _named(lib) == held_under
    assert _publish(lib, lib.first) == "indexed"
    assert _named(lib) == held_under and _ids(lib)[0] == _ids(lib)[1]


# ── Medium: an older Knowledge copy restored beside a later index ────────


def _unindexed(world) -> None:
    with in_space(world.tenant, "alice"):
        world.svc.unindex_document(tenant_id=world.tenant, actor_id="alice",
                                   document_id=world.first.document_id, library_id="docs")
    assert _recorded(world, world.first) == ()


def _copy_of_knowledge(world, path) -> None:
    dest = sqlite3.connect(path)
    try:
        world.store._get_conn().backup(dest)
    finally:
        dest.close()


def _repair_by_version(monkeypatch) -> None:
    """The reconcile's decision as it was at de8be1213: nothing searchable
    and any tombstone of the version -- whichever publication, whenever --
    finishes the unindex."""
    real = ingestion._index_repair

    def decide(library, recorded, held):
        rows = list(recorded)
        versions = {str(row.version_id) for row in rows}
        if not held.searchable and any(version in versions for version, _named in held.tombstones):
            return "finish_unindex"
        return real(library, rows, held)

    monkeypatch.setattr(ingestion, "_index_repair", decide)


def _repair_republishes(monkeypatch) -> None:
    """The reconcile that never finishes an unindex: whatever the library
    holds only as taken out is published again."""
    real = ingestion._index_repair
    monkeypatch.setattr(ingestion, "_index_repair",
                        lambda library, recorded, held: real(library, recorded, held) if held.searchable
                        else "republish")


@pytest.mark.parametrize("rule", ["by_publication", "control_by_version"])
def test_an_older_knowledge_copy_never_cancels_a_later_index(lib, tmp_path, monkeypatch, rule):
    """The re-check's ``test_older_knowledge_restore``: taken out, the
    library copied, indexed again (searchable), the older copy restored
    beside the current Documents store."""
    _unindexed(lib)
    older = tmp_path / "older-knowledge.db"
    _copy_of_knowledge(lib, older)
    assert _publish(lib, lib.first) == "indexed" and _search(lib) and _recorded(lib, lib.first) == ("docs",)
    restored = KnowledgeStore(str(older))
    svc = _service(lib.root / "content", lib.backend, restored)
    try:
        if rule == "control_by_version":
            _repair_by_version(monkeypatch)
        assert _ids(lib, svc, restored)[0] and not _ids(lib, svc, restored)[1]
        report = svc.reconcile_index(tenant_id=lib.tenant)
        again = svc.reconcile_index(tenant_id=lib.tenant)
        recorded, held = _ids(lib, svc, restored)
        hits = _search(lib, svc)
        assert report["failed"] == again["failed"] == [] and report["conflict"] == []
        if rule == "control_by_version":
            # The re-check: "taken out", the record cleared, nothing left to recover.
            assert len(report["taken_out"]) == 1 and recorded == held == set() and not hits
            assert again["checked"] == 0
            return
        assert report["taken_out"] == [] and len(report["reindexed"]) == 1
        assert recorded == held and recorded and hits and again["reindexed"] == again["taken_out"] == []
    finally:
        svc.close()
        restored.close()


def _documents_sql(world, sql: str, params: tuple) -> None:
    """One statement on the Documents store's own rows (what a restore of an
    older copy of it would bring back), on either backend."""
    repository = world.svc.repository
    if world.backend == "sqlite":
        with repository._lock:
            repository._conn.execute(sql.replace("%s", "?"), params)
        return
    with in_space(world.tenant, "alice"), repository._pool.connection() as conn:
        conn.execute(sql.replace("= 1", "= TRUE"), params)
        conn.commit()


def _order(world) -> set[int]:
    """The place in the document's order the first document's record holds."""
    return {row.index_sequence for row in own(world.svc.repository).list_document_chunks(
        tenant_id=world.tenant, library_id="docs", document_id=DocumentId(world.first.document_id))}


def _record_back(world, order: int) -> None:
    """The record of the first document as an older Documents copy has it:
    active, indexed, naming the publication it named then, in its order then."""
    _documents_sql(world, "UPDATE document_chunks SET active = 1, index_status = 'indexed', index_sequence = %s "
                          "WHERE tenant_id = %s AND library_id = 'docs' AND document_id = %s",
                   (order, world.tenant, str(world.first.document_id)))


@pytest.mark.parametrize("rule", ["by_publication", "control_republished"])
def test_an_older_documents_copy_beside_a_later_unindex_is_finished(lib, monkeypatch, rule):
    """The other restore order: the Documents store copied while the
    document was indexed, then the document taken out (the library's
    tombstones carry the publication the record names), then the copy
    restored. The removal came last: it is finished, never undone. The
    control publishes it again -- the removed text back."""
    named, [order] = _named(lib), _order(lib)
    assert order > 0
    _unindexed(lib)
    _record_back(lib, order)
    assert _recorded(lib, lib.first) == ("docs",) and _named(lib) == named and not _search(lib)
    if rule == "control_republished":
        _repair_republishes(monkeypatch)
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    if rule == "control_republished":
        assert len(report["reindexed"]) == 1 and _search(lib), "the control: the removed text came back"
        return
    assert len(report["taken_out"]) == 1 and report["reindexed"] == [] and report["conflict"] == []
    assert _recorded(lib, lib.first) == () and not _search(lib) and lib.store.count_chunks("docs") == 0


@pytest.mark.parametrize("rule", ["by_publication", "control_republished"])
def test_an_unindex_whose_mark_failed_is_finished_on_either_backend(lib, monkeypatch, rule):
    """The genuine failed mark: the library's tombstones are of the very
    publication the record names."""
    with pytest.MonkeyPatch.context() as patch, in_space(lib.tenant, "alice"):
        denied = _mark_refused_once(lib, patch)
        with pytest.raises(sqlite3.DatabaseError, match="prohibited"):
            lib.svc.unindex_document(tenant_id=lib.tenant, actor_id="alice",
                                     document_id=lib.first.document_id, library_id="docs")
    assert denied == ["knowledge_chunks"] and _recorded(lib, lib.first) == ("docs",)
    if rule == "control_republished":
        _repair_republishes(monkeypatch)
    report = lib.svc.reconcile_index(tenant_id=lib.tenant)
    if rule == "control_republished":
        assert len(report["reindexed"]) == 1 and _search(lib)
        return
    assert len(report["taken_out"]) == 1 and report["reindexed"] == [] and not _search(lib)
    assert _recorded(lib, lib.first) == () and lib.svc.reconcile_index(tenant_id=lib.tenant)["taken_out"] == []


@pytest.mark.parametrize("rule", ["kept_and_withheld", "control_by_version"])
def test_a_record_that_names_no_publication_beside_tombstones_is_kept_and_withheld(
        lib, tmp_path, monkeypatch, rule):
    """A record written before publications were named (and before there
    was an order), beside an older Knowledge copy's tombstones of its
    version from that time too: the same state a failed mark leaves. Which
    came last cannot be told, so neither is acted on: the record stays, the
    text stays out, the reconcile says so. The control (the version alone)
    finishes the unindex and cancels the later index."""
    _unindexed(lib)
    older = tmp_path / "older-knowledge.db"
    _copy_of_knowledge(lib, older)
    assert _publish(lib, lib.first) == "indexed"
    _documents_sql(lib, "UPDATE document_chunks SET publication = '', index_sequence = 0 "
                        "WHERE tenant_id = %s AND document_id = %s",
                   (lib.tenant, str(lib.first.document_id)))
    legacy = sqlite3.connect(older)
    try:  # the older copy's tombstones from before there was an order
        with legacy:
            legacy.execute("UPDATE knowledge_chunks SET index_sequence = 0, withdrawn_sequence = 0")
    finally:
        legacy.close()
    restored = KnowledgeStore(str(older))
    svc = _service(lib.root / "content", lib.backend, restored)
    try:
        if rule == "control_by_version":
            _repair_by_version(monkeypatch)
        report = svc.reconcile_index(tenant_id=lib.tenant)
        recorded, _held = _ids(lib, svc, restored)
        if rule == "control_by_version":
            assert len(report["taken_out"]) == 1 and recorded == set(), "the control: the later index is gone"
            return
        assert [c["reason"] for c in report["conflict"]] == ["removal_order_unknown"]
        assert report["taken_out"] == report["reindexed"] == report["failed"] == []
        assert recorded and not _search(lib, svc)
    finally:
        svc.close()
        restored.close()
