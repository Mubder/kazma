"""A document's Documents record is never left for a library its delete emptied.

The sixth outside re-check (Part 1, "Closure", PARTLY): another process
committed a document's chunks into a Knowledge library and paused before
recording them in the Documents store. The library's delete read the
document, took its chunks out and removed the library; then the publisher
recorded the document as searchable in a library that no longer existed --
listed there, its own delete refused, put back by the restore reconcile into
a library made again under the id. The chunks and the record are two
databases, so the closure (which refuses new chunks) could not close it.

A publication's record now asks, inside the transaction that writes it,
whether the library made at the publication's generation still holds every
chunk it records (``record_indexed_version(still_published=...)``), and
records nothing otherwise. An unindex takes the chunks out first and asks
the library inside the transaction that marks the record
(``tombstone_document_chunks(still_searchable=...)``). The two transactions
are serialized per document (SQLite's write lock; a transaction-scoped
advisory lock on PostgreSQL), so whichever comes first nothing is left: a
record written before the delete marks it is marked, one written after finds
the chunks gone (``library_not_found``). Each order runs with a real second
process, the publisher in either one; each has its control.

Since the ninth re-check the whole publication -- its chunks and its record
-- is one hold of the document across processes
(``DocumentRepository.holding_document_index``), so the delete's unindex
waits for it: the record is always written first and the delete marks it
(``test_..._waits_for_...``). The orders above, which need the record to come
after the delete, exist only with no lock across processes
(``no_owner``, both processes): they run so, and show the record's own
check still holds where the hold is missing.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from pathlib import Path

import pytest

from tests.test_knowledge_delete_closes_to_documents import (  # noqa: F401 - fixtures
    _join,
    _other_process,
    _pause,
    _publish,
    _recorded,
    _spawn,
    _wait_for,
    in_space,
    knowledge_lifecycle,
    library,
    same_install,
)
from tests.test_knowledge_sessions_interleave import _write_lock_free, no_owner

def _record_with_a_pause(record, mode: str, pause):
    """*record* (a repository's ``record_indexed_version``) paused by *pause*:
    before the record, as the product records (``before_the_record``);
    inside the record's transaction, after its check (``inside_the_record``);
    or as a build without the check records -- none at all
    (``control_unchecked``), or one made outside the transaction
    (``control_checked_outside``)."""
    def recording(*args, **kwargs):
        asked = kwargs.pop("still_published", None)  # None: a build that does not ask
        if mode == "control_unchecked":
            pause()
            return record(*args, **kwargs)
        if mode == "control_checked_outside":
            ids = [chunk.chunk_id for chunk in kwargs["chunks"]]
            if asked is not None:
                assert set(asked(ids)) == set(ids), "the library held the publication when it was checked"
            pause()
            return record(*args, **kwargs)
        if mode == "before_the_record" or asked is None:
            pause()
            return record(*args, **kwargs, **({} if asked is None else {"still_published": asked}))

        def then_pause(ids):  # inside the transaction that writes the record
            held = asked(ids)
            pause()
            return held

        return record(*args, still_published=then_pause, **kwargs)
    return recording


def _publishes_slowly(db: str, root: str, tenant: str, document: str, mode: str,
                      marker: str, gate: str, result: str, owner: str = "held") -> None:
    """The other process indexes *document* into "docs", its record paused
    (with no lock across processes unless *owner* is ``held``)."""
    from kazma_core.documents.ingestion import DocumentIngestionError

    with _other_process(db, root) as (_store, svc, patch), in_space(tenant, "alice"):
        if owner == "no_owner":
            no_owner(patch)
        repository = svc.knowledge_adapter.repository
        patch.setattr(repository, "record_indexed_version",
                      _record_with_a_pause(repository.record_indexed_version, mode,
                                           lambda: _pause(marker, gate)))
        try:
            svc.index_document(tenant_id=tenant, actor_id="alice", document_id=document, library_id="docs")
            code = "indexed"
        except DocumentIngestionError as exc:
            code = exc.code
    Path(result).write_text(code, encoding="utf-8")


def _deletes_when_told(db: str, root: str, tenant: str, ready: str, go: str, marking: str,
                       result: str, owner: str = "held", asking: str = "") -> None:
    """The other process deletes "docs" once let go (*go*), saying at its
    first mark of a document's record (*marking*) that it reached it, and
    when it first asks for a document's hold (*asking*); with no lock across
    processes unless *owner* is ``held``."""
    with _other_process(db, root) as (_store, svc, patch):
        if owner == "no_owner":
            no_owner(patch)
        repository = svc.knowledge_adapter.repository
        if asking:
            hold = repository.holding_document_index

            def asked(**kwargs):
                Path(asking).write_text("asking", encoding="utf-8")
                return hold(**kwargs)

            patch.setattr(repository, "holding_document_index", asked)
        mark = repository.tombstone_document_chunks

        def marking_now(*args, **kwargs):
            Path(marking).write_text("marking", encoding="utf-8")
            return mark(*args, **kwargs)

        patch.setattr(repository, "tombstone_document_chunks", marking_now)
        _pause(ready, go)
        with in_space(tenant, "alice"):
            outcome = knowledge_lifecycle.delete_library("docs")
    Path(result).write_text(json.dumps(outcome), encoding="utf-8")


def _paths(tmp_path: Path, *names: str) -> list[Path]:
    return [tmp_path / name for name in names]


#: What a publication whose record was written first and marked by the
#: delete may answer: its vectors come after its record, and find the
#: library there or already gone (said so).
RECORDED_THEN_DELETED = ("indexed", "library_not_found")


def _deleted_with_nothing_left(lib, outcome: dict, code: str, expected_code: str | tuple[str, ...]) -> None:
    assert outcome["deleted"] is True and outcome["complete"] and outcome["documents"] == 2
    assert lib.store.library_generation("docs") is None
    assert lib.store.library_closures() == []
    assert code in ((expected_code,) if isinstance(expected_code, str) else expected_code)
    assert _recorded(lib, lib.second) == (), "recorded in a library that no longer exists"
    assert _recorded(lib, lib.first) == ()


def _left_recorded(lib, outcome: dict, code: str) -> None:
    """What the controls show: the leak the tests above catch (the
    publication's answer, after its record, as :data:`RECORDED_THEN_DELETED`)."""
    assert outcome["deleted"] is True and outcome["documents"] == 2 and code in RECORDED_THEN_DELETED
    assert lib.store.library_generation("docs") is None
    assert _recorded(lib, lib.second) == ("docs",)


# ── the record comes after the delete: it finds the chunks gone ──────────


@pytest.mark.parametrize("mode", ["before_the_record", "control_unchecked"])
def test_a_record_another_process_writes_after_the_delete_is_never_written(
        library, tmp_path, same_install, monkeypatch, mode):
    """The re-check's probe: the other process paused between its chunks and
    its record while this one deleted the library (no lock across
    processes: with one, the delete waits for the record)."""
    no_owner(monkeypatch)
    marker, gate, result = _paths(tmp_path, "paused", "go", "result")
    child = _spawn(_publishes_slowly, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(library.second.document_id), mode, str(marker), str(gate), str(result), "no_owner")
    try:
        _wait_for(marker, child)
        with in_space(library.tenant, "alice"):
            outcome = knowledge_lifecycle.delete_library("docs")
    finally:
        gate.write_text("go", encoding="utf-8")
        exited = _join(child)
    assert exited == 0, "the publishing process failed"
    code = result.read_text(encoding="utf-8")
    if mode == "control_unchecked":
        _left_recorded(library, outcome, code)
    else:
        _deleted_with_nothing_left(library, outcome, code, "library_not_found")


@pytest.mark.parametrize("mode", ["before_the_record", "control_unchecked"])
def test_a_record_written_here_after_another_process_deleted_the_library_is_never_written(
        library, tmp_path, monkeypatch, same_install, mode):
    no_owner(monkeypatch)
    paused, go = threading.Event(), threading.Event()

    def pause() -> None:
        paused.set()
        assert go.wait(120), "never let go"

    repository = library.svc.knowledge_adapter.repository
    monkeypatch.setattr(repository, "record_indexed_version",
                        _record_with_a_pause(repository.record_indexed_version, mode, pause))
    codes: list[str] = []
    publisher = threading.Thread(target=lambda: codes.append(_publish(library, library.second)),
                                 name="late-record")
    ready, release, marking, result = _paths(tmp_path, "ready", "release", "marking", "outcome.json")
    child = _spawn(_deletes_when_told, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(ready), str(release), str(marking), str(result), "no_owner")
    try:
        _wait_for(ready, child)
        publisher.start()
        assert paused.wait(120), "the publication never reached its record"
        release.write_text("go", encoding="utf-8")
        exited = _join(child)
    finally:
        release.write_text("go", encoding="utf-8")
        go.set()
        publisher.join(120)
    assert exited == 0, "the deleting process failed"
    assert not publisher.is_alive() and len(codes) == 1
    outcome = json.loads(result.read_text(encoding="utf-8"))
    if mode == "control_unchecked":
        _left_recorded(library, outcome, codes[0])
    else:
        _deleted_with_nothing_left(library, outcome, codes[0], "library_not_found")


# ── the record comes first: the delete waits for it, then marks it ───────


@pytest.mark.parametrize("mode", ["inside_the_record", "control_checked_outside"])
def test_a_record_another_process_writes_first_is_marked_by_the_delete_that_waited(
        library, tmp_path, monkeypatch, same_install, mode):
    """The other process checked the library and holds its record's
    transaction open while this one deletes: the delete's first write about
    a document's record (its order's counter, then its mark) waits for it,
    then finds the chunks gone and marks it. The control checks outside the
    transaction: nothing waits, and the record written after the mark is
    left. (No lock across processes: with one, the delete waits for the
    whole publication.)"""
    no_owner(monkeypatch)
    marker, gate, result = _paths(tmp_path, "paused", "go", "result")
    repository = library.svc.knowledge_adapter.repository
    hold = repository.holding_document_index

    def writing_soon(**kwargs):
        if mode == "inside_the_record" and not gate.exists():
            threading.Timer(0.5, lambda: gate.write_text("go", encoding="utf-8")).start()
        return hold(**kwargs)  # waits for the other process's record

    monkeypatch.setattr(repository, "holding_document_index", writing_soon)
    child = _spawn(_publishes_slowly, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(library.second.document_id), mode, str(marker), str(gate), str(result), "no_owner")
    try:
        _wait_for(marker, child)
        with in_space(library.tenant, "alice"):
            outcome = knowledge_lifecycle.delete_library("docs")
    finally:
        gate.write_text("go", encoding="utf-8")
        exited = _join(child)
    assert exited == 0, "the publishing process failed"
    code = result.read_text(encoding="utf-8")
    if mode == "control_checked_outside":
        _left_recorded(library, outcome, code)
    else:
        _deleted_with_nothing_left(library, outcome, code, RECORDED_THEN_DELETED)


@pytest.mark.parametrize("mode", ["inside_the_record", "control_checked_outside"])
def test_a_record_written_first_here_is_marked_by_another_process_delete_that_waited(
        library, tmp_path, monkeypatch, same_install, mode):
    no_owner(monkeypatch)
    paused, go = threading.Event(), threading.Event()

    def pause() -> None:
        paused.set()
        assert go.wait(120), "never let go"

    repository = library.svc.knowledge_adapter.repository
    monkeypatch.setattr(repository, "record_indexed_version",
                        _record_with_a_pause(repository.record_indexed_version, mode, pause))
    codes: list[str] = []
    publisher = threading.Thread(target=lambda: codes.append(_publish(library, library.second)),
                                 name="first-record")
    ready, release, marking, result = _paths(tmp_path, "ready", "release", "marking", "outcome.json")
    child = _spawn(_deletes_when_told, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(ready), str(release), str(marking), str(result), "no_owner", str(marking))
    try:
        _wait_for(ready, child)
        publisher.start()
        assert paused.wait(120), "the publication never reached its record"
        release.write_text("go", encoding="utf-8")
        if mode == "inside_the_record":
            _wait_for(marking, child)  # the delete reached its first write about a record ...
            time.sleep(0.5)            # ... and waits there for this one
            go.set()
            exited = _join(child)
        else:
            exited = _join(child)      # nothing waits: the delete runs to its end
            go.set()
    finally:
        release.write_text("go", encoding="utf-8")
        go.set()
        publisher.join(120)
    assert exited == 0, "the deleting process failed"
    assert not publisher.is_alive() and len(codes) == 1
    outcome = json.loads(result.read_text(encoding="utf-8"))
    if mode == "control_checked_outside":
        _left_recorded(library, outcome, codes[0])
    else:
        _deleted_with_nothing_left(library, outcome, codes[0], RECORDED_THEN_DELETED)


def test_a_record_refused_while_its_library_is_still_there_says_the_index_failed(library, monkeypatch):
    """Not every refusal is a delete: the document taken out of a library
    that stays (another process's unindex between the chunks and the record)
    is a retryable failure, and nothing is recorded."""
    store = library.store
    repository = library.svc.knowledge_adapter.repository
    record = repository.record_indexed_version

    def unindexed_meanwhile(*args, **kwargs):
        store.unindex_document(tenant_id=library.tenant, library_id="docs",
                               document_id=str(library.second.document_id))
        return record(*args, **kwargs)

    monkeypatch.setattr(repository, "record_indexed_version", unindexed_meanwhile)
    assert _publish(library, library.second) == "document_index_failed"
    assert store.library_generation("docs") is not None
    assert _recorded(library, library.second) == ()
    assert store.get_document_chunks(tenant_id=library.tenant, library_id="docs",
                                     document_id=str(library.second.document_id)) == []


# ── the hold: the delete waits for the whole publication, either process ──


def _asking_here(repository, monkeypatch) -> dict[str, float]:
    """When this process first asked for a document's hold, and got it."""
    times: dict[str, float] = {}
    hold = repository.holding_document_index

    @contextlib.contextmanager
    def watched(**kwargs):
        times.setdefault("asked", time.monotonic())
        with hold(**kwargs):
            times.setdefault("got", time.monotonic())
            yield

    monkeypatch.setattr(repository, "holding_document_index", watched)
    return times


def test_a_delete_here_waits_for_another_processs_publication_and_marks_its_record(
        library, tmp_path, monkeypatch, same_install):
    """The other process holds the second document's publication open
    before its record (its chunks written); this one deletes the library.
    The delete's unindex waits for that hold -- the Documents store's write
    lock is the other process's, and the delete has not got it -- and once
    the record is written, marks it: nothing is left."""
    marker, gate, result = _paths(tmp_path, "paused", "go", "result")
    times = _asking_here(library.svc.knowledge_adapter.repository, monkeypatch)
    child = _spawn(_publishes_slowly, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(library.second.document_id), "before_the_record", str(marker), str(gate), str(result),
                   "held")
    outcomes: list = []

    def delete() -> None:
        with in_space(library.tenant, "alice"):
            outcomes.append(knowledge_lifecycle.delete_library("docs"))

    deleting = threading.Thread(target=delete, name="delete-here")
    try:
        _wait_for(marker, child)
        deleting.start()
        deadline = time.monotonic() + 60
        while "asked" not in times and time.monotonic() < deadline:
            time.sleep(0.01)
        documents_db = Path(library.svc.storage.root) / "documents.db"
        assert "asked" in times and not _write_lock_free(documents_db), "the other process holds no lock"
        assert "got" not in times and deleting.is_alive(), "the delete went past the other process's hold"
        released = time.monotonic()
    finally:
        gate.write_text("go", encoding="utf-8")
        exited = _join(child)
        deleting.join(120)
    assert exited == 0 and not deleting.is_alive()
    assert times["got"] >= released, "the delete got the hold before it was let go"
    _deleted_with_nothing_left(library, outcomes[0], result.read_text(encoding="utf-8"), RECORDED_THEN_DELETED)


def test_another_processs_delete_waits_for_a_publication_here_and_marks_its_record(
        library, tmp_path, monkeypatch, same_install):
    """This process holds the second document's publication open before
    its record; the other process deletes the library. It asks for the
    document's hold and waits (this process's write lock): the record is
    written, then the delete marks it."""
    paused, go = threading.Event(), threading.Event()

    def pause() -> None:
        paused.set()
        assert go.wait(120), "never let go"

    repository = library.svc.knowledge_adapter.repository
    monkeypatch.setattr(repository, "record_indexed_version",
                        _record_with_a_pause(repository.record_indexed_version, "before_the_record", pause))
    codes: list[str] = []
    publisher = threading.Thread(target=lambda: codes.append(_publish(library, library.second)),
                                 name="held-record")
    ready, release, marking, result, asking = _paths(tmp_path, "ready", "release", "marking", "outcome.json",
                                                     "asking")
    child = _spawn(_deletes_when_told, str(library.store.path), str(library.svc.storage.root), library.tenant,
                   str(ready), str(release), str(marking), str(result), "held", str(asking))
    try:
        _wait_for(ready, child)
        publisher.start()
        assert paused.wait(120), "the publication never reached its record"
        release.write_text("go", encoding="utf-8")
        _wait_for(asking, child)  # the delete asked for a document's hold ...
        documents_db = Path(library.svc.storage.root) / "documents.db"
        assert not _write_lock_free(documents_db) and not marking.exists() and child.is_alive(), \
            "the other process's delete went past this one's hold"
        go.set()                  # ... and gets it once the record is written
        exited = _join(child)
    finally:
        release.write_text("go", encoding="utf-8")
        go.set()
        publisher.join(120)
    assert exited == 0, "the deleting process failed"
    assert not publisher.is_alive() and len(codes) == 1
    outcome = json.loads(result.read_text(encoding="utf-8"))
    _deleted_with_nothing_left(library, outcome, codes[0], RECORDED_THEN_DELETED)
